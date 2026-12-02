"""Gold Set page API (gold_api.py): read, save and the lock once evaluation runs used the file.
No Neo4j, no key: the check endpoint is covered by evaluation/check_gold_set.py's rules."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from evaluation.check_gold_set import GOLD
from webapp.backend.gold_api import gold_router

TYPED_FIELDS = ("question", "goal", "reference_cypher", "compare", "expected_supplier_ids", "as_of_date", "date_mode",
                "date_reason", "status", "notes")


class GoldApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "assess_sample.csv"
        shutil.copy(GOLD, self.path)
        self.manifest = self.tmp / "manifest.csv"
        app = FastAPI()
        app.include_router(gold_router)
        app.state.gold_path = self.path
        app.state.gold_manifest = self.manifest
        self.client = TestClient(app)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def data(self):
        return self.client.get("/api/gold").json()

    def query(self, qid):
        return next(q for q in self.data()["queries"] if q["id"] == qid)

    def edit(self, qid, sha, **changes):
        q = self.query(qid)
        body = {k: q[k] for k in TYPED_FIELDS}
        return self.client.put(f"/api/gold/{qid}", json={**body, **changes, "sha256": sha})

    def test_lists_every_query_grouped(self):
        d = self.data()
        qs = d["queries"]
        self.assertEqual(len(qs), 45)  # 32 in scope + 13 out of scope (§2.17)
        self.assertEqual(sum(q["mode"] == "describe" for q in qs if q["set"] == "main"), 20)
        self.assertEqual(sum(q["mode"] == "parts" for q in qs if q["set"] == "main"), 12)
        c02 = next(q for q in qs if q["id"] == "c02")
        self.assertEqual([i["item_text"] for i in c02["items"]], ["Vacuum cleaners and vacuum spares", "upright vacuum"])
        self.assertEqual(c02["question"], "")
        d07 = next(q for q in qs if q["id"] == "d07")
        self.assertEqual((d07["items"], d07["expected_supplier_ids"]), ([], ["org:ihastek-malaysia-sdn-bhd"]))
        self.assertTrue(d07["question"].startswith("Is Ihastek Malaysia"))
        self.assertEqual(d["compares"], ["set", "refusal"])
        kinds = sorted(q["kind"] for q in qs if q["set"] == "main")
        self.assertEqual(kinds, ["items_question"] * 12 + ["typed"] * 20)
        self.assertEqual(d["evaluation_runs"], 0)

    def test_save_changes_only_that_row(self):
        before = self.path.read_text().splitlines()
        r = self.edit("d02", self.data()["sha256"], status="reviewed by the author 2026-12-02")
        self.assertEqual(r.status_code, 200, r.text)
        after = self.path.read_text().splitlines()
        changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
        self.assertEqual(len(before), len(after))
        self.assertEqual([after[i].split(",")[0] for i in changed], ["d02"])
        self.assertIn("reviewed by the author 2026-12-02", after[changed[0]])

    def test_unchanged_save_keeps_the_file_identical(self):
        before = self.path.read_bytes()
        for qid in ("d01", "o10", "c02"):
            self.assertEqual(self.edit(qid, self.data()["sha256"]).status_code, 200, qid)
        self.assertEqual(self.path.read_bytes(), before)

    def test_query_with_items_changes_review_fields_only(self):
        before = [l for l in self.path.read_text().splitlines() if l.startswith("c02,")]
        r = self.edit("c02", self.data()["sha256"], question="something else", as_of_date="2020-01-01", status="reviewed by the author 2026-12-02")
        self.assertEqual(r.status_code, 200, r.text)
        after = [l for l in self.path.read_text().splitlines() if l.startswith("c02,")]
        self.assertEqual(len(after), 2)  # both item rows
        for b, a in zip(before, after):
            self.assertEqual(a.split(",")[:12], b.split(",")[:12])  # items and date untouched
            self.assertIn("reviewed by the author 2026-12-02", a)

    def test_items_question_edits_its_question_on_every_row(self):
        r = self.edit("s12", self.data()["sha256"], goal="Which of these could I lose overnight?")
        self.assertEqual(r.status_code, 200, r.text)
        rows = [l for l in self.path.read_text().splitlines() if l.startswith("s12,")]
        self.assertEqual(len(rows), 2)
        self.assertTrue(all("Which of these could I lose overnight?" in l for l in rows))
        sha = self.data()["sha256"]
        self.assertEqual(self.edit("s12", sha, goal="Best supplier per item").status_code, 422)
        self.assertEqual(self.edit("s12", sha, goal=" ").status_code, 422)
        self.assertEqual(self.edit("o03", sha, goal="Who else could make this?").status_code, 200)  # out of scope too

    def test_refuses_stale_page_and_bad_values(self):
        self.assertEqual(self.edit("d01", "0" * 64).status_code, 409)
        sha = self.data()["sha256"]
        self.assertEqual(self.edit("d01", sha, compare="fuzzy").status_code, 422)
        self.assertEqual(self.edit("d01", sha, compare="refusal").status_code, 422)  # in scope compares as set
        self.assertEqual(self.edit("d01", sha, reference_cypher=" ").status_code, 422)
        self.assertEqual(self.edit("d01", sha, expected_supplier_ids=[]).status_code, 422)
        self.assertEqual(self.edit("d01", sha, as_of_date="15/11/2025").status_code, 422)
        self.assertEqual(self.edit("o10", sha, expected_supplier_ids=["org:x"]).status_code, 422)

    def test_add_and_remove(self):
        sha = self.data()["sha256"]
        body = {"set": "main", "question": "Which suppliers ship from Busan?", "compare": "set",
                "reference_cypher": "MATCH (s:Supplier) RETURN 1 AS item, s.supplier_id AS supplier_id",
                "expected_supplier_ids": ["org:wencor-m-sdn-bhd"], "as_of_date": "2026-01-15", "date_mode": "chosen",
                "date_reason": "test", "status": "drafted"}
        r = self.client.post("/api/gold", json={**body, "sha256": sha})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["query"]["id"], r.json()["query"]["mode"]), ("d21", "describe"))
        r = self.client.request("DELETE", "/api/gold/d02", json={"sha256": r.json()["sha256"]})
        self.assertEqual(r.status_code, 200, r.text)
        ids = [q["id"] for q in self.data()["queries"]]
        self.assertNotIn("d02", ids)
        self.assertIn("d03", ids)  # no renumbering
        self.assertEqual(ids[-1], "d21")
        oos = {**body, "set": "out_of_scope", "compare": "refusal", "reference_cypher": "", "expected_supplier_ids": []}
        r = self.client.post("/api/gold", json={**oos, "sha256": self.data()["sha256"]})
        self.assertEqual(r.json()["query"]["id"], "o14")
        r = self.client.request("DELETE", "/api/gold/c02", json={"sha256": r.json()["sha256"]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(any(l.startswith("c02,") for l in self.path.read_text().splitlines()))  # both item rows

    def test_locked_once_evaluation_runs_used_it(self):
        self.manifest.write_text("run_id,set\nassess-1,main\n")
        d = self.data()
        self.assertEqual(d["evaluation_runs"], 1)
        self.assertEqual(self.edit("d01", d["sha256"]).status_code, 409)
        self.assertEqual(self.client.request("DELETE", "/api/gold/d01", json={"sha256": d["sha256"]}).status_code, 409)


if __name__ == "__main__":
    unittest.main()
