"""实验预登记：design 哈希、登记时序与授权前复算。

规则（方案 §3.2）：
- 创建 experiment 时写入 ``design.prereg.registeredAt`` 与 ``designSha256``；
- 授权执行前重算哈希，不一致即拒绝；
- 授权时间必须晚于登记时间；
- 执行后不得修改 design，只能追加 result。

旧 experiment 没有 ``prereg`` 时一律按只读兼容处理，不追溯补登记。
"""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone


class PreregError(Exception):
    """预登记或授权时序不合法；code 供 CLI/API 透出。"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def now_iso():
    """带微秒的 UTC 时间，避免同秒登记/授权被误判为时序颠倒。"""
    return (datetime.now(timezone.utc).isoformat(timespec="microseconds")
            .replace("+00:00", "Z"))


def _parse_ts(value, field):
    text = str(value or "").strip()
    if not text:
        raise PreregError("PREREG_MISMATCH", "%s 缺失" % field)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise PreregError("PREREG_MISMATCH", "%s 不是 ISO-8601 时间：%r" % (field, value)) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def design_without_prereg(design):
    if not isinstance(design, dict):
        return {}
    return {key: value for key, value in design.items() if key != "prereg"}


def design_sha256(design):
    """design 的稳定哈希；排除 prereg 自身，避免哈希自我引用。"""
    return hashlib.sha256(_canonical(design_without_prereg(design)).encode("utf-8")).hexdigest()


def is_preregistered(payload):
    design = (payload or {}).get("design") or {}
    return isinstance(design.get("prereg"), dict) and bool(design["prereg"])


def preregister(payload, registered_at=None, protocol_id=None, registered_by=None):
    """写入/刷新预登记字段，返回新 payload（不修改入参）。"""
    if not isinstance(payload, dict) or not isinstance(payload.get("design"), dict):
        raise PreregError("PREREG_MISMATCH", "experiment.design 必须是对象才能预登记")
    result = copy.deepcopy(payload)
    design = dict(result["design"])
    existing = design.get("prereg") if isinstance(design.get("prereg"), dict) else {}
    prereg = dict(existing)
    prereg["registeredAt"] = str(existing.get("registeredAt") or registered_at or now_iso())
    prereg["designSha256"] = design_sha256(design)
    if protocol_id and not prereg.get("protocolId"):
        prereg["protocolId"] = str(protocol_id)
    if registered_by and not prereg.get("registeredBy"):
        prereg["registeredBy"] = str(registered_by)
    design["prereg"] = prereg
    result["design"] = design
    return result


def verify_authorization(payload, authorized_at=None, authorized_by=None):
    """授权执行前校验登记哈希与时序；旧 experiment 返回 legacy 标记。"""
    design = (payload or {}).get("design") or {}
    prereg = design.get("prereg") if isinstance(design.get("prereg"), dict) else None
    if not prereg:
        return {"registered": False, "legacy": True, "designSha256": None,
                "registeredAt": None, "authorizedAt": None}
    expected = prereg.get("designSha256")
    actual = design_sha256(design)
    if not expected or expected != actual:
        raise PreregError(
            "PREREG_MISMATCH",
            "design 与预登记哈希不一致：登记 %s，当前 %s；执行前不得修改 design"
            % (expected, actual))
    if authorized_by is not None and str(authorized_by).strip().lower() in ("", "none"):
        raise PreregError("PREREG_MISMATCH", "缺少有效授权人，拒绝执行预登记实验")
    registered = _parse_ts(prereg.get("registeredAt"), "prereg.registeredAt")
    authorized = _parse_ts(authorized_at or now_iso(), "authorizedAt")
    if authorized <= registered:
        raise PreregError(
            "PREREG_MISMATCH",
            "authorizedAt（%s）必须晚于 registeredAt（%s）"
            % (authorized.isoformat(), registered.isoformat()))
    return {"registered": True, "legacy": False, "designSha256": actual,
            "registeredAt": prereg.get("registeredAt"),
            "authorizedAt": authorized.isoformat().replace("+00:00", "Z")}


def assert_design_unchanged(previous_payload, new_payload):
    """已预登记的 experiment 不允许改写 design；只允许追加 result/sandbox。"""
    previous = (previous_payload or {}).get("design") or {}
    prereg = previous.get("prereg") if isinstance(previous.get("prereg"), dict) else None
    if not prereg:
        return
    actual = design_sha256((new_payload or {}).get("design") or {})
    expected = prereg.get("designSha256")
    if actual != expected:
        raise PreregError(
            "PREREG_MISMATCH",
            "design 已被修改（登记 %s，当前 %s）；执行后只能追加 result"
            % (expected, actual))
