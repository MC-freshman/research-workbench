"""B4 矛盾检测 + F4 不确定性标注。

本版本只做：冲突分级、`contested` 自动标记、`verification` 标注。
不引入 `corroborated`，也不做多路复核后的提交。
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from .coverage import build_term_groups

GRADE_MIN = 3
PAIR_KINDS = ("result", "hypothesis")

# 规则配对只找“可比的”claim 对，不做结论判定；分级仍由 LLM 或人工给出。
_METRIC_RE = re.compile(
    r"\b(?:accuracy|precision|recall|f1(?:[- ]?score)?|auc|roc[- ]?auc|latency|throughput|"
    r"error(?:[- ]rate)?|loss|success[- ]rate|failure[- ]rate|false[- ]positive(?:[- ]rate)?|"
    r"false[- ]negative(?:[- ]rate)?|tpr|fpr|mrr|ndcg|pass@\d+|top[- ]?k)\b", re.I)
_CJK_METRIC_RE = re.compile(
    r"(准确率|精确率|召回率|成功率|失败率|错误率|误报率|漏报率|时延|延迟|吞吐量?|准确度)")
_LATIN_TOKEN_RE = re.compile(r"[a-z][a-z0-9_-]{3,}")
_STOPWORDS = {
    "that", "this", "with", "from", "have", "were", "which", "their", "there", "these",
    "those", "than", "then", "when", "where", "while", "into", "also", "such", "using",
    "used", "based", "approach", "method", "results", "result", "paper", "study",
    "propose", "proposed", "show", "shows", "however", "more", "most", "less",
}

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
    existing_verification = updated.get("verification")
    if human_priority and isinstance(existing_verification, dict):
        # 人工 supported 已有结论：保留其复核状态，只把冲突证据记进 conflicts。
        verification = existing_verification
    elif high:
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


def merge_conflicts(existing, incoming):
    """按 againstClaimId 合并，保留已有条目；同一对象取 grade 更高的一条。"""
    merged = {}
    for row in normalize_conflicts(existing) + normalize_conflicts(incoming):
        key = row["againstClaimId"]
        if key not in merged or row["grade"] >= merged[key]["grade"]:
            merged[key] = row
    return sorted(merged.values(), key=lambda row: (-row["grade"], row["againstClaimId"]))


def _claim_row(claim):
    payload = claim.get("payload") if isinstance(claim.get("payload"), dict) else claim
    claim_id = claim.get("id") or payload.get("id")
    if payload.get("kind") not in PAIR_KINDS or not claim_id:
        return None
    text = re.sub(r"\s+", " ", str(payload.get("text") or "")).strip().lower()
    tags = sorted({str(item).strip().lower() for item in (payload.get("tags") or [])
                   if str(item).strip()})
    metrics = {match.group(0).lower().replace(" ", "-")
               for match in _METRIC_RE.finditer(text)}
    metrics |= {match.group(1).lower() for match in _CJK_METRIC_RE.finditer(text)}
    tokens = {token for token in _LATIN_TOKEN_RE.findall(text) if token not in _STOPWORDS}
    return {"id": claim_id, "paperId": payload.get("paperId"), "text": text,
            "tags": tags, "metrics": metrics, "tokens": tokens}


def _shared_term_groups(left, right, groups):
    shared = []
    for group in groups:
        terms = [str(term).lower() for term in group.get("terms") or [] if term]
        if terms and any(term in left for term in terms) and any(term in right for term in terms):
            shared.append(group.get("canonical") or terms[0])
    return shared


def find_pairs(claims, domain_document=None, max_pairs=50):
    """规则批量找出可比的 claim 对；零模型调用。

    规则：同子问题（共享 tags / 领域术语 / ≥2 个内容词）或同指标（共享指标词）。
    只比 result / hypothesis，且跳过同一篇论文内部的主张。
    """
    groups = build_term_groups(domain_document) if domain_document else []
    rows = [row for row in (_claim_row(claim) for claim in claims) if row]
    pairs = []
    for index, left in enumerate(rows):
        for right in rows[index + 1:]:
            if left["paperId"] and left["paperId"] == right["paperId"]:
                continue
            shared_tags = sorted(set(left["tags"]) & set(right["tags"]))
            shared_terms = _shared_term_groups(left["text"], right["text"], groups)
            shared_metrics = sorted(left["metrics"] & right["metrics"])
            shared_tokens = sorted(left["tokens"] & right["tokens"])
            same_subquestion = bool(shared_tags or shared_terms or len(shared_tokens) >= 2)
            if not same_subquestion and not shared_metrics:
                continue
            rules = []
            if same_subquestion:
                rules.append("same-subquestion")
            if shared_metrics:
                rules.append("same-metric")
            pairs.append({"leftClaimId": left["id"], "rightClaimId": right["id"],
                          "rules": rules, "sharedTags": shared_tags,
                          "sharedTerms": shared_terms, "sharedMetrics": shared_metrics,
                          "sharedTokens": shared_tokens[:12]})
    pairs.sort(key=lambda row: (-len(row["rules"]), not bool(row["sharedMetrics"]),
                                row["leftClaimId"], row["rightClaimId"]))
    truncated = len(pairs) > max_pairs
    return {"pairs": pairs[:max_pairs], "claimsScanned": len(claims),
            "eligibleClaims": len(rows), "truncated": truncated}


def _add_usage(total, usage):
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        total[key] = total.get(key, 0) + int((usage or {}).get(key) or 0)


def judge_pairs(client, store, project_id, pairs, checked_at=None):
    """对规则挑出的 claim 对逐个判定，双向写回并合并已有冲突。"""
    usage_total = {}
    grades = {}
    written = 0
    results = []
    for pair in pairs:
        left = store.get_entity(project_id, "claim", pair["leftClaimId"])
        right = store.get_entity(project_id, "claim", pair["rightClaimId"])
        conflict, usage = detect_conflict(
            client, dict(left["payload"], id=left["id"]),
            dict(right["payload"], id=right["id"]))
        _add_usage(usage_total, usage)
        grades[str(conflict["grade"])] = grades.get(str(conflict["grade"]), 0) + 1
        for source, target in ((left, right), (right, left)):
            current = store.get_entity(project_id, "claim", source["id"])
            merged = merge_conflicts(current["payload"].get("conflicts") or [],
                                     [dict(conflict, againstClaimId=target["id"])])
            record_conflicts(store, project_id, source["id"], merged, checked_at=checked_at)
            written += 1
        results.append({"leftClaimId": left["id"], "rightClaimId": right["id"],
                        "grade": conflict["grade"],
                        "comparableConditions": conflict["comparableConditions"]})
    store.audit_event(project_id, "claim.conflicts.batch", {
        "pairs": len(pairs), "claimsWritten": written, "grades": grades,
        "usage": usage_total, "checkedAt": checked_at or _now()})
    return {"pairs": len(pairs), "claimsWritten": written, "grades": grades,
            "usage": usage_total, "results": results}


def detect_conflicts(client, store, project_id, domain_document=None, max_pairs=50,
                     checked_at=None):
    """批处理入口：规则配对 + LLM 分级 + 双向写回 + 审计。"""
    claims = store.list_entities(project_id, "claim", limit=500)
    found = find_pairs(claims, domain_document=domain_document, max_pairs=max_pairs)
    report = judge_pairs(client, store, project_id, found["pairs"], checked_at=checked_at)
    report.update({"claimsScanned": found["claimsScanned"],
                   "eligibleClaims": found["eligibleClaims"],
                   "truncated": found["truncated"]})
    return report
