import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import scoring  # noqa: E402
from app.contracts import ContractSet  # noqa: E402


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


if __name__ == "__main__":
    unittest.main()
