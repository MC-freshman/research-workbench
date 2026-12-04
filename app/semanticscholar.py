"""Semantic Scholar Graph API 适配器：带 key 时 1 RPS 保底，429 指数退避。"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .llm import load_env

API = "https://api.semanticscholar.org/graph/v1"
DEFAULT_FIELDS = ("title,abstract,year,venue,authors,externalIds,citationCount,url,openAccessPdf")
_last_call = [0.0]


class S2Error(Exception):
    pass


def _headers():
    env = load_env()
    headers = {"User-Agent": "research-workbench/0.2"}
    key = env.get("SEMANTIC_SCHOLAR_API_KEY")
    if key:
        headers["x-api-key"] = key
    return headers


def _throttle(min_interval=1.05):
    now = time.time()
    wait = min_interval - (now - _last_call[0])
    if wait > 0:
        time.sleep(wait)
    _last_call[0] = time.time()


def _get(path, params, retries=3, timeout=60):
    url = API + path + "?" + urllib.parse.urlencode(params)
    last_error = None
    for attempt in range(retries + 1):
        _throttle()
        request = urllib.request.Request(url, headers=_headers())
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:200]
            except Exception:  # noqa: BLE001
                pass
            last_error = "HTTP %s %s" % (exc.code, detail)
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(2 ** attempt * 2)
                continue
            raise S2Error(last_error) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            last_error = repr(exc)[:200]
            if attempt < retries:
                time.sleep(2 ** attempt * 2)
                continue
            raise S2Error(last_error) from exc
    raise S2Error(last_error or "unknown Semantic Scholar failure")


def _normalize(paper):
    return {
        "paperId": paper.get("paperId"),
        "title": paper.get("title") or "",
        "abstract": paper.get("abstract") or "",
        "year": paper.get("year"),
        "venue": paper.get("venue") or "",
        "authors": [author.get("name", "") for author in (paper.get("authors") or [])][:20],
        "externalIds": paper.get("externalIds") or {},
        "citationCount": paper.get("citationCount"),
        "url": paper.get("url"),
        "openAccessPdf": (paper.get("openAccessPdf") or {}).get("url"),
    }


def search_papers(query, limit=10, fields=DEFAULT_FIELDS):
    payload = _get("/paper/search", {"query": query, "limit": max(1, min(int(limit), 100)),
                                     "fields": fields})
    return {"total": payload.get("total"),
            "papers": [_normalize(item) for item in (payload.get("data") or [])]}


def get_paper(paper_id, fields=DEFAULT_FIELDS):
    payload = _get("/paper/" + urllib.parse.quote(str(paper_id)), {"fields": fields})
    return _normalize(payload)
