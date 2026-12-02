"""Gold Set page: read, check and edit the gold set (evaluation/assess_sample.csv).

The gold set is the Risk Assessment sample (EVALUATION_PLAN §2.17), two kinds of query:
`items_question` (mode parts, one CSV row per item, the buyer's question as the goal; R28)
and `typed` (mode describe, one row, with a reference query and the suppliers it should find).

    GET  /api/gold              every query (items grouped), the compare rules, the file's
                                hash and how many evaluation runs already used it
    POST /api/gold/check        run one reference query through the same check as
                                evaluation/check_gold_set.py (check_row); nothing is saved
    PUT  /api/gold/{id}         save one query. Typed questions: every field below. Queries
                                with items: their question (goal), status and notes (items
                                and dates are fixed in the CSV)
    POST /api/gold              add a typed question (next free d.. or o.. id, never reused)
    DELETE /api/gold/{id}       remove a query, all its rows (other ids are not renumbered)

Editing is for the author's review before the evaluation runs. The CSV keeps its column
order, quoting and line endings, so `git diff` shows exactly what changed. Existing ids,
`origin` and the order of rows are never changed here; new questions go at the end. Once
evaluation runs have used the file (runs/evaluation/manifest.csv), saving is refused:
those runs stored the file's hash (EVALUATION_PLAN §2.9), so it must not move under them.
"""

from __future__ import annotations

import csv
import hashlib
import io
from datetime import date
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from evaluation.check_gold_set import COMPARES, GOLD, check_row, split_ids, supplier_ids
from evaluation.run_batch import DEFAULT_GOAL

from .config import BATCH_RUN_ROOTS

gold_router = APIRouter(prefix="/api/gold", tags=["gold"])

FIELDS = [
    "query_id", "set", "mode", "kind", "n", "item_text", "source", "product_id", "in_scope", "goal", "as_of_date", "date_mode",
    "date_reason", "reference_cypher", "compare", "expected_supplier_ids", "origin", "status", "notes",
]
SETS = ("main", "out_of_scope")
PREFIX = {"main": "d", "out_of_scope": "o"}  # ids for new typed questions
PREVIEW_ROWS = 200


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != FIELDS:
            raise HTTPException(500, f"unexpected columns in {path.name}: {reader.fieldnames}")
        return list(reader)


def _write(path: Path, rows: list[dict[str, str]]) -> None:
    # Keep the file's own line ending, so an unchanged row is written back byte for byte.
    ending = "\r\n" if b"\r\n" in path.read_bytes() else "\n"
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator=ending)
    writer.writeheader()
    writer.writerows(rows)
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", newline="", encoding="utf-8") as f:
        f.write(buf.getvalue())
    tmp.replace(path)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _evaluation_runs(manifest: Path) -> int:
    """Evaluation runs in the manifest; each stored the gold file's hash."""
    if not manifest.exists():
        return 0
    with manifest.open(newline="") as f:
        return sum(1 for r in csv.DictReader(f) if r.get("set") != "ask_gold")


def _gold_path(request: Request) -> Path:
    return getattr(request.app.state, "gold_path", None) or GOLD


def _manifest(request: Request) -> Path:
    return getattr(request.app.state, "gold_manifest", None) or BATCH_RUN_ROOTS["evaluation"] / "manifest.csv"


def group(rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    """One entry per query, in file order. Items are listed for queries with items; a
    typed question's text is `question`."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        q = out.get(r["query_id"])
        if q is None:
            q = out[r["query_id"]] = {
                "id": r["query_id"],
                **{k: r[k] for k in ("set", "mode", "kind", "goal", "as_of_date", "date_mode", "date_reason", "reference_cypher",
                                     "compare", "origin", "status", "notes")},
                "question": r["item_text"] if r["mode"] == "describe" else "",
                "expected_supplier_ids": split_ids(r["expected_supplier_ids"]),
                "items": [],
            }
        if r["mode"] == "parts":
            q["items"].append({k: r[k] for k in ("n", "item_text", "source", "product_id", "in_scope", "notes")})
    return list(out.values())


@gold_router.get("")
def gold(request: Request) -> dict[str, Any]:
    path = _gold_path(request)
    return {
        "queries": group(_read(path)),
        "compares": list(COMPARES),
        "file": f"evaluation/{path.name}",
        "sha256": _sha(path),
        "evaluation_runs": _evaluation_runs(_manifest(request)),
    }


class CheckBody(BaseModel):
    reference_cypher: str
    compare: str
    expected_supplier_ids: list[str] | None = None


@gold_router.post("/check")
def check(body: CheckBody, request: Request) -> dict[str, Any]:
    out = check_row(request.app.state.neo4j, body.reference_cypher, body.compare, body.expected_supplier_ids)
    res = out["result"]
    if res is not None:
        rows = res.get("rows") or []
        res = {
            "ok": res.get("ok"),
            "error": res.get("error"),
            "columns": res.get("columns") or [],
            "rows": rows[:PREVIEW_ROWS],
            "row_count": res.get("row_count", len(rows)),
            "truncated": bool(res.get("truncated")) or len(rows) > PREVIEW_ROWS,
            "elapsed_ms": res.get("elapsed_ms", 0),
        }
    return {"ok": out["ok"], "message": out["message"], "result": res,
            "supplier_ids": out["supplier_ids"] or supplier_ids(out["result"])}


class QueryEdit(BaseModel):
    """A typed question's fields. For a query with items only status and notes are used."""

    question: str = ""
    goal: str = ""  # items_question only: the buyer's question about the items
    reference_cypher: str = ""
    compare: str = "set"
    expected_supplier_ids: list[str] = []
    as_of_date: str = ""
    date_mode: Literal["chosen", "random"] = "chosen"
    date_reason: str = ""
    status: str = ""
    notes: str = ""
    sha256: str  # the file hash the page loaded; refuses the save if the file changed since


class NewQuestion(QueryEdit):
    set: Literal["main", "out_of_scope"] = "main"


def _guard(request: Request, sha256: str) -> Path:
    path = _gold_path(request)
    used = _evaluation_runs(_manifest(request))
    if used:
        raise HTTPException(409, f"{used} evaluation run(s) already used this gold set; it can no longer be edited here")
    if sha256 != _sha(path):
        raise HTTPException(409, f"{path.name} changed on disk since the page loaded it; reload and edit again")
    return path


def _validate_typed(body: QueryEdit, set_name: str) -> None:
    if body.compare not in COMPARES:
        raise HTTPException(422, f"unknown compare rule {body.compare!r}")
    if (body.compare == "refusal") != (set_name == "out_of_scope"):
        raise HTTPException(422, "in-scope questions compare as `set`; out-of-scope questions as `refusal`")
    if not body.question.strip():
        raise HTTPException(422, "the question is empty")
    if body.compare == "set":
        if not body.reference_cypher.strip():
            raise HTTPException(422, "an in-scope question needs a reference query")
        if not body.expected_supplier_ids:
            raise HTTPException(422, "an in-scope question needs its expected suppliers (run the check, then use its suppliers)")
    elif body.expected_supplier_ids:
        raise HTTPException(422, "an out-of-scope question expects no suppliers")
    try:
        date.fromisoformat(body.as_of_date)
    except ValueError:
        raise HTTPException(422, f"as-of date {body.as_of_date!r} is not YYYY-MM-DD") from None
    if not body.date_reason.strip():
        raise HTTPException(422, "give the date's reason (the event it follows, or the random draw)")


def _typed_fields(body: QueryEdit) -> dict[str, str]:
    return {
        "item_text": body.question.strip(),
        "reference_cypher": body.reference_cypher.strip(),
        "compare": body.compare,
        "expected_supplier_ids": ";".join(sorted({x.strip() for x in body.expected_supplier_ids if x.strip()})),
        "as_of_date": body.as_of_date,
        "date_mode": body.date_mode,
        "date_reason": body.date_reason.strip(),
        "status": body.status.strip(),
        "notes": body.notes.strip(),
    }


def _next_id(rows: list[dict[str, str]], prefix: str) -> str:
    """One past the highest id with this prefix. Existing ids are never renumbered, because
    the plan and notes refer to queries by id; a removed id is never handed out again."""
    nums = [int(r["query_id"][1:]) for r in rows if r["query_id"][:1] == prefix and r["query_id"][1:].isdigit()]
    return f"{prefix}{max(nums, default=0) + 1:02d}"


def _one(rows: list[dict[str, Any]], qid: str) -> dict[str, Any]:
    q = next((q for q in group(rows) if q["id"] == qid), None)
    if q is None:
        raise HTTPException(404, f"no query {qid}")
    return q


@gold_router.post("")
def add(body: NewQuestion, request: Request) -> dict[str, Any]:
    """Append a typed question with the next id; origin records the date it was added."""
    path = _guard(request, body.sha256)
    _validate_typed(body, body.set)
    rows = _read(path)
    row = {k: "" for k in FIELDS}
    row.update(
        query_id=_next_id(rows, PREFIX[body.set]), set=body.set, mode="describe", kind="typed", n="1",
        in_scope="yes" if body.set == "main" else "no",
        origin=f"added on the Gold Set page {date.today().isoformat()}", **_typed_fields(body),
    )
    rows.append(row)
    _write(path, rows)
    return {"query": _one(rows, row["query_id"]), "sha256": _sha(path)}


class DeleteBody(BaseModel):
    sha256: str


@gold_router.delete("/{qid}")
def remove(qid: str, body: DeleteBody, request: Request) -> dict[str, Any]:
    """Remove one query (all its rows). The other ids stay as they are (git keeps the old rows)."""
    path = _guard(request, body.sha256)
    rows = _read(path)
    kept = [r for r in rows if r["query_id"] != qid]
    if len(kept) == len(rows):
        raise HTTPException(404, f"no query {qid}")
    _write(path, kept)
    return {"removed": qid, "sha256": _sha(path)}


@gold_router.put("/{qid}")
def save(qid: str, body: QueryEdit, request: Request) -> dict[str, Any]:
    path = _guard(request, body.sha256)
    rows = _read(path)
    mine = [r for r in rows if r["query_id"] == qid]
    if not mine:
        raise HTTPException(404, f"no query {qid}")
    if mine[0]["mode"] == "describe":
        _validate_typed(body, mine[0]["set"])
        mine[0].update(_typed_fields(body))
    else:
        # Items and dates are the agreed sample (Q2); only the question and the review fields
        # change here. Status and goal are the query's (every row); notes belong to the first
        # row, as `group` shows them.
        goal = body.goal.strip()
        if len(goal) < 3 or goal == DEFAULT_GOAL:
            raise HTTPException(422, f"a query with items needs its own question (not empty, not {DEFAULT_GOAL!r}; R28)")
        for r in mine:
            r["goal"] = goal
        for r in mine:
            r["status"] = body.status.strip()
        mine[0]["notes"] = body.notes.strip()
    _write(path, rows)
    return {"query": _one(rows, qid), "sha256": _sha(path)}
