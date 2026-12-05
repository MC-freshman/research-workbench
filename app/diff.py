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
4. evidence 用中文写判断依据（标题/摘要中的具体线索）；有 fulltext 时优先引用全文贡献。
5. overallRisk 与 summary 用中文概括整体撞题情况。
6. 有 fulltext 的条目按全文贡献比较；没有 fulltext 的只能按摘要比较，不得假装看过全文。
7. 有 contributionUnits 时逐条比较，并在 evidence 里引用其 section/页码；单元标 degraded 或缺页码时，说明证据不足，不得把它当作定论。
输出格式：{"rows":[{"neighborId":"nb-01","difference":"...","risk":"medium","evidence":"..."}],
"overallRisk":"medium","summary":"..."}"""


class DiffError(Exception):
    pass


def build_diff_table(client, candidate, neighbors, fulltext=None, compare_limit=3):
    fulltext = fulltext or {}
    allowed = list(fulltext)[:max(0, int(compare_limit))]
    digest = []
    for item in neighbors:
        neighbor_id = item.get("neighborId")
        raw = fulltext.get(neighbor_id) if neighbor_id in allowed else None
        if isinstance(raw, dict):
            text = str(raw.get("text") or "")
            units = list(raw.get("units") or [])[:8]
            degraded = bool(raw.get("degraded"))
        else:
            text = str(raw or "")
            units, degraded = [], False
        digest.append({
            "neighborId": neighbor_id,
            "title": item.get("title"),
            "year": item.get("year"),
            "venue": item.get("venue"),
            "source": item.get("source"),
            "abstract": (item.get("abstract") or "")[:400],
            "compareLevel": "fulltext" if text else "abstract-only",
            "fulltext": text[:1200],
            "contributionUnits": units,
            "fulltextDegraded": degraded,
        })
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
        compare_level = "fulltext" if neighbor.get("neighborId") in allowed and \
            fulltext.get(neighbor.get("neighborId")) else COMPARE_LEVEL
        if compare_level == "abstract-only" and risk == "low":
            # 只有标题/摘要可比较时，“仅主题相关”不足以判为低风险
            risk = "medium"
            raised += 1
        fulltext_value = fulltext.get(neighbor.get("neighborId"))
        fulltext_degraded = (bool(fulltext_value.get("degraded"))
                             if isinstance(fulltext_value, dict) else False)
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
            "fulltextDegraded": bool(fulltext_degraded and compare_level == "fulltext"),
        })
    overall = str((payload or {}).get("overallRisk") or "medium")[:20]
    if overall not in RISKS:
        overall = "medium"
    levels = {row["compareLevel"] for row in rows}
    has_abstract = not levels or "abstract-only" in levels
    if has_abstract and overall == "low":
        overall = "medium"
    if levels == {"fulltext"}:
        level = "fulltext"
    elif levels == {"abstract-only"}:
        level = "abstract-only"
    else:
        level = "mixed"
    return {
        "rows": rows,
        "overallRisk": overall,
        "compareLevel": level,
        "raisedCount": raised,
        "summary": str((payload or {}).get("summary") or "")[:1000],
    }, usage
