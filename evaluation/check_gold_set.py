"""Check the gold set (assess_sample.csv) against the live graph (EVALUATION_PLAN §2.17).

The gold set is the Risk Assessment sample. Queries with items (parts mode) have no
reference query: their retrieval is scored from expected_products.csv. Every typed
question (describe mode) has a reference query:

- in-scope (compare `set`): the query must pass the same read-only check as the app
  (check_cypher), run, return at least one row with a `supplier_id` column, and its
  suppliers must equal `expected_supplier_ids` (so a stale expected list is caught);
- out-of-scope (compare `refusal`): the optional proof query must return n = 0, showing
  the graph has no such data.

Prints one line per typed question. Nothing is written to the graph.

`check_row` is shared with the Gold Set page of the web app (webapp/backend/gold_api.py),
so the page and this script apply the same rules.

    .venv/bin/python -m evaluation.check_gold_set
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from webapp.backend.ask.pipeline import check_cypher, run_query
from webapp.backend.neo4j_client import ReadOnlyNeo4j

GOLD = Path(__file__).with_name("assess_sample.csv")
COMPARES = ("set", "refusal")


def split_ids(value: str | None) -> list[str]:
    return sorted({x.strip() for x in (value or "").split(";") if x.strip()})


def supplier_ids(result: dict[str, Any] | None) -> list[str]:
    """The suppliers a reference query returned (its `supplier_id` column)."""
    rows = (result or {}).get("rows") or []
    return sorted({str(r["supplier_id"]) for r in rows if r.get("supplier_id")})


def check_row(client: ReadOnlyNeo4j, cypher: str, compare: str, expected: list[str] | None = None) -> dict[str, Any]:
    """Check one reference query. Returns `ok`, a one-line `message`, the query result
    (`result`: columns, rows, row_count; None when the query could not run) and the
    `supplier_ids` it returned.

    `expected` (in-scope questions): when given, the returned suppliers must equal it."""
    if compare == "refusal":
        if not cypher.strip():
            return {"ok": True, "message": "refusal  (no proof query: the graph has no such property)", "result": None, "supplier_ids": []}
        result = run_query(client, cypher)
        n = result["rows"][0].get("n") if result["ok"] and result["rows"] else None
        if n == 0:
            return {"ok": True, "message": "refusal  ok  proof query returns n = 0", "result": result, "supplier_ids": []}
        return {"ok": False, "message": f"REFUSAL PROOF FAILED  {result.get('error') or f'n = {n}'}", "result": result, "supplier_ids": []}
    check = check_cypher(client, cypher)
    if not check.ok:
        return {"ok": False, "message": f"CHECK FAILED  {' '.join(check.problems)}", "result": None, "supplier_ids": []}
    result = run_query(client, check.cypher)
    if not result["ok"]:
        return {"ok": False, "message": f"QUERY FAILED  {result['error']}", "result": result, "supplier_ids": []}
    if result["row_count"] == 0:
        return {"ok": False, "message": "NO ROWS", "result": result, "supplier_ids": []}
    if "supplier_id" not in (result.get("columns") or []):
        return {"ok": False, "message": "NO supplier_id COLUMN  (return item and supplier_id, like describe mode)", "result": result, "supplier_ids": []}
    found = supplier_ids(result)
    if expected is not None and found != sorted(expected):
        missing, extra = sorted(set(expected) - set(found)), sorted(set(found) - set(expected))
        detail = "; ".join(p for p in (f"missing {', '.join(missing)}" if missing else "", f"not expected {', '.join(extra)}" if extra else "") if p)
        return {"ok": False, "message": f"EXPECTED SUPPLIERS DIFFER  {detail}", "result": result, "supplier_ids": found}
    return {"ok": True, "message": f"ok  {len(found)} supplier(s), {result['row_count']} rows", "result": result, "supplier_ids": found}


def typed_questions(path: Path = GOLD) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        return [r for r in csv.DictReader(f) if r["mode"] == "describe"]


def main() -> None:
    client = ReadOnlyNeo4j()
    failed = 0
    rows = typed_questions()
    try:
        for row in rows:
            expected = split_ids(row["expected_supplier_ids"]) if row["compare"] == "set" else None
            out = check_row(client, row["reference_cypher"], row["compare"], expected)
            failed += not out["ok"]
            print(f"{row['query_id']}  {out['message']}")
    finally:
        client.close()
    print(f"\n{len(rows)} typed question(s) checked; {failed} need attention. Queries with items have no reference query.")


if __name__ == "__main__":
    main()
