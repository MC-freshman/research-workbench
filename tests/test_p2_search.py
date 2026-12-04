import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import neighbors  # noqa: E402
from app.contribution import decompose  # noqa: E402
from app.plan import stage2_plan  # noqa: E402
from app.query_expand import expand  # noqa: E402

DOMAIN = {
    "synonymGroups": [
        {"canonical": "prompt injection",
         "aliases": ["prompt injection attack", "提示注入"]},
        {"canonical": "LLM agent", "aliases": ["agentic system", "大模型智能体"]},
        {"canonical": "sandbox escape", "aliases": ["container escape"]},
    ]
}


class ScriptedClient:
    def __init__(self, rerank=None, triplet=None, queries=None):
        self.rerank = rerank
        self.triplet = triplet
        self.queries = queries

    def complete_json(self, system, user, temperature=0.2, max_tokens=4000):
        if "五个维度" in system:
            return {"queries": self.queries or []}, {}
        if "拆成 problem" in system:
            return self.triplet or {}, {}
        if "四个面分别" in system:
            return {"scores": self.rerank or []}, {}
        raise AssertionError("unexpected prompt: " + system[:40])


def _empty_source(**_kwargs):
    return {"works": [], "entries": [], "papers": [], "items": []}


class SearchPatches:
    def __enter__(self):
        self.patches = [
            mock.patch.object(neighbors.openalex, "search", side_effect=self._openalex),
            mock.patch.object(neighbors.arxiv, "search", return_value={"entries": []}),
            mock.patch.object(neighbors.semanticscholar, "search_papers",
                              return_value={"papers": []}),
            mock.patch.object(neighbors.github, "search_code", return_value={"items": []}),
            mock.patch.object(neighbors.github, "search_repositories",
                              return_value={"items": []}),
            mock.patch.object(neighbors.nvd, "search", return_value={"items": []}),
        ]
        for patch in self.patches:
            patch.start()
        return self

    @staticmethod
    def _openalex(query, per_page=10):
        title = "Paper B" if query != "base idea" else "Paper A"
        return {"works": [{"id": "W-" + title, "title": title, "year": 2024,
                           "venue": "arXiv", "url": "https://example/" + title,
                           "doi": "", "abstract": "abstract " + title}]}

    def __exit__(self, *exc):
        for patch in self.patches:
            patch.stop()


def _queries():
    return [{"text": "base idea", "dimension": "base", "origin": "input"},
            {"text": "synonym idea", "dimension": "synonym", "origin": "domain"}]


class ContributionTests(unittest.TestCase):
    def test_decompose_without_client_is_degraded(self):
        triplet, usage = decompose(None, {"problemStatement": "prompt injection defense"})
        self.assertTrue(triplet["degraded"])
        self.assertIn("prompt injection", triplet["problem"])
        self.assertEqual(usage, {})

    def test_decompose_parses_llm_json(self):
        client = ScriptedClient(triplet={
            "problem": "P", "method": "M", "innovation": "I",
            "facets": {"purpose": "u", "mechanism": "m", "evaluation": "e",
                       "application": "a"}})
        triplet, _ = decompose(client, {"problemStatement": "raw"})
        self.assertFalse(triplet["degraded"])
        self.assertEqual(triplet["method"], "M")
        self.assertEqual(triplet["facets"]["purpose"], "u")


class QueryExpandTests(unittest.TestCase):
    def test_static_synonyms_are_merged_and_capped(self):
        triplet = {"problem": "prompt injection attack on an LLM agent", "method": "",
                   "innovation": "", "facets": {}}
        queries, degraded, usage = expand(None, triplet, DOMAIN, max_queries=3)
        self.assertTrue(degraded)
        self.assertEqual(usage, {})
        self.assertEqual(queries[0]["origin"], "input")
        self.assertLessEqual(len(queries), 3)
        texts = [item["text"] for item in queries]
        self.assertIn("prompt injection", texts)
        self.assertTrue(any(item["origin"] == "domain" for item in queries))

    def test_llm_queries_are_supplemental(self):
        client = ScriptedClient(queries=[
            {"text": "paradigm shift", "dimension": "paradigm-upshift"},
            {"text": "bad", "dimension": "not-a-dimension"},
        ])
        triplet = {"problem": "base", "method": "", "innovation": "", "facets": {}}
        queries, degraded, _ = expand(client, triplet, {"synonymGroups": []},
                                      per_dim=1, max_queries=2)
        self.assertFalse(degraded)
        self.assertEqual([item["text"] for item in queries], ["base", "paradigm shift"])


class NeighborV2Tests(unittest.TestCase):
    def test_facet_rerank_sorts_and_marks_fields(self):
        client = ScriptedClient(rerank=[
            {"neighborId": "nb-01", "purpose": 0.1, "mechanism": 0.1,
             "evaluation": 0.1, "application": 0.1},
            {"neighborId": "nb-02", "purpose": 0.9, "mechanism": 0.9,
             "evaluation": 0.9, "application": 0.9},
        ])
        with SearchPatches():
            result = neighbors.find_neighbors_v2(
                {"problem": "base idea"}, max_neighbors=8, client=client,
                max_queries=2, queries=_queries())
        self.assertTrue(result["searchV2"])
        self.assertEqual(result["rerankStatus"], "ok")
        self.assertEqual(result["neighbors"][0]["title"], "Paper B")
        self.assertEqual(result["neighbors"][0]["neighborId"], "nb-01")
        self.assertIn("facetScore", result["neighbors"][0])
        self.assertIn("facetBreakdown", result["neighbors"][0])
        self.assertEqual(result["neighbors"][0]["expandDimensions"], "synonym")
        self.assertEqual(result["neighbors"][0]["matchedQuery"], "synonym idea")

    def test_no_client_degrades_without_crashing(self):
        with SearchPatches():
            result = neighbors.find_neighbors_v2(
                {"problem": "base idea"}, max_neighbors=8, client=None,
                max_queries=2, queries=_queries())
        self.assertEqual(result["rerankStatus"], "degraded")
        self.assertEqual([row["title"] for row in result["neighbors"]],
                         ["Paper A", "Paper B"])
        self.assertEqual(result["neighbors"][0]["facetScore"], 0.0)

    def test_out_of_range_scores_are_clamped(self):
        client = ScriptedClient(rerank=[
            {"neighborId": "nb-01", "purpose": 1.7, "mechanism": -0.3,
             "evaluation": 0.5, "application": "bad"},
        ])
        with SearchPatches():
            result = neighbors.find_neighbors_v2(
                {"problem": "base idea"}, max_neighbors=8, client=client,
                max_queries=2, queries=_queries())
        self.assertGreaterEqual(result["clampCount"], 2)
        for row in result["neighbors"]:
            self.assertGreaterEqual(row["facetScore"], 0.0)
            self.assertLessEqual(row["facetScore"], 1.0)


class PlanV2Tests(unittest.TestCase):
    def test_search_v2_adds_three_calls(self):
        plan = stage2_plan("prj-x", {}, True, search_v2=True, max_queries=2)
        self.assertEqual(plan["estimatedCalls"], 8)
        names = [step["name"] for step in plan["steps"]]
        self.assertIn("贡献三元组分解", names)
        self.assertIn("五维概念扩展", names)
        self.assertIn("facet 重排", names)
        index = names.index("多源最近邻检索")
        self.assertEqual(names[index - 1], "facet 重排")

    def test_default_plan_unchanged(self):
        self.assertEqual(stage2_plan("prj-x", {}, True)["estimatedCalls"], 5)


if __name__ == "__main__":
    unittest.main()
