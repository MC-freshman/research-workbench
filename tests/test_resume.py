import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import checkpoint  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.stage1 import run as run_stage1  # noqa: E402
from app.stage2 import run_stage2  # noqa: E402
from app.store import ProjectStore  # noqa: E402


class ResumeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "projects"
        self.data_dir.mkdir(parents=True)
        self.store = ProjectStore(self.data_dir, ContractSet(ROOT / "contracts"))
        self.project = self.store.create_project("续跑测试")
        self.pid = self.project["id"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_stage1_resume_skips_done_paper_without_network(self):
        source = self.store.create_entity(self.pid, "source", {
            "kind": "bibliographic", "title": "arXiv", "retrievedAt": "2026-12-03T00:00:00Z"})
        paper = self.store.create_entity(self.pid, "paper", {
            "title": "Done Paper", "sourceId": source["id"], "ccfRank": "unknown",
            "paperType": "unknown", "fullTextStatus": "parsed", "peerReviewed": False})
        entry = {"arxivId": "2401.00001", "title": "Done Paper", "authors": [],
                 "published": "2024-01-01", "absUrl": "http://arxiv.org/abs/2401.00001",
                 "abstract": "A", "categories": ["cs.CR"]}
        checkpoint.save(self.store, self.pid, {
            "stage": "stage1", "runId": "s1-test", "topic": "prompt injection",
            "complete": False, "sourceId": source["id"],
            "search": {"query": "all:prompt", "total": 1, "url": "http://arxiv.org"},
            "entries": [entry],
            "papers": {"2401.00001": {"paperId": paper["id"], "status": "done", "claimIds": []}},
            "gapIds": [], "usage": {}, "extraction": {}, "warnings": [],
        })
        before_papers = len(self.store.list_entities(self.pid, "paper", limit=500))
        before_claims = len(self.store.list_entities(self.pid, "claim", limit=500))
        summary = run_stage1(self.pid, "prompt injection", data_dir=self.data_dir,
                             use_llm=False, resume=True, run_id="s1-test")
        self.assertTrue(summary["resumed"])
        self.assertEqual(summary["runId"], "s1-test")
        self.assertEqual(len(summary["papers"]), 1)
        self.assertEqual(len(self.store.list_entities(self.pid, "paper", limit=500)), before_papers)
        self.assertEqual(len(self.store.list_entities(self.pid, "claim", limit=500)), before_claims)
        saved = checkpoint.load(self.store, self.pid, "s1-test", "stage1")
        self.assertTrue(saved["complete"])

    def test_stage2_resume_reuses_steps_and_entities(self):
        gap = self.store.create_entity(self.pid, "gap", {
            "statement": "缺少跨模型评测", "regionType": "measurement-gap",
            "confidence": 0.5, "priority": 40.0, "status": "approved"})
        candidate = self.store.create_entity(self.pid, "candidate", {
            "gapId": gap["id"], "problemStatement": "验证提示注入防御",
            "falsifiableHypothesis": "攻击成功率低于 20%", "contributionType": "method",
            "successCriteria": ["下降"], "failureCriteria": ["无变化"],
            "ccfTarget": {"minRank": "B", "venues": ["USENIX Security"], "rationale": "系统安全",
                          "catalogId": "ccf-seed", "catalogVersion": "7th-seed"},
            "status": "screened", "nearestNeighborIds": []})
        design = {"baseline": "无防御", "treatment": "过滤器", "metrics": ["攻击成功率"],
                  "stoppingRule": "跑 3 次"}
        experiment = self.store.create_entity(self.pid, "experiment", {
            "candidateId": candidate["id"], "design": design,
            "sandbox": {"isolation": "local-restricted-process(not-a-security-boundary)"},
            "result": {"state": "not-run", "summary": "未授权"}})
        decision = self.store.create_entity(self.pid, "decision", {
            "candidateId": candidate["id"], "experimentId": experiment["id"],
            "verdict": "augment", "rationale": "实验未执行"})
        neighbors = {"query": "prompt injection",
                     "neighbors": [{"neighborId": "nb-1", "title": "Prior", "source": "arxiv",
                                    "year": 2023, "venue": "arXiv"}],
                     "sources": [{"source": "arxiv", "status": "ok", "error": None}],
                     "insufficient": False}
        diff = {"rows": [{"neighborId": "nb-1", "title": "Prior", "source": "arxiv",
                          "year": 2023, "venue": "arXiv", "risk": "medium",
                          "difference": "数据集不同", "evidence": "摘要",
                          "compareLevel": "abstract-only"}],
                "overallRisk": "medium", "compareLevel": "abstract-only",
                "raisedCount": 0, "summary": "部分重合"}
        redteam = {"blocking": [], "overclaims": [], "demoted": [], "checkedDimensions": ["新颖性"]}
        ccf = {"rank": "unknown", "venues": [], "shortfalls": ["目录不全"],
               "rationale": "预印本", "catalogVersion": "seed"}
        checkpoint.save(self.store, self.pid, {
            "stage": "stage2", "runId": "s2-test", "complete": False,
            "gapId": gap["id"], "candidateId": candidate["id"],
            "searchQuery": "prompt injection", "neighbors": neighbors,
            "diff": diff, "redteam": redteam, "ccf": ccf,
            "design": design, "designNotes": "设计说明",
            "experimentId": experiment["id"], "decisionId": decision["id"],
            "warnings": [],
        })
        before = self.store.stats(self.pid)
        summary = run_stage2(self.pid, gap_id=gap["id"], data_dir=self.data_dir,
                             resume=True, run_id="s2-test")
        self.assertTrue(summary["resumed"])
        self.assertEqual(summary["runId"], "s2-test")
        self.assertEqual(summary["candidateId"], candidate["id"])
        self.assertEqual(summary["experimentId"], experiment["id"])
        self.assertEqual(summary["decisionId"], decision["id"])
        after = self.store.stats(self.pid)
        self.assertEqual(after["total"], before["total"])
        self.assertEqual(after["byType"], before["byType"])
        saved = checkpoint.load(self.store, self.pid, "s2-test", "stage2")
        self.assertTrue(saved["complete"])


class CheckpointUnitTests(unittest.TestCase):
    def test_new_run_id_prefixes(self):
        self.assertTrue(checkpoint.new_run_id("stage1").startswith("s1-"))
        self.assertTrue(checkpoint.new_run_id("stage2").startswith("s2-"))


if __name__ == "__main__":
    unittest.main()
