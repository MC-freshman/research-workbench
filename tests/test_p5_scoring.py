import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import scoring, stage2  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.store import ProjectStore  # noqa: E402


def candidate(**overrides):
    payload = {
        "gapId": "gap-12345678",
        "problemStatement": "门控在未决时被当作通过",
        "contributionType": "method",
        "falsifiableHypothesis": "strict 策略能把未决后放行降到 0",
        "successCriteria": ["fail-open 为 0"],
        "failureCriteria": ["fail-open 仍大于 0"],
        "ccfTarget": {"minRank": "B", "venues": ["USENIX Security"],
                      "rationale": "方向匹配", "catalogId": "ccf-7th-2026",
                      "catalogVersion": "seed"},
        "status": "draft",
    }
    payload.update(overrides)
    return payload


def scored(value=0.7, rationale="有相邻工作与 claim 支撑", refs=None):
    return {"value": value, "rationale": rationale,
            "evidenceRefs": refs or ["clm-12345678"]}


class FakeClient:
    def __init__(self, payload):
        self.payload = payload

    def complete_json(self, *args, **kwargs):
        return self.payload, {"totalTokens": 1}


class P5ScoringTest(unittest.TestCase):
    def setUp(self):
        self.contracts = ContractSet(ROOT / "contracts")

    def test_candidate_accepts_eight_sourced_dimensions(self):
        scores = {name: scored() for name in scoring.ALLOWED_DIMENSIONS}
        self.assertEqual(self.contracts.validate("candidate", candidate(scores=scores)), [])

    def test_candidate_rejects_unsourced_dimensions(self):
        scores = {"evaluationSoundness": scored()}
        errors = self.contracts.validate("candidate", candidate(scores=scores))
        self.assertTrue(errors, "没有出处的第 9 维必须被拒绝")
        scores = {"impact": scored()}
        self.assertTrue(self.contracts.validate("candidate", candidate(scores=scores)))

    def test_scored_requires_rationale_and_evidence(self):
        bad = candidate(scores={"validity": {"value": 0.7, "evidenceRefs": ["clm-1"]}})
        self.assertTrue(self.contracts.validate("candidate", bad))
        bad = candidate(scores={"validity": {"value": 0.7, "rationale": "x",
                                            "evidenceRefs": []}})
        self.assertTrue(self.contracts.validate("candidate", bad))

    def test_normalize_scores_and_budget_cap(self):
        payload = {"scores": {name: scored(0.9) for name in scoring.ALLOWED_DIMENSIONS}}
        scores, _ = scoring.score_candidate(FakeClient(payload), candidate())
        self.assertEqual(set(scores), set(scoring.ALLOWED_DIMENSIONS))
        capped = scoring.apply_budget_cap(scores, {"includesBaselines": False,
                                                   "includesAblations": True})
        self.assertEqual(capped["feasibilityBudget"]["value"], 0.5)
        self.assertIn("截断", capped["feasibilityBudget"]["rationale"])
        kept = scoring.apply_budget_cap(scores, {"includesBaselines": True,
                                                 "includesAblations": True})
        self.assertEqual(kept["feasibilityBudget"]["value"], 0.9)

    def test_normalize_rejects_missing_rationale(self):
        payload = {"scores": {"validity": {"value": 0.5, "evidenceRefs": ["clm-1"]}}}
        with self.assertRaises(scoring.ScoringError):
            scoring.normalize_scores(payload, ["validity"])

    def test_budget_envelope_schema(self):
        design = {"baseline": "b", "treatment": "t", "metrics": ["m"],
                  "stoppingRule": "s",
                  "budget": {"includesBaselines": True, "includesAblations": False,
                             "maxGpuHours": 2.5, "maxApiCostUsd": 3,
                             "maxWallMinutes": 30}}
        payload = {"candidateId": "cnd-12345678", "design": design,
                   "sandbox": {"isolation": "local", "permissions": "none",
                               "authorizedBy": "u", "authorizedAt": "2026-12-04T00:00:00Z"},
                   "result": {"state": "not-run", "summary": "未运行"}}
        self.assertEqual(self.contracts.validate("experiment", payload), [])
        design["budget"]["maxGpuHours"] = -1
        self.assertTrue(self.contracts.validate("experiment", payload))


class Stage2ScoringWiringTests(unittest.TestCase):
    """P5 评分接主链：默认关闭，只有显式开关才发起模型调用。"""

    CANDIDATE = {
        "problemStatement": "验证门控未决是否被当作通过",
        "contributionType": "method",
        "falsifiableHypothesis": "strict 策略把未决后放行降到 0",
        "successCriteria": ["fail-open 为 0"],
        "failureCriteria": ["fail-open 仍大于 0"],
        "ccfTarget": {"minRank": "B", "venues": ["USENIX Security"],
                      "rationale": "方向匹配", "catalogId": "ccf-7th-2026",
                      "catalogVersion": "seed"},
        "risks": ["样本有限"],
        "status": "draft",
    }
    NEIGHBORS = {
        "query": "gate fail-open",
        "neighbors": [{"neighborId": "nb-1", "title": "Prior Work", "source": "arxiv",
                       "year": 2023, "venue": "arXiv", "abstract": "prior"}],
        "sources": [{"source": "arxiv", "status": "ok", "error": None}],
        "insufficient": False,
    }
    DIFF = {"rows": [{"neighborId": "nb-1", "title": "Prior Work", "source": "arxiv",
                      "year": 2023, "difference": "不同", "risk": "low",
                      "evidence": "摘要"}],
            "overallRisk": "low", "summary": "低重合"}
    REDTEAM = {"blocking": [], "overclaims": [], "checkedDimensions": ["novelty"]}
    CCF = {"rank": "B", "provisional": True, "venues": ["USENIX Security"],
           "rationale": "匹配", "shortfalls": [], "catalogId": "ccf-7th-2026",
           "catalogVersion": "seed"}
    DESIGN = {"baseline": "无门控", "treatment": "strict", "metrics": ["fail-open"],
              "stoppingRule": "跑 3 次", "repetitions": 1}

    class _Client:
        model = "mock"

    def _patches(self, calls):
        def fake_score(client, candidate_payload, diff=None, dimensions=None):
            calls.append("scored")
            return ({"validity": {"value": 0.6, "rationale": "有相邻工作对照",
                                  "evidenceRefs": [self._claim_id]}}, {})

        return [
            mock.patch.object(stage2.neighbor_search, "find_neighbors",
                              return_value=self.NEIGHBORS),
            mock.patch.object(stage2, "build_candidate",
                              return_value=(dict(self.CANDIDATE), "gate fail-open", {})),
            mock.patch.object(stage2, "build_diff_table", return_value=(self.DIFF, {})),
            mock.patch.object(stage2, "red_team", return_value=(self.REDTEAM, {})),
            mock.patch.object(stage2, "assess_ccf", return_value=(self.CCF, {})),
            mock.patch.object(stage2, "design_experiment",
                              return_value=(dict(self.DESIGN), "", {})),
            mock.patch.object(stage2, "score_candidate_fn", side_effect=fake_score),
            mock.patch.object(stage2, "ChatClient", new=lambda **kwargs: self._Client()),
        ]

    def _run(self, enabled, calls, run_id):
        patches = self._patches(calls)
        for patch in patches:
            patch.start()
        self.addCleanup(lambda: [patch.stop() for patch in patches])
        return stage2.run_stage2(self.pid, gap_id=self.gap["id"], data_dir=self.data_dir,
                                 max_neighbors=1, run_id=run_id,
                                 score_candidate=enabled)

    def test_default_off_and_explicit_on(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.data_dir = Path(tmp) / "projects"
            self.data_dir.mkdir(parents=True)
            store = ProjectStore(self.data_dir, ContractSet(ROOT / "contracts"))
            self.pid = store.create_project("P5 接线")["id"]
            self.gap = store.create_entity(self.pid, "gap", {
                "statement": "门控未决行为缺少对照", "regionType": "measurement-gap",
                "confidence": 0.5, "priority": 40.0, "status": "approved"})
            paper = store.create_entity(self.pid, "paper", {
                "title": "Gate study", "year": 2024, "fullTextStatus": "parsed"})
            claim = store.create_entity(self.pid, "claim", {
                "paperId": paper["id"], "text": "未决被当作通过", "kind": "result",
                "status": "unverified", "spanIds": []})
            self._claim_id = claim["id"]

            calls = []
            summary = self._run(False, calls, "s2-off")
            self.assertEqual(calls, [], "默认不得发起评分调用")
            self.assertIsNone(summary["candidateScores"])

            summary = self._run(True, calls, "s2-on")
            self.assertEqual(calls, ["scored"])
            self.assertIn("validity", summary["candidateScores"])
            candidate = store.get_entity(self.pid, "candidate", summary["candidateId"])
            self.assertIn("validity", candidate["payload"]["scores"])


if __name__ == "__main__":
    unittest.main()
