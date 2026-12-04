"""GitHub 只读适配器：代码/仓库撞题查重与安全公告。"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request

from .llm import load_env

API = "https://api.github.com"


class GitHubError(Exception):
    pass


def _headers():
    env = load_env()
    token = env.get("GITHUB_TOKEN")
    if not token:
        raise GitHubError("GITHUB_TOKEN is missing (project .env)")
    return {
        "Accept": "application/vnd.github+json",
        "Authorization": "Bearer " + token,
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "research-workbench/0.2",
    }


def _get(path, params=None):
    url = API + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers=_headers())
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:  # noqa: BLE001
            pass
        raise GitHubError("HTTP %s %s" % (exc.code, detail)) from exc
    except Exception as exc:  # noqa: BLE001
        raise GitHubError("GitHub request failed: %r" % (exc,)) from exc


def search_code(query, per_page=5):
    payload = _get("/search/code", {"q": query, "per_page": max(1, min(int(per_page), 30))})
    items = []
    for item in payload.get("items") or []:
        repository = item.get("repository") or {}
        items.append({
            "name": item.get("name"),
            "path": item.get("path"),
            "repo": repository.get("full_name"),
            "url": item.get("html_url"),
            "score": item.get("score"),
        })
    return {"total": payload.get("total_count"), "items": items}


def search_repositories(query, per_page=5):
    payload = _get("/search/repositories", {"q": query, "per_page": max(1, min(int(per_page), 30))})
    items = []
    for item in payload.get("items") or []:
        items.append({
            "fullName": item.get("full_name"),
            "description": (item.get("description") or "")[:300],
            "stars": item.get("stargazers_count"),
            "url": item.get("html_url"),
            "updatedAt": item.get("updated_at"),
        })
    return {"total": payload.get("total_count"), "items": items}


def advisories(per_page=5, ecosystem=None):
    params = {"per_page": max(1, min(int(per_page), 50))}
    if ecosystem:
        params["ecosystem"] = ecosystem
    payload = _get("/advisories", params)
    items = []
    for item in payload if isinstance(payload, list) else []:
        items.append({
            "ghsaId": item.get("ghsa_id"),
            "cveId": item.get("cve_id"),
            "summary": (item.get("summary") or "")[:300],
            "severity": item.get("severity"),
            "publishedAt": item.get("published_at"),
            "url": item.get("html_url"),
        })
    return {"items": items}
