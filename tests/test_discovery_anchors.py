"""第七批：锚定候选生成（离题重试）与结构化发现路径。"""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import neighbors  # noqa: E402
from app.candidates import CandidateError, build_candidate  # noqa: E402

CATALOG = {"id": "ccf-7th-2026", "version": "2026-03-31"}
TOPIC = "FAILPLAN gate UNDECIDED silent fail-open"
DOMAIN = {
    "scope": {"question": "LLM agent tool security",
              "inScope": ["LLM agent tool permission boundary"]},
    "synonymGroups": [{"canonical": "prompt injection", "aliases": ["提示注入"]}],
}
ANCHORS = [{"title": "VibeGuard: A Security Gate Framework for AI-Generated Code",
            "keywords": ["gate", "security"]}]

OFF_TOPIC = {
    "problemStatement": "智能电网中基于机器学习的故障检测准确率提升",
    "searchQuery": "smart grid fault detection machine learning",
    "contributionType": "method",
    "falsifiableHypothesis": "在故障检测任务上，相比基线，误报率下降 10%",
    "successCriteria": ["误报率 < 5%"],
    "failureCriteria": ["误报率 >= 10%"],
    "ccfTarget": {"minRank": "B", "venues": ["Applied Energy"], "rationale": "电网"},
}
ON_TOPIC = {
    "problemStatement": "评测 AI 智能体门控在静默失败下是否真正阻断副作用",
    "searchQuery": "LLM agent silent fail-open gate tool permission boundary",
    "contributionType": "empirical",
    "falsifiableHypothesis": "静默门控下，相比基线，越权副作用执行率下降 90%",
    "successCriteria": ["越权副作用执行率 < 1%"],
    "failureCriteria": ["越权副作用执行率 >= 10%"],
    "ccfTarget": {"minRank": "B", "venues": ["NDSS"], "rationale": "系统与实证"},
}


class SeqClient:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = 0
        self.users = []

    def complete_json(self, system, user, **kwargs):
        self.users.append(user)
        payload = self.payloads[min(self.calls, len(self.payloads) - 1)]
        self.calls += 1
        return payload, {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10}


class AnchoredCandidateTests(unittest.TestCase):
    def test_off_topic_once_retries_then_accepts(self):
        client = SeqClient([OFF_TOPIC, ON_TOPIC])
        candidate, query, usage = build_candidate(
            client, {"statement": TOPIC}, CATALOG,
            domain_document=DOMAIN, anchors=ANCHORS)
        self.assertEqual(client.calls, 2)
        self.assertEqual(usage["total_tokens"], 20)
        self.assertIn("silent", query)
        self.assertNotIn("smart grid", query)

    def test_still_off_topic_raises(self):
        with self.assertRaises(CandidateError):
            build_candidate(SeqClient([OFF_TOPIC, OFF_TOPIC]),
                            {"statement": TOPIC}, CATALOG,
                            domain_document=DOMAIN, anchors=ANCHORS)

    def test_prompt_carries_domain_and_anchors(self):
        client = SeqClient([ON_TOPIC])
        build_candidate(client, {"statement": TOPIC}, CATALOG,
                        domain_document=DOMAIN, anchors=ANCHORS)
        self.assertIn("VibeGuard", client.users[0])
        self.assertIn("LLM agent tool security", client.users[0])

    def test_unanchored_call_is_unchanged(self):
        client = SeqClient([OFF_TOPIC])
        candidate, query, _ = build_candidate(
            client, {"statement": "gap"}, CATALOG)
        self.assertEqual(client.calls, 1)
        self.assertIn("smart grid", query)


class StructuredDiscoveryTests(unittest.TestCase):
    def test_records_and_citations_are_tagged(self):
        lookup = {"records": [{"source": "openalex", "doi": "10.1/x",
                               "title": "Anchor", "matchedForm": "identifier"}]}
        citer = {"id": "W2", "title": "Citer", "doi": "https://doi.org/10.1/y",
                 "abstract": "a"}
        with mock.patch.object(neighbors, "structured_lookup", return_value=lookup), \
                mock.patch.object(neighbors.openalex, "get_by_doi",
                                  return_value={"id": "W1"}), \
                mock.patch.object(neighbors.citation, "forward_citations",
                                  return_value={"works": [citer]}), \
                mock.patch.object(neighbors.citation, "backward_references",
                                  return_value={"works": []}):
            result = neighbors.find_neighbors_structured(
                [{"doi": "10.1/x", "title": "Anchor"}], max_neighbors=8)
        forms = {row.get("matchedForm") for row in result["neighbors"]}
        self.assertIn("identifier", forms)
        self.assertIn("citation", forms)
        self.assertIn("citation", result["matchedForms"])

    def test_citation_failure_keeps_anchor_records(self):
        lookup = {"records": [{"source": "openalex", "title": "Anchor",
                               "matchedForm": "title"}]}
        with mock.patch.object(neighbors, "structured_lookup", return_value=lookup), \
                mock.patch.object(neighbors.openalex, "get_by_doi",
                                  side_effect=RuntimeError("boom")):
            result = neighbors.find_neighbors_structured(
                [{"doi": "10.1/x", "title": "Anchor"}], max_neighbors=8)
        self.assertEqual(len(result["neighbors"]), 1)
        self.assertEqual(result["neighbors"][0]["matchedForm"], "title")


if __name__ == "__main__":
    unittest.main()
