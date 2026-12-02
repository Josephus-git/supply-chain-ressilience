"""Results extraction (evaluation/extract_results.py): run files -> flat CSV tables.

Built from small hand-made run files in a temporary folder; needs neither Neo4j nor any key.

    .venv/bin/python -m unittest discover -s webapp/backend/tests -t .
"""

from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path

from evaluation import extract_results as ex

MANIFEST_COLS = ["run_id", "file", "set", "query_id", "mode", "kind", "arm", "graph_off", "repeat", "status", "infra_error"]


def claim(text, *cites):
    return {"text": text, "citations": list(cites)}


def parts_run(run_id, source="llm"):
    items = [{"n": 1, "text": "Fan", "source": "catalogue", "product_id": "hs:1"},
             {"n": 2, "text": "glass", "source": "typed", "product_id": None}]
    parsed = {"summary": claim(""), "items": [
        {"item": 1, "status": "answered", "set_aside": [{"supplier_id": "org:b", "reason": claim("old", "graph:org:b:shipments")}],
         "country_notes": [], "answer": claim("Use A", "match:1:org:a"),
         "candidates": [{"supplier_id": "org:a", "match_reason": claim("m", "match:1:org:a"), "risks": [claim("r", "EV-1")],
                         "track_record": claim("t", "graph:org:a:shipments"), "deciding_factor": "risk", "deciding_reason": "x"},
                        {"supplier_id": "org:zzz", "match_reason": claim("m"), "risks": [],
                         "track_record": claim("t"), "deciding_factor": "match", "deciding_reason": "y"}]},
        {"item": 2, "status": "insufficient_data", "candidates": [], "set_aside": [], "country_notes": [], "answer": claim("no")},
    ]}
    if source == "pipeline":
        for it in parsed["items"]:
            it.update(status="insufficient_data", candidates=[], set_aside=[])
    return {
        "run_id": run_id, "mode": "parts", "items": items, "as_of_date": "2025-05-01", "date_mode": "random", "graph_off": False,
        "status": "answered" if source == "llm" else "insufficient_data", "attempts": [],
        "retrieval_trace": {"items": [
            {"item": 1, "text": "Fan", "source": "catalogue", "method": "catalogue", "product_ids": ["hs:1"], "results": []},
            {"item": 2, "text": "glass", "source": "typed", "method": "vector", "product_ids": ["hs:2"],
             "results": [{"product_id": "hs:2", "score": 0.71, "passed": True}, {"product_id": "hs:3", "score": 0.6, "passed": False}]},
        ]},
        "candidates": {"by_item": {"1": [{"supplier_id": "org:a", "active": True}, {"supplier_id": "org:b", "active": False}]}, "after_as_of": []},
        "report": {"source": source, "prompt": "P" if source == "llm" else None, "parsed": parsed, "parsing_error": None},
        "citations": {"checks": [{"path": "items.0.answer", "citation": "match:1:org:a", "kind": "match", "status": "verified", "note": None},
                                 {"path": "items.0.candidates.0.risks.0", "citation": "EV-1", "kind": "evidence", "status": "not_found", "note": None}],
                      "total": 2, "verified": 1, "not_found": 1, "with_note": 0, "uncited_claims": ["items.0.candidates.1.match_reason"]},
        "usage": {"input_tokens": 10, "output_tokens": 16000, "total_tokens": 16010, "calls": 1,
                  "by_model": {"m": {"output_tokens": 16000}}},
        "eval": {"kind": "items_question", "commit": "abc", "dirty": False, "limits": {"report_max_tokens": 16000}},
    }


def describe_run(run_id):
    def attempt(n, rows, problem):
        return {"attempt": n, "generate": {"cypher": "Q", "parsing_error": None}, "check": {"ok": True, "cypher": "Q"},
                "run": {"ok": True, "rows": rows, "row_count": len(rows)}, "problem": problem}
    return {
        "run_id": run_id, "mode": "describe", "items": [{"n": 1, "text": "Who ships fans?", "source": "typed"}],
        "status": "answered", "graph_off": False,
        "attempts": [attempt(1, [], "no rows"),
                     attempt(2, [{"supplier_id": "supplier:org:a"}, {"supplier_id": "org:c"}, {"supplier_id": "org:a"}], None)],
        "candidates": {"by_item": {}}, "report": {"source": "llm", "parsed": {"items": []}}, "citations": {},
        "usage": {}, "eval": {"kind": "typed"},
        "gold": {"compare": "set", "check_ok": True, "expected_supplier_ids": ["org:a", "org:b"]},
    }


class ExtractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        runs = {"p1": parts_run("p1"), "p0": parts_run("p0", source="pipeline"), "d1": describe_run("d1")}
        (self.tmp / "assess").mkdir()
        for rid, run in runs.items():
            (self.tmp / "assess" / f"{rid}.json").write_text(json.dumps(run))
        manifest = [
            {"run_id": "p1", "file": "assess/p1.json", "set": "main", "query_id": "s06", "arm": "M1", "repeat": "0", "infra_error": "RateLimitError"},
            {"run_id": "p0", "file": "assess/p0.json", "set": "main", "query_id": "s06", "arm": "M1", "repeat": "0", "infra_error": ""},
            {"run_id": "d1", "file": "assess/d1.json", "set": "main", "query_id": "d01", "arm": "M1", "repeat": "0", "infra_error": ""},
        ]
        with (self.tmp / "manifest.csv").open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=MANIFEST_COLS, extrasaction="ignore")
            w.writeheader()
            w.writerows(manifest)
        self.t = ex.extract(self.tmp)
        self.runs = {r["run_id"]: r for r in self.t["runs"]}

    def test_run_flags(self):
        p1, p0 = self.runs["p1"], self.runs["p0"]
        self.assertEqual((p1["superseded"], p0["superseded"]), (1, 0))  # infra error re-run later
        self.assertEqual((p1["forced_refusal"], p0["forced_refusal"]), (0, 1))
        self.assertEqual(p1["model_refusal"], 0)
        self.assertEqual(p1["hit_output_cap"], 1)
        self.assertEqual((p1["cit_total"], p1["cit_verified"], p1["uncited_claims"]), (2, 1, 1))
        self.assertEqual(self.runs["d1"]["cypher_retried"], 1)
        self.assertEqual(self.runs["d1"]["cypher_final_ok"], 1)

    def test_items_join_gold_and_flag_unknown_suppliers(self):
        rows = [r for r in self.t["items"] if r["run_id"] == "p1"]
        self.assertEqual([r["item"] for r in rows], [1, 2])
        one = rows[0]
        self.assertEqual(one["in_scope"], "yes")  # s06 item 1 in the gold set
        self.assertEqual((one["n_given"], one["n_given_active"], one["n_ranked"], one["n_ranked_not_given"]), (2, 1, 2, 1))
        self.assertEqual((one["top_supplier"], one["top_deciding_factor"]), ("org:a", "risk"))
        self.assertEqual(rows[1]["item_status"], "insufficient_data")

    def test_ranked_and_set_aside(self):
        rows = [r for r in self.t["ranked"] if r["run_id"] == "p1"]
        self.assertEqual([(r["rank"], r["supplier_id"], r["given"]) for r in rows], [(1, "org:a", 1), (2, "org:zzz", 0), ("", "org:b", 1)])
        self.assertEqual(rows[0]["n_citations"], 3)

    def test_cypher_attempts_scored_against_expected_set(self):
        rows = [r for r in self.t["cypher"] if r["run_id"] == "d1"]
        first, final = rows
        self.assertEqual((first["final"], first["n_found"], first["recall"], first["precision"]), (0, 0, 0.0, ""))
        self.assertEqual((final["final"], final["tp"], final["precision"], final["recall"], final["exact_match"]), (1, 1, 0.5, 0.5, 0))
        self.assertEqual(final["found_ids"], "org:a;org:c")  # prefix stripped, duplicates collapsed

    def test_retrieval_and_citations(self):
        rows = [r for r in self.t["retrieval"] if r["run_id"] == "p1"]
        self.assertEqual([(r["method"], r["product_id"], r["passed"]) for r in rows],
                         [("catalogue", "hs:1", ""), ("vector", "hs:2", 1), ("vector", "hs:3", 0)])
        self.assertEqual(len([c for c in self.t["citations"] if c["run_id"] == "p1"]), 2)
        self.assertEqual(self.t["uncited"][0]["path"], "items.0.candidates.1.match_reason")

    def test_write_tables(self):
        out = self.tmp / "results"
        ex.write_tables(self.t, out)
        self.assertEqual(sorted(p.name for p in out.iterdir()),
                         sorted(f"{k}.csv" for k in ("runs", "items", "ranked", "citations", "uncited", "cypher", "retrieval")))


if __name__ == "__main__":
    unittest.main()
