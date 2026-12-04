"""贡献三元组分解（A1）：problem / method / innovation 与四面 facets。

没有模型或模型失败时退回启发式并标 degraded=True，让检索边界在报告里如实可见。
"""
from __future__ import annotations

import json
import re

from .bridge import BridgeBudgetExceeded, BridgePending, BridgeTaskFailed

FACETS = ("purpose", "mechanism", "evaluation", "application")

SYSTEM = (
    "你是科研查重助手。把给定研究想法拆成 problem / method / innovation 三部分，"
    "并从 purpose / mechanism / evaluation / application 四个面各写一句不超过 80 字的描述。"
    "只输出 JSON："
    "{\"problem\": \"...\", \"method\": \"...\", \"innovation\": \"...\", "
    "\"facets\": {\"purpose\": \"...\", \"mechanism\": \"...\", "
    "\"evaluation\": \"...\", \"application\": \"...\"}}。"
    "不要 Markdown，不要解释。"
)


def _text(value):
    if isinstance(value, dict):
        payload = value.get("payload") or value
        parts = [str(payload.get(key) or "") for key in
                 ("problemStatement", "falsifiableHypothesis", "contributionType")]
        return "；".join(part for part in parts if part).strip()
    return str(value or "").strip()


def _heuristic(text):
    cleaned = re.sub(r"\s+", " ", text).strip()
    return {"problem": cleaned[:300], "method": "", "innovation": "",
            "facets": {facet: "" for facet in FACETS}, "degraded": True}


def decompose(client, candidate_or_topic):
    """返回 (三元组, usage)。client=None 或调用失败时 degraded=True。"""
    text = _text(candidate_or_topic)
    if not text:
        return _heuristic(text), {}
    if client is None:
        return _heuristic(text), {}
    try:
        data, usage = client.complete_json(
            SYSTEM, json.dumps({"idea": text}, ensure_ascii=False), max_tokens=900)
    except (BridgePending, BridgeTaskFailed, BridgeBudgetExceeded):
        raise
    except Exception:  # noqa: BLE001 - 分解失败不阻断检索，显式降级
        return _heuristic(text), {}
    if not isinstance(data, dict):
        return _heuristic(text), {}
    problem = str(data.get("problem") or "").strip()[:500]
    if not problem:
        return _heuristic(text), usage
    facets = {}
    raw = data.get("facets") if isinstance(data.get("facets"), dict) else {}
    for facet in FACETS:
        facets[facet] = str(raw.get(facet) or "").strip()[:300]
    return {
        "problem": problem,
        "method": str(data.get("method") or "").strip()[:500],
        "innovation": str(data.get("innovation") or "").strip()[:500],
        "facets": facets,
        "degraded": False,
    }, usage
