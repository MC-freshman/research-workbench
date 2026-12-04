"""B4 矛盾检测 + F4 不确定性标注。

本版本只做：冲突分级、`contested` 自动标记、`verification` 标注。
不引入 `corroborated`，也不做多路复核后的提交。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

GRADE_MIN = 3

SYSTEM = """你是严谨的跨论文矛盾审查员。只输出 JSON，不输出解释或 Markdown。
判断两条 claim 在结果/结论上是否真的冲突：
- grade：1 到 5 的整数，3 及以上表示实质性矛盾；
- comparableConditions：布尔，只有实验条件、数据集、指标口径可比时才为 true；
- reason：一句中文理由，指出冲突点或不可比的原因。
输出格式：{"grade":3,"comparableConditions":true,"reason":"..."}"""


class ConflictError(Exception):
    pass


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def normalize_conflicts(rows):
    if not isinstance(rows, list):
        raise ConflictError("conflicts 必须是数组")
    result = []
    for row in rows:
        if not isinstance(row, dict):
            raise ConflictError("单条 conflict 必须是对象")
        against = str(row.get("againstClaimId") or "").strip()
        if not against:
            raise ConflictError("conflict 缺少 againstClaimId")
        try:
            grade = int(row.get("grade"))
        except (TypeError, ValueError) as exc:
            raise ConflictError("conflict grade 必须是整数") from exc
        if grade < 1 or grade > 5:
            raise ConflictError("conflict grade 必须在 1..5")
        reason = str(row.get("reason") or "").strip()
        if not reason:
            raise ConflictError("conflict 缺少 reason")
        result.append({"againstClaimId": against, "grade": grade,
                       "reason": reason[:500],
                       "comparableConditions": bool(row.get("comparableConditions"))})
    return result


def detect_conflict(client, claim, other, excerpt=None):
    """对一对 claim 做冲突分级；返回 (conflict, usage)。"""
    user = json.dumps({
        "claim": {"id": claim.get("id"), "kind": claim.get("kind"),
                  "text": claim.get("text"), "notes": claim.get("notes")},
        "other": {"id": other.get("id"), "kind": other.get("kind"),
                  "text": other.get("text"), "notes": other.get("notes")},
        "excerpt": excerpt,
    }, ensure_ascii=False)
    payload, usage = client.complete_json(SYSTEM, user, temperature=0.1, max_tokens=400)
    if not isinstance(payload, dict):
        raise ConflictError("冲突判定不是对象")
    try:
        grade = int(payload.get("grade"))
    except (TypeError, ValueError) as exc:
        raise ConflictError("冲突判定缺少整数 grade") from exc
    if grade < 1 or grade > 5:
        raise ConflictError("冲突判定 grade 必须在 1..5")
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise ConflictError("冲突判定缺少 reason")
    if not other.get("id"):
        raise ConflictError("被比较 claim 缺少 id")
    return {
        "againstClaimId": other["id"], "grade": grade,
        "reason": reason[:500],
        "comparableConditions": bool(payload.get("comparableConditions")),
    }, usage


def apply_conflicts(payload, conflicts, human_status=None, checked_at=None):
    """把冲突写回 claim；人工 supported 优先级高于自动 contested。"""
    updated = dict(payload)
    normalized = normalize_conflicts(conflicts)
    previous = updated.get("status", "unverified")
    human_priority = human_status is True or previous == "supported"
    high = [row for row in normalized
            if row["grade"] >= GRADE_MIN and row["comparableConditions"]]
    if high and not human_priority:
        updated["status"] = "contested"
    else:
        updated["status"] = previous
    if high:
        contradicted = sorted({row["againstClaimId"] for row in high})
        verification = {"state": "contradicted", "contradictedBy": contradicted,
                        "checkedAt": checked_at or _now()}
    elif updated.get("spanIds"):
        verification = {"state": "single-source", "checkedAt": checked_at or _now()}
    else:
        verification = {"state": "unverified", "checkedAt": checked_at or _now()}
    updated["conflicts"] = normalized
    updated["verification"] = verification
    audit = {
        "claimId": updated.get("id"),
        "previousStatus": previous,
        "newStatus": updated["status"],
        "humanPriority": human_priority,
        "conflicts": len(normalized),
        "highGrade": len(high),
        "statusChanged": previous != updated["status"],
        "checkedAt": verification["checkedAt"],
    }
    return updated, audit


def record_conflicts(store, project_id, claim_id, conflicts, human_status=None,
                     checked_at=None):
    """写回 claim 并记审计；返回 (record, audit)。"""
    claim = store.get_entity(project_id, "claim", claim_id)
    updated, audit = apply_conflicts(claim["payload"], conflicts,
                                     human_status=human_status, checked_at=checked_at)
    record = store.update_entity(project_id, "claim", claim_id, updated)
    store.audit_event(project_id, "claim.conflict", audit)
    return record, audit
