"""P7-C1 描述层：只给确定性 finding 写可读说明。

规则判定、降级标记、规则编号与结论条数全部由 ``graph.compute_findings`` 决定；
本模块只追加 ``description`` 文本，不改判定、不新增 finding。
模型不可用或输出不合格时退回 ``statement`` 模板并标 ``descriptionDegraded``。
"""
from __future__ import annotations

import copy
import json
import re

SYSTEM = """你是科研写作助手。给定确定性规则产出的 gap 候选，只把每条候选写成可读的中文说明。
硬约束：
1. 只解释已有结论，不得改变判定、不得新增结论、不得删减条目。
2. 不得出现其他规则编号（例如本条是 R1，就不得写 R2/R3/R4）。
3. 不得写“已覆盖 / 已解决 / 不是空白 / 无需处理 / 无风险”等改变结论的措辞。
4. description 不超过 200 字。
只输出 JSON：{"descriptions":[{"index":0,"description":"..."}]}"""

FORBIDDEN_PHRASES = ("已覆盖", "已解决", "不是空白", "无需处理", "无风险", "已通过")
RULE_RE = re.compile(r"R[1-9][0-9]*")


def _valid(description, finding):
    text = str(description or "").strip()
    if not text or len(text) > 500:
        return False
    own_rule = str(finding.get("rule") or "")
    if any(code != own_rule for code in RULE_RE.findall(text)):
        return False
    if any(phrase in text for phrase in FORBIDDEN_PHRASES):
        return False
    return True


def _brief(index, finding):
    return {
        "index": index,
        "rule": finding.get("rule"),
        "regionType": finding.get("regionType"),
        "degraded": bool(finding.get("degraded")),
        "subject": (finding.get("subject") or {}).get("label"),
        "target": (finding.get("target") or {}).get("label"),
        "statement": finding.get("statement"),
    }


def describe_findings(client, report):
    """返回 report 的副本，逐条补 description；判定字段一字不改。"""
    result = copy.deepcopy(report or {})
    findings = result.get("findings") or []
    descriptions, usage, llm_used = {}, {}, False
    if client is not None and findings:
        try:
            payload, usage = client.complete_json(
                SYSTEM,
                json.dumps({"findings": [_brief(index, item)
                                         for index, item in enumerate(findings)]},
                           ensure_ascii=False),
                temperature=0.2, max_tokens=1500)
        except Exception:  # noqa: BLE001 - 模型不可用退回模板，不阻断报告
            payload, usage = None, {}
        if isinstance(payload, dict):
            llm_used = True
            for item in payload.get("descriptions") or []:
                if isinstance(item, dict) and isinstance(item.get("index"), int):
                    descriptions[item["index"]] = item.get("description")
    fallbacks = 0
    for index, finding in enumerate(findings):
        candidate = descriptions.get(index) if llm_used else None
        if _valid(candidate, finding):
            finding["description"] = str(candidate).strip()
            finding["descriptionSource"] = "llm"
            finding["descriptionDegraded"] = bool(finding.get("degraded"))
        else:
            finding["description"] = str(finding.get("statement") or "")
            finding["descriptionSource"] = "template"
            finding["descriptionDegraded"] = True
            fallbacks += 1
    result["description"] = {
        "llmUsed": llm_used,
        "templateFallbacks": fallbacks,
        "degraded": bool(fallbacks or not llm_used),
        "usage": usage or {},
    }
    return result
