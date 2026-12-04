"""gap 门槛 G0–G5 与状态机（P5）。

G0 协议完整 / G1 日志自洽 / G2 多库一致 / G3 反例检索 / G4 时间窗 / G5 结构化证据。
旧 gap（没有 protocolId / screeningLogId / gate）保持只读兼容：可读取、可确认，
但不会被追认为已过门槛；新写入一旦声明协议与日志，就必须先经 ``screen_gap``。
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone

from .coverage_matrix import CoverageMatrixError, validate_coverage_matrix
from .protocol import (
    ProtocolError, SEARCH_ADAPTERS, protocol_sha256, screening_sha256,
    validate_protocol, validate_screening_log,
)

GATE_KEYS = ("g0", "g1", "g2", "g3", "g4", "g5")
CORE_ROLES = ("discovery", "verification")


class GapGateError(Exception):
    """gap 未通过门槛或状态转换不合法。"""

    def __init__(self, code, message, gates=None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.gates = gates or {}


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _found_counterexample(payload):
    search = payload.get("counterexampleSearch") or {}
    try:
        found = int(search.get("foundCount") or 0)
    except (TypeError, ValueError):
        found = 0
    return bool(payload.get("counterexampleIds")) or found > 0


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


def _evaluate(payload, protocol, screening_log, matrix, claim_ids):
    results = {}

    def mark(key, passed, reason=""):
        results[key] = (bool(passed), reason)

    if protocol is None:
        mark("g0", False, "缺少检索协议")
    else:
        try:
            validate_protocol(protocol)
            errors = []
            if payload.get("protocolId") != protocol.get("protocolId"):
                errors.append("protocolId 不匹配")
            if payload.get("protocolSha256") != protocol_sha256(protocol):
                errors.append("protocolSha256 不匹配")
            core = [source for source in protocol.get("sources") or []
                    if source.get("role") in CORE_ROLES
                    and source.get("id") in SEARCH_ADAPTERS]
            if not core:
                errors.append("协议没有可尝试的核心检索源")
            for source in core:
                if source.get("status") not in ("ok", "unavailable"):
                    errors.append("核心源 %s 未尝试" % source.get("id"))
            mark("g0", not errors, "；".join(errors))
        except ProtocolError as exc:
            mark("g0", False, "协议不合法：" + exc.message)

    if screening_log is None:
        mark("g1", False, "缺少筛查日志")
    else:
        try:
            validate_screening_log(screening_log)
            errors = []
            if payload.get("screeningLogId") != screening_log.get("protocolId"):
                errors.append("screeningLogId 不匹配")
            if payload.get("screeningLogSha256") != screening_sha256(screening_log):
                errors.append("screeningLogSha256 不匹配")
            if protocol is not None and screening_log.get("protocolId") != protocol.get("protocolId"):
                errors.append("筛查日志与协议 protocolId 不一致")
            mark("g1", not errors, "；".join(errors))
        except ProtocolError as exc:
            mark("g1", False, "筛查日志不合法：" + exc.message)

    dimension = payload.get("dimension")
    if not dimension:
        mark("g2", False, "缺少 dimension")
    elif matrix is None:
        mark("g2", False, "缺少覆盖矩阵")
    else:
        try:
            validate_coverage_matrix(matrix)
            errors = []
            if matrix.get("protocolId") != payload.get("protocolId"):
                errors.append("覆盖矩阵与 gap 协议不一致")
            summary = (matrix.get("summary") or {}).get(dimension)
            if not isinstance(summary, dict):
                errors.append("覆盖矩阵缺少维度 " + dimension)
            else:
                sources = summary.get("independentSources") or {}
                if not (summary.get("uncovered") is True
                        or sources.get("support", 0) >= 2
                        or sources.get("oppose", 0) >= 2):
                    errors.append("该维度未达到 ≥2 个可用库 0 篇或 ≥2 个独立来源一致结论")
            mark("g2", not errors, "；".join(errors))
        except CoverageMatrixError as exc:
            mark("g2", False, "覆盖矩阵不合法：" + exc.message)

    search = payload.get("counterexampleSearch")
    if not isinstance(search, dict):
        mark("g3", False, "缺少 counterexampleSearch 记录")
    else:
        errors = []
        if not search.get("executed"):
            errors.append("反例检索未执行")
        if not search.get("queryIds"):
            errors.append("缺少反例查询 id")
        if not search.get("sourcesOk"):
            errors.append("缺少反例来源状态")
        if not _found_counterexample(payload) and search.get("foundCount") != 0:
            errors.append("foundCount 与反例记录不一致")
        mark("g3", not errors, "；".join(errors))

    if protocol is None:
        mark("g4", False, "缺少协议时间窗")
    else:
        window = ((protocol.get("scope") or {}).get("timeWindow") or {})
        if not isinstance(window.get("from"), str) or len(window["from"]) < 4:
            mark("g4", False, "协议缺少时间窗")
        elif matrix is None:
            mark("g4", False, "缺少覆盖矩阵，无法核对纳入工作")
        else:
            rows = {row.get("workId"): row for row in matrix.get("rows") or []}
            justified = set((payload.get("searchBoundary") or {})
                            .get("justifiedOutOfWindowIds") or [])
            errors = []
            for work_id in payload.get("representativeWorkIds") or []:
                row = rows.get(work_id)
                if row is None:
                    errors.append("覆盖矩阵缺少代表工作 " + str(work_id))
                    continue
                year = row.get("year")
                if year is None:
                    if work_id not in justified:
                        errors.append(str(work_id) + " 缺年份且未标 justified")
                elif _outside_window(year, window) and work_id not in justified:
                    errors.append(str(work_id) + " 越出时间窗且未标 justified")
            mark("g4", not errors, "；".join(errors))

    evidence = payload.get("evidenceClaimIds")
    if not isinstance(evidence, list) or not evidence:
        mark("g5", False, "缺少 evidenceClaimIds")
    else:
        errors = []
        if any(not isinstance(item, str) or not item for item in evidence):
            errors.append("evidenceClaimIds 含空值")
        if claim_ids is not None:
            known = set(claim_ids)
            missing = [item for item in evidence if item not in known]
            if missing:
                errors.append("未找到 claim：" + ", ".join(missing))
        mark("g5", not errors, "；".join(errors))

    return results


def gate_report(payload, protocol, screening_log, matrix, claim_ids=None):
    """返回 {g0…g5: {passed, reason}}；不写任何文件。"""
    results = _evaluate(payload, protocol, screening_log, matrix, claim_ids)
    return {key: {"passed": results[key][0], "reason": results[key][1]} for key in GATE_KEYS}


def evaluate_gates(payload, protocol, screening_log, matrix, claim_ids=None):
    report = gate_report(payload, protocol, screening_log, matrix, claim_ids)
    return {key: report[key]["passed"] for key in GATE_KEYS}


def screen_gap(payload, protocol, screening_log, matrix, claim_ids=None):
    """计算 G0–G5、写入 searchBoundary 与 gate，并给出 screened / rejected。

    反例检索发现已有工作 → rejected；否则全部门槛通过 → screened；
    任一门槛失败 → 抛 GapGateError，不返回半截状态。
    """
    document = copy.deepcopy(payload)
    if protocol is not None:
        boundary = dict(document.get("searchBoundary") or {})
        scope_window = (protocol.get("scope") or {}).get("timeWindow") or {}
        window = {"from": scope_window.get("from"), "rule": scope_window.get("rule")}
        if scope_window.get("to"):
            window["to"] = scope_window["to"]
        boundary["timeWindow"] = window
        boundary["databaseHits"] = {
            source.get("id"): int(source.get("retrieved") or 0)
            for source in protocol.get("sources") or []
            if source.get("status") in ("ok", "unavailable")
        }
        document["searchBoundary"] = boundary
    report = gate_report(document, protocol, screening_log, matrix, claim_ids)
    gate = {key: report[key]["passed"] for key in GATE_KEYS}
    gate["checkedAt"] = utc_now()
    document["gate"] = gate
    if _found_counterexample(document):
        document["status"] = "rejected"
        return document
    failed = [key for key in GATE_KEYS if not report[key]["passed"]]
    if failed:
        reasons = "；".join("%s %s" % (key, report[key]["reason"] or "未通过")
                           for key in failed)
        raise GapGateError("GATE_FAILED",
                           "gap 未通过门槛 " + ", ".join(failed) + "（" + reasons + "）",
                           gates=gate)
    document["status"] = "screened"
    return document


def is_gated(payload):
    return bool(payload.get("gate") or payload.get("protocolId")
                or payload.get("screeningLogId") or payload.get("protocolSha256"))


def assert_approvable(payload):
    """gated gap 必须先到 screened 且六个门全绿；旧 gap 保持原有确认行为。"""
    if not is_gated(payload):
        return
    if payload.get("status") != "screened":
        raise GapGateError("GATE_FAILED",
                           "gap 状态为 %r，须先通过 G0–G5 进入 screened"
                           % payload.get("status"))
    gate = payload.get("gate") or {}
    failed = [key for key in GATE_KEYS if gate.get(key) is not True]
    if failed:
        raise GapGateError("GATE_FAILED", "gap 未通过门槛：" + ", ".join(failed))
