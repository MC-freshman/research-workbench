"""阶段二 · 对抗式反证：独立红队调用，输出阻断项与过度主张。"""
from __future__ import annotations

import json

SEVERITIES = {"high", "medium", "low"}
EVIDENCE_EXCUSES = ("缺乏实验证据", "无实验数据", "尚未实验", "缺少实验数据",
                    "没有提供具体的实验结果", "无证据支持", "缺乏数据支持")
SYSTEM = """你是独立的红队审稿人，专门找候选研究点的致命问题。只输出 JSON，不输出解释或 Markdown。
你可以看到候选、最近邻清单与差异表，但不要复述它们；你的任务是挑毛病。
要求：
1. 候选里的 falsifiableHypothesis 是“待检验假设”，不是已成立的断言；不得以“缺少实验证据”本身作为阻断项。
   只有以下情况才算 blocking：假设不可检验、与已确立事实矛盾、与最近邻核心问题/方法高度重合、
   现有条件不可行、或存在伦理/法律阻断。每条含 severity(high/medium/low)、claim(中文)、
   evidence(中文依据)、whyItBlocks(中文解释)。没有阻断项时返回空数组。
2. overclaims 只针对候选把假设写成既成事实、或给出无依据的定量承诺；单纯提出可检验的定量假设不算过度主张。
   每条含 claim(中文) 与 why(中文)。
3. checkedDimensions 必须列出你实际检查过的维度（如 novelty / feasibility / evaluation / safety / reproducibility / ethics），
   不得为空。
4. 不得因为“看起来新颖”就放过撞题风险；不得编造不存在的最近邻。
输出格式：{"blocking":[{"severity":"high","claim":"...","evidence":"...","whyItBlocks":"..."}],
"overclaims":[{"claim":"...","why":"..."}],"checkedDimensions":["novelty","evaluation"]}"""


class AdversarialError(Exception):
    pass


def red_team(client, candidate, neighbors, diff):
    digest = [{
        "neighborId": item.get("neighborId"),
        "title": item.get("title"),
        "year": item.get("year"),
        "venue": item.get("venue"),
        "risk": item.get("risk"),
        "difference": item.get("difference"),
    } for item in (diff.get("rows") or [])]
    user = json.dumps({
        "candidate": {
            "problemStatement": candidate.get("problemStatement"),
            "falsifiableHypothesis": candidate.get("falsifiableHypothesis"),
            "successCriteria": candidate.get("successCriteria"),
            "failureCriteria": candidate.get("failureCriteria"),
            "ccfTarget": candidate.get("ccfTarget"),
        },
        "overallRisk": diff.get("overallRisk"),
        "neighbors": digest,
    }, ensure_ascii=False)
    payload, usage = client.complete_json(SYSTEM, user, temperature=0.4, max_tokens=2500)
    if not isinstance(payload, dict):
        raise AdversarialError("red team payload is not an object")
    blocking, demoted = [], []
    for item in payload.get("blocking") or []:
        if not isinstance(item, dict):
            continue
        severity = str(item.get("severity") or "").strip()
        if severity not in SEVERITIES:
            severity = "medium"
        claim = str(item.get("claim") or "").strip()
        if len(claim) < 2:
            continue
        record = {
            "severity": severity,
            "claim": claim[:500],
            "evidence": str(item.get("evidence") or "")[:800],
            "whyItBlocks": str(item.get("whyItBlocks") or "")[:800],
        }
        excuse_text = record["evidence"] + " " + record["whyItBlocks"]
        if any(token in excuse_text for token in EVIDENCE_EXCUSES):
            record["severity"] = "medium"
            record["demoteReason"] = "待检验假设缺少实验证据本身不是阻断项"
            demoted.append(record)
            continue
        blocking.append(record)
    overclaims = []
    for item in payload.get("overclaims") or []:
        if not isinstance(item, dict):
            continue
        claim = str(item.get("claim") or "").strip()
        if claim:
            overclaims.append({"claim": claim[:500], "why": str(item.get("why") or "")[:500]})
    dimensions = [str(item) for item in (payload.get("checkedDimensions") or []) if str(item).strip()]
    if not dimensions:
        dimensions = ["unreported"]
    return {"blocking": blocking, "demoted": demoted, "overclaims": overclaims,
            "checkedDimensions": dimensions[:12]}, usage
