"""本地 HTTP 服务：127.0.0.1 绑定、JSON API、静态工作台与自检。

用法：
  python run.py --check                 # 自检（不绑定端口）
  python run.py --port 8765             # 启动工作台
  python run.py --host 127.0.0.1 --data-dir ./projects
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

from . import __version__
from .api import Api
from .contracts import ContractError, ContractSet
from .domain import DomainError, DomainProfile
from .store import ProjectStore

if getattr(sys, "frozen", False):
    # PyInstaller 冻结环境：资源在解包目录，运行数据放 exe 旁边
    ROOT = Path(getattr(sys, "_MEIPASS")) if getattr(sys, "_MEIPASS", None) else Path(sys.executable).resolve().parent
    APP_DIR = Path(sys.executable).resolve().parent
else:
    ROOT = Path(__file__).resolve().parent.parent
    APP_DIR = ROOT
WEB_ROOT = ROOT / "web"
MAX_BODY = 2 * 1024 * 1024

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".png": "image/png",
}


def build_api(data_dir):
    contracts = ContractSet(ROOT / "contracts")
    domain = DomainProfile.load(ROOT / "domain" / "security-agent.json")
    store = ProjectStore(data_dir, contracts)
    return Api(contracts, store, domain, data_dir)


class Handler(BaseHTTPRequestHandler):
    api = None
    server_version = "ResearchWorkbench/" + __version__

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_PUT(self):
        self._handle("PUT")

    def do_DELETE(self):
        self._handle("DELETE")

    def _read_body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None, (400, {"error": {"code": "BAD_JSON", "message": "invalid Content-Length"}})
        if length > MAX_BODY:
            # 先把已声明的请求体读掉（上限 16MB），避免客户端在写半截时被重置；
            # 超过 16MB 直接断开，不再消耗内存。
            if length <= 16 * 1024 * 1024:
                remaining = length
                while remaining > 0:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
            else:
                self.close_connection = True
            return None, (413, {"error": {"code": "PAYLOAD_TOO_LARGE",
                                          "message": "request body exceeds %d bytes" % MAX_BODY}})
        return self.rfile.read(length) if length else b"", None

    def _handle(self, method):
        started = time.time()
        path = self.path
        if path.startswith("/api"):
            body, failure = self._read_body()
            if failure:
                status, payload = failure
            else:
                status, payload = self.api.handle(method, path, body)
            self._send_json(status, payload)
        else:
            if method != "GET":
                self._send_json(405, {"error": {"code": "METHOD_NOT_ALLOWED", "message": "static files are GET only"}})
                return
            self._send_static(path)
        self._log(method, status if path.startswith("/api") else 200, int((time.time() - started) * 1000))

    def _send_json(self, status, payload):
        data = json.dumps(payload, ensure_ascii=False, indent=1).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _send_static(self, raw_path):
        relative = unquote(raw_path.split("?", 1)[0])
        if relative in ("", "/"):
            relative = "/index.html"
        target = (WEB_ROOT / relative.lstrip("/")).resolve()
        if WEB_ROOT.resolve() not in target.parents and target != WEB_ROOT.resolve():
            self._send_json(404, {"error": {"code": "NOT_FOUND", "message": "file not found"}})
            return
        if not target.is_file():
            self._send_json(404, {"error": {"code": "NOT_FOUND", "message": "file not found"}})
            return
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", CONTENT_TYPES.get(target.suffix.lower(), "application/octet-stream"))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _log(self, method, status, millis):
        sys.stderr.write("%s %s -> %s (%dms)\n" % (method, self.path.split("?")[0], status, millis))

    def log_message(self, fmt, *args):  # noqa: A003 - 基类接口
        return


def self_check(data_dir):
    result = {"status": "ok", "version": __version__, "checks": []}
    try:
        contracts = ContractSet(ROOT / "contracts")
        expected = {"source", "paper", "claim", "evidence_span", "gap", "candidate", "experiment", "decision"}
        missing = sorted(expected - set(contracts.types()))
        result["checks"].append({"name": "contracts", "loaded": len(contracts.types()),
                                 "types": contracts.types(), "missing": missing,
                                 "ok": not missing})
    except ContractError as exc:
        result["checks"].append({"name": "contracts", "ok": False, "error": str(exc)})
        contracts = None
    try:
        domain = DomainProfile.load(ROOT / "domain" / "security-agent.json")
        summary = domain.summary()
        result["checks"].append({"name": "domain", "id": summary["id"],
                                 "catalog": summary["catalog"], "catalogReady": summary["catalogReady"],
                                 "ok": True})
    except DomainError as exc:
        result["checks"].append({"name": "domain", "ok": False, "error": str(exc)})
        domain = None
    web_index = WEB_ROOT / "index.html"
    result["checks"].append({"name": "web", "index": str(web_index), "ok": web_index.is_file()})
    try:
        data_path = Path(data_dir)
        data_path.mkdir(parents=True, exist_ok=True)
        probe = data_path / ".write-probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        result["checks"].append({"name": "dataDir", "path": str(data_path), "ok": True})
    except OSError as exc:
        result["checks"].append({"name": "dataDir", "path": str(data_dir), "ok": False, "error": str(exc)})
    failed = [check["name"] for check in result["checks"] if not check.get("ok")]
    result["status"] = "ok" if not failed and contracts is not None and domain is not None else "fail"
    if failed:
        result["failed"] = failed
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description="科研研究工作台（本地）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", default=str(APP_DIR / "projects"))
    parser.add_argument("--check", action="store_true", help="只做自检，不启动服务")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir)
    if args.check:
        report = self_check(data_dir)
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 0 if report["status"] == "ok" else 2

    try:
        api = build_api(data_dir)
    except (ContractError, DomainError) as exc:
        print(json.dumps({"status": "fail", "error": str(exc)}, ensure_ascii=False, indent=1))
        return 2
    Handler.api = api
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    host, port = server.server_address[0], server.server_address[1]
    print(json.dumps({"status": "listening", "url": "http://%s:%d/" % (host, port),
                      "dataDir": str(data_dir), "version": __version__}, ensure_ascii=False))
    if not args.no_browser:
        try:
            import webbrowser
            webbrowser.open("http://%s:%d/" % (host, port))
        except Exception:  # noqa: BLE001
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
