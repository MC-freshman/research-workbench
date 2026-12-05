"""阶段二 · 候选构建：把 gap 收敛为可证伪候选（含英文检索式）。

候选生成必须锚定在项目领域包与已入库论文上：只给主题时模型容易跑偏；
离题输出先做一次同模型重试，仍离题则结构化失败，不带病进入检索。
"""
from __future__ import annotations

import json
import re

CONTRIBUTION_TYPES = ("theory", "method", "data", "system", "empirical")
SYSTEM = """你是严谨的科研选题助手。只输出 JSON，不输出解释或 Markdown。
根据给定的研究空白，提出一个可证伪、可在现有条件下推进的候选研究点。
要求：
1. problemStatement 用中文，精确到研究对象、机制与场景，不超过 300 字。
2. searchQuery 用英文给出 3-8 个检索关键词（供 OpenAlex/arXiv/GitHub 使用），不要整句。
3. contributionType 只能是 theory / method / data / system / empirical。
4. falsifiableHypothesis 必须是一个正向、可检验的比较性陈述：说明在什么任务/威胁模型下、相比什么基线、
   处理组应达到什么可测量效果；禁止写成“不会导致风险”这类不可验证或与常识相悖的断言。
5. successCriteria / failureCriteria 各至少 1 条，必须可机械判定；成功判据要含可测量阈值与对比基线，
   不得写成“开发出一个模型”这类过程性目标。
6. ccfTarget.minRank 只能是 B 或 A；venues 给出 1-3 个目标 venue；rationale 用中文说明匹配理由。
7. risks 列出 1-5 条主要风险。
8. 必须停留在给定领域范围内：不得把研究点改写成与主题、领域包、锚点论文无关的其他领域。
9. searchQuery 必须复用主题与锚点论文中的英文术语与实体，供检索层直接消费。
输出格式：{"problemStatement":"...","searchQuery":"...","contributionType":"...",
"falsifiableHypothesis":"...","successCriteria":["..."],"failureCriteria":["..."],
"ccfTarget":{"minRank":"B","venues":["..."],"rationale":"..."},"risks":["..."]}"""

# 只用于离题判定的泛词，避免“method/model”这类词制造虚假重合。
GENERIC_TOKENS = {
    "the", "and", "for", "with", "from", "into", "that", "this", "are", "was",
    "were", "has", "have", "not", "but", "its", "their", "can", "does", "how",
    "why", "what", "when", "where", "using", "based", "model", "models",
    "method", "methods", "system", "systems", "data", "paper", "study",
    "research", "analysis", "approach", "framework", "task", "tasks", "result",
    "results", "effect", "effects", "new", "via", "toward", "towards",
}


class CandidateError(Exception):
    pass


def _add_usage(total, usage):
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        total[key] = total.get(key, 0) + int((usage or {}).get(key) or 0)


def _tokens(text):
    return {token for token in re.split(r"[^0-9a-z]+", str(text or "").lower())
            if len(token) >= 3 and token not in GENERIC_TOKENS}


def _domain_brief(domain_document):
    if not isinstance(domain_document, dict):
        return None
    scope = domain_document.get("scope") or {}
    groups = []
    for group in (domain_document.get("synonymGroups") or [])[:8]:
        canonical = str(group.get("canonical") or "").strip()
        if canonical:
            groups.append({"canonical": canonical,
                           "aliases": [str(item) for item in
                                       (group.get("aliases") or [])][:4]})
    return {
        "id": domain_document.get("id"),
        "question": scope.get("question"),
        "threatModel": scope.get("threatModel"),
        "inScope": (scope.get("inScope") or [])[:6],
        "outOfScope": (scope.get("outOfScope") or [])[:6],
        "synonymGroups": groups,
    }


def _anchor_brief(anchors):
    rows = []
    for item in (anchors or [])[:6]:
        row = {key: item.get(key) for key in
               ("title", "year", "venue", "doi", "keywords") if item.get(key)}
        if row:
            rows.append(row)
    return rows


def topic_vocabulary(topic, domain_document=None, anchors=None):
    """离题判定用的英文词表：主题 + 领域包 + 锚点论文标题/关键词。"""
    parts = [topic]
    scope = (domain_document or {}).get("scope") or {}
    parts.extend(scope.get(key) or "" for key in ("question", "threatModel"))
    parts.extend(scope.get("inScope") or [])
    for group in (domain_document or {}).get("synonymGroups") or []:
        parts.append(group.get("canonical") or "")
        parts.extend(group.get("aliases") or [])
    for anchor in anchors or []:
        parts.append(anchor.get("title") or "")
        parts.extend(anchor.get("keywords") or [])
    vocabulary = set()
    for part in parts:
        vocabulary |= _tokens(part)
    return vocabulary


def is_off_topic(payload, vocabulary):
    """searchQuery/problemStatement 与领域词表零重合即判离题。"""
    if not vocabulary or not isinstance(payload, dict):
        return False
    raw = payload.get("searchQuery")
    if isinstance(raw, list):
        raw = " ".join(str(item) for item in raw)
    candidate_tokens = _tokens(raw) | _tokens(payload.get("problemStatement"))
    return not (candidate_tokens & vocabulary)


def _payload_from(data):
    statement = str(data.get("problemStatement") or "").strip()
    hypothesis = str(data.get("falsifiableHypothesis") or "").strip()
    contribution = str(data.get("contributionType") or "").strip()
    success = [str(item).strip() for item in (data.get("successCriteria") or [])
               if str(item).strip()]
    failure = [str(item).strip() for item in (data.get("failureCriteria") or [])
               if str(item).strip()]
    target = data.get("ccfTarget") or {}
    venues = [str(item).strip() for item in (target.get("venues") or [])
              if str(item).strip()]
    if len(statement) < 10 or len(hypothesis) < 10:
        raise CandidateError("candidate statement/hypothesis too short")
    if contribution not in CONTRIBUTION_TYPES:
        raise CandidateError("invalid contributionType: " + contribution)
    if not success or not failure:
        raise CandidateError("success/failure criteria are required")
    if target.get("minRank") not in ("B", "A") or not venues:
        raise CandidateError("ccfTarget must include minRank B/A and at least one venue")
    raw_query = data.get("searchQuery")
    if isinstance(raw_query, list):
        search_query = " ".join(str(item).strip() for item in raw_query
                                if str(item).strip())
    else:
        search_query = str(raw_query or "").strip()
    search_query = search_query or statement
    return statement, hypothesis, contribution, success, failure, target, venues, search_query


def build_candidate(client, gap, catalog, domain_document=None, anchors=None,
                    retry_on_off_topic=True):
    gap_payload = gap.get("payload") or gap
    topic = str(gap_payload.get("statement") or "").strip()
    user = json.dumps({
        "topic": topic,
        "gap": gap_payload.get("statement"),
        "regionType": gap_payload.get("regionType"),
        "notes": (gap_payload.get("notes") or "")[:1500],
        "representativeWorkIds": gap_payload.get("representativeWorkIds") or [],
        "scores": gap_payload.get("scores") or {},
        "domain": _domain_brief(domain_document),
        "anchors": _anchor_brief(anchors),
    }, ensure_ascii=False)
    # 只有给了领域包或锚点才启用离题判定；纯主题的旧调用保持原行为。
    vocabulary = (topic_vocabulary(topic, domain_document, anchors)
                  if (domain_document or anchors) else set())
    payload, usage = client.complete_json(SYSTEM, user, temperature=0.3, max_tokens=2000)
    total_usage = {}
    _add_usage(total_usage, usage)
    if not isinstance(payload, dict):
        raise CandidateError("candidate payload is not an object")
    if vocabulary and is_off_topic(payload, vocabulary) and retry_on_off_topic:
        correction = user + ("\n上一次输出被判定为离题。必须留在主题、领域包与锚点论文的领域内；"
                             "searchQuery 直接复用其英文术语。")
        payload, usage = client.complete_json(
            SYSTEM, correction, temperature=0.2, max_tokens=2000)
        _add_usage(total_usage, usage)
        if not isinstance(payload, dict):
            raise CandidateError("candidate payload is not an object")
    if vocabulary and is_off_topic(payload, vocabulary):
        raise CandidateError(
            "candidate off-topic: searchQuery shares no term with topic/domain/anchors")
    statement, hypothesis, contribution, success, failure, target, venues, search_query = \
        _payload_from(payload)
    candidate = {
        "problemStatement": statement[:2000],
        "contributionType": contribution,
        "falsifiableHypothesis": hypothesis[:2000],
        "successCriteria": [item[:500] for item in success[:6]],
        "failureCriteria": [item[:500] for item in failure[:6]],
        "ccfTarget": {
            "minRank": target["minRank"],
            "venues": [item[:300] for item in venues[:3]],
            "rationale": str(target.get("rationale") or "")[:2000],
            "catalogId": catalog["id"],
            "catalogVersion": catalog["version"],
        },
        "risks": [str(item)[:500] for item in (payload.get("risks") or [])][:5],
        "status": "screened",
        "notes": "searchQuery: " + search_query[:500],
    }
    return candidate, search_query, total_usage
