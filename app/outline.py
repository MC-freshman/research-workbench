"""论文大纲生成：从已确认继续的交接数据生成结构化大纲（不调用 LLM）。

大纲只重组项目里已有的 gap/candidate/experiment/decision/paper/claim/span，
不引入新事实；证据不足时写入 caveats。
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

from .handoff import build_handoff

SCHEMA = "research-paper-outline/v1"


class OutlineError(Exception):
    pass


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]


def _canonical(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


_CCF_LABELS = {"unknown": "unknown（未匹配本地 CCF seed）"}


def _ccf_label(paper):
    rank = paper.get("ccfRank")
    if not rank:
        return None
    return _CCF_LABELS.get(rank, str(rank))


def _paper_label(paper):
    bits = [paper.get("title") or paper.get("id")]
    venue = paper.get("venue")
    year = paper.get("year")
    if venue:
        bits.append(venue)
    if year:
        bits.append(str(year))
    ccf = _ccf_label(paper)
    if ccf:
        bits.append("CCF %s" % ccf)
    return " · ".join(bits)


def build_outline(store, project_id, decision_id=None):
    """生成大纲。守卫与 handoff 一致：proceed 且实验非 not-run。"""
    bundle = build_handoff(store, project_id, decision_id)
    candidate = bundle["candidate"]
    gap = bundle["gap"]
    experiment = bundle["experiment"]
    decision = bundle["decision"]
    papers = bundle["evidence"].get("papers") or []
    claims = bundle["evidence"].get("claims") or []
    caveats = list(bundle.get("caveats") or [])
    unknown_ccf = [paper for paper in papers
                   if (paper.get("ccfRank") or "unknown") == "unknown"]
    if unknown_ccf:
        venues = sorted({str(paper.get("venue") or "未登记") for paper in unknown_ccf})
        caveats.append(
            "%d 篇文献的 CCF 等级为 unknown（venue：%s）：本地 CCF seed 目录未包含该 venue，"
            "不代表低于 B，也不得据此推断等级或臆造分级。" % (
                len(unknown_ccf), "、".join(venues)))

    raw_title = candidate.get("problemStatement") or bundle["project"].get("name") or "未命名研究"
    title = raw_title[:100] + ("…" if len(raw_title) > 100 else "")
    result = experiment.get("result") or {}
    design = experiment.get("design") or {}
    ccf = decision.get("ccfAssessment") or {}

    sections = [
        {
            "id": "abstract",
            "title": "摘要",
            "points": [
                "研究问题：%s" % (candidate.get("problemStatement") or gap.get("statement") or ""),
                "可证伪假设：%s" % (candidate.get("falsifiableHypothesis") or ""),
                "方法：%s" % (design.get("treatment") or "按实验设计执行"),
                "结果：%s（%s）" % (result.get("state") or "unknown", result.get("summary") or ""),
                "边界：CCF 评估为 %s（provisional），不宣称 CCF-A/B。" % (ccf.get("rank") or "unknown"),
            ],
        },
        {
            "id": "introduction",
            "title": "1 引言",
            "points": [
                "空白：%s" % (gap.get("statement") or ""),
                "候选问题：%s" % (candidate.get("problemStatement") or ""),
                "贡献类型：%s" % (candidate.get("contributionType") or ""),
                "成功标准：%s" % ("；".join(candidate.get("successCriteria") or []) or "未填写"),
                "失败标准：%s" % ("；".join(candidate.get("failureCriteria") or []) or "未填写"),
            ],
        },
        {
            "id": "related-work",
            "title": "2 相关工作",
            "points": [
                "%s（%s）DOI: %s" % (_paper_label(paper), paper.get("fullTextStatus") or "unknown",
                                     paper.get("doi") or "未登记")
                for paper in papers
            ] or ["暂无 paper/claim 证据；需补文献后成稿。"],
        },
        {
            "id": "method",
            "title": "3 方法",
            "points": [
                "基线：%s" % (design.get("baseline") or ""),
                "处理：%s" % (design.get("treatment") or ""),
                "指标：%s" % ("；".join(design.get("metrics") or []) or "未填写"),
                "停止规则：%s" % (design.get("stoppingRule") or ""),
                "隔离：%s" % ((experiment.get("sandbox") or {}).get("isolation") or ""),
            ],
        },
        {
            "id": "results",
            "title": "4 结果",
            "points": [
                "实验状态：%s" % (result.get("state") or "unknown"),
                "摘要：%s" % (result.get("summary") or ""),
                "日志哈希：%s" % (result.get("logsSha256") or "无"),
                "证据：%s" % ("；".join(result.get("evidence") or []) or "无"),
            ],
        },
        {
            "id": "discussion",
            "title": "5 讨论",
            "points": [
                "决策：%s" % (decision.get("verdict") or ""),
                "理由：%s" % (decision.get("rationale") or ""),
                "下一步：%s" % ("；".join(decision.get("nextActions") or []) or "未填写"),
                "CCF 短板：%s" % ("；".join(ccf.get("shortfalls") or []) or "未填写"),
            ],
        },
        {
            "id": "limitations",
            "title": "6 限制",
            "points": list(caveats) or ["未登记限制。"],
        },
        {
            "id": "conclusion",
            "title": "7 结论",
            "points": [
                "结论需与实验状态一致：当前为 %s。" % (result.get("state") or "unknown"),
                "不得把 not-run、stop 或 provisional 写成已验证结论。",
            ],
        },
    ]

    evidence_map = []
    for claim in claims:
        for span in claim.get("spans") or []:
            evidence_map.append({
                "claimId": claim.get("id"),
                "paperId": claim.get("paperId"),
                "paperTitle": claim.get("paperTitle"),
                "text": claim.get("text"),
                "locator": span.get("locator"),
                "quote": span.get("quote"),
                "sourceSha256": span.get("sourceSha256"),
                "verified": span.get("verified"),
            })

    outline = {
        "schema": SCHEMA,
        "generatedAt": _now(),
        "project": bundle["project"],
        "decisionId": decision.get("id"),
        "candidateId": candidate.get("id"),
        "experimentId": experiment.get("id"),
        "title": title,
        "sections": sections,
        "evidenceMap": evidence_map,
        "counts": {"papers": len(papers), "claims": len(claims), "spans": len(evidence_map)},
        "caveats": list(caveats),
        "sourceBundleSha256": bundle.get("bundleSha256"),
    }
    outline["outlineSha256"] = hashlib.sha256(
        _canonical({key: outline[key] for key in
                    ("schema", "generatedAt", "project", "decisionId", "candidateId",
                     "experimentId", "title", "sections", "evidenceMap", "counts",
                     "caveats", "sourceBundleSha256")}).encode("utf-8")).hexdigest()
    return outline


def _render_markdown(outline):
    lines = [
        "# 论文大纲：%s" % outline["title"],
        "",
        "> 项目：%s；决策：%s；实验：%s" % (
            outline["project"].get("id"), outline.get("decisionId"), outline.get("experimentId")),
        "> 来源：运行时重算的交接内容哈希 `%s`（不等于已导出 handoff 文件哈希）" % (
            outline.get("sourceBundleSha256") or ""),
        "> 生成时间：%s；大纲哈希：`%s`" % (outline["generatedAt"], outline["outlineSha256"]),
        "",
    ]
    for section in outline["sections"]:
        lines += ["## " + section["title"], ""]
        lines += ["- " + str(point) for point in section["points"]]
        lines.append("")
    lines += ["## 证据映射", "", "| claim | paper | locator | quote |", "| --- | --- | --- | --- |"]
    for row in outline["evidenceMap"]:
        quote = str(row.get("quote") or "").replace("|", "\\|")[:160]
        lines.append("| %s | %s | %s | %s |" % (
            row.get("claimId"), row.get("paperTitle") or row.get("paperId"),
            json.dumps(row.get("locator") or {}, ensure_ascii=False), quote))
    if not outline["evidenceMap"]:
        lines.append("| - | - | - | 暂无 claim/span |")
    lines += ["", "## 限制", ""]
    lines += ["- " + str(item) for item in outline.get("caveats") or ["未登记限制。"]]
    return "\n".join(lines) + "\n"


def write_outline(store, project_id, outline):
    directory = store.project_dir(project_id) / "reports"
    directory.mkdir(parents=True, exist_ok=True)
    name = "paper-outline-%s" % _ts()
    md_path = directory / (name + ".md")
    json_path = directory / (name + ".json")
    md_path.write_text(_render_markdown(outline), encoding="utf-8", newline="\n")
    json_path.write_text(json.dumps(outline, ensure_ascii=False, indent=1) + "\n",
                         encoding="utf-8", newline="\n")
    return md_path, json_path
