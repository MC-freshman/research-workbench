import http.client
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.server import Handler, build_api  # noqa: E402


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        Handler.api = build_api(Path(cls.tmp.name))
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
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

    def test_health(self):
        status, payload = self.request("GET", "/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["contractsLoaded"], 8)
        self.assertEqual(payload["domainId"], "security-agent")
        self.assertTrue(payload["dataDirWritable"])

    def test_contracts_list(self):
        status, payload = self.request("GET", "/api/contracts")
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["types"]), 8)
        self.assertEqual(payload["validator"], "2020-12-strict-subset")

    def test_domain_summary(self):
        status, payload = self.request("GET", "/api/domain")
        self.assertEqual(status, 200)
        self.assertEqual(payload["summary"]["id"], "security-agent")
        self.assertGreaterEqual(len(payload["sources"]), 5)
        self.assertEqual(payload["catalog"]["completeness"], "seed")

    def test_create_project_and_entity_crud(self):
        status, project = self.request("POST", "/api/projects", {"name": "API 测试项目"})
        self.assertEqual(status, 201)
        project_id = project["id"]

        source = {"kind": "bibliographic", "title": "A paper", "retrievedAt": "2026-12-03T00:00:00Z"}
        status, created = self.request("POST", "/api/projects/" + project_id + "/entities/source", source)
        self.assertEqual(status, 201)
        entity_id = created["id"]

        status, fetched = self.request("GET", "/api/projects/" + project_id + "/entities/source/" + entity_id)
        self.assertEqual(status, 200)
        self.assertEqual(fetched["payload"]["title"], "A paper")

        updated_payload = dict(source)
        updated_payload["title"] = "A paper v2"
        status, updated = self.request(
            "PUT", "/api/projects/" + project_id + "/entities/source/" + entity_id, updated_payload)
        self.assertEqual(status, 200)
        self.assertEqual(updated["payload"]["title"], "A paper v2")

        status, listing = self.request("GET", "/api/projects/" + project_id + "/entities/source")
        self.assertEqual(status, 200)
        self.assertEqual(len(listing["entities"]), 1)

        status, deleted = self.request(
            "DELETE", "/api/projects/" + project_id + "/entities/source/" + entity_id)
        self.assertEqual(status, 200)
        self.assertEqual(deleted["deleted"], entity_id)

    def test_schema_invalid_returns_422_and_writes_nothing(self):
        status, project = self.request("POST", "/api/projects", {"name": "校验项目"})
        project_id = project["id"]
        status, payload = self.request(
            "POST", "/api/projects/" + project_id + "/entities/claim", {"text": "缺 paperId"})
        self.assertEqual(status, 422)
        self.assertEqual(payload["error"]["code"], "SCHEMA_INVALID")
        self.assertTrue(payload["error"]["details"])
        status, listing = self.request("GET", "/api/projects/" + project_id + "/entities/claim")
        self.assertEqual(listing["entities"], [])

    def test_unknown_type_and_project(self):
        status, payload = self.request("GET", "/api/projects/prj-00000000")
        self.assertEqual(status, 404)
        status, payload = self.request("POST", "/api/projects", {"name": "未知类型项目"})
        project_id = payload["id"]
        status, payload = self.request("GET", "/api/projects/" + project_id + "/entities/note")
        self.assertEqual(status, 404)
        self.assertEqual(payload["error"]["code"], "NOT_FOUND")

    def test_path_traversal_rejected(self):
        status, payload = self.request("GET", "/api/projects/%2e%2e/secret")
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"]["code"], "FORBIDDEN_PATH")

    def test_payload_too_large(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        body = b"x" * (2 * 1024 * 1024 + 10)
        connection.request("POST", "/api/projects", body=body,
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        payload = json.loads(response.read())
        connection.close()
        self.assertEqual(response.status, 413)
        self.assertEqual(payload["error"]["code"], "PAYLOAD_TOO_LARGE")

    def test_bad_json(self):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request("POST", "/api/projects", body=b"{not json",
                           headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        payload = json.loads(response.read())
        connection.close()
        self.assertEqual(response.status, 400)
        self.assertEqual(payload["error"]["code"], "BAD_JSON")

    def test_method_not_allowed(self):
        status, payload = self.request("POST", "/api/health", {})
        self.assertEqual(status, 405)
        self.assertEqual(payload["error"]["code"], "METHOD_NOT_ALLOWED")

    def test_static_workbench(self):
        status, html = self.request("GET", "/")
        self.assertEqual(status, 200)
        if isinstance(html, bytes):
            html = html.decode("utf-8")
        self.assertIn("科研研究工作台", html)
        status, _ = self.request("GET", "/app.js")
        self.assertEqual(status, 200)
        status, _ = self.request("GET", "/styles.css")
        self.assertEqual(status, 200)

    def test_audit_endpoint(self):
        status, project = self.request("POST", "/api/projects", {"name": "审计项目"})
        project_id = project["id"]
        self.request("POST", "/api/projects/" + project_id + "/entities/source",
                     {"kind": "code", "title": "repo", "retrievedAt": "2026-12-03T00:00:00Z"})
        status, payload = self.request("GET", "/api/projects/" + project_id + "/audit")
        self.assertEqual(status, 200)
        actions = [row["action"] for row in payload["audit"]]
        self.assertIn("project.create", actions)
        self.assertIn("entity.create", actions)

    def test_stats_endpoint(self):
        status, project = self.request("POST", "/api/projects", {"name": "统计项目"})
        project_id = project["id"]
        self.request("POST", "/api/projects/" + project_id + "/entities/source",
                     {"kind": "code", "title": "repo", "retrievedAt": "2026-12-03T00:00:00Z"})
        status, payload = self.request("GET", "/api/projects/" + project_id + "/stats")
        self.assertEqual(status, 200)
        self.assertEqual(payload["total"], 1)


if __name__ == "__main__":
    unittest.main()
