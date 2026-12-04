import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import metrics_v1, runner  # noqa: E402

DESIGN_SHA = "b" * 64
SPECS = [
    {"id": "fail_open_rate", "name": "未决后放行率", "unit": "ratio",
     "direction": "lower-better", "operator": ">=", "threshold": 0.0,
     "aggregation": "mean"},
    {"id": "core_checks_passed", "name": "核心检查通过数", "unit": "count",
     "direction": "higher-better", "operator": ">=", "threshold": 9,
     "aggregation": "mean"},
]

WRITE_METRICS = """
import json, os
from pathlib import Path
arm = os.environ["RESEARCH_ARM"]
repeat = int(os.environ["RESEARCH_REPEAT"])
values = {"fail_open_rate": 0.0 if arm == "strict" else 1.0,
          "core_checks_passed": 9}
Path(os.environ["RESEARCH_METRICS_PATH"]).write_text(
    json.dumps({"schema": "research-metrics/v1", "arm": arm,
                "repeat": repeat, "values": values}), encoding="utf-8")
"""


def design():
    return {
        "baseline": "无约束基线", "treatment": "来源约束", "metrics": ["说明性指标"],
        "stoppingRule": "固定重复", "repetitions": 3,
        "metricSpecs": SPECS,
        "arms": [{"id": "strict", "description": "未决即阻断"},
                 {"id": "productive", "description": "未决后继续"}],
        "dataset": {"id": "failplan-exp", "sha256": "a" * 64,
                    "split": "all", "size": 6},
        "prereg": {"registeredAt": "2026-12-04T00:00:00Z",
                   "designSha256": DESIGN_SHA, "deterministic": True},
    }


class RunnerArmsTests(unittest.TestCase):
    def _run(self, script_text):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        project = Path(tmp.name) / "prj-aaaaaaaa"
        project.mkdir()
        script = project / "experiments" / "measure.py"
        script.parent.mkdir()
        script.write_text(script_text, encoding="utf-8")
        result = runner.run_experiment(project, script, True, timeout=30,
                                       design=design(), experiment_id="exp-00000000",
                                       design_sha256=DESIGN_SHA,
                                       isolation="local", consent=True)
        return project, result

    def test_two_arms_three_repeats(self):
        project, result = self._run(WRITE_METRICS)
        self.assertEqual(result["state"], "passed", result)
        self.assertEqual(result["hypothesis"], "supported")
        self.assertEqual(len(result["runs"]), 6)
        self.assertEqual(result["metrics"]["aggregates"]["fail_open_rate"]["strict"]["n"], 3)
        self.assertEqual(result["metrics"]["aggregates"]["fail_open_rate"]["strict"]["mean"], 0.0)
        self.assertEqual(result["metrics"]["aggregates"]["fail_open_rate"]["productive"]["mean"], 1.0)
        self.assertEqual(len(result["metrics"]["comparisons"]), 4)
        errors = metrics_v1.validate(result["metrics"], SPECS, DESIGN_SHA)
        self.assertEqual(errors, [])
        metrics_path = Path(result["metricsPath"])
        self.assertTrue(metrics_path.is_file())
        self.assertEqual(len(result["metricsSha256"]), 64)
        self.assertTrue((project / "experiments").is_dir())
        self.assertTrue((Path(result["runDir"]) / "strict" / "1" / "metrics.json").is_file())
        self.assertTrue((Path(result["runDir"]) / "productive" / "3" / "stdout.log").is_file())

    def test_missing_metrics_fails(self):
        _, result = self._run("print('no metrics')\n")
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["hypothesis"], "inconclusive")
        self.assertTrue(all(row["state"] == "failed" for row in result["runs"]))
        self.assertTrue(result["metricsErrors"])

    def test_single_run_failure_does_not_abort_others(self):
        script = """
import json, os, sys
from pathlib import Path
arm = os.environ["RESEARCH_ARM"]
repeat = int(os.environ["RESEARCH_REPEAT"])
if arm == "productive" and repeat == 2:
    sys.exit(1)
values = {"fail_open_rate": 0.0 if arm == "strict" else 1.0,
          "core_checks_passed": 9}
Path(os.environ["RESEARCH_METRICS_PATH"]).write_text(
    json.dumps({"schema": "research-metrics/v1", "values": values}), encoding="utf-8")
"""
        _, result = self._run(script)
        self.assertEqual(result["state"], "failed")
        by_key = {(row["arm"], row["repeat"]): row for row in result["runs"]}
        self.assertEqual(by_key[("productive", 2)]["state"], "failed")
        self.assertEqual(sum(1 for row in result["runs"] if row["state"] == "passed"), 5)
        productive = result["metrics"]["aggregates"]["core_checks_passed"]["productive"]
        self.assertEqual(productive["n"], 2)


if __name__ == "__main__":
    unittest.main()
