import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import handoff, stage2  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.store import ProjectStore  # noqa: E402

ACCESSED = "2026-12-04T00:00:00Z"


def experiment_payload(result):
    return {"payload": {
        "design": {"baseline": "b", "treatment": "t", "metrics": ["m"],
                   "stoppingRule": "s",
                   "prereg": {"registeredAt": "2026-12-04T00:00:00Z",
                              "designSha256": "a" * 64}},
        "result": result,
    }}


def screened_gap():
    return {"payload": {"status": "screened", "protocolId": "sp-20261204-01",
                        "screeningLogId": "sp-20261204-01"}}


class DecisionGateTests(unittest.TestCase):
    def test_prereg_not_run_augment(self):
        verdict, _ = stage2._decision({}, experiment_payload({"state": "not-run"}),
                                      {"blocking": []}, {"rank": "B"})
        self.assertEqual(verdict, "augment")

    def test_prereg_failed_stop(self):
        verdict, _ = stage2._decision({}, experiment_payload({"state": "failed"}),
                                      {"blocking": []}, {"rank": "B"})
        self.assertEqual(verdict, "stop")

    def test_prereg_missing_metrics_stop(self):
        verdict, _ = stage2._decision(
            {}, experiment_payload({"state": "passed", "hypothesis": "supported"}),
            {"blocking": []}, {"rank": "B"}, gap=screened_gap())
        self.assertEqual(verdict, "stop")

    def test_prereg_refuted_revise(self):
        result = {"state": "passed", "metricsPath": "run/metrics.json",
                  "metricsSha256": "b" * 64, "hypothesis": "refuted"}
        verdict, _ = stage2._decision({}, experiment_payload(result),
                                      {"blocking": []}, {"rank": "B"}, gap=screened_gap())
        self.assertEqual(verdict, "revise")

    def test_prereg_c1_missing_augment(self):
        result = {"state": "passed", "metricsPath": "run/metrics.json",
                  "metricsSha256": "b" * 64, "hypothesis": "supported"}
        verdict, _ = stage2._decision(
            {}, experiment_payload(result), {"blocking": []}, {"rank": "B"},
            gap={"payload": {"status": "approved"}})
        self.assertEqual(verdict, "augment")

    def test_prereg_c1_and_c2_proceed(self):
        result = {"state": "passed", "metricsPath": "run/metrics.json",
                  "metricsSha256": "b" * 64, "hypothesis": "supported"}
        verdict, rationale = stage2._decision(
            {}, experiment_payload(result), {"blocking": []}, {"rank": "B"},
            gap=screened_gap(),
            metrics={"comparisons": [{"metric": "fail_open_rate", "arm": "strict",
                                      "observed": 0.0, "operator": "<=",
                                      "threshold": 0.0}]})
        self.assertEqual(verdict, "proceed")
        self.assertIn("fail_open_rate", rationale)

    def test_unpreregistered_exit_zero_is_not_a_conclusion(self):
        experiment = {"payload": {"design": {"baseline": "b", "treatment": "t",
                                             "metrics": ["m"], "stoppingRule": "s"},
                                  "result": {"state": "passed"}}}
        verdict, rationale = stage2._decision({}, experiment, {"blocking": []},
                                              {"rank": "B"})
        self.assertEqual(verdict, "augment")
        self.assertIn("不构成", rationale)

    def test_c1_c2_sections_state_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            lines = stage2._c1_c2_sections(
                Path(tmp), "prj-aaaaaaaa",
                {"payload": {"status": "approved"}},
                experiment_payload({"state": "passed"}))
            text = "\n".join(lines)
            self.assertIn("## C1 空白证据", text)
            self.assertIn("C1 未成立", text)
            self.assertIn("## C2 测量证据", text)
            self.assertIn("C2 未成立", text)


class HandoffCaveatTests(unittest.TestCase):
    def test_c1_c2_caveats(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ProjectStore(Path(tmp), ContractSet(ROOT / "contracts"))
            project = store.create_project("交接 caveat")
            pid = project["id"]
            gap = store.create_entity(pid, "gap", {
                "statement": "空白", "regionType": "uncovered", "confidence": 0.5,
                "searchBoundary": {"queries": ["q"], "databases": ["arxiv"],
                                   "accessedAt": ACCESSED},
                "scores": {"novelty": 0.5, "feasibility": 0.5,
                           "impact": 0.5, "evidenceStrength": 0.3},
                "priority": 50, "status": "approved"})
            candidate = store.create_entity(pid, "candidate", {
                "gapId": gap["id"], "problemStatement": "候选", "contributionType": "method",
                "falsifiableHypothesis": "假设", "successCriteria": ["成功"],
                "failureCriteria": ["失败"],
                "ccfTarget": {"minRank": "B", "venues": ["USENIX Security"], "rationale": "r",
                              "catalogId": "ccf-seed", "catalogVersion": "7th-seed"},
                "status": "screened"})
            experiment = store.create_entity(pid, "experiment", {
                "candidateId": candidate["id"],
                "design": {"baseline": "b", "treatment": "t", "metrics": ["m"],
                           "stoppingRule": "s"},
                "sandbox": {"isolation": "local-restricted-process(not-a-security-boundary)",
                            "permissions": "read-only", "authorizedBy": "user:test",
                            "authorizedAt": ACCESSED},
                "result": {"state": "passed", "summary": "通过"}})
            decision = store.create_entity(pid, "decision", {
                "candidateId": candidate["id"], "experimentId": experiment["id"],
                "verdict": "proceed", "rationale": "继续"})
            bundle = handoff.build_handoff(store, pid, decision["id"])
            text = " ".join(bundle["caveats"])
            self.assertIn("C1 未成立", text)
            self.assertIn("C2 未成立", text)
            self.assertFalse(bundle["checks"]["c1Established"])
            self.assertFalse(bundle["checks"]["c2Established"])


if __name__ == "__main__":
    unittest.main()
