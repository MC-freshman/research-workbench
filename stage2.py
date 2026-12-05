#!/usr/bin/env python3
"""阶段二 CLI：候选可行性验证（默认不执行实验）。

用法：
  .venv\\Scripts\\python stage2.py --project prj-xxxxxxxx --gap gap-xxxxxxxx
  .venv\\Scripts\\python stage2.py --project prj-xxxxxxxx --topic "LLM agent permission boundary"
  .venv\\Scripts\\python stage2.py --project prj-xxxxxxxx --candidate cnd-xxxxxxxx \\
      --authorize-experiment --experiment-script projects/prj-xxxxxxxx/experiments/min.py
"""
import argparse
import json
import sys

from app.bridge import BridgePending
from app.stage2 import run_stage2


def main(argv=None):
    parser = argparse.ArgumentParser(description="科研研究系统 · 阶段二")
    parser.add_argument("--project", required=True)
    parser.add_argument("--gap", default=None)
    parser.add_argument("--candidate", default=None)
    parser.add_argument("--topic", default=None)
    parser.add_argument("--max-neighbors", type=int, default=8)
    parser.add_argument("--model", default=None)
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--authorize-experiment", action="store_true")
    parser.add_argument("--experiment-script", default=None)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--dry-run", action="store_true", help="只写计划，不检索、不建实体")
    parser.add_argument("--fulltext-compare-limit", type=int, default=3,
                        help="最多用几篇已解析论文做全文贡献比较")
    parser.add_argument("--run-id", default=None, help="指定运行编号，便于续跑")
    parser.add_argument("--resume", action="store_true", help="从最近未完成的检查点续跑")
    parser.add_argument("--search-v2", action="store_true",
                        help="启用贡献结构检索（A1/A2/A4）；默认关闭")
    parser.add_argument("--max-queries", type=int, default=2,
                        help="search-v2 最多使用几条检索式（小流量默认 2）")
    parser.add_argument("--search-per-dim", type=int, default=1,
                        help="search-v2 每个维度最多几条扩展查询")
    parser.add_argument("--citation-expansion", action="store_true",
                        help="启用引文网络一跳扩展（OpenAlex）；默认关闭")
    parser.add_argument("--citation-seeds", type=int, default=2,
                        help="引文扩展使用的种子论文数（小流量默认 2）")
    parser.add_argument("--llm-mode", choices=("api", "bridge"), default="api",
                        help="api=直连远程模型（读 key）；bridge=宿主 harness 额度（走 MCP，不需要 key）")
    parser.add_argument("--max-tasks", type=int, default=64,
                        help="桥接 run 的任务上限（额度闸）")
    parser.add_argument("--isolation", choices=("auto", "wsl", "local"), default="auto",
                        help="实验隔离：auto=优先 WSL 真隔离；wsl=强制真隔离；local=本机受限进程")
    parser.add_argument("--consent-local", action="store_true",
                        help="当次显式同意在本机受限进程跑实验（标注 not-a-security-boundary）")
    parser.add_argument("--score-candidate", action="store_true",
                        help="显式开启 P5 候选评分；默认关闭，避免无意消耗 token")
    parser.add_argument("--evidence-graph", action="store_true",
                        help="在报告中附加 P7 证据图谱 R1/R2 结构空白段；默认关闭")
    args = parser.parse_args(argv)
    try:
        summary = run_stage2(
            args.project, gap_id=args.gap, candidate_id=args.candidate, topic=args.topic,
            max_neighbors=args.max_neighbors, authorize=args.authorize_experiment,
            experiment_script=args.experiment_script, timeout=args.timeout,
            model=args.model, data_dir=args.data_dir, dry_run=args.dry_run,
            fulltext_compare_limit=args.fulltext_compare_limit,
            search_v2=args.search_v2, max_queries=args.max_queries,
            search_per_dim=args.search_per_dim,
            citation_expansion=args.citation_expansion,
            citation_seeds=args.citation_seeds,
            run_id=args.run_id, resume=args.resume, llm_mode=args.llm_mode,
            max_tasks=args.max_tasks, isolation=args.isolation,
            isolation_consent=args.consent_local, score_candidate=args.score_candidate,
            evidence_graph=args.evidence_graph,
            progress=lambda message: print("[stage2] " + message, file=sys.stderr))
    except BridgePending as pending:
        print(json.dumps({"stage": "stage2", "ok": True, "status": "waiting-for-agent",
                          "runId": pending.run_id, "taskId": pending.task_id,
                          "next": "启动 mcp_server.py 让 agent 取任务，完成后用 --resume 继续"},
                         ensure_ascii=False, indent=1))
        return 3
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"stage": "stage2", "ok": False,
                          "error": {"code": getattr(exc, "code", "STAGE2_FAILED"),
                                    "message": str(exc)}}, ensure_ascii=False, indent=1))
        return 2
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
