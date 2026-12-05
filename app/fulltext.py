"""B3 全文比较的确定性贡献切分。

把已解析论文的 claim 作为贡献单元，按 evidence_span 的页码定位，按
（页码, claim kind, unitId）排序；不调用模型、不猜语义。
缺 span / 缺页码 / 缺引文 / kind 未标注 → 该单元 ``degraded=True``。
"""
from __future__ import annotations

import re

SECTION_BY_KIND = {
    "method": "方法/机制",
    "result": "结果/评测",
    "limitation": "局限",
    "hypothesis": "假设",
    "assumption": "假设",
}
KIND_ORDER = {"method": 0, "result": 1, "limitation": 2, "hypothesis": 3, "assumption": 3}


def _page(locator):
    if isinstance(locator, dict):
        value = locator.get("page")
    else:
        match = re.search(r"['\"]page['\"]\s*:\s*(\d+)", str(locator or ""))
        value = match.group(1) if match else None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def contribution_units(paper_id, claims, spans):
    """按 claim 切分贡献单元；逐单元保留 spanIds / pages / quote 与 degraded。"""
    spans_by_claim = {}
    for span in spans or []:
        payload = span.get("payload") or span
        spans_by_claim.setdefault(payload.get("claimId"), []).append(payload)
    units = []
    for claim in claims or []:
        payload = claim.get("payload") or claim
        if payload.get("paperId") != paper_id:
            continue
        text = str(payload.get("text") or "").strip()
        if not text:
            continue
        kind = str(payload.get("kind") or "").strip()
        rows = spans_by_claim.get(claim.get("id")) or []
        pages = sorted({page for row in rows for page in [_page(row.get("locator"))] if page})
        quotes = [str(row.get("quote") or "").strip() for row in rows
                  if str(row.get("quote") or "").strip()]
        degraded = not rows or not pages or not quotes or kind not in SECTION_BY_KIND
        units.append({
            "kind": kind or "unknown",
            "section": SECTION_BY_KIND.get(kind, "未标注"),
            "sectionSource": "claim-kind",
            "text": text,
            "spanIds": [row.get("id") for row in rows if row.get("id")],
            "pages": pages,
            "quote": quotes[0][:200] if quotes else "",
            "degraded": bool(degraded),
        })
    units.sort(key=lambda unit: (unit["pages"][0] if unit["pages"] else 10 ** 9,
                                 KIND_ORDER.get(unit["kind"], 9),
                                 unit["text"], ",".join(unit["spanIds"])))
    for index, unit in enumerate(units, 1):
        unit["unitId"] = "u-%s-%02d" % (paper_id, index)
    return units


def digest(paper_id, claims, spans):
    """返回 {units, text, degraded, unitCount}；text 仍受 1200 字上限。"""
    units = contribution_units(paper_id, claims, spans)
    lines = []
    for unit in units:
        location = ("p.%s" % ",".join(str(page) for page in unit["pages"])
                    if unit["pages"] else "无页码")
        flag = " [degraded]" if unit["degraded"] else ""
        lines.append("[%s|%s]%s %s" % (unit["section"], location, flag, unit["text"]))
    return {
        "units": units,
        "text": "\n".join(lines)[:1200],
        "degraded": any(unit["degraded"] for unit in units),
        "unitCount": len(units),
    }
