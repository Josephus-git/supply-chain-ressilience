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


class GoldApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.path = self.tmp / "ask_gold_set.csv"
        shutil.copy(GOLD, self.path)
        self.manifest = self.tmp / "manifest.csv"
        app = FastAPI()
        app.include_router(gold_router)
        app.state.gold_path = self.path
        app.state.gold_manifest = self.manifest
        self.client = TestClient(app)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def edit(self, sha, **changes):
        q = self.client.get("/api/gold").json()["questions"][1]
        body = {k: q[k] for k in ("template", "question", "reference_cypher", "compare", "status")}
        return self.client.put(f"/api/gold/{q['id']}", json={**body, **changes, "sha256": sha})

    def test_lists_every_question(self):
        d = self.client.get("/api/gold").json()
        self.assertEqual(len(d["questions"]), 35)
        self.assertEqual(d["evaluation_runs"], 0)

    def test_save_changes_only_that_row(self):
        before = self.path.read_text().splitlines()
        sha = self.client.get("/api/gold").json()["sha256"]
        r = self.edit(sha, status="reviewed by the author 2026-12-01")
        self.assertEqual(r.status_code, 200, r.text)
        after = self.path.read_text().splitlines()
        changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
        self.assertEqual(len(before), len(after))
        self.assertEqual(changed, [2])  # header + q01, then q02
        self.assertTrue(after[2].endswith("reviewed by the author 2026-12-01"))

    def test_unchanged_save_keeps_the_file_identical(self):
        before = self.path.read_bytes()
        sha = self.client.get("/api/gold").json()["sha256"]
        self.assertEqual(self.edit(sha).status_code, 200)
        self.assertEqual(self.path.read_bytes(), before)

    def test_refuses_stale_page_and_bad_values(self):
        self.assertEqual(self.edit("0" * 64).status_code, 409)
        sha = self.client.get("/api/gold").json()["sha256"]
        self.assertEqual(self.edit(sha, compare="fuzzy").status_code, 422)
        self.assertEqual(self.edit(sha, reference_cypher=" ").status_code, 422)

    def test_add_and_remove(self):
        sha = self.client.get("/api/gold").json()["sha256"]
        body = {"template": "lookup", "question": "Which suppliers ship from Busan?", "compare": "set",
                "reference_cypher": "MATCH (s:Supplier) RETURN s.supplier_basename AS company", "status": "drafted"}
        r = self.client.post("/api/gold", json={**body, "sha256": sha})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["question"]["id"], "q36")
        sha = r.json()["sha256"]
        r = self.client.request("DELETE", "/api/gold/q02", json={"sha256": sha})
        self.assertEqual(r.status_code, 200, r.text)
        ids = [q["id"] for q in self.client.get("/api/gold").json()["questions"]]
        self.assertNotIn("q02", ids)
        self.assertEqual((ids[0], ids[1], ids[-1], len(ids)), ("q01", "q03", "q36", 35))  # no renumbering
        r = self.client.post("/api/gold", json={**body, "sha256": self.client.get("/api/gold").json()["sha256"]})
        self.assertEqual(r.json()["question"]["id"], "q37")  # the removed q02 is not handed out again
        self.assertIn(b"\r\n", self.path.read_bytes())

    def test_locked_once_evaluation_runs_used_it(self):
        self.manifest.write_text("run_id,set\nask-1,ask_gold\n")
        d = self.client.get("/api/gold").json()
        self.assertEqual(d["evaluation_runs"], 1)
        self.assertEqual(self.edit(d["sha256"]).status_code, 409)
        self.assertEqual(self.client.request("DELETE", "/api/gold/q01", json={"sha256": d["sha256"]}).status_code, 409)


if __name__ == "__main__":
    unittest.main()
