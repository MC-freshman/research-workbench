"""候选思路的 8 维评分（只保留有出处的维度）。

D1 的 12 维里，evaluationSoundness / reproducibility / safetyEthics / impact
在本项目没有可回指依据，暂不加入；不为了凑 12 维硬造字段。
"""
from __future__ import annotations

import json

ALLOWED_DIMENSIONS = (
    "validity",
    "noveltyProblem",
    "noveltyMethod",
    "noveltyScenario",
    "noveltyInsight",
    "feasibilityTechnical",
    "feasibilityData",
    "feasibilityBudget",
)

SYSTEM = """你是严谨的研究思路评分员。只输出 JSON，不输出解释或 Markdown。
按给定维度逐项打分，每项必须包含：
- value：0 到 1 的小数；
- rationale：一句中文理由，必须说明为什么不是更高或更低；
- evidenceRefs：1 个或多个真实 neighborId / claimId，必须能在输入中找到。
只允许以下 8 个维度：validity、noveltyProblem、noveltyMethod、noveltyScenario、
noveltyInsight、feasibilityTechnical、feasibilityData、feasibilityBudget。
没有依据的维度不要输出，不要编造引用。输出格式：
{"scores": {"validity": {"value":0.7,"rationale":"...","evidenceRefs":["..."]}, ...}}"""


class ScoringError(Exception):
    pass


def _normalize_row(dimension, row):
    if not isinstance(row, dict):
        raise ScoringError("%s 的评分不是对象" % dimension)
    value = row.get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ScoringError("%s 缺少数值 value" % dimension)
    if value < 0 or value > 1:
        raise ScoringError("%s 的 value 不在 0..1" % dimension)
    rationale = str(row.get("rationale") or "").strip()
    if not rationale:
        raise ScoringError("%s 缺少 rationale" % dimension)
    refs = row.get("evidenceRefs")
    if not isinstance(refs, list) or not refs:
        raise ScoringError("%s 缺少 evidenceRefs" % dimension)
    cleaned = [str(ref).strip() for ref in refs if str(ref).strip()]
    if not cleaned:
        raise ScoringError("%s 的 evidenceRefs 为空" % dimension)
    return {"value": float(value), "rationale": rationale[:500],
            "evidenceRefs": cleaned}


def normalize_scores(payload, dimensions=None):
    """把模型输出收敛到允许维度；缺依据/越界一律拒绝。"""
    requested = list(dimensions or ALLOWED_DIMENSIONS)
    unknown = [item for item in requested if item not in ALLOWED_DIMENSIONS]
    if unknown:
        raise ScoringError("不支持的评分维度：%s" % ", ".join(unknown))
    body = payload.get("scores") if isinstance(payload, dict) and "scores" in payload else payload
    if not isinstance(body, dict):
        raise ScoringError("评分结果不是对象")
    scores = {}
    for dimension in requested:
        if dimension not in body:
            continue
        scores[dimension] = _normalize_row(dimension, body[dimension])
    if not scores:
        raise ScoringError("没有任何带依据的评分")
    return scores


def score_candidate(client, candidate, diff=None, dimensions=None):
    user = json.dumps({
        "candidate": {
            "problemStatement": candidate.get("problemStatement"),
            "contributionType": candidate.get("contributionType"),
            "falsifiableHypothesis": candidate.get("falsifiableHypothesis"),
            "successCriteria": candidate.get("successCriteria"),
            "failureCriteria": candidate.get("failureCriteria"),
            "risks": candidate.get("risks"),
        },
        "differences": diff or {},
        "dimensions": list(dimensions or ALLOWED_DIMENSIONS),
    }, ensure_ascii=False)
    payload, usage = client.complete_json(SYSTEM, user, temperature=0.2, max_tokens=1500)
    return normalize_scores(payload, dimensions), usage


def apply_budget_cap(scores, budget):
    """预算未含基线/消融时，feasibilityBudget 上限 0.5。"""
    if not budget or "feasibilityBudget" not in scores:
        return scores
    includes = bool(budget.get("includesBaselines")) and bool(budget.get("includesAblations"))
    cap = 1.0 if includes else 0.5
    row = dict(scores["feasibilityBudget"])
    if row["value"] > cap:
        row["value"] = cap
        row["rationale"] = (row["rationale"] + "（预算未含基线/消融，按上限 %.1f 截断）"
                            % cap)[:500]
    result = dict(scores)
    result["feasibilityBudget"] = row
    return result
