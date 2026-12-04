import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import adversarial, coverage, diff, neighbors, runner  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.domain import DomainProfile  # noqa: E402
from app.handoff import build_handoff  # noqa: E402
from app.stage2 import _decision  # noqa: E402
from app.store import ProjectStore  # noqa: E402

ACCESSED = "2026-12-03T00:00:00Z"


class FakeClient:
    def __init__(self, payload):
        self.payload = payload

    def complete_json(self, *args, **kwargs):
        return self.payload, {"total_tokens": 1}


def paper(paper_id, title, abstract):
    return {"id": paper_id, "payload": {"id": paper_id, "title": title, "abstract": abstract}}


class SynonymCoverageTests(unittest.TestCase):
    """同义词漏检：覆盖严格按领域配置，缺别名就必须显式暴露为未覆盖。"""

    def test_missing_synonym_is_reported_uncovered(self):
        document = {"terms": {"en": ["prompt injection"]}, "synonymGroups": []}
        papers = [paper("pap-aaaaaaaa", "Defense A", "we study instruction injection attacks"),
                  paper("pap-bbbbbbbb", "Defense B", "mitigating instruction injection")]
        rows = coverage.build_coverage(document, papers, [])
        row = next(item for item in rows if item["term"] == "prompt injection")
        self.assertEqual(row["status"], "uncovered")

    def test_synonym_group_restores_coverage(self):
        document = {"terms": {"en": ["prompt injection"]},
                    "synonymGroups": [{"canonical": "prompt injection",
                                       "aliases": ["instruction injection"]}]}
        papers = [paper("pap-aaaaaaaa", "Defense A", "we study instruction injection attacks"),
                  paper("pap-bbbbbbbb", "Defense B", "mitigating instruction injection")]
        rows = coverage.build_coverage(document, papers, [])
        row = next(item for item in rows if item["term"] == "prompt injection")
        self.assertEqual(row["status"], "covered")
        self.assertEqual(len(row["papers"]), 2)

    def test_single_paper_is_partial_not_covered(self):
        document = {"terms": {"en": ["prompt injection"]}, "synonymGroups": []}
        papers = [paper("pap-aaaaaaaa", "Defense A", "prompt injection defense")]
        rows = coverage.build_coverage(document, papers, [])
        self.assertEqual(rows[0]["status"], "partially-covered")


class KnownWorkTests(unittest.TestCase):
    """已知已做反例：跨源同 DOI 去重，任何邻居都不得在差异表中被漏掉。"""

    def test_duplicate_doi_merges_sources(self):
        records = [
            {"source": "openalex", "doi": "10.1000/ABC", "title": "Known work",
             "abstract": "short", "kind": "paper"},
            {"source": "semanticscholar", "doi": "10.1000/abc", "title": "Known work",
             "abstract": "a much longer abstract", "kind": "paper"},
        ]
        merged = neighbors._dedup(records)
        self.assertEqual(len(merged), 1)
        self.assertEqual(sorted(merged[0]["sources"]), ["openalex", "semanticscholar"])
        self.assertEqual(merged[0]["abstract"], "a much longer abstract")

    def test_diff_never_drops_neighbor(self):
        client = FakeClient({"rows": [{"neighborId": "nb-01", "risk": "high",
                                       "difference": "同一问题", "evidence": "标题重合"}],
                             "overallRisk": "high", "summary": "撞题"})
        result, _ = diff.build_diff_table(client, {"problemStatement": "p"}, [
            {"neighborId": "nb-01", "title": "same", "source": "openalex"},
            {"neighborId": "nb-02", "title": "other", "source": "arxiv"},
        ])
        risks = {row["neighborId"]: row["risk"] for row in result["rows"]}
        self.assertEqual(risks, {"nb-01": "high", "nb-02": "medium"})
        self.assertEqual(result["rows"][1]["difference"], "未评估")

    def test_high_collision_blocks_proceed(self):
        verdict, _ = _decision({}, {"payload": {"result": {"state": "passed"}}},
                               {"blocking": [{"severity": "high", "claim": "与已知工作重合"}]},
                               {"rank": "B"})
        self.assertEqual(verdict, "stop")


class RedTeamGuardTests(unittest.TestCase):
    def test_excuse_is_demoted_not_blocking(self):
        client = FakeClient({"blocking": [{"severity": "high", "claim": "还缺实验",
                                           "evidence": "缺乏实验证据", "whyItBlocks": "尚未实验"}],
                             "checkedDimensions": ["evaluation"]})
        result, _ = adversarial.red_team(client, {"problemStatement": "p"}, [], {})
        self.assertEqual(result["blocking"], [])
        self.assertEqual(result["demoted"][0]["severity"], "medium")

    def test_high_blocking_stops(self):
        client = FakeClient({"blocking": [{"severity": "high", "claim": "假设不可检验",
                                           "evidence": "指标无法观测",
                                           "whyItBlocks": "无法设计判别实验"}],
                             "checkedDimensions": ["feasibility"]})
        result, _ = adversarial.red_team(client, {"problemStatement": "p"}, [], {})
        self.assertEqual(result["blocking"][0]["severity"], "high")
        verdict, _ = _decision({}, {"payload": {"result": {"state": "passed"}}},
                               result, {"rank": "B"})
        self.assertEqual(verdict, "stop")


class SandboxPathTests(unittest.TestCase):
    """沙箱失败/阴性路径必须四态分明，且越界脚本一律拒绝。"""

    def test_default_not_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = runner.run_experiment(Path(tmp), Path(tmp) / "x.py", False)
            self.assertEqual(result["state"], "not-run")
            self.assertEqual(result["sandbox"]["authorizedBy"], "none")

    def test_failed_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            script = project / "exp.py"
            script.write_text("import sys; sys.exit(1)\n", encoding="utf-8")
            result = runner.run_experiment(project, script, True, timeout=30,
                                           isolation="local", consent=True)
            self.assertEqual(result["state"], "failed")
            self.assertEqual(len(result["logsSha256"]), 64)

    def test_negative_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            script = project / "exp.py"
            script.write_text("import sys; sys.exit(3)\n", encoding="utf-8")
            result = runner.run_experiment(project, script, True, timeout=30,
                                           isolation="local", consent=True)
            self.assertEqual(result["state"], "negative")

    def test_script_outside_project_rejected(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as other:
            script = Path(other) / "exp.py"
            script.write_text("print('ok')\n", encoding="utf-8")
            with self.assertRaises(runner.RunnerError):
                runner.run_experiment(Path(tmp), script, True)


class MetadataOnlyGuardTests(unittest.TestCase):
    """仅摘要防伪装：交接包必须逐条标出 fullTextStatus 与未绑定片段的主张。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ProjectStore(Path(self.tmp.name), ContractSet(ROOT / "contracts"))
        self.project = self.store.create_project("M5 负例项目", "security-agent", "test")
        self.pid = self.project["id"]

    def tearDown(self):
        self.tmp.cleanup()

    def _fixture(self):
        gap = self.store.create_entity(self.pid, "gap", {
            "statement": "某空白", "regionType": "uncovered", "confidence": 0.5,
            "searchBoundary": {"queries": ["q"], "databases": ["arxiv"], "accessedAt": ACCESSED},
            "scores": {"novelty": 0.5, "feasibility": 0.5, "impact": 0.5, "evidenceStrength": 0.3},
            "priority": 50, "status": "approved"})
        candidate = self.store.create_entity(self.pid, "candidate", {
            "gapId": gap["id"], "problemStatement": "候选", "contributionType": "method",
            "falsifiableHypothesis": "假设", "successCriteria": ["成功"], "failureCriteria": ["失败"],
            "ccfTarget": {"minRank": "B", "venues": ["USENIX Security"], "rationale": "r",
                          "catalogId": "ccf-seed", "catalogVersion": "7th-seed"},
            "status": "screened"})
        paper = self.store.create_entity(self.pid, "paper", {
            "title": "Metadata only", "sourceId": "src-1234abcd", "ccfRank": "unknown",
            "paperType": "unknown", "fullTextStatus": "metadata-only", "peerReviewed": False})
        claim = self.store.create_entity(self.pid, "claim", {
            "paperId": paper["id"], "text": "仅摘要主张", "kind": "result", "status": "unverified"})
        experiment = self.store.create_entity(self.pid, "experiment", {
            "candidateId": candidate["id"],
            "design": {"baseline": "b", "treatment": "t", "metrics": ["m"], "stoppingRule": "s"},
            "sandbox": {"isolation": "local-restricted-process(not-a-security-boundary)",
                        "permissions": "read-only", "authorizedBy": "user:test",
                        "authorizedAt": ACCESSED},
            "result": {"state": "passed", "summary": "通过"}})
        decision = self.store.create_entity(self.pid, "decision", {
            "candidateId": candidate["id"], "experimentId": experiment["id"],
            "verdict": "proceed", "rationale": "继续"})
        return claim, decision

    def test_handoff_flags_metadata_only_and_untraceable_claim(self):
        claim, decision = self._fixture()
        bundle = build_handoff(self.store, self.pid, decision["id"])
        self.assertEqual(bundle["checks"]["metadataOnlyPapers"], 1)
        self.assertFalse(bundle["checks"]["allClaimsHaveSpans"])
        self.assertEqual(bundle["checks"]["claimsWithoutSpan"], [claim["id"]])
        self.assertEqual(bundle["evidence"]["papers"][0]["fullTextStatus"], "metadata-only")
        caveats = " ".join(bundle["caveats"])
        self.assertIn("仅元数据", caveats)
        self.assertIn(claim["id"], caveats)


class DomainDecouplingTests(unittest.TestCase):
    def test_non_cs_template_loads(self):
        profile = DomainProfile.load(ROOT / "domain" / "example-bio.json")
        summary = profile.summary()
        self.assertEqual(summary["id"], "biomed-microbiome")
        self.assertEqual(summary["catalog"]["completeness"], "seed")
        self.assertFalse(summary["catalogReady"])
        self.assertGreaterEqual(len(summary["sources"]), 3)
        self.assertGreaterEqual(summary["catalog"]["venueCount"], 1)

    def test_template_coverage_uses_template_terms(self):
        profile = DomainProfile.load(ROOT / "domain" / "example-bio.json")
        papers = [
            paper("pap-aaaaaaaa", "AMR surveillance", "antibiotic resistance in gut microbiota"),
            paper("pap-bbbbbbbb", "Microbiome study", "antibiotic resistance genes in microbiota"),
        ]
        rows = coverage.build_coverage(profile.document, papers, [])
        by_term = {row["term"]: row for row in rows}
        self.assertEqual(by_term["antimicrobial resistance"]["status"], "covered")
        self.assertEqual(by_term["microbiome"]["status"], "covered")


if __name__ == "__main__":
    unittest.main()
