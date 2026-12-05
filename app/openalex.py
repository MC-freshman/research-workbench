"""OpenAlex 检索适配器（免费 key 可选）。"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request

from .llm import load_env

API = "https://api.openalex.org/works"
USER_AGENT = "research-workbench/0.2"


class OpenAlexError(Exception):
    pass


def abstract_from_inverted_index(index):
    """OpenAlex 的摘要以“词 → 位置”倒排索引给出，这里还原成文本。"""
    if not isinstance(index, dict):
        return ""
    positions = []
    for word, places in index.items():
        for place in places or []:
            positions.append((place, word))
    positions.sort()
    return " ".join(word for _, word in positions)


def _get(url, timeout=30):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read())
    except Exception as exc:  # noqa: BLE001
        raise OpenAlexError("OpenAlex request failed: %r" % (exc,)) from exc


def _normalize(item):
    location = item.get("primary_location") or {}
    source = location.get("source") or {}
    return {
        "id": (item.get("id") or "").rsplit("/", 1)[-1],
        "doi": item.get("doi"),
        "title": item.get("title") or item.get("display_name") or "",
        "year": item.get("publication_year"),
        "citedBy": item.get("cited_by_count"),
        "type": item.get("type"),
        "venue": source.get("display_name") or "",
        "url": item.get("doi") or item.get("id"),
        "authors": [row.get("author", {}).get("display_name", "")
                    for row in (item.get("authorships") or [])][:20],
        "abstract": abstract_from_inverted_index(item.get("abstract_inverted_index")),
    }


def search(query, per_page=10, api_key=None, mailto=None):
    env = load_env()
    params = {"search": query, "per-page": str(max(1, min(int(per_page), 50)))}
    key = api_key or env.get("OPENALEX_API_KEY")
    if key:
        params["api_key"] = key
    if mailto or env.get("OPENALEX_MAILTO"):
        params["mailto"] = mailto or env["OPENALEX_MAILTO"]
    url = API + "?" + urllib.parse.urlencode(params)
    payload = _get(url)
    works = [_normalize(item) for item in (payload.get("results") or [])]
    return {"url": url, "count": (payload.get("meta") or {}).get("count"), "works": works}


def get_by_doi(doi, timeout=30):
    """按 DOI 直查单条作品（结构化查询的一支）；不存在返回 None。"""
    doi = str(doi or "").strip()
    if not doi:
        return None
    url = API + "?" + urllib.parse.urlencode({"filter": "doi:" + doi, "per-page": "1"})
    payload = _get(url, timeout=timeout)
    works = [_normalize(item) for item in (payload.get("results") or [])]
    return works[0] if works else None


def search_by_author_year(author, year=None, per_page=10, timeout=30):
    """按作者名 + 年份过滤检索（结构化查询的一支）。"""
    author = str(author or "").strip()
    if not author:
        return {"works": []}
    filters = ["raw_author_name.search:" + author]
    if year:
        try:
            filters.append("publication_year:" + str(int(year)))
        except (TypeError, ValueError):
            pass
    params = {"filter": ",".join(filters),
              "per-page": str(max(1, min(int(per_page), 50)))}
    url = API + "?" + urllib.parse.urlencode(params)
    payload = _get(url, timeout=timeout)
    return {"works": [_normalize(item) for item in (payload.get("results") or [])]}
