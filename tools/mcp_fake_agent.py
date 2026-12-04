"""假 agent：通过 stdio 走完 MCP 的 next → validate → submit → status。

用途：P2 验收与联调。它不调用任何模型，答案来自 --answer-file；
真实 harness agent 应替换本脚本的“读答案”部分。

用法：
  python tools/mcp_fake_agent.py --project prj-x --run-id run-x --answer-file answer.json
  python tools/mcp_fake_agent.py --project prj-x --run-id run-x --check-invalid
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class Client:
    def __init__(self, command):
        self.proc = subprocess.Popen(command, cwd=str(ROOT), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, text=True,
                                     encoding="utf-8", errors="replace")
        self.seq = 0

    def call(self, method, params=None):
        self.seq += 1
        request = {"jsonrpc": "2.0", "id": self.seq, "method": method,
                   "params": params or {}}
        self.proc.stdin.write(json.dumps(request, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("server closed stdout during " + method)
        response = json.loads(line)
        if "error" in response:
            raise RuntimeError("rpc error: %s" % response["error"])
        return response.get("result")

    def close(self):
        try:
            self.proc.stdin.close()
        except Exception:  # noqa: BLE001 - best effort shutdown
            pass
        self.proc.kill()


def payload(result):
    return (result or {}).get("structuredContent") or {}


def main(argv=None):
    parser = argparse.ArgumentParser(description="fake MCP agent for P2 acceptance")
    parser.add_argument("--data-dir", default=str(ROOT / "projects"))
    parser.add_argument("--project", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--answer-file")
    parser.add_argument("--check-invalid", action="store_true")
    args = parser.parse_args(argv)

    client = Client([sys.executable, str(ROOT / "mcp_server.py"),
                     "--data-dir", args.data_dir, "--project", args.project,
                     "--run-id", args.run_id])
    try:
        init = client.call("initialize", {"protocolVersion": "2025-06-18"})
        print("initialized:", init["serverInfo"]["name"], init["serverInfo"]["version"])
        tools = client.call("tools/list")["tools"]
        print("tools:", ",".join(item["name"] for item in tools))

        if args.check_invalid:
            status = client.call("tools/call", {
                "name": "research_task_status",
                "arguments": {"taskId": "req-000000000000000000000000"}})
            if not status.get("isError"):
                raise SystemExit("invalid taskId was not rejected")
            print("INVALID_REJECTED:", status["content"][0]["text"])
            return 0

        task = payload(client.call("tools/call", {
            "name": "research_next_task", "arguments": {}})).get("task")
        if not task:
            print("NO_TASK")
            return 0
        print("leased:", task["taskId"], "attempts=", task.get("attempts"),
              "lease=", (task.get("lease") or {}).get("leaseId"))

        answer = {"claims": []}
        if args.answer_file:
            answer = json.loads(Path(args.answer_file).read_text(encoding="utf-8"))
        check = payload(client.call("tools/call", {
            "name": "research_validate_result",
            "arguments": {"taskId": task["taskId"], "result": answer}}))
        print("validated:", json.dumps(check, ensure_ascii=False))

        first = payload(client.call("tools/call", {
            "name": "research_submit_result",
            "arguments": {"taskId": task["taskId"], "result": answer,
                          "agentMeta": {"agentId": "fake-agent",
                                        "modelLabel": "none"}}}))
        second = payload(client.call("tools/call", {
            "name": "research_submit_result",
            "arguments": {"taskId": task["taskId"], "result": answer}}))
        print("submitted:", first.get("status"), "replay:", second.get("status"))

        status = payload(client.call("tools/call", {
            "name": "research_task_status",
            "arguments": {"taskId": task["taskId"]}}))
        print("status:", status.get("status"), "attempts=", status.get("attempts"))
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
