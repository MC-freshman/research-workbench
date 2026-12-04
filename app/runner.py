"""阶段二 · 受限执行器：本地受限子进程，不是安全边界；默认未授权不执行。"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ISOLATION = "local-restricted-process(not-a-security-boundary)"
PERMISSIONS = "cwd=script dir; env whitelist; no shell; timeout; stdout/stderr captured"
ENV_WHITELIST = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC",
                 "PYTHONUTF8", "PYTHONIOENCODING", "PYTHONDONTWRITEBYTECODE")


class RunnerError(Exception):
    pass


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def _env_hash():
    body = json.dumps({"python": sys.version, "platform": platform.platform()},
                      sort_keys=True).encode("utf-8")
    return hashlib.sha256(body).hexdigest()


def _sandbox_meta():
    return {
        "isolation": ISOLATION,
        "permissions": PERMISSIONS,
        "codeSha256": None,
        "envSha256": _env_hash(),
        "authorizedBy": "none",
        "authorizedAt": _now(),
    }


def run_experiment(project_dir, script_path, authorize, timeout=120,
                   design=None, experiment_id=None, design_sha256=None):
    project_dir = Path(project_dir).resolve()
    if not authorize:
        return {
            "state": "not-run",
            "summary": "未授权：默认不执行实验；需要 --authorize-experiment",
            "evidence": [],
            "sandbox": _sandbox_meta(),
            "exitCode": None,
            "durationSeconds": 0.0,
        }
    script = Path(script_path).resolve()
    if not script.is_file():
        raise RunnerError("experiment script not found: " + str(script))
    if project_dir not in script.parents:
        raise RunnerError("experiment script must live inside the project directory")
    run_dir = project_dir / "experiments" / ("run-" + datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S"))
    run_dir.mkdir(parents=True, exist_ok=True)
    stdout_path = run_dir / "stdout.log"
    stderr_path = run_dir / "stderr.log"
    env = {name: os.environ[name] for name in ENV_WHITELIST if name in os.environ}
    started = time.time()
    exit_code = None
    timed_out = False
    with open(stdout_path, "wb") as stdout, open(stderr_path, "wb") as stderr:
        try:
            completed = subprocess.run(
                [sys.executable, "-B", str(script)],
                cwd=str(script.parent), env=env, stdout=stdout, stderr=stderr,
                timeout=max(1, int(timeout)))
            exit_code = completed.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
    duration = round(time.time() - started, 2)
    if timed_out:
        state, summary = "failed", "执行超时（%ss），按失败记录" % timeout
    elif exit_code == 0:
        state, summary = "passed", "退出码 0，最小实验跑通"
    elif exit_code == 3:
        state, summary = "negative", "退出码 3，按阴性结果记录"
    else:
        state, summary = "failed", "退出码 %s，按失败记录" % exit_code
    logs_hash = hashlib.sha256(stdout_path.read_bytes() + stderr_path.read_bytes()).hexdigest()
    sandbox = _sandbox_meta()
    sandbox["codeSha256"] = _sha256_file(script)
    sandbox["authorizedBy"] = "user:cli"
    return {
        "state": state,
        "summary": summary,
        "evidence": [str(stdout_path), str(stderr_path)],
        "logsSha256": logs_hash,
        "sandbox": sandbox,
        "exitCode": exit_code,
        "durationSeconds": duration,
        "timedOut": timed_out,
        "runDir": str(run_dir),
    }
