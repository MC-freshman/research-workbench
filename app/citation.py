"""引文网络一跳扩展（A3）：OpenAlex 前向引用与后向参考。

只做一跳；调用失败返回 degraded，不伪造结果。
"""
from __future__ import annotations

import urllib.parse

from . import openalex

API = openalex.API


class CitationError(Exception):
    pass


def _bare_id(work_id):
    value = str(work_id or "").strip()
    if not value:
        raise CitationError("work id is required")
    return value.rsplit("/", 1)[-1]


def _params(limit):
    params = {"per-page": str(max(1, min(int(limit), 50)))}
    env = openalex.load_env()
    if env.get("OPENALEX_MAILTO"):
        params["mailto"] = env["OPENALEX_MAILTO"]
    if env.get("OPENALEX_API_KEY"):
        params["api_key"] = env["OPENALEX_API_KEY"]
    return params


def forward_citations(work_id, limit=20):
    """谁引了它：filter=cites:<workId>。"""
    params = _params(limit)
    params["filter"] = "cites:" + _bare_id(work_id)
    url = API + "?" + urllib.parse.urlencode(params)
    payload = openalex._get(url)
    works = [openalex._normalize(item) for item in (payload.get("results") or [])]
    for work in works:
        work["discoveredVia"] = "forward-citation"
        work["seedWorkId"] = _bare_id(work_id)
    return {"workId": _bare_id(work_id), "works": works, "url": url}


def backward_references(work_id, limit=20):
    """它引了谁：读 referenced_works 后再批量取元数据。"""
    bare = _bare_id(work_id)
    seed = openalex._get(API + "/" + bare)
    referenced = [str(item).rsplit("/", 1)[-1]
                  for item in (seed.get("referenced_works") or [])][:max(1, int(limit))]
    if not referenced:
        return {"workId": bare, "works": [], "url": API + "/" + bare}
    params = _params(limit)
    params["filter"] = "openalex_id:" + "|".join(referenced)
    url = API + "?" + urllib.parse.urlencode(params)
    payload = openalex._get(url)
    works = [openalex._normalize(item) for item in (payload.get("results") or [])]
    for work in works:
        work["discoveredVia"] = "backward-reference"
        work["seedWorkId"] = bare
    return {"workId": bare, "works": works, "url": url}
