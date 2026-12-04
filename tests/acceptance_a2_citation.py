#!/usr/bin/env python3
"""A2：对 1 个种子 DOI 执行引文一跳扩展（前向/后向），记录限流与降级。

零 LLM；直接调用 ``--citation-expansion`` 背后的 citation 适配器。
默认种子 DOI 取 b99 最直接相关论文（Controls That Cannot Fail）。
"""
import argparse
import json
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import citation, openalex  # noqa: E402

DEFAULT_DOI = "10.5281/zenodo.23306738"
OUT_DIR = ROOT / "docs" / "a1a2-20261205"


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _redact(url):
    """审计报告不入库凭据：隐去 api_key / mailto。"""
    if not url:
        return url
    parsed = urllib.parse.urlsplit(str(url))
    pairs = [(key, "<redacted>") if key in ("api_key", "mailto") else (key, value)
             for key, value in urllib.parse.parse_qsl(parsed.query)]
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path,
                                    urllib.parse.urlencode(pairs), parsed.fragment))


def resolve(doi):
    bare = doi.strip().replace("https://doi.org/", "")
    started = time.time()
    payload = openalex._get(openalex.API + "/doi:" + urllib.parse.quote(bare, safe="/"))
    work = openalex._normalize(payload)
    return {"doi": bare, "workId": work["id"], "title": work["title"],
            "seconds": round(time.time() - started, 3)}


def main(argv=None):
    parser = argparse.ArgumentParser(description="A2 引文扩展验收")
    parser.add_argument("--doi", default=DEFAULT_DOI)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.dry_run:
        print(json.dumps({"dryRun": True, "doi": args.doi,
                          "estimatedHttpCalls": 4,
                          "note": "解析 DOI 1 次；前向 1 次；后向 1 次（种子元数据）+ 1 次批量元数据"},
                         ensure_ascii=False, indent=1))
        return 0
    report = {"checkedAt": _now(), "seed": None, "forward": None, "backward": None,
              "degraded": False, "errors": []}
    try:
        report["seed"] = resolve(args.doi)
    except Exception as exc:  # noqa: BLE001
        report["degraded"] = True
        report["errors"].append({"stage": "resolve", "error": repr(exc)[:300]})
        _write(report)
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 1
    work_id = report["seed"]["workId"]
    for name, function in (("forward", citation.forward_citations),
                           ("backward", citation.backward_references)):
        started = time.time()
        try:
            payload = function(work_id, limit=args.limit)
            report[name] = {"count": len(payload.get("works") or []),
                            "seconds": round(time.time() - started, 3),
                            "url": _redact(payload.get("url")),
                            "titles": [row.get("title") for row in
                                       (payload.get("works") or [])[:10]]}
        except Exception as exc:  # noqa: BLE001
            report["degraded"] = True
            report[name] = {"count": None, "seconds": round(time.time() - started, 3)}
            report["errors"].append({"stage": name, "error": repr(exc)[:300]})
    _write(report)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


def _write(report):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "a2-citation.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8", newline="\n")


if __name__ == "__main__":
    sys.exit(main())
