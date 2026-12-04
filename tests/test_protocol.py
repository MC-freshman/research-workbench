import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import protocol  # noqa: E402
from app.domain import DomainProfile  # noqa: E402


def _queries():
    return [
        {"text": "agent tool boundary", "dimension": "robustness", "origin": "seed"},
        {"text": "sandbox isolation evaluation", "dimension": "base", "origin": "input"},
    ]


def _tri_state_searcher(text, per_source, include_code):
    found = [
        {"source": "openalex", "sourceId": "W-1", "kind": "paper",
         "title": "Paper A", "doi": "10.1000/a", "abstract": "a"},
        {"source": "arxiv", "sourceId": "2401.00001", "kind": "paper",
         "title": "Paper B", "abstract": "b"},
        {"source": "semanticscholar", "sourceId": "S-1", "kind": "paper",
         "title": "Paper C", "abstract": "c"},
    ]
    rows = [
        {"source": "openalex", "status": "ok", "error": None},
        {"source": "arxiv", "status": "error", "error": "TimeoutError()"},
        {"source": "semanticscholar", "status": "unavailable", "error": "HTTP 403"},
    ]
    return found, rows


class ProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = DomainProfile.load(ROOT / "domain" / "security-agent.json")

    def _build(self, queries=None, **kwargs):
        return protocol.build_protocol(
            "prj-aaaaaaaa", self.profile, "agent tool boundary",
            _queries() if queries is None else queries,
            protocol_id="sp-20261204-01", now="2026-12-04T00:00:00Z", **kwargs)

    # ---------- 生成 ----------

    def test_build_binds_domain_lock_and_budgets(self):
        document = self._build()
        self.assertEqual(document["schema"], "research-search-protocol/v1")
        self.assertEqual(document["domainSha256"], self.profile.lock_sha256())
        self.assertEqual(document["budgets"], self.profile.document["budgets"])
        self.assertEqual(document["scope"]["timeWindow"]["rule"], "published")
        self.assertEqual([item["id"] for item in document["queries"]], ["q1", "q2"])
        self.assertEqual(document["queries"][1]["dimension"], "base")

    def test_sources_start_with_tri_state_and_reasons(self):
        document = self._build()
        adapters = [row for row in document["sources"] if row["id"] in protocol.SEARCH_ADAPTERS]
        others = [row for row in document["sources"] if row["id"] not in protocol.SEARCH_ADAPTERS]
        self.assertGreaterEqual(len(adapters), 3)
        for row in document["sources"]:
            self.assertEqual(row["status"], "skipped")
            self.assertTrue(row["reason"])
        for row in adapters:
            self.assertEqual(row["reason"], "not-executed")
        for row in others:
            self.assertEqual(row["reason"], "no-adapter")

    def test_unknown_dimension_rejected(self):
        with self.assertRaises(protocol.ProtocolError) as caught:
            self._build([{"text": "x", "dimension": "not-a-dimension"}])
        self.assertEqual(caught.exception.code, "INVALID_DIMENSION")

    def test_query_budget_enforced(self):
        queries = [{"text": "q%d" % index, "dimension": "base"} for index in range(6)]
        with self.assertRaises(protocol.ProtocolError) as caught:
            self._build(queries)
        self.assertEqual(caught.exception.code, "INVALID_BUDGET")

    def test_skipped_without_reason_rejected(self):
        document = self._build()
        document["sources"][0]["reason"] = None
        with self.assertRaises(protocol.ProtocolError):
            protocol.validate_protocol(document)

    # ---------- 多库检索 ----------

    def test_execute_search_records_tri_state(self):
        document, records = protocol.execute_search(
            self._build(), searcher=_tri_state_searcher, per_source=5)
        rows = {row["id"]: row for row in document["sources"]}
        self.assertEqual(rows["openalex"]["status"], "ok")
        self.assertIsNone(rows["openalex"]["error"])
        self.assertEqual(rows["openalex"]["retrieved"], 2)
        self.assertEqual(rows["arxiv"]["status"], "unavailable")
        self.assertIn("Timeout", rows["arxiv"]["error"])
        self.assertEqual(rows["semantic-scholar"]["status"], "unavailable")
        self.assertEqual(rows["semantic-scholar"]["error"], "HTTP 403")
        self.assertEqual(rows["semantic-scholar"]["retrieved"], 2)
        self.assertEqual(rows["nvd"]["status"], "skipped")
        self.assertEqual(rows["nvd"]["reason"], "not-returned")
        attempted = [row for row in document["sources"]
                     if row["status"] in ("ok", "unavailable")]
        self.assertGreaterEqual(len(attempted), 3)
        self.assertEqual(len(records), 6)
        self.assertEqual(records[0]["matchedDimension"], "robustness")
        protocol.validate_protocol(document)

    def test_execute_search_appends_undeclared_source(self):
        def searcher(text, per_source, include_code):
            return ([{"source": "github-code", "sourceId": "repo:path", "kind": "code",
                      "title": "path"}],
                    [{"source": "github-code", "status": "ok", "error": None}])

        document, _ = protocol.execute_search(self._build(), searcher=searcher, per_source=3)
        rows = {row["id"]: row for row in document["sources"]}
        self.assertEqual(rows["github-code"]["status"], "ok")
        self.assertEqual(rows["github-code"]["role"], "discovery")

    def test_search_counts_dedup(self):
        records = [{"doi": "10.1000/a", "title": "A"},
                   {"doi": "10.1000/A", "title": "A again"},
                   {"arxivId": "2401.00001", "source": "arxiv", "title": "B"}]
        counts = protocol.search_counts(records)
        self.assertEqual(counts["identified"], 3)
        self.assertEqual(counts["deduped"], 2)

    # ---------- 筛查日志 ----------

    def test_screening_log_counts_and_prisma(self):
        document = protocol.build_screening_log(
            "sp-20261204-01",
            {"identified": 100, "deduped": 60, "screened": 60, "eligible": 8, "included": 5},
            [{"workId": "doi:10.1/a", "source": "openalex", "stage": "title-abstract",
              "decision": "exclude", "reasonCode": "out-of-scope",
              "reasonText": "not relevant", "screenedBy": "human",
              "screenedAt": "2026-12-04T00:00:00Z"}])
        self.assertEqual(document["prisma"]["identification"], 100)
        protocol.validate_screening_log(document)

    def test_screening_counts_must_be_monotonic(self):
        counts = {"identified": 10, "deduped": 9, "screened": 9, "eligible": 3, "included": 2}
        with self.assertRaises(protocol.ProtocolError):
            protocol.build_screening_log("sp-20261204-01",
                                         dict(counts, screened=11))

    def test_screening_prisma_mismatch_rejected(self):
        counts = {"identified": 10, "deduped": 9, "screened": 9, "eligible": 3, "included": 2}
        with self.assertRaises(protocol.ProtocolError):
            protocol.build_screening_log(
                "sp-20261204-01", counts,
                prisma={"identification": 10, "screening": 9,
                        "eligibility": 3, "included": 1})

    def test_screening_reason_code_enum(self):
        base = {"workId": "doi:10.1/a", "source": "openalex", "stage": "full-text",
                "screenedBy": "human", "screenedAt": "2026-12-04T00:00:00Z"}
        counts = {"identified": 1, "deduped": 1, "screened": 1, "eligible": 0, "included": 0}
        with self.assertRaises(protocol.ProtocolError):
            protocol.build_screening_log(
                "sp-20261204-01", counts, [dict(base, decision="exclude")])
        with self.assertRaises(protocol.ProtocolError):
            protocol.build_screening_log(
                "sp-20261204-01", counts,
                [dict(base, decision="exclude", reasonCode="made-up")])
        document = protocol.build_screening_log(
            "sp-20261204-01",
            {"identified": 1, "deduped": 1, "screened": 1, "eligible": 1, "included": 1},
            [dict(base, decision="include", reasonCode="other")])
        protocol.validate_screening_log(document)

    # ---------- 落盘回读 ----------

    def test_write_and_read_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp:
            project_dir = Path(temp) / "prj-aaaaaaaa"
            project_dir.mkdir()
            document, _ = protocol.execute_search(
                self._build(), searcher=_tri_state_searcher, per_source=5)
            path = protocol.write_protocol(temp, document)
            self.assertEqual(path.name, "search-protocol.json")
            self.assertEqual(path.parent.name, "sp-20261204-01")
            loaded = protocol.read_protocol(temp, "prj-aaaaaaaa", "sp-20261204-01")
            self.assertEqual(loaded, document)
            self.assertEqual(protocol.protocol_sha256(loaded),
                             protocol.protocol_sha256(document))
            log = protocol.build_screening_log(
                "sp-20261204-01",
                {"identified": 6, "deduped": 3, "screened": 3, "eligible": 1, "included": 1})
            log_path = protocol.write_screening_log(temp, "prj-aaaaaaaa", log)
            self.assertEqual(log_path.name, "screening-log.json")
            self.assertEqual(protocol.read_screening_log(
                temp, "prj-aaaaaaaa", "sp-20261204-01"), log)

    def test_read_missing_protocol(self):
        with tempfile.TemporaryDirectory() as temp:
            (Path(temp) / "prj-aaaaaaaa").mkdir()
            with self.assertRaises(protocol.ProtocolError) as caught:
                protocol.read_protocol(temp, "prj-aaaaaaaa", "sp-20261204-99")
            self.assertEqual(caught.exception.code, "NOT_FOUND")

    def test_protocol_hash_changes_with_content(self):
        document = self._build()
        changed = copy.deepcopy(document)
        changed["queries"][0]["text"] += " changed"
        self.assertNotEqual(protocol.protocol_sha256(document),
                            protocol.protocol_sha256(changed))


if __name__ == "__main__":
    unittest.main()
