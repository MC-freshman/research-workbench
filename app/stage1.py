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
from . import checkpoint
from . import coverage_matrix as coverage_matrix_mod
from . import gap_gate
from . import protocol as protocol_mod
from .bridge import BridgeBudgetExceeded, BridgeClient, BridgePending
from .contracts import ContractSet
from .coverage import build_coverage, now_iso, synthesize_gaps
from .limitations import aggregate_limitations
from .domain import DomainProfile
from .extract import extract_claims
from .llm import ChatClient, normalize_mode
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
        max_chunks=4, use_llm=True, dry_run=False, run_id=None, resume=False,
        llm_mode="api", max_tasks=64, progress=None, c1_searcher=None):
    llm_mode = normalize_mode(llm_mode)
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

    resumed = False
    checkpoint_doc = None
    if resume:
        checkpoint_doc = (checkpoint.load(store, project_id, run_id, "stage1")
                          if run_id else checkpoint.latest_incomplete(store, project_id, "stage1"))
        if checkpoint_doc is None:
            raise Stage1Error("no incomplete stage1 run to resume")
        if checkpoint_doc.get("topic") != topic:
            raise Stage1Error("resume topic does not match checkpoint topic")
        run_id = checkpoint_doc["runId"]
        resumed = True
        progress("续跑检查点：" + run_id)
    else:
        run_id = run_id or checkpoint.new_run_id("stage1")

    client = None
    def client_or_create():
        nonlocal client
        if client is None:
            client = ChatClient(model=model)
        return client

    bridged_sites = ("extract_claims", "synthesize_gaps")

    def client_for(call_site):
        if llm_mode == "bridge":
            if call_site not in bridged_sites:
                raise Stage1Error("bridge mode: call site %s is not bridged" % call_site)
            return BridgeClient(data_dir, project_id, run_id, call_site,
                                max_tasks=max_tasks)
        return client_or_create()

    if checkpoint_doc and checkpoint_doc.get("search") and checkpoint_doc.get("entries"):
        search = checkpoint_doc["search"]
        entries = checkpoint_doc["entries"]
        progress("复用检查点中的检索结果：%d 条" % len(entries))
    else:
        progress("检索 arXiv：" + topic)
        search = arxiv.search(topic, max_results=max(1, int(max_papers)),
                              categories=categories)
        entries = search["entries"][:max_papers]
        if not entries:
            raise Stage1Error("arXiv returned no results for: " + topic)

    usage_total = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    extraction = {"extracted": 0, "kept": 0, "droppedByLiteralCheck": 0, "schemaInvalid": 0}
    warnings = []
    if checkpoint_doc:
        usage_total.update(checkpoint_doc.get("usage") or {})
        extraction.update(checkpoint_doc.get("extraction") or {})
        warnings = list(checkpoint_doc.get("warnings") or [])

    def add_usage(usage):
        for key in usage_total:
            usage_total[key] += int((usage or {}).get(key) or 0)

    catalog = domain.summary()["catalog"]
    if not checkpoint_doc:
        checkpoint_doc = {
            "stage": "stage1", "runId": run_id, "projectId": project_id, "topic": topic,
            "createdAt": now_iso(), "complete": False, "search": search, "entries": entries,
            "papers": {}, "gapIds": [], "usage": usage_total, "extraction": extraction,
            "warnings": warnings,
        }
    source = None
    if checkpoint_doc.get("sourceId"):
        try:
            source = store.get_entity(project_id, "source", checkpoint_doc["sourceId"])
        except Exception:  # noqa: BLE001 - 检查点中的 source 被删则重建
            source = None
    if source is None:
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
        checkpoint_doc["sourceId"] = source["id"]
    checkpoint_doc["usage"] = usage_total
    checkpoint_doc["extraction"] = extraction
    checkpoint_doc["warnings"] = warnings
    checkpoint.save(store, project_id, checkpoint_doc)

    papers, claims, spans = [], [], []
    imports = data_dir / project_id / "imports" / "arxiv"
    imports.mkdir(parents=True, exist_ok=True)

    def persist():
        checkpoint_doc["papers"] = checkpoint_doc.get("papers") or {}
        checkpoint_doc["usage"] = usage_total
        checkpoint_doc["extraction"] = extraction
        checkpoint_doc["warnings"] = warnings
        checkpoint.save(store, project_id, checkpoint_doc)

    for index, entry in enumerate(entries, 1):
        arxiv_id = entry["arxivId"]
        record = (checkpoint_doc.get("papers") or {}).get(arxiv_id)
        if record and record.get("status") == "done":
            try:
                paper = store.get_entity(project_id, "paper", record["paperId"])
            except Exception:  # noqa: BLE001 - 检查点引用的实体被删则重做
                record = None
                paper = None
            if record:
                papers.append(paper)
                for claim_id in record.get("claimIds") or []:
                    try:
                        claim = store.get_entity(project_id, "claim", claim_id)
                    except Exception:  # noqa: BLE001
                        continue
                    claims.append(claim)
                    for span_id in (claim.get("payload") or {}).get("spanIds") or []:
                        try:
                            spans.append(store.get_entity(project_id, "evidence_span", span_id))
                        except Exception:  # noqa: BLE001
                            pass
                progress("[%d/%d] %s（检查点已完成，跳过）" % (
                    index, len(entries), entry["title"][:60]))
                continue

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
            "notes": "arXiv:%s；预印本，未同行评审。" % arxiv_id,
        }
        paper = None
        if record and record.get("paperId"):
            try:
                paper = store.get_entity(project_id, "paper", record["paperId"])
            except Exception:  # noqa: BLE001
                paper = None
        if paper is None:
            paper = store.create_entity(project_id, "paper", paper_payload)
            record = {"paperId": paper["id"], "status": "running", "claimIds": []}
            checkpoint_doc.setdefault("papers", {})[arxiv_id] = record
            persist()
        papers.append(paper)
        progress("[%d/%d] %s" % (index, len(entries), entry["title"][:60]))

        pdf_path = imports / (arxiv.safe_name(arxiv_id) + ".pdf")
        try:
            if not pdf_path.is_file():
                time.sleep(3)
                arxiv.download_pdf(entry["pdfUrl"], pdf_path)
            pdf_sha = _sha256_file(pdf_path)
            pages = extract_pages(pdf_path)
            paper = store.update_entity(project_id, "paper", paper["id"], {
                **paper_payload,
                "fullTextStatus": "parsed",
                "notes": "arXiv:%s；PDF sha256=%s；解析页数=%d" % (arxiv_id, pdf_sha[:16], len(pages)),
            })
            papers[-1] = paper
        except (arxiv.ArxivError, PdfError) as exc:
            warnings.append({"arxivId": arxiv_id, "stage": "pdf", "error": str(exc)[:300]})
            progress("  PDF 失败，保留仅元数据：" + str(exc)[:120])
            record["status"] = "done"
            persist()
            continue

        if not use_llm:
            record["status"] = "done"
            persist()
            continue
        pages_text = {page["page"]: page["text"] for page in pages}
        chunks = chunk_pages(pages, page_limit=page_limit)
        pending = []
        paper_extraction_base = dict(extraction)
        paper_usage_base = dict(usage_total)
        for chunk_index, chunk in enumerate(chunks[:max_chunks], 1):
            try:
                extracted, stats = extract_claims(client_for("extract_claims"),
                                                  entry, chunk, pages_text)
            except (BridgePending, BridgeBudgetExceeded):
                extraction.clear()
                extraction.update(paper_extraction_base)
                usage_total.clear()
                usage_total.update(paper_usage_base)
                persist()
                raise
            except Exception as exc:  # noqa: BLE001
                warnings.append({"arxivId": arxiv_id, "stage": "extract",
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
            pending.extend((item, pdf_sha) for item in extracted)
            time.sleep(0.3)
        # 整篇抽取完成后再落库，避免中断留下半篇重复主张
        for item, sha in pending:
            span_id = "spn-" + uuid.uuid4().hex[:8]
            claim = store.create_entity(project_id, "claim", {
                "paperId": paper["id"],
                "text": item["text"],
                "kind": item["kind"],
                "status": "unverified",
                "confidence": item["confidence"],
                "spanIds": [span_id],
                "notes": "stage1 自动抽取；quote 已逐字回核。",
            })
            span = store.create_entity(project_id, "evidence_span", {
                "id": span_id,
                "claimId": claim["id"],
                "locator": {"page": item["page"]},
                "quote": item["quote"],
                "sourceSha256": sha,
                "verified": True,
                "verifier": "auto:normalized-substring",
                "notes": "来自 %s 第 %d 页" % (arxiv_id, item["page"]),
            })
            claims.append(claim)
            spans.append(span)
            record.setdefault("claimIds", []).append(claim["id"])
        record["status"] = "done"
        persist()
        time.sleep(2)

    coverage = build_coverage(domain.document, papers, claims)
    source_ids = [item.get("id") for item in (domain.document.get("sources") or []) if item.get("id")]
    unvisited = [sid for sid in source_ids if sid != "arxiv"]
    search_meta = {"query": search["query"], "accessedAt": now_iso(),
                   "databases": ["arxiv"], "unvisited": unvisited}
    gap_records = []
    for gap_id in checkpoint_doc.get("gapIds") or []:
        try:
            gap_records.append(store.get_entity(project_id, "gap", gap_id))
        except Exception:  # noqa: BLE001
            gap_records = []
            break
    if not gap_records:
        dimensions = domain.document.get("evaluationDimensions") or []
        if use_llm and claims:
            gaps, gap_stats = synthesize_gaps(client_for("synthesize_gaps"),
                                              topic, claims, coverage, search_meta,
                                              dimensions=dimensions)
            add_usage(gap_stats.get("usage"))
            if gap_stats.get("error"):
                warnings.append({"stage": "gap-llm", "error": gap_stats["error"]})
        else:
            from .coverage import _heuristic_gaps
            gaps = _heuristic_gaps(coverage, search_meta, dimensions)
        gap_records = [store.create_entity(project_id, "gap", gap) for gap in gaps]
        checkpoint_doc["gapIds"] = [gap["id"] for gap in gap_records]
        persist()

    c1 = _c1_evidence_pipeline(project_id, data_dir, domain, store, topic, papers, claims,
                               gap_records, warnings, progress, searcher=c1_searcher)
    refreshed = []
    for gap_id in checkpoint_doc.get("gapIds") or []:
        try:
            refreshed.append(store.get_entity(project_id, "gap", gap_id))
        except Exception:  # noqa: BLE001 - 回读失败时沿用内存记录
            current = next((item for item in gap_records if item["id"] == gap_id), None)
            if current:
                refreshed.append(current)
    if refreshed:
        gap_records = refreshed

    compliance_rate = (round(extraction["kept"] / extraction["extracted"], 4)
                       if extraction["extracted"] else None)
    report = _report_markdown(topic, search, project, catalog, papers, claims, coverage,
                              gap_records, extraction, warnings, usage_total, unvisited,
                              c1=c1)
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
        "resumed": resumed,
        "llmMode": llm_mode,
        "model": (client.model if client else ("harness-agent" if llm_mode == "bridge" else None)),
        "bridgeStore": (str(data_dir / project_id / "runs" / "mcp" / run_id)
                        if llm_mode == "bridge" else None),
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
        "c1": c1,
        "extraction": {**extraction, "complianceRate": compliance_rate},
        "warnings": warnings,
        "usage": usage_total,
        "usageSource": ("agent-reported" if llm_mode == "bridge" else "provider"),
        "sharedLimitations": aggregate_limitations(claims),
        "planPath": str(plan_path),
        "reportPath": str(report_path),
        "caveats": ["数据源仅 arXiv 预印本，不满足 CCF-A 输入门槛",
                    "CCF 目录为种子子集（catalog-incomplete）",
                    "主张由 LLM 抽取，quote 已回核，但未做跨论文事实核验",
                    "覆盖为术语提及级，不是系统性覆盖证明"],
    }
    (reports_dir / name.replace(".md", ".json")).write_text(
        json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    checkpoint_doc["complete"] = True
    checkpoint_doc["reportPath"] = str(report_path)
    persist()
    return summary


def _normalize_title(value):
    text = str(value or "").lower()
    return "".join(ch for ch in text if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")


def _year_outside_window(year, window):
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


def _c1_evidence_pipeline(project_id, data_dir, domain, store, topic, papers, claims,
                          gap_records, warnings, progress, searcher=None):
    """在阶段一主链生成检索协议、筛查日志、覆盖矩阵，并评估 gap 的 G0–G5。

    只做确定性计算，不新增模型调用；检索按维度归档，同一检索式只执行一次。
    门槛未过时 gap 停在 candidate，并把 gate 结果写回，报告如实列出缺项。
    """
    dimensions = [row for row in (domain.document.get("evaluationDimensions") or [])
                  if isinstance(row, dict) and row.get("id")]
    if len(dimensions) < 3:
        warnings.append({"stage": "c1", "error": "领域包评价维度不足 3 个，跳过 C1 协议与覆盖矩阵"})
        return None
    budgets = domain.document.get("budgets") or {}
    try:
        max_queries = int(budgets.get("maxQueriesPerSource") or 5)
        max_results = int(budgets.get("maxResultsPerQuery") or 10)
    except (TypeError, ValueError):
        max_queries, max_results = 5, 10
    dimension_ids = {row["id"] for row in dimensions}
    chosen = dimensions[:max(1, max_queries)]
    queries = [{"id": "q%d" % (index + 1), "text": topic, "dimension": row["id"],
                "origin": "stage1"} for index, row in enumerate(chosen)]
    protocol_id = "sp-%s" % _ts().replace("-", "")
    try:
        protocol_doc = protocol_mod.build_protocol(project_id, domain, topic, queries,
                                                   protocol_id=protocol_id)
    except protocol_mod.ProtocolError as exc:
        warnings.append({"stage": "c1", "error": "检索协议生成失败：%s" % exc.message})
        return None
    per_source = max(3, min(10, max_results))
    cache = {}
    base_searcher = searcher or protocol_mod._default_searcher

    def cached_searcher(text, size, include_code):
        if text not in cache:
            cache[text] = base_searcher(text, size, include_code)
        return cache[text]

    try:
        protocol_doc, records = protocol_mod.execute_search(
            protocol_doc, searcher=cached_searcher, per_source=per_source)
    except Exception as exc:  # noqa: BLE001 - 检索失败时保留协议三态，不伪造结果
        warnings.append({"stage": "c1", "error": "多库检索失败：%r" % (exc,)})
        records = []
    try:
        protocol_path = protocol_mod.write_protocol(data_dir, protocol_doc)
    except protocol_mod.ProtocolError as exc:
        warnings.append({"stage": "c1", "error": "检索协议落盘失败：%s" % exc.message})
        return None

    counts = protocol_mod.search_counts(records)
    paper_titles = {}
    for paper in papers:
        payload = paper.get("payload") or {}
        title = _normalize_title(payload.get("title"))
        if title:
            paper_titles[title] = paper["id"]
    included = {paper_titles.get(_normalize_title(row.get("title")))
                for row in records if _normalize_title(row.get("title")) in paper_titles}
    included_count = min(len(included), counts["deduped"])
    counts = {"identified": counts["identified"], "deduped": counts["deduped"],
              "screened": counts["deduped"], "eligible": included_count,
              "included": included_count}
    try:
        screening = protocol_mod.build_screening_log(protocol_id, counts)
        screening_path = protocol_mod.write_screening_log(data_dir, project_id, screening)
    except protocol_mod.ProtocolError as exc:
        warnings.append({"stage": "c1", "error": "筛查日志落盘失败：%s" % exc.message})
        return None

    works = []
    for paper in papers:
        payload = paper.get("payload") or {}
        works.append({"workId": paper["id"], "title": payload.get("title") or "",
                      "source": "arxiv", "year": payload.get("year")})
    matrix = None
    matrix_path = None
    try:
        matrix = coverage_matrix_mod.build_coverage_matrix(
            protocol_doc, domain, works, [], records=records)
        matrix_path = coverage_matrix_mod.write_coverage_matrix(data_dir, project_id, matrix)
    except coverage_matrix_mod.CoverageMatrixError as exc:
        warnings.append({"stage": "c1", "error": "覆盖矩阵生成失败：%s" % exc.message})

    claim_ids = {claim["id"] for claim in claims}
    window = ((protocol_doc.get("scope") or {}).get("timeWindow") or {})
    gate_rows = []
    for gap in gap_records:
        payload = dict(gap.get("payload") or {})
        dimension = payload.get("dimension")
        dimension_known = dimension in dimension_ids
        if not dimension_known:
            dimension = "unknown"
            payload["dimension"] = dimension
        payload["protocolId"] = protocol_doc["protocolId"]
        payload["protocolSha256"] = protocol_mod.protocol_sha256(protocol_doc)
        payload["screeningLogId"] = screening["protocolId"]
        payload["screeningLogSha256"] = protocol_mod.screening_sha256(screening)
        boundary = dict(payload.get("searchBoundary") or {})
        rows = {row["workId"]: row for row in (matrix or {}).get("rows") or []}
        justified = []
        for work_id in payload.get("representativeWorkIds") or []:
            row = rows.get(work_id)
            year = row.get("year") if row else None
            if row is None or year is None or _year_outside_window(year, window):
                justified.append(work_id)
        if justified:
            boundary["justifiedOutOfWindowIds"] = justified
        payload["searchBoundary"] = boundary
        summary = ((matrix or {}).get("summary") or {}).get(dimension) or {}
        if matrix is not None and summary.get("uncovered") is True:
            payload["counterexampleSearch"] = {
                "executed": True,
                "queryIds": [row["id"] for row in protocol_doc["queries"]
                             if row["dimension"] == dimension],
                "sourcesOk": [row["id"] for row in protocol_doc["sources"]
                              if row["status"] == "ok"],
                "foundCount": 0,
            }
        try:
            updated = gap_gate.screen_gap(payload, protocol_doc, screening, matrix,
                                          claim_ids=claim_ids)
        except gap_gate.GapGateError as exc:
            report = gap_gate.gate_report(payload, protocol_doc, screening, matrix,
                                          claim_ids=claim_ids)
            gate = {key: report[key]["passed"] for key in gap_gate.GATE_KEYS}
            gate["checkedAt"] = gap_gate.utc_now()
            payload["gate"] = gate
            payload["status"] = "candidate"
            store.update_entity(project_id, "gap", gap["id"], payload)
            failed = [key for key in gap_gate.GATE_KEYS if not gate[key]]
            gate_rows.append({"gapId": gap["id"], "gated": True, "status": "candidate",
                              "dimension": dimension, "dimensionKnown": dimension_known,
                              "failed": failed, "message": exc.message})
        else:
            store.update_entity(project_id, "gap", gap["id"], updated)
            gate_rows.append({"gapId": gap["id"], "gated": True,
                              "status": updated.get("status"), "dimension": dimension,
                              "dimensionKnown": dimension_known, "failed": []})

    progress("C1 证据：协议 %s；矩阵 %s；gap 门槛 %d 条" % (
        protocol_doc["protocolId"],
        "%d 维/%d 行" % (len(matrix.get("dimensions") or []), len(matrix.get("rows") or []))
        if matrix else "未生成",
        len(gate_rows)))
    return {
        "protocolId": protocol_doc["protocolId"],
        "protocolSha256": protocol_mod.protocol_sha256(protocol_doc),
        "protocolPath": str(protocol_path),
        "screeningLogPath": str(screening_path),
        "screeningLogSha256": protocol_mod.screening_sha256(screening),
        "counts": counts,
        "queries": [{"id": row["id"], "dimension": row["dimension"]}
                    for row in protocol_doc["queries"]],
        "sources": [{"id": row.get("id"), "status": row.get("status"),
                     "retrieved": row.get("retrieved"), "error": row.get("error"),
                     "reason": row.get("reason")}
                    for row in protocol_doc.get("sources") or []],
        "matrixPath": str(matrix_path) if matrix_path else None,
        "matrixRows": len((matrix or {}).get("rows") or []),
        "matrixSummary": (matrix or {}).get("summary") or {},
        "gates": gate_rows,
    }


def _c1_section(c1):
    lines = ["## C1 空白证据（检索协议 / 筛查 / 覆盖矩阵 / G0–G5）", ""]
    if not c1:
        lines.append("本轮未生成 C1 证据（原因见警告）。")
        lines.append("")
        return lines
    lines += [
        "- 检索协议：`%s`（sha256 %s…）" % (c1["protocolId"], c1["protocolSha256"][:16]),
        "- 筛查日志：identified %d / deduped %d / screened %d / eligible %d / included %d" % (
            c1["counts"]["identified"], c1["counts"]["deduped"], c1["counts"]["screened"],
            c1["counts"]["eligible"], c1["counts"]["included"]),
        "- 口径：同一检索式按 %d 个评价维度归档，实际检索只执行一次；"
        "未做逐条人工纳排，eligible 只计已纳入覆盖矩阵的工作。" % len(c1["queries"]),
        "",
        "| 来源 | 状态 | 返回 | 说明 |",
        "| --- | --- | --- | --- |",
    ]
    for row in c1["sources"]:
        lines.append("| %s | %s | %s | %s |" % (
            row.get("id"), row.get("status"), row.get("retrieved") or 0,
            (row.get("error") or row.get("reason") or "")[:100]))
    lines += ["", "| 维度 | 结论 | 支持 | 反对 | 未测 | 检索覆盖 |",
              "| --- | --- | --- | --- | --- | --- |"]
    labels = {"support": "支持", "oppose": "反对", "weak": "弱", "untested": "未测",
              "not-applicable": "不适用", "conflict": "证据冲突"}
    for dimension_id, summary in (c1.get("matrixSummary") or {}).items():
        uncovered = summary.get("uncovered")
        coverage = ("未检出" if uncovered is True
                    else "有命中" if uncovered is False else "未知")
        lines.append("| %s | %s | %d | %d | %d | %s |" % (
            dimension_id, labels.get(summary.get("verdict"), summary.get("verdict")),
            summary.get("support", 0), summary.get("oppose", 0),
            summary.get("untested", 0), coverage))
    lines += ["", "| gap | 维度 | 结论 | 未过关卡 |", "| --- | --- | --- | --- |"]
    for row in c1["gates"]:
        if not row.get("gated"):
            lines.append("| %s | %s | 未进入门槛 | %s |" % (
                row["gapId"], row.get("dimension") or "-", row.get("reason") or ""))
            continue
        if row.get("dimensionKnown") is False:
            conclusion = "candidate（维度不明，证据不足）"
        elif row.get("failed"):
            conclusion = "candidate（门槛未过）"
        else:
            conclusion = "%s（门槛通过，未 approved）" % row.get("status")
        lines.append("| %s | %s | %s | %s |" % (
            row["gapId"], row.get("dimension") or "-", conclusion,
            "、".join(row.get("failed") or []) or "无"))
    lines += ["", "> C1 只证明“在本次协议范围内未检出”，不证明世界上不存在；"
                  "未过门槛或维度不明的 gap 均停在 candidate，不得写成 uncovered，"
                  "也不得据此继续写作。", ""]
    return lines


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


def _shared_limitations_section(claims):
    shared = aggregate_limitations(claims)
    lines = ["## 共享局限（规则聚合）", "",
             "> 同一局限被至少 3 篇论文提出时视为领域级问题；按文本相似度聚类，可复算。", ""]
    if not shared:
        lines.append("本轮没有达到 3 次共享的局限。")
        lines.append("")
        return lines
    lines += ["| 局限 | 出现次数 | 论文数 | 主张编号 |", "| --- | --- | --- | --- |"]
    for row in shared:
        lines.append("| %s | %d | %d | %s |" % (
            row["text"].replace("|", "/")[:120], row["count"], row["paperCount"],
            "、".join(row["claimIds"])))
    lines.append("")
    return lines


def _report_markdown(topic, search, project, catalog, papers, claims, coverage, gaps, extraction,
                     warnings, usage, unvisited, c1=None):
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
    lines += [""] + _shared_limitations_section(claims)
    lines += ["", "## 覆盖矩阵（术语提及级）", "",
              "| 术语 | 状态 | 论文数 | 主张数 |", "| --- | --- | --- | --- |"]
    for row in coverage:
        if row["status"] == "uncovered" and row["claimCount"] == 0 and not row["papers"]:
            continue
        lines.append("| %s | %s | %d | %d |" % (
            row["term"], row["status"], len(row["papers"]), row["claimCount"]))
    lines += [""] + _c1_section(c1)
    lines += ["## 空白候选", ""]
    if not gaps:
        lines.append("本轮未生成空白候选（证据不足）。")
    for gap in gaps:
        payload = gap["payload"]
        lines.append("### %s · %s（priority %.1f）" % (gap["id"], payload["statement"][:80], payload["priority"]))
        lines.append("")
        gate = payload.get("gate") or {}
        gate_passed = (payload.get("status") == "screened"
                       and all(gate.get(key) for key in ("g0", "g1", "g2", "g3", "g4", "g5")))
        region = payload["regionType"]
        if not gate_passed and region == "uncovered":
            region = "candidate（证据不足，未认定为 uncovered）"
        lines.append("- 类型：%s；维度：%s；置信度：%.2f" % (
            region, payload.get("dimension") or "unknown", payload["confidence"]))
        lines.append("- 门槛：%s" % (
            "通过（%s）" % payload.get("status") if gate_passed
            else "未过：%s" % ("、".join(key for key in ("g0", "g1", "g2", "g3", "g4", "g5")
                                        if not gate.get(key)) or "未评估")))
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
