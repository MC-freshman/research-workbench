"""五维概念扩展（A2）：静态同义词优先，LLM 只做补充。

每维最多 per_dim 条，总查询数受 max_queries 限制；LLM 不可用时返回静态别名并标 degraded。
"""
from __future__ import annotations

import json

from .bridge import BridgeBudgetExceeded, BridgePending, BridgeTaskFailed

DIMENSIONS = ("synonym", "paradigm-upshift", "alternative-method",
              "cross-domain", "known-critique")

SYSTEM = (
    "你是科研检索助手。针对给定研究想法，从五个维度各写 1 条检索式："
    "synonym（同义说法）、paradigm-upshift（范式上移）、alternative-method（替代方法）、"
    "cross-domain（跨域迁移）、known-critique（已知批评）。"
    "只输出 JSON：{\"queries\": [{\"text\": \"...\", \"dimension\": \"synonym\"}]}。"
    "每条不超过 120 字，不要 Markdown，不要解释。"
)


def _idea_text(triplet):
    parts = [triplet.get(key) for key in ("problem", "method", "innovation")]
    facets = triplet.get("facets") or {}
    parts += [facets.get(key) for key in ("purpose", "mechanism", "evaluation", "application")]
    return " ".join(str(part) for part in parts if part).strip()


def _key(text):
    return " ".join(str(text or "").lower().split())


def _static_queries(triplet, domain_document):
    text = _idea_text(triplet).lower()
    rows = []
    for group in (domain_document or {}).get("synonymGroups") or []:
        canonical = str(group.get("canonical") or "").strip()
        aliases = [str(alias) for alias in group.get("aliases") or [] if str(alias).strip()]
        if not canonical:
            continue
        if canonical.lower() in text or any(alias.lower() in text for alias in aliases):
            rows.append({"text": canonical, "dimension": "synonym", "origin": "domain"})
    return rows


def _llm_queries(client, triplet, per_dim):
    queries, usage = [], {}
    if client is None:
        return queries, usage, True
    try:
        data, usage = client.complete_json(
            SYSTEM,
            json.dumps({"idea": _idea_text(triplet), "perDimension": int(per_dim)},
                       ensure_ascii=False),
            max_tokens=800)
    except (BridgePending, BridgeTaskFailed, BridgeBudgetExceeded):
        raise
    except Exception:  # noqa: BLE001 - 扩展失败不阻断检索，显式降级
        return queries, {}, True
    rows = data.get("queries") if isinstance(data, dict) else None
    counts = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        text = str(row.get("text") or "").strip()[:200]
        dimension = str(row.get("dimension") or "").strip()
        if not text or dimension not in DIMENSIONS:
            continue
        if counts.get(dimension, 0) >= max(0, int(per_dim)):
            continue
        counts[dimension] = counts.get(dimension, 0) + 1
        queries.append({"text": text, "dimension": dimension, "origin": "llm"})
    return queries, usage, False


def expand(client, triplet, domain_document=None, per_dim=1, max_queries=2):
    """返回 (queries, degraded, usage)。基础检索式永远排在第一条。"""
    base = str(triplet.get("problem") or "").strip()
    queries = []
    if base:
        queries.append({"text": base, "dimension": "base", "origin": "input"})
    static = _static_queries(triplet, domain_document)
    llm_rows, usage, degraded = _llm_queries(client, triplet, per_dim)
    seen = {_key(item["text"]) for item in queries}
    for row in static + llm_rows:
        key = _key(row["text"])
        if not key or key in seen:
            continue
        seen.add(key)
        queries.append(row)
    limit = max(1, int(max_queries))
    return queries[:limit], degraded, usage
