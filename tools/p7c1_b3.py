r"""P7-C1 + B3 收口演示（dry-run 先报预算）。

默认 dry-run：不发网络、不调模型，只打印预期 LLM 次数。
--run 才执行：描述层 1 次 + 全文比较 1 次，共 2 次；gap 写入 0 次。

用法：
  .\.venv\Scripts\python.exe tools\p7c1_b3.py
  .\.venv\Scripts\python.exe tools\p7c1_b3.py --run
输出：
  docs/p7c1-b3-20261205/results.json
"""
import json
import os
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

os.environ.setdefault("S2_MAX_RETRIES", "0")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import diff as diff_mod  # noqa: E402
from app import finding_notes, gap_write, graph  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.llm import ChatClient  # noqa: E402
from app.stage2 import _fulltext_digests  # noqa: E402
from app.store import ProjectStore  # noqa: E402

PROJECT_ID = "prj-b99cd428"
OUT = ROOT / "docs" / "p7c1-b3-20261205" / "results.json"
CANDIDATE = {
    "problemStatement": "LLM 智能体框架在门控返回 UNDECIDED 时是否被编排器当作无反对意见继续执行",
    "falsifiableHypothesis": "W3 严格门控给出 UNDECIDED 后，productive 编排器仍会执行，strict 不会",
}
COUNTS = {}
_original_urlopen = urllib.request.urlopen


def _counting_urlopen(request, *args, **kwargs):
    url = getattr(request, "full_url", None) or str(request)
    host = urllib.parse.urlparse(url).netloc
    COUNTS[host] = COUNTS.get(host, 0) + 1
    return _original_urlopen(request, *args, **kwargs)


class CountingClient:
    def __init__(self, inner):
        self.inner = inner
        self.calls = 0
        self.usage = {}

    def complete_json(self, *args, **kwargs):
        self.calls += 1
        data, usage = self.inner.complete_json(*args, **kwargs)
        for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
            self.usage[key] = self.usage.get(key, 0) + int((usage or {}).get(key) or 0)
        return data, usage


def _graph():
    nodes = [
        {"id": "clm-a", "kind": "claim", "label": "Method A",
         "spanIds": ["spn-1"], "family": "static-policy"},
        {"id": "asm-a", "kind": "assumption", "label": "Assumption A",
         "spanIds": ["spn-2"]},
    ]
    edges = [{"id": "e-1", "type": "assumes", "from": "clm-a", "to": "asm-a",
              "spanIds": ["spn-2"]}]
    return graph.build_graph("prj-aaaaaaaa", nodes, edges,
                             created_at="2026-12-05T00:00:00Z")


def _neighbors(store):
    rows = []
    for paper in store.list_entities(PROJECT_ID, "paper", 500):
        payload = paper.get("payload") or {}
        if payload.get("fullTextStatus") != "parsed":
            continue
        rows.append({"neighborId": "nb-%02d" % (len(rows) + 1),
                     "title": payload.get("title") or "",
                     "year": payload.get("year"),
                     "venue": payload.get("venue") or "",
                     "source": "local-pdf", "doi": payload.get("doi"),
                     "abstract": payload.get("abstract") or ""})
    return rows


def _dry_run():
    print(json.dumps({
        "mode": "dry-run",
        "expectedLlmCalls": {"describeFindings": 1, "buildDiffTable": 1,
                             "total": 2, "gapWrite": 0},
        "retrievalHttp": 0,
        "note": "B3 只用已入库 claims/spans，不发起外部检索；gap 写入用临时库。",
    }, ensure_ascii=False, indent=1))


def _run():
    contracts = ContractSet(ROOT / "contracts")
    client = CountingClient(ChatClient())
    urllib.request.urlopen = _counting_urlopen
    try:
        report = graph.compute_findings(_graph())
        described = finding_notes.describe_findings(client, report)

        with tempfile.TemporaryDirectory() as tmp:
            store = ProjectStore(Path(tmp) / "projects", contracts)
            project = store.create_project("p7c1-b3")
            gap_rows = [gap_write.create_gap_from_finding(
                store, project["id"], finding)
                for finding in described.get("findings") or []]

        b99 = ProjectStore(ROOT / "projects", contracts)
        neighbors = _neighbors(b99)
        fulltext = _fulltext_digests(b99, PROJECT_ID, neighbors, limit=3)
        diff, _ = diff_mod.build_diff_table(
            client, CANDIDATE, neighbors, fulltext=fulltext, compare_limit=3)
    finally:
        urllib.request.urlopen = _original_urlopen

    result = {
        "mode": "run",
        "p7c1Describe": {
            "findings": len(described.get("findings") or []),
            "llmUsed": described["description"]["llmUsed"],
            "templateFallbacks": described["description"]["templateFallbacks"],
            "samples": [{"rule": item["rule"],
                         "source": item["descriptionSource"],
                         "description": item["description"][:120]}
                        for item in described.get("findings") or []],
        },
        "p7c1GapWrite": {
            "proposals": len(gap_rows),
            "persisted": sum(1 for row in gap_rows if row["persisted"]),
            "coverage": [row["coverageStatus"] for row in gap_rows],
            "statuses": [row["status"] for row in gap_rows],
        },
        "b3": {
            "neighbors": len(neighbors),
            "units": {key: value.get("unitCount") for key, value in fulltext.items()},
            "degraded": {key: value.get("degraded") for key, value in fulltext.items()},
            "compareLevel": diff.get("compareLevel"),
            "rows": [{"neighborId": row["neighborId"],
                      "compareLevel": row["compareLevel"],
                      "fulltextDegraded": row.get("fulltextDegraded"),
                      "risk": row["risk"]} for row in diff.get("rows") or []],
        },
        "llmCalls": client.calls,
        "tokenCost": client.usage,
        "httpCounts": COUNTS,
        "totalHttp": sum(COUNTS.values()),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({key: result[key] for key in
                      ("p7c1Describe", "p7c1GapWrite", "b3", "llmCalls",
                       "tokenCost", "totalHttp")}, ensure_ascii=False))
    return result


def main():
    if "--run" not in sys.argv:
        _dry_run()
        return
    _run()


if __name__ == "__main__":
    main()
