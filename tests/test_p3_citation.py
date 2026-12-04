import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import citation, neighbors  # noqa: E402
from tests.test_p2_search import (ScriptedClient, SearchPatches,  # noqa: E402
                                  _queries)


class CitationAdapterTests(unittest.TestCase):
    def test_forward_citations_marks_discovered_via(self):
        payload = {"results": [{
            "id": "https://openalex.org/W2", "doi": "https://doi.org/10.1/x",
            "title": "Forward", "publication_year": 2024,
            "primary_location": {"source": {"display_name": "Venue"}},
            "abstract_inverted_index": {"a": [0]},
        }]}
        with mock.patch.object(citation.openalex, "_get", return_value=payload) as getter:
            result = citation.forward_citations("https://openalex.org/W1", limit=5)
        self.assertEqual(result["works"][0]["title"], "Forward")
        self.assertEqual(result["works"][0]["discoveredVia"], "forward-citation")
        self.assertEqual(result["works"][0]["seedWorkId"], "W1")
        self.assertIn("cites%3AW1", getter.call_args[0][0])

    def test_backward_references_reads_referenced_works(self):
        seed = {"referenced_works": ["https://openalex.org/W9"]}
        payload = {"results": [{"id": "https://openalex.org/W9", "title": "Backward",
                                "publication_year": 2020}]}
        with mock.patch.object(citation.openalex, "_get",
                               side_effect=[seed, payload]):
            result = citation.backward_references("W1", limit=5)
        self.assertEqual(result["works"][0]["title"], "Backward")
        self.assertEqual(result["works"][0]["discoveredVia"], "backward-reference")

    def test_backward_references_without_links(self):
        with mock.patch.object(citation.openalex, "_get",
                               return_value={"referenced_works": []}):
            result = citation.backward_references("W1", limit=5)
        self.assertEqual(result["works"], [])


class CitationExpansionTests(unittest.TestCase):
    def test_expansion_adds_cited_works_and_summary(self):
        forward = {"works": [{"id": "W-F", "title": "Cited Forward",
                              "discoveredVia": "forward-citation",
                              "seedWorkId": "W-Paper A"}]}
        backward = {"works": [{"id": "W-B", "title": "Cited Back",
                               "discoveredVia": "backward-reference",
                               "seedWorkId": "W-Paper A"}]}
        with SearchPatches(), \
                mock.patch.object(neighbors.citation, "forward_citations",
                                  return_value=forward), \
                mock.patch.object(neighbors.citation, "backward_references",
                                  return_value=backward):
            result = neighbors.find_neighbors_v2(
                {"problem": "base idea"}, max_neighbors=8, client=None,
                max_queries=2, queries=_queries(), citation_expansion=True,
                citation_seeds=1)
        summary = result["citationExpansion"]
        self.assertEqual(summary["hops"], 1)
        self.assertEqual(summary["forwardCount"], 1)
        self.assertEqual(summary["backwardCount"], 1)
        self.assertFalse(summary["degraded"])
        titles = [row["title"] for row in result["neighbors"]]
        self.assertIn("Cited Forward", titles)
        self.assertIn("Cited Back", titles)


class DistanceTests(unittest.TestCase):
    def test_near_and_very_far_layers(self):
        client = ScriptedClient(rerank=[
            {"neighborId": "nb-01", "purpose": 0.9, "mechanism": 0.9,
             "evaluation": 0.1, "application": 0.1},
            {"neighborId": "nb-02", "purpose": 0.1, "mechanism": 0.1,
             "evaluation": 0.9, "application": 0.9},
        ])
        with SearchPatches():
            result = neighbors.find_neighbors_v2(
                {"problem": "base idea"}, max_neighbors=8, client=client,
                max_queries=2, queries=_queries())
        distances = {row["title"]: row["distance"] for row in result["neighbors"]}
        self.assertEqual(distances["Paper A"], "near")
        self.assertEqual(distances["Paper B"], "very-far")

    def test_taxonomy_reuses_distance_layer(self):
        client = ScriptedClient(rerank=[
            {"neighborId": "nb-01", "purpose": 0.9, "mechanism": 0.9,
             "evaluation": 0.1, "application": 0.1},
            {"neighborId": "nb-02", "purpose": 0.1, "mechanism": 0.1,
             "evaluation": 0.9, "application": 0.9},
        ])
        with SearchPatches():
            result = neighbors.find_neighbors_v2(
                {"problem": "base idea"}, max_neighbors=8, client=client,
                max_queries=2, queries=_queries())
        groups = {group["distance"]: group for group in result["taxonomy"]}
        self.assertEqual(groups["near"]["neighborIds"], ["nb-01"])
        self.assertEqual(groups["very-far"]["count"], 1)
        self.assertEqual(groups["near"]["contributionTypes"], ["paper"])
        self.assertTrue(all(row["contributionType"] == "paper"
                            for row in result["neighbors"]))

    def test_degraded_rerank_marks_unknown(self):
        with SearchPatches():
            result = neighbors.find_neighbors_v2(
                {"problem": "base idea"}, max_neighbors=8, client=None,
                max_queries=2, queries=_queries())
        self.assertTrue(all(row["distance"] == "unknown"
                            for row in result["neighbors"]))


if __name__ == "__main__":
    unittest.main()
