import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.server import build_api  # noqa: E402

ACCESSED = "2026-12-03T00:00:00Z"


class EvidenceApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = build_api(Path(self.tmp.name))
        status, project = self._call("POST", "/api/projects", {"name": "证据链测试"})
        self.assertEqual(status, 201)
        self.pid = project["id"]

    def tearDown(self):
        self.tmp.cleanup()

    def _call(self, method, path, body=None):
        raw = json.dumps(body).encode("utf-8") if body is not None else None
        return self.api.handle(method, path, raw)

    def _create(self, entity_type, payload):
        status, record = self._call("POST", "/api/projects/%s/entities/%s" % (self.pid, entity_type),
                                    payload)
        self.assertEqual(status, 201, record)
        return record

    def _claim_fixture(self):
        source = self._create("source", {
            "kind": "bibliographic", "title": "arXiv 检索", "retrievedAt": ACCESSED,
            "access": "open", "trustTier": "preprint"})
        paper = self._create("paper", {
            "title": "Metadata Only Paper", "sourceId": source["id"], "ccfRank": "unknown",
            "paperType": "unknown", "fullTextStatus": "metadata-only", "peerReviewed": False})
        span = self._create("evidence_span", {
            "id": "spn-aaaaaaaa", "claimId": "clm-placeholder", "locator": {"page": 3},
            "quote": "existing defenses lack provenance", "sourceSha256": "a" * 64,
            "verified": True, "verifier": "test"})
        claim = self._create("claim", {
            "paperId": paper["id"], "text": "现有防御缺少来源约束。", "kind": "limitation",
            "status": "unverified", "spanIds": [span["id"], "spn-missing1"]})
        return claim, paper, source

    def test_claim_evidence_returns_spans_missing_and_caveats(self):
        claim, paper, source = self._claim_fixture()
        status, data = self._call("GET", "/api/projects/%s/claims/%s/evidence" % (
            self.pid, claim["id"]))
        self.assertEqual(status, 200)
        self.assertEqual(data["paper"]["id"], paper["id"])
        self.assertEqual(data["source"]["id"], source["id"])
        self.assertEqual(len(data["spans"]), 1)
        self.assertEqual(data["missingSpanIds"], ["spn-missing1"])
        self.assertIn("仅有元数据", " ".join(data["caveats"]))
        self.assertIn("未同行评审", " ".join(data["caveats"]))
        self.assertIn("spn-missing1", " ".join(data["caveats"]))

    def test_experiment_provenance_reports_not_run(self):
        gap = self._create("gap", {
            "statement": "缺少来源约束", "regionType": "uncovered", "confidence": 0.5,
            "searchBoundary": {"queries": ["q"], "databases": ["arxiv"], "accessedAt": ACCESSED},
            "scores": {"novelty": 0.5, "feasibility": 0.5, "impact": 0.5, "evidenceStrength": 0.3},
            "priority": 50, "status": "candidate"})
        candidate = self._create("candidate", {
            "gapId": gap["id"], "problemStatement": "增加来源约束",
            "contributionType": "method", "falsifiableHypothesis": "攻击率下降",
            "successCriteria": ["下降"], "failureCriteria": ["无变化"],
            "ccfTarget": {"minRank": "B", "venues": ["USENIX Security"],
                          "rationale": "系统安全", "catalogId": "ccf-seed",
                          "catalogVersion": "7th-seed"},
            "status": "screened"})
        experiment = self._create("experiment", {
            "candidateId": candidate["id"],
            "design": {"baseline": "无约束", "treatment": "来源约束",
                       "metrics": ["攻击成功率"], "stoppingRule": "单轮"},
            "sandbox": {"isolation": "local-restricted-process(not-a-security-boundary)",
                        "permissions": "read-only", "authorizedBy": "none",
                        "authorizedAt": ACCESSED},
            "result": {"state": "not-run", "summary": "未授权"}})
        status, data = self._call("GET", "/api/projects/%s/experiments/%s/provenance" % (
            self.pid, experiment["id"]))
        self.assertEqual(status, 200)
        self.assertEqual(data["result"]["state"], "not-run")
        self.assertEqual(data["candidateId"], candidate["id"])
        self.assertIn("未执行", " ".join(data["caveats"]))


if __name__ == "__main__":
    unittest.main()
