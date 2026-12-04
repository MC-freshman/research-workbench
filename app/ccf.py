"""阶段二 · CCF 适配评估：provisional 等级与短板。"""
from __future__ import annotations

import json

RANKS = {"below-B", "B", "A", "unknown"}
SYSTEM = """你是熟悉 CCF 推荐目录的严格审稿人。只输出 JSON，不输出解释或 Markdown。
根据候选的贡献类型、最近邻差异、红队反证与实验判据，给出 provisional 的发表适配判断。
要求：
1. rank 只能是 below-B / B / A / unknown；证据不足或存在高严重度阻断时用 unknown 或 below-B。
2. 目录不完整（seed）或证据仅为预印本时，rank 不得高于 B，且 provisional 必须为 true。
3. venues 只能从给定 catalogVenues 中选择（用 name 或 short）；若都不匹配，退回候选 ccfTarget.venues，
   并在 rationale 中说明。rationale 用中文说明为什么匹配/不匹配。
4. shortfalls 列出 1-5 条核心短板（实验规模、基线、理论深度、数据、伦理等），不得为空。
输出格式：{"rank":"B","provisional":true,"venues":["..."],"rationale":"...",
"shortfalls":["..."]}"""


def assess_ccf(client, candidate, diff, redteam, catalog):
    high_blockers = [item for item in (redteam.get("blocking") or [])
                     if item.get("severity") == "high"]
    catalog_venues = [{"name": item.get("name"), "short": item.get("short"), "rank": item.get("rank")}
                      for item in (catalog.get("venues") or [])]
    user = json.dumps({
        "candidate": {
            "problemStatement": candidate.get("problemStatement"),
            "contributionType": candidate.get("contributionType"),
            "falsifiableHypothesis": candidate.get("falsifiableHypothesis"),
            "successCriteria": candidate.get("successCriteria"),
            "ccfTarget": candidate.get("ccfTarget"),
        },
        "neighborSummary": diff.get("summary"),
        "neighborRisks": [{"neighborId": row.get("neighborId"), "risk": row.get("risk")}
                          for row in (diff.get("rows") or [])],
        "highSeverityBlockers": high_blockers,
        "catalogCompleteness": catalog.get("completeness"),
        "catalogVenues": catalog_venues,
    }, ensure_ascii=False)
    payload, usage = client.complete_json(SYSTEM, user, temperature=0.2, max_tokens=1500)
    if not isinstance(payload, dict):
        payload = {}
    rank = str(payload.get("rank") or "unknown").strip()
    if rank not in RANKS:
        rank = "unknown"
    if high_blockers:
        rank = "unknown"
    elif rank == "A" and catalog.get("completeness") != "full":
        rank = "B"
    venues = [str(item).strip() for item in (payload.get("venues") or []) if str(item).strip()]
    allowed = [str(item.get("name") or "").lower() for item in catalog_venues]
    allowed += [str(item.get("short") or "").lower() for item in catalog_venues]
    if allowed:
        venues = [venue for venue in venues
                  if any(token and (token in venue.lower() or venue.lower() in token) for token in allowed)]
    if not venues:
        venues = list((candidate.get("ccfTarget") or {}).get("venues") or [])
    shortfalls = [str(item).strip() for item in (payload.get("shortfalls") or []) if str(item).strip()]
    if not shortfalls:
        shortfalls = ["未提供短板说明"]
    return {
        "rank": rank,
        "provisional": True,
        "venues": venues[:3],
        "rationale": str(payload.get("rationale") or "")[:2000],
        "shortfalls": shortfalls[:5],
        "catalogId": catalog.get("id"),
        "catalogVersion": catalog.get("version"),
    }, usage
