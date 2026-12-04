#!/usr/bin/env python3
"""历史阶段报告只读回填：从既有 JSON 重新生成 Markdown，不调用模型、不改实体。

用法：
  python replay_reports.py --all
  python replay_reports.py --project prj-xxxxxxxx
  python replay_reports.py --project prj-xxxxxxxx --stage stage2
"""
import argparse
import json
import sys

from app.replay import replay_all, replay_project


def main(argv=None):
    parser = argparse.ArgumentParser(description="科研研究系统 · 历史报告回填")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--project", default=None)
    target.add_argument("--all", action="store_true")
    parser.add_argument("--stage", choices=("stage1", "stage2"), action="append", default=None)
    parser.add_argument("--data-dir", default=None)
    args = parser.parse_args(argv)
    stages = tuple(args.stage) if args.stage else ("stage1", "stage2")
    try:
        if args.all:
            result = replay_all(data_dir=args.data_dir, stages=stages)
        else:
            result = replay_project(args.project, data_dir=args.data_dir, stages=stages)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": {"code": getattr(exc, "code", "REPLAY_FAILED"),
                                                  "message": str(exc)}}, ensure_ascii=False, indent=1))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
