"""阶段二 · 多源最近邻：OpenAlex / arXiv / GitHub / Semantic Scholar，去重并逐源记录状态。"""
from __future__ import annotations

import re

from . import arxiv, github, nvd, openalex, semanticscholar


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
            return {"source": name, "status": "error", "error": repr(exc)[:300]}

    def add(source_row):
        sources.append({key: source_row.get(key) for key in ("source", "status", "error")})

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
              "error": s2.get("error")}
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
