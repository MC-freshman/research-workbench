"""D-A1-02：阶段一 gap 绑定评价维度；维度不明也必须进门槛。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import coverage, stage1  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.domain import DomainProfile  # noqa: E402
from app.store import ProjectStore  # noqa: E402

SEARCH_META = {"query": "q", "databases": ["arxiv"],
               "accessedAt": "2026-12-05T00:00:00Z", "unvisited": []}
DIMENSIONS = [{"id": "robustness", "name": "鲁棒性"},
              {"id": "threat-coverage", "name": "威胁面覆盖"}]


class GapDimensionBindingTests(unittest.TestCase):
    def test_heuristic_gap_marks_unknown(self):
        rows = [{"term": "term-without-dimension", "terms": ["term-without-dimension"],
                 "status": "uncovered", "papers": [], "claimCount": 0}]
        gaps = coverage._heuristic_gaps(rows, SEARCH_META, DIMENSIONS)
        self.assertEqual(gaps[0]["dimension"], "unknown")

    def test_synthesize_gap_invalid_dimension_becomes_unknown(self):
        class Client:
            def complete_json(self, system, user, **kwargs):
                return {"gaps": [{
                    "statement": "缺少跨来源对照的可验证研究空白",
                    "regionType": "context-gap",
                    "dimension": "not-a-dimension",
                    "evidenceClaimIds": ["clm-1"],
                    "confidence": 0.5,
                    "scores": {"novelty": 0.5, "feasibility": 0.5,
                               "impact": 0.5, "evidenceStrength": 0.5},
                    "rationale": "仅有一条主张"}]}, {"total_tokens": 1}

        claims = [{"id": "clm-1", "payload": {"id": "clm-1", "paperId": "pap-1",
                                              "kind": "result", "text": "t"}}]
        coverage_rows = [{"term": "x", "terms": ["x"], "status": "uncovered",
                          "papers": ["pap-1"], "claimCount": 1}]
        gaps, _ = coverage.synthesize_gaps(Client(), "topic", claims, coverage_rows,
                                           SEARCH_META, dimensions=DIMENSIONS)
        self.assertEqual(gaps[0]["dimension"], "unknown")

    def test_synthesize_gap_keeps_valid_dimension(self):
        class Client:
            def complete_json(self, system, user, **kwargs):
                return {"gaps": [{
                    "statement": "缺少跨来源对照的可验证研究空白",
                    "regionType": "context-gap",
                    "dimension": "robustness",
                    "evidenceClaimIds": ["clm-1"],
                    "confidence": 0.5,
                    "scores": {"novelty": 0.5, "feasibility": 0.5,
                               "impact": 0.5, "evidenceStrength": 0.5},
                    "rationale": "仅有一条主张"}]}, {"total_tokens": 1}

        claims = [{"id": "clm-1", "payload": {"id": "clm-1", "paperId": "pap-1",
                                              "kind": "result", "text": "t"}}]
        coverage_rows = [{"term": "x", "terms": ["x"], "status": "uncovered",
                          "papers": ["pap-1"], "claimCount": 1}]
        gaps, _ = coverage.synthesize_gaps(Client(), "topic", claims, coverage_rows,
                                           SEARCH_META, dimensions=DIMENSIONS)
        self.assertEqual(gaps[0]["dimension"], "robustness")


class UnknownDimensionGateTests(unittest.TestCase):
    def _gap(self):
        return {"statement": "缺少跨来源对照的可验证研究空白",
                "regionType": "context-gap", "confidence": 0.4,
                "searchBoundary": {"queries": ["q"], "databases": ["arxiv"],
                                   "accessedAt": "2026-12-05T00:00:00Z"},
                "scores": {"novelty": 0.5, "feasibility": 0.5,
                           "impact": 0.5, "evidenceStrength": 0.3},
                "priority": 40.0, "status": "candidate", "dimension": "unknown"}

    def test_unknown_dimension_enters_gate_and_stays_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            store = ProjectStore(data, ContractSet(ROOT / "contracts"))
            project = store.create_project("d-a1-02")
            gap = store.create_entity(project["id"], "gap", self._gap())
            domain = DomainProfile.load(ROOT / "domain" / "security-agent.json")

            def searcher(text, size, include_code):
                return [], [{"source": "openalex", "status": "ok"},
                            {"source": "arxiv", "status": "ok"}]

            c1 = stage1._c1_evidence_pipeline(
                project["id"], data, domain, store, "prompt injection defenses",
                [], [], [gap], [], lambda _: None, searcher=searcher)
            row = c1["gates"][0]
            self.assertTrue(row["gated"])
            self.assertEqual(row["dimension"], "unknown")
            self.assertFalse(row["dimensionKnown"])
            self.assertEqual(row["status"], "candidate")
            stored = store.get_entity(project["id"], "gap", gap["id"])
            self.assertEqual(stored["payload"]["dimension"], "unknown")
            self.assertEqual(stored["payload"]["status"], "candidate")
            self.assertTrue(stored["payload"]["gate"])

    def test_section_distinguishes_two_candidate_kinds(self):
        c1 = {"protocolId": "sp-x", "protocolSha256": "a" * 64,
              "counts": {"identified": 0, "deduped": 0, "screened": 0,
                         "eligible": 0, "included": 0},
              "queries": [{"id": "q1"}], "sources": [], "matrixSummary": {},
              "gates": [
                  {"gapId": "gap-a", "gated": True, "status": "screened",
                   "dimension": "robustness", "dimensionKnown": True, "failed": []},
                  {"gapId": "gap-b", "gated": True, "status": "candidate",
                   "dimension": "unknown", "dimensionKnown": False,
                   "failed": ["g2", "g3"]}]}
        text = "\n".join(stage1._c1_section(c1))
        self.assertIn("screened（门槛通过，未 approved）", text)
        self.assertIn("candidate（维度不明，证据不足）", text)
        self.assertNotIn("| gap-a | robustness | uncovered", text)


if __name__ == "__main__":
    unittest.main()
