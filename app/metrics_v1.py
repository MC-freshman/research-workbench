"""研究指标 ``research-metrics/v1``：单次运行、聚合与预登记比较。

只做机械计算与结构校验，不做统计推断以外的解释。
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import statistics
from pathlib import Path

SCHEMA = "research-metrics/v1"
_HEX64 = re.compile(r"^[a-f0-9]{64}$")


class MetricsError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def metrics_sha256(document):
    return hashlib.sha256(canonical(document).encode("utf-8")).hexdigest()


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def compare(observed, operator, threshold):
    if operator == "<":
        return observed < threshold
    if operator == "<=":
        return observed <= threshold
    if operator == ">":
        return observed > threshold
    if operator == ">=":
        return observed >= threshold
    if operator == "==":
        return observed == threshold
    if operator == "!=":
        return observed != threshold
    raise MetricsError("METRICS_INVALID", "未知比较运算符：%r" % (operator,))


def _summary(values, aggregation):
    if aggregation == "mean":
        center = statistics.fmean(values)
    elif aggregation == "median":
        center = statistics.median(values)
    elif aggregation == "sum":
        center = float(sum(values))
    elif aggregation == "min":
        center = float(min(values))
    elif aggregation == "max":
        center = float(max(values))
    else:
        raise MetricsError("METRICS_INVALID", "未知聚合方式：%r" % (aggregation,))
    return center


def build_document(experiment_id, design_sha256, started_at, finished_at,
                   environment, runs, metric_specs, deterministic=False, limitations=None):
    by_metric = {}
    for row in runs:
        values = row.get("values")
        if not isinstance(values, dict):
            continue
        arm = row.get("arm")
        for spec in metric_specs:
            value = values.get(spec["id"])
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            by_metric.setdefault(spec["id"], {}).setdefault(arm, []).append(float(value))
    aggregates, comparisons = {}, []
    for spec in metric_specs:
        metric_id = spec["id"]
        aggregation = spec.get("aggregation") or "mean"
        per_arm = {}
        for arm, values in (by_metric.get(metric_id) or {}).items():
            if not values:
                continue
            center = _summary(values, aggregation)
            count = len(values)
            sd = statistics.stdev(values) if count > 1 else 0.0
            half = 1.96 * sd / math.sqrt(count) if count > 1 else 0.0
            per_arm[arm] = {"mean": round(center, 6), "sd": round(sd, 6),
                            "n": count, "ci95": [round(center - half, 6),
                                                 round(center + half, 6)]}
        aggregates[metric_id] = per_arm
        for arm, stats in per_arm.items():
            comparisons.append({
                "metric": metric_id,
                "arm": arm,
                "operator": spec["operator"],
                "threshold": spec["threshold"],
                "observed": stats["mean"],
                "passed": compare(stats["mean"], spec["operator"], spec["threshold"]),
                "test": "none-deterministic" if deterministic else "ci95",
                "p": None,
                "effectSize": None,
            })
    document = {
        "schema": SCHEMA,
        "experimentId": experiment_id,
        "designSha256": design_sha256,
        "startedAt": started_at,
        "finishedAt": finished_at,
        "environment": environment,
        "runs": runs,
        "aggregates": aggregates,
        "comparisons": comparisons,
        "limitations": list(limitations or []),
    }
    return document


def validate(document, metric_specs=None, design_sha256=None):
    """返回结构化错误列表；不抛异常。"""
    errors = []

    def add(path, rule, detail):
        errors.append({"path": path, "rule": rule, "detail": detail})

    if not isinstance(document, dict):
        return [{"path": "$", "rule": "type", "detail": "metrics document must be an object"}]
    for key in ("schema", "experimentId", "designSha256", "startedAt", "finishedAt",
                "environment", "runs", "aggregates"):
        if key not in document:
            add("$", "required", "missing %r" % (key,))
    if document.get("schema") != SCHEMA:
        add("$.schema", "const", "must equal %r" % (SCHEMA,))
    if design_sha256 and document.get("designSha256") != design_sha256:
        add("$.designSha256", "const", "与预登记 designSha256 不一致")
    environment = document.get("environment")
    if not isinstance(environment, dict):
        add("$.environment", "type", "must be an object")
    else:
        for key in ("codeSha256", "dataSha256"):
            value = environment.get(key)
            if not isinstance(value, str) or not _HEX64.match(value):
                add("$.environment." + key, "pattern", "需要 64 位十六进制哈希")
    runs = document.get("runs")
    if not isinstance(runs, list):
        add("$.runs", "type", "must be an array")
        runs = []
    for index, row in enumerate(runs):
        if not isinstance(row, dict):
            add("$.runs[%d]" % index, "type", "must be an object")
            continue
        for key in ("arm", "repeat", "exitCode", "values"):
            if key not in row:
                add("$.runs[%d]" % index, "required", "missing %r" % (key,))
        values = row.get("values")
        if values is not None and not isinstance(values, dict):
            add("$.runs[%d].values" % index, "type", "must be an object")
    aggregates = document.get("aggregates")
    if not isinstance(aggregates, dict):
        add("$.aggregates", "type", "must be an object")
        aggregates = {}
    specs = metric_specs or []
    for spec in specs:
        metric_id = spec.get("id")
        per_arm = aggregates.get(metric_id)
        if not isinstance(per_arm, dict) or not per_arm:
            add("$.aggregates." + str(metric_id), "required",
                "预登记 metricSpec 未出现在 aggregates")
            continue
        for arm, stats in per_arm.items():
            if not isinstance(stats, dict):
                add("$.aggregates.%s.%s" % (metric_id, arm), "type", "must be an object")
                continue
            for key in ("mean", "sd", "n", "ci95"):
                if key not in stats:
                    add("$.aggregates.%s.%s" % (metric_id, arm), "required",
                        "missing %r" % (key,))
            ci = stats.get("ci95")
            if not isinstance(ci, list) or len(ci) != 2:
                add("$.aggregates.%s.%s.ci95" % (metric_id, arm), "type",
                    "must be a two-element array")
    for index, row in enumerate(document.get("comparisons") or []):
        if not isinstance(row, dict):
            add("$.comparisons[%d]" % index, "type", "must be an object")
            continue
        for key in ("metric", "arm", "operator", "threshold", "observed", "passed"):
            if key not in row:
                add("$.comparisons[%d]" % index, "required", "missing %r" % (key,))
        if row.get("metric") not in aggregates:
            add("$.comparisons[%d].metric" % index, "const",
                "comparison metric 不在 aggregates 中")
    return errors


def differential(aggregates, deterministic=False, arm_order=None,
                 min_n_for_inference=10):
    """按预登记方式给出分臂差异结论。

    确定性实验：差异是精确值，n 次重复只用于一致性验证，不作抽样推断。
    非确定性实验：样本量不足或未预登记检验方法时，明确写"不下结论"。
    """
    rows = []
    for metric in sorted(aggregates or {}):
        arms = aggregates.get(metric)
        if not isinstance(arms, dict) or len(arms) != 2:
            continue
        names = list(arm_order) if arm_order and all(
            arm in arms for arm in arm_order) and len(arm_order) == 2 else sorted(arms)
        left, right = names
        counts = {arm: int(arms[arm].get("n") or 0) for arm in names}
        means = {arm: arms[arm].get("mean") for arm in names}
        sds = {arm: arms[arm].get("sd") for arm in names}
        difference = round(float(means[right]) - float(means[left]), 6)
        row = {"metric": metric, "arms": names, "means": means, "sd": sds,
               "n": counts, "difference": difference, "p": None}
        if deterministic:
            row["method"] = "exact-deterministic"
            row["conclusion"] = "different" if abs(difference) > 0 else "same"
            row["note"] = ("确定性输出：差异为精确值；重复仅验证一致性，"
                           "不作抽样推断，也不外推到总体。")
        elif min(counts.values()) < min_n_for_inference:
            row["method"] = "none-insufficient-sample"
            row["conclusion"] = "no-conclusion"
            row["note"] = ("最小臂样本 n=%d < %d，样本量不足，不下结论。"
                           % (min(counts.values()), min_n_for_inference))
        else:
            row["method"] = "none-unimplemented"
            row["conclusion"] = "no-conclusion"
            row["note"] = ("非确定性样本达到 n=%d，但本版本未实现 Welch/bootstrap，"
                           "不得下结论。" % min(counts.values()))
        rows.append(row)
    return {
        "method": "exact-deterministic" if deterministic else "none",
        "deterministic": bool(deterministic),
        "rows": rows,
        "limitations": [
            "确定性实验的差异是固定证据包上的精确值，不代表抽样总体。",
            "不做 p 值/效应量；n 次重复用于哈希一致性，不是统计重复。",
        ] if deterministic else [
            "非确定性实验在当前样本量下不给出显著性结论。",
        ],
    }


def verify_file(path, expected_sha256, design_sha256=None, metric_specs=None):
    """校验 metrics.json 存在、哈希可复算、结构合法，并返回 (文档, 实测哈希)。"""
    try:
        target = Path(path)
    except TypeError as exc:
        raise MetricsError("METRICS_MISSING", "metricsPath 不是有效路径") from exc
    if not target.is_file():
        raise MetricsError("METRICS_MISSING", "metrics 文件不存在：%s" % target)
    actual = file_sha256(target)
    if not _HEX64.match(str(expected_sha256 or "")):
        raise MetricsError("METRICS_INVALID", "metricsSha256 必须是 64 位十六进制")
    if actual != expected_sha256:
        raise MetricsError("METRICS_HASH_MISMATCH",
                           "metricsSha256 不一致：记录 %s，实测 %s"
                           % (expected_sha256[:12], actual[:12]))
    document = read(target)
    errors = validate(document, metric_specs, design_sha256)
    if errors:
        raise MetricsError("METRICS_INVALID",
                           "metrics.json 结构不合法：%s" % errors[0]["detail"])
    return document, actual


def read(path):
    try:
        with open(path, encoding="utf-8-sig") as stream:
            document = json.load(stream)
    except (OSError, ValueError) as exc:
        raise MetricsError("METRICS_INVALID", "metrics.json 读不到或不是 JSON：%s" % exc) from exc
    if not isinstance(document, dict):
        raise MetricsError("METRICS_INVALID", "metrics.json 必须是对象")
    return document
