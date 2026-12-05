r"""Known-done 结构化召回复测（零 LLM，可复算）。

读取 docs/a1a2-20261205/a1-recall.json 的 8 条已知文献，逐条做：
  DOI/arXiv 直查 → 标题短语 → 作者+年份（OpenAlex）。
记录逐条命中、逐源逐形态结果、HTTP 次数与 token 成本（本脚本零 LLM）。

用法：
  .\.venv\Scripts\python.exe tools\known_done_recall.py
输出：
  docs/a1a2-20261205/structured-recall.json
"""
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

os.environ.setdefault("S2_MAX_RETRIES", "0")  # 429 时单次尝试，避免复测被重试拖死

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import neighbors  # noqa: E402

RECALL_PATH = ROOT / "docs" / "a1a2-20261205" / "a1-recall.json"
OUTPUT_PATH = ROOT / "docs" / "a1a2-20261205" / "structured-recall.json"

# 已知集里 MDPI 条目的 DOI 由 ISSN/卷/期/文章号确定性构造：
# 2079-9292 = Electronics，卷 15 期 21 文章 5011。
MDPI_DOI = "10.3390/electronics15215011"

COUNTS = {}
_original_urlopen = urllib.request.urlopen


def _counting_urlopen(request, *args, **kwargs):
    url = getattr(request, "full_url", None) or str(request)
    host = urllib.parse.urlparse(url).netloc
    COUNTS[host] = COUNTS.get(host, 0) + 1
    return _original_urlopen(request, *args, **kwargs)


def _enrich(item):
    ref = dict(item)
    identifier = str(item.get("identifier") or "")
    if identifier.lower().startswith("arxiv:"):
        arxiv_id = identifier.split(":", 1)[1].strip()
        ref["arxivId"] = arxiv_id
        ref["doi"] = "10.48550/arxiv." + arxiv_id
    elif identifier.upper().startswith("MDPI"):
        ref["doi"] = MDPI_DOI
    return ref


def main():
    data = json.loads(RECALL_PATH.read_text(encoding="utf-8"))
    known = data.get("knownDone") or []
    urllib.request.urlopen = _counting_urlopen
    try:
        rows = []
        for item in known:
            ref = _enrich(item)
            result = neighbors.structured_lookup(ref, per_source=5)
            result["expectedIdentifier"] = item.get("identifier")
            rows.append(result)
    finally:
        urllib.request.urlopen = _original_urlopen

    recall = sum(1 for row in rows if row.get("found")) / float(len(rows) or 1)
    form_hits = {}
    for row in rows:
        for source, payload in (row.get("sources") or {}).items():
            for form, outcome in (payload.get("forms") or {}).items():
                key = "%s:%s" % (source, form)
                form_hits[key] = form_hits.get(key, 0) + (1 if outcome.get("hit") else 0)

    report = {
        "knownCount": len(rows),
        "detected": sum(1 for row in rows if row.get("found")),
        "recall": round(recall, 4),
        "formHits": form_hits,
        "httpCounts": COUNTS,
        "totalHttp": sum(COUNTS.values()),
        "tokenCost": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        "llm": "none",
        "items": rows,
    }
    OUTPUT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=1),
                           encoding="utf-8")
    print(json.dumps({"knownCount": report["knownCount"],
                      "detected": report["detected"],
                      "recall": report["recall"],
                      "formHits": report["formHits"],
                      "httpCounts": report["httpCounts"],
                      "totalHttp": report["totalHttp"],
                      "tokenCost": report["tokenCost"]},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
