"""阶段二 · 多源最近邻：OpenAlex / arXiv / GitHub / Semantic Scholar，去重并逐源记录状态。"""
from __future__ import annotations

import json
import re

from . import arxiv, citation, github, nvd, openalex, query_expand, semanticscholar
from .bridge import BridgeBudgetExceeded, BridgePending, BridgeTaskFailed

FACET_WEIGHTS = {"purpose": 0.3, "mechanism": 0.3, "evaluation": 0.2, "application": 0.2}

RERANK_SYSTEM = (
    "你是科研查重助手。给定一个研究想法和若干候选论文，"
    "按 purpose（目的）、mechanism（机制）、evaluation（评测）、application（应用）"
    "四个面分别给每条候选打 0–1 的匹配度。"
    "只输出 JSON：{\"scores\": [{\"neighborId\": \"nb-01\", \"purpose\": 0.0, "
    "\"mechanism\": 0.0, \"evaluation\": 0.0, \"application\": 0.0}]}。"
    "不要 Markdown，不要解释。"
)


def _norm_title(title):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", " ", (title or "").lower()).strip()


def _dedup(records):
    merged, by_key = [], {}
    for record in records:
        key = None
        if record.get("doi"):
            key = "doi:" + record["doi"].lower()
        elif record.get("source") == "arxiv" and record.get("sourceId"):
            key = "arxiv:" + record["sourceId"]
        elif record.get("kind") in ("paper",) and record.get("title"):
            key = "title:" + _norm_title(record["title"])
        if key is None:
            merged.append(record)
            continue
        if key in by_key:
            existing = by_key[key]
            existing_sources = set(existing.get("sources") or [existing.get("source")])
            existing_sources.add(record.get("source"))
            existing["sources"] = sorted(item for item in existing_sources if item)
            if len(record.get("abstract") or "") > len(existing.get("abstract") or ""):
                existing["abstract"] = record["abstract"]
            continue
        record["sources"] = [record.get("source")]
        by_key[key] = record
        merged.append(record)
    return merged


def find_neighbors(query, max_neighbors=8):
    query = (query or "").strip()
    sources, records = [], []

    def attempt(name, function):
        try:
            return {"source": name, "status": "ok", "result": function()}
        except Exception as exc:  # noqa: BLE001
            row = {"source": name, "status": "error", "error": repr(exc)[:300]}
            attempts = getattr(exc, "attempts", 0)
            if attempts:
                row["retries"] = max(0, int(attempts) - 1)
                row["degraded"] = True
            return row

    def add(source_row):
        sources.append({key: source_row.get(key) for key in
                        ("source", "status", "error", "retries", "degraded")})

    if not query:
        return {"query": "", "sources": [], "neighbors": [], "insufficient": True}

    oa = attempt("openalex", lambda: openalex.search(query, per_page=max_neighbors))
    add(oa)
    if oa["status"] == "ok":
        for work in oa["result"]["works"]:
            records.append({
                "source": "openalex", "sourceId": work.get("id"), "kind": "paper",
                "title": work.get("title") or "", "year": work.get("year"),
                "venue": work.get("venue") or "", "url": work.get("url"),
                "doi": (work.get("doi") or "").replace("https://doi.org/", ""),
                "abstract": (work.get("abstract") or "")[:1200], "tier": "metadata",
            })

    ax = attempt("arxiv", lambda: arxiv.search(query, max_results=max_neighbors))
    add(ax)
    if ax["status"] == "ok":
        for entry in ax["result"]["entries"]:
            records.append({
                "source": "arxiv", "sourceId": entry.get("arxivId"), "kind": "paper",
                "title": entry.get("title") or "", "year": (entry.get("published") or "")[:4],
                "venue": "arXiv", "url": entry.get("absUrl"),
                "abstract": (entry.get("abstract") or "")[:1200], "tier": "preprint",
            })

    gh_code = attempt("github-code", lambda: github.search_code(query[:100], per_page=3))
    add(gh_code)
    if gh_code["status"] == "ok":
        for item in gh_code["result"]["items"]:
            records.append({
                "source": "github-code", "sourceId": "%s:%s" % (item.get("repo"), item.get("path")),
                "kind": "code", "title": item.get("path") or "", "year": None,
                "venue": item.get("repo") or "GitHub", "url": item.get("url"),
                "abstract": "", "tier": "code",
            })

    gh_repo = attempt("github-repo", lambda: github.search_repositories(query[:100], per_page=3))
    add(gh_repo)
    if gh_repo["status"] == "ok":
        for item in gh_repo["result"]["items"]:
            records.append({
                "source": "github-repo", "sourceId": item.get("fullName"), "kind": "repo",
                "title": item.get("fullName") or "", "year": None, "venue": "GitHub",
                "url": item.get("url"), "abstract": item.get("description") or "",
                "tier": "code",
            })

    s2 = attempt("semanticscholar",
                 lambda: semanticscholar.search_papers(query, limit=max_neighbors))
    if s2["status"] == "error":
        s2 = {"source": "semanticscholar", "status": "unavailable",
              "error": s2.get("error"), "retries": s2.get("retries", 0),
              "degraded": True}
    add(s2)
    if s2["status"] == "ok":
        for paper in s2["result"]["papers"]:
            records.append({
                "source": "semanticscholar", "sourceId": paper.get("paperId"), "kind": "paper",
                "title": paper.get("title") or "", "year": paper.get("year"),
                "venue": paper.get("venue") or "", "url": paper.get("url"),
                "doi": (paper.get("externalIds") or {}).get("DOI"),
                "abstract": (paper.get("abstract") or "")[:1200], "tier": "metadata",
            })

    nv = attempt("nvd", lambda: nvd.search(query, results_per_page=3))
    if nv["status"] == "error":
        nv = {"source": "nvd", "status": "unavailable", "error": nv.get("error")}
    add(nv)
    if nv["status"] == "ok":
        for item in nv["result"]["items"]:
            records.append({
                "source": "nvd", "sourceId": item.get("id"), "kind": "vuln",
                "title": "%s %s" % (item.get("id"), (item.get("description") or "")[:80]),
                "year": (item.get("published") or "")[:4], "venue": "NVD",
                "url": item.get("url"), "abstract": (item.get("description") or "")[:1200],
                "tier": "production", "severity": item.get("severity"),
            })

    neighbors = _dedup(records)
    groups = {}
    for record in neighbors:
        groups.setdefault(record.get("source"), []).append(record)
    for rows in groups.values():
        rows.sort(key=lambda row: 0 if row.get("abstract") else 1)
    ordered, sources_order = [], sorted(groups, key=lambda name: 0 if name == "openalex" else 1)
    while len(ordered) < max_neighbors and any(groups.values()):
        for name in sources_order:
            if groups.get(name) and len(ordered) < max_neighbors:
                ordered.append(groups[name].pop(0))
    neighbors = ordered
    for index, row in enumerate(neighbors, 1):
        row["neighborId"] = "nb-%02d" % index
    return {"query": query, "sources": sources, "neighbors": neighbors,
            "insufficient": len(neighbors) < 3}


def _attempt(name, function):
    try:
        return {"source": name, "status": "ok", "result": function()}
    except Exception as exc:  # noqa: BLE001
        row = {"source": name, "status": "error", "error": repr(exc)[:300]}
        attempts = getattr(exc, "attempts", 0)
        if attempts:
            row["retries"] = max(0, int(attempts) - 1)
            row["degraded"] = True
        return row


def _merge_sources(rows):
    merged = {}
    for row in rows:
        name = row.get("source")
        if name not in merged:
            merged[name] = {"source": name, "status": row.get("status"),
                            "error": row.get("error")}
        elif row.get("status") == "ok":
            merged[name]["status"] = "ok"
            merged[name]["error"] = None
        elif merged[name].get("status") != "ok":
            merged[name]["status"] = merged[name].get("status") or row.get("status")
            merged[name]["error"] = merged[name].get("error") or row.get("error")
    return list(merged.values())


def _search_once(query, per_source, include_code):
    """单条检索式打三源；GitHub / NVD 只在主检索式上跑，避免噪声。"""
    records, sources = [], []

    def add(row):
        sources.append({key: row.get(key) for key in
                        ("source", "status", "error", "retries", "degraded")})

    oa = _attempt("openalex", lambda: openalex.search(query, per_page=per_source))
    add(oa)
    if oa["status"] == "ok":
        for work in oa["result"]["works"]:
            records.append({
                "source": "openalex", "sourceId": work.get("id"), "kind": "paper",
                "title": work.get("title") or "", "year": work.get("year"),
                "venue": work.get("venue") or "", "url": work.get("url"),
                "doi": (work.get("doi") or "").replace("https://doi.org/", ""),
                "abstract": (work.get("abstract") or "")[:1200], "tier": "metadata",
            })

    ax = _attempt("arxiv", lambda: arxiv.search(query, max_results=per_source))
    add(ax)
    if ax["status"] == "ok":
        for entry in ax["result"]["entries"]:
            records.append({
                "source": "arxiv", "sourceId": entry.get("arxivId"), "kind": "paper",
                "title": entry.get("title") or "", "year": (entry.get("published") or "")[:4],
                "venue": "arXiv", "url": entry.get("absUrl"),
                "abstract": (entry.get("abstract") or "")[:1200], "tier": "preprint",
            })

    if include_code:
        gh_code = _attempt("github-code", lambda: github.search_code(query[:100], per_page=3))
        add(gh_code)
        if gh_code["status"] == "ok":
            for item in gh_code["result"]["items"]:
                records.append({
                    "source": "github-code",
                    "sourceId": "%s:%s" % (item.get("repo"), item.get("path")),
                    "kind": "code", "title": item.get("path") or "", "year": None,
                    "venue": item.get("repo") or "GitHub", "url": item.get("url"),
                    "abstract": "", "tier": "code",
                })
        gh_repo = _attempt("github-repo",
                           lambda: github.search_repositories(query[:100], per_page=3))
        add(gh_repo)
        if gh_repo["status"] == "ok":
            for item in gh_repo["result"]["items"]:
                records.append({
                    "source": "github-repo", "sourceId": item.get("fullName"),
                    "kind": "repo", "title": item.get("fullName") or "", "year": None,
                    "venue": "GitHub", "url": item.get("url"),
                    "abstract": item.get("description") or "", "tier": "code",
                })

    s2 = _attempt("semanticscholar",
                  lambda: semanticscholar.search_papers(query, limit=per_source))
    if s2["status"] == "error":
        s2 = {"source": "semanticscholar", "status": "unavailable",
              "error": s2.get("error"), "retries": s2.get("retries", 0),
              "degraded": True}
    add(s2)
    if s2["status"] == "ok":
        for paper in s2["result"]["papers"]:
            records.append({
                "source": "semanticscholar", "sourceId": paper.get("paperId"), "kind": "paper",
                "title": paper.get("title") or "", "year": paper.get("year"),
                "venue": paper.get("venue") or "", "url": paper.get("url"),
                "doi": (paper.get("externalIds") or {}).get("DOI"),
                "abstract": (paper.get("abstract") or "")[:1200], "tier": "metadata",
            })

    if include_code:
        nv = _attempt("nvd", lambda: nvd.search(query, results_per_page=3))
        if nv["status"] == "error":
            nv = {"source": "nvd", "status": "unavailable", "error": nv.get("error")}
        add(nv)
        if nv["status"] == "ok":
            for item in nv["result"]["items"]:
                records.append({
                    "source": "nvd", "sourceId": item.get("id"), "kind": "vuln",
                    "title": "%s %s" % (item.get("id"), (item.get("description") or "")[:80]),
                    "year": (item.get("published") or "")[:4], "venue": "NVD",
                    "url": item.get("url"), "abstract": (item.get("description") or "")[:1200],
                    "tier": "production", "severity": item.get("severity"),
                })
    return records, sources


def _ref_tokens(reference):
    """从引用中确定性取出 DOI / arXiv id；不做模糊猜测。"""
    reference = reference or {}
    doi = str(reference.get("doi") or "").strip().lower()
    arxiv_id = str(reference.get("arxivId") or "").strip()
    raw = str(reference.get("identifier") or "").strip()
    if not doi:
        match = re.search(r"10\.\d{4,9}/[^\s\"<>]+", raw)
        if match:
            doi = match.group(0).rstrip(".,;)").lower()
    if not arxiv_id:
        match = re.search(r"arxiv:\s*([0-9]{4}\.[0-9]{4,5}(?:v\d+)?)", raw, re.I)
        if match:
            arxiv_id = match.group(1)
    return doi, arxiv_id


def _norm_title_value(title):
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", (title or "").lower())


def _same_record(record, doi, arxiv_id, title, source):
    """判断某条检索结果是否就是目标引用：DOI / arXiv id / 完整标题三选一。"""
    if not isinstance(record, dict):
        return False
    rec_doi = str(record.get("doi") or "").lower()
    if rec_doi.startswith("https://doi.org/"):
        rec_doi = rec_doi[len("https://doi.org/"):]
    if not rec_doi:
        rec_doi = str((record.get("externalIds") or {}).get("DOI") or "").lower()
    if doi and rec_doi and rec_doi == doi:
        return True
    if source == "arxiv":
        rec_arxiv = str(record.get("arxivId") or "")
    else:
        rec_arxiv = str((record.get("externalIds") or {}).get("ArXiv") or "")
    if arxiv_id and rec_arxiv and (
            rec_arxiv.lower().split("v")[0] == arxiv_id.lower().split("v")[0]):
        return True
    if title:
        left, right = _norm_title_value(title), _norm_title_value(record.get("title"))
        if left and right and (left == right or
                               (len(left) >= 20 and (left in right or right in left))):
            return True
    return False


def structured_lookup(reference, per_source=5, include_s2=True,
                      include_author_year=True):
    """对已知引用做确定性结构化检索：DOI/arXiv 直查 → 标题短语 → 作者+年份。

    只用可回指的查询形态，输出逐源逐形态命中；不调参、不做模糊匹配。
    """
    reference = dict(reference or {})
    doi, arxiv_id = _ref_tokens(reference)
    title = str(reference.get("title") or "").strip()
    result = {
        "id": reference.get("id"),
        "identifier": reference.get("identifier"),
        "doi": doi or None,
        "arxivId": arxiv_id or None,
        "canonicalTitle": None,
        "authors": [],
        "year": None,
        "forms": [],
        "sources": {},
        "records": [],
        "found": False,
        "errors": [],
    }

    def collect(form, source, rows):
        for row in rows or []:
            if not isinstance(row, dict):
                continue
            item = dict(row)
            item["matchedForm"] = form
            item["source"] = source
            result["records"].append(item)

    def record(source, form, error, hit):
        row = result["sources"].setdefault(
            source, {"status": "ok", "error": None, "forms": {}})
        if error:
            row["status"] = "unavailable"
            row["error"] = str(error)[:300]
        row["forms"][form] = {"hit": bool(hit)}

    def adopt(record_data, source):
        if not result["canonicalTitle"]:
            result["canonicalTitle"] = record_data.get("title") or None
        if not result["authors"]:
            result["authors"] = list(record_data.get("authors") or [])
        if not result["year"]:
            year = record_data.get("year")
            if not year and source == "arxiv":
                year = (record_data.get("published") or "")[:4]
            result["year"] = year or None

    if doi:
        try:
            work = openalex.get_by_doi(doi)
            error = None
        except Exception as exc:  # noqa: BLE001
            work, error = None, exc
            result["errors"].append("openalex.identifier: %r" % (exc,))
        hit = bool(work and _same_record(work, doi, arxiv_id, title, "openalex"))
        record("openalex", "identifier", error, hit)
        if hit:
            adopt(work, "openalex")
            collect("identifier", "openalex", [work])
    if arxiv_id:
        try:
            entry = arxiv.get_by_id(arxiv_id)
            error = None
        except Exception as exc:  # noqa: BLE001
            entry, error = None, exc
            result["errors"].append("arxiv.identifier: %r" % (exc,))
        hit = bool(entry and _same_record(entry, doi, arxiv_id, title, "arxiv"))
        record("arxiv", "identifier", error, hit)
        if hit:
            adopt(entry, "arxiv")
            collect("identifier", "arxiv", [entry])
    if include_s2 and (doi or arxiv_id):
        paper_id = ("DOI:" + doi) if doi else ("arXiv:" + arxiv_id)
        try:
            paper = semanticscholar.get_paper(paper_id)
            error = None
        except Exception as exc:  # noqa: BLE001
            paper, error = None, exc
            result["errors"].append("semanticscholar.identifier: %r" % (exc,))
        hit = bool(paper and _same_record(paper, doi, arxiv_id, title, "semanticscholar"))
        record("semanticscholar", "identifier", error, hit)
        if hit:
            adopt(paper, "semanticscholar")
            collect("identifier", "semanticscholar", [paper])

    # 标识直查没拿到标题时，退回引用自带标题（若有）做标题短语查询。
    canonical = result["canonicalTitle"] or title
    if canonical:
        try:
            works = openalex.search(canonical, per_page=per_source).get("works") or []
            error = None
        except Exception as exc:  # noqa: BLE001
            works, error = [], exc
            result["errors"].append("openalex.title: %r" % (exc,))
        matched = [row for row in works
                   if _same_record(row, doi, arxiv_id, canonical, "openalex")]
        record("openalex", "title", error, bool(matched))
        collect("title", "openalex", matched)
        try:
            entries = arxiv.search_by_title(
                canonical, max_results=per_source).get("entries") or []
            error = None
        except Exception as exc:  # noqa: BLE001
            entries, error = [], exc
            result["errors"].append("arxiv.title: %r" % (exc,))
        matched = [row for row in entries
                   if _same_record(row, doi, arxiv_id, canonical, "arxiv")]
        record("arxiv", "title", error, bool(matched))
        collect("title", "arxiv", matched)
        if include_s2:
            try:
                papers = semanticscholar.search_papers(
                    canonical, limit=per_source).get("papers") or []
                error = None
            except Exception as exc:  # noqa: BLE001
                papers, error = [], exc
                result["errors"].append("semanticscholar.title: %r" % (exc,))
            matched = [row for row in papers
                       if _same_record(row, doi, arxiv_id, canonical, "semanticscholar")]
            record("semanticscholar", "title", error, bool(matched))
            collect("title", "semanticscholar", matched)

    author = (result["authors"] or [""])[0]
    if include_author_year and author and result["year"]:
        try:
            works = openalex.search_by_author_year(
                author, result["year"], per_page=per_source).get("works") or []
            error = None
        except Exception as exc:  # noqa: BLE001
            works, error = [], exc
            result["errors"].append("openalex.author-year: %r" % (exc,))
        matched = [row for row in works
                   if _same_record(row, doi, arxiv_id, canonical, "openalex")]
        record("openalex", "author-year", error, bool(matched))
        collect("author-year", "openalex", matched)

    result["forms"] = sorted({form for row in result["sources"].values()
                              for form in row["forms"]})
    result["found"] = any(form.get("hit") for row in result["sources"].values()
                          for form in row["forms"].values())
    return result


def find_neighbors_structured(anchors, max_neighbors=8, citation_expansion=True,
                              citation_limit=20, include_s2=False):
    """结构化发现路径：锚点论文的标识/标题/作者+年份 + 一跳引文扩展。

    不依赖主题关键词改写；每条结果标 matchedForm，便于与关键词路径分开计分。
    """
    records = []
    for anchor in anchors or []:
        lookup = structured_lookup(anchor, per_source=max_neighbors,
                                   include_s2=include_s2)
        records.extend(lookup.get("records") or [])
        if not citation_expansion:
            continue
        doi = str(anchor.get("doi") or "").strip()
        if not doi:
            continue
        try:
            work = openalex.get_by_doi(doi)
        except Exception:  # noqa: BLE001 - 引文扩展失败不阻断锚点检索
            work = None
        if not work or not work.get("id"):
            continue
        for function in (citation.forward_citations, citation.backward_references):
            try:
                works = function(work["id"], limit=citation_limit).get("works") or []
            except Exception:  # noqa: BLE001
                continue
            for item in works:
                row = _citation_record(item, work["id"])
                row["matchedForm"] = "citation"
                records.append(row)
    neighbors = _dedup(records)
    ordered = _rotate(neighbors, max_neighbors)
    for index, row in enumerate(ordered, 1):
        row["neighborId"] = "nb-%02d" % index
    return {
        "anchors": len(anchors or []),
        "neighbors": ordered,
        "insufficient": len(ordered) < 3,
        "matchedForms": sorted({row.get("matchedForm") for row in records
                                if row.get("matchedForm")}),
    }


def _rotate(records, max_neighbors):
    groups = {}
    for record in records:
        groups.setdefault(record.get("source"), []).append(record)
    for rows in groups.values():
        rows.sort(key=lambda row: 0 if row.get("abstract") else 1)
    ordered, sources_order = [], sorted(groups, key=lambda name: 0 if name == "openalex" else 1)
    while len(ordered) < max_neighbors and any(groups.values()):
        for name in sources_order:
            if groups.get(name) and len(ordered) < max_neighbors:
                ordered.append(groups[name].pop(0))
    return ordered


def _facet_rerank(client, contribution, neighbors, limit):
    """一次 LLM 调用给候选打四面分；失败返回 degraded，不静默当作已完成。"""
    candidates = neighbors[:max(1, int(limit))]
    if client is None or not candidates:
        return {}, 0, "degraded", {}
    payload = {
        "idea": {
            "problem": contribution.get("problem") or "",
            "method": contribution.get("method") or "",
            "innovation": contribution.get("innovation") or "",
            "facets": contribution.get("facets") or {},
        },
        "neighbors": [{"neighborId": row.get("neighborId"),
                       "title": row.get("title") or "",
                       "abstract": (row.get("abstract") or "")[:400]}
                      for row in candidates],
    }
    try:
        data, usage = client.complete_json(
            RERANK_SYSTEM, json.dumps(payload, ensure_ascii=False), max_tokens=1600)
    except (BridgePending, BridgeTaskFailed, BridgeBudgetExceeded):
        raise
    except Exception:  # noqa: BLE001 - 重排失败沿用轮转排序
        return {}, 0, "degraded", {}
    rows = data.get("scores") if isinstance(data, dict) else None
    scores, clamp = {}, 0
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        neighbor_id = row.get("neighborId")
        if not neighbor_id:
            continue
        values = {}
        for facet in FACET_WEIGHTS:
            try:
                value = float(row.get(facet))
            except (TypeError, ValueError):
                value = 0.0
            if value < 0 or value > 1:
                clamp += 1
            values[facet] = min(1.0, max(0.0, value))
        scores[neighbor_id] = {
            "breakdown": values,
            "score": round(sum(values[facet] * weight
                               for facet, weight in FACET_WEIGHTS.items()), 4),
        }
    status = "ok" if scores else "degraded"
    return scores, clamp, status, usage


def _citation_record(work, seed_work_id):
    return {
        "source": "openalex", "sourceId": work.get("id"), "kind": "paper",
        "title": work.get("title") or "", "year": work.get("year"),
        "venue": work.get("venue") or "", "url": work.get("url"),
        "doi": (work.get("doi") or "").replace("https://doi.org/", ""),
        "abstract": (work.get("abstract") or "")[:1200], "tier": "metadata",
        "matchedQuery": "citation:" + str(seed_work_id),
        "matchedDimension": "citation",
        "discoveredVia": work.get("discoveredVia") or "forward-citation",
        "seedWorkId": work.get("seedWorkId") or seed_work_id,
    }


DISTANCE_LABELS = {
    "near": ("近邻", "目的与机制均匹配"),
    "far": ("远邻", "同法异题，仅机制匹配"),
    "very-far": ("跨域", "仅应用或评测匹配"),
    "unknown": ("未分层", "重排降级或信息不足"),
    "input": ("本地输入", "来自用户导入的本地材料"),
}


def _taxonomy(neighbors):
    """单一分组层：直接复用 A4 的 facet 距离，不再另叠一层排序。"""
    groups = []
    for level in ("near", "far", "very-far", "unknown", "input"):
        rows = [row for row in neighbors if row.get("distance") == level]
        if not rows:
            continue
        label, meaning = DISTANCE_LABELS[level]
        kinds = sorted({row.get("contributionType") or "unknown" for row in rows})
        groups.append({
            "distance": level,
            "label": label,
            "meaning": meaning,
            "count": len(rows),
            "neighborIds": [row.get("neighborId") for row in rows],
            "contributionTypes": kinds,
            "summary": "%s（%s）%d 条；类型：%s" % (
                label, meaning, len(rows), "、".join(kinds)),
        })
    return groups


def _distance(row):
    """按 facet 匹配模式分层；重排降级时无法判定，如实标 unknown。"""
    if row.get("discoveredVia") == "input":
        return "input"
    breakdown = row.get("facetBreakdown") or {}
    if not breakdown:
        return "unknown"
    purpose = float(breakdown.get("purpose") or 0)
    mechanism = float(breakdown.get("mechanism") or 0)
    evaluation = float(breakdown.get("evaluation") or 0)
    application = float(breakdown.get("application") or 0)
    if purpose >= 0.5 and mechanism >= 0.5:
        return "near"
    if mechanism >= 0.5:
        return "far"
    if application >= 0.5 or evaluation >= 0.5:
        return "very-far"
    return "unknown"


def find_neighbors_v2(contribution, max_neighbors=8, client=None, domain_document=None,
                      max_queries=2, per_dim=1, rerank_limit=12, queries=None,
                      expand_degraded=False, citation_expansion=False,
                      citation_seeds=2, citation_limit=10):
    """贡献结构匹配检索（A1/A2/A4）。

    小流量默认值：最多 2 条检索式、每维 1 条、只对前 12 条做 facet 重排。
    旧入口 find_neighbors 保持原样，不受本函数影响。
    """
    base = str(contribution.get("problem") or "").strip()
    if not base:
        return {"query": "", "queries": [], "sources": [], "neighbors": [],
                "insufficient": True, "searchV2": True, "rerankStatus": "not-run",
                "clampCount": 0, "expandDegraded": True, "rerankUsage": {},
                "citationExpansion": {"hops": 0, "seedWorkIds": [],
                                      "forwardCount": 0, "backwardCount": 0,
                                      "degraded": False}}
    expand_usage = {}
    if queries is None:
        queries, expand_degraded, expand_usage = query_expand.expand(
            client, contribution, domain_document, per_dim=per_dim, max_queries=max_queries)
    queries = list(queries or [])[:max(1, int(max_queries))]
    if not queries:
        queries = [{"text": base, "dimension": "base", "origin": "input"}]

    records, source_rows = [], []
    for index, item in enumerate(queries):
        found, rows = _search_once(str(item.get("text") or ""), max_neighbors,
                                   include_code=(index == 0))
        for record in found:
            record["matchedQuery"] = item.get("text")
            record["matchedDimension"] = item.get("dimension")
            record["discoveredVia"] = "search"
        records.extend(found)
        source_rows.extend(rows)

    neighbors = _dedup(records)
    citation_summary = {"hops": 0, "seedWorkIds": [], "forwardCount": 0,
                        "backwardCount": 0, "degraded": False}
    if citation_expansion:
        seed_pool = _rotate(neighbors, max_neighbors)
        seeds = [row for row in seed_pool
                 if row.get("source") == "openalex" and row.get("sourceId")
                 and row.get("kind") == "paper"][:max(0, int(citation_seeds))]
        extra = []
        for seed in seeds:
            work_id = seed.get("sourceId")
            citation_summary["seedWorkIds"].append(work_id)
            for kind, function in (("forward", citation.forward_citations),
                                   ("backward", citation.backward_references)):
                try:
                    payload = function(work_id, limit=citation_limit)
                except Exception:  # noqa: BLE001 - 引文扩展失败不阻断检索
                    citation_summary["degraded"] = True
                    continue
                works = payload.get("works") or []
                citation_summary[kind + "Count"] += len(works)
                extra.extend(_citation_record(work, work_id) for work in works)
        if seeds:
            citation_summary["hops"] = 1
        neighbors = _dedup(neighbors + extra)

    ordered = _rotate(neighbors, max_neighbors)
    for index, row in enumerate(ordered, 1):
        row["neighborId"] = "nb-%02d" % index
    scores, clamp, status, rerank_usage = _facet_rerank(
        client, contribution, ordered, rerank_limit)
    if scores:
        ordered.sort(key=lambda row: -scores.get(row["neighborId"], {}).get("score", 0.0))
    selected = ordered[:max_neighbors]
    for row in selected:
        score = scores.get(row.get("neighborId")) or {}
        row["facetScore"] = score.get("score", 0.0)
        row["facetBreakdown"] = score.get("breakdown") or {}
        row["expandDimensions"] = row.get("matchedDimension") or ""
        row["distance"] = _distance(row)
        row["contributionType"] = row.get("kind") or "unknown"
    for index, row in enumerate(selected, 1):
        row["neighborId"] = "nb-%02d" % index
    taxonomy = _taxonomy(selected)
    return {
        "query": base,
        "queries": [item.get("text") for item in queries],
        "queryDetails": queries,
        "sources": _merge_sources(source_rows),
        "neighbors": selected,
        "insufficient": len(selected) < 3,
        "searchV2": True,
        "rerankStatus": status,
        "clampCount": clamp,
        "expandDegraded": bool(expand_degraded),
        "expandUsage": expand_usage,
        "rerankUsage": rerank_usage,
        "citationExpansion": citation_summary,
        "taxonomy": taxonomy,
    }
