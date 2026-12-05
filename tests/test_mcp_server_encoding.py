"""D-A6-02 回归：cp936 stdout 下含 U+2217 的 JSON-RPC 响应不得崩溃。"""
from __future__ import annotations

import io
import json
import sys
import unittest
from unittest import mock

import mcp_server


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
