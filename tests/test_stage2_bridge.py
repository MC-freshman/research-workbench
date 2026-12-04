"""P7：阶段二候选与差异接桥；未接桥的调用点必须停住，不得降级。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import checkpoint  # noqa: E402
from app import stage2  # noqa: E402
from app.bridge import BridgePending  # noqa: E402
from app.bridge_store import BridgeStore  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.stage2 import Stage2Error, run_stage2  # noqa: E402
from app.store import ProjectStore  # noqa: E402

CANDIDATE = {
    "problemStatement": "验证提示注入防御中工具权限与用户意图的绑定效果。",
    "searchQuery": "prompt injection tool permission binding",
    "contributionType": "method",
    "falsifiableHypothesis": "绑定工具权限后攻击成功率相比基线下降至少 50%。",
    "successCriteria": ["攻击成功率下降 50% 以上"],
    "failureCriteria": ["攻击成功率无显著变化"],
    "ccfTarget": {"minRank": "B", "venues": ["USENIX Security"], "rationale": "系统安全方向"},
    "risks": ["评测集偏差"],
}
NEIGHBORS = {
    "query": "prompt injection",
    "neighbors": [{"neighborId": "nb-1", "title": "Prior Work", "source": "arxiv",
                   "year": 2023, "venue": "arXiv", "abstract": "A prior defense."}],
    "sources": [{"source": "arxiv", "status": "ok", "error": None}],
    "insufficient": False,
}
DIFF = {
    "rows": [{"neighborId": "nb-1", "difference": "威胁模型不同", "risk": "low",
              "evidence": "摘要只覆盖单轮注入"}],
    "overallRisk": "low",
    "summary": "仅部分重合",
}


class Stage2BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "projects"
        self.data_dir.mkdir(parents=True)
        self.store = ProjectStore(self.data_dir, ContractSet(ROOT / "contracts"))
        self.pid = self.store.create_project("阶段二桥接")["id"]
        self.gap = self.store.create_entity(self.pid, "gap", {
            "statement": "缺少工具权限绑定的对照评测", "regionType": "measurement-gap",
            "confidence": 0.5, "priority": 40.0, "status": "approved"})
        self.run_id = "s2-bridge-test"
        self.bridge = BridgeStore(self.data_dir, self.pid, self.run_id)

    def tearDown(self):
        self.tmp.cleanup()

    def _patches(self):
        return [mock.patch.object(stage2.neighbor_search, "find_neighbors",
                                  return_value=NEIGHBORS)]

    def _run(self, resume=False):
        patches = self._patches()
        for patch in patches:
            patch.start()
        self.addCleanup(lambda: [patch.stop() for patch in patches])
        return run_stage2(self.pid, gap_id=self.gap["id"], data_dir=self.data_dir,
                          max_neighbors=1, llm_mode="bridge", run_id=self.run_id,
                          resume=resume)

    def test_candidate_and_diff_pause_then_unbridged_stops(self):
        with self.assertRaises(BridgePending) as ctx:
            self._run()
        cp = checkpoint.load(self.store, self.pid, self.run_id, "stage2")
        self.assertEqual(cp["gapId"], self.gap["id"])
        self.assertNotIn("candidateId", cp)
        self.assertEqual(self.bridge.get_task(ctx.exception.task_id)["callSite"],
                         "build_candidate")

        self.assertEqual(self.bridge.submit_result(ctx.exception.task_id, CANDIDATE)["status"],
                         "accepted")
        with self.assertRaises(BridgePending) as diff_ctx:
            self._run(resume=True)
        self.assertNotEqual(diff_ctx.exception.task_id, ctx.exception.task_id)
        self.assertEqual(self.bridge.get_task(diff_ctx.exception.task_id)["callSite"],
                         "build_diff_table")
        candidates = self.store.list_entities(self.pid, "candidate")
        self.assertEqual(len(candidates), 1)
        cp = checkpoint.load(self.store, self.pid, self.run_id, "stage2")
        self.assertEqual(cp["candidateId"], candidates[0]["id"])
        self.assertNotIn("diff", cp)

        self.assertEqual(self.bridge.submit_result(diff_ctx.exception.task_id, DIFF)["status"],
                         "accepted")
        with self.assertRaises(Stage2Error) as stop:
            self._run(resume=True)
        self.assertIn("not bridged", str(stop.exception))
        cp = checkpoint.load(self.store, self.pid, self.run_id, "stage2")
        self.assertIn("diff", cp)
        self.assertNotIn("redteam", cp)
        self.assertEqual(cp["diff"]["overallRisk"], "medium")


if __name__ == "__main__":
    unittest.main()
