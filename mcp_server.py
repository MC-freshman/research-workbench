"""科研研究系统 MCP server（stdio）：只发任务、收结果、报状态、做传输层校验。

不调用模型、不持有凭据、不写实体；运行目录固定在
projects/<pid>/runs/mcp/<runId>/。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from app.bridge_store import BridgeError, BridgeStore

PROTOCOL_VERSION = "2025-06-18"
SERVER_NAME = "research-workbench-bridge"
SERVER_VERSION = "1.0.0"

TOOLS = [
    {
        "name": "research_next_task",
        "description": "取一条待回答任务（带租约）；没有任务时返回 null。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "research_submit_result",
        "description": "提交任务结果；同一 taskId 相同结果幂等重放，不同结果拒绝。",
        "inputSchema": {
            "type": "object",
            "required": ["taskId", "result"],
            "properties": {
                "taskId": {"type": "string", "pattern": "^req-[0-9a-f]{24}$"},
                "result": {"type": "object"},
                "agentMeta": {
                    "type": "object",
                    "properties": {
                        "agentId": {"type": "string"},
                        "modelLabel": {"type": "string"},
                        "clientVersion": {"type": "string"},
                        "reportedUsage": {"type": "object"},
                    },
                    "additionalProperties": False,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "research_task_status",
        "description": "查询任务状态、租约、尝试次数与结果摘要。",
        "inputSchema": {
            "type": "object",
            "required": ["taskId"],
            "properties": {
                "taskId": {"type": "string", "pattern": "^req-[0-9a-f]{24}$"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "research_validate_result",
        "description": "不落库的干跑校验：形状、大小、禁止字段。",
        "inputSchema": {
            "type": "object",
            "required": ["taskId", "result"],
            "properties": {
                "taskId": {"type": "string", "pattern": "^req-[0-9a-f]{24}$"},
                "result": {"type": "object"},
            },
            "additionalProperties": False,
        },
    },
]


class McpServer:
    def __init__(self, data_dir, project_id, run_id, lease_seconds=600,
                 ttl_seconds=900, max_tasks=64):
        self.store = BridgeStore(data_dir, project_id, run_id, max_tasks=max_tasks)
        self.lease_seconds = lease_seconds
        self.ttl_seconds = ttl_seconds

    def _call(self, name, arguments):
        arguments = arguments or {}
        if name == "research_next_task":
            task = self.store.next_task(lease_seconds=self.lease_seconds)
            return {"task": task}
        if name == "research_submit_result":
            return self.store.submit_result(arguments.get("taskId"),
                                            arguments.get("result"),
                                            arguments.get("agentMeta"))
        if name == "research_task_status":
            return self.store.status(arguments.get("taskId"))
        if name == "research_validate_result":
            return self.store.validate_result(arguments.get("taskId"),
                                              arguments.get("result"))
        raise BridgeError("METHOD_NOT_FOUND", "unknown tool: " + str(name))

    def handle(self, request):
        method = request.get("method")
        params = request.get("params") or {}
        request_id = request.get("id")
        is_notification = "id" not in request

        if method == "initialize":
            result = {
                "protocolVersion": params.get("protocolVersion") or PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            }
        elif method in ("notifications/initialized", "initialized"):
            return None
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            try:
                payload = self._call(params.get("name"), params.get("arguments"))
                result = {
                    "content": [{"type": "text",
                                 "text": json.dumps(payload, ensure_ascii=False)}],
                    "structuredContent": payload,
                    "isError": False,
                }
            except BridgeError as exc:
                result = {
                    "content": [{"type": "text",
                                 "text": json.dumps({"error": exc.code, "message": str(exc)},
                                                    ensure_ascii=False)}],
                    "isError": True,
                }
        elif method in ("resources/list",):
            result = {"resources": []}
        elif method in ("prompts/list",):
            result = {"prompts": []}
        else:
            if is_notification:
                return None
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32601, "message": "method not found: " + str(method)}}
        if is_notification:
            return None
        return {"jsonrpc": "2.0", "id": request_id, "result": result}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Research Workbench MCP bridge")
    parser.add_argument("--data-dir", default=str(Path.cwd() / "projects"))
    parser.add_argument("--project", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--lease-seconds", type=int, default=600)
    parser.add_argument("--ttl-seconds", type=int, default=900)
    parser.add_argument("--max-tasks", type=int, default=64)
    args = parser.parse_args(argv)
    server = McpServer(args.data_dir, args.project, args.run_id,
                       lease_seconds=args.lease_seconds, ttl_seconds=args.ttl_seconds,
                       max_tasks=args.max_tasks)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except ValueError:
            response = {"jsonrpc": "2.0", "id": None,
                        "error": {"code": -32700, "message": "parse error"}}
        else:
            response = server.handle(request)
        if response is not None:
            sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
