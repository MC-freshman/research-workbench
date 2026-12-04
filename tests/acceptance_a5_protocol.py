#!/usr/bin/env python3
"""A5：P9 检索协议补 2 条查询后重跑，并记录 S2 429 的有限重试与降级。

默认 dry-run（只生成协议、不联网）；加 ``--write`` 才执行检索并写
``docs/a5-protocol-20261205/``。不写 projects/，不改 P9 原始产物。
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import protocol  # noqa: E402
from app.domain import DomainProfile  # noqa: E402

PROJECT_ID = "prj-b99cd428"
TOPIC = "FAILPLAN gate UNDECIDED silent fail-open"
PROTOCOL_ID = "sp-20261205-a5-01"
OUT_DIR = ROOT / "docs" / "a5-protocol-20261205"
QUERIES = [
    {"id": "q1", "dimension": "robustness", "origin": "seed",
     "text": "silent no-op security gate UNDECIDED fail-open AI agent tooling",
     "synonymsUsed": ["silent no-op", "gate bypass", "fail-open"]},
    {"id": "q2", "dimension": "robustness", "origin": "a5-supplement",
     "text": "tool permission boundary undecided OR fail-open agent framework gate",
     "synonymsUsed": ["permission boundary", "undecided"]},
    {"id": "q3", "dimension": "robustness", "origin": "a5-supplement",
     "text": "silent bypass OR no-op security check AI agent tooling",
     "synonymsUsed": ["silent bypass", "no-op check"]},
]


def build():
    domain = DomainProfile.load(ROOT / "domain" / "security-agent.json")
    # 与 P9 对齐的轻量预算：每源每查询 5 条，避免把 50 条默认值当成覆盖。
    budgets = {"maxQueriesPerSource": 5, "maxResultsPerQuery": 5,
               "maxPapersDownload": 1, "maxLlmCalls": 1, "maxWallMinutes": 10}
    return protocol.build_protocol(PROJECT_ID, domain, TOPIC, QUERIES,
                                   protocol_id=PROTOCOL_ID, budgets=budgets)


def summary(document, records=None):
    rows = []
    for source in document.get("sources") or []:
        rows.append({key: source.get(key) for key in
                     ("id", "status", "retrieved", "hits", "retries", "degraded",
                      "error", "reason")})
    payload = {"protocolId": document["protocolId"],
               "queries": [row["text"] for row in document["queries"]],
               "queryCount": len(document["queries"]), "sources": rows,
               "scopeCaveats": [
                   "3 条查询不是系统综述；结论只覆盖这些查询与当前可用源。",
                   "单库（如仅 OpenAlex）返回时，不能把“本次未检出”写成“领域不存在”。",
                   "S2 429 降级后检索面变窄，需在结论中显式标注 unavailable 与 retries。",
               ]}
    if records is not None:
        payload["counts"] = protocol.search_counts(records)
        payload["retrieved"] = [
            {key: row.get(key) for key in
             ("source", "title", "doi", "year", "venue", "url", "matchedQuery")}
            for row in records]
    return payload


def main(argv=None):
    parser = argparse.ArgumentParser(description="A5 协议补查询重跑")
    parser.add_argument("--write", action="store_true", help="执行真实检索并落盘")
    args = parser.parse_args(argv)
    document = build()
    if not args.write:
        estimated = sum(3 for _ in document["queries"]) + 3
        print(json.dumps({"dryRun": True, "protocolId": PROTOCOL_ID,
                          "queries": len(document["queries"]),
                          "sources": len(document["sources"]),
                          "estimatedHttpCalls": estimated,
                          "note": "预计每条查询 3 次（OpenAlex/arXiv/S2），主查询另加 GitHub×2 + NVD"},
                         ensure_ascii=False, indent=1))
        return 0
    executed, records = protocol.execute_search(document)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "search-protocol.json").write_text(
        json.dumps(executed, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8", newline="\n")
    report = summary(executed, records)
    (OUT_DIR / "a5-rerun.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8", newline="\n")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
