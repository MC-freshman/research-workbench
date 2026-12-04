#!/usr/bin/env python3
"""M1 独立验收脚本（审计侧用例，不改实现）。

逐条执行 SPEC 的 14 条验收，输出 JSON：{"acceptance": [...], "passed": n, "failed": m}。
用法：python tests/acceptance_m1.py
"""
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

from app.server import Handler, build_api  # noqa: E402

RESULTS = []
PY = sys.executable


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


def run_cli(*args, data_dir):
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    done = subprocess.run([PY, "-B", str(ROOT / "entry.py"), "--data-dir", str(data_dir)] + list(args),
                          cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", env=env)
    return done.returncode, done.stdout, done.stderr


def main():
    tmp = tempfile.TemporaryDirectory()
    data_dir = Path(tmp.name)
    try:
        # M1-01 一键启动与健康检查
        done = subprocess.run([PY, "-B", str(ROOT / "run.py"), "--check", "--data-dir", str(data_dir)],
                              cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8",
                              env=dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1"))
        check = json.loads(done.stdout or "{}")
        record("M1-01", done.returncode == 0 and check.get("status") == "ok",
               "run.py --check rc=%s status=%s" % (done.returncode, check.get("status")))

        Handler.api = build_api(data_dir)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            status, health = call(port, "GET", "/api/health")
            record("M1-07", status == 200 and health.get("contractsLoaded") == 8
                   and health.get("domainId") == "security-agent" and health.get("dataDirWritable") is True,
                   "health=%s" % {k: health.get(k) for k in ("contractsLoaded", "domainId", "dataDirWritable")})

            status, contracts = call(port, "GET", "/api/contracts")
            record("M1-02", status == 200 and len(contracts.get("types", [])) == 8,
                   "types=%d" % len(contracts.get("types", [])))

            status, project = call(port, "POST", "/api/projects", {"name": "验收项目"})
            pid = project.get("id")
            directory = data_dir / str(pid)
            record("M1-03", status == 201 and (directory / "project.json").is_file()
                   and (directory / "db.sqlite").is_file(), "project=%s" % pid)

            status, created = call(port, "POST", "/api/projects/%s/entities/source" % pid, {
                "kind": "bibliographic", "title": "Acceptance paper", "retrievedAt": "2026-12-03T00:00:00Z"})
            entity_id = created.get("id")
            status_get, fetched = call(port, "GET", "/api/projects/%s/entities/source/%s" % (pid, entity_id))
            status_put, updated = call(port, "PUT", "/api/projects/%s/entities/source/%s" % (pid, entity_id), {
                "kind": "bibliographic", "title": "Acceptance paper v2", "retrievedAt": "2026-12-03T00:00:00Z"})
            status_list, listing = call(port, "GET", "/api/projects/%s/entities/source" % pid)
            record("M1-04", status == 201 and status_get == 200 and status_put == 200
                   and fetched.get("payload", {}).get("title") == "Acceptance paper"
                   and updated.get("payload", {}).get("title") == "Acceptance paper v2"
                   and len(listing.get("entities", [])) >= 1,
                   "create=%s get=%s put=%s list=%s" % (status, status_get, status_put, status_list))

            status_bad, bad = call(port, "POST", "/api/projects/%s/entities/claim" % pid, {"text": "缺 paperId"})
            status_after, after = call(port, "GET", "/api/projects/%s/entities/claim" % pid)
            record("M1-05", status_bad == 422 and bad.get("error", {}).get("code") == "SCHEMA_INVALID"
                   and bad.get("error", {}).get("details") and after.get("entities") == [],
                   "422=%s details=%d stored=%d" % (status_bad, len(bad.get("error", {}).get("details") or []),
                                                    len(after.get("entities") or [])))

            s1, _ = call(port, "GET", "/api/projects/prj-00000000")
            s2, _ = call(port, "GET", "/api/projects/%s/entities/note" % pid)
            s3, _ = call(port, "GET", "/api/projects/%s/entities/source/src-00000000" % pid)
            record("M1-06", (s1, s2, s3) == (404, 404, 404), "unknown=%s" % [s1, s2, s3])

            status, domain = call(port, "GET", "/api/domain")
            summary = domain.get("summary", {})
            sources_ok = all(item.get("auth") for item in domain.get("sources", []))
            tokens = ["NDSS", "NeurIPS", "USENIX", "prompt injection", "sandbox escape", "CVE-"]
            core_hits = []
            for path in (ROOT / "app").glob("*.py"):
                text = path.read_text(encoding="utf-8")
                core_hits += ["%s:%s" % (path.name, token) for token in tokens if token in text]
            record("M1-08", status == 200 and summary.get("id") == "security-agent" and sources_ok
                   and not core_hits, "sources_auth=%s core_hits=%s" % (sources_ok, core_hits))

            catalog = json.loads((ROOT / "domain" / "ccf-2026-seed.json").read_text(encoding="utf-8-sig"))
            record("M1-09", catalog.get("version") == "2026-03-31" and catalog.get("fullPaperOnly") is True
                   and catalog.get("completeness") == "seed" and catalog.get("unknownPolicy") == "not-listed"
                   and isinstance(catalog.get("fullPaperOnlyNote"), str),
                   "catalog=%s/%s/%s" % (catalog.get("id"), catalog.get("version"), catalog.get("completeness")))

            rc1, out1, _ = run_cli("health", data_dir=data_dir)
            rc2, out2, _ = run_cli("init-project", "--name", "验收 CLI 项目", data_dir=data_dir)
            cli_project = json.loads(out2 or "{}")
            rc3, out3, _ = run_cli("put", "--project", str(cli_project.get("id")), "--type", "source",
                                   "--json", json.dumps({"kind": "code", "title": "cli repo",
                                                         "retrievedAt": "2026-12-03T00:00:00Z"}),
                                   data_dir=data_dir)
            cli_entity = json.loads(out3 or "{}")
            rc4, out4, _ = run_cli("get", "--project", str(cli_project.get("id")), "--type", "source",
                                   "--id", str(cli_entity.get("id")), data_dir=data_dir)
            record("M1-10", (rc1, rc2, rc3, rc4) == (0, 0, 0, 0)
                   and json.loads(out4 or "{}").get("payload", {}).get("title") == "cli repo",
                   "rc=%s" % [rc1, rc2, rc3, rc4])

            suite = subprocess.run([PY, "-B", "-m", "unittest", "discover", "-s", "tests"],
                                   cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")
            output = (suite.stdout or "") + (suite.stderr or "")
            ran = next((line for line in output.splitlines() if line.startswith("Ran ")), "")
            count = int(ran.split()[1]) if ran else 0
            record("M1-11", suite.returncode == 0 and count >= 20, "rc=%s %s" % (suite.returncode, ran))

            status_home, home = call(port, "GET", "/")
            status_js, _ = call(port, "GET", "/app.js")
            status_css, _ = call(port, "GET", "/styles.css")
            home_text = home.decode("utf-8") if isinstance(home, bytes) else str(home)
            record("M1-12", status_home == 200 and "科研研究工作台" in home_text
                   and status_js == 200 and status_css == 200,
                   "html=%s js=%s css=%s" % (status_home, status_js, status_css))

            status_trav, trav = call(port, "GET", "/api/projects/%2e%2e/secret")
            connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
            connection.request("POST", "/api/projects", body=b"x" * (2 * 1024 * 1024 + 10),
                               headers={"Content-Type": "application/json"})
            big_response = connection.getresponse()
            big_payload = json.loads(big_response.read())
            big_status = big_response.status
            connection.close()
            record("M1-13", status_trav == 400 and trav.get("error", {}).get("code") == "FORBIDDEN_PATH"
                   and big_status == 413 and big_payload.get("error", {}).get("code") == "PAYLOAD_TOO_LARGE",
                   "traversal=%s big=%s" % (status_trav, big_status))

            status_audit, audit = call(port, "GET", "/api/projects/%s/audit" % pid)
            actions = [row.get("action") for row in audit.get("audit", [])]
            call(port, "DELETE", "/api/projects/%s/entities/source/%s" % (pid, entity_id))
            status_audit2, audit2 = call(port, "GET", "/api/projects/%s/audit" % pid)
            actions2 = [row.get("action") for row in audit2.get("audit", [])]
            record("M1-14", status_audit == 200 and "project.create" in actions
                   and "entity.create" in actions and "entity.update" in actions
                   and "entity.delete" in actions2,
                   "audit=%d delete_logged=%s" % (len(actions2), "entity.delete" in actions2))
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
