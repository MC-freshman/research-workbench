#!/usr/bin/env python3
"""A3：对 b99 已解析论文跑一次全文级贡献比较（真实 LLM，1 次调用）。

默认 dry-run：只装配邻居与全文章节摘要，不调用模型。
``--write`` 才调用 diff.build_diff_table 并写 docs/a3-fulltext-20261205/。
只读 b99 项目，不写 projects/。
"""
import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import diff  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.llm import ChatClient  # noqa: E402
from app.stage2 import _fulltext_digests  # noqa: E402
from app.store import ProjectStore  # noqa: E402

PROJECT_ID = "prj-b99cd428"
OUT_DIR = ROOT / "docs" / "a3-fulltext-20261205"
CANDIDATE = {
    "problemStatement": "LLM 智能体框架在门控返回 UNDECIDED 时，编排器是否把它当作无反对意见而继续合入或执行",
    "falsifiableHypothesis": "W3 严格门控给出 UNDECIDED 后，productive 编排器仍会合入并执行，strict 编排器不会",
}


def _neighbors(store):
    rows = []
    for paper in store.list_entities(PROJECT_ID, "paper", 500):
        payload = paper.get("payload") or {}
        if payload.get("fullTextStatus") != "parsed":
            continue
        rows.append({
            "neighborId": "nb-%02d" % (len(rows) + 1),
            "title": payload.get("title") or "",
            "year": payload.get("year"),
            "venue": payload.get("venue") or "",
            "source": "local-pdf",
            "doi": payload.get("doi"),
            "url": payload.get("url"),
            "abstract": payload.get("abstract") or "",
        })
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description="A3 全文级比较")
    parser.add_argument("--model", default=None)
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    store = ProjectStore(ROOT / "projects", ContractSet(ROOT / "contracts"))
    neighbors = _neighbors(store)[:max(0, args.limit)]
    fulltext = _fulltext_digests(store, PROJECT_ID, neighbors, limit=args.limit)
    payload = {"neighbors": len(neighbors),
               "withFulltext": sorted(fulltext),
               "digestChars": {key: len(value) for key, value in fulltext.items()}}
    if args.dry_run:
        payload["dryRun"] = True
        payload["estimatedLlmCalls"] = 1
        print(json.dumps(payload, ensure_ascii=False, indent=1))
        return 0 if fulltext else 1
    started = time.time()
    try:
        rows, usage = diff.build_diff_table(ChatClient(model=args.model), CANDIDATE,
                                            neighbors, fulltext=fulltext,
                                            compare_limit=args.limit)
    except Exception as exc:  # noqa: BLE001
        report = {"ok": False, "error": repr(exc)[:400],
                  "elapsed": round(time.time() - started, 1), **payload}
        _write(report, None)
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 1
    elapsed = round(time.time() - started, 1)
    report = {"ok": True, "checkedAt": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
              "model": getattr(ChatClient(model=args.model), "model", args.model),
              "usage": usage, "elapsed": elapsed, **payload, "diff": rows}
    _write(report, rows)
    print(json.dumps({key: report[key] for key in
                      ("ok", "neighbors", "withFulltext", "usage", "elapsed",
                       "compareLevel" if "compareLevel" in report else "model")},
                     ensure_ascii=False, indent=1))
    print(json.dumps(rows.get("rows", []), ensure_ascii=False, indent=1)[:2000])
    return 0


def _write(report, rows):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "a3-fulltext.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8", newline="\n")
    lines = ["# A3 全文级贡献比较", "",
             "> 只读 b99；模型：%s；耗时：%ss；token：%s" % (
                 report.get("model"), report.get("elapsed"),
                 json.dumps(report.get("usage") or {}, ensure_ascii=False)), "",
             "- 全文比较（fulltext）：**%d 条**" % len(report.get("withFulltext") or []),
             "- 邻居总数：%d；比较层级：%s" % (
                 report.get("neighbors") or 0,
                 (rows or {}).get("compareLevel") if rows else "not-run"), ""]
    if rows:
        lines += ["| neighbor | 层级 | 风险 | 差异 |", "| --- | --- | --- | --- |"]
        for row in rows.get("rows") or []:
            lines.append("| %s | %s | %s | %s |" % (
                row.get("neighborId"), row.get("compareLevel"), row.get("risk"),
                str(row.get("difference") or "").replace("|", "/")[:120]))
    else:
        lines.append("**未完成**：" + str(report.get("error")))
    (OUT_DIR / "a3-fulltext-report.md").write_text("\n".join(lines) + "\n",
                                                   encoding="utf-8", newline="\n")


if __name__ == "__main__":
    sys.exit(main())
