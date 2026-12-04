"""阶段二 · 候选构建：把 gap 收敛为可证伪候选（含英文检索式）。"""
from __future__ import annotations

import json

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
输出格式：{"problemStatement":"...","searchQuery":"...","contributionType":"...",
"falsifiableHypothesis":"...","successCriteria":["..."],"failureCriteria":["..."],
"ccfTarget":{"minRank":"B","venues":["..."],"rationale":"..."},"risks":["..."]}"""


class CandidateError(Exception):
    pass


def build_candidate(client, gap, catalog):
    gap_payload = gap.get("payload") or gap
    user = json.dumps({
        "gap": gap_payload.get("statement"),
        "regionType": gap_payload.get("regionType"),
        "notes": (gap_payload.get("notes") or "")[:1500],
        "representativeWorkIds": gap_payload.get("representativeWorkIds") or [],
        "scores": gap_payload.get("scores") or {},
    }, ensure_ascii=False)
    payload, usage = client.complete_json(SYSTEM, user, temperature=0.3, max_tokens=2000)
    if not isinstance(payload, dict):
        raise CandidateError("candidate payload is not an object")
    statement = str(payload.get("problemStatement") or "").strip()
    hypothesis = str(payload.get("falsifiableHypothesis") or "").strip()
    contribution = str(payload.get("contributionType") or "").strip()
    success = [str(item).strip() for item in (payload.get("successCriteria") or []) if str(item).strip()]
    failure = [str(item).strip() for item in (payload.get("failureCriteria") or []) if str(item).strip()]
    target = payload.get("ccfTarget") or {}
    venues = [str(item).strip() for item in (target.get("venues") or []) if str(item).strip()]
    if len(statement) < 10 or len(hypothesis) < 10:
        raise CandidateError("candidate statement/hypothesis too short")
    if contribution not in CONTRIBUTION_TYPES:
        raise CandidateError("invalid contributionType: " + contribution)
    if not success or not failure:
        raise CandidateError("success/failure criteria are required")
    if target.get("minRank") not in ("B", "A") or not venues:
        raise CandidateError("ccfTarget must include minRank B/A and at least one venue")
    raw_query = payload.get("searchQuery")
    if isinstance(raw_query, list):
        search_query = " ".join(str(item).strip() for item in raw_query if str(item).strip())
    else:
        search_query = str(raw_query or "").strip()
    search_query = search_query or statement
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
    return candidate, search_query, usage
