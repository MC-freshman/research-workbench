import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import arxiv, llm, stage1  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.coverage import build_coverage, synthesize_gaps  # noqa: E402
from app.domain import DomainProfile  # noqa: E402
from app.extract import extract_claims, salvage_claims  # noqa: E402
from app.llm import LLMJsonError  # noqa: E402
from app.pdftext import _split_text, chunk_pages  # noqa: E402
from app.stage1 import _extraction_section  # noqa: E402
from app.store import ProjectStore  # noqa: E402

FEED = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <opensearch:totalResults xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">2</opensearch:totalResults>
  <entry>
    <id>http://arxiv.org/abs/2401.00001v1</id>
    <title>Test Paper One</title>
    <summary>We study prompt injection.</summary>
    <published>2024-01-02T00:00:00Z</published>
    <updated>2024-01-03T00:00:00Z</updated>
    <author><name>Alice</name></author>
    <author><name>Bob</name></author>
    <link title="pdf" href="http://arxiv.org/pdf/2401.00001v1"/>
    <category term="cs.CR"/>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2401.00002v2</id>
    <title>Test Paper Two</title>
    <summary>We study agent sandbox.</summary>
    <published>2024-02-02T00:00:00Z</published>
    <updated>2024-02-03T00:00:00Z</updated>
    <author><name>Carol</name></author>
    <link title="pdf" href="http://arxiv.org/pdf/2401.00002v2"/>
    <category term="cs.AI"/>
  </entry>
</feed>"""


class FakeClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = 0

    def complete_json(self, system, user, temperature=0.2, max_tokens=4000):
        self.calls += 1
        return self.payload, {"total_tokens": 10}


class ArxivTests(unittest.TestCase):
    def test_parse_feed(self):
        entries, total = arxiv.parse_feed(FEED.encode("utf-8"))
        self.assertEqual(total, 2)
        self.assertEqual(entries[0]["arxivId"], "2401.00001")
        self.assertEqual(entries[0]["title"], "Test Paper One")
        self.assertEqual(entries[0]["authors"], ["Alice", "Bob"])
        self.assertIn("pdf/2401.00001v1", entries[0]["pdfUrl"])
        self.assertEqual(entries[1]["categories"], ["cs.AI"])

    def test_invalid_feed(self):
        with self.assertRaises(arxiv.ArxivError):
            arxiv.parse_feed(b"not xml")

    def test_build_query_and_categories(self):
        self.assertEqual(
            arxiv.build_query("LLM agent sandbox escape", ["cs.CR", "cs.AI"]),
            "(all:LLM AND all:agent AND all:sandbox AND all:escape) AND (cat:cs.CR OR cat:cs.AI)")

    def test_build_query_passthrough(self):
        self.assertEqual(arxiv.build_query("all:prompt injection"), "all:prompt injection")

    def test_build_query_stopwords(self):
        self.assertEqual(arxiv.build_query("the defense for agents"),
                         "all:defense AND all:agents")

    def test_build_query_phrase(self):
        self.assertEqual(
            arxiv.build_query('LLM agent "sandbox escape"', ["cs.CR"]),
            '(all:"sandbox escape" AND all:LLM AND all:agent) AND (cat:cs.CR)')


class LlmParseTests(unittest.TestCase):
    def test_strip_fence(self):
        self.assertEqual(llm.strip_code_fence("```json\n{\"a\": 1}\n```"), "{\"a\": 1}")

    def test_extract_json_with_prose(self):
        self.assertEqual(llm.extract_json("结果如下：{\"ok\": true} 完成"), {"ok": True})

    def test_extract_json_failure(self):
        with self.assertRaises(llm.LLMError):
            llm.extract_json("no json here")


class ExtractTests(unittest.TestCase):
    def setUp(self):
        self.pages = {1: "Intro text. Prior work lacks evaluation of agent permissions.",
                      2: "We show that the attack succeeds in 80% of runs."}
        self.chunk = {"startPage": 1, "endPage": 2, "pages": [1, 2],
                      "text": "[[PAGE 1]]\n" + self.pages[1] + "\n[[PAGE 2]]\n" + self.pages[2]}

    def test_quote_verified_and_hallucination_dropped(self):
        client = FakeClient({"claims": [
            {"kind": "limitation", "text": "先前工作缺少评测",
             "quote": "Prior work lacks evaluation of agent permissions.", "page": 1, "confidence": 0.8},
            {"kind": "result", "text": "不存在的引文",
             "quote": "This sentence does not exist in the paper at all.", "page": 2, "confidence": 0.9},
            {"kind": "bad-kind", "text": "x", "quote": "Intro text.", "page": 1},
        ]})
        claims, stats = extract_claims(client, {"title": "T", "abstract": "A"}, self.chunk, self.pages)
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0]["page"], 1)
        self.assertEqual(stats["returned"], 3)
        self.assertEqual(stats["dropped"], 2)
        self.assertEqual(stats["droppedByLiteralCheck"], 1)
        self.assertEqual(stats["droppedInvalid"], 1)

    def test_page_correction(self):
        client = FakeClient({"claims": [
            {"kind": "result", "text": "攻击成功率",
             "quote": "the attack succeeds in 80% of runs", "page": 1, "confidence": 0.7},
        ]})
        claims, _ = extract_claims(client, {"title": "T", "abstract": "A"}, self.chunk, self.pages)
        self.assertEqual(len(claims), 1)
        self.assertEqual(claims[0]["page"], 2)


class SalvageTests(unittest.TestCase):
    def test_salvage_truncated_json(self):
        text = ('{"claims":[{"kind":"method","text":"a","quote":"q1","page":1},'
                '{"kind":"result","text":"b","quote":"q2"')
        items = salvage_claims(text)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["kind"], "method")

    def test_extract_salvages_complete_claims(self):
        class TruncatingClient:
            def complete_json(self, *args, **kwargs):
                raise LLMJsonError("truncated", (
                    '{"claims":[{"kind":"limitation","text":"先前工作缺少评测",'
                    '"quote":"Prior work lacks evaluation of agent permissions.","page":1,'
                    '"confidence":0.8},{"kind":"result","text":"c'))

        pages = {1: "Prior work lacks evaluation of agent permissions."}
        chunk = {"startPage": 1, "endPage": 1, "pages": [1],
                 "text": "[[PAGE 1]]\n" + pages[1]}
        claims, stats = extract_claims(TruncatingClient(), {"title": "T", "abstract": "A"}, chunk, pages)
        self.assertEqual(len(claims), 1)
        self.assertEqual(stats["salvaged"], 1)


class ExtractionReportTests(unittest.TestCase):
    def test_section_has_compliance_rate_and_invariant(self):
        text = "\n".join(_extraction_section(
            {"extracted": 10, "kept": 7, "droppedByLiteralCheck": 2, "schemaInvalid": 1}))
        self.assertIn("抽取质量", text)
        self.assertIn("合规率 70%", text)
        self.assertIn("10 = 7 + 2 + 1", text)

    def test_section_handles_empty_extraction(self):
        text = "\n".join(_extraction_section(
            {"extracted": 0, "kept": 0, "droppedByLiteralCheck": 0, "schemaInvalid": 0}))
        self.assertIn("没有可统计的抽取结果", text)


class ChunkTests(unittest.TestCase):
    def test_split_and_chunk(self):
        pages = [{"page": 1, "text": "A " * 3000}, {"page": 2, "text": "B " * 3000}]
        chunks = chunk_pages(pages, max_chars=1000, page_limit=2)
        self.assertGreaterEqual(len(chunks), 6)
        self.assertEqual(chunks[0]["startPage"], 1)
        self.assertIn("[[PAGE 1]]", chunks[0]["text"])
        self.assertEqual(chunks[-1]["endPage"], 2)

    def test_split_text_short(self):
        self.assertEqual(_split_text("one paragraph", 1000), ["one paragraph"])


class CoverageTests(unittest.TestCase):
    def setUp(self):
        self.domain = {
            "synonymGroups": [
                {"canonical": "prompt injection", "aliases": ["提示注入"]},
                {"canonical": "sandbox escape", "aliases": ["沙箱逃逸"]},
            ],
            "terms": {"en": ["agent permission"], "zh": []},
        }
        self.papers = [
            {"payload": {"id": "pap-1", "title": "Prompt injection study", "abstract": ""}},
            {"payload": {"id": "pap-2", "title": "Another prompt injection paper", "abstract": ""}},
            {"payload": {"id": "pap-3", "title": "Sandbox escape", "abstract": ""}},
        ]
        self.claims = [
            {"payload": {"id": "clm-1", "paperId": "pap-1", "text": "prompt injection is hard", "kind": "problem"}},
            {"payload": {"id": "clm-2", "paperId": "pap-2", "text": "prompt injection remains open", "kind": "limitation"}},
            {"payload": {"id": "clm-3", "paperId": "pap-3", "text": "sandbox escape works", "kind": "result"}},
        ]

    def test_coverage_statuses(self):
        rows = build_coverage(self.domain, self.papers, self.claims)
        by_term = {row["term"]: row for row in rows}
        self.assertEqual(by_term["prompt injection"]["status"], "covered")
        self.assertEqual(by_term["sandbox escape"]["status"], "partially-covered")
        self.assertEqual(by_term["agent permission"]["status"], "uncovered")

    def test_gap_unknown_evidence_rejected_then_heuristic(self):
        client = FakeClient({"gaps": [{"statement": "存在空白", "regionType": "uncovered",
                                       "evidenceClaimIds": ["clm-missing"], "confidence": 0.5,
                                       "scores": {"novelty": 0.5, "feasibility": 0.5,
                                                  "impact": 0.5, "evidenceStrength": 0.5}}]})
        coverage = build_coverage(self.domain, self.papers, self.claims)
        search_meta = {"query": "all:test", "accessedAt": "2026-12-03T00:00:00Z", "unvisited": ["OpenAlex"]}
        gaps, _ = synthesize_gaps(client, "test", self.claims, coverage, search_meta)
        self.assertTrue(gaps)
        self.assertTrue(all(gap["regionType"] in {"uncovered", "partially-covered"} for gap in gaps))
        self.assertTrue(all(gap["searchBoundary"]["queries"] == ["all:test"] for gap in gaps))


class C1PipelineTests(unittest.TestCase):
    """stage1 主链的协议 / 筛查 / 覆盖矩阵 / G0–G5 接线。"""

    def _searcher(self, text, per_source, include_code):
        return ([], [{"source": "openalex", "status": "ok", "error": None},
                     {"source": "arxiv", "status": "ok", "error": None},
                     {"source": "semanticscholar", "status": "unavailable",
                      "error": "HTTP 403"}])

    def test_pipeline_writes_artifacts_and_screens_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            store = ProjectStore(data_dir, ContractSet(ROOT / "contracts"))
            project_id = store.create_project("C1 接线")["id"]
            profile = DomainProfile.load(ROOT / "domain" / "security-agent.json")
            paper = store.create_entity(project_id, "paper", {
                "title": "Agent tool boundary", "year": 2024,
                "fullTextStatus": "parsed", "venue": "arXiv"})
            claim = store.create_entity(project_id, "claim", {
                "paperId": paper["id"], "text": "边界缺少对照", "kind": "limitation",
                "status": "unverified", "spanIds": []})
            gap = store.create_entity(project_id, "gap", {
                "statement": "工具边界缺少系统对照", "regionType": "uncovered",
                "confidence": 0.6,
                "searchBoundary": {"queries": ["agent tool boundary"],
                                   "databases": ["arxiv"],
                                   "accessedAt": "2026-12-05T00:00:00Z"},
                "representativeWorkIds": [paper["id"]],
                "counterexampleIds": [],
                "dimension": "robustness",
                "evidenceClaimIds": [claim["id"]],
                "scores": {"novelty": 0.5, "feasibility": 0.5,
                           "impact": 0.5, "evidenceStrength": 0.5},
                "priority": 50, "status": "candidate", "notes": "测试"})
            warnings = []
            result = stage1._c1_evidence_pipeline(
                project_id, data_dir, profile, store, "agent tool boundary",
                [paper], [claim], [gap], warnings, lambda message: None,
                searcher=self._searcher)
            self.assertIsNotNone(result)
            self.assertTrue(Path(result["protocolPath"]).is_file())
            self.assertTrue(Path(result["screeningLogPath"]).is_file())
            self.assertTrue(Path(result["matrixPath"]).is_file())
            self.assertEqual(result["counts"]["identified"], 0)
            self.assertEqual(result["gates"][0]["status"], "screened")
            self.assertEqual(result["gates"][0]["failed"], [])
            stored = store.get_entity(project_id, "gap", gap["id"])
            self.assertEqual(stored["payload"]["status"], "screened")
            self.assertTrue(stored["payload"]["gate"]["g0"])

    def test_gap_without_dimension_is_gated_as_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            store = ProjectStore(data_dir, ContractSet(ROOT / "contracts"))
            project_id = store.create_project("C1 维度缺失")["id"]
            profile = DomainProfile.load(ROOT / "domain" / "security-agent.json")
            gap = store.create_entity(project_id, "gap", {
                "statement": "旧口径空白", "regionType": "uncovered", "confidence": 0.5,
                "searchBoundary": {"queries": ["q"], "databases": ["arxiv"],
                                   "accessedAt": "2026-12-05T00:00:00Z"},
                "scores": {"novelty": 0.5, "feasibility": 0.5,
                           "impact": 0.5, "evidenceStrength": 0.5},
                "priority": 50, "status": "candidate", "notes": "旧"})
            result = stage1._c1_evidence_pipeline(
                project_id, data_dir, profile, store, "agent tool boundary",
                [], [], [gap], [], lambda message: None, searcher=self._searcher)
            row = result["gates"][0]
            self.assertTrue(row["gated"])
            self.assertEqual(row["dimension"], "unknown")
            self.assertFalse(row["dimensionKnown"])
            self.assertEqual(row["status"], "candidate")
            self.assertIn("candidate（维度不明，证据不足）", "\n".join(
                stage1._c1_section(result)))
            stored = store.get_entity(project_id, "gap", gap["id"])
            self.assertEqual(stored["payload"]["status"], "candidate")
            self.assertEqual(stored["payload"]["dimension"], "unknown")
            self.assertIn("protocolId", stored["payload"])
            self.assertTrue(stored["payload"]["gate"])


if __name__ == "__main__":
    unittest.main()
