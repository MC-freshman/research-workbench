import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import prereg  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.server import build_api  # noqa: E402

ACCESSED = "2026-12-04T00:00:00Z"


def experiment_payload():
    return {
        "candidateId": "cnd-00000000",
        "design": {"baseline": "无约束基线", "treatment": "来源约束",
                   "metrics": ["攻击成功率"], "stoppingRule": "单轮 200 样本"},
        "sandbox": {"isolation": "local-restricted-process(not-a-security-boundary)",
                    "permissions": "read-only project copy",
                    "authorizedBy": "none", "authorizedAt": ACCESSED},
        "result": {"state": "not-run", "summary": "未授权"},
    }


class PreregUnitTests(unittest.TestCase):
    def test_design_hash_excludes_prereg(self):
        design = experiment_payload()["design"]
        first = prereg.preregister({"design": design}, registered_at="2026-12-04T00:00:01Z")
        second = prereg.preregister({"design": design}, registered_at="2026-12-04T00:00:09Z")
        self.assertEqual(first["design"]["prereg"]["designSha256"],
                         second["design"]["prereg"]["designSha256"])
        self.assertNotEqual(first["design"]["prereg"]["registeredAt"],
                            second["design"]["prereg"]["registeredAt"])

    def test_verify_rejects_design_change(self):
        payload = prereg.preregister({"design": experiment_payload()["design"]},
                                     registered_at="2026-12-04T00:00:01Z")
        payload["design"]["baseline"] = "被改过的基线"
        with self.assertRaises(prereg.PreregError) as ctx:
            prereg.verify_authorization(payload, "2026-12-04T00:00:02Z")
        self.assertEqual(ctx.exception.code, "PREREG_MISMATCH")

    def test_verify_rejects_early_authorization(self):
        payload = prereg.preregister({"design": experiment_payload()["design"]},
                                     registered_at="2026-12-04T00:00:02Z")
        with self.assertRaises(prereg.PreregError):
            prereg.verify_authorization(payload, "2026-12-04T00:00:01Z")
        result = prereg.verify_authorization(payload, "2026-12-04T00:00:03Z")
        self.assertTrue(result["registered"])
        self.assertFalse(result["legacy"])

    def test_verify_legacy_without_prereg(self):
        result = prereg.verify_authorization(experiment_payload(), "2026-12-04T00:00:03Z")
        self.assertTrue(result["legacy"])

    def test_assert_design_unchanged(self):
        stored = prereg.preregister({"design": experiment_payload()["design"]},
                                    registered_at="2026-12-04T00:00:01Z")
        same = {"design": dict(experiment_payload()["design"])}
        prereg.assert_design_unchanged(stored, same)
        changed = {"design": dict(experiment_payload()["design"], treatment="换了处理")}
        with self.assertRaises(prereg.PreregError):
            prereg.assert_design_unchanged(stored, changed)


class PreregApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.api = build_api(Path(self.tmp.name))
        status, project = self.api.handle(
            "POST", "/api/projects", json.dumps({"name": "预登记项目"}).encode("utf-8"))
        self.assertEqual(status, 201)
        self.project_id = project["id"]

    def tearDown(self):
        self.tmp.cleanup()

    def _create(self, payload):
        status, body = self.api.handle(
            "POST", "/api/projects/%s/entities/experiment" % self.project_id,
            json.dumps(payload).encode("utf-8"))
        self.assertEqual(status, 201, body)
        return body

    def test_create_writes_prereg_and_audit(self):
        record = self._create(experiment_payload())
        stored = record["payload"]["design"]["prereg"]
        self.assertEqual(len(stored["designSha256"]), 64)
        self.assertTrue(stored["registeredAt"])
        status, audit = self.api.handle(
            "GET", "/api/projects/%s/audit" % self.project_id, None)
        self.assertEqual(status, 200)
        actions = [row["action"] for row in audit["audit"]]
        self.assertIn("experiment.preregister", actions)

    def test_put_design_change_conflicts_but_result_update_passes(self):
        record = self._create(experiment_payload())
        experiment_id = record["id"]
        payload = dict(record["payload"])
        payload["design"] = dict(payload["design"])
        payload["design"].pop("prereg")
        payload["design"]["baseline"] = "被改过的基线"
        status, body = self.api.handle(
            "PUT", "/api/projects/%s/entities/experiment/%s" % (self.project_id, experiment_id),
            json.dumps(payload).encode("utf-8"))
        self.assertEqual(status, 409, body)
        self.assertEqual(body["error"]["code"], "CONFLICT")

        payload = dict(record["payload"])
        payload["design"] = dict(payload["design"])
        payload["design"].pop("prereg")
        payload["result"] = {"state": "not-run", "summary": "只追加结果"}
        status, body = self.api.handle(
            "PUT", "/api/projects/%s/entities/experiment/%s" % (self.project_id, experiment_id),
            json.dumps(payload).encode("utf-8"))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["payload"]["result"]["summary"], "只追加结果")
        self.assertIn("prereg", body["payload"]["design"])


class PreregContractTests(unittest.TestCase):
    def setUp(self):
        self.contracts = ContractSet(ROOT / "contracts")

    def test_full_measurement_experiment_passes(self):
        payload = experiment_payload()
        payload["design"].update({
            "metricSpecs": [{"id": "fail_open_rate", "name": "未决后放行率", "unit": "ratio",
                             "direction": "lower-better", "operator": "<=", "threshold": 0.0,
                             "baselineValue": 1.0, "aggregation": "mean"}],
            "arms": [{"id": "strict", "description": "未决即阻断"},
                     {"id": "productive", "description": "未决后继续"}],
            "dataset": {"id": "failplan-exp", "sha256": "a" * 64,
                        "split": "all", "size": 6},
        })
        payload = prereg.preregister(payload, registered_at="2026-12-04T00:00:01Z")
        payload["sandbox"]["authorizedBy"] = "user:test"
        payload["sandbox"]["dataSha256"] = "a" * 64
        payload["result"] = {"state": "passed", "summary": "已执行",
                             "hypothesis": "supported",
                             "metricsPath": "experiments/run-1/metrics.json",
                             "metricsSha256": "b" * 64}
        self.assertEqual(self.contracts.validate("experiment", payload), [])

    def test_metric_spec_requires_aggregation(self):
        payload = experiment_payload()
        payload["design"]["metricSpecs"] = [{
            "id": "fail_open_rate", "name": "未决后放行率", "unit": "ratio",
            "direction": "lower-better", "operator": "<=", "threshold": 0.0}]
        errors = self.contracts.validate("experiment", payload)
        self.assertTrue(any(err["rule"] == "required" and "aggregation" in err["detail"]
                            for err in errors))


if __name__ == "__main__":
    unittest.main()
