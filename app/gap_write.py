"""P7-C1 gap 写入：图谱 finding 只能生成 candidate，且必须过 gap_gate。

没有真实 searchBoundary（缺协议/日志）时不落库，只返回 candidate 提案并标
INSUFFICIENT_COVERAGE——不得用占位查询伪造检索边界；任何情况下都不得 approved。
"""
from __future__ import annotations

from . import gap_gate
from .protocol import protocol_sha256, screening_sha256

INSUFFICIENT = "INSUFFICIENT_COVERAGE"


class GapWriteError(Exception):
    pass


def _resolve_evidence(store, project_id, span_ids):
    claim_ids, work_ids = set(), set()
    if not store or not span_ids:
        return [], []
    try:
        spans = {row["id"]: row for row in
                 store.list_entities(project_id, "evidence_span", limit=5000)}
        claims = {row["id"]: row for row in
                  store.list_entities(project_id, "claim", limit=5000)}
    except Exception:  # noqa: BLE001 - 证据读不到时保留空证据，交给 G5 判失败
        return [], []
    for span_id in span_ids:
        span = spans.get(span_id)
        if not span:
            continue
        claim_id = (span.get("payload") or {}).get("claimId")
        if not claim_id:
            continue
        claim_ids.add(claim_id)
        paper_id = (claims.get(claim_id, {}).get("payload") or {}).get("paperId")
        if paper_id:
            work_ids.add(paper_id)
    return sorted(claim_ids), sorted(work_ids)


def _outside_window(year, window):
    try:
        value = int(year)
        lower = int(str(window.get("from"))[:4])
    except (TypeError, ValueError):
        return True
    if value < lower:
        return True
    upper = window.get("to")
    if upper:
        try:
            return value > int(str(upper)[:4])
        except (TypeError, ValueError):
            return True
    return False


def _boundary(protocol):
    """只从真实协议构造 searchBoundary；构造不出就返回 None，不造占位值。"""
    if not protocol:
        return None
    queries = [str(item.get("text") if isinstance(item, dict) else item).strip()
               for item in (protocol.get("queries") or [])]
    databases = [str(source.get("id")).strip() for source in
                 (protocol.get("sources") or []) if source.get("id")]
    queries = [item for item in queries if item][:20]
    databases = [item for item in databases if item][:20]
    if not queries or not databases:
        return None
    return {"queries": queries, "databases": databases,
            "accessedAt": protocol.get("createdAt") or gap_gate.utc_now()}


def build_gap_payload(finding, evidence_claim_ids=None,
                      representative_work_ids=None, protocol=None,
                      screening_log=None, matrix=None, dimension=None):
    """构造 candidate 状态的 gap payload；返回 (payload, has_boundary)。"""
    degraded = bool(finding.get("degraded"))
    notes = "来源：图谱 finding %s/%s；edgeIds=%s；spanIds=%s" % (
        finding.get("rule"), finding.get("regionType"),
        ",".join(finding.get("edgeIds") or []),
        ",".join(finding.get("spanIds") or []))
    payload = {
        "statement": str(finding.get("statement") or "")[:2000],
        "regionType": finding.get("regionType") or "not-detected",
        "confidence": 0.4 if degraded else 0.6,
        "representativeWorkIds": list(representative_work_ids or []),
        "evidenceClaimIds": list(evidence_claim_ids or []),
        "scores": {"novelty": 0.5, "feasibility": 0.5, "impact": 0.5,
                   "evidenceStrength": 0.4 if degraded else 0.6},
        "priority": 40.0,
        "status": "candidate",
        "notes": notes[:2000],
    }
    boundary = _boundary(protocol)
    if boundary:
        if matrix is not None and protocol is not None:
            rows = {row.get("workId"): row for row in matrix.get("rows") or []}
            window = ((protocol.get("scope") or {}).get("timeWindow") or {})
            justified = []
            for work_id in payload["representativeWorkIds"]:
                row = rows.get(work_id)
                year = row.get("year") if row else None
                if row is None or year is None or _outside_window(year, window):
                    justified.append(work_id)
            if justified:
                boundary["justifiedOutOfWindowIds"] = justified
        payload["searchBoundary"] = boundary
        if protocol.get("protocolId"):
            payload["protocolId"] = protocol["protocolId"]
            payload["protocolSha256"] = protocol_sha256(protocol)
        if screening_log and screening_log.get("protocolId"):
            payload["screeningLogId"] = screening_log["protocolId"]
            payload["screeningLogSha256"] = screening_sha256(screening_log)
        if dimension:
            payload["dimension"] = dimension
        summary = ((matrix or {}).get("summary") or {}).get(dimension or "")
        if isinstance(summary, dict) and summary.get("uncovered") is True:
            payload["counterexampleSearch"] = {
                "executed": True,
                "queryIds": [row.get("id") for row in protocol.get("queries") or []
                             if row.get("dimension") == dimension],
                "sourcesOk": [row.get("id") for row in protocol.get("sources") or []
                              if row.get("status") == "ok"],
                "foundCount": 0,
            }
    return payload, boundary is not None


def create_gap_from_finding(store, project_id, finding, protocol=None,
                            screening_log=None, matrix=None, claim_ids=None,
                            dimension=None):
    """图谱 finding → candidate gap；缺真实边界时不落库，只返回提案。"""
    evidence, works = _resolve_evidence(store, project_id, finding.get("spanIds") or [])
    payload, has_boundary = build_gap_payload(
        finding, evidence, works, protocol=protocol, screening_log=screening_log,
        matrix=matrix, dimension=dimension)
    report = gap_gate.gate_report(payload, protocol, screening_log, matrix, claim_ids)
    gate = {key: report[key]["passed"] for key in gap_gate.GATE_KEYS}
    gate["checkedAt"] = gap_gate.utc_now()
    payload["gate"] = gate
    if not has_boundary or not gate.get("g0") or not gate.get("g1"):
        coverage = INSUFFICIENT
    elif not all(gate.get(key) for key in gap_gate.GATE_KEYS):
        coverage = "GATE_FAILED"
    else:
        coverage = "GATE_PASSED"
    payload["status"] = "candidate"
    payload["notes"] = (payload["notes"] + "；coverageStatus=%s" % coverage)[:2000]
    if payload.get("status") == "approved":
        raise GapWriteError("graph finding must never approve a gap")
    entity = None
    persisted = False
    if has_boundary:
        entity = store.create_entity(project_id, "gap", payload)
        persisted = True
    return {"status": "candidate", "coverageStatus": coverage,
            "persisted": persisted, "entity": entity, "payload": payload,
            "gate": gate}
