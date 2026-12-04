import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import coverage_matrix, gap_gate, protocol  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.domain import DomainProfile  # noqa: E402

ACCESSED = "2026-12-04T00:00:00Z"


def _searcher(text, per_source, include_code):
    return ([], [{"source": "openalex", "status": "ok", "error": None},
                 {"source": "arxiv", "status": "ok", "error": None},
                 {"source": "semanticscholar", "status": "ok", "error": None}])


def _single_ok_searcher(text, per_source, include_code):
    return ([], [{"source": "openalex", "status": "ok", "error": None},
                 {"source": "arxiv", "status": "unavailable", "error": "HTTP 503"},
                 {"source": "semanticscholar", "status": "unavailable", "error": "HTTP 403"}])


class GapGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = DomainProfile.load(ROOT / "domain" / "security-agent.json")
        cls.contracts = ContractSet(ROOT / "contracts")

    def _protocol(self, searcher=_searcher):
        document = protocol.build_protocol(
            "prj-aaaaaaaa", self.profile, "agent tool boundary",
            [{"text": "agent tool boundary", "dimension": "robustness"}],
            protocol_id="sp-20261204-01", now=ACCESSED)
        document, _ = protocol.execute_search(document, searcher=searcher, per_source=5)
        return document

    def _log(self):
        return protocol.build_screening_log(
            "sp-20261204-01",
            {"identified": 10, "deduped": 9, "screened": 9, "eligible": 2, "included": 1})

    def _matrix(self, protocol_document, works=None):
        return coverage_matrix.build_coverage_matrix(
            protocol_document, self.profile, works or [], [], records=[])

    def _gap(self, protocol_document, log, **overrides):
        payload = {
            "statement": "候选空白",
            "regionType": "uncovered",
            "confidence": 0.6,
            "searchBoundary": {"queries": ["agent tool boundary"],
                               "databases": ["openalex"], "accessedAt": ACCESSED},
            "representativeWorkIds": [],
            "counterexampleIds": [],
            "scores": {"novelty": 0.6, "feasibility": 0.6,
                       "impact": 0.6, "evidenceStrength": 0.6},
            "priority": 60,
            "status": "candidate",
            "protocolId": protocol_document["protocolId"],
            "protocolSha256": protocol.protocol_sha256(protocol_document),
            "screeningLogId": log["protocolId"],
            "screeningLogSha256": protocol.screening_sha256(log),
            "dimension": "robustness",
            "evidenceClaimIds": ["clm-abc"],
            "counterexampleSearch": {"executed": True, "queryIds": ["q1"],
                                     "sourcesOk": ["openalex", "arxiv"], "foundCount": 0},
        }
        payload.update(overrides)
        return payload

    def _legacy_gap(self):
        return {
            "statement": "旧口径空白",
            "regionType": "uncovered",
            "confidence": 0.9,
            "searchBoundary": {"queries": ["old query"], "databases": ["arxiv"],
                               "accessedAt": ACCESSED},
            "scores": {"novelty": 0.5, "feasibility": 0.5,
                       "impact": 0.5, "evidenceStrength": 0.5},
            "priority": 50,
            "status": "candidate",
        }

    # ---------- 状态机 ----------

    def test_all_gates_pass_to_screened(self):
        document = self._protocol()
        log = self._log()
        screened = gap_gate.screen_gap(
            self._gap(document, log), document, log, self._matrix(document),
            claim_ids={"clm-abc"})
        self.assertEqual(screened["status"], "screened")
        self.assertTrue(all(screened["gate"][key] for key in gap_gate.GATE_KEYS))
        self.assertEqual(screened["searchBoundary"]["timeWindow"]["from"], "2021-01-01")
        self.assertIn("openalex", screened["searchBoundary"]["databaseHits"])
        self.assertEqual(self.contracts.validate("gap", screened), [])

    def test_gated_gap_requires_screened_before_approval(self):
        document = self._protocol()
        gap = self._gap(document, self._log())
        with self.assertRaises(gap_gate.GapGateError):
            gap_gate.assert_approvable(gap)
        gap["status"] = "screened"
        gap["gate"] = {key: True for key in gap_gate.GATE_KEYS}
        gap["gate"]["checkedAt"] = ACCESSED
        gap_gate.assert_approvable(gap)

    def test_counterexample_marks_rejected(self):
        document = self._protocol()
        log = self._log()
        gap = self._gap(document, log, counterexampleIds=["pap-abc"])
        screened = gap_gate.screen_gap(gap, document, log, self._matrix(document),
                                       claim_ids={"clm-abc"})
        self.assertEqual(screened["status"], "rejected")

    # ---------- 门槛负例 ----------

    def test_missing_protocol_hash_fails_g0(self):
        document = self._protocol()
        log = self._log()
        gap = self._gap(document, log, protocolSha256="0" * 64)
        with self.assertRaises(gap_gate.GapGateError) as caught:
            gap_gate.screen_gap(gap, document, log, self._matrix(document))
        self.assertIn("g0", caught.exception.message)

    def test_missing_counterexample_fails_g3(self):
        document = self._protocol()
        log = self._log()
        gap = self._gap(document, log)
        gap.pop("counterexampleSearch")
        with self.assertRaises(gap_gate.GapGateError) as caught:
            gap_gate.screen_gap(gap, document, log, self._matrix(document))
        self.assertIn("g3", caught.exception.message)

    def test_single_ok_source_fails_g2(self):
        document = self._protocol(searcher=_single_ok_searcher)
        log = self._log()
        gap = self._gap(document, log)
        with self.assertRaises(gap_gate.GapGateError) as caught:
            gap_gate.screen_gap(gap, document, log, self._matrix(document),
                                claim_ids={"clm-abc"})
        self.assertIn("g2", caught.exception.message)

    def test_missing_claim_fails_g5(self):
        document = self._protocol()
        log = self._log()
        with self.assertRaises(gap_gate.GapGateError) as caught:
            gap_gate.screen_gap(self._gap(document, log), document, log,
                                self._matrix(document), claim_ids=set())
        self.assertIn("g5", caught.exception.message)

    def test_out_of_window_work_needs_justification(self):
        document = self._protocol()
        log = self._log()
        works = [{"workId": "pap-old", "title": "Old work",
                  "source": "openalex", "year": 2019}]
        matrix = self._matrix(document, works=works)
        gap = self._gap(document, log, representativeWorkIds=["pap-old"])
        with self.assertRaises(gap_gate.GapGateError) as caught:
            gap_gate.screen_gap(gap, document, log, matrix, claim_ids={"clm-abc"})
        self.assertIn("g4", caught.exception.message)
        justified = copy.deepcopy(gap)
        justified["searchBoundary"]["justifiedOutOfWindowIds"] = ["pap-old"]
        screened = gap_gate.screen_gap(justified, document, log, matrix,
                                       claim_ids={"clm-abc"})
        self.assertEqual(screened["status"], "screened")

    # ---------- 旧 gap 兼容 ----------

    def test_legacy_gap_is_readable_and_approvable(self):
        payload = self._legacy_gap()
        self.assertEqual(self.contracts.validate("gap", payload), [])
        gap_gate.assert_approvable(payload)
        self.assertFalse(gap_gate.is_gated(payload))

    def test_contract_accepts_new_optional_fields(self):
        document = self._protocol()
        payload = self._gap(document, self._log())
        self.assertEqual(self.contracts.validate("gap", payload), [])


if __name__ == "__main__":
    unittest.main()
