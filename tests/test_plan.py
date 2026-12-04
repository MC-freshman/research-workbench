import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.contracts import ContractSet  # noqa: E402
from app.plan import build_plan, stage1_plan, stage2_plan  # noqa: E402
from app.stage1 import run as run_stage1  # noqa: E402
from app.stage2 import run_stage2  # noqa: E402
from app.store import ProjectStore  # noqa: E402


class PlanUnitTests(unittest.TestCase):
    def test_build_plan_sums_calls(self):
        plan = build_plan("stage1", "prj-x", {"topic": "t"}, [
            {"name": "a", "estimatedCalls": 2},
            {"name": "b", "estimatedCalls": 3},
        ], ["r.md"], ["network"])
        self.assertEqual(plan["estimatedCalls"], 5)
        self.assertEqual(plan["expectedArtifacts"], ["r.md"])
        self.assertIn("network", plan["riskyActions"])

    def test_stage_plans(self):
        first = stage1_plan("prj-x", "topic", "all:topic", 3, 10, 4, True)
        self.assertEqual(first["estimatedCalls"], 13)
        second = stage2_plan("prj-x", {"gapId": "gap-x"}, True)
        self.assertEqual(second["estimatedCalls"], 5)
        self.assertTrue(any("--dry-run" in note for note in first["notes"]))


class PlanDryRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "projects"
        self.data_dir.mkdir(parents=True)
        self.store = ProjectStore(self.data_dir, ContractSet(ROOT / "contracts"))
        self.project = self.store.create_project("计划测试")
        self.pid = self.project["id"]
        self.gap = self.store.create_entity(self.pid, "gap", {
            "statement": "缺少跨模型评测", "regionType": "measurement-gap",
            "confidence": 0.5, "priority": 40.0, "status": "approved",
        })

    def tearDown(self):
        self.tmp.cleanup()

    def test_stage1_dry_run_writes_plan_only(self):
        before = self.store.stats(self.pid)
        result = run_stage1(self.pid, "prompt injection", data_dir=self.data_dir,
                            max_papers=2, max_chunks=2, dry_run=True)
        self.assertEqual(result["status"], "dry-run")
        self.assertEqual(self.store.stats(self.pid), before)
        path = Path(result["planPath"])
        self.assertTrue(path.is_file())
        plan = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(plan["estimatedCalls"], 5)
        self.assertEqual(plan["stage"], "stage1")

    def test_stage2_dry_run_writes_plan_only(self):
        before = self.store.stats(self.pid)
        result = run_stage2(self.pid, gap_id=self.gap["id"], data_dir=self.data_dir,
                            dry_run=True)
        self.assertEqual(result["status"], "dry-run")
        self.assertEqual(self.store.stats(self.pid), before)
        path = Path(result["planPath"])
        self.assertTrue(path.is_file())
        plan = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(plan["estimatedCalls"], 5)
        self.assertTrue(any("not-a-security-boundary" in note for note in plan["notes"]))


if __name__ == "__main__":
    unittest.main()
