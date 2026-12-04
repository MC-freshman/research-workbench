"""阶段一编排：arXiv 采集 → PDF 解析 → 主张抽取 → 覆盖矩阵 → 空白候选 → 报告。

只写项目目录与项目 SQLite；所有关键主张绑定页码与原文引文。
"""
from __future__ import annotations

import hashlib
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import arxiv
from .contracts import ContractSet
from .coverage import build_coverage, now_iso, synthesize_gaps
from .domain import DomainProfile
from .extract import extract_claims
from .llm import ChatClient
from .pdftext import PdfError, chunk_pages, extract_pages
from .plan import stage1_plan, write_plan
from .store import ProjectStore

ROOT = Path(__file__).resolve().parent.parent


class Stage1Error(Exception):
    pass


def _ts():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def run(project_id, topic, data_dir=None, max_papers=3, model=None, page_limit=10,
        max_chunks=4, use_llm=True, dry_run=False, progress=None):
    progress = progress or (lambda message: None)
    data_dir = Path(data_dir) if data_dir else ROOT / "projects"
    contracts = ContractSet(ROOT / "contracts")
    domain = DomainProfile.load(ROOT / "domain" / "security-agent.json")
    store = ProjectStore(data_dir, contracts)
    project = store.get_project(project_id)

    topic = (topic or "").strip()
    if len(topic) < 3:
        raise Stage1Error("topic is required")

    categories = domain.document.get("arxivCategories")
    query = arxiv.build_query(topic, categories)
    plan = stage1_plan(project_id, topic, query, max_papers, page_limit, max_chunks, use_llm)
    plan_path = write_plan(store, project_id, plan)
    progress("计划已写入：" + plan_path.name)
    if dry_run:
        return {"ok": True, "status": "dry-run", "stage": "stage1", "projectId": project_id,
                "planPath": str(plan_path), "plan": plan}

    client = None
    if use_llm:
        client = ChatClient(model=model)

    progress("检索 arXiv：" + topic)
    search = arxiv.search(topic, max_results=max(1, int(max_papers)),
                          categories=categories)
    entries = search["entries"][:max_papers]
    if not entries:
        raise Stage1Error("arXiv returned no results for: " + topic)

    run_id = "s1-" + uuid.uuid4().hex[:8]
    usage_total = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    extraction = {"extracted": 0, "kept": 0, "droppedByLiteralCheck": 0, "schemaInvalid": 0}

    def add_usage(usage):
        for key in usage_total:
            usage_total[key] += int((usage or {}).get(key) or 0)

    catalog = domain.summary()["catalog"]
    source = store.create_entity(project_id, "source", {
        "kind": "bibliographic",
        "title": "arXiv 检索：" + topic,
        "url": search["url"],
        "retrievedAt": now_iso(),
        "access": "open",
        "trustTier": "preprint",
        "provenance": {"collector": "app.stage1", "query": search["query"],
                       "window": "arXiv relevance top %d" % len(entries)},
        "notes": "arXiv 为预印本源；本轮不满足 CCF-A 输入门槛，报告已标注。",
    })

    papers, claims, spans, warnings = [], [], [], []
    imports = data_dir / project_id / "imports" / "arxiv"
    imports.mkdir(parents=True, exist_ok=True)

    for index, entry in enumerate(entries, 1):
        year = int(entry["published"][:4]) if entry["published"][:4].isdigit() else None
        paper_payload = {
            "sourceId": source["id"],
            "title": entry["title"][:500],
            "authors": entry["authors"][:50],
            "venue": "arXiv",
            "year": year,
            "url": entry["absUrl"],
            "ccfRank": "unknown",
            "ccfCatalogId": catalog["id"],
            "ccfCatalogVersion": catalog["version"],
            "paperType": "unknown",
            "peerReviewed": False,
            "fullTextStatus": "metadata-only",
            "abstract": entry["abstract"][:4000],
            "keywords": entry["categories"][:10],
            "notes": "arXiv:%s；预印本，未同行评审。" % entry["arxivId"],
        }
        paper = store.create_entity(project_id, "paper", paper_payload)
        papers.append(paper)
        progress("[%d/%d] %s" % (index, len(entries), entry["title"][:60]))

        pdf_path = imports / (arxiv.safe_name(entry["arxivId"]) + ".pdf")
        try:
            if not pdf_path.is_file():
                time.sleep(3)
                arxiv.download_pdf(entry["pdfUrl"], pdf_path)
            pdf_sha = _sha256_file(pdf_path)
            pages = extract_pages(pdf_path)
            paper = store.update_entity(project_id, "paper", paper["id"], {
                **paper_payload,
                "fullTextStatus": "parsed",
                "notes": "arXiv:%s；PDF sha256=%s；解析页数=%d" % (entry["arxivId"], pdf_sha[:16], len(pages)),
            })
            papers[-1] = paper
        except (arxiv.ArxivError, PdfError) as exc:
            warnings.append({"arxivId": entry["arxivId"], "stage": "pdf", "error": str(exc)[:300]})
            progress("  PDF 失败，保留仅元数据：" + str(exc)[:120])
            continue

        if not use_llm:
            continue
        pages_text = {page["page"]: page["text"] for page in pages}
        chunks = chunk_pages(pages, page_limit=page_limit)
        for chunk_index, chunk in enumerate(chunks[:max_chunks], 1):
            try:
                extracted, stats = extract_claims(client, entry, chunk, pages_text)
            except Exception as exc:  # noqa: BLE001
                warnings.append({"arxivId": entry["arxivId"], "stage": "extract",
                                 "chunk": chunk_index, "error": repr(exc)[:300]})
                continue
            add_usage(stats.get("usage"))
            extraction["extracted"] += stats["returned"]
            extraction["kept"] += stats["kept"]
            extraction["droppedByLiteralCheck"] += stats.get("droppedByLiteralCheck", 0)
            extraction["schemaInvalid"] += stats.get("droppedInvalid", 0)
            progress("  块 %d/%d：保留 %d 条（丢弃 %d%s）" % (
                chunk_index, min(len(chunks), max_chunks), stats["kept"], stats["dropped"],
                "，抢救 %d" % stats["salvaged"] if stats.get("salvaged") else ""))
            for item in extracted:
                span_id = "spn-" + uuid.uuid4().hex[:8]
                claim_payload = {
                    "paperId": paper["id"],
                    "text": item["text"],
                    "kind": item["kind"],
                    "status": "unverified",
                    "confidence": item["confidence"],
                    "spanIds": [span_id],
                    "notes": "stage1 自动抽取；quote 已逐字回核。",
                }
                claim = store.create_entity(project_id, "claim", claim_payload)
                span = store.create_entity(project_id, "evidence_span", {
                    "id": span_id,
                    "claimId": claim["id"],
                    "locator": {"page": item["page"]},
                    "quote": item["quote"],
                    "sourceSha256": pdf_sha,
                    "verified": True,
                    "verifier": "auto:normalized-substring",
                    "notes": "来自 %s 第 %d 页" % (entry["arxivId"], item["page"]),
                })
                claims.append(claim)
                spans.append(span)
            time.sleep(0.3)
        time.sleep(2)

    coverage = build_coverage(domain.document, papers, claims)
    source_ids = [item.get("id") for item in (domain.document.get("sources") or []) if item.get("id")]
    unvisited = [sid for sid in source_ids if sid != "arxiv"]
    search_meta = {"query": search["query"], "accessedAt": now_iso(),
                   "databases": ["arxiv"], "unvisited": unvisited}
    if use_llm and claims:
        gaps, gap_stats = synthesize_gaps(client, topic, claims, coverage, search_meta)
        add_usage(gap_stats.get("usage"))
        if gap_stats.get("error"):
            warnings.append({"stage": "gap-llm", "error": gap_stats["error"]})
    else:
        from .coverage import _heuristic_gaps
        gaps = _heuristic_gaps(coverage, search_meta)
    gap_records = [store.create_entity(project_id, "gap", gap) for gap in gaps]

    compliance_rate = (round(extraction["kept"] / extraction["extracted"], 4)
                       if extraction["extracted"] else None)
    report = _report_markdown(topic, search, project, catalog, papers, claims, coverage,
                              gap_records, extraction, warnings, usage_total, unvisited)
    reports_dir = data_dir / project_id / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    name = "stage1-%s.md" % _ts()
    report_path = reports_dir / name
    report_path.write_text(report, encoding="utf-8", newline="\n")
    summary = {
        "stage": "stage1",
        "runId": run_id,
        "projectId": project_id,
        "topic": topic,
        "model": (client.model if client else None),
        "arxiv": {"query": search["query"], "total": search["total"], "selected": len(entries)},
        "papers": [{"id": p["id"], "title": p["payload"]["title"][:120],
                    "fullTextStatus": p["payload"]["fullTextStatus"]} for p in papers],
        "claims": len(claims),
        "spans": len(spans),
        "gaps": [{"id": g["id"], "statement": g["payload"]["statement"][:160],
                  "regionType": g["payload"]["regionType"], "priority": g["payload"]["priority"]}
                 for g in gap_records],
        "coverage": {"covered": sum(1 for r in coverage if r["status"] == "covered"),
                     "partial": sum(1 for r in coverage if r["status"] == "partially-covered"),
                     "uncovered": sum(1 for r in coverage if r["status"] == "uncovered")},
        "extraction": {**extraction, "complianceRate": compliance_rate},
        "warnings": warnings,
        "usage": usage_total,
        "planPath": str(plan_path),
        "reportPath": str(report_path),
        "caveats": ["数据源仅 arXiv 预印本，不满足 CCF-A 输入门槛",
                    "CCF 目录为种子子集（catalog-incomplete）",
                    "主张由 LLM 抽取，quote 已回核，但未做跨论文事实核验",
                    "覆盖为术语提及级，不是系统性覆盖证明"],
    }
    (reports_dir / name.replace(".md", ".json")).write_text(
        json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    return summary


def _extraction_section(extraction):
    extracted = int(extraction.get("extracted") or 0)
    kept = int(extraction.get("kept") or 0)
    literal = int(extraction.get("droppedByLiteralCheck") or 0)
    invalid = int(extraction.get("schemaInvalid") or 0)
    lines = ["## 抽取质量", ""]
    if extraction.get("historical"):
        lines.append("- 本报告由历史数据回填；原 run 未记录抽取返回/丢弃分项，无法回填合规率。")
        lines.append("- 如需该指标，请重跑阶段一；回填不伪造历史统计。")
        return lines
    if extracted == 0:
        lines.append("- 本轮没有可统计的抽取结果（未启用模型或无可用正文）。")
        return lines
    rate = kept / extracted if extracted else 0.0
    lines.append("- 抽取返回 %d 条，保留 %d 条；引文回核失败 %d 条，结构无效或被去重 %d 条。" % (
        extracted, kept, literal, invalid))
    lines.append("- 合规率 %.0f%%（保留 / 返回）；计数校验 %d = %d + %d + %d。" % (
        rate * 100, extracted, kept, literal, invalid))
    lines.append("- 合规率只表示“模型主张能通过引文逐字回核”的比例，不代表事实正确率。")
    return lines


def _report_markdown(topic, search, project, catalog, papers, claims, coverage, gaps, extraction,
                     warnings, usage, unvisited):
    lines = [
        "# 阶段一报告：%s" % topic,
        "",
        "> 项目：%s（%s）" % (project.get("name"), project.get("id")),
        "> 数据源：arXiv（预印本）；CCF 目录：%s（%s，%s）" % (
            catalog["id"], catalog["version"], catalog["completeness"]),
        "> 本报告不满足 CCF-A 输入门槛：arXiv 为预印本，未同行评审，也未做跨库复核。",
        "",
        "## 检索边界",
        "",
        "- 检索式：`%s`" % search["query"],
        "- 命中总数：%s；本轮选取：%d" % (search["total"], len(papers)),
        "- 未访问来源：%s" % ("、".join(unvisited) or "（无）"),
        "",
        "## 论文",
        "",
        "| 契约 id | 标题 | 年份 | 全文状态 |",
        "| --- | --- | --- | --- |",
    ]
    for paper in papers:
        payload = paper["payload"]
        lines.append("| %s | %s | %s | %s |" % (
            paper["id"], payload["title"].replace("|", "/")[:100],
            payload.get("year") or "", payload.get("fullTextStatus")))
    lines += [""]
    lines += _extraction_section(extraction)
    lines += ["", "## 覆盖矩阵（术语提及级）", "",
              "| 术语 | 状态 | 论文数 | 主张数 |", "| --- | --- | --- | --- |"]
    for row in coverage:
        if row["status"] == "uncovered" and row["claimCount"] == 0 and not row["papers"]:
            continue
        lines.append("| %s | %s | %d | %d |" % (
            row["term"], row["status"], len(row["papers"]), row["claimCount"]))
    lines += ["", "## 空白候选", ""]
    if not gaps:
        lines.append("本轮未生成空白候选（证据不足）。")
    for gap in gaps:
        payload = gap["payload"]
        lines.append("### %s · %s（priority %.1f）" % (gap["id"], payload["statement"][:80], payload["priority"]))
        lines.append("")
        lines.append("- 类型：%s；置信度：%.2f" % (payload["regionType"], payload["confidence"]))
        lines.append("- 证据：%s" % payload["notes"][:300])
        lines.append("")
    lines += ["## 限制与未做", "",
              "- 仅 arXiv 预印本，未满足 CCF-A 正式长文门槛。",
              "- 未做最近邻查重与对抗反证（属阶段二）。",
              "- 主张由 LLM 抽取，引文已逐字回核；但未做跨论文事实核验。",
              "- token 用量：%s。" % json.dumps(usage, ensure_ascii=False)]
    if warnings:
        lines += ["", "## 警告", ""] + ["- %s" % json.dumps(item, ensure_ascii=False) for item in warnings]
    lines.append("")
    return "\n".join(lines)
