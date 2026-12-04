import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from mcp_server import McpServer  # noqa: E402


class McpServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.server = McpServer(self.temp.name, "prj-mcp", "run-mcp")

    def tearDown(self):
        self.temp.cleanup()

    def _call(self, name, arguments=None, request_id=1):
        response = self.server.handle({
            "jsonrpc": "2.0", "id": request_id, "method": "tools/call",
            "params": {"name": name, "arguments": arguments or {}},
        })
        return response["result"]

    def test_initialize_and_tools_list(self):
        init = self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                   "params": {"protocolVersion": "2025-06-18"}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "research-workbench-bridge")
        self.assertEqual(init["result"]["serverInfo"]["version"], "1.0.1")
        instructions = init["result"]["instructions"]
        self.assertIn("一个 server 实例只绑定一个 project + 一个 run", instructions)
        self.assertIn("不得并发共用同一实例", instructions)
        self.assertIn("verified、sourceSha256、entityId、spanIds、claimId", instructions)
        listed = self.server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools = listed["result"]["tools"]
        names = [tool["name"] for tool in tools]
        self.assertEqual(names, ["research_next_task", "research_submit_result",
                                 "research_task_status", "research_validate_result"])
        descriptions = {tool["name"]: tool["description"] for tool in tools}
        self.assertIn("不得并发共用", descriptions["research_next_task"])
        self.assertIn("只能通过本工具提交", descriptions["research_submit_result"])
        self.assertIn("maxTasks", descriptions["research_submit_result"])
        self.assertIn("只读", descriptions["research_task_status"])
        self.assertIn("仍需调用 research_submit_result",
                      descriptions["research_validate_result"])

    def test_next_task_null_when_empty(self):
        result = self._call("research_next_task")
        self.assertEqual(result["structuredContent"], {"task": None})

    def test_full_task_cycle(self):
        task_id = self.server.store.task_id("extract_claims", "v1", "S", "U")
        self.server.store.ensure_task(task_id, "extract_claims", "v1", "S", "U")
        next_result = self._call("research_next_task")["structuredContent"]
        self.assertEqual(next_result["task"]["taskId"], task_id)
        self.assertEqual(next_result["task"]["status"], "leased")
        submitted = self._call("research_submit_result", {
            "taskId": task_id, "result": {"claims": []},
            "agentMeta": {"agentId": "test-agent", "reportedUsage": {"total_tokens": 3}},
        })["structuredContent"]
        self.assertEqual(submitted["status"], "accepted")
        status = self._call("research_task_status", {"taskId": task_id})["structuredContent"]
        self.assertEqual(status["status"], "accepted")
        replay = self._call("research_submit_result", {
            "taskId": task_id, "result": {"claims": []}})["structuredContent"]
        self.assertEqual(replay["status"], "replayed")

    def test_validate_rejects_forbidden_field(self):
        task_id = self.server.store.task_id("extract_claims", "v1", "S", "U")
        self.server.store.ensure_task(task_id, "extract_claims", "v1", "S", "U")
        result = self._call("research_validate_result", {
            "taskId": task_id, "result": {"claims": [{"verified": True}]}})
        self.assertTrue(result["isError"])
        self.assertIn("FORBIDDEN_FIELD", result["content"][0]["text"])

    def test_unknown_method_and_tool(self):
        response = self.server.handle({"jsonrpc": "2.0", "id": 9, "method": "nope"})
        self.assertEqual(response["error"]["code"], -32601)
        result = self._call("research_nope")
        self.assertTrue(result["isError"])


if __name__ == "__main__":
    unittest.main()
