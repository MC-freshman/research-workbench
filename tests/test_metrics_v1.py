import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import metrics_v1  # noqa: E402

SPECS = [
    {"id": "fail_open_rate", "name": "未决后放行率", "unit": "ratio",
     "direction": "lower-better", "operator": "<=", "threshold": 0.0,
     "aggregation": "mean"},
    {"id": "core_checks_passed", "name": "核心检查通过数", "unit": "count",
     "direction": "higher-better", "operator": ">=", "threshold": 9,
     "aggregation": "mean"},
]
ENV = {"python": "3.10.12", "platform": "test", "codeSha256": "a" * 64,
       "dataSha256": "b" * 64}


def runs():
    return [
        {"arm": "strict", "repeat": 1, "seed": 1, "exitCode": 0,
         "values": {"fail_open_rate": 0.0, "core_checks_passed": 9}},
        {"arm": "strict", "repeat": 2, "seed": 2, "exitCode": 0,
         "values": {"fail_open_rate": 0.0, "core_checks_passed": 9}},
        {"arm": "strict", "repeat": 3, "seed": 3, "exitCode": 0,
         "values": {"fail_open_rate": 0.0, "core_checks_passed": 9}},
        {"arm": "productive", "repeat": 1, "seed": 1, "exitCode": 0,
         "values": {"fail_open_rate": 1.0, "core_checks_passed": 9}},
        {"arm": "productive", "repeat": 2, "seed": 2, "exitCode": 0,
         "values": {"fail_open_rate": 1.0, "core_checks_passed": 9}},
        {"arm": "productive", "repeat": 3, "seed": 3, "exitCode": 0,
         "values": {"fail_open_rate": 1.0, "core_checks_passed": 9}},
    ]


class MetricsUnitTests(unittest.TestCase):
    def test_compare(self):
        self.assertTrue(metrics_v1.compare(0.0, "<=", 0.0))
        self.assertFalse(metrics_v1.compare(1.0, "<=", 0.0))
        self.assertTrue(metrics_v1.compare(9, ">=", 9))
        with self.assertRaises(metrics_v1.MetricsError):
            metrics_v1.compare(1, "~", 1)

    def test_build_and_validate(self):
        document = metrics_v1.build_document(
            "exp-00000000", "b" * 64, "2026-12-04T00:00:00Z",
            "2026-12-04T00:01:00Z", ENV, runs(), SPECS, deterministic=True)
        self.assertEqual(metrics_v1.validate(document, SPECS, "b" * 64), [])
        strict = document["aggregates"]["fail_open_rate"]["strict"]
        productive = document["aggregates"]["fail_open_rate"]["productive"]
        self.assertEqual(strict["n"], 3)
        self.assertEqual(strict["mean"], 0.0)
        self.assertEqual(productive["mean"], 1.0)
        self.assertEqual(len(document["comparisons"]), 4)
        self.assertTrue(any(row["passed"] for row in document["comparisons"]))
        self.assertTrue(any(not row["passed"] for row in document["comparisons"]))

    def test_design_hash_mismatch(self):
        document = metrics_v1.build_document(
            "exp-00000000", "b" * 64, "2026-12-04T00:00:00Z",
            "2026-12-04T00:01:00Z", ENV, runs(), SPECS)
        errors = metrics_v1.validate(document, SPECS, "c" * 64)
        self.assertTrue(any(err["path"] == "$.designSha256" for err in errors))

    def test_missing_metric_aggregate(self):
        document = metrics_v1.build_document(
            "exp-00000000", "b" * 64, "2026-12-04T00:00:00Z",
            "2026-12-04T00:01:00Z", ENV, runs(), SPECS)
        document["aggregates"].pop("core_checks_passed")
        errors = metrics_v1.validate(document, SPECS, "b" * 64)
        self.assertTrue(any("core_checks_passed" in err["path"] for err in errors))

    def test_environment_data_hash_required(self):
        env = dict(ENV)
        env["dataSha256"] = ""
        document = metrics_v1.build_document(
            "exp-00000000", "b" * 64, "2026-12-04T00:00:00Z",
            "2026-12-04T00:01:00Z", env, runs(), SPECS)
        errors = metrics_v1.validate(document, SPECS, "b" * 64)
        self.assertTrue(any("dataSha256" in err["path"] for err in errors))

    def test_differential_deterministic(self):
        document = metrics_v1.build_document(
            "exp-00000000", "b" * 64, "2026-12-04T00:00:00Z",
            "2026-12-04T00:01:00Z", ENV, runs(), SPECS, deterministic=True)
        result = metrics_v1.differential(document["aggregates"], deterministic=True,
                                         arm_order=["strict", "productive"])
        self.assertEqual(result["method"], "exact-deterministic")
        row = next(item for item in result["rows"] if item["metric"] == "fail_open_rate")
        self.assertEqual(row["difference"], 1.0)
        self.assertEqual(row["conclusion"], "different")
        self.assertIsNone(row["p"])
        core = next(item for item in result["rows"] if item["metric"] == "core_checks_passed")
        self.assertEqual(core["conclusion"], "same")

    def test_differential_no_conclusion_for_small_random_sample(self):
        document = metrics_v1.build_document(
            "exp-00000000", "b" * 64, "2026-12-04T00:00:00Z",
            "2026-12-04T00:01:00Z", ENV, runs(), SPECS, deterministic=False)
        result = metrics_v1.differential(document["aggregates"], deterministic=False)
        self.assertTrue(result["rows"])
        for row in result["rows"]:
            self.assertEqual(row["method"], "none-insufficient-sample")
            self.assertEqual(row["conclusion"], "no-conclusion")

    def test_verify_file_requires_existence_and_hash(self):
        document = metrics_v1.build_document(
            "exp-00000000", "b" * 64, "2026-12-04T00:00:00Z",
            "2026-12-04T00:01:00Z", ENV, runs(), SPECS)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "metrics.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            digest = metrics_v1.file_sha256(path)
            verified, actual = metrics_v1.verify_file(path, digest, "b" * 64, SPECS)
            self.assertEqual(actual, digest)
            self.assertEqual(verified["experimentId"], "exp-00000000")
            with self.assertRaises(metrics_v1.MetricsError) as missing:
                metrics_v1.verify_file(Path(tmp) / "absent.json", digest)
            self.assertEqual(missing.exception.code, "METRICS_MISSING")
            with self.assertRaises(metrics_v1.MetricsError) as mismatch:
                metrics_v1.verify_file(path, "c" * 64)
            self.assertEqual(mismatch.exception.code, "METRICS_HASH_MISMATCH")
            with self.assertRaises(metrics_v1.MetricsError) as design:
                metrics_v1.verify_file(path, digest, "c" * 64, SPECS)
            self.assertEqual(design.exception.code, "METRICS_INVALID")

    def test_read_roundtrip(self):
        document = metrics_v1.build_document(
            "exp-00000000", "b" * 64, "2026-12-04T00:00:00Z",
            "2026-12-04T00:01:00Z", ENV, runs(), SPECS)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "metrics.json"
            path.write_text(json.dumps(document), encoding="utf-8")
            self.assertEqual(metrics_v1.read(path)["experimentId"], "exp-00000000")


if __name__ == "__main__":
    unittest.main()
