"""Run every reference_cypher in ask_gold_set.csv against the live graph.

Each query goes through the same read-only check as Ask the Graph (check_cypher),
then runs (run_query). Prints one line per question: ok/failed, row count, and any
problem. A gold query that fails the check or returns no rows must be fixed by
hand before the evaluation runs. Nothing is written to the graph.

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

GOLD = Path(__file__).with_name("ask_gold_set.csv")


def check_row(client: ReadOnlyNeo4j, cypher: str, compare: str) -> dict[str, Any]:
    """Check one gold query. Returns `ok`, a one-line `message`, and the query result
    (`result`: columns, rows, row_count; None when the query could not run).

    Refusal questions (option F): the optional proof query must return n = 0, showing
    the graph has no such data. Other questions: the query must pass the read-only
    check and return at least one row."""
    if compare == "refusal":
        if not cypher.strip():
            return {"ok": True, "message": "refusal  (no proof query: the graph has no such property)", "result": None}
        result = run_query(client, cypher)
        n = result["rows"][0].get("n") if result["ok"] and result["rows"] else None
        if n == 0:
            return {"ok": True, "message": "refusal  ok  proof query returns n = 0", "result": result}
        return {"ok": False, "message": f"REFUSAL PROOF FAILED  {result.get('error') or f'n = {n}'}", "result": result}
    check = check_cypher(client, cypher)
    if not check.ok:
        return {"ok": False, "message": f"CHECK FAILED  {' '.join(check.problems)}", "result": None}
    result = run_query(client, check.cypher)
    if not result["ok"]:
        return {"ok": False, "message": f"QUERY FAILED  {result['error']}", "result": result}
    if result["row_count"] == 0:
        return {"ok": False, "message": "NO ROWS", "result": result}
    return {"ok": True, "message": f"ok  {result['row_count']} rows", "result": result}


def main() -> None:
    client = ReadOnlyNeo4j()
    failed = 0
    try:
        with GOLD.open(newline="") as f:
            for row in csv.DictReader(f):
                out = check_row(client, row["reference_cypher"], row["compare"])
                failed += not out["ok"]
                print(f"{row['id']}  {out['message']}")
    finally:
        client.close()
    print(f"\n{failed} question(s) need attention.")


if __name__ == "__main__":
    main()
