"""覆盖矩阵与空白候选：先做术语级提及覆盖，再由 LLM 归纳候选空白；LLM 失败时退回启发式。"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone

from .bridge import BridgeBudgetExceeded, BridgePending

REGION_TYPES = {"uncovered", "partially-covered", "conflicting-evidence",
                "context-gap", "measurement-gap", "not-detected"}
GAP_SYSTEM = """你是严谨的科研空白审查员。只输出 JSON，不输出解释或 Markdown。
根据给出的覆盖统计与主张清单，提出最多 4 个可验证的研究空白候选。
要求：
1. 每条 gap 必须引用 evidenceClaimIds（只能使用清单里出现过的 id），至少 1 条。
2. regionType 只能是 uncovered / partially-covered / conflicting-evidence / context-gap / measurement-gap / not-detected。
3. 不得把“检索范围有限”写成“领域空白”；检索边界会由系统另行标注。
4. scores 四项均为 0-1：novelty（相对现有工作的增量）、feasibility（现有条件下可做性）、
   impact（若成立的影响）、evidenceStrength（当前证据对判断的支撑强度）。
5. 如果证据不足以提出空白，返回 {"gaps": []}。
6. statement 与 rationale 用中文；statement 必须描述研究面的空白（缺少什么对照、哪个情境未验证、
   哪组证据冲突未解），不得只复述单篇论文的局限。
7. 如果 evidenceClaimIds 只来自 1 篇论文，regionType 不得用 uncovered，且 confidence 不超过 0.5。
8. 若输入给出 dimensions 列表，dimension 必须取其中一个 id；确实无法归类时写 unknown，
   不得编造新维度名；不给 dimensions 则省略该字段。
输出格式：{"gaps":[{"statement":"...","regionType":"...","dimension":"...",
"evidenceClaimIds":["clm-..."],"confidence":0.6,
"scores":{"novelty":0.6,"feasibility":0.6,"impact":0.6,"evidenceStrength":0.5},
"rationale":"..."}]}"""


def _normalize(text):
    return re.sub(r"\s+", " ", text or "").lower()


def build_term_groups(domain_document):
    groups, seen = [], set()
    for group in domain_document.get("synonymGroups") or []:
        canonical = group.get("canonical") or ""
        names = [canonical] + list(group.get("aliases") or [])
        names = [name for name in names if name]
        if not names:
            continue
        groups.append({"canonical": canonical or names[0], "terms": names})
        seen.update(name.lower() for name in names)
    for terms in (domain_document.get("terms") or {}).values():
        for term in terms or []:
            if term.lower() in seen:
                continue
            groups.append({"canonical": term, "terms": [term]})
            seen.add(term.lower())
    return groups


def build_coverage(domain_document, papers, claims):
    """提及级覆盖：按术语组统计涉及论文数与主张数。"""
    groups = build_term_groups(domain_document)
    paper_text = {}
    for paper in papers:
        payload = paper.get("payload") or paper
        paper_text[payload.get("id")] = _normalize((payload.get("title") or "") + " " + (payload.get("abstract") or ""))
    claim_by_paper = {}
    for claim in claims:
        payload = claim.get("payload") or claim
        claim_by_paper.setdefault(payload.get("paperId"), []).append(payload)
    rows = []
    for group in groups:
        hit_papers, hit_claims = set(), 0
        for paper_id, text in paper_text.items():
            matched = any(term.lower() in text for term in group["terms"])
            if not matched:
                matched = any(any(term.lower() in _normalize(claim.get("text")) for term in group["terms"])
                              for claim in claim_by_paper.get(paper_id, []))
            if matched:
                hit_papers.add(paper_id)
                hit_claims += sum(1 for claim in claim_by_paper.get(paper_id, [])
                                  if any(term.lower() in _normalize(claim.get("text")) for term in group["terms"]))
        if len(hit_papers) >= 2:
            status = "covered"
        elif len(hit_papers) == 1:
            status = "partially-covered"
        else:
            status = "uncovered"
        rows.append({"term": group["canonical"], "terms": group["terms"], "status": status,
                     "papers": sorted(hit_papers), "claimCount": hit_claims})
    rows.sort(key=lambda row: ({"uncovered": 0, "partially-covered": 1, "covered": 2}[row["status"]],
                               row["term"]))
    return rows


def _match_dimension(text, dimensions):
    """只在 evaluationDimensions 的既有 id/name 里匹配，不新造维度名。"""
    normalized = _normalize(text)
    for dimension in dimensions or []:
        for needle in (dimension.get("id"), dimension.get("name")):
            if needle and _normalize(needle) in normalized:
                return dimension["id"]
    return None


def _clamp(value, default=0.5):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, number))


def _priority(scores):
    return round((scores["novelty"] * 0.3 + scores["feasibility"] * 0.3
                  + scores["impact"] * 0.2 + scores["evidenceStrength"] * 0.2) * 100, 1)


def _gap_payload(statement, region_type, confidence, scores, paper_ids, search_meta, notes,
                 evidence_claim_ids=None, dimension=None):
    payload = {
        "statement": statement[:2000],
        "regionType": region_type,
        "confidence": confidence,
        "searchBoundary": {
            "queries": [search_meta["query"]],
            "databases": list(search_meta.get("databases") or ["arxiv"]),
            "accessedAt": search_meta["accessedAt"],
            "unvisited": search_meta.get("unvisited") or [],
        },
        "representativeWorkIds": [pid for pid in paper_ids if pid],
        "counterexampleIds": [],
        "evidenceClaimIds": list(evidence_claim_ids or []),
        "scores": scores,
        "priority": _priority(scores),
        "status": "candidate",
        "notes": notes[:2000],
    }
    if dimension:
        payload["dimension"] = dimension
    return payload


def synthesize_gaps(client, topic, claims, coverage, search_meta, max_gaps=4, dimensions=None):
    digest = [{"id": (claim.get("payload") or claim).get("id"),
               "paperId": (claim.get("payload") or claim).get("paperId"),
               "kind": (claim.get("payload") or claim).get("kind"),
               "text": (claim.get("payload") or claim).get("text", "")[:200]}
              for claim in claims[:40]]
    uncovered = [row for row in coverage if row["status"] != "covered"][:20]
    allowed_dimensions = [row.get("id") for row in (dimensions or []) if row.get("id")]
    prompt = {
        "topic": topic,
        "coverage": [{"term": row["term"], "status": row["status"], "papers": len(row["papers"])}
                     for row in uncovered],
        "claims": digest,
    }
    if allowed_dimensions:
        prompt["dimensions"] = [{"id": row.get("id"), "name": row.get("name"),
                                 "definition": row.get("definition")}
                                for row in dimensions if row.get("id")]
    try:
        payload, usage = client.complete_json(
            GAP_SYSTEM, json.dumps(prompt, ensure_ascii=False), temperature=0.2, max_tokens=2500)
        raw_gaps = payload.get("gaps") if isinstance(payload, dict) else []
    except (BridgePending, BridgeBudgetExceeded):
        raise
    except Exception as exc:  # noqa: BLE001 - LLM 失败时退回启发式
        return _heuristic_gaps(coverage, search_meta, dimensions), {
            "error": repr(exc)[:200], "usage": {}}
    if not isinstance(raw_gaps, list):
        raw_gaps = []
    known = {row["id"]: row for row in digest}
    gaps = []
    for raw in raw_gaps[:max_gaps]:
        if not isinstance(raw, dict):
            continue
        evidence = [str(cid) for cid in (raw.get("evidenceClaimIds") or []) if str(cid) in known]
        if not evidence:
            continue
        statement = str(raw.get("statement") or "").strip()
        region_type = str(raw.get("regionType") or "").strip()
        if len(statement) < 8 or region_type not in REGION_TYPES:
            continue
        scores = {key: _clamp((raw.get("scores") or {}).get(key)) for key in
                  ("novelty", "feasibility", "impact", "evidenceStrength")}
        paper_ids = sorted({known[cid]["paperId"] for cid in evidence if known[cid].get("paperId")})
        confidence = _clamp(raw.get("confidence"), 0.5)
        extra_note = ""
        if len(paper_ids) < 2 and region_type == "uncovered":
            region_type = "context-gap"
            confidence = min(confidence, 0.45)
            extra_note = "；单篇证据，已降级为 context-gap"
        notes = "证据主张：%s；判断依据：%s%s" % (
            ",".join(evidence), str(raw.get("rationale") or "")[:800], extra_note)
        dimension = str(raw.get("dimension") or "").strip()
        if dimension not in allowed_dimensions:
            dimension = (_match_dimension(statement + " " + str(raw.get("rationale") or ""),
                                          dimensions) or "unknown")
        gaps.append(_gap_payload(statement, region_type, confidence,
                                 scores, paper_ids, search_meta, notes,
                                 evidence_claim_ids=evidence, dimension=dimension))
    if not gaps:
        return _heuristic_gaps(coverage, search_meta, dimensions), {"usage": usage}
    return gaps, {"usage": usage}


def _heuristic_gaps(coverage, search_meta, dimensions=None):
    gaps = []
    for row in coverage:
        if row["status"] == "uncovered":
            scores = {"novelty": 0.45, "feasibility": 0.5, "impact": 0.45, "evidenceStrength": 0.25}
            statement = "在本次检索范围内未检出关于「%s」的工作，需扩大来源后复核" % row["term"]
            dimension = _match_dimension(statement, dimensions) or "unknown"
            gaps.append(_gap_payload(statement, "uncovered", 0.35, scores, [], search_meta,
                                     "启发式生成：仅基于术语提及覆盖，未做跨库复核。",
                                     dimension=dimension))
        elif row["status"] == "partially-covered" and len(gaps) < 5:
            scores = {"novelty": 0.35, "feasibility": 0.55, "impact": 0.4, "evidenceStrength": 0.3}
            statement = "「%s」仅见少量工作，缺少系统对照与统一指标" % row["term"]
            dimension = _match_dimension(statement, dimensions) or "unknown"
            gaps.append(_gap_payload(statement, "partially-covered", 0.35, scores, row["papers"],
                                     search_meta, "启发式生成：需最近邻查重后再定级。",
                                     dimension=dimension))
        if len(gaps) >= 5:
            break
    return gaps


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
