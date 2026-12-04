"""论文写作交接：把已确认继续的候选整理成带哈希的证据包（target=paper-author）。

只做打包与校验，不生成论文正文，也不调用外部工作流。
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .metrics_v1 import MetricsError, verify_file

SCHEMA = "research-paper-handoff/v1"


class HandoffError(Exception):
    pass


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]


def _canonical(payload):
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _pick_decision(store, project_id, decision_id):
    if decision_id:
        decision = store.get_entity(project_id, "decision", decision_id)
        if decision["payload"].get("verdict") != "proceed":
            raise HandoffError("决策 %s 为 %s，未确认继续，不生成论文交接包" % (
                decision["id"], decision["payload"].get("verdict")))
        return decision
    decisions = store.list_entities(project_id, "decision", 500, 0)
    proceed = [row for row in decisions if row["payload"].get("verdict") == "proceed"]
    if not proceed:
        latest = decisions[0] if decisions else None
        hint = ("最近决策 %s=%s" % (latest["id"], latest["payload"].get("verdict"))) if latest else "没有决策"
        raise HandoffError("没有 verdict=proceed 的决策（%s），先完成实验并确认继续" % hint)
    proceed.sort(key=lambda row: row["createdAt"], reverse=True)
    return proceed[0]


def build_handoff(store, project_id, decision_id=None):
    meta = store.get_project(project_id)
    decision = _pick_decision(store, project_id, decision_id)
    decision_payload = decision["payload"]
    candidate = store.get_entity(project_id, "candidate", decision_payload["candidateId"])
    gap = store.get_entity(project_id, "gap", candidate["payload"]["gapId"])

    experiment_id = decision_payload.get("experimentId")
    if not experiment_id:
        raise HandoffError("决策 %s 未绑定实验，不能判定实验已执行" % decision["id"])
    experiment = store.get_entity(project_id, "experiment", experiment_id)
    state = (experiment["payload"].get("result") or {}).get("state")
    if state == "not-run":
        raise HandoffError("实验 %s 未执行（not-run），不能交接论文写作" % experiment["id"])

    papers = {row["id"]: row for row in store.list_entities(project_id, "paper", 500, 0)}
    claims = store.list_entities(project_id, "claim", 500, 0)
    spans = store.list_entities(project_id, "evidence_span", 500, 0)
    spans_by_claim = {}
    for span in spans:
        spans_by_claim.setdefault(span["payload"].get("claimId"), []).append(span)

    papers_out = []
    for paper in papers.values():
        payload = paper["payload"]
        papers_out.append({
            "id": paper["id"],
            "title": payload.get("title"),
            "authors": payload.get("authors") or [],
            "venue": payload.get("venue"),
            "year": payload.get("year"),
            "doi": payload.get("doi"),
            "url": payload.get("url"),
            "ccfRank": payload.get("ccfRank"),
            "paperType": payload.get("paperType"),
            "peerReviewed": payload.get("peerReviewed"),
            "fullTextStatus": payload.get("fullTextStatus"),
            "retracted": payload.get("retracted", False),
            "sha256": paper["sha256"],
        })

    claims_out, claims_without_span = [], []
    for claim in claims:
        payload = claim["payload"]
        linked = spans_by_claim.get(claim["id"], [])
        if not linked:
            claims_without_span.append(claim["id"])
        paper = papers.get(payload.get("paperId"))
        claims_out.append({
            "id": claim["id"],
            "text": payload.get("text"),
            "kind": payload.get("kind"),
            "status": payload.get("status"),
            "confidence": payload.get("confidence"),
            "paperId": payload.get("paperId"),
            "paperTitle": (paper["payload"].get("title") if paper else None),
            "spans": [{
                "id": span["id"],
                "locator": span["payload"].get("locator"),
                "quote": span["payload"].get("quote"),
                "sourceSha256": span["payload"].get("sourceSha256"),
                "verified": bool(span["payload"].get("verified")),
                "verifier": span["payload"].get("verifier"),
            } for span in linked],
        })

    ccf = decision_payload.get("ccfAssessment") or {}
    sources_out = []
    for source in store.list_entities(project_id, "source", 500, 0):
        payload = source["payload"]
        sources_out.append({
            "id": source["id"],
            "kind": payload.get("kind"),
            "title": payload.get("title"),
            "url": payload.get("url"),
            "doi": payload.get("doi"),
            "publisher": payload.get("publisher"),
            "year": payload.get("year"),
            "retrievedAt": payload.get("retrievedAt"),
            "access": payload.get("access"),
            "trustTier": payload.get("trustTier"),
            "provenance": payload.get("provenance"),
            "notes": payload.get("notes"),
            "sha256": source["sha256"],
        })
    caveats = [
        "CCF 评估为 provisional，不得据此宣称达到 CCF-A/B",
        "主张均需逐条复核；LLM 抽取的主张只做了引文逐字回核，未做跨论文事实核验",
        "实验结果来自 local-restricted-process(not-a-security-boundary)，不是安全沙箱",
    ]
    if not claims_out:
        caveats.append("证据包没有 paper/claim，论文引用前需补文献证据与逐条引文")
    if any(not row["verified"] for claim in claims_out for row in claim["spans"]):
        caveats.append("存在未标记 verified 的证据片段，写作前需逐条复核")
    if claims_without_span:
        caveats.append("存在未绑定证据片段的主张：%s" % ",".join(claims_without_span[:5]))
    if any(row["fullTextStatus"] != "parsed" for row in papers_out):
        caveats.append("存在仅元数据论文，引用其结论前需补全文")
    gap_payload = gap["payload"]
    c1_established = (gap_payload.get("status") in ("screened", "approved")
                      and bool(gap_payload.get("protocolId"))
                      and bool(gap_payload.get("screeningLogId")))
    experiment_result = experiment["payload"].get("result") or {}
    experiment_design = experiment["payload"].get("design") or {}
    c2_established, c2_reason = False, None
    if experiment_result.get("metricsPath") and experiment_result.get("hypothesis") == "supported":
        try:
            metrics_path = Path(str(experiment_result["metricsPath"]))
            if not metrics_path.is_absolute():
                metrics_path = store.project_dir(project_id) / metrics_path
            verify_file(metrics_path, experiment_result.get("metricsSha256"),
                        (experiment_design.get("prereg") or {}).get("designSha256"),
                        experiment_design.get("metricSpecs"))
            c2_established = True
        except MetricsError as exc:
            c2_reason = exc.message
    if not c1_established:
        caveats.append("C1 未成立：gap 未绑定检索协议/筛查日志或未达 screened，"
                       "不能表述为“已证明空白”")
    if not c2_established:
        caveats.append("C2 未成立：缺少可回读的 metrics.json 或假设未达 supported"
                       + ("（%s）" % c2_reason if c2_reason else "")
                       + "，测量证据不足以支撑继续写作")

    bundle = {
        "schema": SCHEMA,
        "generatedAt": _now(),
        "target": "paper-author",
        "project": {
            "id": meta["id"], "name": meta.get("name"), "domain": meta.get("domain"),
            "description": meta.get("description"),
        },
        "gap": {"id": gap["id"], **gap["payload"]},
        "candidate": {"id": candidate["id"], **candidate["payload"]},
        "experiment": {"id": experiment["id"], **experiment["payload"]},
        "decision": {"id": decision["id"], **decision_payload},
        "evidence": {"papers": papers_out, "claims": claims_out, "sources": sources_out},
        "reports": store.list_reports(project_id),
        "checks": {
            "allClaimsHaveSpans": not claims_without_span,
            "claimsWithoutSpan": claims_without_span,
            "claims": len(claims_out),
            "papers": len(papers_out),
            "metadataOnlyPapers": sum(1 for row in papers_out if row["fullTextStatus"] != "parsed"),
            "experimentState": state,
            "c1Established": c1_established,
            "c2Established": c2_established,
            "hypothesis": experiment_result.get("hypothesis"),
            "ccfRank": ccf.get("rank"),
            "ccfProvisional": True,
        },
        "caveats": caveats,
    }
    bundle["bundleSha256"] = hashlib.sha256(_canonical({
        key: bundle[key] for key in ("schema", "generatedAt", "project", "gap", "candidate",
                                     "experiment", "decision", "evidence", "reports", "checks")
    }).encode("utf-8")).hexdigest()
    return bundle


def write_handoff(store, project_id, bundle):
    directory = store.project_dir(project_id) / "handoff"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / ("handoff-%s.json" % _ts())
    path.write_text(json.dumps(bundle, ensure_ascii=False, indent=1) + "\n",
                    encoding="utf-8", newline="\n")
    return path
