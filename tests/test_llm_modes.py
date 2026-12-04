"""模型双路径：api（直连远程、读 key）与 bridge（宿主 harness 额度、走 MCP）。"""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import stage1, stage2  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.llm import LLMError, normalize_mode  # noqa: E402
from app.store import ProjectStore  # noqa: E402


class NormalizeModeTests(unittest.TestCase):
    def test_canonical_modes(self):
        self.assertEqual(normalize_mode("api"), "api")
        self.assertEqual(normalize_mode("bridge"), "bridge")
        self.assertEqual(normalize_mode(None), "api")

    def test_direct_is_api_alias(self):
        self.assertEqual(normalize_mode("direct"), "api")

    def test_unknown_mode_rejected(self):
        with self.assertRaises(LLMError):
            normalize_mode("auto")


class DryRunTests(unittest.TestCase):
    """dry-run 只写计划，不应创建任何模型客户端（api 不需要宿主，bridge 不需要 key）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.pid = ProjectStore(self.data_dir, ContractSet(ROOT / "contracts")).create_project(
            "双路径 dry-run")["id"]

    def tearDown(self):
        self.tmp.cleanup()

    def test_stage1_dry_run_creates_no_client(self):
        with mock.patch.object(stage1, "ChatClient",
                               side_effect=AssertionError("dry-run 不应创建客户端")):
            summary = stage1.run(self.pid, "prompt injection", data_dir=self.data_dir,
                                 dry_run=True, llm_mode="api")
        self.assertEqual(summary["status"], "dry-run")

    def test_stage2_dry_run_creates_no_client(self):
        with mock.patch.object(stage2, "ChatClient",
                               side_effect=AssertionError("dry-run 不应创建客户端")):
            summary = stage2.run_stage2(self.pid, topic="prompt injection defense",
                                        data_dir=self.data_dir, dry_run=True,
                                        llm_mode="bridge")
        self.assertEqual(summary["status"], "dry-run")


if __name__ == "__main__":
    unittest.main()
