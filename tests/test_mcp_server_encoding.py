"""D-A6-02 回归：cp936 stdout 下含 U+2217 的 JSON-RPC 响应不得崩溃。"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import mcp_server
from app.bridge_store import BridgeStore


class Cp936Stream:
    """模拟无法 reconfigure、按 cp936 编码的宿主管道。"""

    encoding = "cp936"

    def __init__(self):
        self.parts = []

    def reconfigure(self, **kwargs):
        raise AttributeError("stream does not support reconfigure")

    def write(self, text):
        text.encode(self.encoding)
        self.parts.append(text)

    def flush(self):
        pass


class EncodingTests(unittest.TestCase):
    def test_force_utf8_reconfigures_pipe(self):
        raw = io.BytesIO()
        stream = io.TextIOWrapper(raw, encoding="cp936", newline="")
        mcp_server._force_utf8(stream)
        stream.write("A∗B\n")
        stream.flush()
        self.assertEqual(raw.getvalue().decode("utf-8"), "A∗B\n")

    def test_write_response_falls_back_to_ascii(self):
        stream = Cp936Stream()
        with mock.patch.object(sys, "stdout", stream):
            mcp_server._write_response({
                "jsonrpc": "2.0",
                "id": 1,
                "result": {"structuredContent": {"text": "A∗B"}},
            })
        payload = json.loads("".join(stream.parts))
        self.assertEqual(payload["result"]["structuredContent"]["text"], "A∗B")

    def test_stdin_cp936_surrogateescape_validate_accepts_chinese(self):
        tmp = tempfile.mkdtemp(prefix="a6-stdin-")
        store = BridgeStore(Path(tmp), "prj-stdin", "run-stdin")
        task_id = "req-" + "e" * 24
        store.ensure_task(task_id, "extract_claims", "v1", "system", "user A∗B",
                          {"type": "object"})
        request = {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                   "params": {"name": "research_validate_result",
                              "arguments": {"taskId": task_id,
                                            "result": {"结论": "通过∗"}}}}
        raw_in = io.BytesIO((json.dumps(request, ensure_ascii=False) + "\n")
                            .encode("utf-8"))
        stdin = io.TextIOWrapper(raw_in, encoding="cp936", errors="surrogateescape",
                                 newline="")
        raw_out = io.BytesIO()
        stdout = io.TextIOWrapper(raw_out, encoding="cp936", newline="")
        stderr = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="")
        with mock.patch.object(sys, "stdin", stdin), \
                mock.patch.object(sys, "stdout", stdout), \
                mock.patch.object(sys, "stderr", stderr):
            code = mcp_server.main(["--data-dir", tmp, "--project", "prj-stdin",
                                    "--run-id", "run-stdin"])
        stdout.flush()
        self.assertEqual(code, 0)
        payload = json.loads(raw_out.getvalue().decode("utf-8"))
        self.assertFalse(payload["result"]["isError"])
        self.assertTrue(payload["result"]["structuredContent"]["ok"])

    def test_validate_and_submit_accept_lone_surrogate(self):
        tmp = tempfile.mkdtemp(prefix="a6-sur-")
        store = BridgeStore(Path(tmp), "prj-sur", "run-sur")
        task_id = "req-" + "f" * 24
        store.ensure_task(task_id, "extract_claims", "v1", "system", "user",
                          {"type": "object"})
        result = {"note": "dirty \udcae byte"}
        validation = store.validate_result(task_id, result)
        self.assertTrue(validation["ok"])
        self.assertGreater(validation["bytes"], 0)
        submitted = store.submit_result(task_id, result)
        self.assertEqual(submitted["status"], "accepted")
        stored = json.loads(store._result_path(task_id).read_text(encoding="utf-8"))
        self.assertEqual(stored["taskId"], task_id)

    def test_invalid_utf8_stdin_returns_readable_error(self):
        raw_in = io.BytesIO(b"\xff\xfe\n")
        stdin = io.TextIOWrapper(raw_in, encoding="cp936", errors="surrogateescape",
                                 newline="")
        raw_out = io.BytesIO()
        stdout = io.TextIOWrapper(raw_out, encoding="cp936", newline="")
        stderr = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", newline="")

        class FakeServer:
            def __init__(self, *args, **kwargs):
                pass

        with mock.patch.object(mcp_server, "McpServer", FakeServer), \
                mock.patch.object(sys, "stdin", stdin), \
                mock.patch.object(sys, "stdout", stdout), \
                mock.patch.object(sys, "stderr", stderr):
            code = mcp_server.main(["--project", "prj-test", "--run-id", "run-test",
                                    "--data-dir", "unused"])
        stdout.flush()
        self.assertEqual(code, 2)
        payload = json.loads(raw_out.getvalue().decode("utf-8"))
        self.assertIn("stdin is not valid UTF-8", payload["error"]["message"])

    def test_main_with_cp936_stdout_does_not_crash(self):
        raw = io.BytesIO()
        stdout = io.TextIOWrapper(raw, encoding="cp936", newline="")

        class FakeServer:
            def __init__(self, *args, **kwargs):
                pass

            def handle(self, request):
                return {"jsonrpc": "2.0", "id": request.get("id"),
                        "result": {"content": [{"type": "text", "text": "A∗B"}],
                                   "structuredContent": {"text": "A∗B"},
                                   "isError": False}}

        stdin = io.StringIO('{"jsonrpc": "2.0", "id": 7, "method": "tools/call"}\n')
        with mock.patch.object(mcp_server, "McpServer", FakeServer), \
                mock.patch.object(sys, "stdin", stdin), \
                mock.patch.object(sys, "stdout", stdout):
            code = mcp_server.main(["--project", "prj-test", "--run-id", "run-test",
                                    "--data-dir", "unused"])
        stdout.flush()
        self.assertEqual(code, 0)
        payload = json.loads(raw.getvalue().decode("utf-8"))
        self.assertEqual(payload["id"], 7)
        self.assertEqual(payload["result"]["structuredContent"]["text"], "A∗B")


if __name__ == "__main__":
    unittest.main()
