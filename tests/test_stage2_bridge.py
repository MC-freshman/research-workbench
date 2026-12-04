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
from app.stage2 import run_stage2  # noqa: E402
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
REDTEAM = {"blocking": [], "overclaims": [], "checkedDimensions": ["novelty", "evaluation"]}
CCF = {"rank": "B", "provisional": True, "venues": ["USENIX Security"],
       "rationale": "系统安全方向匹配", "shortfalls": ["实验规模有限"]}
DESIGN = {"baseline": "无权限绑定", "treatment": "绑定工具权限",
          "ablations": ["去掉意图绑定"], "metrics": ["攻击成功率"],
          "stoppingRule": "跑 3 次或达到阈值", "repetitions": 3,
          "threatModel": "单轮提示注入", "negativeTests": ["正常指令不阻断"],
          "scriptHint": "比较基线与处理的攻击成功率"}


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
                                  return_value=NEIGHBORS),
                mock.patch.object(stage2, "ChatClient",
                                  side_effect=AssertionError("bridge 模式不得创建 api 客户端"))]

    def _run(self, resume=False):
        patches = self._patches()
        for patch in patches:
            patch.start()
        self.addCleanup(lambda: [patch.stop() for patch in patches])
        return run_stage2(self.pid, gap_id=self.gap["id"], data_dir=self.data_dir,
                          max_neighbors=1, llm_mode="bridge", run_id=self.run_id,
                          resume=resume)

    def test_full_stage2_bridge_with_five_pauses(self):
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
        with self.assertRaises(BridgePending) as red_ctx:
            self._run(resume=True)
        self.assertEqual(self.bridge.get_task(red_ctx.exception.task_id)["callSite"], "red_team")
        self.assertEqual(self.bridge.submit_result(red_ctx.exception.task_id, REDTEAM)["status"],
                         "accepted")

        with self.assertRaises(BridgePending) as ccf_ctx:
            self._run(resume=True)
        self.assertEqual(self.bridge.get_task(ccf_ctx.exception.task_id)["callSite"], "assess_ccf")
        self.assertEqual(self.bridge.submit_result(ccf_ctx.exception.task_id, CCF)["status"],
                         "accepted")

        with self.assertRaises(BridgePending) as design_ctx:
            self._run(resume=True)
        self.assertEqual(self.bridge.get_task(design_ctx.exception.task_id)["callSite"],
                         "design_experiment")
        self.assertEqual(self.bridge.submit_result(design_ctx.exception.task_id, DESIGN)["status"],
                         "accepted")

        summary = self._run(resume=True)
        self.assertEqual(summary["llmMode"], "bridge")
        self.assertTrue(summary["bridgeStore"])
        self.assertEqual(summary["candidateId"], candidates[0]["id"])
        self.assertTrue(summary["experimentId"])
        self.assertTrue(summary["decisionId"])
        cp = checkpoint.load(self.store, self.pid, self.run_id, "stage2")
        self.assertTrue(cp["complete"])
        self.assertEqual(cp["diff"]["overallRisk"], "medium")
        self.assertEqual(len(self.store.list_entities(self.pid, "experiment")), 1)
        self.assertEqual(len(self.store.list_entities(self.pid, "decision")), 1)

    def test_search_v2_pauses_at_contribution(self):
        candidate = self.store.create_entity(self.pid, "candidate", {
            **CANDIDATE, "gapId": self.gap["id"], "status": "screened",
            "nearestNeighborIds": []})
        with self.assertRaises(BridgePending) as ctx:
            run_stage2(self.pid, candidate_id=candidate["id"], data_dir=self.data_dir,
                       search_v2=True, llm_mode="bridge", run_id="s2-searchv2")
        bridge = BridgeStore(self.data_dir, self.pid, "s2-searchv2")
        self.assertEqual(bridge.get_task(ctx.exception.task_id)["callSite"],
                         "contribution")


if __name__ == "__main__":
    unittest.main()
