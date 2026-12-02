"""Flatten the evaluation runs into CSV tables for the notebook (EVALUATION_PLAN §2.9, §4).

Reads runs/evaluation/manifest.csv and each run file it lists, joins the gold set
(evaluation/assess_sample.csv), and writes runs/evaluation/results/:

    runs.csv         one row per run: settings, status, tokens, retries, citation totals,
                     forced (R7) vs model refusal, prompt hash, output-cap flag
    items.csv        one row per run and item: in_scope, candidates given, item status,
                     ranked suppliers, top supplier and its deciding factor
    ranked.csv       one row per ranked (or set-aside) supplier: rank, given to the model?,
                     deciding factor, claim and citation counts (stability, C2)
    citations.csv    one row per citation check (B1, C1)
    uncited.csv      one row per claim without a citation (C1)
    cypher.csv       typed questions: one row per Cypher attempt, its supplier set against
                     the expected set (A, describe mode: execution accuracy, precision, recall)
    retrieval.csv    queries with items: one row per vector-search result (A, parts mode)

Nothing is scored or dropped here: failed runs, infra-error runs and every attempt are kept,
with flags, so the notebook decides what counts (§2.5). Runs listed with an infra_error and
later re-run appear twice; `superseded` = 1 marks the earlier one.

    .venv/bin/python -m evaluation.extract_results
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Iterable

EVAL_DIR = Path(__file__).resolve().parent
REPO_ROOT = EVAL_DIR.parent
SAMPLE = EVAL_DIR / "assess_sample.csv"
RUNS_OUT = REPO_ROOT / "runs" / "evaluation"


def _j(v: Iterable[Any]) -> str:
    return ";".join(str(x) for x in v)


def _sha(text: str | None) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16] if text else ""


def _sid(v: Any) -> str | None:
    return v.removeprefix("supplier:") if isinstance(v, str) else None


def read_gold(path: Path = SAMPLE) -> dict[tuple[str, int], dict[str, str]]:
    """(query_id, item n) -> gold row."""
    with path.open(newline="", encoding="utf-8") as f:
        return {(r["query_id"], int(r["n"])): r for r in csv.DictReader(f)}


def read_manifest(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def set_scores(found: set[str], expected: set[str]) -> dict[str, Any]:
    tp = len(found & expected)
    return {
        "n_found": len(found), "n_expected": len(expected), "tp": tp,
        "precision": round(tp / len(found), 4) if found else "",
        "recall": round(tp / len(expected), 4) if expected else "",
        "exact_match": int(found == expected),
    }


# ------------------------------------------------------------------------------ per run


def run_row(m: dict[str, str], run: dict[str, Any]) -> dict[str, Any]:
    ev = run.get("eval") or {}
    rep = run.get("report") or {}
    cit = run.get("citations") or {}
    usage = run.get("usage") or {}
    cap = (ev.get("limits") or {}).get("report_max_tokens")
    by_model = usage.get("by_model") or {}
    attempts = run.get("attempts") or []
    cands = (run.get("candidates") or {}).get("by_item") or {}
    parsed = rep.get("parsed") or {}
    item_status = [i.get("status") for i in parsed.get("items") or []]
    return {
        "run_id": run["run_id"], "file": m["file"], "set": m["set"], "query_id": m["query_id"],
        "mode": run.get("mode"), "kind": ev.get("kind") or m.get("kind"), "arm": m["arm"],
        "graph_off": int(bool(run.get("graph_off"))), "repeat": int(m["repeat"]),
        "commit": ev.get("commit"), "dirty": int(bool(ev.get("dirty"))),
        "provider": ev.get("provider"), "model_requested": ev.get("model_requested"),
        "models_served": _j(ev.get("models_served") or []),
        "as_of_date": run.get("as_of_date"), "date_mode": run.get("date_mode"),
        "n_items": len(run.get("items") or []),
        "status": run.get("status"), "error": run.get("error") or "", "failed_step": run.get("failed_step") or "",
        "infra_error": m.get("infra_error") or "",
        # F: R7 = the pipeline answered without calling the risk LLM; R6 = the model said
        # insufficient_data on every item although it was called.
        "report_source": rep.get("source") or "",
        "forced_refusal": int(rep.get("source") == "pipeline"),
        "model_refusal": int(rep.get("source") == "llm" and bool(item_status) and all(s == "insufficient_data" for s in item_status)),
        "parsing_error": int(bool(rep.get("parsing_error"))),
        # M4 only: the API's extra closing brace was removed before parsing (llm_factory.py).
        "report_repaired": int(bool(rep.get("repaired"))),
        "cypher_repaired": sum(1 for a in attempts if (a.get("generate") or {}).get("repaired")),
        "prompt_sha": _sha(rep.get("prompt")),
        "prompt_chars": len(rep.get("prompt") or ""),
        "n_shared_evidence": len(rep.get("shared_evidence") or []),
        "snapshot_id": (run.get("evidence") or {}).get("snapshot_id") or "",
        "n_candidates": sum(len(v) for v in cands.values()),
        "n_candidates_active": sum(1 for v in cands.values() for c in v if c.get("active")),
        "n_after_as_of": len((run.get("candidates") or {}).get("after_as_of") or []),
        "n_cypher_attempts": len(attempts),
        "cypher_retried": int(len(attempts) > 1),
        "cypher_final_ok": int(bool(attempts) and attempts[-1].get("problem") is None) if attempts else "",
        "cit_total": cit.get("total", ""), "cit_verified": cit.get("verified", ""),
        "cit_not_found": cit.get("not_found", ""), "cit_with_note": cit.get("with_note", ""),
        "uncited_claims": len(cit.get("uncited_claims") or []),
        "input_tokens": usage.get("input_tokens", ""), "output_tokens": usage.get("output_tokens", ""),
        "reasoning_tokens": usage.get("reasoning_tokens", ""), "total_tokens": usage.get("total_tokens", ""),
        "llm_calls": usage.get("calls", ""),
        # C1 (cut-off): the run files keep no stop reason, so this flags a call whose output
        # reached the report cap; a cut-off reply usually also fails to parse.
        "hit_output_cap": int(bool(cap) and any((u.get("output_tokens") or 0) >= cap for u in by_model.values())),
        "report_ms": rep.get("elapsed_ms", ""),
        "started_at": run.get("started_at"), "finished_at": run.get("finished_at"),
    }


def item_rows(run: dict[str, Any], gold: dict[tuple[str, int], dict[str, str]], qid: str) -> list[dict[str, Any]]:
    parsed = (run.get("report") or {}).get("parsed") or {}
    by_n = {i.get("item"): i for i in parsed.get("items") or []}
    cands = (run.get("candidates") or {}).get("by_item") or {}
    rows = []
    for it in run.get("items") or []:
        n = it["n"]
        g = gold.get((qid, n)) or {}
        given = cands.get(str(n)) or []
        given_ids = {c["supplier_id"] for c in given}
        a = by_n.get(n) or {}
        ranked = [c.get("supplier_id") for c in a.get("candidates") or []]
        top = (a.get("candidates") or [{}])[0] if a.get("candidates") else {}
        rows.append({
            "run_id": run["run_id"], "item": n, "item_text": it.get("text"), "source": it.get("source"),
            "product_id": it.get("product_id") or "", "in_scope": g.get("in_scope", ""),
            "n_given": len(given), "n_given_active": sum(1 for c in given if c.get("active")),
            "given_ids": _j(sorted(given_ids)),
            "item_status": a.get("status", "") if a else "missing",
            "n_ranked": len(ranked), "ranked_ids": _j(ranked),
            "n_ranked_not_given": sum(1 for s in ranked if s not in given_ids),
            "n_set_aside": len(a.get("set_aside") or []), "n_country_notes": len(a.get("country_notes") or []),
            "top_supplier": top.get("supplier_id", ""), "top_deciding_factor": top.get("deciding_factor", ""),
            "answer_text": ((a.get("answer") or {}).get("text") or "") if a else "",
        })
    return rows


def ranked_rows(run: dict[str, Any]) -> list[dict[str, Any]]:
    parsed = (run.get("report") or {}).get("parsed") or {}
    cands = (run.get("candidates") or {}).get("by_item") or {}
    rows = []
    for a in parsed.get("items") or []:
        n = a.get("item")
        given_ids = {c["supplier_id"] for c in cands.get(str(n)) or []}
        for rank, c in enumerate(a.get("candidates") or [], start=1):
            claims = [c.get("match_reason") or {}, c.get("track_record") or {}, *(c.get("risks") or [])]
            rows.append({
                "run_id": run["run_id"], "item": n, "rank": rank, "supplier_id": c.get("supplier_id"),
                "given": int(c.get("supplier_id") in given_ids), "deciding_factor": c.get("deciding_factor"),
                "deciding_reason": c.get("deciding_reason"), "n_risks": len(c.get("risks") or []),
                "n_claims": len(claims), "n_citations": sum(len(cl.get("citations") or []) for cl in claims),
            })
        for s in a.get("set_aside") or []:
            rows.append({
                "run_id": run["run_id"], "item": n, "rank": "", "supplier_id": s.get("supplier_id"),
                "given": int(s.get("supplier_id") in given_ids), "deciding_factor": "set_aside",
                "deciding_reason": (s.get("reason") or {}).get("text"), "n_risks": "",
                "n_claims": 1, "n_citations": len((s.get("reason") or {}).get("citations") or []),
            })
    return rows


def citation_rows(run: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    cit = run.get("citations") or {}
    checks = [{"run_id": run["run_id"], **{k: c.get(k) for k in ("path", "citation", "kind", "status", "note")}}
              for c in cit.get("checks") or []]
    # The citation check stores each uncited claim as its path in the report (e.g. items.0.answer).
    uncited = [{"run_id": run["run_id"], "path": p} for p in cit.get("uncited_claims") or []]
    return checks, uncited


def cypher_rows(run: dict[str, Any]) -> list[dict[str, Any]]:
    """A (describe mode): each attempt's supplier set against the gold set. The expected set
    has no date filter, like the LLM's query (R14 applies the date afterwards)."""
    gold = run.get("gold")
    if run.get("mode") != "describe" or not gold:
        return []
    expected = set(gold.get("expected_supplier_ids") or [])
    attempts = run.get("attempts") or []
    rows = []
    for a in attempts:
        gen, check, res = a.get("generate") or {}, a.get("check") or {}, a.get("run") or {}
        found = {s for s in (_sid(r.get("supplier_id")) for r in res.get("rows") or []) if s}
        ran = bool(res.get("ok"))
        rows.append({
            "run_id": run["run_id"], "attempt": a.get("attempt"), "final": int(a is attempts[-1]),
            "compare": gold.get("compare"), "gold_check_ok": int(bool(gold.get("check_ok"))),
            "parsing_error": int(bool(gen.get("parsing_error"))), "check_ok": int(bool(check.get("ok"))),
            "ran_ok": int(ran), "row_count": res.get("row_count", ""), "problem": a.get("problem") or "",
            **(set_scores(found, expected) if ran and gold.get("compare") == "set" else
               {"n_found": len(found) if ran else "", "n_expected": len(expected), "tp": "", "precision": "", "recall": "", "exact_match": ""}),
            "found_ids": _j(sorted(found)), "expected_ids": _j(sorted(expected)),
            "cypher": check.get("cypher") or gen.get("cypher") or "",
        })
    return rows


def retrieval_rows(run: dict[str, Any]) -> list[dict[str, Any]]:
    tr = run.get("retrieval_trace") or {}
    rows = []
    for t in tr.get("items") or []:
        if t.get("method") != "vector":
            rows.append({"run_id": run["run_id"], "item": t.get("item"), "text": t.get("text"), "source": t.get("source"),
                         "method": t.get("method"), "rank": "", "product_id": _j(t.get("product_ids") or []),
                         "score": "", "passed": "", "shipments": "", "suppliers": ""})
            continue
        for rank, r in enumerate(t.get("results") or [], start=1):
            rows.append({"run_id": run["run_id"], "item": t.get("item"), "text": t.get("text"), "source": t.get("source"),
                         "method": "vector", "rank": rank, "product_id": r.get("product_id"), "score": r.get("score"),
                         "passed": int(bool(r.get("passed"))), "shipments": r.get("shipments"), "suppliers": r.get("suppliers")})
    return rows


# ------------------------------------------------------------------------------ all runs


def extract(runs_out: Path = RUNS_OUT, sample: Path = SAMPLE) -> dict[str, list[dict[str, Any]]]:
    gold = read_gold(sample)
    manifest = read_manifest(runs_out / "manifest.csv")
    # A run listed with an infra_error is re-run later under the same key; mark the earlier one.
    last: dict[tuple[str, ...], int] = {}
    for i, m in enumerate(manifest):
        last[(m["set"], m["query_id"], m["arm"], m["repeat"])] = i
    tables: dict[str, list[dict[str, Any]]] = {k: [] for k in ("runs", "items", "ranked", "citations", "uncited", "cypher", "retrieval")}
    for i, m in enumerate(manifest):
        path = runs_out / m["file"]
        run = json.loads(path.read_text(encoding="utf-8"))
        row = run_row(m, run)
        row["superseded"] = int(last[(m["set"], m["query_id"], m["arm"], m["repeat"])] != i)
        tables["runs"].append(row)
        tables["items"] += item_rows(run, gold, m["query_id"])
        tables["ranked"] += ranked_rows(run)
        checks, uncited = citation_rows(run)
        tables["citations"] += checks
        tables["uncited"] += uncited
        tables["cypher"] += cypher_rows(run)
        tables["retrieval"] += retrieval_rows(run)
    return tables


def write_tables(tables: dict[str, list[dict[str, Any]]], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        cols: list[str] = []
        for r in rows:
            cols += [k for k in r if k not in cols]
        with (out_dir / f"{name}.csv").open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols or ["run_id"])
            w.writeheader()
            w.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--runs", type=Path, default=RUNS_OUT, help="folder with manifest.csv (default runs/evaluation)")
    ap.add_argument("--out", type=Path, help="output folder (default <runs>/results)")
    args = ap.parse_args(argv)
    tables = extract(args.runs)
    out = args.out or args.runs / "results"
    write_tables(tables, out)
    runs = tables["runs"]
    by_arm: dict[str, int] = {}
    for r in runs:
        by_arm[f"{r['arm']} {r['set']}"] = by_arm.get(f"{r['arm']} {r['set']}", 0) + 1
    print(f"{len(runs)} runs -> {out}")
    for k in sorted(by_arm):
        print(f"  {k}: {by_arm[k]}")
    bad = [r for r in runs if r["status"] == "failed" or r["infra_error"] or r["dirty"]]
    if bad:
        print(f"{len(bad)} run(s) failed, hit an infra error or ran dirty (kept, flagged):")
        for r in bad:
            print(f"  {r['run_id']} {r['arm']} {r['set']} {r['query_id']} r{r['repeat']}: {r['status']} {r['infra_error']} {' '.join(r['error'].split())[:120]}")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(REPO_ROOT))
    raise SystemExit(main())
