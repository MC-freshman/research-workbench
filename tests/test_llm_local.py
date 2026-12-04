import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.llm import ChatClient, LLMError, probe  # noqa: E402


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class LocalEndpointTests(unittest.TestCase):
    def test_local_endpoint_may_omit_key(self):
        with mock.patch("app.llm.load_env", return_value={}):
            client = ChatClient(base_url="http://127.0.0.1:11434/v1")
        self.assertEqual(client.api_key, "")

    def test_remote_key_is_sent_as_bearer(self):
        response = FakeResponse({"choices": [{"message": {"content": "ok"}}],
                                 "usage": {}})
        with mock.patch("app.llm.load_env",
                        return_value={"ZHIPU_API_KEY": "secret"}), \
                mock.patch("app.llm.urllib.request.urlopen",
                           return_value=response) as urlopen:
            client = ChatClient(base_url="https://api.example.com/v1")
            client.chat([{"role": "user", "content": "hi"}], retries=0)
        self.assertEqual(urlopen.call_args[0][0].get_header("Authorization"),
                         "Bearer secret")

    def test_openai_env_aliases(self):
        env = {"OPENAI_API_KEY": "sk-test",
               "OPENAI_BASE_URL": "https://api.example.com/v1",
               "OPENAI_MODEL": "gpt-test"}
        with mock.patch("app.llm.load_env", return_value=env):
            client = ChatClient()
        self.assertEqual(client.api_key, "sk-test")
        self.assertEqual(client.base_url, "https://api.example.com/v1")
        self.assertEqual(client.model, "gpt-test")

    def test_remote_endpoint_without_key_is_rejected(self):
        with mock.patch("app.llm.load_env", return_value={}):
            with self.assertRaises(LLMError):
                ChatClient(base_url="https://api.example.com/v1")

    def test_explicit_allow_no_key(self):
        with mock.patch("app.llm.load_env", return_value={"LLM_ALLOW_NO_KEY": "1"}):
            client = ChatClient(base_url="https://api.example.com/v1")
        self.assertEqual(client.api_key, "")

    def test_no_authorization_header_when_key_missing(self):
        response = FakeResponse({"choices": [{"message": {"content": "ok"}}],
                                 "usage": {"total_tokens": 1}})
        with mock.patch("app.llm.load_env", return_value={}), \
                mock.patch("app.llm.urllib.request.urlopen",
                           return_value=response) as urlopen:
            client = ChatClient(base_url="http://localhost:8000/v1")
            client.chat([{"role": "user", "content": "hi"}], retries=0)
        request = urlopen.call_args[0][0]
        self.assertIsNone(request.get_header("Authorization"))

    def test_probe_reports_no_key(self):
        response = FakeResponse({"choices": [{"message": {"content": "ok"}}],
                                 "usage": {"total_tokens": 2}})
        with mock.patch("app.llm.load_env", return_value={}), \
                mock.patch("app.llm.urllib.request.urlopen", return_value=response):
            result = probe("http://127.0.0.1:11434/v1", "local-model")
        self.assertTrue(result["ok"])
        self.assertTrue(result["noKey"])
        self.assertEqual(result["model"], "local-model")

    def test_probe_no_key_overrides_env(self):
        response = FakeResponse({"choices": [{"message": {"content": "ok"}}],
                                 "usage": {}})
        with mock.patch("app.llm.load_env",
                        return_value={"ZHIPU_API_KEY": "secret"}), \
                mock.patch("app.llm.urllib.request.urlopen",
                           return_value=response) as urlopen:
            result = probe("http://127.0.0.1:11434/v1", "local-model", no_key=True)
        self.assertTrue(result["ok"])
        self.assertTrue(result["noKey"])
        self.assertIsNone(urlopen.call_args[0][0].get_header("Authorization"))


if __name__ == "__main__":
    unittest.main()
