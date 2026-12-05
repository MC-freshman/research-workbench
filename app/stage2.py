"""阶段二编排：候选 → 多源最近邻 → 差异表 → 对抗反证 → CCF 评估 → 实验计划 → 受限执行 → 决策 → 报告。"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

from . import checkpoint
from . import contribution as contribution_mod
from . import coverage_matrix
from . import graph as graph_mod
from . import metrics_v1
from . import neighbors as neighbor_search
from . import protocol
from . import query_expand
from .adversarial import red_team
from .bridge import BridgeClient
from .candidates import build_candidate
from .ccf import assess_ccf
from .contracts import ContractSet
from .diff import build_diff_table
from .domain import DomainProfile
from .experiment_design import design_experiment
from .llm import ChatClient, normalize_mode
from .plan import stage2_plan, write_plan
from .prereg import PreregError, now_iso, preregister, verify_authorization
from .runner import ISOLATION, PERMISSIONS, run_experiment
from .scoring import score_candidate as score_candidate_fn
from .store import ProjectStore

ROOT = Path(__file__).resolve().parent.parent


class Stage2Error(Exception):
    pass


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


SOURCE_STATUS_CN = {"ok": "可用", "unavailable": "不可用", "skipped": "跳过", "error": "错误"}
RISK_CN = {"high": "高", "medium": "中", "low": "低"}
EXPERIMENT_STATE_CN = {"passed": "通过", "failed": "失败", "negative": "负例成立", "not-run": "未运行"}
VERDICT_CN = {"proceed": "继续写作", "revise": "改题", "augment": "补实验", "stop": "停止"}
COMPARE_LEVEL_CN = {"abstract-only": "仅摘要", "fulltext": "全文", "mixed": "混合"}


def _add_usage(total, usage):
    for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
        total[key] = total.get(key, 0) + int((usage or {}).get(key) or 0)


def _check(contracts, entity_type, payload):
    errors = contracts.validate(entity_type, payload)
    if errors:
        raise Stage2Error("%s payload violates contract: %s" % (entity_type, errors[:3]))


def _search_query_from(candidate):
    notes = (candidate.get("payload") or candidate).get("notes") or ""
    match = re.search(r"searchQuery:\s*(.+)", notes)
    if match:
        return match.group(1).strip()[:200]
    return ((candidate.get("payload") or candidate).get("problemStatement") or "")[:200]


def _normalize_title(value):
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(value or "").lower())


def _paper_digest(paper, claims):
    payload = paper.get("payload") or {}
    lines = ["标题：%s" % (payload.get("title") or ""),
             "年份/来源：%s / %s" % (payload.get("year") or "", payload.get("venue") or "")]
    for kind, label in (("method", "方法主张"), ("result", "结果主张"),
                        ("limitation", "局限"), ("hypothesis", "假设")):
        texts = [str((claim.get("payload") or {}).get("text") or "")
                 for claim in claims if (claim.get("payload") or {}).get("kind") == kind]
        texts = [text for text in texts if text]
        if texts:
            lines.append("%s：%s" % (label, "；".join(texts[:6])))
    abstract = str(payload.get("abstract") or "")
    if abstract and len(lines) < 4:
        lines.append("摘要：%s" % abstract[:400])
    return "\n".join(lines)[:1200]


def _fulltext_digests(store, project_id, neighbors, limit=3):
    """把已解析论文的主张压成全文摘要，最多匹配 limit 条最近邻。"""
    try:
        papers = store.list_entities(project_id, "paper", limit=500)
        claims = store.list_entities(project_id, "claim", limit=500)
    except Exception:  # noqa: BLE001 - 证据库读不到时退回纯摘要比较
        return {}
    by_paper = {}
    for claim in claims:
        by_paper.setdefault((claim.get("payload") or {}).get("paperId"), []).append(claim)
    result = {}
    for neighbor in neighbors:
        if len(result) >= max(0, int(limit)):
            break
        neighbor_id = neighbor.get("neighborId")
        title = _normalize_title(neighbor.get("title"))
        doi = str(neighbor.get("doi") or "").lower()
        url = str(neighbor.get("url") or "")
        for paper in papers:
            payload = paper.get("payload") or {}
            if payload.get("fullTextStatus") != "parsed":
                continue
            same_doi = doi and str(payload.get("doi") or "").lower() == doi
            same_url = url and str(payload.get("url") or "") == url
            paper_title = _normalize_title(payload.get("title"))
            same_title = title and paper_title and (
                title == paper_title or
                (min(len(title), len(paper_title)) > 30 and
                 (title in paper_title or paper_title in title)))
            if not (same_doi or same_url or same_title):
                continue
            digest = _paper_digest(paper, by_paper.get(paper["id"]) or [])
            if digest.strip():
                result[neighbor_id] = digest
            break
    return result


def _candidate_anchors(store, project_id, limit=6):
    """已入库论文作为候选生成的锚点（标题/年份/venue/DOI/关键词）。"""
    rows = []
    try:
        papers = store.list_entities(project_id, "paper", limit=limit)
    except Exception:  # noqa: BLE001 - 读不到论文时退回纯领域包锚定
        return rows
    for paper in papers:
        payload = paper.get("payload") or {}
        title = str(payload.get("title") or "").strip()
        if not title:
            continue
        rows.append({"title": title, "year": payload.get("year"),
                     "venue": payload.get("venue"), "doi": payload.get("doi"),
                     "keywords": payload.get("keywords") or []})
    return rows


def _c1_established(gap):
    payload = (gap or {}).get("payload") if isinstance(gap, dict) else None
    payload = payload or (gap if isinstance(gap, dict) else {}) or {}
    return (payload.get("status") in ("screened", "approved")
            and bool(payload.get("protocolId"))
            and bool(payload.get("screeningLogId")))


def _metrics_rationale(metrics):
    if not isinstance(metrics, dict):
        return ""
    parts = []
    for row in (metrics.get("comparisons") or [])[:3]:
        parts.append("%s/%s=%s（%s %s %s）" % (
            row.get("metric"), row.get("arm"), row.get("observed"),
            row.get("observed"), row.get("operator"), row.get("threshold")))
    return "；".join(parts)


def _decision(candidate, experiment, redteam, ccf, gap=None, metrics=None):
    payload = experiment.get("payload") or experiment
    result = payload.get("result") or {}
    design = payload.get("design") or {}
    prereg = design.get("prereg") if isinstance(design.get("prereg"), dict) else None
    state = result.get("state")
    high = [item for item in (redteam.get("blocking") or []) if item.get("severity") == "high"]
    if high:
        return "stop", "存在高严重度阻断项：%s" % high[0].get("claim", "")
    if prereg:
        if state == "not-run":
            return "augment", "最小实验未执行，先补实验再判断"
        if state == "failed":
            return "stop", "预登记实验执行失败：%s" % (result.get("summary") or "")
        if not result.get("metricsPath") or not result.get("metricsSha256") or not result.get("hypothesis"):
            return "stop", "预登记实验缺少 metrics.json 或假设状态，不能继续写作"
        if result.get("hypothesis") != "supported":
            detail = _metrics_rationale(metrics)
            return "revise", "预登记指标未全部达标（hypothesis=%s）%s" % (
                result.get("hypothesis"), ("：" + detail) if detail else "")
        if gap is None or not _c1_established(gap):
            return "augment", "C2 测量达标但 C1 未成立：gap 尚未通过检索协议门槛（status=%s）" % (
                ((gap or {}).get("payload") or {}).get("status") if isinstance(gap, dict) else "缺失")
        if ccf.get("rank") in ("below-B", "unknown"):
            return "revise", "CCF 适配为 %s，创新增量或实验强度不足" % ccf.get("rank")
        detail = _metrics_rationale(metrics)
        return "proceed", "C1 已 screened 且预登记指标全部达标%s" % (
            ("：" + detail) if detail else "")
    if state == "not-run":
        return "augment", "最小实验未执行，先补实验再判断"
    if state in ("failed", "negative"):
        return "revise", "最小实验%s，需改题或补实验" % ("失败" if state == "failed" else "为阴性")
    return "augment", ("实验未预登记且没有指标契约；退出码 %s 只表示脚本正常退出，"
                       "不构成安全边界或研究结论，需按预登记设计补实验" % (result.get("state") or ""))


def run_stage2(project_id, gap_id=None, candidate_id=None, topic=None, max_neighbors=8,
               authorize=False, experiment_script=None, timeout=120, model=None,
               data_dir=None, dry_run=False, run_id=None, resume=False,
               fulltext_compare_limit=3, search_v2=False, max_queries=2,
               search_per_dim=1, citation_expansion=False, citation_seeds=2,
               llm_mode="api", max_tasks=64, isolation="auto", isolation_consent=False,
               score_candidate=False, evidence_graph=False, progress=None):
    llm_mode = normalize_mode(llm_mode)
    progress = progress or (lambda message: None)
    data_dir = Path(data_dir) if data_dir else ROOT / "projects"
    contracts = ContractSet(ROOT / "contracts")
    domain = DomainProfile.load(ROOT / "domain" / "security-agent.json")
    store = ProjectStore(data_dir, contracts)
    store.get_project(project_id)
    catalog = domain.summary()["catalog"]
    catalog["venues"] = domain.venue_catalog().get("venues", [])
    usage_total = {}
    client = None

    gap = None
    gap_payload = None
    candidate = None
    if gap_id:
        gap = store.get_entity(project_id, "gap", gap_id)
    elif candidate_id:
        candidate = store.get_entity(project_id, "candidate", candidate_id)
        gap = store.get_entity(project_id, "gap", candidate["payload"]["gapId"])
    elif topic:
        gap_payload = {
            "statement": topic[:2000],
            "regionType": "not-detected",
            "confidence": 0.3,
            "searchBoundary": {"queries": [topic], "databases": ["openalex", "arxiv", "github", "semanticscholar"],
                               "accessedAt": _now(), "unvisited": ["nvd"]},
            "scores": {"novelty": 0.4, "feasibility": 0.5, "impact": 0.4, "evidenceStrength": 0.2},
            "priority": 40.0,
            "status": "candidate",
            "notes": "阶段二直接输入主题；未经阶段一覆盖分析。",
        }
    else:
        raise Stage2Error("need --gap, --candidate or --topic")

    plan = stage2_plan(project_id,
                       {"gapId": gap_id, "candidateId": candidate_id, "topic": topic,
                        "maxNeighbors": int(max_neighbors),
                        "searchV2": bool(search_v2), "maxQueries": int(max_queries)},
                       need_candidate=not candidate_id, search_v2=bool(search_v2),
                       max_queries=max_queries,
                       citation_expansion=bool(citation_expansion))
    plan_path = write_plan(store, project_id, plan)
    progress("计划已写入：" + plan_path.name)
    if dry_run:
        return {"ok": True, "status": "dry-run", "stage": "stage2", "projectId": project_id,
                "planPath": str(plan_path), "plan": plan}

    resumed = False
    cp = None
    if resume:
        cp = (checkpoint.load(store, project_id, run_id, "stage2")
              if run_id else checkpoint.latest_incomplete(store, project_id, "stage2"))
        if cp is None:
            raise Stage2Error("no incomplete stage2 run to resume")
        run_id = cp["runId"]
        resumed = True
        progress("续跑检查点：" + run_id)
        if gap is None and cp.get("gapId"):
            try:
                gap = store.get_entity(project_id, "gap", cp["gapId"])
                gap_payload = None
            except Exception:  # noqa: BLE001
                pass
        if candidate is None and cp.get("candidateId"):
            try:
                candidate = store.get_entity(project_id, "candidate", cp["candidateId"])
                if gap is None:
                    gap = store.get_entity(project_id, "gap", candidate["payload"]["gapId"])
            except Exception:  # noqa: BLE001
                candidate = None
    else:
        run_id = run_id or checkpoint.new_run_id("stage2")
        cp = {"stage": "stage2", "runId": run_id, "projectId": project_id,
              "createdAt": _now(), "complete": False, "inputs": {
                  "gapId": gap_id, "candidateId": candidate_id, "topic": topic},
              "usage": usage_total, "warnings": []}

    if gap is None:
        _check(contracts, "gap", gap_payload)
        gap = store.create_entity(project_id, "gap", gap_payload)
    cp["gapId"] = gap["id"]

    def persist():
        cp["usage"] = usage_total
        checkpoint.save(store, project_id, cp)

    persist()

    def client_or_create():
        nonlocal client
        if client is None:
            client = ChatClient(model=model)
        return client

    bridged_sites = ("build_candidate", "build_diff_table", "red_team",
                     "assess_ccf", "design_experiment", "contribution",
                     "query_expand", "neighbors_rerank", "candidate_scoring")

    def client_for(call_site):
        if llm_mode == "bridge":
            if call_site in bridged_sites:
                return BridgeClient(data_dir, project_id, run_id, call_site,
                                    max_tasks=max_tasks)
            raise Stage2Error("bridge mode: call site %s is not bridged" % call_site)
        return client_or_create()

    search_query = cp.get("searchQuery") or ""

    if candidate is not None:
        if not search_query:
            search_query = _search_query_from(candidate)
        progress("复用候选：" + candidate["id"])
    elif candidate_id:
        candidate = store.get_entity(project_id, "candidate", candidate_id)
        search_query = _search_query_from(candidate)
        cp["candidateId"] = candidate["id"]
        cp["searchQuery"] = search_query
        persist()
        progress("复用候选：" + candidate["id"])
    else:
        progress("生成候选…")
        candidate_payload, search_query, usage = build_candidate(
            client_for("build_candidate"), gap, catalog,
            domain_document=domain.document,
            anchors=_candidate_anchors(store, project_id))
        candidate_payload["gapId"] = gap["id"]
        _check(contracts, "candidate", candidate_payload)
        candidate = store.create_entity(project_id, "candidate", candidate_payload)
        _add_usage(usage_total, usage)
        cp["candidateId"] = candidate["id"]
        cp["searchQuery"] = search_query
        persist()

    if cp.get("neighbors"):
        neighbor_result = cp["neighbors"]
        progress("复用检查点中的最近邻结果：%d 条" % len(neighbor_result.get("neighbors") or []))
    elif search_v2:
        progress("贡献分解与概念扩展（小流量：最多 %d 条检索式）…" % int(max_queries))
        contribution, usage = contribution_mod.decompose(
            client_for("contribution"), candidate["payload"])
        _add_usage(usage_total, usage)
        queries, expand_degraded, expand_usage = query_expand.expand(
            client_for("query_expand"), contribution, domain.document,
            per_dim=search_per_dim, max_queries=max_queries)
        _add_usage(usage_total, expand_usage)
        progress("检索式：%s" % "；".join(item["text"] for item in queries))
        neighbor_result = neighbor_search.find_neighbors_v2(
            contribution, max_neighbors=max_neighbors, client=client_for("neighbors_rerank"),
            domain_document=domain.document, max_queries=max_queries,
            per_dim=search_per_dim, queries=queries, expand_degraded=expand_degraded,
            citation_expansion=bool(citation_expansion),
            citation_seeds=citation_seeds)
        _add_usage(usage_total, neighbor_result.get("rerankUsage") or {})
        cp["contribution"] = contribution
        cp["queries"] = neighbor_result["queries"]
        cp["neighbors"] = neighbor_result
        persist()
    else:
        progress("多源最近邻检索：" + search_query)
        neighbor_result = neighbor_search.find_neighbors(search_query, max_neighbors=max_neighbors)
        cp["neighbors"] = neighbor_result
        persist()
    progress("最近邻 %d 条；来源状态：%s" % (
        len(neighbor_result["neighbors"]),
        ", ".join("%s=%s" % (row["source"], row["status"]) for row in neighbor_result["sources"])))

    fulltext = cp.get("fulltext") or {}
    if cp.get("diff"):
        diff = cp["diff"]
    else:
        fulltext = _fulltext_digests(store, project_id, neighbor_result["neighbors"],
                                     limit=fulltext_compare_limit)
        cp["fulltext"] = fulltext
        if fulltext:
            progress("全文比较：%d 条（上限 %d）" % (len(fulltext), int(fulltext_compare_limit)))
        diff, usage = build_diff_table(client_for("build_diff_table"), candidate["payload"],
                                       neighbor_result["neighbors"], fulltext=fulltext,
                                       compare_limit=fulltext_compare_limit)
        _add_usage(usage_total, usage)
        cp["diff"] = diff
        persist()

    candidate_scores = (candidate["payload"] or {}).get("scores") or {}
    if cp.get("scores"):
        candidate_scores = cp["scores"]
    elif score_candidate:
        progress("候选评分（P5，显式开启；默认关闭）…")
        candidate_scores, usage = score_candidate_fn(
            client_for("candidate_scoring"), candidate["payload"], diff=diff)
        _add_usage(usage_total, usage)
        known = {row["id"] for row in store.list_entities(project_id, "claim", 500)}
        known |= {row["id"] for row in store.list_entities(project_id, "paper", 500)}
        known |= {row.get("neighborId") for row in neighbor_result["neighbors"]}
        missing = sorted({ref for row in candidate_scores.values()
                          for ref in (row.get("evidenceRefs") or []) if ref not in known})
        if missing:
            raise Stage2Error("候选评分 evidenceRefs 不存在：%s" % ", ".join(missing))
        payload = dict(candidate["payload"])
        payload["scores"] = candidate_scores
        _check(contracts, "candidate", payload)
        candidate = store.update_entity(project_id, "candidate", candidate["id"], payload)
        cp["scores"] = candidate_scores
        persist()

    if cp.get("redteam"):
        redteam = cp["redteam"]
    else:
        redteam, usage = red_team(client_for("red_team"), candidate["payload"], neighbor_result["neighbors"], diff)
        _add_usage(usage_total, usage)
        cp["redteam"] = redteam
        persist()

    if cp.get("ccf"):
        ccf_result = cp["ccf"]
    else:
        ccf_result, usage = assess_ccf(client_for("assess_ccf"), candidate["payload"], diff, redteam, catalog)
        _add_usage(usage_total, usage)
        cp["ccf"] = ccf_result
        persist()

    if cp.get("design"):
        design = cp["design"]
        design_notes = cp.get("designNotes") or ""
    else:
        design, design_notes, usage = design_experiment(client_for("design_experiment"), candidate["payload"], ccf_result)
        _add_usage(usage_total, usage)
        cp["design"] = design
        cp["designNotes"] = design_notes
        persist()

    if cp.get("experimentId"):
        experiment = store.get_entity(project_id, "experiment", cp["experimentId"])
        experiment_payload = dict(experiment["payload"])
    else:
        sandbox = {"isolation": ISOLATION, "permissions": PERMISSIONS,
                   "authorizedBy": "none", "authorizedAt": _now()}
        experiment_payload = {
            "candidateId": candidate["id"],
            "design": design,
            "sandbox": sandbox,
            "result": {"state": "not-run", "summary": "未授权：默认不执行实验"},
            "notes": design_notes[:2000],
        }
        experiment_payload = preregister(
            experiment_payload, registered_by="user:stage2",
            protocol_id=(gap.get("payload") or {}).get("protocolId"))
        _check(contracts, "experiment", experiment_payload)
        experiment = store.create_entity(project_id, "experiment", experiment_payload)
        store.audit_event(project_id, "experiment.preregister", {
            "experimentId": experiment["id"],
            "registeredAt": experiment_payload["design"]["prereg"]["registeredAt"],
            "designSha256": experiment_payload["design"]["prereg"]["designSha256"]})
        cp["experimentId"] = experiment["id"]
        persist()
    warnings = list(cp.get("warnings") or [])
    run_metrics = None
    if authorize and experiment_script and (experiment_payload.get("result") or {}).get("state") == "not-run":
        try:
            verify_authorization(experiment_payload, now_iso(), authorized_by="user:stage2")
        except PreregError as exc:
            raise Stage2Error("%s: %s" % (exc.code, exc.message)) from exc
        progress("收到授权，运行受限实验…")
        run = run_experiment(data_dir / project_id, experiment_script, True, timeout,
                             design=experiment_payload.get("design"),
                             experiment_id=experiment["id"],
                             design_sha256=(experiment_payload["design"].get("prereg") or {}
                                            ).get("designSha256"),
                             isolation=isolation, consent=isolation_consent)
        experiment_payload["sandbox"] = run["sandbox"]
        experiment_payload["result"] = {
            "state": run["state"],
            "summary": run["summary"],
            "evidence": run["evidence"],
            "logsSha256": run.get("logsSha256"),
        }
        if run.get("isolationTier"):
            experiment_payload["result"]["isolationTier"] = run["isolationTier"]
        if run.get("isolationEvidenceSha256"):
            experiment_payload["result"]["isolationEvidenceSha256"] = \
                run["isolationEvidenceSha256"]
        if run.get("isolationConsent"):
            experiment_payload["result"]["isolationConsent"] = run["isolationConsent"]
        if run.get("hypothesis"):
            experiment_payload["result"]["hypothesis"] = run["hypothesis"]
        if run.get("metricsPath"):
            experiment_payload["result"]["metricsPath"] = str(run["metricsPath"])
            experiment_payload["result"]["metricsSha256"] = run.get("metricsSha256")
        run_metrics = run.get("metrics")
        _check(contracts, "experiment", experiment_payload)
        experiment = store.update_entity(project_id, "experiment", experiment["id"], experiment_payload)
        progress("实验结果：%s" % run["state"])
    elif authorize and not experiment_script:
        warnings.append("已授权但未提供 --experiment-script，实验保持 not-run")
    elif experiment_script and not authorize:
        warnings.append("提供了脚本但未授权，实验保持 not-run")
    cp["warnings"] = warnings
    persist()

    if cp.get("decisionId"):
        decision = store.get_entity(project_id, "decision", cp["decisionId"])
        verdict = decision["payload"]["verdict"]
        rationale = decision["payload"]["rationale"]
    else:
        if run_metrics is None:
            run_metrics = _load_experiment_metrics(data_dir, project_id, experiment_payload)[0]
        verdict, rationale = _decision(candidate, experiment, redteam, ccf_result,
                                       gap=gap, metrics=run_metrics)
        approvals = ([{"by": "user:cli", "at": _now(), "scope": "stage2 experiment authorization"}]
                     if authorize else [])
        decision_payload = {
            "candidateId": candidate["id"],
            "experimentId": experiment["id"],
            "verdict": verdict,
            "rationale": rationale,
            "approvals": approvals,
            "nextActions": [rationale],
            "ccfAssessment": {"rank": ccf_result["rank"], "venues": ccf_result["venues"],
                              "shortfalls": ccf_result["shortfalls"]},
        }
        _check(contracts, "decision", decision_payload)
        decision = store.create_entity(project_id, "decision", decision_payload)
        cp["decisionId"] = decision["id"]
        persist()
    candidate_payload = dict(candidate["payload"])
    candidate_payload["status"] = ("approved" if verdict == "proceed"
                                   else "rejected" if verdict == "stop" else "screened")
    candidate_payload["nearestNeighborIds"] = []
    _check(contracts, "candidate", candidate_payload)
    candidate = store.update_entity(project_id, "candidate", candidate["id"], candidate_payload)

    summary = {
        "stage": "stage2",
        "runId": run_id,
        "projectId": project_id,
        "resumed": resumed,
        "llmMode": llm_mode,
        "model": (client.model if client else ("harness-agent" if llm_mode == "bridge" else None)),
        "bridgeStore": (str(data_dir / project_id / "runs" / "mcp" / run_id)
                        if llm_mode == "bridge" else None),
        "gapId": gap["id"],
        "candidateId": candidate["id"],
        "candidateScores": candidate_scores or None,
        "experimentId": experiment["id"],
        "decisionId": decision["id"],
        "searchQuery": search_query,
        "searchMode": "contribution-v2" if neighbor_result.get("searchV2") else "keyword",
        "rerankStatus": neighbor_result.get("rerankStatus") or "not-run",
        "queries": neighbor_result.get("queries") or [search_query],
        "citationExpansion": neighbor_result.get("citationExpansion")
                              or {"hops": 0, "seedWorkIds": [],
                                  "forwardCount": 0, "backwardCount": 0,
                                  "degraded": False},
        "distances": ({level: sum(1 for row in neighbor_result["neighbors"]
                                  if row.get("distance") == level)
                       for level in ("input", "near", "far", "very-far", "unknown")}
                      if neighbor_result.get("searchV2") else {}),
        "taxonomy": neighbor_result.get("taxonomy") or [],
        "sources": neighbor_result["sources"],
        "neighbors": neighbor_result["neighbors"],
        "fulltextCompared": sorted(fulltext),
        "insufficientNeighbors": neighbor_result["insufficient"],
        "diff": diff,
        "redteam": redteam,
        "ccf": ccf_result,
        "experiment": {"id": experiment["id"], "design": design,
                       "sandbox": experiment["payload"]["sandbox"],
                       "result": experiment["payload"]["result"]},
        "decision": {"id": decision["id"], "verdict": verdict, "rationale": rationale},
        "usage": usage_total,
        "usageSource": ("agent-reported" if llm_mode == "bridge" else "provider"),
        "warnings": warnings,
        "planPath": str(plan_path),
        "caveats": [
            "Semantic Scholar 当前状态见 sources；不可用时不参与结论",
            "NVD 未接入，生产漏洞证据缺失",
            "隔离档位以 experiment.result.isolationTier 为准；本机受限进程不构成安全边界，"
            "退出码 0 不构成安全或研究结论",
            "CCF 目录为 %s，评估为 provisional" % catalog.get("completeness"),
            "阶段二结论不能替代完整论文实验与同行评审",
        ],
    }
    evidence_sections = _c1_c2_sections(data_dir, project_id, gap, experiment)
    if evidence_graph:
        evidence_sections += _graph_section(data_dir, project_id)
    report = _report_markdown(project_id, gap, candidate, neighbor_result, diff, redteam,
                              ccf_result, experiment, decision, warnings, catalog, usage_total,
                              evidence_sections=evidence_sections)
    reports_dir = data_dir / project_id / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    name = "stage2-%s.md" % _ts()
    report_path = reports_dir / name
    report_path.write_text(report, encoding="utf-8", newline="\n")
    summary["reportPath"] = str(report_path)
    (reports_dir / name.replace(".md", ".json")).write_text(
        json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    cp["complete"] = True
    cp["reportPath"] = str(report_path)
    persist()
    return summary


def _diff_section(diff):
    lines = ["## 最近邻差异表", "",
             "| ID | 标题 | 来源 | 年份 | 风险 | 比较层级（compareLevel） | 差异 |",
             "| --- | --- | --- | --- | --- | --- | --- |"]
    for row in diff["rows"]:
        level = row.get("compareLevel") or "abstract-only"
        lines.append("| %s | %s | %s | %s | %s | %s（%s） | %s |" % (
            row["neighborId"], (row["title"] or "")[:80].replace("|", "/"),
            row["source"], row["year"] or "", RISK_CN.get(row["risk"], row["risk"]),
            COMPARE_LEVEL_CN.get(level, level), level,
            (row["difference"] or "")[:100].replace("|", "/")))
    lines += ["", "整体撞题风险：%s；%s" % (
        RISK_CN.get(diff.get("overallRisk"), diff.get("overallRisk")), diff.get("summary")), ""]
    fulltext = sum(1 for row in diff["rows"] if row.get("compareLevel") == "fulltext")
    abstract = len(diff["rows"]) - fulltext
    if fulltext:
        lines.append("注：%d 条使用全文贡献比较，%d 条仅摘要比较；仅摘要条目无法排除方法级重合。"
                     "其中 %d 条原判 low 已按下限提升为 medium。" % (
                         fulltext, abstract, int(diff.get("raisedCount") or 0)))
    else:
        lines.append("注：本轮邻居均为标题/摘要比较，比较层级为 abstract-only，无法排除方法级重合；"
                     "其中 %d 条原判 low 已按下限提升为 medium。" % int(diff.get("raisedCount") or 0))
    lines.append("")
    return lines


def _scores_section(candidate):
    scores = (candidate.get("payload") or {}).get("scores") or {}
    if not scores:
        return []
    lines = ["## 候选评分（P5，显式开启）", "",
             "| 维度 | 分值 | 理由 | 证据引用 |", "| --- | --- | --- | --- |"]
    for dimension, row in scores.items():
        lines.append("| %s | %.2f | %s | %s |" % (
            dimension, float(row.get("value") or 0),
            str(row.get("rationale") or "").replace("|", "/")[:120],
            "、".join(row.get("evidenceRefs") or [])))
    lines += ["", "> 评分为模型输出，只作参考，不构成门槛判据；引用必须能在项目中回指。", ""]
    return lines


def _taxonomy_section(neighbor_result):
    if not neighbor_result.get("searchV2") or not neighbor_result.get("taxonomy"):
        return []
    lines = ["## 最近邻分组（taxonomy）", "",
             "| 层级 | 含义 | 数量 | 条目 |",
             "| --- | --- | --- | --- |"]
    for group in neighbor_result["taxonomy"]:
        lines.append("| %s | %s | %d | %s |" % (
            group.get("label"), group.get("meaning"), int(group.get("count") or 0),
            "、".join(group.get("neighborIds") or [])))
    lines += ["", "分组直接复用 facet 距离，不另叠一层排序；未分层条目表示重排降级或信息不足。", ""]
    return lines


def _load_experiment_metrics(data_dir, project_id, experiment_payload):
    result = (experiment_payload or {}).get("result") or {}
    path = result.get("metricsPath")
    if not path:
        return None, "未提供 metricsPath"
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = Path(data_dir) / project_id / candidate
    try:
        return metrics_v1.read(candidate), None
    except Exception as exc:  # noqa: BLE001 - 报告需要写清读取失败原因
        return None, str(exc)


def _c1_c2_sections(data_dir, project_id, gap, experiment):
    gap_payload = (gap or {}).get("payload") or {}
    lines = ["## C1 空白证据", "",
             "- gap 状态：%s；检索协议：%s" % (
                 gap_payload.get("status") or "未知",
                 gap_payload.get("protocolId") or "未绑定"),
             "- 筛查日志：%s" % (gap_payload.get("screeningLogId") or "未绑定")]
    protocol_id = gap_payload.get("protocolId")
    if not protocol_id:
        lines.append("- C1 未成立：没有 search-protocol.json 与 screening-log.json，"
                     "本报告不得称“已证明空白”。")
    else:
        try:
            document = protocol.read_protocol(data_dir, project_id, protocol_id)
            log = protocol.read_screening_log(data_dir, project_id, protocol_id)
            sources = "、".join("%s=%s" % (row.get("id"), row.get("status"))
                               for row in document.get("sources") or [])
            lines.append("- 来源状态：%s" % (sources or "无"))
            counts = log.get("counts") or {}
            lines.append("- 筛查计数：identified %s / deduped %s / screened %s / eligible %s / included %s" % (
                counts.get("identified"), counts.get("deduped"), counts.get("screened"),
                counts.get("eligible"), counts.get("included")))
        except Exception as exc:  # noqa: BLE001 - 缺文件时如实写失败
            lines.append("- 检索协议或筛查日志不可回读：%s" % exc)
        try:
            matrix = coverage_matrix.read_coverage_matrix(data_dir, project_id, protocol_id)
            parts = []
            for dimension in matrix.get("dimensions") or []:
                summary = (matrix.get("summary") or {}).get(dimension.get("id")) or {}
                uncovered = summary.get("uncovered")
                label = ("未检出" if uncovered is True
                         else "有命中" if uncovered is False else "未知")
                parts.append("%s=%s" % (dimension.get("id"), label))
            lines.append("- 覆盖矩阵（%d 维）：%s" % (
                len(matrix.get("dimensions") or []), "；".join(parts) or "无"))
        except Exception as exc:  # noqa: BLE001
            lines.append("- 覆盖矩阵不可回读：%s" % exc)
    lines += ["", "## C2 测量证据", ""]
    result = (experiment or {}).get("payload", {}).get("result") or {}
    lines.append("- 执行状态：%s；假设：%s" % (
        EXPERIMENT_STATE_CN.get(result.get("state"), result.get("state") or "未知"),
        result.get("hypothesis") or "未给出"))
    metrics, error = _load_experiment_metrics(data_dir, project_id,
                                              (experiment or {}).get("payload") or {})
    if not metrics:
        lines.append("- C2 未成立：没有可回读的 metrics.json（%s）。" % (error or "缺失"))
    else:
        environment = metrics.get("environment") or {}
        lines.append("- 环境：python %s；codeSha256 %s；dataSha256 %s" % (
            environment.get("python"), environment.get("codeSha256"),
            environment.get("dataSha256")))
        lines.append("- 运行次数：%d；designSha256：%s" % (
            len(metrics.get("runs") or []), metrics.get("designSha256")))
        lines += ["", "| 指标 | 臂 | 观测 | 阈值 | 通过 |",
                  "| --- | --- | --- | --- | --- |"]
        for row in metrics.get("comparisons") or []:
            lines.append("| %s | %s | %s | %s %s | %s |" % (
                row.get("metric"), row.get("arm"), row.get("observed"),
                row.get("operator"), row.get("threshold"),
                "是" if row.get("passed") else "否"))
        for item in metrics.get("limitations") or []:
            lines.append("- 局限：%s" % item)
    lines.append("")
    return lines


def _graph_section(data_dir, project_id):
    """P7 证据图谱段：默认关闭；缺产物时如实写“不产出结论”，不伪造空白。"""
    try:
        document = graph_mod.read_graph(data_dir, project_id)
    except graph_mod.GraphError as exc:
        reason = ("项目内没有 graph/evidence-graph.json" if exc.code == "NOT_FOUND"
                  else "证据图谱不可回读：%s" % exc.message)
        return ["## P7 证据图谱（结构性空白，规则式）", "",
                "- 已启用证据图谱，但%s；本段不产出任何空白结论。" % reason, ""]
    try:
        rules = graph_mod.compute_findings(document)
        bipartite = graph_mod.contribution_limitation_bipartite(document)
    except graph_mod.GraphError as exc:
        return ["## P7 证据图谱（结构性空白，规则式）", "",
                "- 证据图谱规则执行失败：%s；本段不产出任何空白结论。" % exc.message, ""]
    return (graph_mod.render_findings_report(rules)
            + graph_mod.render_bipartite_report(bipartite))


def _report_markdown(project_id, gap, candidate, neighbor_result, diff, redteam, ccf_result,
                     experiment, decision, warnings, catalog, usage, evidence_sections=None):
    experiment_state = experiment["payload"]["result"]["state"]
    verdict = decision["payload"]["verdict"]
    lines = [
        "# 阶段二报告：候选可行性验证",
        "",
        "> 项目：%s；候选：%s；实验：%s；决策：%s" % (
            project_id, candidate["id"], experiment["id"], decision["id"]),
        "> CCF 目录：%s（%s，%s）" % (catalog.get("id"), catalog.get("version"), catalog.get("completeness")),
        "> 本报告为工程判断，不替代完整实验与同行评审。",
        "",
        "## 结论摘要",
        "",
        "- 候选问题：%s" % candidate["payload"]["problemStatement"][:160],
        "- 整体撞题风险：%s（%s）" % (
            RISK_CN.get(diff.get("overallRisk"), diff.get("overallRisk")),
            "含全文比较" if any(row.get("compareLevel") == "fulltext"
                               for row in diff.get("rows") or []) else "仅摘要比较，无法排除方法级重合"),
        "- 最小实验：%s" % EXPERIMENT_STATE_CN.get(experiment_state, experiment_state),
        "- 决策：%s" % VERDICT_CN.get(verdict, verdict),
        "- CCF 适配：%s（provisional，目录 %s）" % (ccf_result["rank"], catalog.get("completeness")),
        "",
        "## 候选",
        "",
        "- 问题：%s" % candidate["payload"]["problemStatement"],
        "- 假设：%s" % candidate["payload"]["falsifiableHypothesis"],
        "- 贡献类型：%s；CCF 目标：%s" % (
            candidate["payload"]["contributionType"], candidate["payload"]["ccfTarget"]["minRank"]),
        "",
        "## 多源检索",
        "",
        "| 来源 | 状态 | 说明 |",
        "| --- | --- | --- |",
    ]
    for row in neighbor_result["sources"]:
        status = row.get("status")
        lines.append("| %s | %s | %s |" % (
            row.get("source"), SOURCE_STATUS_CN.get(status, status),
            (row.get("error") or "")[:120]))
    lines += ["", "检索式：`%s`；邻居 %d 条%s" % (
        neighbor_result["query"], len(neighbor_result["neighbors"]),
        "（邻居数量不足）" if neighbor_result["insufficient"] else ""), ""]
    if neighbor_result.get("searchV2"):
        rerank = {"ok": "已完成", "degraded": "已降级（沿用来源轮转排序）",
                  "not-run": "未运行"}.get(neighbor_result.get("rerankStatus"),
                                            neighbor_result.get("rerankStatus"))
        lines += ["检索模式：贡献结构匹配（problem / method / innovation + 四面 facet）；"
                  "查询 %d 条；facet 重排：%s。" % (
                      len(neighbor_result.get("queries") or []), rerank)]
        if neighbor_result.get("expandDegraded"):
            lines.append("概念扩展已降级：本次仅用原始检索式与领域静态同义词。")
        citation = neighbor_result.get("citationExpansion") or {}
        if citation.get("hops"):
            lines.append("引文扩展：一跳；种子 %d 个；前向 %d 条、后向 %d 条%s。" % (
                len(citation.get("seedWorkIds") or []),
                int(citation.get("forwardCount") or 0),
                int(citation.get("backwardCount") or 0),
                "；部分来源不可用，已降级" if citation.get("degraded") else ""))
        elif neighbor_result.get("rerankStatus") is not None:
            lines.append("引文扩展：本次未做（默认关闭）。")
        distances = {}
        for row in neighbor_result["neighbors"]:
            distances[row.get("distance") or "unknown"] = \
                distances.get(row.get("distance") or "unknown", 0) + 1
        lines.append("距离分层：near %d / far %d / very-far %d / unknown %d。" % (
            distances.get("near", 0), distances.get("far", 0),
            distances.get("very-far", 0), distances.get("unknown", 0)))
        lines.append("")
    unavailable = [row.get("source") for row in neighbor_result["sources"]
                   if row.get("status") not in ("ok",)]
    if unavailable:
        lines.append("不可用或跳过的来源不参与结论：%s。" % "、".join(unavailable))
        lines.append("")
    lines += _diff_section(diff)
    lines += _taxonomy_section(neighbor_result)
    lines += ["## 对抗反证", ""]
    if redteam["blocking"]:
        for item in redteam["blocking"]:
            lines.append("- [%s] %s（%s）" % (item["severity"], item["claim"], item["whyItBlocks"]))
    else:
        lines.append("- 无高/中/低阻断项。")
    if redteam["overclaims"]:
        lines.append("- 过度主张：%s" % "；".join(item["claim"] for item in redteam["overclaims"]))
    if redteam.get("demoted"):
        lines.append("- 已降级（缺证据不构成阻断）：%s" % "；".join(
            item["claim"] for item in redteam["demoted"]))
    lines += ["- 已检查维度：%s" % "、".join(redteam["checkedDimensions"]), ""]
    lines += _scores_section(candidate)
    lines += ["## CCF 适配（provisional）", "",
              "- 等级：%s（provisional=true，目录 %s）" % (ccf_result["rank"], ccf_result["catalogVersion"]),
              "- 目标 venue：%s" % "、".join(ccf_result["venues"]),
              "- 理由：%s" % ccf_result["rationale"],
              "- 短板：%s" % "；".join(ccf_result["shortfalls"]), ""]
    lines += evidence_sections or []
    lines += ["## 最小实验", "",
              "- 基线：%s" % experiment["payload"]["design"]["baseline"],
              "- 处理：%s" % experiment["payload"]["design"]["treatment"],
              "- 指标：%s" % "、".join(experiment["payload"]["design"]["metrics"]),
              "- 停止规则：%s" % experiment["payload"]["design"]["stoppingRule"],
              "- 结果：%s（%s）" % (EXPERIMENT_STATE_CN.get(experiment_state, experiment_state),
                                  experiment["payload"]["result"]["summary"]),
              "- 隔离：%s" % experiment["payload"]["sandbox"]["isolation"], ""]
    if experiment_state == "not-run":
        lines += ["实验未执行：不能据此继续写作；需先显式授权并运行最小实验。", ""]
    lines += ["## 决策", "",
              "- 结论：%s" % VERDICT_CN.get(verdict, verdict),
              "- 理由：%s" % decision["payload"]["rationale"], ""]
    lines += ["## 限制与未做", "",
              "- 受限执行器为 local-restricted-process(not-a-security-boundary)，不是安全沙箱。",
              "- CCF 评估为 provisional；目录不完整时不宣称达到 CCF-A/B。",
              "- 未接入 NVD；Semantic Scholar 状态见上表。",
              "- 阶段二不替代完整论文实验、统计检验与同行评审。"]
    lines += ["", "## 附录", "",
              "- token 用量：%s" % json.dumps(usage, ensure_ascii=False)]
    if warnings:
        lines += ["", "### 运行警告", ""] + ["- " + item for item in warnings]
    lines.append("")
    return "\n".join(lines)
