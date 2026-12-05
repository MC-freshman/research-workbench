"""P7-C1：确定性 finding 的 LLM 描述层与 candidate-only gap 写入。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import finding_notes, gap_gate, gap_write, graph  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.store import ProjectStore  # noqa: E402

VERDICT_FIELDS = ("rule", "regionType", "degraded", "statement",
                  "subject", "target", "edgeIds", "spanIds")


def _graph():
    nodes = [
        {"id": "clm-a", "kind": "claim", "label": "Method A",
         "spanIds": ["spn-1"], "family": "static-policy"},
        {"id": "asm-a", "kind": "assumption", "label": "Assumption A",
         "spanIds": ["spn-2"]},
    ]
    edges = [{"id": "e-1", "type": "assumes", "from": "clm-a", "to": "asm-a",
              "spanIds": ["spn-2"]}]
    return graph.build_graph("prj-aaaaaaaa", nodes, edges,
                             created_at="2026-12-05T00:00:00Z")


class DescClient:
    def __init__(self, descriptions=None, fail=False):
        self.descriptions = descriptions
        self.fail = fail

    def complete_json(self, system, user, **kwargs):
        if self.fail:
            raise RuntimeError("model down")
        requests = json.loads(user)["findings"]
        if self.descriptions is None:
            rows = [{"index": item["index"],
                     "description": "本条为 %s 规则说明。" % item["rule"]}
                    for item in requests]
        else:
            rows = self.descriptions
        return {"descriptions": rows}, {"total_tokens": 10}


class DescribeFindingsTests(unittest.TestCase):
    def _report(self):
        return graph.compute_findings(_graph())

    def test_llm_description_keeps_verdict_fields(self):
        report = self._report()
        before = [{key: item[key] for key in VERDICT_FIELDS}
                  for item in report["findings"]]
        described = finding_notes.describe_findings(DescClient(), report)
        after = [{key: item[key] for key in VERDICT_FIELDS}
                 for item in described["findings"]]
        self.assertEqual(before, after)
        self.assertEqual(len(described["findings"]), len(report["findings"]))
        for item in described["findings"]:
            self.assertEqual(item["descriptionSource"], "llm")
            self.assertIn(item["rule"], item["description"])
        self.assertTrue(described["description"]["llmUsed"])

    def test_invalid_description_falls_back_to_template(self):
        described = finding_notes.describe_findings(
            DescClient([{"index": 0, "description": "该结论与 R2 冲突，已覆盖。"}]),
            self._report())
        finding = described["findings"][0]
        self.assertEqual(finding["descriptionSource"], "template")
        self.assertTrue(finding["descriptionDegraded"])
        self.assertEqual(finding["description"], finding["statement"])

    def test_model_failure_falls_back_without_raising(self):
        described = finding_notes.describe_findings(DescClient(fail=True),
                                                     self._report())
        self.assertFalse(described["description"]["llmUsed"])
        self.assertTrue(all(item["descriptionSource"] == "template"
                            for item in described["findings"]))


class GapWriteTests(unittest.TestCase):
    def _store(self, tmp):
        store = ProjectStore(Path(tmp) / "projects", ContractSet(ROOT / "contracts"))
        project = store.create_project("p7c1")
        return store, project["id"]

    def _finding(self, span_ids=None):
        return {"rule": "R1", "regionType": "measurement-gap",
                "subject": {"id": "clm-a", "kind": "claim", "label": "Method A"},
                "target": {"id": "asm-a", "kind": "assumption", "label": "Assumption A"},
                "edgeIds": ["e-1"], "spanIds": span_ids or [], "degraded": False,
                "statement": "方法「Method A」宣示假设但未见覆盖。"}

    def test_missing_protocol_stays_candidate_and_not_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, pid = self._store(tmp)
            result = gap_write.create_gap_from_finding(store, pid, self._finding())
            self.assertEqual(result["status"], "candidate")
            self.assertEqual(result["coverageStatus"], gap_write.INSUFFICIENT)
            self.assertFalse(result["persisted"])
            self.assertFalse(result["gate"]["g0"])
            self.assertFalse(result["gate"]["g1"])
            self.assertEqual(store.list_entities(pid, "gap", 10), [])

    def test_real_boundary_persists_as_candidate_never_approved(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, pid = self._store(tmp)
            protocol = {"protocolId": "sp-x-01",
                        "createdAt": "2026-12-05T00:00:00Z",
                        "queries": [{"text": "q"}],
                        "sources": [{"id": "openalex", "status": "ok"}]}
            passed = {key: {"passed": True, "reason": ""} for key in gap_gate.GATE_KEYS}
            with mock.patch.object(gap_write.gap_gate, "gate_report",
                                   return_value=passed):
                result = gap_write.create_gap_from_finding(
                    store, pid, self._finding(), protocol=protocol)
            self.assertTrue(result["persisted"])
            self.assertEqual(result["status"], "candidate")
            self.assertEqual(result["coverageStatus"], "GATE_PASSED")
            self.assertNotEqual(result["payload"]["status"], "approved")
            self.assertEqual(len(store.list_entities(pid, "gap", 10)), 1)

    def test_real_protocol_fields_are_carried_into_payload(self):
        protocol = {"protocolId": "sp-x-01", "createdAt": "2026-12-05T00:00:00Z",
                    "queries": [{"id": "q1", "text": "q", "dimension": "robustness"}],
                    "sources": [{"id": "openalex", "status": "ok"}],
                    "scope": {"timeWindow": {"from": "2020-01-01", "rule": "x"}}}
        screening = {"protocolId": "sp-x-01"}
        matrix = {"rows": [{"workId": "pap-1", "year": 2019}],
                  "summary": {"robustness": {"uncovered": True}}}
        with mock.patch.object(gap_write, "protocol_sha256", return_value="a" * 64), \
                mock.patch.object(gap_write, "screening_sha256", return_value="b" * 64):
            payload, has_boundary = gap_write.build_gap_payload(
                self._finding(), ["clm-a"], ["pap-1"], protocol=protocol,
                screening_log=screening, matrix=matrix, dimension="robustness")
        self.assertTrue(has_boundary)
        self.assertEqual(payload["protocolId"], "sp-x-01")
        self.assertEqual(payload["protocolSha256"], "a" * 64)
        self.assertEqual(payload["screeningLogId"], "sp-x-01")
        self.assertEqual(payload["screeningLogSha256"], "b" * 64)
        self.assertEqual(payload["dimension"], "robustness")
        self.assertTrue(payload["counterexampleSearch"]["executed"])
        self.assertEqual(payload["counterexampleSearch"]["queryIds"], ["q1"])
        self.assertEqual(payload["searchBoundary"]["justifiedOutOfWindowIds"], ["pap-1"])

    def test_coverage_gate_failure_keeps_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, pid = self._store(tmp)
            protocol = {"protocolId": "sp-x-01",
                        "createdAt": "2026-12-05T00:00:00Z",
                        "queries": [{"id": "q1", "text": "q", "dimension": "robustness"}],
                        "sources": [{"id": "openalex", "status": "ok"}]}
            failed = {key: {"passed": key not in ("g2", "g3"), "reason": ""}
                      for key in gap_gate.GATE_KEYS}
            with mock.patch.object(gap_write.gap_gate, "gate_report",
                                   return_value=failed):
                result = gap_write.create_gap_from_finding(
                    store, pid, self._finding(), protocol=protocol,
                    dimension="robustness")
            self.assertEqual(result["status"], "candidate")
            self.assertEqual(result["coverageStatus"], "GATE_FAILED")
            self.assertTrue(result["persisted"])
            self.assertNotEqual(result["payload"]["status"], "approved")

    def test_span_ids_resolve_to_claims_and_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, pid = self._store(tmp)
            paper = store.create_entity(pid, "paper", {
                "title": "Prior", "fullTextStatus": "parsed"})
            claim = store.create_entity(pid, "claim", {
                "paperId": paper["id"], "text": "c", "kind": "result"})
            span = store.create_entity(pid, "evidence_span", {
                "claimId": claim["id"], "quote": "q",
                "locator": {"page": 2}, "verified": True})
            result = gap_write.create_gap_from_finding(
                store, pid, self._finding([span["id"]]))
            self.assertEqual(result["payload"]["evidenceClaimIds"], [claim["id"]])
            self.assertEqual(result["payload"]["representativeWorkIds"], [paper["id"]])


if __name__ == "__main__":
    unittest.main()
