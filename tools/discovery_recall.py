r"""发现召回复测（第七批）：锚定候选 + 结构化锚点，对照原关键词路径。

默认 dry-run：只读本地数据，打印预期 LLM 次数，不发网络请求。
加 --run 才真实执行；单次运行 LLM 调用上限 4（候选含 1 次离题重试）。

用法：
  .\.venv\Scripts\python.exe tools\discovery_recall.py           # dry-run
  .\.venv\Scripts\python.exe tools\discovery_recall.py --run     # 真实运行
输出：
  docs/a1a2-20261205/discovery-recall.json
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

from app import candidates, contribution, neighbors, query_expand  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.domain import DomainProfile  # noqa: E402
from app.llm import ChatClient  # noqa: E402
from app.store import ProjectStore  # noqa: E402

RECALL_PATH = ROOT / "docs" / "a1a2-20261205" / "a1-recall.json"
OUTPUT_PATH = ROOT / "docs" / "a1a2-20261205" / "discovery-recall.json"
PROJECT_ID = "prj-b99cd428"
TOPIC = "FAILPLAN gate UNDECIDED silent fail-open"
CONTROL_QUERY = "silent no-op security gate UNDECIDED fail-open AI agent tooling"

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
            ids.add(("doi", "10.3390/electronics15215011"))
        rows.append({"id": item.get("id"), "title": item.get("title"), "ids": ids})
    return rows


def _load_anchors(store):
    anchors = []
    for paper in store.list_entities(PROJECT_ID, "paper", limit=6):
        payload = paper.get("payload") or {}
        if not payload.get("title"):
            continue
        anchors.append({"title": payload.get("title"), "year": payload.get("year"),
                        "venue": payload.get("venue"), "doi": payload.get("doi"),
                        "keywords": payload.get("keywords") or []})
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
            if record.get("source") == "arxiv":
                arxiv_id = str(record.get("arxivId") or "")
            else:
                arxiv_id = str((record.get("externalIds") or {}).get("ArXiv") or "")
            if arxiv_id and arxiv_id.lower().split("v")[0] == value:
                return True
    return False


def _recall(records, targets):
    detected = []
    for target in targets:
        if any(_record_matches(record, target) for record in records):
            detected.append(target["id"])
    return {"detected": detected, "count": len(detected),
            "recall": round(len(detected) / float(len(targets) or 1), 4)}


def _dry_run(store, targets):
    anchors = _load_anchors(store)
    plan = {
        "mode": "dry-run",
        "topic": TOPIC,
        "targets": len(targets),
        "anchors": [anchor.get("title") for anchor in anchors],
        "expectedLlmCalls": {
            "buildCandidate": "1-2（含 1 次离题重试）",
            "contribution": 1,
            "queryExpand": 1,
            "retrieval": 0,
            "totalMax": 4,
        },
        "network": "dry-run 未发起任何网络请求",
    }
    print(json.dumps(plan, ensure_ascii=False, indent=1))
    return plan


def _run(store, domain, targets):
    anchors = _load_anchors(store)
    catalog = domain.summary()["catalog"]
    client = CountingClient(ChatClient())
    urllib.request.urlopen = _counting_urlopen
    try:
        candidate, search_query, _ = candidates.build_candidate(
            client, {"statement": TOPIC}, catalog,
            domain_document=domain.document, anchors=anchors)
        triplet, _ = contribution.decompose(client, candidate)
        queries, _, _ = query_expand.expand(
            client, triplet, domain.document, per_dim=1, max_queries=2)

        control_records, _ = neighbors._search_once(CONTROL_QUERY, 8, False)
        candidate_records, _ = neighbors._search_once(search_query, 8, False)
        expanded_records = []
        for item in queries:
            found, _ = neighbors._search_once(str(item.get("text") or ""), 8, False)
            expanded_records.extend(found)
        structured = neighbors.find_neighbors_structured(anchors, max_neighbors=8)
    finally:
        urllib.request.urlopen = _original_urlopen

    vocabulary = candidates.topic_vocabulary(TOPIC, domain.document, anchors)
    paths = {
        "control_keyword": _recall(control_records, targets),
        "candidate_keyword": _recall(candidate_records, targets),
        "expanded_keyword": _recall(expanded_records, targets),
        "structured_anchors": _recall(structured["neighbors"], targets),
    }
    report = {
        "mode": "run",
        "topic": TOPIC,
        "targets": len(targets),
        "anchors": [anchor.get("title") for anchor in anchors],
        "candidate": {
            "problemStatement": candidate.get("problemStatement"),
            "searchQuery": search_query,
            "onTopic": not candidates.is_off_topic(
                {"searchQuery": search_query,
                 "problemStatement": candidate.get("problemStatement")}, vocabulary),
            "vocabularySize": len(vocabulary),
        },
        "queries": [item.get("text") for item in queries],
        "llmCalls": client.calls,
        "tokenCost": client.usage,
        "paths": paths,
        "structuredForms": structured.get("matchedForms"),
        "httpCounts": COUNTS,
        "totalHttp": sum(COUNTS.values()),
        "note": "回指能力（按目标标识直查）见 structured-recall.json 的 8/8，不计入发现召回。",
    }
    OUTPUT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=1),
                           encoding="utf-8")
    print(json.dumps({key: report[key] for key in
                      ("llmCalls", "tokenCost", "paths", "totalHttp",
                       "structuredForms")}, ensure_ascii=False))
    return report


def main():
    run = "--run" in sys.argv
    store = ProjectStore(ROOT / "projects", ContractSet(ROOT / "contracts"))
    targets = _load_targets()
    if not run:
        _dry_run(store, targets)
        return
    domain = DomainProfile.load(ROOT / "domain" / "security-agent.json")
    _run(store, domain, targets)


if __name__ == "__main__":
    main()
