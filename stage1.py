#!/usr/bin/env python3
"""阶段一 CLI：arXiv 采集 → 主张抽取 → 覆盖与空白报告。

用法：
  .venv\\Scripts\\python stage1.py --project prj-xxxxxxxx --topic "prompt injection defenses for LLM agents"
  .venv\\Scripts\\python stage1.py --project prj-xxxxxxxx --topic "..." --max-papers 5 --model glm-4-flash
"""
import argparse
import json
import sys

from app.bridge import BridgePending
from app.stage1 import run


def main(argv=None):
    parser = argparse.ArgumentParser(description="科研研究系统 · 阶段一")
    parser.add_argument("--project", required=True)
    parser.add_argument("--topic", required=True)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--max-papers", type=int, default=3)
    parser.add_argument("--model", default=None)
    parser.add_argument("--pages", type=int, default=10, help="每篇解析的最大页数")
    parser.add_argument("--max-chunks", type=int, default=4, help="每篇最多抽取的块数")
    parser.add_argument("--no-llm", action="store_true", help="只采集与解析，不调用模型")
    parser.add_argument("--dry-run", action="store_true", help="只写计划，不检索、不建实体")
    parser.add_argument("--run-id", default=None, help="指定运行编号，便于续跑")
    parser.add_argument("--resume", action="store_true", help="从最近未完成的检查点续跑")
    parser.add_argument("--llm-mode", choices=("api", "bridge"), default="api",
                        help="api=直连远程模型（读 key）；bridge=宿主 harness 额度（走 MCP，不需要 key）")
    parser.add_argument("--max-tasks", type=int, default=64,
                        help="桥接 run 的任务上限（额度闸）")
    args = parser.parse_args(argv)
    try:
        summary = run(args.project, args.topic, data_dir=args.data_dir,
                      max_papers=args.max_papers, model=args.model, page_limit=args.pages,
                      max_chunks=args.max_chunks, use_llm=not args.no_llm,
                      dry_run=args.dry_run, run_id=args.run_id, resume=args.resume,
                      llm_mode=args.llm_mode, max_tasks=args.max_tasks,
                      progress=lambda message: print("[stage1] " + message, file=sys.stderr))
    except BridgePending as pending:
        print(json.dumps({"stage": "stage1", "ok": True, "status": "waiting-for-agent",
                          "runId": pending.run_id, "taskId": pending.task_id,
                          "next": "启动 mcp_server.py 让 agent 取任务，完成后用 --resume 继续"},
                         ensure_ascii=False, indent=1))
        return 3
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"stage": "stage1", "ok": False,
                          "error": {"code": getattr(exc, "code", "STAGE1_FAILED"),
                                    "message": str(exc)}}, ensure_ascii=False, indent=1))
        return 2
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
