"""阶段二 · 最近邻差异表：逐条给出与候选的差异和撞题风险。"""
from __future__ import annotations

import json

RISKS = {"high", "medium", "low"}
COMPARE_LEVEL = "abstract-only"
SYSTEM = """你是严谨的科研查重审查员。只输出 JSON，不输出解释或 Markdown。
给定候选研究点与最近邻工作清单，逐条比较并给出撞题风险。
要求：
1. rows 必须覆盖每个 neighborId，不得遗漏；无法判断时 risk 用 medium 并在 evidence 说明原因。
2. difference 用中文说明“候选与它到底差在哪”，不超过 200 字。
3. risk 只能是 high / medium / low：high=核心问题与方法高度重合；medium=部分重合；low=仅主题相关。
4. evidence 用中文写判断依据（标题/摘要中的具体线索）。
5. overallRisk 与 summary 用中文概括整体撞题情况。
输出格式：{"rows":[{"neighborId":"nb-01","difference":"...","risk":"medium","evidence":"..."}],
"overallRisk":"medium","summary":"..."}"""


class DiffError(Exception):
    pass


def build_diff_table(client, candidate, neighbors):
    digest = [{
        "neighborId": item.get("neighborId"),
        "title": item.get("title"),
        "year": item.get("year"),
        "venue": item.get("venue"),
        "source": item.get("source"),
        "abstract": (item.get("abstract") or "")[:400],
    } for item in neighbors]
    user = json.dumps({
        "candidate": {
            "problemStatement": candidate.get("problemStatement"),
            "falsifiableHypothesis": candidate.get("falsifiableHypothesis"),
        },
        "neighbors": digest,
    }, ensure_ascii=False)
    payload, usage = client.complete_json(SYSTEM, user, temperature=0.2, max_tokens=3000)
    raw_rows = payload.get("rows") if isinstance(payload, dict) else []
    if not isinstance(raw_rows, list):
        raw_rows = []
    by_id = {row.get("neighborId"): row for row in raw_rows if isinstance(row, dict)}
    rows = []
    raised = 0
    for neighbor in neighbors:
        neighbor_id = neighbor.get("neighborId")
        raw = by_id.get(neighbor_id) or {}
        risk = str(raw.get("risk") or "").strip()
        if risk not in RISKS:
            risk = "medium"
        compare_level = str(neighbor.get("compareLevel") or COMPARE_LEVEL)
        if compare_level == "abstract-only" and risk == "low":
            # 只有标题/摘要可比较时，“仅主题相关”不足以判为低风险
            risk = "medium"
            raised += 1
        rows.append({
            "neighborId": neighbor_id,
            "title": neighbor.get("title"),
            "source": neighbor.get("source"),
            "year": neighbor.get("year"),
            "venue": neighbor.get("venue"),
            "risk": risk,
            "compareLevel": compare_level,
            "difference": str(raw.get("difference") or "未评估")[:400],
            "evidence": str(raw.get("evidence") or "模型未给出依据")[:500],
        })
    overall = str((payload or {}).get("overallRisk") or "medium")[:20]
    if overall not in RISKS:
        overall = "medium"
    if COMPARE_LEVEL == "abstract-only" and overall == "low":
        overall = "medium"
    return {
        "rows": rows,
        "overallRisk": overall,
        "compareLevel": COMPARE_LEVEL,
        "raisedCount": raised,
        "summary": str((payload or {}).get("summary") or "")[:1000],
    }, usage
