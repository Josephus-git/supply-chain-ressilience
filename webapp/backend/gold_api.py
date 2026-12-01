"""Gold Set page: read, check and edit the Ask the Graph gold set (evaluation/ask_gold_set.csv).

    GET  /api/gold              every question, plus the allowed templates and compare rules,
                                the file's hash and how many evaluation runs already used it
    POST /api/gold/check        run one reference query through the same read-only check as
                                evaluation/check_gold_set.py (check_row); nothing is saved
    PUT  /api/gold/{id}         save one edited question back to the CSV
    POST /api/gold              add a question (next free id, never reused)
    DELETE /api/gold/{id}       remove a question (other ids are not renumbered)

Editing is for the author's review of the gold set before the evaluation runs. The CSV
keeps its column order, quoting and line endings, so `git diff` shows exactly what
changed. Existing ids, `origin` and the order of rows are never changed here; new
questions go at the end. Once evaluation runs have used
the file (runs/evaluation/manifest.csv, set ask_gold), saving is refused: those runs
stored the old file's hash (EVALUATION_PLAN §2.9), so the gold set must not move under them.
"""

from __future__ import annotations

import csv
import hashlib
import io
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from evaluation.check_gold_set import GOLD, check_row

from .config import BATCH_RUN_ROOTS

gold_router = APIRouter(prefix="/api/gold", tags=["gold"])

FIELDS = ["id", "template", "question", "reference_cypher", "compare", "origin", "status"]
TEMPLATES = ["lookup", "aggregation", "multi-hop", "date", "near-miss name", "unanswerable"]
COMPARES = ["set", "ordered top-k", "refusal"]
PREVIEW_ROWS = 200


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != FIELDS:
            raise HTTPException(500, f"unexpected columns in {path.name}: {reader.fieldnames}")
        return list(reader)


def _write(path: Path, rows: list[dict[str, str]]) -> None:
    # Keep the file's own line ending (the gold set uses \r\n), so an unchanged row
    # is written back byte for byte.
    ending = "\r\n" if b"\r\n" in path.read_bytes() else "\n"
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator=ending)
    writer.writeheader()
    writer.writerows(rows)
    tmp = path.with_suffix(".csv.tmp")
    with tmp.open("w", newline="") as f:
        f.write(buf.getvalue())
    tmp.replace(path)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _evaluation_runs(manifest: Path) -> int:
    """Ask gold-set runs in the evaluation manifest (each stored the gold file's hash)."""
    if not manifest.exists():
        return 0
    with manifest.open(newline="") as f:
        return sum(1 for r in csv.DictReader(f) if r.get("set") == "ask_gold")


def _gold_path(request: Request) -> Path:
    return getattr(request.app.state, "gold_path", None) or GOLD


def _manifest(request: Request) -> Path:
    return getattr(request.app.state, "gold_manifest", None) or BATCH_RUN_ROOTS["evaluation"] / "manifest.csv"


@gold_router.get("")
def gold(request: Request) -> dict[str, Any]:
    path = _gold_path(request)
    return {
        "questions": _read(path),
        "templates": TEMPLATES,
        "compares": COMPARES,
        "file": f"evaluation/{path.name}",
        "sha256": _sha(path),
        "evaluation_runs": _evaluation_runs(_manifest(request)),
    }


class CheckBody(BaseModel):
    reference_cypher: str
    compare: str


@gold_router.post("/check")
def check(body: CheckBody, request: Request) -> dict[str, Any]:
    out = check_row(request.app.state.neo4j, body.reference_cypher, body.compare)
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
    return {"ok": out["ok"], "message": out["message"], "result": res}


class QuestionEdit(BaseModel):
    template: str
    question: str
    reference_cypher: str
    compare: str
    status: str
    sha256: str  # the file hash the page loaded; refuses the save if the file changed since


def _guard(request: Request, sha256: str) -> Path:
    path = _gold_path(request)
    used = _evaluation_runs(_manifest(request))
    if used:
        raise HTTPException(409, f"{used} evaluation run(s) already used this gold set; it can no longer be edited here")
    if sha256 != _sha(path):
        raise HTTPException(409, f"{path.name} changed on disk since the page loaded it; reload and edit again")
    return path


def _validate(body: QuestionEdit) -> None:
    if body.template not in TEMPLATES:
        raise HTTPException(422, f"unknown template {body.template!r}")
    if body.compare not in COMPARES:
        raise HTTPException(422, f"unknown compare rule {body.compare!r}")
    if not body.question.strip():
        raise HTTPException(422, "the question is empty")
    if body.compare != "refusal" and not body.reference_cypher.strip():
        raise HTTPException(422, "a reference query is required unless compare is refusal")


def _next_id(rows: list[dict[str, str]]) -> str:
    """One past the highest qNN in the file. Existing ids are never renumbered, because
    the plan and notes refer to questions by id; a removed id below the highest is
    never handed out again."""
    nums = [int(r["id"][1:]) for r in rows if r["id"][:1] == "q" and r["id"][1:].isdigit()]
    return f"q{max(nums, default=0) + 1:02d}"


@gold_router.post("")
def add(body: QuestionEdit, request: Request) -> dict[str, Any]:
    """Append a new question with the next id; origin records the date it was added."""
    path = _guard(request, body.sha256)
    _validate(body)
    rows = _read(path)
    row = {
        "id": _next_id(rows),
        "template": body.template,
        "question": body.question.strip(),
        "reference_cypher": body.reference_cypher.strip(),
        "compare": body.compare,
        "origin": f"added on the Gold Set page {date.today().isoformat()}",
        "status": body.status.strip(),
    }
    rows.append(row)
    _write(path, rows)
    return {"question": row, "sha256": _sha(path)}


class DeleteBody(BaseModel):
    sha256: str


@gold_router.delete("/{qid}")
def remove(qid: str, body: DeleteBody, request: Request) -> dict[str, Any]:
    """Remove one question. The other ids stay as they are (git keeps the old row)."""
    path = _guard(request, body.sha256)
    rows = _read(path)
    kept = [r for r in rows if r["id"] != qid]
    if len(kept) == len(rows):
        raise HTTPException(404, f"no question {qid}")
    _write(path, kept)
    return {"removed": qid, "sha256": _sha(path)}


@gold_router.put("/{qid}")
def save(qid: str, body: QuestionEdit, request: Request) -> dict[str, Any]:
    path = _guard(request, body.sha256)
    _validate(body)
    rows = _read(path)
    row = next((r for r in rows if r["id"] == qid), None)
    if row is None:
        raise HTTPException(404, f"no question {qid}")
    row.update(
        template=body.template,
        question=body.question.strip(),
        reference_cypher=body.reference_cypher.strip(),
        compare=body.compare,
        status=body.status.strip(),
    )
    _write(path, rows)
    return {"question": row, "sha256": _sha(path)}
