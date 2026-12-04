"""智谱（OpenAI 兼容）聊天客户端：只依赖标准库，JSON 输出带容错解析。

凭据从项目 .env 或环境变量读取，不写入代码、不打印。
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import sys

ROOT = Path(__file__).resolve().parent.parent
if getattr(sys, "frozen", False):
    ENV_FILE = Path(sys.executable).resolve().parent / ".env"
else:
    ENV_FILE = ROOT / ".env"


class LLMError(Exception):
    pass


class LLMJsonError(LLMError):
    """模型输出不是合法 JSON；保留原文以便调用方抢救完整条目。"""

    def __init__(self, message, content=""):
        super().__init__(message)
        self.content = content


def load_env(path=ENV_FILE):
    values = {}
    if path and Path(path).is_file():
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            name, value = line.split("=", 1)
            values[name.strip()] = value.strip()
    for name in ("ZHIPU_API_KEY", "ZHIPU_BASE_URL", "ZHIPU_MODEL", "ZHIPU_MODEL_REASON",
                 "OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL",
                 "LLM_ALLOW_NO_KEY"):
        if os.environ.get(name):
            values[name] = os.environ[name]
    return values


def _first(env, *names):
    for name in names:
        value = env.get(name)
        if value:
            return value
    return None


def strip_code_fence(text):
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def extract_json(text):
    cleaned = strip_code_fence(text)
    try:
        return json.loads(cleaned)
    except ValueError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(cleaned[start:end + 1])
        except ValueError as exc:
            raise LLMJsonError("model returned non-JSON: " + cleaned[:300], cleaned) from exc
    raise LLMJsonError("model returned no JSON object: " + cleaned[:300], cleaned)


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
LLM_MODES = ("api", "bridge")
API_ALIASES = ("api", "direct")


def normalize_mode(mode):
    """统一调用模式：api=直连远程（读 key）；bridge=宿主 harness 额度（走 MCP）。

    旧名 ``direct`` 视为 ``api`` 的别名，返回规范名 ``api``。"""
    value = str(mode or "api").strip().lower()
    if value in API_ALIASES:
        return "api"
    if value == "bridge":
        return "bridge"
    raise LLMError("unknown llm mode: %r (use api|bridge)" % (mode,))


def is_local_endpoint(url):
    try:
        host = urllib.parse.urlparse(str(url or "")).hostname
    except ValueError:
        return False
    return host in LOCAL_HOSTS


class ChatClient:
    def __init__(self, api_key=None, base_url=None, model=None, timeout=180,
                 allow_no_key=None):
        env = load_env()
        self.base_url = (base_url or _first(env, "ZHIPU_BASE_URL", "OPENAI_BASE_URL")
                         or "https://open.bigmodel.cn/api/paas/v4").rstrip("/")
        self.model = (model or _first(env, "ZHIPU_MODEL", "OPENAI_MODEL")
                      or "glm-4-flash")
        self.timeout = timeout
        raw_key = (api_key if api_key is not None
                   else _first(env, "ZHIPU_API_KEY", "OPENAI_API_KEY"))
        if raw_key:
            self.api_key = raw_key
        else:
            allowed = allow_no_key
            if allowed is None:
                allowed = (is_local_endpoint(self.base_url)
                           or str(env.get("LLM_ALLOW_NO_KEY") or "").strip().lower()
                           in ("1", "true", "yes"))
            if not allowed:
                raise LLMError(
                    "ZHIPU_API_KEY is missing (project .env or environment); "
                    "local endpoints may omit the key, otherwise set LLM_ALLOW_NO_KEY=1")
            self.api_key = ""

    def chat(self, messages, temperature=0.2, max_tokens=4000, retries=2):
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        last_error = None
        for attempt in range(retries + 1):
            headers = {"Content-Type": "application/json"}
            if self.api_key:
                headers["Authorization"] = "Bearer " + self.api_key
            request = urllib.request.Request(
                self.base_url + "/chat/completions", data=data,
                headers=headers, method="POST")
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    payload = json.loads(response.read())
                return payload
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", "replace")[:300]
                except Exception:  # noqa: BLE001
                    pass
                last_error = "HTTP %s %s" % (exc.code, detail)
                if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                    time.sleep(3 * (attempt + 1))
                    continue
                raise LLMError(last_error) from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                last_error = repr(exc)[:300]
                if attempt < retries:
                    time.sleep(3 * (attempt + 1))
                    continue
                raise LLMError(last_error) from exc
        raise LLMError(last_error or "unknown LLM failure")

    def complete_json(self, system, user, temperature=0.2, max_tokens=4000):
        payload = self.chat([
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ], temperature=temperature, max_tokens=max_tokens)
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError) as exc:
            raise LLMError("unexpected response shape: " + json.dumps(payload)[:300]) from exc
        try:
            return extract_json(content), payload.get("usage") or {}
        except LLMError:
            # 截断或夹带解释时，追加一次修复请求：只保留完整条目，输出合法 JSON。
            repair = self.chat([
                {"role": "system", "content": system},
                {"role": "user", "content": user},
                {"role": "assistant", "content": content},
                {"role": "user", "content": "上面的输出不是合法 JSON（可能被截断）。"
                                             "请只输出修正后的合法 JSON，不要 Markdown、不要解释；"
                                             "删去不完整的条目，保留已经完整的条目。"},
            ], temperature=0.0, max_tokens=max_tokens)
            try:
                repaired = repair["choices"][0]["message"]["content"]
            except (KeyError, IndexError) as exc:
                raise LLMError("repair response shape invalid") from exc
            return extract_json(repaired), (repair.get("usage") or {})


def probe(base_url=None, model=None, api_key=None, timeout=30, no_key=False):
    """最小连通性探测：本地端点常无 API key，这里显式允许并记录 noKey。"""
    try:
        client = ChatClient(api_key="" if no_key else api_key, base_url=base_url,
                            model=model, timeout=timeout,
                            allow_no_key=True if no_key else None)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "baseUrl": base_url, "model": model, "noKey": None,
                "error": str(exc)[:300]}
    try:
        payload = client.chat([{"role": "user", "content": "回复 ok"}],
                              temperature=0.0, max_tokens=8, retries=0)
        content = payload["choices"][0]["message"]["content"]
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "baseUrl": client.base_url, "model": client.model,
                "noKey": not bool(client.api_key), "error": str(exc)[:300]}
    return {"ok": True, "baseUrl": client.base_url, "model": client.model,
            "noKey": not bool(client.api_key), "content": str(content or "")[:120],
            "usage": payload.get("usage") or {}}
