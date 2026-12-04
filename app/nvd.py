"""NVD CVE API 2.0 适配器：生产漏洞证据（有 key 时 50 请求/30 秒）。"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .llm import load_env

API = "https://services.nvd.nist.gov/rest/json/cves/2.0"
USER_AGENT = "research-workbench/0.2"
_last_call = [0.0]


class NvdError(Exception):
    pass


def _throttle(has_key):
    interval = 0.7 if has_key else 6.5
    wait = interval - (time.time() - _last_call[0])
    if wait > 0:
        time.sleep(wait)
    _last_call[0] = time.time()


def _severity(cve):
    metrics = cve.get("metrics") or {}
    for key in ("cvssMetricV31", "cvssMetricV30", "cvssMetricV2"):
        rows = metrics.get(key) or []
        if rows:
            data = rows[0].get("cvssData") or {}
            return (data.get("baseSeverity") or rows[0].get("baseSeverity") or "unknown"), data.get("baseScore")
    return "unknown", None


def _normalize(cve):
    descriptions = cve.get("descriptions") or []
    text = next((item.get("value") for item in descriptions if item.get("lang") == "en"), "")
    severity, score = _severity(cve)
    cwes = []
    for weakness in cve.get("weaknesses") or []:
        for desc in weakness.get("description") or []:
            if desc.get("value"):
                cwes.append(desc["value"])
    return {
        "id": cve.get("id"),
        "description": (text or "")[:1500],
        "published": cve.get("published"),
        "severity": severity,
        "score": score,
        "cwes": sorted(set(cwes))[:10],
        "url": "https://nvd.nist.gov/vuln/detail/" + str(cve.get("id")),
    }


def search(keyword, results_per_page=3, timeout=60):
    env = load_env()
    key = env.get("NVD_API_KEY")
    params = {"keywordSearch": keyword, "resultsPerPage": str(max(1, min(int(results_per_page), 20)))}
    url = API + "?" + urllib.parse.urlencode(params)
    headers = {"User-Agent": USER_AGENT}
    if key:
        headers["apiKey"] = key
    _throttle(bool(key))
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        raise NvdError("HTTP %s %s" % (exc.code, exc.read().decode("utf-8", "replace")[:200])) from exc
    except Exception as exc:  # noqa: BLE001
        raise NvdError("NVD request failed: %r" % (exc,)) from exc
    items = []
    for row in payload.get("vulnerabilities") or []:
        cve = row.get("cve") or {}
        if cve.get("id"):
            items.append(_normalize(cve))
    return {"total": payload.get("totalResults"), "items": items, "url": url}
