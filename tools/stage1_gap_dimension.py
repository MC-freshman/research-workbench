r"""D-A1-02：重跑阶段一，验证所有 gap 都进 G0–G5 并写出 gate。

默认 dry-run：只报预算。--run 才执行（1 篇 / 2 页 / 1 块）。
输出：docs/stage1-gap-dimension-20261205/results.json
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

from app.contracts import ContractSet  # noqa: E402
from app.stage1 import run as stage1_run  # noqa: E402
from app.store import ProjectStore  # noqa: E402

PROJECT_ID = "prj-b99cd428"
TOPIC = "prompt injection defenses for LLM agents"
OUT_DIR = ROOT / "docs" / "stage1-gap-dimension-20261205"
COUNTS = {}
_original_urlopen = urllib.request.urlopen


def _counting_urlopen(request, *args, **kwargs):
    url = getattr(request, "full_url", None) or str(request)
    host = urllib.parse.urlparse(url).netloc
    COUNTS[host] = COUNTS.get(host, 0) + 1
    return _original_urlopen(request, *args, **kwargs)


def _ts():
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def _dry_run():
    print(json.dumps({
        "mode": "dry-run",
        "expectedLlmCalls": {"extractClaims": 1, "synthesizeGaps": 1, "total": 2},
        "expectedHttp": {"arxivSearch": 1, "pdfDownload": 1, "c1Sources": "约 6-10"},
        "note": "与第九批同规模；gap 门槛评估零 LLM。",
    }, ensure_ascii=False, indent=1))


def _run():
    backup = Path(tempfile.gettempdir()) / ("b99-backup-dim-%s" % _ts())
    shutil.copytree(ROOT / "projects" / PROJECT_ID, backup / PROJECT_ID)
    work = Path(tempfile.gettempdir()) / ("b99-dim-%s" % _ts())
    shutil.copytree(ROOT / "projects" / PROJECT_ID, work / PROJECT_ID)
    urllib.request.urlopen = _counting_urlopen
    try:
        summary = stage1_run(PROJECT_ID, TOPIC, data_dir=work, max_papers=1,
                             page_limit=2, max_chunks=1, use_llm=True,
                             progress=lambda _: None)
    finally:
        urllib.request.urlopen = _original_urlopen

    store = ProjectStore(work, ContractSet(ROOT / "contracts"))
    gates = {row["gapId"]: row for row in (summary.get("c1") or {}).get("gates") or []}
    gaps = []
    for row in summary.get("gaps") or []:
        entity = store.get_entity(PROJECT_ID, "gap", row["id"])
        payload = entity.get("payload") or {}
        gate_row = gates.get(row["id"]) or {}
        gaps.append({
            "id": row["id"],
            "dimension": payload.get("dimension"),
            "regionType": payload.get("regionType"),
            "status": payload.get("status"),
            "gate": payload.get("gate"),
            "dimensionKnown": gate_row.get("dimensionKnown"),
            "gated": gate_row.get("gated"),
            "failed": gate_row.get("failed"),
            "message": gate_row.get("message"),
        })
    report_path = Path(summary["reportPath"])
    c1_lines = [line for line in report_path.read_text(encoding="utf-8").splitlines()
                if line.startswith("| gap-")]
    result = {
        "mode": "run",
        "runId": summary.get("runId"),
        "papers": len(summary.get("papers") or []),
        "claims": summary.get("claims"),
        "gaps": gaps,
        "allGated": bool(gaps) and all(item["gated"] for item in gaps),
        "gatedCount": sum(1 for item in gaps if item["gated"]),
        "totalGaps": len(gaps),
        "c1TableRows": c1_lines,
        "previousBatch": {"runId": "s1-745c38df", "gated": 0, "totalGaps": 4,
                          "reason": "dimension=null，未进入 G0–G5"},
        "usage": summary.get("usage"),
        "warnings": summary.get("warnings"),
        "totalHttp": sum(COUNTS.values()),
        "httpCounts": COUNTS,
        "backup": str(backup),
        "b99After": {"entries": len(list((ROOT / "projects" / PROJECT_ID).rglob("*"))),
                     "bytes": sum(p.stat().st_size for p in
                                  (ROOT / "projects" / PROJECT_ID).rglob("*") if p.is_file())},
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=1),
                                          encoding="utf-8")
    print(json.dumps({key: result[key] for key in
                      ("runId", "papers", "claims", "gatedCount", "totalGaps",
                       "allGated", "usage", "totalHttp", "c1TableRows")},
                     ensure_ascii=False))


def main():
    if "--run" not in sys.argv:
        _dry_run()
        return
    _run()


if __name__ == "__main__":
    main()
