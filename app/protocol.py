"""检索协议与筛查日志（P3）：项目级研究产物，文件级校验，不进 contracts/。

落点：
  projects/<pid>/protocols/<protocolId>/search-protocol.json
  projects/<pid>/protocols/<protocolId>/screening-log.json

本模块只负责生成、校验与落盘；不接阶段一主链。多库检索复用
``neighbors._search_once``，逐源记录 ok / unavailable / skipped 三态。
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

PROTOCOL_SCHEMA = "research-search-protocol/v1"
SCREENING_SCHEMA = "research-screening-log/v1"

SOURCE_STATUSES = ("ok", "unavailable", "skipped")
SOURCE_ROLES = ("discovery", "verification", "production")
COUNT_KEYS = ("identified", "deduped", "screened", "eligible", "included")
REASON_CODES = (
    "duplicate", "out-of-scope", "not-peer-reviewed", "wrong-paper-type",
    "language", "year-window", "no-fulltext", "retracted", "unverifiable", "other",
)
DECISIONS = ("include", "exclude")
PRISMA_MAP = {
    "identification": "identified",
    "screening": "screened",
    "eligibility": "eligible",
    "included": "included",
}

PROJECT_ID_RE = re.compile(r"^prj-[0-9a-f]{8}$")
PROTOCOL_ID_RE = re.compile(r"^sp-[A-Za-z0-9][A-Za-z0-9_-]{2,63}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# 领域包里的源 id -> neighbors 实际返回的源名。
SEARCH_ADAPTERS = {
    "openalex": "openalex",
    "arxiv": "arxiv",
    "semantic-scholar": "semanticscholar",
    "semanticscholar": "semanticscholar",
    "nvd": "nvd",
}
SOURCE_ALIASES = {"semanticscholar": "semantic-scholar"}
SPECIAL_DIMENSIONS = ("base",)


class ProtocolError(Exception):
    """协议或筛查日志不合法。"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _fail(code, message):
    raise ProtocolError(code, message)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _require_text(document, key, path, allow_empty=False):
    value = document.get(key)
    if not _text(value) and not (allow_empty and value == ""):
        _fail("INVALID_DOCUMENT", "%s.%s must be a non-empty string" % (path, key))


def _text_list(value, path, allow_empty=False):
    if not isinstance(value, list) or (not value and not allow_empty):
        _fail("INVALID_DOCUMENT", "%s must be a %slist" % (
            path, "possibly empty " if allow_empty else "non-empty "))
    for item in value:
        if not _text(item):
            _fail("INVALID_DOCUMENT", "%s contains an empty item" % path)


def _positive_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _non_negative_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


# ---------- 生成 ----------

def _role_for(source):
    if source.get("kind") == "production":
        return "production"
    if source.get("id") in ("semantic-scholar", "semanticscholar"):
        return "verification"
    return "discovery"


def _seed_sources(domain_document, per_source):
    rows = []
    for source in domain_document.get("sources") or []:
        source_id = source.get("id") or ""
        rows.append({
            "id": source_id,
            "role": _role_for(source),
            "auth": source.get("auth") or "unknown",
            "topN": per_source,
            "status": "skipped",
            "hits": None,
            "retrieved": 0,
            "error": None,
            "reason": "not-executed" if source_id in SEARCH_ADAPTERS else "no-adapter",
        })
    return rows


def _normalize_queries(queries, domain_document):
    dimension_ids = {row.get("id") for row in domain_document.get("evaluationDimensions") or []}
    allowed = dimension_ids | set(SPECIAL_DIMENSIONS)
    rows, seen = [], set()
    for index, item in enumerate(queries or [], 1):
        if isinstance(item, str):
            item = {"text": item, "dimension": "base", "origin": "input"}
        if not isinstance(item, dict):
            _fail("INVALID_QUERY", "queries[%d] must be an object or string" % (index - 1))
        text = str(item.get("text") or "").strip()
        if not text:
            _fail("INVALID_QUERY", "queries[%d].text is required" % (index - 1))
        dimension = str(item.get("dimension") or "base").strip()
        if dimension not in allowed:
            _fail("INVALID_DIMENSION",
                  "queries[%d].dimension %r is not in domain dimensions" % (index - 1, dimension))
        query_id = str(item.get("id") or "q%d" % index)
        if query_id in seen:
            _fail("INVALID_QUERY", "duplicate query id: " + query_id)
        seen.add(query_id)
        synonyms = item.get("synonymsUsed") or []
        if not isinstance(synonyms, list) or any(not _text(value) for value in synonyms):
            _fail("INVALID_QUERY", "queries[%d].synonymsUsed must be a string list" % (index - 1))
        rows.append({
            "id": query_id,
            "dimension": dimension,
            "text": text,
            "origin": str(item.get("origin") or "input"),
            "synonymsUsed": list(synonyms),
        })
    return rows


def build_protocol(project_id, domain, topic, queries, protocol_id=None, now=None,
                   budgets=None):
    """按领域包生成检索协议；源初始为 skipped，检索后由 execute_search 更新。"""
    if not PROJECT_ID_RE.match(str(project_id)):
        _fail("INVALID_PROJECT", "invalid project id: %r" % (project_id,))
    document = getattr(domain, "document", None)
    if not isinstance(document, dict) or not callable(getattr(domain, "lock_sha256", None)):
        _fail("INVALID_DOMAIN", "domain must be a DomainProfile")
    topic = (topic or "").strip()
    if len(topic) < 3:
        _fail("INVALID_PROTOCOL", "topic is required")
    budget_row = copy.deepcopy(budgets or document.get("budgets") or {})
    for key in ("maxQueriesPerSource", "maxResultsPerQuery", "maxPapersDownload",
                "maxLlmCalls", "maxWallMinutes"):
        if not _positive_int(budget_row.get(key)):
            _fail("INVALID_BUDGET", "budgets.%s must be a positive integer" % key)
    if len(queries or []) > budget_row["maxQueriesPerSource"]:
        _fail("INVALID_BUDGET", "queries exceed budgets.maxQueriesPerSource")
    stamp = now or utc_now()
    protocol_id = protocol_id or "sp-%s-01" % stamp[:10].replace("-", "")
    if not PROTOCOL_ID_RE.match(protocol_id):
        _fail("INVALID_PROTOCOL_ID", "invalid protocol id: %r" % (protocol_id,))
    protocol = {
        "schema": PROTOCOL_SCHEMA,
        "protocolId": protocol_id,
        "projectId": project_id,
        "domainId": document.get("id"),
        "domainSha256": domain.lock_sha256(),
        "topic": topic,
        "scope": copy.deepcopy(document.get("scope") or {}),
        "sources": _seed_sources(document, budget_row["maxResultsPerQuery"]),
        "queries": _normalize_queries(queries, document),
        "dedup": {"keyOrder": ["doi", "arxivId", "normalizedTitle"],
                  "normalizer": "lower-alnum-cjk"},
        "inclusion": ["peer-reviewed full paper", "language in scope.languages"],
        "exclusion": ["retracted", "out of scope", "outside time window"],
        "budgets": budget_row,
        "createdAt": stamp,
    }
    if not protocol["queries"]:
        _fail("INVALID_PROTOCOL", "queries must not be empty")
    validate_protocol(protocol)
    return protocol


# ---------- 多库检索 ----------

def _default_searcher(query, per_source, include_code):
    from .neighbors import _search_once
    return _search_once(query, per_source, include_code)


def execute_search(protocol, searcher=None, per_source=None):
    """逐条查询打多源，更新 sources 三态并返回 (protocol, records)。

    默认复用 neighbors._search_once；测试可注入 searcher，避免真实网络。
    """
    document = copy.deepcopy(protocol)
    searcher = searcher or _default_searcher
    per_source = int(per_source or (document.get("budgets") or {}).get("maxResultsPerQuery") or 10)
    observed, retrieved, records = {}, {}, []
    for index, query in enumerate(document.get("queries") or []):
        found, source_rows = searcher(query["text"], per_source, index == 0)
        for record in found or []:
            row = dict(record)
            row["matchedQuery"] = query["text"]
            row["matchedDimension"] = query["dimension"]
            records.append(row)
            name = row.get("source")
            source_id = SOURCE_ALIASES.get(name, name)
            if source_id:
                retrieved[source_id] = retrieved.get(source_id, 0) + 1
        for row in source_rows or []:
            name = row.get("source")
            if not name:
                continue
            source_id = SOURCE_ALIASES.get(name, name)
            state = observed.setdefault(source_id, {"status": "skipped", "error": None,
                                                     "retries": 0, "degraded": False})
            status = row.get("status") or "unavailable"
            state["retries"] = max(state.get("retries") or 0, int(row.get("retries") or 0))
            if row.get("degraded"):
                state["degraded"] = True
            if status == "ok":
                state["status"] = "ok"
                state["error"] = None
            elif state["status"] != "ok":
                state["status"] = status if status in SOURCE_STATUSES else "unavailable"
                state["error"] = row.get("error") or state.get("error") or "unknown-error"

    known = set()
    for source in document.get("sources") or []:
        source_id = source.get("id")
        known.add(source_id)
        if source_id in observed:
            source["status"] = observed[source_id]["status"]
            source["error"] = observed[source_id]["error"]
            source["retrieved"] = retrieved.get(source_id, 0)
            source["hits"] = None
            source["reason"] = None
            source["retries"] = observed[source_id].get("retries") or 0
            source["degraded"] = bool(observed[source_id].get("degraded"))
        else:
            source["retrieved"] = retrieved.get(source_id, 0)
            source["reason"] = ("not-returned" if source_id in SEARCH_ADAPTERS
                                else source.get("reason") or "no-adapter")
    for source_id, state in observed.items():
        if source_id in known:
            continue
        document["sources"].append({
            "id": source_id,
            "role": "discovery",
            "auth": "unknown",
            "topN": per_source,
            "status": state["status"],
            "hits": None,
            "retrieved": retrieved.get(source_id, 0),
            "error": state["error"],
            "reason": None,
            "retries": state.get("retries") or 0,
            "degraded": bool(state.get("degraded")),
        })
    validate_protocol(document)
    return document, records


def search_counts(records):
    """检索计数：identified 为原始条数，deduped 为按 DOI/arXiv/标题去重后条数。"""
    from .neighbors import _dedup
    rows = [dict(item) for item in records or []]
    return {"identified": len(rows), "deduped": len(_dedup(rows))}


# ---------- 校验 ----------

def validate_protocol(document):
    if not isinstance(document, dict):
        _fail("INVALID_PROTOCOL", "protocol must be an object")
    if document.get("schema") != PROTOCOL_SCHEMA:
        _fail("INVALID_PROTOCOL", "schema must be " + PROTOCOL_SCHEMA)
    if not PROTOCOL_ID_RE.match(str(document.get("protocolId") or "")):
        _fail("INVALID_PROTOCOL", "invalid protocolId")
    if not PROJECT_ID_RE.match(str(document.get("projectId") or "")):
        _fail("INVALID_PROTOCOL", "invalid projectId")
    _require_text(document, "domainId", "protocol")
    if not SHA256_RE.match(str(document.get("domainSha256") or "")):
        _fail("INVALID_PROTOCOL", "domainSha256 must be 64 lowercase hex characters")
    _require_text(document, "topic", "protocol")
    _validate_scope(document.get("scope"))
    _validate_sources(document.get("sources"))
    _validate_queries(document.get("queries"))
    dedup = document.get("dedup")
    if not isinstance(dedup, dict):
        _fail("INVALID_PROTOCOL", "dedup must be an object")
    _text_list(dedup.get("keyOrder"), "dedup.keyOrder")
    _require_text(dedup, "normalizer", "dedup")
    _text_list(document.get("inclusion"), "inclusion")
    _text_list(document.get("exclusion"), "exclusion", allow_empty=True)
    _validate_budgets(document.get("budgets"))
    _require_text(document, "createdAt", "protocol")


def _validate_scope(scope):
    if not isinstance(scope, dict):
        _fail("INVALID_PROTOCOL", "scope must be an object")
    for key in ("question", "threatModel"):
        _require_text(scope, key, "scope")
    window = scope.get("timeWindow")
    if not isinstance(window, dict):
        _fail("INVALID_PROTOCOL", "scope.timeWindow is required")
    if not DATE_RE.match(str(window.get("from") or "")):
        _fail("INVALID_PROTOCOL", "scope.timeWindow.from must be YYYY-MM-DD")
    if window.get("to") is not None and not DATE_RE.match(str(window.get("to"))):
        _fail("INVALID_PROTOCOL", "scope.timeWindow.to must be YYYY-MM-DD or null")
    _require_text(window, "rule", "scope.timeWindow")
    _text_list(scope.get("languages"), "scope.languages")


def _validate_sources(sources):
    if not isinstance(sources, list) or not sources:
        _fail("INVALID_PROTOCOL", "sources must be a non-empty list")
    seen = set()
    for index, source in enumerate(sources):
        path = "sources[%d]" % index
        if not isinstance(source, dict):
            _fail("INVALID_PROTOCOL", path + " must be an object")
        source_id = source.get("id")
        if not _text(source_id):
            _fail("INVALID_PROTOCOL", path + ".id is required")
        if source_id in seen:
            _fail("INVALID_PROTOCOL", "duplicate source id: " + source_id)
        seen.add(source_id)
        if source.get("role") not in SOURCE_ROLES:
            _fail("INVALID_PROTOCOL", path + ".role must be discovery/verification/production")
        _require_text(source, "auth", path)
        if not _positive_int(source.get("topN")):
            _fail("INVALID_PROTOCOL", path + ".topN must be a positive integer")
        status = source.get("status")
        if status not in SOURCE_STATUSES:
            _fail("INVALID_PROTOCOL", path + ".status must be ok/unavailable/skipped")
        if not _non_negative_int(source.get("retrieved")):
            _fail("INVALID_PROTOCOL", path + ".retrieved must be a non-negative integer")
        if "retries" in source and not _non_negative_int(source.get("retries")):
            _fail("INVALID_PROTOCOL", path + ".retries must be a non-negative integer")
        if "degraded" in source and not isinstance(source.get("degraded"), bool):
            _fail("INVALID_PROTOCOL", path + ".degraded must be a boolean")
        hits = source.get("hits")
        if hits is not None and not _non_negative_int(hits):
            _fail("INVALID_PROTOCOL", path + ".hits must be null or a non-negative integer")
        if status == "unavailable" and not _text(source.get("error")):
            _fail("INVALID_PROTOCOL", path + " unavailable source must carry error")
        if status == "skipped" and not _text(source.get("reason")):
            _fail("INVALID_PROTOCOL", path + " skipped source must carry reason")
        if status == "ok" and source.get("error") is not None:
            _fail("INVALID_PROTOCOL", path + " ok source must have null error")


def _validate_queries(queries):
    if not isinstance(queries, list) or not queries:
        _fail("INVALID_PROTOCOL", "queries must be a non-empty list")
    seen = set()
    for index, query in enumerate(queries):
        path = "queries[%d]" % index
        if not isinstance(query, dict):
            _fail("INVALID_PROTOCOL", path + " must be an object")
        for key in ("id", "dimension", "text", "origin"):
            _require_text(query, key, path)
        if query["id"] in seen:
            _fail("INVALID_PROTOCOL", "duplicate query id: " + query["id"])
        seen.add(query["id"])
        synonyms = query.get("synonymsUsed")
        if synonyms is not None and (not isinstance(synonyms, list)
                                     or any(not _text(item) for item in synonyms)):
            _fail("INVALID_PROTOCOL", path + ".synonymsUsed must be a string list")


def _validate_budgets(budgets):
    if not isinstance(budgets, dict):
        _fail("INVALID_PROTOCOL", "budgets must be an object")
    for key in ("maxQueriesPerSource", "maxResultsPerQuery", "maxPapersDownload",
                "maxLlmCalls", "maxWallMinutes"):
        if not _positive_int(budgets.get(key)):
            _fail("INVALID_PROTOCOL", "budgets.%s must be a positive integer" % key)


def protocol_sha256(document):
    return hashlib.sha256(_canonical(document).encode("utf-8")).hexdigest()


# ---------- 筛查日志 ----------

def build_screening_log(protocol_id, counts, decisions=None, prisma=None):
    document = {
        "schema": SCREENING_SCHEMA,
        "protocolId": protocol_id,
        "decisions": list(decisions or []),
        "counts": dict(counts or {}),
        "prisma": dict(prisma) if prisma is not None else {
            key: (counts or {}).get(count_key) for key, count_key in PRISMA_MAP.items()
        },
    }
    validate_screening_log(document)
    return document


def validate_screening_log(document):
    if not isinstance(document, dict):
        _fail("INVALID_SCREENING_LOG", "screening log must be an object")
    if document.get("schema") != SCREENING_SCHEMA:
        _fail("INVALID_SCREENING_LOG", "schema must be " + SCREENING_SCHEMA)
    if not PROTOCOL_ID_RE.match(str(document.get("protocolId") or "")):
        _fail("INVALID_SCREENING_LOG", "invalid protocolId")
    decisions = document.get("decisions")
    if not isinstance(decisions, list):
        _fail("INVALID_SCREENING_LOG", "decisions must be a list")
    for index, decision in enumerate(decisions):
        _validate_decision(decision, "decisions[%d]" % index)
    counts = document.get("counts")
    if not isinstance(counts, dict):
        _fail("INVALID_SCREENING_LOG", "counts must be an object")
    for key in COUNT_KEYS:
        if not _non_negative_int(counts.get(key)):
            _fail("INVALID_SCREENING_LOG", "counts.%s must be a non-negative integer" % key)
    for left, right in zip(COUNT_KEYS, COUNT_KEYS[1:]):
        if counts[left] < counts[right]:
            _fail("INVALID_SCREENING_LOG",
                  "counts must be monotonic: %s >= %s" % (left, right))
    prisma = document.get("prisma")
    if prisma is not None:
        if not isinstance(prisma, dict):
            _fail("INVALID_SCREENING_LOG", "prisma must be an object")
        for key, count_key in PRISMA_MAP.items():
            if not _non_negative_int(prisma.get(key)):
                _fail("INVALID_SCREENING_LOG", "prisma.%s must be a non-negative integer" % key)
            if prisma[key] != counts[count_key]:
                _fail("INVALID_SCREENING_LOG",
                      "prisma.%s must equal counts.%s" % (key, count_key))


def _validate_decision(decision, path):
    if not isinstance(decision, dict):
        _fail("INVALID_SCREENING_LOG", path + " must be an object")
    for key in ("workId", "source", "stage", "screenedBy", "screenedAt"):
        _require_text(decision, key, path)
    if decision.get("decision") not in DECISIONS:
        _fail("INVALID_SCREENING_LOG", path + ".decision must be include/exclude")
    reason = decision.get("reasonCode")
    if decision.get("decision") == "exclude" and reason is None:
        _fail("INVALID_SCREENING_LOG", path + ".reasonCode is required for exclude")
    if reason is not None and reason not in REASON_CODES:
        _fail("INVALID_SCREENING_LOG", path + ".reasonCode is not in the enum")
    for key in ("title", "reasonText"):
        if decision.get(key) is not None and not isinstance(decision[key], str):
            _fail("INVALID_SCREENING_LOG", "%s.%s must be a string" % (path, key))


def screening_sha256(document):
    return hashlib.sha256(_canonical(document).encode("utf-8")).hexdigest()


# ---------- 落盘与回读 ----------

def _project_dir(data_dir, project_id):
    if not PROJECT_ID_RE.match(str(project_id)):
        _fail("NOT_FOUND", "invalid project id: %r" % (project_id,))
    root = Path(data_dir).resolve()
    directory = (root / project_id).resolve()
    if directory.parent != root or not directory.is_dir():
        _fail("NOT_FOUND", "project not found: " + str(project_id))
    return directory


def protocol_dir(data_dir, project_id, protocol_id):
    if not PROTOCOL_ID_RE.match(str(protocol_id)):
        _fail("NOT_FOUND", "invalid protocol id: %r" % (protocol_id,))
    directory = _project_dir(data_dir, project_id) / "protocols" / protocol_id
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _write_json(path, document):
    path.write_text(json.dumps(document, ensure_ascii=False, indent=1) + "\n",
                    encoding="utf-8", newline="\n")
    return path


def write_protocol(data_dir, document):
    validate_protocol(document)
    path = protocol_dir(data_dir, document["projectId"], document["protocolId"])
    return _write_json(path / "search-protocol.json", document)


def read_protocol(data_dir, project_id, protocol_id):
    path = protocol_dir(data_dir, project_id, protocol_id) / "search-protocol.json"
    if not path.is_file():
        _fail("NOT_FOUND", "search protocol not found: " + path.name)
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        _fail("INVALID_PROTOCOL", "invalid JSON: %s" % exc)
    validate_protocol(document)
    return document


def write_screening_log(data_dir, project_id, document):
    validate_screening_log(document)
    path = protocol_dir(data_dir, project_id, document["protocolId"])
    return _write_json(path / "screening-log.json", document)


def read_screening_log(data_dir, project_id, protocol_id):
    path = protocol_dir(data_dir, project_id, protocol_id) / "screening-log.json"
    if not path.is_file():
        _fail("NOT_FOUND", "screening log not found: " + path.name)
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        _fail("INVALID_SCREENING_LOG", "invalid JSON: %s" % exc)
    validate_screening_log(document)
    return document
