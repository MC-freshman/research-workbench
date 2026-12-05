"""A6 真实 stdio MCP 联调驱动：initialize → tools/list → next → validate → submit → status。

结果由调用者提供（answer-file），不是仓库里的假 agent 脚本。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path


class Client:
    def __init__(self, command, cwd):
        self.proc = subprocess.Popen(command, cwd=cwd, stdin=subprocess.PIPE,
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
        except Exception:
            pass
        self.proc.kill()


def call_tool(client, name, arguments):
    result = client.call("tools/call", {"name": name, "arguments": arguments})
    if result.get("isError"):
        raise RuntimeError("%s error: %s" % (name, result["content"][0]["text"]))
    return result.get("structuredContent") or {}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True)
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--project", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--max-tasks", type=int, default=4)
    parser.add_argument("--answer-file")
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args(argv)

    root = Path(args.root)
    client = Client([sys.executable, str(root / "mcp_server.py"),
                     "--data-dir", args.data_dir, "--project", args.project,
                     "--run-id", args.run_id, "--max-tasks", str(args.max_tasks)],
                    cwd=str(root))
    try:
        init = client.call("initialize", {"protocolVersion": "2025-06-18"})
        print("INIT", json.dumps({"name": init["serverInfo"]["name"],
                                  "version": init["serverInfo"]["version"]}))
        tools = client.call("tools/list")["tools"]
        print("TOOLS", ",".join(sorted(item["name"] for item in tools)))
        if args.probe:
            return 0

        task = call_tool(client, "research_next_task", {}).get("task")
        if not task:
            print("NO_TASK")
            return 2
        print("TASK", json.dumps({"taskId": task["taskId"], "callSite": task["callSite"],
                                  "attempts": task["attempts"],
                                  "leaseId": (task.get("lease") or {}).get("leaseId")}))
        second = call_tool(client, "research_next_task", {}).get("task")
        print("SECOND_NEXT", "null" if second is None else second.get("taskId"))

        answer = json.loads(Path(args.answer_file).read_text(encoding="utf-8"))
        check = call_tool(client, "research_validate_result",
                          {"taskId": task["taskId"], "result": answer})
        print("VALIDATE", json.dumps(check, ensure_ascii=False))
        first = call_tool(client, "research_submit_result",
                          {"taskId": task["taskId"], "result": answer,
                           "agentMeta": {"agentId": "trae-host-agent",
                                         "modelLabel": "DeepSeek-V4.1-Flash",
                                         "clientVersion": "a6-stdio"}})
        replay = call_tool(client, "research_submit_result",
                           {"taskId": task["taskId"], "result": answer})
        print("SUBMIT", json.dumps({"first": first.get("status"),
                                    "replay": replay.get("status")}))
        status = call_tool(client, "research_task_status", {"taskId": task["taskId"]})
        print("STATUS", json.dumps({"status": status.get("status"),
                                    "attempts": status.get("attempts"),
                                    "lease": status.get("lease"),
                                    "resultSha256": status.get("resultSha256")},
                                   ensure_ascii=False))
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())
