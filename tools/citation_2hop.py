r"""发现召回：2 跳引文探针（A14，只读、零 LLM）。

从 b99 已入库锚点出发，做前向+后向的 2 跳扩展；用同一 8 条 known-done
集计 recall，并记录每跳新增候选数与命中来源。不修改既有检索路径。

默认 dry-run：只读本地数据并打印预期 HTTP 次数，不发网络请求。
加 --run 才真实执行；每锚点每方向只取第 1 条一跳作品作为二跳种子，
把总 HTTP 控制在约 40 次。结果写 docs/a14-discovery-20261205/citation-2hop.json。
"""
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

os.environ.setdefault("S2_MAX_RETRIES", "0")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import citation, openalex  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.store import ProjectStore  # noqa: E402

RECALL_PATH = ROOT / "docs" / "a1a2-20261205" / "a1-recall.json"
OUTPUT_DIR = ROOT / "docs" / "a14-discovery-20261205"
OUTPUT_PATH = OUTPUT_DIR / "citation-2hop.json"
PROJECT_ID = "prj-b99cd428"
MDPI_DOI = "10.3390/electronics15215011"
HOP1_LIMIT = 5
HOP2_SEEDS_PER_ANCHOR = 1  # 每锚点每方向只取 1 条一跳作品做二跳种子

COUNTS = {}
_original_urlopen = urllib.request.urlopen


def _counting_urlopen(request, *args, **kwargs):
    url = getattr(request, "full_url", None) or str(request)
    host = urllib.parse.urlparse(url).netloc
    COUNTS[host] = COUNTS.get(host, 0) + 1
    return _original_urlopen(request, *args, **kwargs)


def _load_targets():
    data = json.loads(RECALL_PATH.read_text(encoding="utf-8"))
    rows = []
    for item in data.get("knownDone") or []:
        identifier = str(item.get("identifier") or "")
        ids = set()
        if identifier.lower().startswith("arxiv:"):
            arxiv_id = identifier.split(":", 1)[1].strip()
            ids.add(("arxiv", arxiv_id.lower().split("v")[0]))
            ids.add(("doi", ("10.48550/arxiv." + arxiv_id).lower()))
        elif identifier.upper().startswith("MDPI"):
            ids.add(("doi", MDPI_DOI))
        rows.append({"id": item.get("id"), "title": item.get("title"), "ids": ids})
    return rows


def _load_anchors(store):
    anchors = []
    for paper in store.list_entities(PROJECT_ID, "paper", limit=6):
        payload = paper.get("payload") or {}
        if payload.get("title") and payload.get("doi"):
            anchors.append({"title": payload.get("title"), "year": payload.get("year"),
                            "doi": payload.get("doi")})
    return anchors


def _record_matches(record, target):
    for kind, value in target["ids"]:
        if kind == "doi":
            doi = str(record.get("doi") or "").lower()
            if doi.startswith("https://doi.org/"):
                doi = doi[len("https://doi.org/"):]
            if doi and doi == value:
                return True
        else:
            arxiv_id = str((record.get("externalIds") or {}).get("ArXiv") or "")
            if not arxiv_id and record.get("source") == "arxiv":
                arxiv_id = str(record.get("arxivId") or "")
            if arxiv_id and arxiv_id.lower().split("v")[0] == value:
                return True
    return False


def _recall(records, targets):
    detected, hits = [], []
    for target in targets:
        for record in records:
            if _record_matches(record, target):
                detected.append(target["id"])
                hits.append({"targetId": target["id"], "title": record.get("title"),
                             "sourceId": record.get("sourceId"),
                             "hop": record.get("hop"),
                             "direction": record.get("direction"),
                             "seedWorkId": record.get("seedWorkId")})
                break
    detected = sorted(set(detected))
    return {"detected": detected, "count": len(detected),
            "recall": round(len(detected) / float(len(targets) or 1), 4),
            "hits": hits}


def _citation_record(work, seed_id, hop, direction):
    return {
        "source": "openalex",
        "sourceId": work.get("id"),
        "title": work.get("title") or "",
        "year": work.get("year"),
        "venue": work.get("venue") or "",
        "doi": str(work.get("doi") or "").replace("https://doi.org/", ""),
        "hop": hop,
        "direction": direction,
        "seedWorkId": seed_id,
    }


def _plan(anchors, targets):
    expected = {
        "doiLookup": len(anchors),
        "hop1": len(anchors) * 3,  # 前向 1 + 后向 2（seed + batch）
        "hop2": len(anchors) * 2 * HOP2_SEEDS_PER_ANCHOR * 3,
        "totalApprox": len(anchors) + len(anchors) * 3 +
                       len(anchors) * 2 * HOP2_SEEDS_PER_ANCHOR * 3,
    }
    return {
        "mode": "dry-run",
        "targets": len(targets),
        "anchors": [anchor.get("title") for anchor in anchors],
        "cap": {"hop1Limit": HOP1_LIMIT,
                "hop2SeedsPerAnchorPerDirection": HOP2_SEEDS_PER_ANCHOR},
        "expectedLlmCalls": 0,
        "expectedHttp": expected,
        "note": "二跳是受控抽样，不声称穷尽；命中即记来源，未命中按判据处理",
    }


def _run(anchors, targets):
    records, errors = [], []
    seed_rows = []
    urllib.request.urlopen = _counting_urlopen
    try:
        for anchor in anchors:
            try:
                work = openalex.get_by_doi(anchor["doi"])
            except Exception as exc:  # noqa: BLE001
                errors.append({"anchor": anchor["title"], "stage": "doi", "error": repr(exc)})
                continue
            if not work or not work.get("id"):
                errors.append({"anchor": anchor["title"], "stage": "doi", "error": "not found"})
                continue
            seed_rows.append({"anchor": anchor, "workId": work["id"]})

        hop1 = {}
        hop1_by_seed = []
        for row in seed_rows:
            for direction, function in (("forward", citation.forward_citations),
                                        ("backward", citation.backward_references)):
                try:
                    works = function(row["workId"], limit=HOP1_LIMIT).get("works") or []
                except Exception as exc:  # noqa: BLE001
                    errors.append({"anchor": row["anchor"]["title"], "stage": "hop1-" + direction,
                                   "error": repr(exc)})
                    continue
                for work in works:
                    record = _citation_record(work, row["workId"], 1, direction)
                    hop1[record["sourceId"]] = record
                    hop1_by_seed.append({"anchor": row["anchor"]["title"],
                                         "seedWorkId": row["workId"],
                                         "direction": direction,
                                         "sourceId": record["sourceId"]})
        hop1_records = list(hop1.values())
        hop1_recall = _recall(hop1_records, targets)

        hop2 = {}
        chosen = []
        for row in seed_rows:
            for direction in ("forward", "backward"):
                ids = [item["sourceId"] for item in hop1_by_seed
                       if item["seedWorkId"] == row["workId"] and item["direction"] == direction]
                chosen.extend(ids[:HOP2_SEEDS_PER_ANCHOR])
        for seed_id in chosen:
            for direction, function in (("forward", citation.forward_citations),
                                        ("backward", citation.backward_references)):
                try:
                    works = function(seed_id, limit=HOP1_LIMIT).get("works") or []
                except Exception as exc:  # noqa: BLE001
                    errors.append({"hop2Seed": seed_id, "stage": "hop2-" + direction,
                                   "error": repr(exc)})
                    continue
                for work in works:
                    record = _citation_record(work, seed_id, 2, direction)
                    hop2[record["sourceId"]] = record
        hop2_records = list(hop2.values())
        cumulative = {record["sourceId"]: record
                      for record in hop1_records + hop2_records}
        cumulative_records = list(cumulative.values())
        hop1_recall = _recall(hop1_records, targets)
        hop2_recall = _recall(hop2_records, targets)
        cumulative_recall = _recall(cumulative_records, targets)
    finally:
        urllib.request.urlopen = _original_urlopen

    report = {
        "mode": "run",
        "targets": len(targets),
        "anchors": [anchor.get("title") for anchor in anchors],
        "seeds": [{"anchor": row["anchor"]["title"], "workId": row["workId"]}
                  for row in seed_rows],
        "cap": {"hop1Limit": HOP1_LIMIT,
                "hop2SeedsPerAnchorPerDirection": HOP2_SEEDS_PER_ANCHOR},
        "hop1": {"newCandidates": len(hop1_records), "recall": hop1_recall},
        "hop2": {"newCandidates": len([record for record in hop2_records
                                       if record["sourceId"] not in hop1]),
                 "seedCount": len(chosen), "recall": hop2_recall},
        "cumulative": {"candidates": len(cumulative_records),
                       "recall": cumulative_recall},
        "errors": errors,
        "llmCalls": 0,
        "tokenCost": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        "httpCounts": COUNTS,
        "totalHttp": sum(COUNTS.values()),
        "note": "二跳为受控抽样（每锚点每方向 1 条一跳种子）；未命中不等于结构上不可能，"
                "但按既定判据 <4/8 即封盘。",
    }
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=1),
                           encoding="utf-8")
    print(json.dumps({key: report[key] for key in
                      ("hop1", "hop2", "cumulative", "errors", "totalHttp",
                       "httpCounts")}, ensure_ascii=False))
    return report


def main():
    store = ProjectStore(ROOT / "projects", ContractSet(ROOT / "contracts"))
    targets = _load_targets()
    anchors = _load_anchors(store)
    if "--run" not in sys.argv:
        print(json.dumps(_plan(anchors, targets), ensure_ascii=False, indent=1))
        return
    _run(anchors, targets)


if __name__ == "__main__":
    main()
