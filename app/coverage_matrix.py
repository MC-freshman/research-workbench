"""维度 × 论文覆盖矩阵（P4）：文件级产物与报告渲染。

落点：projects/<pid>/protocols/<protocolId>/coverage-matrix.json

与旧 ``coverage.py`` 的术语提及级矩阵并列存在：本模块只按领域包
``evaluationDimensions`` 逐篇判定，不使用术语命中当空白结论；旧报告不回写。
"""
from __future__ import annotations

import copy
import hashlib
import json
import re

from .protocol import SOURCE_ALIASES, protocol_dir, validate_protocol

MATRIX_SCHEMA = "research-coverage-matrix/v1"

CELL_VERDICTS = ("support", "oppose", "untested", "not-applicable")
DIMENSION_VERDICTS = ("support", "oppose", "weak", "untested", "not-applicable", "conflict")
STRENGTHS = ("strong", "moderate", "none")
VERDICT_LABELS = {
    "support": "支持",
    "oppose": "反对",
    "weak": "弱（不足 2 篇独立论文）",
    "untested": "未测",
    "not-applicable": "不适用",
    "conflict": "证据冲突",
}
CELL_LABELS = {
    "support": "支持",
    "oppose": "反对",
    "untested": "未测",
    "not-applicable": "不适用",
}
STRENGTH_LABELS = {"strong": "强", "moderate": "中", "none": "无"}
DIMENSION_ID_RE = re.compile(r"^[a-z][a-z0-9_-]{2,63}$")


class CoverageMatrixError(Exception):
    """覆盖矩阵不合法。"""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _fail(code, message):
    raise CoverageMatrixError(code, message)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _year(value):
    if value is None or value == "":
        return None
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    _fail("INVALID_MATRIX", "work year must be an integer or null")


def _evidence_items(evidence, path):
    if not isinstance(evidence, list):
        _fail("INVALID_MATRIX", path + " must be a list")
    rows = []
    for index, item in enumerate(evidence):
        label = "%s[%d]" % (path, index)
        if not isinstance(item, dict):
            _fail("INVALID_MATRIX", label + " must be an object")
        claim_id, span_id = item.get("claimId"), item.get("spanId")
        for key, value in (("claimId", claim_id), ("spanId", span_id)):
            if value is not None and not _text(value):
                _fail("INVALID_MATRIX", "%s.%s must be a non-empty string or null" % (label, key))
        if not _text(claim_id) and not _text(span_id):
            _fail("INVALID_MATRIX", label + " must carry claimId or spanId")
        rows.append({"claimId": claim_id, "spanId": span_id})
    return rows


def _untested_cell():
    return {"verdict": "untested", "strength": "none", "evidence": [], "reason": None}


def _cell_from_judgment(judgment, path):
    verdict = judgment.get("verdict")
    if verdict not in CELL_VERDICTS:
        _fail("INVALID_MATRIX", path + ".verdict must be support/oppose/untested/not-applicable")
    evidence = _evidence_items(judgment.get("evidence") or [], path + ".evidence")
    reason = judgment.get("reason")
    if reason is not None and not isinstance(reason, str):
        _fail("INVALID_MATRIX", path + ".reason must be a string")
    if verdict in ("support", "oppose") and not evidence:
        _fail("INVALID_MATRIX", path + " support/oppose requires evidence references")
    if verdict == "untested" and evidence:
        _fail("INVALID_MATRIX", path + " untested must not carry evidence")
    if verdict == "not-applicable" and not _text(reason):
        _fail("INVALID_MATRIX", path + " not-applicable requires a reason")
    strength = "strong" if len(evidence) >= 2 else ("moderate" if evidence else "none")
    return {"verdict": verdict, "strength": strength, "evidence": evidence, "reason": reason}


def _dimension_rows(domain_document):
    dimensions = domain_document.get("evaluationDimensions") or []
    if not isinstance(dimensions, list) or len(dimensions) < 3:
        _fail("INVALID_DOMAIN", "domain needs at least 3 evaluationDimensions")
    rows, seen = [], set()
    for dimension in dimensions:
        if not isinstance(dimension, dict):
            _fail("INVALID_DOMAIN", "evaluationDimensions item must be an object")
        for key in ("id", "name", "definition"):
            if not _text(dimension.get(key)):
                _fail("INVALID_DOMAIN", "evaluationDimensions item missing " + key)
        if dimension["id"] in seen:
            _fail("INVALID_DOMAIN", "duplicate dimension id: " + dimension["id"])
        seen.add(dimension["id"])
        rows.append({"id": dimension["id"], "name": dimension["name"],
                     "definition": dimension["definition"]})
    return rows


def _normalize_works(works):
    rows, seen = [], set()
    for index, item in enumerate(works or []):
        path = "works[%d]" % index
        if not isinstance(item, dict):
            _fail("INVALID_MATRIX", path + " must be an object")
        work_id = str(item.get("workId") or "").strip()
        if not work_id:
            _fail("INVALID_MATRIX", path + ".workId is required")
        if work_id in seen:
            _fail("INVALID_MATRIX", "duplicate workId: " + work_id)
        seen.add(work_id)
        source = str(item.get("source") or "").strip()
        if not source:
            _fail("INVALID_MATRIX", path + ".source is required")
        rows.append({
            "workId": work_id,
            "title": str(item.get("title") or ""),
            "source": source,
            "year": _year(item.get("year")),
        })
    return rows


def _judgment_cells(judgments, works_by_id, dimension_ids):
    cells = {}
    for index, item in enumerate(judgments or []):
        path = "judgments[%d]" % index
        if not isinstance(item, dict):
            _fail("INVALID_MATRIX", path + " must be an object")
        work_id = str(item.get("workId") or "").strip()
        dimension = str(item.get("dimension") or "").strip()
        if work_id not in works_by_id:
            _fail("INVALID_MATRIX", path + " references unknown workId: " + work_id)
        if dimension not in dimension_ids:
            _fail("INVALID_MATRIX", path + " references unknown dimension: " + dimension)
        key = (work_id, dimension)
        if key in cells:
            _fail("INVALID_MATRIX", "duplicate judgment for %s / %s" % key)
        cells[key] = _cell_from_judgment(item, path)
    return cells


def _verdict_for(support, oppose, not_applicable, total):
    if support and oppose:
        return "conflict"
    chosen = support or oppose
    if not chosen:
        if total and len(not_applicable) == total:
            return "not-applicable"
        return "untested"
    works = {row["workId"] for row in chosen}
    sources = {row["source"] for row in chosen}
    if len(works) >= 2 and len(sources) >= 2:
        return "support" if support else "oppose"
    return "weak"


def _summarize(rows, dimension_id):
    groups = {verdict: [] for verdict in CELL_VERDICTS}
    for row in rows:
        cell = (row.get("cells") or {}).get(dimension_id) or _untested_cell()
        groups.setdefault(cell.get("verdict"), []).append(row)
    support, oppose = groups["support"], groups["oppose"]
    return {
        "verdict": _verdict_for(support, oppose, groups["not-applicable"], len(rows)),
        "support": len(support),
        "oppose": len(oppose),
        "untested": len(groups["untested"]),
        "notApplicable": len(groups["not-applicable"]),
        "independentSources": {
            "support": len({row["source"] for row in support}),
            "oppose": len({row["source"] for row in oppose}),
        },
    }


def _observed_counts(records):
    counts = {}
    for record in records or []:
        dimension = record.get("matchedDimension")
        source = record.get("source")
        if not dimension or not source:
            continue
        source = SOURCE_ALIASES.get(source, source)
        bucket = counts.setdefault(dimension, {})
        bucket[source] = bucket.get(source, 0) + 1
    return counts


def _uncovered(protocol_document, dimension_id, summary, observed):
    if observed is None:
        return None
    queried = {item.get("dimension") for item in protocol_document.get("queries") or []}
    if dimension_id not in queried:
        return None
    if summary["support"] or summary["oppose"]:
        return False
    ok_sources = [row.get("id") for row in protocol_document.get("sources") or []
                  if row.get("status") == "ok"]
    hits = observed.get(dimension_id) or {}
    zero = [source for source in ok_sources if hits.get(source, 0) == 0]
    return len(ok_sources) >= 2 and len(zero) >= 2


def build_coverage_matrix(protocol_document, domain, works, judgments, records=None):
    """按领域维度生成覆盖矩阵。

    ``records`` 为 P3 检索返回的原始记录；提供时才能计算 ``uncovered``，
    未提供则 ``uncovered`` 为 null，报告不得声称"未检出"。
    """
    validate_protocol(protocol_document)
    domain_document = getattr(domain, "document", None)
    if not isinstance(domain_document, dict):
        _fail("INVALID_DOMAIN", "domain must be a DomainProfile")
    dimensions = _dimension_rows(domain_document)
    dimension_ids = {item["id"] for item in dimensions}
    clean_works = _normalize_works(works)
    works_by_id = {row["workId"]: row for row in clean_works}
    cells = _judgment_cells(judgments, works_by_id, dimension_ids)
    rows = []
    for work in clean_works:
        row_cells = {}
        for dimension in dimensions:
            row_cells[dimension["id"]] = copy.deepcopy(
                cells.get((work["workId"], dimension["id"])) or _untested_cell())
        rows.append(dict(work, cells=row_cells))
    observed = None if records is None else _observed_counts(records)
    summary = {}
    for dimension in dimensions:
        row_summary = _summarize(rows, dimension["id"])
        row_summary["uncovered"] = _uncovered(
            protocol_document, dimension["id"], row_summary, observed)
        summary[dimension["id"]] = row_summary
    return {
        "schema": MATRIX_SCHEMA,
        "protocolId": protocol_document["protocolId"],
        "dimensions": dimensions,
        "rows": rows,
        "summary": summary,
    }


# ---------- 校验 ----------

def validate_coverage_matrix(document):
    if not isinstance(document, dict):
        _fail("INVALID_MATRIX", "coverage matrix must be an object")
    if document.get("schema") != MATRIX_SCHEMA:
        _fail("INVALID_MATRIX", "schema must be " + MATRIX_SCHEMA)
    if not _text(document.get("protocolId")):
        _fail("INVALID_MATRIX", "protocolId is required")
    dimensions = document.get("dimensions")
    if not isinstance(dimensions, list) or len(dimensions) < 3:
        _fail("INVALID_MATRIX", "dimensions must contain at least 3 items")
    dimension_ids, seen = [], set()
    for index, dimension in enumerate(dimensions):
        path = "dimensions[%d]" % index
        if not isinstance(dimension, dict):
            _fail("INVALID_MATRIX", path + " must be an object")
        for key in ("id", "name", "definition"):
            if not _text(dimension.get(key)):
                _fail("INVALID_MATRIX", "%s.%s is required" % (path, key))
        if not DIMENSION_ID_RE.match(dimension["id"]):
            _fail("INVALID_MATRIX", path + ".id is invalid")
        if dimension["id"] in seen:
            _fail("INVALID_MATRIX", "duplicate dimension id: " + dimension["id"])
        seen.add(dimension["id"])
        dimension_ids.append(dimension["id"])
    rows = document.get("rows")
    if not isinstance(rows, list):
        _fail("INVALID_MATRIX", "rows must be a list")
    work_ids = set()
    for index, row in enumerate(rows):
        _validate_row(row, "rows[%d]" % index, dimension_ids, work_ids)
    summary = document.get("summary")
    if not isinstance(summary, dict):
        _fail("INVALID_MATRIX", "summary must be an object")
    for dimension_id in dimension_ids:
        if dimension_id not in summary:
            _fail("INVALID_MATRIX", "summary missing dimension: " + dimension_id)
        _validate_summary(summary[dimension_id], "summary." + dimension_id,
                          _summarize(rows, dimension_id))
    extra = set(summary) - set(dimension_ids)
    if extra:
        _fail("INVALID_MATRIX", "summary has unknown dimensions: " + ", ".join(sorted(extra)))


def _validate_row(row, path, dimension_ids, work_ids):
    if not isinstance(row, dict):
        _fail("INVALID_MATRIX", path + " must be an object")
    work_id = row.get("workId")
    if not _text(work_id):
        _fail("INVALID_MATRIX", path + ".workId is required")
    if work_id in work_ids:
        _fail("INVALID_MATRIX", "duplicate workId: " + work_id)
    work_ids.add(work_id)
    if not _text(row.get("source")):
        _fail("INVALID_MATRIX", path + ".source is required")
    if not isinstance(row.get("title"), str):
        _fail("INVALID_MATRIX", path + ".title must be a string")
    year = row.get("year")
    if year is not None and (not isinstance(year, int) or isinstance(year, bool)):
        _fail("INVALID_MATRIX", path + ".year must be an integer or null")
    cells = row.get("cells")
    if not isinstance(cells, dict):
        _fail("INVALID_MATRIX", path + ".cells must be an object")
    extra = set(cells) - set(dimension_ids)
    if extra:
        _fail("INVALID_MATRIX", path + " has unknown dimensions: " + ", ".join(sorted(extra)))
    for dimension_id in dimension_ids:
        if dimension_id not in cells:
            _fail("INVALID_MATRIX", path + " missing dimension: " + dimension_id)
        _validate_cell(cells[dimension_id], "%s.cells.%s" % (path, dimension_id))


def _validate_cell(cell, path):
    if not isinstance(cell, dict):
        _fail("INVALID_MATRIX", path + " must be an object")
    verdict = cell.get("verdict")
    if verdict not in CELL_VERDICTS:
        _fail("INVALID_MATRIX", path + ".verdict is invalid")
    strength = cell.get("strength")
    if strength not in STRENGTHS:
        _fail("INVALID_MATRIX", path + ".strength is invalid")
    evidence = _evidence_items(cell.get("evidence") or [], path + ".evidence")
    reason = cell.get("reason")
    if reason is not None and not isinstance(reason, str):
        _fail("INVALID_MATRIX", path + ".reason must be a string")
    expected = "strong" if len(evidence) >= 2 else ("moderate" if evidence else "none")
    if strength != expected:
        _fail("INVALID_MATRIX", path + ".strength does not match evidence count")
    if verdict in ("support", "oppose") and not evidence:
        _fail("INVALID_MATRIX", path + " support/oppose requires evidence references")
    if verdict == "untested" and evidence:
        _fail("INVALID_MATRIX", path + " untested must not carry evidence")
    if verdict == "not-applicable" and not _text(reason):
        _fail("INVALID_MATRIX", path + " not-applicable requires a reason")


def _validate_summary(summary, path, expected):
    if not isinstance(summary, dict):
        _fail("INVALID_MATRIX", path + " must be an object")
    verdict = summary.get("verdict")
    if verdict not in DIMENSION_VERDICTS:
        _fail("INVALID_MATRIX", path + ".verdict is invalid")
    for key in ("support", "oppose", "untested", "notApplicable"):
        value = summary.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            _fail("INVALID_MATRIX", "%s.%s must be a non-negative integer" % (path, key))
        if value != expected[key]:
            _fail("INVALID_MATRIX", "%s.%s does not match rows" % (path, key))
    if verdict != expected["verdict"]:
        _fail("INVALID_MATRIX", path + ".verdict does not match rows")
    sources = summary.get("independentSources")
    if not isinstance(sources, dict):
        _fail("INVALID_MATRIX", path + ".independentSources must be an object")
    for key in ("support", "oppose"):
        value = sources.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            _fail("INVALID_MATRIX", "%s.independentSources.%s is invalid" % (path, key))
        if value != expected["independentSources"][key]:
            _fail("INVALID_MATRIX", "%s.independentSources.%s does not match rows" % (path, key))
    uncovered = summary.get("uncovered")
    if uncovered is not None and not isinstance(uncovered, bool):
        _fail("INVALID_MATRIX", path + ".uncovered must be boolean or null")


def matrix_sha256(document):
    return hashlib.sha256(_canonical(document).encode("utf-8")).hexdigest()


# ---------- 报告 ----------

def _coverage_label(summary):
    if summary.get("uncovered") is True:
        return "≥2 个可用库 0 篇（未检出）"
    if summary.get("uncovered") is False:
        return "有命中"
    return "未知（缺检索记录或该维度未检索）"


def _cell_label(cell):
    label = CELL_LABELS.get(cell.get("verdict"), cell.get("verdict"))
    if cell.get("verdict") in ("support", "oppose"):
        label += "/" + STRENGTH_LABELS.get(cell.get("strength"), cell.get("strength"))
        label += "（%d 证据）" % len(cell.get("evidence") or [])
    if cell.get("verdict") == "not-applicable":
        label += "（%s）" % (cell.get("reason") or "")
    return label


def render_coverage_report(document):
    """渲染 Markdown；只有 uncovered 为 true 时才允许出现"未检出"。"""
    validate_coverage_matrix(document)
    dimensions = document["dimensions"]
    summary = document["summary"]
    lines = [
        "# 覆盖矩阵报告（维度 × 论文）",
        "",
        "> 协议：`%s`。本报告只按评价维度逐篇判定，"
        "不使用术语提及级命中作为空白结论。" % document["protocolId"],
        "> C1 结论仅限该协议范围内的可复现检索，不得外推为“世界上不存在”。",
        "",
        "## 维度结论",
        "",
        "| 维度 | 结论 | 支持 | 反对 | 未测 | 不适用 | 支持来源 | 反对来源 | 检索覆盖 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for dimension in dimensions:
        row = summary[dimension["id"]]
        lines.append("| %s | %s | %d | %d | %d | %d | %d | %d | %s |" % (
            dimension["name"], VERDICT_LABELS[row["verdict"]], row["support"], row["oppose"],
            row["untested"], row["notApplicable"], row["independentSources"]["support"],
            row["independentSources"]["oppose"], _coverage_label(row)))
    headers = ["workId", "标题", "来源", "年份"] + [item["name"] for item in dimensions]
    lines += ["", "## 逐篇判定", "",
              "| " + " | ".join(headers) + " |",
              "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in document["rows"]:
        values = [row["workId"], row["title"], row["source"],
                  "" if row["year"] is None else str(row["year"])]
        values += [_cell_label(row["cells"][item["id"]]) for item in dimensions]
        lines.append("| " + " | ".join(values) + " |")
    reasons = []
    for row in document["rows"]:
        for dimension in dimensions:
            cell = row["cells"][dimension["id"]]
            if cell.get("verdict") == "not-applicable":
                reasons.append("- %s / %s：%s" % (
                    row["workId"], dimension["name"], cell.get("reason") or ""))
    if reasons:
        lines += ["", "## 不适用理由", ""] + reasons
    lines.append("")
    return "\n".join(lines)


# ---------- 落盘与回读 ----------

def write_coverage_matrix(data_dir, project_id, document):
    validate_coverage_matrix(document)
    directory = protocol_dir(data_dir, project_id, document["protocolId"])
    path = directory / "coverage-matrix.json"
    path.write_text(json.dumps(document, ensure_ascii=False, indent=1) + "\n",
                    encoding="utf-8", newline="\n")
    return path


def read_coverage_matrix(data_dir, project_id, protocol_id):
    path = protocol_dir(data_dir, project_id, protocol_id) / "coverage-matrix.json"
    if not path.is_file():
        _fail("NOT_FOUND", "coverage matrix not found: " + path.name)
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        _fail("INVALID_MATRIX", "invalid JSON: %s" % exc)
    validate_coverage_matrix(document)
    return document
