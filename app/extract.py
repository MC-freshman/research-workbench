"""主张抽取：LLM 返回结构化主张，逐条回核 quote 是否真实出现在指定页。"""
from __future__ import annotations

import json
import re

from .llm import LLMJsonError

CLAIM_KINDS = {"problem", "method", "hypothesis", "result", "limitation", "definition"}
SYSTEM = """你是严格的科研证据抽取器。只输出 JSON，不输出解释或 Markdown。
你的任务是从给定论文片段中抽取可核验的主张，每条主张必须绑定一段原文引文。
要求：
1. quote 必须是原文中逐字连续出现的英文片段，长度 20-300 字符，不得改写、不得拼接。
2. text 用中文概括该主张，不超过 200 字。
3. kind 只能是 problem / method / hypothesis / result / limitation / definition 之一。
4. page 必须是片段中 [[PAGE n]] 标记给出的页码。
5. confidence 是 0 到 1 的小数，表示该引文对主张的支持强度。
6. 最多 5 条；没有可抽取内容时返回 {"claims": []}。
输出格式：{"claims":[{"kind":"...","text":"...","quote":"...","page":3,"confidence":0.7}]}"""


def salvage_claims(text):
    """从被截断的 JSON 文本里抢救完整的 claim 对象（不完整尾部直接丢弃）。"""
    items, stack, seen = [], [], set()
    for index, char in enumerate(text):
        if char == "{":
            stack.append(index)
        elif char == "}" and stack:
            start = stack.pop()
            candidate = text[start:index + 1]
            try:
                parsed = json.loads(candidate)
            except ValueError:
                continue
            if isinstance(parsed, dict) and "kind" in parsed and "quote" in parsed:
                key = json.dumps(parsed, sort_keys=True, ensure_ascii=False)
                if key not in seen:
                    seen.add(key)
                    items.append(parsed)
    return items


def _normalize(text):
    return re.sub(r"\s+", " ", text or "").strip().lower()


def _clamp(value, default=0.5):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, number))


def extract_claims(client, paper, chunk, pages_text):
    user = "论文标题：%s\n\n论文摘要（截断）：%s\n\n正文片段：\n%s" % (
        paper.get("title", ""), (paper.get("abstract") or "")[:1200], chunk["text"])
    salvaged = 0
    try:
        payload, usage = client.complete_json(SYSTEM, user, temperature=0.1, max_tokens=3200)
    except LLMJsonError as exc:
        rescued = salvage_claims(exc.content)
        if not rescued:
            raise
        payload, usage, salvaged = {"claims": rescued}, {}, len(rescued)
    raw_claims = payload.get("claims") if isinstance(payload, dict) else None
    if not isinstance(raw_claims, list):
        raw_claims = []
    raw_claims = raw_claims[:8]
    kept, dropped_invalid, dropped_literal = [], 0, 0
    seen = set()
    for raw in raw_claims:
        if not isinstance(raw, dict):
            dropped_invalid += 1
            continue
        kind = str(raw.get("kind") or "").strip()
        quote = str(raw.get("quote") or "").strip()
        text = str(raw.get("text") or "").strip()
        try:
            page = int(raw.get("page"))
        except (TypeError, ValueError):
            page = None
        if kind not in CLAIM_KINDS or len(quote) < 20 or len(text) < 5:
            dropped_invalid += 1
            continue
        page_text = pages_text.get(page)
        if page_text is None:
            page_text = pages_text.get(chunk["startPage"], "")
        if _normalize(quote) not in _normalize(page_text):
            # 页码可能标错：在块内其它页里再找一次
            found_page = None
            for candidate in chunk["pages"]:
                if _normalize(quote) in _normalize(pages_text.get(candidate, "")):
                    found_page = candidate
                    break
            if found_page is None:
                dropped_literal += 1
                continue
            page = found_page
        key = _normalize(quote)[:200]
        if key in seen:
            dropped_invalid += 1
            continue
        seen.add(key)
        kept.append({
            "kind": kind,
            "text": text[:400],
            "quote": quote[:800],
            "page": page,
            "confidence": _clamp(raw.get("confidence"), 0.5),
        })
    return kept, {
        "returned": len(raw_claims),
        "kept": len(kept),
        "droppedInvalid": dropped_invalid,
        "droppedByLiteralCheck": dropped_literal,
        "dropped": dropped_invalid + dropped_literal,
        "usage": usage,
        "salvaged": salvaged,
    }
