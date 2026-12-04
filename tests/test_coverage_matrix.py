import copy
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import coverage_matrix, protocol  # noqa: E402
from app.domain import DomainProfile  # noqa: E402

WORKS = [
    {"workId": "doi:10.1000/a", "title": "Paper A", "source": "openalex", "year": 2024},
    {"workId": "arxiv:2401.00001", "title": "Paper B", "source": "arxiv", "year": "2025"},
]


def _searcher(text, per_source, include_code):
    return ([], [{"source": "openalex", "status": "ok", "error": None},
                 {"source": "arxiv", "status": "ok", "error": None}])


def _judgments():
    return [
        {"workId": "doi:10.1000/a", "dimension": "robustness", "verdict": "support",
         "evidence": [{"claimId": "clm-1", "spanId": "spn-1"}]},
        {"workId": "arxiv:2401.00001", "dimension": "robustness", "verdict": "support",
         "evidence": [{"claimId": "clm-2", "spanId": "spn-2"},
                      {"claimId": "clm-3", "spanId": "spn-3"}]},
        {"workId": "doi:10.1000/a", "dimension": "threat-coverage", "verdict": "oppose",
         "evidence": [{"claimId": "clm-4", "spanId": "spn-4"}]},
        {"workId": "doi:10.1000/a", "dimension": "deployment-cost",
         "verdict": "not-applicable", "reason": "只做离线原型"},
        {"workId": "arxiv:2401.00001", "dimension": "deployment-cost",
         "verdict": "not-applicable", "reason": "只做离线原型"},
    ]


class CoverageMatrixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = DomainProfile.load(ROOT / "domain" / "security-agent.json")

    def _protocol(self, queries=None, searcher=None):
        document = protocol.build_protocol(
            "prj-aaaaaaaa", self.profile, "agent tool boundary",
            queries or [{"text": "agent tool boundary", "dimension": "robustness"}],
            protocol_id="sp-20261204-01", now="2026-12-04T00:00:00Z")
        if searcher is not None:
            document, _ = protocol.execute_search(document, searcher=searcher, per_source=5)
        return document

    def _build(self, works=None, judgments=None, records=None, searcher=None):
        return coverage_matrix.build_coverage_matrix(
            self._protocol(searcher=searcher), self.profile,
            WORKS if works is None else works,
            _judgments() if judgments is None else judgments, records=records)

    # ---------- 维度结论 ----------

    def test_dimension_verdicts(self):
        matrix = self._build()
        summary = matrix["summary"]
        self.assertEqual(summary["robustness"]["verdict"], "support")
        self.assertEqual(summary["robustness"]["support"], 2)
        self.assertEqual(summary["robustness"]["independentSources"]["support"], 2)
        self.assertEqual(summary["threat-coverage"]["verdict"], "weak")
        self.assertEqual(summary["evaluation-comparability"]["verdict"], "untested")
        self.assertEqual(summary["evaluation-comparability"]["untested"], 2)
        self.assertEqual(summary["deployment-cost"]["verdict"], "not-applicable")

    def test_support_needs_two_independent_sources(self):
        works = [dict(item, source="openalex") for item in WORKS]
        matrix = self._build(works=works)
        self.assertEqual(matrix["summary"]["robustness"]["verdict"], "weak")
        self.assertEqual(matrix["summary"]["robustness"]["support"], 2)

    def test_conflicting_evidence(self):
        works = WORKS + [{"workId": "doi:10.1000/c", "title": "Paper C",
                          "source": "openalex", "year": 2023}]
        judgments = _judgments() + [
            {"workId": "doi:10.1000/c", "dimension": "robustness", "verdict": "oppose",
             "evidence": [{"claimId": "clm-5", "spanId": "spn-5"}]}]
        matrix = self._build(works=works, judgments=judgments)
        self.assertEqual(matrix["summary"]["robustness"]["verdict"], "conflict")

    def test_evidence_binding_and_strength(self):
        matrix = self._build()
        cells = {row["workId"]: row["cells"] for row in matrix["rows"]}
        strong = cells["arxiv:2401.00001"]["robustness"]
        moderate = cells["doi:10.1000/a"]["robustness"]
        self.assertEqual(strong["strength"], "strong")
        self.assertEqual([item["claimId"] for item in strong["evidence"]], ["clm-2", "clm-3"])
        self.assertEqual(moderate["strength"], "moderate")
        self.assertEqual(cells["doi:10.1000/a"]["deployment-cost"]["reason"], "只做离线原型")

    # ---------- 负例 ----------

    def test_support_without_evidence_rejected(self):
        judgments = [{"workId": "doi:10.1000/a", "dimension": "robustness",
                      "verdict": "support", "evidence": []}]
        with self.assertRaises(coverage_matrix.CoverageMatrixError):
            self._build(judgments=judgments)

    def test_untested_with_evidence_rejected(self):
        judgments = [{"workId": "doi:10.1000/a", "dimension": "robustness",
                      "verdict": "untested",
                      "evidence": [{"claimId": "clm-1", "spanId": "spn-1"}]}]
        with self.assertRaises(coverage_matrix.CoverageMatrixError):
            self._build(judgments=judgments)

    def test_not_applicable_requires_reason(self):
        judgments = [{"workId": "doi:10.1000/a", "dimension": "robustness",
                      "verdict": "not-applicable"}]
        with self.assertRaises(coverage_matrix.CoverageMatrixError):
            self._build(judgments=judgments)

    def test_unknown_work_and_dimension_rejected(self):
        with self.assertRaises(coverage_matrix.CoverageMatrixError):
            self._build(judgments=[{"workId": "doi:missing", "dimension": "robustness",
                                    "verdict": "untested"}])
        with self.assertRaises(coverage_matrix.CoverageMatrixError):
            self._build(judgments=[{"workId": "doi:10.1000/a", "dimension": "missing",
                                    "verdict": "untested"}])

    def test_duplicate_work_and_judgment_rejected(self):
        with self.assertRaises(coverage_matrix.CoverageMatrixError):
            self._build(works=WORKS + [dict(WORKS[0])])
        with self.assertRaises(coverage_matrix.CoverageMatrixError):
            self._build(judgments=_judgments() + [_judgments()[0]])

    # ---------- 检索覆盖 ----------

    def test_uncovered_true_with_two_ok_sources_zero_hits(self):
        matrix = self._build(judgments=[], records=[], searcher=_searcher)
        self.assertTrue(matrix["summary"]["robustness"]["uncovered"])
        self.assertIsNone(matrix["summary"]["threat-coverage"]["uncovered"])

    def test_uncovered_unknown_without_records(self):
        matrix = self._build(judgments=[], records=None, searcher=_searcher)
        self.assertIsNone(matrix["summary"]["robustness"]["uncovered"])
        report = coverage_matrix.render_coverage_report(matrix)
        self.assertIn("未知（缺检索记录或该维度未检索）", report)
        self.assertNotIn("未检出", report)

    # ---------- 报告 ----------

    def test_render_report_uses_dimension_verdicts(self):
        matrix = self._build(judgments=[], records=[], searcher=_searcher)
        report = coverage_matrix.render_coverage_report(matrix)
        self.assertIn("覆盖矩阵报告（维度 × 论文）", report)
        self.assertIn("不使用术语提及级命中作为空白结论", report)
        self.assertIn("≥2 个可用库 0 篇（未检出）", report)
        self.assertIn("未测", report)

    def test_summary_tamper_rejected(self):
        matrix = self._build()
        broken = copy.deepcopy(matrix)
        broken["summary"]["robustness"]["support"] = 1
        with self.assertRaises(coverage_matrix.CoverageMatrixError):
            coverage_matrix.validate_coverage_matrix(broken)

    # ---------- 落盘回读 ----------

    def test_write_and_read_roundtrip(self):
        matrix = self._build()
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "prj-aaaaaaaa").mkdir()
            path = coverage_matrix.write_coverage_matrix(temp, "prj-aaaaaaaa", matrix)
            self.assertEqual(path.name, "coverage-matrix.json")
            self.assertEqual(path.parent.name, "sp-20261204-01")
            loaded = coverage_matrix.read_coverage_matrix(temp, "prj-aaaaaaaa", "sp-20261204-01")
            self.assertEqual(loaded, matrix)
            self.assertEqual(coverage_matrix.matrix_sha256(loaded),
                             coverage_matrix.matrix_sha256(matrix))

    def test_read_missing_matrix(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "prj-aaaaaaaa").mkdir()
            with self.assertRaises(coverage_matrix.CoverageMatrixError) as caught:
                coverage_matrix.read_coverage_matrix(temp, "prj-aaaaaaaa", "sp-20261204-99")
            self.assertEqual(caught.exception.code, "NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
