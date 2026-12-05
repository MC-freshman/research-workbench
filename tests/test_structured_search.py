"""结构化检索层：DOI/arXiv 直查、标题短语、作者+年份的确定性判定。"""
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import neighbors  # noqa: E402

DOI = "10.48550/arxiv.2510.17276"
TITLE = "Breaking and Fixing Defenses Against Control-Flow Hijacking in Multi-Agent Systems"
WORK = {"id": "W1", "doi": "https://doi.org/" + DOI, "title": TITLE,
        "authors": ["Ada Lovelace", "Alan Turing"], "year": 2026}
ENTRY = {"arxivId": "2510.17276", "title": TITLE, "authors": ["Ada Lovelace"],
         "published": "2026-10-01T00:00:00Z"}


class _Patches:
    def __init__(self, **overrides):
        targets = {
            "openalex.get_by_doi": mock.Mock(return_value=None),
            "openalex.search": mock.Mock(return_value={"works": []}),
            "openalex.search_by_author_year": mock.Mock(return_value={"works": []}),
            "arxiv.get_by_id": mock.Mock(return_value=None),
            "arxiv.search_by_title": mock.Mock(return_value={"entries": []}),
            "semanticscholar.get_paper": mock.Mock(return_value=None),
            "semanticscholar.search_papers": mock.Mock(return_value={"papers": []}),
        }
        targets.update(overrides)
        self.patches = []
        for target, value in targets.items():
            module, name = target.split(".")
            self.patches.append(mock.patch.object(getattr(neighbors, module), name, value))

    def __enter__(self):
        for patch in self.patches:
            patch.start()
        return self

    def __exit__(self, *exc):
        for patch in self.patches:
            patch.stop()


class RefTokenTests(unittest.TestCase):
    def test_arxiv_identifier(self):
        doi, arxiv_id = neighbors._ref_tokens({"identifier": "arXiv:2510.17276"})
        self.assertEqual(arxiv_id, "2510.17276")
        self.assertEqual(doi, "")

    def test_doi_identifier(self):
        doi, arxiv_id = neighbors._ref_tokens({"identifier": "doi:10.1000/xyz.1"})
        self.assertEqual(doi, "10.1000/xyz.1")
        self.assertEqual(arxiv_id, "")

    def test_explicit_fields_win(self):
        doi, arxiv_id = neighbors._ref_tokens(
            {"doi": "10.3390/electronics15215011", "identifier": "arXiv:2510.17276"})
        self.assertEqual(doi, "10.3390/electronics15215011")
        self.assertEqual(arxiv_id, "2510.17276")


class StructuredLookupTests(unittest.TestCase):
    def test_identifier_hit_sets_found_and_canonical(self):
        with _Patches(**{"openalex.get_by_doi": mock.Mock(return_value=WORK)}):
            result = neighbors.structured_lookup(
                {"id": "controlvalve", "identifier": "arXiv:2510.17276",
                 "doi": DOI, "title": "ControlValve"})
        self.assertTrue(result["found"])
        self.assertEqual(result["canonicalTitle"], TITLE)
        self.assertIn("identifier", result["forms"])
        self.assertTrue(result["sources"]["openalex"]["forms"]["identifier"]["hit"])

    def test_title_recovers_when_identifier_misses(self):
        with _Patches(**{"openalex.search": mock.Mock(return_value={"works": [WORK]})}):
            result = neighbors.structured_lookup({
                "id": "x", "identifier": "arXiv:2510.17276",
                "doi": DOI, "title": TITLE})
        self.assertTrue(result["found"])
        self.assertIn("title", result["forms"])
        self.assertTrue(result["sources"]["openalex"]["forms"]["title"]["hit"])

    def test_all_misses_reports_not_found(self):
        with _Patches():
            result = neighbors.structured_lookup(
                {"id": "x", "identifier": "arXiv:2510.17276",
                 "doi": DOI, "title": TITLE})
        self.assertFalse(result["found"])

    def test_author_year_form_is_exercised(self):
        with _Patches(**{
                "openalex.get_by_doi": mock.Mock(return_value=WORK),
                "openalex.search_by_author_year": mock.Mock(return_value={"works": [WORK]}),
        }):
            result = neighbors.structured_lookup(
                {"id": "x", "identifier": "arXiv:2510.17276", "doi": DOI})
        self.assertIn("author-year", result["forms"])
        self.assertTrue(result["sources"]["openalex"]["forms"]["author-year"]["hit"])

    def test_s2_error_is_recorded_not_raised(self):
        from app.semanticscholar import S2Error
        with _Patches(**{
                "openalex.get_by_doi": mock.Mock(return_value=WORK),
                "semanticscholar.get_paper": mock.Mock(side_effect=S2Error("HTTP 429")),
        }):
            result = neighbors.structured_lookup(
                {"id": "x", "identifier": "arXiv:2510.17276", "doi": DOI})
        self.assertTrue(result["found"])
        self.assertEqual(result["sources"]["semanticscholar"]["status"], "unavailable")
        self.assertTrue(any("semanticscholar.identifier" in item
                            for item in result["errors"]))

    def test_arxiv_identifier_hit(self):
        with _Patches(**{"arxiv.get_by_id": mock.Mock(return_value=ENTRY)}):
            result = neighbors.structured_lookup(
                {"id": "x", "identifier": "arXiv:2510.17276", "doi": DOI})
        self.assertTrue(result["found"])
        self.assertTrue(result["sources"]["arxiv"]["forms"]["identifier"]["hit"])
        self.assertEqual(result["canonicalTitle"], TITLE)

    def test_empty_reference_is_safe(self):
        with _Patches():
            result = neighbors.structured_lookup({})
        self.assertFalse(result["found"])
        self.assertEqual(result["forms"], [])


if __name__ == "__main__":
    unittest.main()
