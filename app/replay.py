"""历史阶段报告只读回填：从既有 JSON 与实体重新渲染 Markdown，不调用模型、不改实体。

阶段二可完整回填（差异表补算 compareLevel 与摘要风险下限）；阶段一只能回填正文，
原 run 未记录抽取统计，报告会明确写“无历史统计”，不伪造合规率。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from .contracts import ContractSet
from .coverage import build_coverage
from .domain import DomainProfile
from .stage1 import _report_markdown as stage1_report
from .stage2 import _report_markdown as stage2_report
from .store import ProjectStore, StoreError

ROOT = Path(__file__).resolve().parent.parent


class ReplayError(Exception):
    pass


def _ts():
    return datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _load(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ReplayError("无法读取 %s：%s" % (path.name, exc)) from exc
    if not isinstance(data, dict):
        raise ReplayError("%s 不是 JSON 对象" % path.name)
    return data


def _write_pair(reports_dir, base, report, summary, ts):
    stem = "%s-replay-%s" % (base, ts)
    index = 2
    while (reports_dir / (stem + ".md")).exists() or (reports_dir / (stem + ".json")).exists():
        stem = "%s-replay-%s-%d" % (base, ts, index)
        index += 1
    md_path = reports_dir / (stem + ".md")
    json_path = reports_dir / (stem + ".json")
    md_path.write_text(report, encoding="utf-8", newline="\n")
    summary["reportPath"] = str(md_path)
    json_path.write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n",
                         encoding="utf-8", newline="\n")
    return md_path, json_path


def derive_diff(old_diff):
    """为历史差异表补算新口径字段；旧版只做过摘要比较。"""
    old_diff = old_diff if isinstance(old_diff, dict) else {}
    rows, raised = [], 0
    for raw in old_diff.get("rows") or []:
        if not isinstance(raw, dict):
            continue
        row = dict(raw)
        level = str(row.get("compareLevel") or "abstract-only")
        row["compareLevel"] = level
        risk = str(row.get("risk") or "medium")
        if level == "abstract-only" and risk == "low":
            risk = "medium"
            raised += 1
        row["risk"] = risk
        rows.append(row)
    overall = str(old_diff.get("overallRisk") or "medium")
    if rows and all(row.get("compareLevel") == "abstract-only" for row in rows) and overall == "low":
        overall = "medium"
    levels = {row.get("compareLevel") for row in rows}
    if not rows:
        level = "abstract-only"
    elif levels == {"abstract-only"}:
        level = "abstract-only"
    elif levels == {"fulltext"}:
        level = "fulltext"
    else:
        level = "mixed"
    return {
        "rows": rows,
        "overallRisk": overall if overall in ("high", "medium", "low") else "medium",
        "compareLevel": level,
        "raisedCount": raised,
        "summary": str(old_diff.get("summary") or ""),
    }


def _entity_or_summary(store, project_id, entity_type, entity_id, fallback):
    try:
        return store.get_entity(project_id, entity_type, entity_id)
    except StoreError:
        if isinstance(fallback, dict) and fallback:
            return {"id": entity_id, "payload": fallback}
        raise


def replay_stage2(store, domain, project_id, json_path, ts=None):
    old = _load(json_path)
    ts = ts or _ts()
    try:
        gap = _entity_or_summary(store, project_id, "gap", old.get("gapId"), None)
        candidate = _entity_or_summary(store, project_id, "candidate", old.get("candidateId"), None)
        experiment = _entity_or_summary(store, project_id, "experiment", old.get("experimentId"),
                                        old.get("experiment"))
        decision = _entity_or_summary(store, project_id, "decision", old.get("decisionId"),
                                      old.get("decision"))
    except (StoreError, ReplayError) as exc:
        raise ReplayError("阶段二实体缺失，无法回填 %s：%s" % (json_path.name, exc)) from exc

    diff = derive_diff(old.get("diff"))
    neighbor_result = {
        "query": str(old.get("searchQuery") or ""),
        "neighbors": old.get("neighbors") or [],
        "sources": old.get("sources") or [],
        "insufficient": bool(old.get("insufficientNeighbors")),
    }
    redteam = old.get("redteam") if isinstance(old.get("redteam"), dict) else {}
    redteam = {
        "blocking": redteam.get("blocking") or [],
        "overclaims": redteam.get("overclaims") or [],
        "demoted": redteam.get("demoted") or [],
        "checkedDimensions": redteam.get("checkedDimensions") or [],
    }
    catalog = domain.summary()["catalog"]
    catalog["venues"] = domain.venue_catalog().get("venues", [])
    ccf_result = old.get("ccf") if isinstance(old.get("ccf"), dict) else {}
    ccf_result = {
        "rank": ccf_result.get("rank") or "unknown",
        "venues": ccf_result.get("venues") or [],
        "shortfalls": ccf_result.get("shortfalls") or [],
        "rationale": ccf_result.get("rationale") or "历史报告缺少 CCF 评估理由。",
        "catalogVersion": ccf_result.get("catalogVersion") or catalog.get("version"),
    }
    report = stage2_report(project_id, gap, candidate, neighbor_result, diff, redteam,
                           ccf_result, experiment, decision, old.get("warnings") or [],
                           catalog, old.get("usage") or {})
    summary = dict(old)
    summary["replayOf"] = json_path.name
    summary["replayedAt"] = _now()
    summary["diff"] = diff
    summary["replay"] = {"source": json_path.name,
                         "derived": ["compareLevel", "raisedCount", "risk-floor"]}
    md_path, new_json = _write_pair(json_path.parent, json_path.stem, report, summary, ts)
    return {"stage": "stage2", "source": str(json_path), "markdown": str(md_path),
            "json": str(new_json), "raisedCount": diff["raisedCount"],
            "compareLevel": diff["compareLevel"]}


def replay_stage1(store, domain, project_id, json_path, ts=None):
    old = _load(json_path)
    ts = ts or _ts()
    project = store.get_project(project_id)
    papers = []
    for row in old.get("papers") or []:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        try:
            papers.append(store.get_entity(project_id, "paper", row["id"]))
        except StoreError:
            continue
    paper_ids = {paper["id"] for paper in papers}
    claims = [claim for claim in store.list_entities(project_id, "claim", limit=500)
              if (claim.get("payload") or {}).get("paperId") in paper_ids]
    gaps = []
    for row in old.get("gaps") or []:
        if not isinstance(row, dict) or not row.get("id"):
            continue
        try:
            gaps.append(store.get_entity(project_id, "gap", row["id"]))
        except StoreError:
            continue
    catalog = domain.summary()["catalog"]
    coverage = build_coverage(domain.document, papers, claims)
    extraction = dict(old.get("extraction") or {})
    extraction["historical"] = True
    arxiv = old.get("arxiv") if isinstance(old.get("arxiv"), dict) else {}
    search = {"query": str(arxiv.get("query") or old.get("topic") or ""),
              "total": arxiv.get("total", len(papers))}
    unvisited = [item.get("id") for item in (domain.document.get("sources") or [])
                 if item.get("id") and item.get("id") != "arxiv"]
    report = stage1_report(str(old.get("topic") or ""), search, project, catalog, papers, claims,
                           coverage, gaps, extraction, old.get("warnings") or [],
                           old.get("usage") or {}, unvisited)
    summary = dict(old)
    summary["replayOf"] = json_path.name
    summary["replayedAt"] = _now()
    summary["extraction"] = extraction
    summary["replay"] = {"source": json_path.name, "derived": ["coverage"],
                         "note": "历史 run 未记录抽取统计，合规率不可回填"}
    md_path, new_json = _write_pair(json_path.parent, json_path.stem, report, summary, ts)
    return {"stage": "stage1", "source": str(json_path), "markdown": str(md_path),
            "json": str(new_json), "papers": len(papers), "claims": len(claims),
            "gaps": len(gaps)}


def replay_project(project_id, data_dir=None, stages=("stage1", "stage2")):
    data_dir = Path(data_dir) if data_dir else ROOT / "projects"
    contracts = ContractSet(ROOT / "contracts")
    domain = DomainProfile.load(ROOT / "domain" / "security-agent.json")
    store = ProjectStore(data_dir, contracts)
    store.get_project(project_id)
    reports_dir = store.project_dir(project_id) / "reports"
    results, errors = [], []
    if reports_dir.is_dir():
        for path in sorted(reports_dir.glob("*.json")):
            if "-replay-" in path.name or not path.name.startswith(("stage1-", "stage2-")):
                continue
            stage = path.name.split("-", 1)[0]
            if stage not in stages:
                continue
            try:
                if stage == "stage1":
                    results.append(replay_stage1(store, domain, project_id, path))
                else:
                    results.append(replay_stage2(store, domain, project_id, path))
            except (ReplayError, StoreError) as exc:
                errors.append({"source": str(path), "error": str(exc)})
    return {"projectId": project_id, "reports": results, "errors": errors}


def replay_all(data_dir=None, stages=("stage1", "stage2")):
    data_dir = Path(data_dir) if data_dir else ROOT / "projects"
    projects, errors = [], []
    for path in sorted(data_dir.glob("prj-*")):
        if not (path / "project.json").is_file():
            continue
        try:
            projects.append(replay_project(path.name, data_dir=data_dir, stages=stages))
        except Exception as exc:  # noqa: BLE001 - 单个项目失败不阻断其余项目
            errors.append({"projectId": path.name, "error": str(exc)})
    return {"projects": projects, "errors": errors}
