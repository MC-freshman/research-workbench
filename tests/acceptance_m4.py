#!/usr/bin/env python3
"""M4 独立验收脚本（审计侧用例，不改实现）。

覆盖：报告查看、两个人工确认点、论文交接包、真实项目回读、凭据纪律与回归。
用法：python tests/acceptance_m4.py
"""
import hashlib
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import prereg  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.server import Handler, build_api  # noqa: E402
from app.store import ProjectStore  # noqa: E402

PY = sys.executable
RESULTS = []
ACCESSED = "2026-12-03T00:00:00Z"


def record(acceptance_id, ok, detail):
    RESULTS.append({"id": acceptance_id, "pass": bool(ok), "detail": str(detail)[:300]})


def call(port, method, path, body=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    payload = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if payload else {}
    connection.request(method, path, body=payload, headers=headers)
    response = connection.getresponse()
    raw = response.read()
    connection.close()
    try:
        parsed = json.loads(raw)
    except ValueError:
        parsed = raw
    return response.status, parsed


def gap_payload():
    return {
        "statement": "提示注入防御缺少可验证的来源约束。",
        "regionType": "uncovered",
        "confidence": 0.5,
        "searchBoundary": {"queries": ["prompt injection defense"], "databases": ["arxiv"],
                           "accessedAt": ACCESSED},
        "scores": {"novelty": 0.5, "feasibility": 0.5, "impact": 0.5, "evidenceStrength": 0.3},
        "priority": 50,
        "status": "candidate",
    }


def candidate_payload(gap_id):
    return {
        "gapId": gap_id, "problemStatement": "为工具调用增加来源约束。",
        "contributionType": "method", "falsifiableHypothesis": "引入来源约束可降低注入成功率。",
        "successCriteria": ["攻击成功率下降 30%"], "failureCriteria": ["攻击成功率无变化"],
        "ccfTarget": {"minRank": "B", "venues": ["USENIX Security"], "rationale": "系统安全",
                      "catalogId": "ccf-seed", "catalogVersion": "7th-seed"},
        "status": "screened",
    }


def experiment_payload(candidate_id, state, project_dir):
    design = {"baseline": "无约束基线", "treatment": "来源约束", "metrics": ["攻击成功率"],
              "stoppingRule": "单轮 200 样本"}
    result = {"state": state, "summary": "验收状态：" + state}
    if state != "not-run":
        document = {
            "schema": "research-metrics/v1", "experimentId": "exp-acceptance",
            "designSha256": prereg.design_sha256(design),
            "startedAt": ACCESSED, "finishedAt": ACCESSED,
            "environment": {"codeSha256": "a" * 64, "dataSha256": "b" * 64},
            "runs": [{"arm": "strict", "repeat": 1, "exitCode": 0, "values": {}}],
            "aggregates": {},
        }
        path = project_dir / "experiments" / "run-test" / "metrics.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document), encoding="utf-8")
        result.update({"hypothesis": "supported", "metricsPath": str(path),
                       "metricsSha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    return {
        "candidateId": candidate_id,
        "design": design,
        "sandbox": {"isolation": "local-restricted-process(not-a-security-boundary)",
                    "permissions": "read-only project copy",
                    "authorizedBy": "user:test" if state != "not-run" else "none",
                    "authorizedAt": ACCESSED},
        "result": result,
    }


def decision_payload(candidate_id, experiment_id, verdict):
    return {"candidateId": candidate_id, "experimentId": experiment_id,
            "verdict": verdict, "rationale": "验收决策"}


def create(port, project_id, entity_type, payload):
    status, record_row = call(port, "POST",
                              "/api/projects/%s/entities/%s" % (project_id, entity_type), payload)
    return status, record_row


def main():
    tmp = tempfile.TemporaryDirectory()
    data_dir = Path(tmp.name)
    try:
        Handler.api = build_api(data_dir)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            # M4-01 工作台静态视图
            status, html = call(port, "GET", "/")
            html_text = html.decode("utf-8") if isinstance(html, bytes) else str(html)
            status_js, js = call(port, "GET", "/app.js")
            js_text = js.decode("utf-8") if isinstance(js, bytes) else str(js)
            tokens = ["flow-panel", "reports-panel", "export-handoff", "确认点"]
            js_tokens = ["/reports", "confirmations/gap", "confirmations/decision", "handoff"]
            record("M4-01", status == 200 and status_js == 200
                   and all(token in html_text for token in tokens)
                   and all(token in js_text for token in js_tokens),
                   "html=%d js=%d" % (status, status_js))

            status, project = call(port, "POST", "/api/projects", {"name": "M4 验收项目"})
            project_id = project["id"]

            # M4-02 报告列表与读取
            reports_dir = data_dir / project_id / "reports"
            reports_dir.mkdir(parents=True)
            (reports_dir / "stage1-20261203-000000.md").write_text("# 阶段一\n证据\n", encoding="utf-8")
            (reports_dir / "stage2-20261203-000001.json").write_text('{"ok": true}\n', encoding="utf-8")
            status, listing = call(port, "GET", "/api/projects/%s/reports" % project_id)
            status_read, report = call(
                port, "GET", "/api/projects/%s/reports/stage1-20261203-000000.md" % project_id)
            record("M4-02", status == 200 and status_read == 200
                   and len(listing.get("reports", [])) == 2
                   and "阶段一" in report.get("content", "") and len(report.get("sha256", "")) == 64,
                   "reports=%d" % len(listing.get("reports", [])))

            # 构造 fixture
            _, gap = create(port, project_id, "gap", gap_payload())
            _, candidate = create(port, project_id, "candidate", candidate_payload(gap["id"]))
            _, paper = create(port, project_id, "paper", {
                "title": "Prompt Injection Defense", "sourceId": "src-1234abcd",
                "ccfRank": "unknown", "paperType": "unknown",
                "fullTextStatus": "metadata-only", "peerReviewed": False})
            _, claim = create(port, project_id, "claim", {
                "paperId": paper["id"], "text": "现有防御缺少来源约束。", "kind": "limitation",
                "status": "unverified", "spanIds": ["spn-aaaaaaaa"]})
            create(port, project_id, "evidence_span", {
                "id": "spn-aaaaaaaa", "claimId": claim["id"], "locator": {"page": 3},
                "quote": "existing defenses lack provenance", "sourceSha256": "a" * 64,
                "verified": True, "verifier": "test"})
            _, not_run = create(port, project_id, "experiment",
                                experiment_payload(candidate["id"], "not-run",
                                                   data_dir / project_id))
            _, blocked = create(port, project_id, "decision",
                                decision_payload(candidate["id"], not_run["id"], "augment"))

            # M4-03 确认点 1：空白确认
            status, confirmed = call(port, "POST", "/api/projects/%s/confirmations/gap" % project_id,
                                     {"gapId": gap["id"], "decision": "approve", "note": "值得验证"})
            record("M4-03", status == 200 and confirmed.get("status") == "approved"
                   and "值得验证" in (confirmed.get("gap", {}).get("payload", {}).get("notes") or ""),
                   "status=%s" % confirmed.get("status"))

            # M4-04 确认点 2 护栏：not-run 不得确认继续
            status, payload = call(port, "POST",
                                   "/api/projects/%s/confirmations/decision" % project_id,
                                   {"decisionId": blocked["id"], "verdict": "proceed"})
            record("M4-04", status == 409 and payload.get("error", {}).get("code") == "CONFLICT",
                   "status=%s" % status)

            # M4-05 实验通过后允许确认继续
            _, passed = create(port, project_id, "experiment",
                               experiment_payload(candidate["id"], "passed",
                                                  data_dir / project_id))
            _, decision = create(port, project_id, "decision",
                                 decision_payload(candidate["id"], passed["id"], "augment"))
            status, confirmed = call(port, "POST",
                                     "/api/projects/%s/confirmations/decision" % project_id,
                                     {"decisionId": decision["id"], "verdict": "proceed",
                                      "note": "通过，继续写作"})
            approvals = confirmed.get("decision", {}).get("payload", {}).get("approvals", [])
            record("M4-05", status == 200 and confirmed.get("verdict") == "proceed"
                   and approvals and approvals[-1].get("by") == "user:workbench",
                   "approvals=%d" % len(approvals))

            # M4-06 非 proceed 决策不得导出
            status, payload = call(port, "POST", "/api/projects/%s/handoff" % project_id,
                                   {"decisionId": blocked["id"]})
            record("M4-06", status == 409, "status=%s" % status)

            # M4-07 论文交接包
            status, exported = call(port, "POST", "/api/projects/%s/handoff" % project_id,
                                    {"decisionId": decision["id"]})
            bundle_path = Path(exported.get("path", ""))
            bundle = json.loads(bundle_path.read_text(encoding="utf-8")) if bundle_path.is_file() else {}
            record("M4-07", status == 201 and bundle.get("schema") == "research-paper-handoff/v1"
                   and bundle.get("target") == "paper-author"
                   and len(bundle.get("bundleSha256", "")) == 64
                   and bundle.get("decision", {}).get("id") == decision["id"],
                   "path=%s" % bundle_path.name)

            # M4-08 CLI 交接（无确认拒绝 / 有确认导出）
            env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
                       PYTHONDONTWRITEBYTECODE="1")
            base_cmd = [PY, "-B", str(ROOT / "entry.py"), "--data-dir", str(data_dir),
                        "handoff", "--project", project_id, "--decision", decision["id"]]
            denied = subprocess.run(base_cmd, cwd=str(ROOT), capture_output=True, text=True,
                                    encoding="utf-8", env=env)
            allowed = subprocess.run(base_cmd + ["--confirm-continue"], cwd=str(ROOT),
                                     capture_output=True, text=True, encoding="utf-8", env=env)
            try:
                allowed_payload = json.loads(allowed.stdout or "{}")
            except ValueError:
                allowed_payload = {}
            record("M4-08", denied.returncode == 2 and "NEED_CONFIRMATION" in (denied.stdout or "")
                   and allowed.returncode == 0
                   and Path(allowed_payload.get("handoffPath", "")).is_file(),
                   "denied=%s allowed=%s" % (denied.returncode, allowed.returncode))

            # M4-08b 论文大纲生成（浏览器/API）
            status, outline = call(port, "POST", "/api/projects/%s/outline" % project_id,
                                   {"decisionId": decision["id"]})
            outline_path = Path(outline.get("path", ""))
            outline_text = (outline_path.read_text(encoding="utf-8")
                            if outline_path.is_file() else "")
            record("M4-08b", status == 201 and outline_path.is_file()
                   and "# 论文大纲" in outline_text
                   and "## 2 相关工作" in outline_text
                   and "## 证据映射" in outline_text
                   and outline.get("counts", {}).get("claims") == 1,
                   "path=%s" % outline_path.name)

            # M4-09 证据可回溯与口径
            claims = bundle.get("evidence", {}).get("claims", [])
            papers = bundle.get("evidence", {}).get("papers", [])
            traceable = all(row.get("spans") for row in claims) and all(
                row.get("fullTextStatus") in ("parsed", "metadata-only", "missing") for row in papers)
            record("M4-09", traceable and bundle.get("checks", {}).get("metadataOnlyPapers") == 1
                   and any("provisional" in caveat for caveat in bundle.get("caveats", [])),
                   "claims=%d papers=%d" % (len(claims), len(papers)))

            # M4-10 真实项目回读（工作区 projects/）
            real_store = ProjectStore(ROOT / "projects", ContractSet(ROOT / "contracts"))
            with_reports = []
            for item in real_store.list_projects():
                rows = real_store.list_reports(item["id"])
                if rows:
                    with_reports.append({"id": item["id"],
                                         "kinds": sorted({row["kind"] for row in rows})})
            both = [row for row in with_reports if {"stage1", "stage2"} <= set(row["kinds"])]
            readback = False
            if with_reports:
                sample = real_store.list_reports(with_reports[0]["id"])[0]
                readback = bool(real_store.read_report(with_reports[0]["id"], sample["name"])["content"])
            record("M4-10", len(with_reports) >= 2 and bool(both) and readback,
                   "projects=%d both=%s" % (len(with_reports), [row["id"] for row in both]))

            # M4-11 凭据不外泄
            env_values = []
            env_path = ROOT / ".env"
            if env_path.is_file():
                for line in env_path.read_text(encoding="utf-8").splitlines():
                    if "=" in line and not line.strip().startswith("#"):
                        value = line.split("=", 1)[1].strip()
                        if len(value) >= 12:
                            env_values.append(value)
            text = json.dumps(bundle, ensure_ascii=False) + bundle_path.read_text(encoding="utf-8")
            leaked = [value for value in env_values if value in text]
            record("M4-11", not leaked, "leaked=%d" % len(leaked))

            # M4-12 回归
            suite = subprocess.run([PY, "-B", "-m", "unittest", "discover", "-s", "tests"],
                                   cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")
            output = (suite.stdout or "") + (suite.stderr or "")
            ran = next((line for line in output.splitlines() if line.startswith("Ran ")), "")
            count = int(ran.split()[1]) if ran else 0
            record("M4-12", suite.returncode == 0 and count >= 80, "tests=%d" % count)
        finally:
            server.shutdown()
            server.server_close()
    finally:
        tmp.cleanup()

    passed = sum(1 for row in RESULTS if row["pass"])
    failed = len(RESULTS) - passed
    print(json.dumps({"acceptance": RESULTS, "passed": passed, "failed": failed},
                     ensure_ascii=False, indent=1))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
