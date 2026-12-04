"""Semantic Scholar Graph API 适配器：带 key 时 1 RPS 保底，429 有限重试并留痕。"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

from .llm import load_env

API = "https://api.semanticscholar.org/graph/v1"
DEFAULT_FIELDS = ("title,abstract,year,venue,authors,externalIds,citationCount,url,openAccessPdf")
_last_call = [0.0]


class S2Error(Exception):
    def __init__(self, message, attempts=0, status=None, retried=False):
        super().__init__(message)
        self.attempts = int(attempts)
        self.status = status
        self.retried = bool(retried)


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


def _retry_limit(default=3):
    try:
        return max(0, min(int(os.environ.get("S2_MAX_RETRIES", default)), 5))
    except ValueError:
        return default


def _retry_delay(exc, attempt):
    raw = ""
    try:
        raw = exc.headers.get("Retry-After") or ""
    except Exception:  # noqa: BLE001
        pass
    try:
        hinted = float(raw)
    except (TypeError, ValueError):
        hinted = 0.0
    # 上限 10s，避免一条查询把整次协议拖死；仍保留指数退避。
    return min(max(hinted, float(2 ** attempt * 2)), 10.0)


def _get(path, params, retries=None, timeout=60):
    url = API + path + "?" + urllib.parse.urlencode(params)
    limit = _retry_limit() if retries is None else max(0, int(retries))
    attempts = 0
    last_error = None
    last_status = None
    for attempt in range(limit + 1):
        attempts += 1
        _throttle()
        request = urllib.request.Request(url, headers=_headers())
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            last_status = exc.code
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:200]
            except Exception:  # noqa: BLE001
                pass
            last_error = "HTTP %s %s" % (exc.code, detail)
            if exc.code in (429, 500, 502, 503, 504) and attempt < limit:
                time.sleep(_retry_delay(exc, attempt))
                continue
            raise S2Error(last_error, attempts=attempts, status=exc.code,
                          retried=attempts > 1) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            last_error = repr(exc)[:200]
            if attempt < limit:
                time.sleep(min(float(2 ** attempt * 2), 10.0))
                continue
            raise S2Error(last_error, attempts=attempts, status=last_status,
                          retried=attempts > 1) from exc
    raise S2Error(last_error or "unknown Semantic Scholar failure", attempts=attempts,
                  status=last_status, retried=attempts > 1)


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
