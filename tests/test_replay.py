import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.contracts import ContractSet  # noqa: E402
from app.domain import DomainProfile  # noqa: E402
from app.replay import replay_project  # noqa: E402
from app.store import ProjectStore  # noqa: E402


class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name) / "projects"
        self.data_dir.mkdir(parents=True)
        contracts = ContractSet(ROOT / "contracts")
        self.store = ProjectStore(self.data_dir, contracts)
        self.domain = DomainProfile.load(ROOT / "domain" / "security-agent.json")
        self.project = self.store.create_project("回填测试")
        self.pid = self.project["id"]
        self.reports = self.data_dir / self.pid / "reports"
        self.reports.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _stage1(self):
        paper = self.store.create_entity(self.pid, "paper", {
            "title": "Prompt Injection Defense", "year": 2024,
            "fullTextStatus": "parsed", "ccfRank": "unknown",
        })
        claim = self.store.create_entity(self.pid, "claim", {
            "paperId": paper["id"], "text": "现有防御缺少评测", "kind": "limitation",
            "status": "unverified", "confidence": 0.7, "spanIds": [],
        })
        gap = self.store.create_entity(self.pid, "gap", {
            "statement": "缺少跨模型评测", "regionType": "measurement-gap",
            "confidence": 0.5, "priority": 40.0, "status": "candidate",
            "evidenceClaimIds": [claim["id"]], "notes": "仅 1 篇论文，证据不足",
        })
        summary = {
            "stage": "stage1", "projectId": self.pid, "topic": "prompt injection",
            "papers": [{"id": paper["id"], "title": "Prompt Injection Defense",
                        "fullTextStatus": "parsed"}],
            "claims": 1, "spans": 0,
            "gaps": [{"id": gap["id"], "statement": "缺少跨模型评测",
                      "regionType": "measurement-gap", "priority": 40.0}],
            "coverage": {"covered": 0, "partial": 0, "uncovered": 1},
            "warnings": [], "usage": {"total_tokens": 10},
            "arxiv": {"query": "prompt injection", "total": 1, "selected": 1},
        }
        path = self.reports / "stage1-20261203-000000.json"
        path.write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
        return path

    def _stage2(self):
        gap = self.store.create_entity(self.pid, "gap", {
            "statement": "缺少跨模型评测", "regionType": "measurement-gap",
            "confidence": 0.5, "priority": 40.0, "status": "approved",
        })
        candidate = self.store.create_entity(self.pid, "candidate", {
            "gapId": gap["id"], "problemStatement": "验证提示注入防御",
            "falsifiableHypothesis": "若防御有效，攻击成功率应低于 20%",
            "contributionType": "empirical", "ccfTarget": {"minRank": "B"},
            "status": "screened", "nearestNeighborIds": [],
        })
        experiment = self.store.create_entity(self.pid, "experiment", {
            "candidateId": candidate["id"],
            "design": {"baseline": "无防御", "treatment": "加入过滤器",
                       "metrics": ["攻击成功率"], "stoppingRule": "跑 3 次"},
            "sandbox": {"isolation": "local-restricted-process(not-a-security-boundary)"},
            "result": {"state": "not-run", "summary": "未授权"},
        })
        decision = self.store.create_entity(self.pid, "decision", {
            "candidateId": candidate["id"], "experimentId": experiment["id"],
            "verdict": "augment", "rationale": "实验未执行",
        })
        summary = {
            "stage": "stage2", "projectId": self.pid, "gapId": gap["id"],
            "candidateId": candidate["id"], "experimentId": experiment["id"],
            "decisionId": decision["id"], "searchQuery": "prompt injection",
            "sources": [{"source": "arxiv", "status": "ok", "error": None}],
            "neighbors": [{"neighborId": "nb-1", "title": "Prior Defense",
                           "source": "arxiv", "year": 2023, "venue": "arXiv"}],
            "insufficientNeighbors": False,
            "diff": {"rows": [{"neighborId": "nb-1", "title": "Prior Defense",
                               "source": "arxiv", "year": 2023, "venue": "arXiv",
                               "risk": "low", "difference": "数据集不同",
                               "evidence": "摘要"}],
                     "overallRisk": "low", "summary": "整体较低"},
            "redteam": {"blocking": [], "overclaims": [], "demoted": [],
                        "checkedDimensions": ["新颖性"]},
            "ccf": {"rank": "unknown", "venues": [], "shortfalls": ["目录不全"],
                    "rationale": "预印本", "catalogVersion": "seed"},
            "experiment": {"id": experiment["id"], "design": experiment["payload"]["design"],
                           "sandbox": experiment["payload"]["sandbox"],
                           "result": experiment["payload"]["result"]},
            "decision": {"id": decision["id"], "verdict": "augment", "rationale": "实验未执行"},
            "warnings": [], "usage": {"total_tokens": 20},
        }
        path = self.reports / "stage2-20261203-000001.json"
        path.write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8")
        return path

    def test_replay_writes_new_reports_without_mutating_entities(self):
        stage1_path = self._stage1()
        stage2_path = self._stage2()
        before = self.store.stats(self.pid)
        stage1_hash = stage1_path.read_bytes()
        stage2_hash = stage2_path.read_bytes()

        result = replay_project(self.pid, data_dir=self.data_dir)

        self.assertEqual(result["errors"], [])
        self.assertEqual(len(result["reports"]), 2)
        self.assertEqual(self.store.stats(self.pid), before)
        self.assertEqual(stage1_path.read_bytes(), stage1_hash)
        self.assertEqual(stage2_path.read_bytes(), stage2_hash)

        stage1_md = next(Path(item["markdown"]) for item in result["reports"]
                         if item["stage"] == "stage1").read_text(encoding="utf-8")
        stage2_md = next(Path(item["markdown"]) for item in result["reports"]
                         if item["stage"] == "stage2").read_text(encoding="utf-8")
        self.assertIn("历史数据回填", stage1_md)
        self.assertIn("无法回填合规率", stage1_md)
        self.assertIn("仅摘要比较", stage2_md)
        self.assertIn("原判 low 已按下限提升为 medium", stage2_md)
        self.assertIn("比较层级", stage2_md)

    def test_replay_names_are_unique(self):
        self._stage1()
        first = replay_project(self.pid, data_dir=self.data_dir)
        second = replay_project(self.pid, data_dir=self.data_dir)
        names = {Path(item["markdown"]).name for item in first["reports"] + second["reports"]}
        self.assertEqual(len(names), 2)


if __name__ == "__main__":
    unittest.main()
