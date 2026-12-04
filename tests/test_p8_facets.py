"""P8 G1：facet 重组端点复用阶段二 facet 数据，零模型调用。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import checkpoint  # noqa: E402
from app.server import build_api  # noqa: E402

NEIGHBORS = {
    "query": "prompt injection defense",
    "rerankStatus": "ok",
    "neighbors": [
        {"neighborId": "nb-01", "title": "Prompt injection defense", "source": "openalex",
         "kind": "paper", "year": 2023, "venue": "USENIX Security", "distance": "near",
         "facetScore": 0.8,
         "facetBreakdown": {"purpose": 0.9, "mechanism": 0.8,
                            "evaluation": 0.2, "application": 0.1}},
        {"neighborId": "nb-02", "title": "Tool permission binding", "source": "arxiv",
         "kind": "paper", "year": 2024, "venue": "CCS", "distance": "far",
         "facetScore": 0.6,
         "facetBreakdown": {"purpose": 0.3, "mechanism": 0.9,
                            "evaluation": 0.2, "application": 0.1}},
        {"neighborId": "nb-03", "title": "Cross-domain access control", "source": "github",
         "kind": "repo", "year": 2024, "venue": "", "distance": "very-far",
         "facetScore": 0.3,
         "facetBreakdown": {"purpose": 0.2, "mechanism": 0.1,
                            "evaluation": 0.1, "application": 0.8}},
    ],
    "taxonomy": [
        {"distance": "near", "label": "近邻", "count": 1, "neighborIds": ["nb-01"]},
        {"distance": "far", "label": "远邻", "count": 1, "neighborIds": ["nb-02"]},
        {"distance": "very-far", "label": "跨域", "count": 1, "neighborIds": ["nb-03"]},
    ],
}


class P8FacetRecombineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = build_api(Path(self.tmp.name))
        self.pid = self.api.store.create_project("facet 重组")["id"]
        self.gap = self.api.store.create_entity(self.pid, "gap", {
            "statement": "缺少 facet 组合的对照评测", "regionType": "measurement-gap",
            "confidence": 0.5,
            "searchBoundary": {"queries": ["facet"], "databases": ["arxiv"],
                               "accessedAt": "2026-12-05T00:00:00Z"},
            "scores": {"novelty": 0.5, "feasibility": 0.5,
                       "impact": 0.5, "evidenceStrength": 0.4},
            "priority": 50.0, "status": "approved"})
        checkpoint.save(self.api.store, self.pid, {
            "stage": "stage2", "runId": "s2-facet01", "complete": True,
            "neighbors": NEIGHBORS})

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, method, path, body=None):
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        return self.api.handle(method, path, raw)

    def test_facets_read_latest_pool_without_new_grouping(self):
        status, payload = self.call(
            "GET", "/api/projects/%s/candidates/facets" % self.pid)
        self.assertEqual(status, 200)
        self.assertEqual(payload["runId"], "s2-facet01")
        self.assertEqual([row["neighborId"] for row in payload["neighbors"]],
                         ["nb-01", "nb-02", "nb-03"])
        self.assertEqual(payload["taxonomy"], NEIGHBORS["taxonomy"])
        self.assertEqual(payload["caveats"], [])

    def test_recombine_both_selections(self):
        status, payload = self.call(
            "POST", "/api/projects/%s/candidates/recombine" % self.pid,
            {"gapId": self.gap["id"], "purpose": ["nb-01"], "mechanism": ["nb-02"]})
        self.assertEqual(status, 201)
        self.assertEqual(payload["mode"], "both")
        candidate = payload["candidate"]["payload"]
        self.assertEqual(candidate["status"], "draft")
        self.assertEqual(candidate["gapId"], self.gap["id"])
        self.assertEqual(candidate["nearestNeighborIds"], ["nb-01", "nb-02"])
        self.assertEqual(candidate["ccfTarget"]["catalogId"],
                         self.api.domain.summary()["catalog"]["id"])
        self.assertIn("facet 重组", candidate["notes"])
        actions = [row["action"] for row in self.api.store.audit(self.pid, 20)]
        self.assertIn("candidate.recombine", actions)

    def test_recombine_auto_picks_diverse_facets(self):
        status, payload = self.call(
            "POST", "/api/projects/%s/candidates/recombine" % self.pid,
            {"gapId": self.gap["id"]})
        self.assertEqual(status, 201)
        self.assertEqual(payload["mode"], "auto-diverse")
        self.assertEqual(payload["selections"]["purpose"], ["nb-01"])
        self.assertEqual(payload["selections"]["mechanism"], ["nb-02"])

    def test_recombine_rejects_unknown_neighbor(self):
        status, payload = self.call(
            "POST", "/api/projects/%s/candidates/recombine" % self.pid,
            {"gapId": self.gap["id"], "purpose": ["nb-99"]})
        self.assertEqual(status, 422)
        self.assertEqual(payload["error"]["code"], "INVALID_SELECTION")

    def test_missing_pool_is_reported_not_faked(self):
        other = self.api.store.create_project("无阶段二")["id"]
        gap = self.api.store.create_entity(other, "gap", dict(self.gap["payload"]))
        status, payload = self.call(
            "GET", "/api/projects/%s/candidates/facets" % other)
        self.assertEqual(status, 200)
        self.assertIsNone(payload["runId"])
        self.assertTrue(payload["caveats"])
        status, payload = self.call(
            "POST", "/api/projects/%s/candidates/recombine" % other,
            {"gapId": gap["id"]})
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "NO_POOL")


if __name__ == "__main__":
    unittest.main()
