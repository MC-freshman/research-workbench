"""P2：用假 agent 通过 stdio 走完 next → validate → submit → status。"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from app.bridge_store import BridgeStore

ROOT = Path(__file__).resolve().parent.parent
AGENT = ROOT / "tools" / "mcp_fake_agent.py"


class McpStdioAgentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.tmp.name)
        self.project = "prj-p2"
        self.run_id = "run-p2"
        self.task_id = "req-" + "a" * 24
        self.store = BridgeStore(self.data_dir, self.project, self.run_id)
        self.store.ensure_task(self.task_id, "extract_claims", "extract-v1",
                               "system prompt", "user prompt", {"type": "object"})
        self.answer = self.data_dir / "answer.json"
        self.answer.write_text(json.dumps({"claims": [{"kind": "method",
                                                       "text": "demo",
                                                       "quote": "demo"}]}),
                               encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *extra):
        return subprocess.run(
            [sys.executable, str(AGENT), "--data-dir", str(self.data_dir),
             "--project", self.project, "--run-id", self.run_id, *extra],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=60)

    def test_next_submit_status_cycle(self):
        done = self._run("--answer-file", str(self.answer))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("lease= lease-", done.stdout)
        self.assertIn("submitted: accepted replay: replayed", done.stdout)
        self.assertIn("status: accepted", done.stdout)
        task = self.store.get_task(self.task_id)
        self.assertEqual(task["status"], "accepted")
        self.assertEqual(task["attempts"], 1)
        self.assertIsNone(task["lease"])

    def test_invalid_task_id_is_rejected(self):
        done = self._run("--check-invalid")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("INVALID_REJECTED", done.stdout)
        self.assertIn("NOT_FOUND", done.stdout)


if __name__ == "__main__":
    unittest.main()
