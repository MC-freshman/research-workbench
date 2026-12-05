import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import stage1  # noqa: E402
from app.bridge import BridgePending  # noqa: E402
from app.bridge_store import BridgeStore  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.store import ProjectStore  # noqa: E402

PAGE = ("Prompt injection attacks can bypass guardrails in LLM agents. "
        "We propose a defense that binds tool permissions to user intent.")
QUOTE = "Prompt injection attacks can bypass guardrails in LLM agents."


def _offline_searcher(text, per_source, include_code):
    """C1 协议检索的离线替身：不发起真实网络请求。"""
    return ([], [{"source": "openalex", "status": "ok", "error": None},
                 {"source": "arxiv", "status": "ok", "error": None},
                 {"source": "semanticscholar", "status": "unavailable",
                  "error": "HTTP 403"}])


class Stage1BridgeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp.name)
        self.project = ProjectStore(self.data_dir, ContractSet(ROOT / "contracts")).create_project(
            "Bridge Test")
        self.project_id = self.project["id"]
        self.run_id = "stage1-bridge-test"

    def tearDown(self):
        self.temp.cleanup()

    def _patches(self):
        entry = {
            "arxivId": "1234.5678", "title": "Bridge Paper", "authors": ["A"],
            "published": "2025-01-01T00:00:00Z", "absUrl": "https://example/abs",
            "abstract": "An abstract about prompt injection.",
            "categories": ["cs.CR"], "pdfUrl": "https://example/pdf",
        }
        search = {"query": "prompt injection", "url": "https://example/search",
                  "total": 1, "entries": [entry]}
        return [
            mock.patch.object(stage1.arxiv, "search", return_value=search),
            mock.patch.object(stage1.arxiv, "download_pdf",
                              side_effect=lambda url, path: Path(path).write_bytes(b"pdf")),
            mock.patch.object(stage1, "_sha256_file", return_value="a" * 64),
            mock.patch.object(stage1, "extract_pages",
                              return_value=[{"page": 1, "text": PAGE}]),
            mock.patch.object(stage1, "chunk_pages",
                              return_value=[{"startPage": 1, "pages": [1], "text": PAGE}]),
            mock.patch.object(stage1.time, "sleep", return_value=None),
            mock.patch.object(stage1, "ChatClient",
                              side_effect=AssertionError("bridge 模式不得创建 api 客户端")),
        ]

    def _start(self):
        patches = self._patches()
        for patch in patches:
            patch.start()
        self.addCleanup(lambda: [patch.stop() for patch in patches])

    def test_pause_submit_resume_backcheck_and_persist(self):
        self._start()
        with self.assertRaises(BridgePending) as ctx:
            stage1.run(self.project_id, "prompt injection", data_dir=self.data_dir,
                       max_papers=1, use_llm=True, llm_mode="bridge",
                       run_id=self.run_id, c1_searcher=_offline_searcher)
        task_id = ctx.exception.task_id

        store = ProjectStore(self.data_dir, ContractSet(ROOT / "contracts"))
        self.assertEqual(store.list_entities(self.project_id, "claim"), [])

        bridge = BridgeStore(self.data_dir, self.project_id, self.run_id)
        submitted = bridge.submit_result(task_id, {"claims": [{
            "kind": "method", "text": "提示注入可绕过护栏，需要绑定工具权限。",
            "quote": QUOTE, "page": 1, "confidence": 0.8,
        }]})
        self.assertEqual(submitted["status"], "accepted")

        with self.assertRaises(BridgePending) as gap_ctx:
            stage1.run(self.project_id, "prompt injection", data_dir=self.data_dir,
                       max_papers=1, use_llm=True, llm_mode="bridge",
                       run_id=self.run_id, resume=True, c1_searcher=_offline_searcher)
        gap_task_id = gap_ctx.exception.task_id
        self.assertNotEqual(gap_task_id, task_id)
        self.assertEqual(bridge.get_task(gap_task_id)["callSite"], "synthesize_gaps")

        claims = store.list_entities(self.project_id, "claim")
        self.assertEqual(len(claims), 1)
        gap_answer = {"gaps": [{
            "statement": "提示注入防御缺少统一的工具权限对照实验。",
            "regionType": "context-gap",
            "evidenceClaimIds": [claims[0]["id"]],
            "confidence": 0.6,
            "scores": {"novelty": 0.6, "feasibility": 0.6,
                       "impact": 0.6, "evidenceStrength": 0.5},
            "rationale": "仅见单篇主张，缺少系统对照。",
        }]}
        self.assertEqual(bridge.submit_result(gap_task_id, gap_answer)["status"], "accepted")

        summary = stage1.run(self.project_id, "prompt injection", data_dir=self.data_dir,
                             max_papers=1, use_llm=True, llm_mode="bridge",
                             run_id=self.run_id, resume=True,
                             c1_searcher=_offline_searcher)
        self.assertEqual(summary["claims"], 1)
        self.assertEqual(summary["spans"], 1)
        self.assertEqual(summary["llmMode"], "bridge")
        self.assertTrue(summary["bridgeStore"])
        self.assertEqual(len(summary["gaps"]), 1)
        self.assertEqual(summary["gaps"][0]["regionType"], "context-gap")

        claims = store.list_entities(self.project_id, "claim")
        self.assertEqual(len(claims), 1)
        spans = store.list_entities(self.project_id, "evidence_span")
        self.assertEqual(len(spans), 1)
        self.assertTrue(spans[0]["payload"]["verified"])
        self.assertEqual(spans[0]["payload"]["quote"], QUOTE)
        self.assertEqual(spans[0]["payload"]["sourceSha256"], "a" * 64)

    def test_pending_task_remains_queued_for_host(self):
        self._start()
        with self.assertRaises(BridgePending) as ctx:
            stage1.run(self.project_id, "prompt injection", data_dir=self.data_dir,
                       max_papers=1, use_llm=True, llm_mode="bridge",
                       run_id=self.run_id, c1_searcher=_offline_searcher)
        bridge = BridgeStore(self.data_dir, self.project_id, self.run_id)
        task = bridge.get_task(ctx.exception.task_id)
        self.assertEqual(task["status"], "queued")
        self.assertIsNone(task["lease"])
        leased = bridge.next_task()
        self.assertEqual(leased["taskId"], ctx.exception.task_id)
        self.assertEqual(leased["status"], "leased")
        self.assertEqual(leased["attempts"], 1)

    def test_pending_is_not_swallowed_as_degradation(self):
        self._start()
        with self.assertRaises(BridgePending) as ctx:
            stage1.run(self.project_id, "prompt injection", data_dir=self.data_dir,
                       max_papers=1, use_llm=True, llm_mode="bridge",
                       run_id=self.run_id, c1_searcher=_offline_searcher)
        self.assertRegex(ctx.exception.task_id, r"^req-[0-9a-f]{24}$")
        report_dir = self.data_dir / self.project_id / "reports"
        self.assertFalse(list(report_dir.glob("stage1-*.md")),
                         "暂停时不应生成完成态报告")


if __name__ == "__main__":
    unittest.main()
