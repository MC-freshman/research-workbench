import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.domain import DomainError, DomainProfile  # noqa: E402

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

    def test_scope_dimensions_budgets_exposed(self):
        summary = self.profile.summary()
        self.assertGreaterEqual(summary["evaluationDimensionCount"], 3)
        self.assertEqual(summary["budgets"]["maxQueriesPerSource"], 5)
        self.assertTrue(summary["budgets"]["maxWallMinutes"])

    def test_domain_lock_is_stable_and_recomputable(self):
        lock = self.profile.lock_payload()
        self.assertEqual(lock["schema"], "research-domain-lock/v1")
        self.assertEqual(len(lock["domainSha256"]), 64)
        self.assertEqual(lock["domainSha256"], self.profile.lock_sha256())
        self.assertEqual(lock["catalog"]["sha256"], self.profile.catalog_sha256())
        self.assertEqual(lock["domainSha256"], self.profile.lock_payload()["domainSha256"])

    def test_lock_changes_when_dimension_changes(self):
        document = copy.deepcopy(self.profile.document)
        document["evaluationDimensions"][0]["definition"] += "（改）"
        changed = DomainProfile(document, self.profile.catalog, self.profile.source_path)
        self.assertNotEqual(changed.lock_sha256(), self.profile.lock_sha256())

    def test_missing_scope_rejected(self):
        document = copy.deepcopy(self.profile.document)
        document.pop("scope")
        with self.assertRaises(DomainError):
            DomainProfile(document, self.profile.catalog, self.profile.source_path)

    def test_duplicate_dimension_rejected(self):
        document = copy.deepcopy(self.profile.document)
        document["evaluationDimensions"][1]["id"] = document["evaluationDimensions"][0]["id"]
        with self.assertRaises(DomainError):
            DomainProfile(document, self.profile.catalog, self.profile.source_path)

    def test_example_bio_template_loads(self):
        profile = DomainProfile.load(ROOT / "domain" / "example-bio.json")
        self.assertEqual(profile.lock_payload()["domainId"], "biomed-microbiome")
        self.assertGreaterEqual(len(profile.document["evaluationDimensions"]), 3)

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
