"""S2 429 有限重试与协议降级留痕。"""
import io
import sys
import unittest
import urllib.error
from email.message import Message
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import protocol, semanticscholar  # noqa: E402
from app.domain import DomainProfile  # noqa: E402


def _http_429():
    headers = Message()
    headers["Retry-After"] = "0"
    return urllib.error.HTTPError("https://example.invalid", 429, "Too Many",
                                  headers, io.BytesIO(b'{"message": "slow down"}'))


class _Response:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return b'{"ok": true}'


class S2RetryTest(unittest.TestCase):
    def test_429_exhausts_limited_retries_and_reports_attempts(self):
        with mock.patch.object(semanticscholar, "_throttle"), \
                mock.patch.object(semanticscholar.time, "sleep"), \
                mock.patch.object(semanticscholar.urllib.request, "urlopen",
                                  side_effect=[_http_429(), _http_429(), _http_429()]):
            with self.assertRaises(semanticscholar.S2Error) as caught:
                semanticscholar._get("/paper/x", {}, retries=2, timeout=1)
        self.assertEqual(caught.exception.attempts, 3)
        self.assertTrue(caught.exception.retried)
        self.assertEqual(caught.exception.status, 429)

    def test_success_after_one_retry(self):
        with mock.patch.object(semanticscholar, "_throttle"), \
                mock.patch.object(semanticscholar.time, "sleep"), \
                mock.patch.object(semanticscholar.urllib.request, "urlopen",
                                  side_effect=[_http_429(), _Response()]):
            payload = semanticscholar._get("/paper/x", {}, retries=2, timeout=1)
        self.assertEqual(payload, {"ok": True})

    def test_protocol_keeps_retry_and_degraded_fields(self):
        domain = DomainProfile.load(ROOT / "domain" / "security-agent.json")
        document = protocol.build_protocol(
            "prj-b99cd428", domain, "retry test", ["gate fail-open"],
            protocol_id="sp-20261205-t01")

        def searcher(query, per_source, include_code):
            return [], [{"source": "semanticscholar", "status": "error",
                         "error": "HTTP 429", "retries": 3, "degraded": True}]

        executed, _ = protocol.execute_search(document, searcher=searcher, per_source=3)
        row = [item for item in executed["sources"]
               if item["id"] == "semantic-scholar"][0]
        self.assertEqual(row["status"], "unavailable")
        self.assertEqual(row["retries"], 3)
        self.assertTrue(row["degraded"])
        self.assertIn("429", row["error"])


if __name__ == "__main__":
    unittest.main()
