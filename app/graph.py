"""类型化证据图谱（P7-a）与确定性结构空白规则（P7-b）。

落点：projects/<pid>/graph/evidence-graph.json（文件级产物，不进 contracts/）

节点 kind：paper / claim / limitation / contribution / assumption / condition / benchmark。
其中 paper / claim / limitation / contribution 是主张级主体；assumption / condition /
benchmark 是 ``assumes``、``fails_under``、``evaluated_on`` 三种结构边的类型化端点。

边 type：supports / contradicts / addresses / fails_under / assumes / evaluated_on。

关于边类型的取舍（用户本批裁决 vs P7 原方案）：
- 本批把可用边收窄为 supports / contradicts / addresses / fails_under 四种，不做开放
  关系抽取。
- 但 R1（未验假设）要求"存在假设、但没有评估覆盖该假设"，这必须有 ``assumes`` 与
  ``evaluated_on`` 的语义，否则规则无法确定性判定。因此本实现保留这两种边，并在此
  明写取舍：它们只服务 R1，不扩大开放关系抽取的范围。
- 每条边必须绑定非空 ``spanIds``；无出处的边拒绝写入。
- 语义匹配弱处一律标 ``degraded``，不冒充确定结论。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .protocol import PROJECT_ID_RE

GRAPH_SCHEMA = "research-evidence-graph/v1"
RULES_SCHEMA = "research-graph-rules/v1"
BIPARTITE_SCHEMA = "research-contribution-limitation-bipartite/v1"

NODE_KINDS = ("paper", "claim", "limitation", "contribution",
              "assumption", "condition", "benchmark")
EDGE_TYPES = ("supports", "contradicts", "addresses",
              "fails_under", "assumes", "evaluated_on")
CLAIM_STATUSES = ("supported", "contested", "unsupported", "unverified")
RESOLUTIONS = ("solved", "open", "unknown")
CONTRIBUTION_LABELS = ("incremental", "novel-direction", "ungrounded")
IMPLEMENTED_RULES = ("R1", "R2", "R3", "R4")
NOT_IMPLEMENTED_RULES = ()
CAPABILITY_STATUS = {
    "C1": {"status": "partial", "missing": ["LLM 描述", "gap 实体写入"]},
    "C3": {"status": "implemented", "missing": []},
}

ID_RE = re.compile(r"^[a-z][a-z0-9_-]{2,63}$")
DEFAULT_SIMILARITY_THRESHOLD = 0.6
MAX_LABEL = 500
MAX_NOTE = 1000
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")


class GraphError(Exception):
    """证据图谱不合法或不可回读。"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fail(code, message):
    raise GraphError(code, message)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _id_list(value, path):
    if not isinstance(value, list) or any(not _text(item) or not ID_RE.match(item) for item in value):
        _fail("INVALID_GRAPH", path + " must be a list of ids")
    return list(value)


# ---------- 文本相似度（零依赖、可复算） ----------

def _tokens(text):
    lowered = (text or "").lower()
    tokens = set(_TOKEN_RE.findall(lowered))
    for chunk in _CJK_RE.findall(lowered):
        if len(chunk) >= 2:
            tokens.update(chunk[index:index + 2] for index in range(len(chunk) - 1))
    return tokens


def text_similarity(left, right):
    """小写词项 + 中文二元组的包含式相似度（0–1），用于弱匹配并标 degraded。"""
    left_tokens, right_tokens = _tokens(left), _tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    return round(len(left_tokens & right_tokens) / min(len(left_tokens), len(right_tokens)), 4)


# ---------- 生成与校验 ----------

def _normalize_nodes(nodes):
    if not isinstance(nodes, list) or not nodes:
        _fail("INVALID_GRAPH", "nodes must be a non-empty list")
    rows, seen = [], set()
    for index, node in enumerate(nodes):
        path = "nodes[%d]" % index
        if not isinstance(node, dict):
            _fail("INVALID_GRAPH", path + " must be an object")
        node_id = str(node.get("id") or "").strip()
        if not ID_RE.match(node_id):
            _fail("INVALID_GRAPH", path + ".id is invalid")
        if node_id in seen:
            _fail("INVALID_GRAPH", "duplicate node id: " + node_id)
        seen.add(node_id)
        kind = node.get("kind")
        if kind not in NODE_KINDS:
            _fail("INVALID_GRAPH", "%s.kind must be one of %s" % (path, ", ".join(NODE_KINDS)))
        label = str(node.get("label") or "").strip()
        if not label:
            _fail("INVALID_GRAPH", path + ".label is required")
        if len(label) > MAX_LABEL:
            _fail("INVALID_GRAPH", path + ".label is too long")
        row = {"id": node_id, "kind": kind, "label": label}
        if "spanIds" in node:
            row["spanIds"] = _id_list(node.get("spanIds"), path + ".spanIds")
        if kind in ("claim", "limitation", "contribution") and not row.get("spanIds"):
            _fail("INVALID_GRAPH", "%s kind %s requires non-empty spanIds" % (path, kind))
        for key in ("claimId", "paperId"):
            if node.get(key) is not None:
                if not _text(node[key]) or not ID_RE.match(node[key]):
                    _fail("INVALID_GRAPH", "%s.%s must be an id" % (path, key))
                row[key] = node[key]
        if node.get("testsAssumptions") is not None:
            row["testsAssumptions"] = _id_list(node.get("testsAssumptions"),
                                                path + ".testsAssumptions")
        if node.get("family") is not None:
            if kind != "claim" or not _text(node["family"]) or len(node["family"]) > 100:
                _fail("INVALID_GRAPH", path + ".family is only for claim nodes, non-empty, <=100 chars")
            row["family"] = node["family"]
        if node.get("resolution") is not None:
            if kind != "limitation" or node["resolution"] not in RESOLUTIONS:
                _fail("INVALID_GRAPH", path + ".resolution is only for limitation nodes "
                      "and must be solved/open/unknown")
            row["resolution"] = node["resolution"]
        if node.get("claimStatus") is not None:
            if kind != "claim" or node["claimStatus"] not in CLAIM_STATUSES:
                _fail("INVALID_GRAPH", path + ".claimStatus is only for claim nodes "
                      "and must be supported/contested/unsupported/unverified")
            row["claimStatus"] = node["claimStatus"]
        if node.get("note") is not None:
            if not isinstance(node["note"], str) or len(node["note"]) > MAX_NOTE:
                _fail("INVALID_GRAPH", path + ".note must be a string of at most %d chars" % MAX_NOTE)
            row["note"] = node["note"]
        rows.append(row)
    return rows


def _normalize_edges(edges, node_ids):
    if not isinstance(edges, list):
        _fail("INVALID_GRAPH", "edges must be a list")
    rows, seen = [], set()
    for index, edge in enumerate(edges or []):
        path = "edges[%d]" % index
        if not isinstance(edge, dict):
            _fail("INVALID_GRAPH", path + " must be an object")
        edge_id = str(edge.get("id") or "e-%03d" % (index + 1)).strip()
        if not ID_RE.match(edge_id):
            _fail("INVALID_GRAPH", path + ".id is invalid")
        if edge_id in seen:
            _fail("INVALID_GRAPH", "duplicate edge id: " + edge_id)
        seen.add(edge_id)
        edge_type = edge.get("type")
        if edge_type not in EDGE_TYPES:
            _fail("INVALID_GRAPH", "%s.type must be one of %s" % (path, ", ".join(EDGE_TYPES)))
        for key in ("from", "to"):
            value = edge.get(key)
            if not _text(value):
                _fail("INVALID_GRAPH", "%s.%s is required" % (path, key))
            if value not in node_ids:
                _fail("INVALID_GRAPH", "%s.%s references unknown node: %s" % (path, key, value))
        span_ids = edge.get("spanIds")
        if not isinstance(span_ids, list) or not span_ids:
            _fail("INVALID_GRAPH", path + ".spanIds must be a non-empty list")
        span_ids = _id_list(span_ids, path + ".spanIds")
        row = {"id": edge_id, "type": edge_type, "from": edge["from"], "to": edge["to"],
               "spanIds": span_ids}
        if edge.get("covers") is not None:
            cov = _id_list(edge.get("covers"), path + ".covers")
            missing = [item for item in cov if item not in node_ids]
            if missing:
                _fail("INVALID_GRAPH", "%s.covers references unknown nodes: %s"
                      % (path, ", ".join(missing)))
            row["covers"] = cov
        if edge.get("note") is not None:
            if not isinstance(edge["note"], str) or len(edge["note"]) > MAX_NOTE:
                _fail("INVALID_GRAPH", path + ".note must be a string of at most %d chars" % MAX_NOTE)
            row["note"] = edge["note"]
        rows.append(row)
    return rows


def build_graph(project_id, nodes, edges, created_at=None):
    """规范化并校验图谱；边 id 缺省时按顺序生成 e-001…，保证可复算。"""
    if not PROJECT_ID_RE.match(str(project_id)):
        _fail("INVALID_PROJECT", "invalid project id: %r" % (project_id,))
    clean_nodes = _normalize_nodes(nodes)
    node_ids = {row["id"] for row in clean_nodes}
    clean_edges = _normalize_edges(edges, node_ids)
    document = {
        "schema": GRAPH_SCHEMA,
        "projectId": project_id,
        "createdAt": created_at or utc_now(),
        "nodes": clean_nodes,
        "edges": clean_edges,
    }
    validate_graph(document)
    return document


def validate_graph(document):
    if not isinstance(document, dict):
        _fail("INVALID_GRAPH", "graph must be an object")
    if document.get("schema") != GRAPH_SCHEMA:
        _fail("INVALID_GRAPH", "schema must be " + GRAPH_SCHEMA)
    if not PROJECT_ID_RE.match(str(document.get("projectId") or "")):
        _fail("INVALID_GRAPH", "invalid projectId")
    if not _text(document.get("createdAt")):
        _fail("INVALID_GRAPH", "createdAt is required")
    nodes = _normalize_nodes(document.get("nodes"))
    node_ids = {row["id"] for row in nodes}
    edges = _normalize_edges(document.get("edges"), node_ids)
    for node in nodes:
        for ref in node.get("testsAssumptions") or []:
            if ref not in node_ids:
                _fail("INVALID_GRAPH", "%s.testsAssumptions references unknown node: %s"
                      % (node["id"], ref))
    return {"nodes": nodes, "edges": edges}


def graph_sha256(document):
    validate_graph(document)
    return hashlib.sha256(_canonical(document).encode("utf-8")).hexdigest()


# ---------- 规则 R1 / R2（零 LLM、可复算） ----------

def _finding(rule, region_type, subject, target, edges, spans, degraded, statement):
    return {
        "rule": rule,
        "regionType": region_type,
        "subject": {"id": subject["id"], "kind": subject["kind"], "label": subject["label"]},
        "target": {"id": target["id"], "kind": target["kind"], "label": target["label"]},
        "edgeIds": [edge["id"] for edge in edges],
        "spanIds": sorted(set(spans)),
        "degraded": bool(degraded),
        "statement": statement,
    }


def _strong_cover(edge, target_id, nodes):
    if target_id in (edge.get("covers") or []):
        return True
    return target_id in (nodes[edge["to"]].get("testsAssumptions") or [])


def _weak_covers(edges, target, nodes, threshold):
    rows = []
    for edge in edges:
        target_node = nodes[edge["to"]]
        score = max(text_similarity(target["label"], target_node["label"]),
                    text_similarity(target["label"], edge.get("note") or ""))
        if score >= threshold:
            rows.append((edge, score))
    return rows


def compute_findings(graph, threshold=DEFAULT_SIMILARITY_THRESHOLD):
    """在图上跑 R1/R2，返回 findings 与覆盖轨迹；不调用任何模型、不写文件。"""
    validate_graph(graph)
    if not isinstance(threshold, (int, float)) or isinstance(threshold, bool) \
            or not 0 < threshold <= 1:
        _fail("INVALID_GRAPH", "threshold must be in (0, 1]")
    nodes = {node["id"]: node for node in graph["nodes"]}
    edges = graph["edges"]
    findings, covered = [], []

    def add_covered(rule, subject, target, rule_edges, degraded, score=None):
        covered.append({
            "rule": rule,
            "subject": {"id": subject["id"], "label": subject["label"]},
            "target": {"id": target["id"], "label": target["label"]},
            "edgeIds": [edge["id"] for edge in rule_edges],
            "degraded": bool(degraded),
            "similarity": score,
        })

    # R1：存在 assumes 边，但没有任何 evaluated_on 边覆盖该假设。
    for edge in edges:
        if edge["type"] != "assumes":
            continue
        subject, target = nodes[edge["from"]], nodes[edge["to"]]
        evaluations = [item for item in edges
                       if item["type"] == "evaluated_on" and item["from"] == subject["id"]]
        strong = [item for item in evaluations if _strong_cover(item, target["id"], nodes)]
        weak = [] if strong else _weak_covers(evaluations, target, nodes, threshold)
        if strong or weak:
            chosen = strong or [item for item, _ in weak]
            add_covered("R1", subject, target, chosen, degraded=not strong and bool(weak),
                        score=round(weak[0][1], 4) if weak and not strong else None)
            continue
        statement = ("方法「%s」宣示假设「%s」，但未见覆盖该假设的 evaluated_on 边；"
                     "按 R1 记为测量空白候选。" % (subject["label"], target["label"]))
        if evaluations:
            statement += "（已有 %d 条相关评估但未匹配到该假设，判定降级，需人工核对。）" % len(evaluations)
        findings.append(_finding("R1", "measurement-gap", subject, target,
                                 [edge] + evaluations, edge["spanIds"], bool(evaluations),
                                 statement))

    # R2：存在 fails_under 条件，但同一方法没有声明处理（addresses）该条件。
    for edge in edges:
        if edge["type"] != "fails_under":
            continue
        subject, target = nodes[edge["from"]], nodes[edge["to"]]
        declared = [item for item in edges
                    if item["type"] == "addresses" and item["from"] == subject["id"]]
        strong = [item for item in declared if item["to"] == target["id"]
                  or target["id"] in (item.get("covers") or [])]
        weak = [] if strong else _weak_covers(declared, target, nodes, threshold)
        if strong or weak:
            chosen = strong or [item for item, _ in weak]
            add_covered("R2", subject, target, chosen, degraded=not strong and bool(weak),
                        score=round(weak[0][1], 4) if weak and not strong else None)
            continue
        statement = ("方法「%s」声明在「%s」条件下失效，但未见该方法声明处理该条件的 "
                     "addresses 边；按 R2 记为未覆盖候选。" % (subject["label"], target["label"]))
        if declared:
            statement += "（已有 %d 条处理声明但未匹配到该条件，判定降级，需人工核对。）" % len(declared)
        findings.append(_finding("R2", "uncovered", subject, target,
                                 [edge] + declared, edge["spanIds"], bool(declared), statement))

    # R3：某 benchmark 只被单一方法族使用（至少 2 个方法，避免把“只有一篇在用”当偏置）。
    benchmark_uses = {}
    for edge in edges:
        if edge["type"] == "evaluated_on":
            benchmark_uses.setdefault(edge["to"], []).append(edge)
    for benchmark_id, uses in benchmark_uses.items():
        methods = {edge["from"]: nodes[edge["from"]] for edge in uses}
        if len(methods) < 2:
            continue
        families = {node.get("family") for node in methods.values() if node.get("family")}
        missing_family = any(not node.get("family") for node in methods.values())
        if len(families) > 1:
            continue
        subject = nodes[benchmark_id]
        representative = nodes[sorted(methods)[0]]
        family_label = (sorted(families)[0] if families else "未声明方法族")
        degraded = missing_family
        statement = ("基准「%s」仅被同一方法族「%s」的 %d 个方法使用；按 R3 记为上下文空白候选。"
                     % (subject["label"], family_label, len(methods)))
        if degraded:
            statement += "（部分方法未声明 family，按方法身份近似分组，判定降级。）"
        findings.append(_finding("R3", "context-gap", subject, representative,
                                 uses, [span for edge in uses for span in edge["spanIds"]],
                                 degraded, statement))

    # R4：存在 contradicts 边，且两端主张均被支持 → 矛盾未决。
    for edge in edges:
        if edge["type"] != "contradicts":
            continue
        left, right = nodes[edge["from"]], nodes[edge["to"]]
        statuses = (left.get("claimStatus"), right.get("claimStatus"))
        if any(status in ("unsupported", "contested") for status in statuses):
            continue
        degraded = any(status != "supported" for status in statuses)
        if degraded:
            statement = ("主张「%s」与「%s」存在 contradicts 边，但至少一端状态未标 supported"
                         "（实测 %s / %s），按 R4 记为降级矛盾候选，需人工核对。"
                         % (left["label"], right["label"], statuses[0] or "缺失",
                            statuses[1] or "缺失"))
        else:
            statement = ("主张「%s」与「%s」各自被支持，但存在 contradicts 边；"
                         "按 R4 记为未决证据冲突候选。" % (left["label"], right["label"]))
        subject, target = sorted((left, right), key=lambda node: node["id"])
        findings.append(_finding("R4", "conflicting-evidence", subject, target,
                                 [edge], edge["spanIds"], degraded, statement))

    findings.sort(key=lambda item: (item["rule"], item["subject"]["id"], item["target"]["id"],
                                    ",".join(item["edgeIds"])))
    covered.sort(key=lambda item: (item["rule"], item["subject"]["id"], item["target"]["id"]))
    by_rule = {rule: 0 for rule in IMPLEMENTED_RULES}
    for item in findings:
        by_rule[item["rule"]] = by_rule.get(item["rule"], 0) + 1
    return {
        "schema": RULES_SCHEMA,
        "graphSha256": graph_sha256(graph),
        "threshold": float(threshold),
        "rules": {"implemented": list(IMPLEMENTED_RULES),
                  "notImplemented": list(NOT_IMPLEMENTED_RULES)},
        "capabilities": {key: dict(value) for key, value in CAPABILITY_STATUS.items()},
        "findings": findings,
        "covered": covered,
        "summary": {
            "findings": len(findings),
            "degraded": len([item for item in findings if item["degraded"]]),
            "byRule": by_rule,
            "covered": len(covered),
        },
    }


def contribution_limitation_bipartite(graph):
    """C3 贡献 × 局限二部图：只有 contribution → limitation 的 addresses 边算真实边。

    局限的解决状态由 limitation 节点的 ``resolution`` 显式给出（solved/open/unknown）：
    - 只连到 solved → incremental
    - 只要连到 open → novel-direction
    - 含 unknown 或非 contribution→limitation 的 addresses 边 → 标 degraded / 记入 ignored
    不推断未标注的解决状态，也不伪造边；每条真实边都保留 ``spanIds`` 供回指。
    """
    validate_graph(graph)
    nodes = {node["id"]: node for node in graph["nodes"]}
    edges = graph["edges"]
    real_edges, ignored = [], []
    for edge in edges:
        if edge["type"] != "addresses":
            continue
        source, target = nodes[edge["from"]], nodes[edge["to"]]
        if source["kind"] == "contribution" and target["kind"] == "limitation":
            real_edges.append(edge)
        else:
            ignored.append({
                "edgeId": edge["id"],
                "reason": "addresses 边不是 contribution → limitation（%s → %s）"
                          % (source["kind"], target["kind"]),
            })

    linked = {}
    for edge in real_edges:
        linked.setdefault(edge["from"], []).append(edge)
    limitations = []
    for node_id in sorted({edge["to"] for edge in real_edges}):
        node = nodes[node_id]
        limitation_edges = [edge for edge in real_edges if edge["to"] == node_id]
        limitations.append({
            "id": node_id,
            "label": node["label"],
            "resolution": node.get("resolution") or "unknown",
            "addressedBy": sorted({edge["from"] for edge in limitation_edges}),
            "edgeIds": sorted(edge["id"] for edge in limitation_edges),
        })

    contributions = []
    for node in sorted((item for item in graph["nodes"] if item["kind"] == "contribution"),
                       key=lambda item: item["id"]):
        edges_here = sorted(linked.get(node["id"], []), key=lambda edge: edge["id"])
        if not edges_here:
            contributions.append({
                "id": node["id"], "label": node["label"], "positioning": "ungrounded",
                "limitationIds": [], "edgeIds": [], "degraded": False,
                "reason": "没有任何 contribution → limitation 的 addresses 边",
            })
            continue
        resolutions = [nodes[edge["to"]].get("resolution") or "unknown" for edge in edges_here]
        if any(value == "open" for value in resolutions):
            label = "novel-direction"
            degraded = any(value == "unknown" for value in resolutions)
            reason = "连到仍开放（open）的局限" + ("；另有 unknown 局限未确认" if degraded else "")
        elif all(value == "solved" for value in resolutions):
            label, degraded, reason = "incremental", False, "只连到已解决（solved）的局限"
        else:
            label, degraded = None, True
            reason = "局限解决状态含 unknown，无法确定性判定增量或新方向"
        contributions.append({
            "id": node["id"], "label": node["label"], "positioning": label,
            "limitationIds": sorted({edge["to"] for edge in edges_here}),
            "edgeIds": [edge["id"] for edge in edges_here],
            "degraded": degraded, "reason": reason,
        })

    by_label = {label: 0 for label in CONTRIBUTION_LABELS}
    for row in contributions:
        if row["positioning"]:
            by_label[row["positioning"]] = by_label.get(row["positioning"], 0) + 1
    return {
        "schema": BIPARTITE_SCHEMA,
        "implemented": True,
        "graphSha256": graph_sha256(graph),
        "labels": list(CONTRIBUTION_LABELS),
        "edges": [{"edgeId": edge["id"], "contributionId": edge["from"],
                   "limitationId": edge["to"], "spanIds": list(edge["spanIds"])}
                  for edge in sorted(real_edges, key=lambda item: item["id"])],
        "contributions": contributions,
        "limitations": limitations,
        "ignoredAddresses": ignored,
        "summary": {
            "edges": len(real_edges),
            "contributions": len(contributions),
            "degraded": len([row for row in contributions if row["degraded"]]),
            "undetermined": len([row for row in contributions if row["positioning"] is None]),
            "byLabel": by_label,
        },
    }


# ---------- 报告 ----------

def render_findings_report(report):
    """把规则结果渲染为 Markdown 段落；不含任何模型调用。"""
    if not isinstance(report, dict) or report.get("schema") != RULES_SCHEMA:
        _fail("INVALID_GRAPH", "rules report is invalid")
    summary = report.get("summary") or {}
    lines = [
        "## P7 证据图谱（结构性空白，规则式）",
        "",
        "> 图谱 sha256：`%s`；R1–R4 均为确定性规则，零 LLM 调用。" % report.get("graphSha256"),
        "> 强匹配 = benchmark.testsAssumptions / 边 covers / 目标节点同一；"
        "弱匹配 = 文本相似度 ≥ %.2f，弱匹配一律标 degraded，需人工核对。"
        % float(report.get("threshold") or DEFAULT_SIMILARITY_THRESHOLD),
        "> 本段不自动写入 gap 实体；C1 的 LLM 描述与 gap 写入仍未实现，"
        "不得据规则候选直接认定领域空白。",
        "",
        "- 规则候选：%d 条（R1 %d / R2 %d / R3 %d / R4 %d）；其中降级 %d 条；已覆盖轨迹 %d 条。" % (
            summary.get("findings", 0), (summary.get("byRule") or {}).get("R1", 0),
            (summary.get("byRule") or {}).get("R2", 0),
            (summary.get("byRule") or {}).get("R3", 0),
            (summary.get("byRule") or {}).get("R4", 0), summary.get("degraded", 0),
            summary.get("covered", 0)),
    ]
    if not report.get("findings"):
        lines.append("- 本图谱未命中 R1–R4 候选；这不等于“没有结构空白”，只说明当前图谱边不足。")
    else:
        lines += ["", "| 规则 | 区域类型 | 主体 | 对象 | 涉及边 | 降级 | 说明 |",
                  "| --- | --- | --- | --- | --- | --- | --- |"]
        for item in report["findings"]:
            lines.append("| %s | %s | %s | %s | %s | %s | %s |" % (
                item["rule"], item["regionType"], item["subject"]["label"],
                item["target"]["label"], ", ".join(item["edgeIds"]),
                "是" if item["degraded"] else "否", item["statement"]))
    degraded_cover = [item for item in report.get("covered") or [] if item.get("degraded")]
    if degraded_cover:
        lines += ["", "### 降级覆盖（已匹配但不作为确定结论）", ""]
        for item in degraded_cover:
            lines.append("- %s：%s → %s（边 %s，相似度 %s）" % (
                item["rule"], item["subject"]["label"], item["target"]["label"],
                ", ".join(item["edgeIds"]), item.get("similarity")))
    lines.append("")
    return lines


def render_bipartite_report(document):
    """渲染 C3 二部图；只呈现真实 contribution→limitation 边，未知状态如实留空。"""
    if not isinstance(document, dict) or document.get("schema") != BIPARTITE_SCHEMA:
        _fail("INVALID_GRAPH", "bipartite report is invalid")
    summary = document.get("summary") or {}
    by_label = summary.get("byLabel") or {}
    lines = [
        "## P7 贡献 × 局限二部图（C3）",
        "",
        "> 图谱 sha256：`%s`；只统计 contribution → limitation 的 addresses 边，"
        "每条真实边保留 spanIds 供回指。" % document.get("graphSha256"),
        "- 真实边：%d 条；incremental %d / novel-direction %d / ungrounded %d；"
        "降级 %d 条；未判定 %d 条。" % (
            summary.get("edges", 0), by_label.get("incremental", 0),
            by_label.get("novel-direction", 0), by_label.get("ungrounded", 0),
            summary.get("degraded", 0), summary.get("undetermined", 0)),
    ]
    if not document.get("contributions"):
        lines.append("- 图谱中没有 contribution 节点，本段不产出定位结论。")
    else:
        lines += ["", "| 贡献 | 定位 | 连到的局限 | 边 | 降级 | 说明 |",
                  "| --- | --- | --- | --- | --- | --- |"]
        for row in document["contributions"]:
            lines.append("| %s | %s | %s | %s | %s | %s |" % (
                row["label"], row.get("positioning") or "未判定",
                ", ".join(row.get("limitationIds") or []) or "无",
                ", ".join(row.get("edgeIds") or []) or "无",
                "是" if row.get("degraded") else "否", row.get("reason") or ""))
    ignored = document.get("ignoredAddresses") or []
    if ignored:
        lines += ["", "### 未计入二部图的 addresses 边", ""]
        for row in ignored:
            lines.append("- %s：%s" % (row["edgeId"], row["reason"]))
    lines.append("")
    return lines


# ---------- 落盘与回读 ----------

def _project_dir(data_dir, project_id):
    if not PROJECT_ID_RE.match(str(project_id)):
        _fail("NOT_FOUND", "invalid project id: %r" % (project_id,))
    root = Path(data_dir).resolve()
    directory = (root / project_id).resolve()
    if directory.parent != root or not directory.is_dir():
        _fail("NOT_FOUND", "project not found: " + str(project_id))
    return directory


def graph_dir(data_dir, project_id):
    target = _project_dir(data_dir, project_id) / "graph"
    target.mkdir(parents=True, exist_ok=True)
    return target


def write_graph(data_dir, document):
    validate_graph(document)
    path = graph_dir(data_dir, document["projectId"]) / "evidence-graph.json"
    path.write_text(json.dumps(document, ensure_ascii=False, indent=1) + "\n",
                    encoding="utf-8", newline="\n")
    return path


def read_graph(data_dir, project_id):
    path = _project_dir(data_dir, project_id) / "graph" / "evidence-graph.json"
    if not path.is_file():
        _fail("NOT_FOUND", "evidence graph not found: " + path.name)
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        _fail("INVALID_GRAPH", "invalid JSON: %s" % exc)
    validate_graph(document)
    return document
