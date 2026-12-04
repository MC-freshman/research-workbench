import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.domain import DomainProfile  # noqa: E402

CORE_FILES = list((ROOT / "app").glob("*.py"))
FORBIDDEN_TOKENS = [
    "NDSS", "NeurIPS", "USENIX", "ICSE", "AAAI", "NSDI", "CCS",
    "prompt injection", "sandbox escape", "CVE-", "TIFS",
]


class DomainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = DomainProfile.load(ROOT / "domain" / "security-agent.json")

    def test_summary_fields(self):
        summary = self.profile.summary()
        self.assertEqual(summary["id"], "security-agent")
        self.assertEqual(summary["catalog"]["version"], "2026-03-31")
        self.assertEqual(summary["catalog"]["completeness"], "seed")
        self.assertFalse(summary["catalogReady"])
        self.assertGreaterEqual(len(summary["sources"]), 5)

    def test_sources_have_auth(self):
        for source in self.profile.summary()["sources"]:
            self.assertTrue(source["auth"])
            self.assertTrue(source["kind"])

    def test_catalog_full_paper_only(self):
        catalog = self.profile.venue_catalog()
        self.assertTrue(catalog["fullPaperOnly"])
        self.assertIn("Full paper", catalog["fullPaperOnlyNote"])
        self.assertEqual(catalog["unknownPolicy"], "not-listed")

    def test_catalog_ranks_valid(self):
        for venue in self.profile.venue_catalog()["venues"]:
            self.assertIn(venue["rank"], ("A", "B", "C"))
            self.assertIn(venue["type"], ("conference", "journal"))

    def test_process_templates_are_exposed(self):
        summary = self.profile.summary()
        templates = {item["id"]: item for item in summary["processTemplates"]}
        self.assertIn("gap-to-candidate", templates)
        self.assertIn("experiment-prereg", templates)
        self.assertIn("writing-handoff", templates)
        self.assertGreaterEqual(templates["gap-to-candidate"]["stageCount"], 3)
        self.assertTrue(templates["writing-handoff"]["reviewerRoles"])

    def test_core_has_no_domain_constants(self):
        violations = []
        for path in CORE_FILES:
            text = path.read_text(encoding="utf-8")
            for token in FORBIDDEN_TOKENS:
                if token in text:
                    violations.append("%s contains %r" % (path.name, token))
        self.assertEqual(violations, [], violations)


if __name__ == "__main__":
    unittest.main()
