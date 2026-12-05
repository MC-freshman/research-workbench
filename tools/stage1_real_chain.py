r"""第九批：阶段一真实产物 → 证据图谱 → gap_write 落库打通。

默认 dry-run：不发网络、不调模型，只报预期调用量。
--run 才执行：b99 副本上跑最小阶段一（1 篇 / 2 页 / 1 块），
再用真实协议/筛查/矩阵跑图谱 finding 的 gap_write。

用法：
  .\.venv\Scripts\python.exe tools\stage1_real_chain.py
  .\.venv\Scripts\python.exe tools\stage1_real_chain.py --run
输出：
  docs/stage1-real-chain-20261205/results.json
  docs/stage1-real-chain-20261205/combined-report.md
"""
import json
import os
import shutil
import sys
import tempfile
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

os.environ.setdefault("S2_MAX_RETRIES", "0")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import coverage_matrix as matrix_mod  # noqa: E402
from app import gap_gate, gap_write, graph, protocol as protocol_mod  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.stage1 import run as stage1_run  # noqa: E402
from app.store import ProjectStore  # noqa: E402

PROJECT_ID = "prj-b99cd428"
TOPIC = "prompt injection defenses for LLM agents"
OUT_DIR = ROOT / "docs" / "stage1-real-chain-20261205"
COUNTS = {}
_original_urlopen = urllib.request.urlopen


def _counting_urlopen(request, *args, **kwargs):
    url = getattr(request, "full_url", None) or str(request)
    host = urllib.parse.urlparse(url).netloc
    COUNTS[host] = COUNTS.get(host, 0) + 1
    return _original_urlopen(request, *args, **kwargs)


def _ts():
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _backup_and_copy():
    backup = Path(tempfile.gettempdir()) / ("b99-backup-stage1-%s" % _ts())
    shutil.copytree(ROOT / "projects" / PROJECT_ID, backup / PROJECT_ID)
    work = Path(tempfile.gettempdir()) / ("b99-stage1-%s" % _ts())
    shutil.copytree(ROOT / "projects" / PROJECT_ID, work / PROJECT_ID)
    return backup, work


def _real_graph(store, paper_id):
    claims = [row for row in store.list_entities(PROJECT_ID, "claim", 500)
              if (row.get("payload") or {}).get("paperId") == paper_id]
    spans = {row["id"]: (row.get("payload") or {})
             for row in store.list_entities(PROJECT_ID, "evidence_span", 2000)}
    claim = next((row for row in claims
                  if (row.get("payload") or {}).get("spanIds")), None)
    if claim is None:
        return None, None
    payload = claim["payload"]
    span_id = payload["spanIds"][0]
    quote = str(spans.get(span_id, {}).get("quote") or payload.get("text") or "")
    nodes = [
        {"id": claim["id"], "kind": "claim", "label": payload["text"][:200],
         "spanIds": [span_id], "family": "static-policy"},
        {"id": "cnd-real", "kind": "condition", "label": quote[:200],
         "spanIds": [span_id]},
    ]
    edges = [{"id": "e-real", "type": "fails_under", "from": claim["id"],
              "to": "cnd-real", "spanIds": [span_id]}]
    return graph.build_graph(PROJECT_ID, nodes, edges), claim


def _pick_dimension(protocol_doc, matrix):
    query_dims = [row.get("dimension") for row in protocol_doc.get("queries") or []]
    summary = matrix.get("summary") or {}
    uncovered = {key for key, value in summary.items()
                 if isinstance(value, dict) and value.get("uncovered") is True}
    for dimension in query_dims:
        if dimension in uncovered:
            return dimension
    return query_dims[0] if query_dims else None


def _dry_run():
    print(json.dumps({
        "mode": "dry-run",
        "expectedLlmCalls": {"extractClaims": 1, "synthesizeGaps": 1, "total": 2},
        "expectedHttp": {"arxivSearch": 1, "pdfDownload": 1, "c1Sources": "约 6-10"},
        "note": "1 篇 / 2 页 / 1 块；gap_write 零 LLM。",
    }, ensure_ascii=False, indent=1))


def _run():
    backup, work = _backup_and_copy()
    before = (len(list((ROOT / "projects" / PROJECT_ID).rglob("*"))),
              sum(p.stat().st_size for p in (ROOT / "projects" / PROJECT_ID).rglob("*") if p.is_file()))
    urllib.request.urlopen = _counting_urlopen
    try:
        summary = stage1_run(PROJECT_ID, TOPIC, data_dir=work, max_papers=1,
                             page_limit=2, max_chunks=1, use_llm=True,
                             progress=lambda _: None)
    finally:
        urllib.request.urlopen = _original_urlopen

    contracts = ContractSet(ROOT / "contracts")
    store = ProjectStore(work, contracts)
    c1 = summary.get("c1") or {}
    protocol_id = c1.get("protocolId")
    protocol_doc = protocol_mod.read_protocol(work, PROJECT_ID, protocol_id)
    screening = protocol_mod.read_screening_log(work, PROJECT_ID, protocol_id)
    matrix = matrix_mod.read_coverage_matrix(work, PROJECT_ID, protocol_id)

    paper_id = (summary.get("papers") or [{}])[0].get("id")
    built_graph, claim = _real_graph(store, paper_id)
    graph_result = None
    if built_graph is not None:
        rules = graph.compute_findings(built_graph)
        finding = (rules.get("findings") or [None])[0]
        dimension = _pick_dimension(protocol_doc, matrix)
        claim_ids = {row["id"] for row in store.list_entities(PROJECT_ID, "claim", 2000)}
        written = gap_write.create_gap_from_finding(
            store, PROJECT_ID, finding, protocol=protocol_doc,
            screening_log=screening, matrix=matrix, claim_ids=claim_ids,
            dimension=dimension)
        reasons = gap_gate.gate_report(written["payload"], protocol_doc, screening,
                                      matrix, claim_ids)
        graph_result = {
            "finding": {"rule": finding["rule"], "regionType": finding["regionType"],
                        "spanIds": finding["spanIds"], "degraded": finding["degraded"]},
            "dimension": dimension,
            "status": written["status"],
            "coverageStatus": written["coverageStatus"],
            "persisted": written["persisted"],
            "gate": written["gate"],
            "failed": {key: value["reason"] for key, value in reasons.items()
                       if not value["passed"]},
            "searchBoundaryKeys": sorted((written["payload"].get("searchBoundary") or {})),
            "protocolId": written["payload"].get("protocolId"),
            "counterexampleSearch": bool(written["payload"].get("counterexampleSearch")),
        }
        p7_text = "\n".join(graph.render_findings_report(rules))
    else:
        p7_text = "## P7 证据图谱（本轮无 claim，未生成）"

    report_path = Path(summary["reportPath"])
    stage1_text = report_path.read_text(encoding="utf-8")
    combined = stage1_text + "\n" + p7_text
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "combined-report.md").write_text(combined, encoding="utf-8")
    headers = [line.strip() for line in combined.splitlines() if line.startswith("## ")]
    result = {
        "mode": "run",
        "stage1": {
            "runId": summary.get("runId"),
            "papers": len(summary.get("papers") or []),
            "claims": summary.get("claims"),
            "gaps": len(summary.get("gaps") or []),
            "warnings": summary.get("warnings"),
            "usage": summary.get("usage"),
        },
        "c1": {
            "protocolId": protocol_id,
            "sources": [{"id": row.get("id"), "status": row.get("status"),
                         "retrieved": row.get("retrieved")}
                        for row in protocol_doc.get("sources") or []],
            "matrixRows": len(matrix.get("rows") or []),
            "matrixSummary": matrix.get("summary"),
            "gateRows": c1.get("gates"),
        },
        "graphGapWrite": graph_result,
        "sections": {"c1": "## C1 空白证据（检索协议 / 筛查 / 覆盖矩阵 / G0–G5）" in combined,
                     "p7": "## P7 证据图谱" in combined,
                     "headers": headers,
                     "duplicateHeaders": sorted({h for h in headers if headers.count(h) > 1})},
        "backup": str(backup),
        "totalHttp": sum(COUNTS.values()),
        "httpCounts": COUNTS,
        "b99Before": {"entries": before[0], "bytes": before[1]},
        "b99After": {"entries": len(list((ROOT / "projects" / PROJECT_ID).rglob("*"))),
                     "bytes": sum(p.stat().st_size for p in
                                  (ROOT / "projects" / PROJECT_ID).rglob("*") if p.is_file())},
    }
    (OUT_DIR / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=1),
                                          encoding="utf-8")
    print(json.dumps({key: result[key] for key in
                      ("stage1", "c1", "graphGapWrite", "sections", "totalHttp",
                       "b99Before", "b99After")}, ensure_ascii=False))


def main():
    if "--run" not in sys.argv:
        _dry_run()
        return
    _run()


if __name__ == "__main__":
    main()
