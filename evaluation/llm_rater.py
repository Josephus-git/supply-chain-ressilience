"""Second rater: Gemini labels a labelling round (EVALUATION_PLAN §2.16, METHODOLOGY_NOTES J1).

Gemini gets LABELLING_INSTRUCTIONS §1-§5 word for word (copied to
`evaluation/labelling/rater_instructions.md`) as its instructions, and the same blind
`outputs/Rxx.md` files the author read. One run output per call, in a fresh context: the
call scores the output on the rubric (Task 3) and labels that output's rows in the GM
claims and deciding-factor sheets (Tasks 1 and 2). It never reads the author's sheets.

Every reply is written to disk as soon as it arrives (`<round>/gemini/Rxx.json`: raw reply,
parsed labels, the model name the API reports, the settings used), and the GM sheets are
built from those files only. A saved output is never sent again, so an interrupted run
resumes without paying twice.

Failures: an output whose reply cannot be parsed, or that misses or repeats a requested
row, is sent again, up to 3 retries (4 attempts). Each unit then takes its label from the
latest attempt that labelled it validly; a unit no attempt labelled stays blank and is
listed in round.json. Nothing is edited by hand.

Commands (run from the repo root):
    python -m evaluation.llm_rater models                          list the Gemini models the key can use
    python -m evaluation.llm_rater prompt --round main --output R07  print what one call would send (no call)
    python -m evaluation.llm_rater label --round main [--only R07 R08] [--workers 4]
    python -m evaluation.llm_rater repeat                          consistency pass: about 10 seeded outputs again
    python -m evaluation.llm_rater sheets --round main             fill the GM sheets and round.json from the saved replies
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parents[1]
LABELLING = REPO_ROOT / "evaluation/labelling"
INSTRUCTIONS = LABELLING / "rater_instructions.md"
ROUNDS = ("main", "graph_off")
RATER = "GM"

# Pinned model and settings (EVALUATION_PLAN §2.16): set GEMINI_MODEL once the key is in
# .env and `models` has shown what is available. Temperature 0; thinking at the lowest
# level the model accepts. The values actually sent are saved with every reply.
GEMINI_MODEL = ""
SETTINGS: dict[str, Any] = {"temperature": 0.0, "thinking_level": "low", "max_output_tokens": 16000}
TIMEOUT_S = 300
RETRIES = 3
REPEAT_N = 10

CRITERIA = ("completeness", "accuracy", "relevance", "actionability", "clarity", "insightfulness")
CLAIM_COLUMNS = ("claim_id", "where", "subject", "claim_text", "citations", "citation_flags")
FACTOR_COLUMNS = ("unit_id", "item", "rank", "supplier_id", "deciding_factor", "deciding_reason")


# ---- structured output (the §5 sheet columns) ----

class Rubric(BaseModel):
    """Task 3: one whole run, each criterion scored 1-5."""

    completeness: int = Field(ge=1, le=5)
    accuracy: int = Field(ge=1, le=5)
    relevance: int = Field(ge=1, le=5)
    actionability: int = Field(ge=1, le=5)
    clarity: int = Field(ge=1, le=5)
    insightfulness: int = Field(ge=1, le=5)
    notes: str = Field(description="Optional note; empty string if none.")


class ClaimLabel(BaseModel):
    """Task 1: one claim row of the claims sheet."""

    claim_id: str = Field(description="The claim_id of the row, exactly as given.")
    label: Literal["supported", "partial", "unsupported", "refusal"]
    notes: str = Field(description="Optional note; empty string if none.")


class FactorLabel(BaseModel):
    """Task 2: one ranked-candidate row of the deciding-factor sheet."""

    unit_id: str = Field(description="The unit_id of the row, exactly as given.")
    factor_consistent: Literal["yes", "no"]
    reason_cited: Literal["yes", "partial", "no"]
    notes: str = Field(description="Optional note; empty string if none.")


class Labels(BaseModel):
    """Everything one call returns for one run output."""

    rubric: Rubric
    claims: list[ClaimLabel] = Field(description="One entry per row of the claims sheet; empty if there are none.")
    candidates: list[FactorLabel] = Field(description="One entry per row of the deciding-factor sheet; empty if there are none.")


# ---- inputs ----

def read_csv(path: Path) -> list[dict[str, str]]:
    """Read a CSV sheet as a list of row dicts."""
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: list[dict[str, str]], columns: list[str]) -> None:
    """Write row dicts to a CSV sheet with the given column order."""
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def sheet(round_: str, name: str) -> Path:
    """Path of a GM sheet ('claims', 'factor' or 'rubric') in a round; it may not exist."""
    return LABELLING / round_ / f"{name}_{RATER}.csv"


def outputs_in(round_: str) -> list[str]:
    """The blind output ids of a round, from its GM rubric sheet (every output is scored)."""
    return [row["run_id"] for row in read_csv(sheet(round_, "rubric"))]


def units_for(round_: str, output: str) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """The GM claims rows and deciding-factor rows of one output, with only the columns the rater reads."""
    def rows(name: str, columns: tuple[str, ...]) -> list[dict[str, str]]:
        path = sheet(round_, name)
        if not path.exists():
            return []
        return [{c: row[c] for c in columns} for row in read_csv(path) if row["run_id"] == output]
    return rows("claims", CLAIM_COLUMNS), rows("factor", FACTOR_COLUMNS)


def system_prompt() -> str:
    """LABELLING_INSTRUCTIONS §1-§5, word for word."""
    return INSTRUCTIONS.read_text(encoding="utf-8")


def user_prompt(round_: str, output: str) -> str:
    """The message for one output: the output itself, then its rows from the GM sheets."""
    claims, factors = units_for(round_, output)
    tasks = ["Score this output on the usefulness rubric (Task 3)."]
    if claims:
        tasks.append(f"Label each of the {len(claims)} claims in the claims sheet below (Task 1).")
    if factors:
        tasks.append(f"Label each of the {len(factors)} ranked candidates in the deciding-factor sheet below (Task 2).")
    tasks.append("Answer with one entry per sheet row, using its claim_id or unit_id. "
                 "Leave the claims or candidates list empty when there are no rows for it.")
    parts = [f"Run output {output} is below, followed by the rows of your labelling sheets for this run.",
             "\n".join(tasks),
             f'<run_output id="{output}">\n{(LABELLING / round_ / "outputs" / f"{output}.md").read_text(encoding="utf-8")}\n</run_output>']
    if claims:
        parts.append("<claims_sheet>\n" + "\n".join(json.dumps(r, ensure_ascii=False) for r in claims) + "\n</claims_sheet>")
    if factors:
        parts.append("<deciding_factor_sheet>\n" + "\n".join(json.dumps(r, ensure_ascii=False) for r in factors)
                     + "\n</deciding_factor_sheet>")
    return "\n\n".join(parts)


def sha256(text: str) -> str:
    """Hex SHA-256 of a text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---- calling Gemini ----

def model_name() -> str:
    """The pinned Gemini model, or exit if it has not been chosen yet."""
    if not GEMINI_MODEL:
        sys.exit("GEMINI_MODEL is not set in evaluation/llm_rater.py: run `models` and pin one first.")
    return GEMINI_MODEL


def build_chain():
    """Gemini with the pinned settings and schema-enforced structured output (raw reply kept)."""
    from langchain_google_genai import ChatGoogleGenerativeAI

    llm = ChatGoogleGenerativeAI(model=model_name(), timeout=TIMEOUT_S, max_retries=1, include_thoughts=False,
                                 **SETTINGS)
    return llm.with_structured_output(Labels, method="json_schema", include_raw=True)


def check(parsed: Labels | None, claims: list[dict], factors: list[dict]) -> list[str]:
    """List what is wrong with one reply: no parse, or requested rows missing, repeated or unknown."""
    if parsed is None:
        return ["reply could not be parsed against the schema"]
    problems = []
    for kind, got, want in (("claim", [c.claim_id for c in parsed.claims], [c["claim_id"] for c in claims]),
                            ("candidate", [c.unit_id for c in parsed.candidates], [f["unit_id"] for f in factors])):
        if missing := sorted(set(want) - set(got)):
            problems.append(f"{kind} rows missing: {missing}")
        if extra := sorted(set(got) - set(want)):
            problems.append(f"{kind} ids not in the sheet: {extra}")
        if repeated := sorted({i for i in got if got.count(i) > 1}):
            problems.append(f"{kind} rows labelled more than once: {repeated}")
    return problems


def merge_labels(attempts: list[dict], claims: list[dict], factors: list[dict]) -> tuple[dict, list[str]]:
    """Each unit's label from the latest attempt that labelled it validly; list the units none did."""
    labels: dict[str, Any] = {"rubric": None, "claims": {}, "candidates": {}}
    want_claims = {c["claim_id"] for c in claims}
    want_factors = {f["unit_id"] for f in factors}
    for attempt in attempts:  # oldest first, so later attempts overwrite
        parsed = attempt.get("parsed")
        if not parsed:
            continue
        labels["rubric"] = parsed["rubric"]
        for kind, key, want in (("claims", "claim_id", want_claims), ("candidates", "unit_id", want_factors)):
            ids = [u[key] for u in parsed[kind]]
            for unit in parsed[kind]:
                if unit[key] in want and ids.count(unit[key]) == 1:
                    labels[kind][unit[key]] = unit
    unlabelled = ([] if labels["rubric"] else ["rubric"]) \
        + sorted(want_claims - set(labels["claims"])) + sorted(want_factors - set(labels["candidates"]))
    return labels, unlabelled


def save(path: Path, record: dict) -> None:
    """Write a reply record atomically, so an interrupted run never leaves half a file."""
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    os.replace(tmp, path)


def label_output(round_: str, output: str, folder: Path, chain) -> str:
    """Label one output, saving every reply as it arrives; skip it if already finished."""
    path = folder / f"{output}.json"
    record = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    if record and record.get("status") in ("done", "gave_up"):
        return f"{output}: saved already ({record['status']})"
    claims, factors = units_for(round_, output)
    system, user = system_prompt(), user_prompt(round_, output)
    record = record or {
        "output": output, "round": round_, "rater": RATER, "model_requested": model_name(),
        "settings": {**SETTINGS, "timeout_s": TIMEOUT_S, "structured_output": "json_schema",
                     "langchain_google_genai": version("langchain-google-genai")},
        "instructions_sha256": sha256(system), "prompt_sha256": sha256(system + "\n\n" + user),
        "requested": {"claims": [c["claim_id"] for c in claims], "candidates": [f["unit_id"] for f in factors]},
        "attempts": [],
    }
    while len(record["attempts"]) <= RETRIES:
        attempt: dict[str, Any] = {"at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        try:
            out = chain.invoke([("system", system), ("human", user)])
            raw = out["raw"]
            parsed = out["parsed"]
            attempt.update(raw=raw.content, response_metadata=raw.response_metadata, usage=raw.usage_metadata,
                           model_reported=raw.response_metadata.get("model_name") or raw.response_metadata.get("model_version"),
                           parsing_error=str(out["parsing_error"]) if out.get("parsing_error") else None,
                           parsed=parsed.model_dump() if parsed else None)
            attempt["problems"] = check(parsed, claims, factors)
        except Exception as e:  # noqa: BLE001 - a refusal, timeout or API error is recorded and retried
            attempt.update(error=f"{type(e).__name__}: {e}", problems=["call failed"])
        record["attempts"].append(attempt)
        save(path, record)
        if not attempt["problems"]:
            break
        time.sleep(5 * len(record["attempts"]))
    record["labels"], record["unlabelled"] = merge_labels(record["attempts"], claims, factors)
    record["status"] = "done" if not record["unlabelled"] else "gave_up"
    save(path, record)
    return f"{output}: {record['status']} after {len(record['attempts'])} attempt(s)" \
        + (f", unlabelled {record['unlabelled']}" if record["unlabelled"] else "")


def run(round_: str, outputs: list[str], folder: Path, workers: int) -> None:
    """Label the given outputs of a round into a folder, a few at a time."""
    folder.mkdir(parents=True, exist_ok=True)
    chain = build_chain()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for line in pool.map(lambda o: label_output(round_, o, folder, chain), outputs):
            print(line, flush=True)


def repeat_draw() -> list[tuple[str, str]]:
    """The consistency-pass outputs: REPEAT_N drawn over both rounds with the main round's seed."""
    seed = json.loads((LABELLING / "main/round.json").read_text())["seed"]
    pool = [(r, o) for r in ROUNDS for o in outputs_in(r)]
    return sorted(random.Random(seed).sample(pool, REPEAT_N))


# ---- building the GM sheets ----

def build_sheets(round_: str) -> None:
    """Fill the round's GM sheets from the saved first-pass replies and record the rater in round.json."""
    folder = LABELLING / round_ / "gemini"
    records = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("R*.json"))}
    missing = [o for o in outputs_in(round_) if records.get(o, {}).get("status") not in ("done", "gave_up")]
    if missing:
        sys.exit(f"{len(missing)} outputs not labelled yet: {missing}")

    rubric_rows = read_csv(sheet(round_, "rubric"))
    for row in rubric_rows:
        scores = records[row["run_id"]]["labels"]["rubric"] or {}
        row.update({c: str(scores.get(c, "")) for c in CRITERIA}, notes=scores.get("notes", ""))
    write_csv(sheet(round_, "rubric"), rubric_rows, list(rubric_rows[0]))

    for name, kind, key, fields in (("claims", "claims", "claim_id", ("label",)),
                                    ("factor", "candidates", "unit_id", ("factor_consistent", "reason_cited"))):
        if not sheet(round_, name).exists():
            continue
        rows = read_csv(sheet(round_, name))
        for row in rows:
            unit = records[row["run_id"]]["labels"][kind].get(row[key]) or {}
            row.update({f: unit.get(f, "") for f in fields}, notes=unit.get("notes", ""))
        write_csv(sheet(round_, name), rows, list(rows[0]))

    attempts = [a for r in records.values() for a in r["attempts"]]
    meta = json.loads((LABELLING / round_ / "round.json").read_text())
    meta["second_rater"] = {
        "rater": RATER, "model_requested": sorted({r["model_requested"] for r in records.values()}),
        "model_reported": sorted({str(a.get("model_reported")) for a in attempts if a.get("parsed")}),
        "settings": [json.loads(s) for s in sorted({json.dumps(r["settings"], sort_keys=True) for r in records.values()})],
        "instructions_sha256": sorted({r["instructions_sha256"] for r in records.values()}),
        "prompts_sha256": sha256("".join(r["prompt_sha256"] for r in records.values())),
        "outputs": len(records), "calls": len(attempts),
        "retried": sorted(o for o, r in records.items() if len(r["attempts"]) > 1),
        "unlabelled": {o: r["unlabelled"] for o, r in records.items() if r["unlabelled"]},
        "first_call": min(a["at"] for a in attempts), "last_call": max(a["at"] for a in attempts),
    }
    (LABELLING / round_ / "round.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(f"{round_}: GM sheets filled from {len(records)} saved replies; unlabelled: {meta['second_rater']['unlabelled'] or 'none'}")


def main() -> None:
    """Command-line entry point."""
    sys.path.insert(0, str(REPO_ROOT))
    from webapp.backend import config  # noqa: F401 - loads .env (GOOGLE_API_KEY)

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("models")
    p = sub.add_parser("prompt")
    p.add_argument("--round", choices=ROUNDS, required=True)
    p.add_argument("--output", required=True)
    p = sub.add_parser("label")
    p.add_argument("--round", choices=ROUNDS, required=True)
    p.add_argument("--only", nargs="*")
    p.add_argument("--workers", type=int, default=1)
    p = sub.add_parser("repeat")
    p.add_argument("--workers", type=int, default=1)
    p = sub.add_parser("sheets")
    p.add_argument("--round", choices=ROUNDS, required=True)
    args = parser.parse_args()

    if args.command == "models":
        from google import genai
        for m in genai.Client().models.list():
            if "generateContent" in (m.supported_actions or []):
                print(m.name, "|", m.display_name)
    elif args.command == "prompt":
        print(system_prompt(), "\n\n========== user message ==========\n\n", user_prompt(args.round, args.output), sep="")
    elif args.command == "label":
        outputs = args.only or outputs_in(args.round)
        run(args.round, outputs, LABELLING / args.round / "gemini", args.workers)
    elif args.command == "repeat":
        for round_ in ROUNDS:
            chosen = [o for r, o in repeat_draw() if r == round_]
            if chosen:
                run(round_, chosen, LABELLING / round_ / "gemini" / "repeat", args.workers)
    elif args.command == "sheets":
        build_sheets(args.round)


if __name__ == "__main__":
    main()
