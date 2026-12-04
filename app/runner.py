"""阶段二 · 受限执行器：本地受限子进程，不是安全边界；默认未授权不执行。

两种模式：
- 旧模式（design 没有 arms/metricSpecs）：跑一个脚本，行为与之前一致；
- 测量模式（design 同时声明 arms 与 metricSpecs）：按 arms × repetitions 循环，
  注入 RESEARCH_ARM / RESEARCH_SEED / RESEARCH_REPEAT / RESEARCH_METRICS_PATH，
  读取单次 metrics.json，聚合为 run-<ts>/metrics.json。失败只影响单次运行。
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import metrics_v1
from .prereg import now_iso

ISOLATION = "local-restricted-process(not-a-security-boundary)"
PERMISSIONS = "cwd=script dir; env whitelist; no shell; timeout; stdout/stderr captured"
ENV_WHITELIST = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC",
                 "PYTHONUTF8", "PYTHONIOENCODING", "PYTHONDONTWRITEBYTECODE")
METRICS_SCHEMA = metrics_v1.SCHEMA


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


def _new_run_dir(project_dir):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_dir = project_dir / "experiments" / ("run-" + stamp)
    if run_dir.exists():
        run_dir = run_dir.with_name(run_dir.name + "-" + uuid.uuid4().hex[:4])
    run_dir.mkdir(parents=True, exist_ok=False)
    return run_dir


def _base_env():
    return {name: os.environ[name] for name in ENV_WHITELIST if name in os.environ}


def _run_one(script, working_dir, env, timeout, stdout_path, stderr_path):
    started = time.time()
    exit_code = None
    timed_out = False
    with open(stdout_path, "wb") as stdout, open(stderr_path, "wb") as stderr:
        try:
            completed = subprocess.run(
                [sys.executable, "-B", str(script)],
                cwd=str(working_dir), env=env, stdout=stdout, stderr=stderr,
                timeout=max(1, int(timeout)))
            exit_code = completed.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
    return exit_code, timed_out, round(time.time() - started, 2)


def _iter_arms(design):
    arms = design.get("arms") or []
    if not isinstance(arms, list):
        raise RunnerError("design.arms must be an array")
    identifiers = []
    for arm in arms:
        arm_id = str((arm or {}).get("id") or "").strip()
        if not arm_id:
            raise RunnerError("design.arms item missing id")
        if arm_id in identifiers:
            raise RunnerError("duplicate arm id: " + arm_id)
        identifiers.append(arm_id)
    return identifiers


def _metric_specs(design):
    specs = design.get("metricSpecs") or []
    if not isinstance(specs, list) or not specs:
        raise RunnerError("design.metricSpecs must be a non-empty array")
    for spec in specs:
        for key in ("id", "operator", "threshold", "aggregation"):
            if key not in spec:
                raise RunnerError("metricSpec missing %r" % (key,))
    return specs


def _measurement_mode(design):
    return isinstance(design, dict) and bool(design.get("arms")) and bool(design.get("metricSpecs"))


def _unit_values(path, specs, design_sha256):
    if not path.is_file():
        return None, "metrics.json 缺失"
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        return None, "metrics.json 不是合法 JSON：%s" % exc
    if not isinstance(document, dict):
        return None, "metrics.json 必须是对象"
    schema = document.get("schema")
    if schema is not None and schema != METRICS_SCHEMA:
        return None, "metrics.schema 必须是 %s" % METRICS_SCHEMA
    if design_sha256 and document.get("designSha256") not in (None, design_sha256):
        return None, "metrics.designSha256 与预登记不一致"
    values = document.get("values")
    if not isinstance(values, dict):
        return None, "metrics.values 必须存在且为对象"
    missing = []
    for spec in specs:
        value = values.get(spec["id"])
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            missing.append(spec["id"])
    if missing:
        return None, "metrics.values 缺少指标：%s" % "、".join(missing)
    return values, None


def _measurement_run(project_dir, script, authorize, timeout, design,
                     experiment_id, design_sha256):
    arms = _iter_arms(design)
    specs = _metric_specs(design)
    repetitions = int(design.get("repetitions") or 1)
    repetitions = max(1, min(repetitions, 1000))
    deterministic = bool((design.get("prereg") or {}).get("deterministic"))
    run_dir = _new_run_dir(project_dir)
    started_at = now_iso()
    started = time.time()
    run_rows, evidence, log_paths = [], [], []
    states = []
    for arm in arms:
        for repeat in range(1, repetitions + 1):
            unit_dir = run_dir / arm / str(repeat)
            unit_dir.mkdir(parents=True, exist_ok=True)
            stdout_path = unit_dir / "stdout.log"
            stderr_path = unit_dir / "stderr.log"
            metrics_path = unit_dir / "metrics.json"
            env = _base_env()
            env.update({
                "RESEARCH_ARM": arm,
                "RESEARCH_SEED": str(repeat),
                "RESEARCH_REPEAT": str(repeat),
                "RESEARCH_METRICS_PATH": str(metrics_path.resolve()),
            })
            exit_code, timed_out, duration = _run_one(
                script, script.parent, env, timeout, stdout_path, stderr_path)
            evidence.extend([str(stdout_path), str(stderr_path)])
            log_paths.extend([stdout_path, stderr_path])
            values, error = _unit_values(metrics_path, specs, design_sha256)
            if timed_out:
                state, error = "failed", "执行超时（%ss）" % timeout
            elif error:
                state = "failed"
            elif exit_code == 0:
                state = "passed"
            elif exit_code == 3:
                state = "negative"
            else:
                state, error = "failed", "退出码 %s" % exit_code
            states.append(state)
            run_rows.append({
                "arm": arm, "repeat": repeat, "seed": repeat,
                "exitCode": exit_code, "state": state,
                "durationSeconds": duration,
                "values": values or {},
            })
            if error:
                run_rows[-1]["error"] = error
    environment = {
        "python": platform.python_version(),
        "platform": platform.platform(),
        "codeSha256": _sha256_file(script),
        "dataSha256": ((design.get("dataset") or {}).get("sha256") or ""),
    }
    document = metrics_v1.build_document(
        experiment_id or "unknown", design_sha256 or "", started_at, now_iso(),
        environment, run_rows, specs, deterministic=deterministic)
    errors = metrics_v1.validate(document, specs, design_sha256)
    aggregate_path = run_dir / "metrics.json"
    aggregate_path.write_text(json.dumps(document, ensure_ascii=False, indent=1) + "\n",
                              encoding="utf-8", newline="\n")
    metrics_sha = metrics_v1.file_sha256(aggregate_path)

    if "failed" in states or errors:
        state = "failed"
    elif "negative" in states:
        state = "negative"
    else:
        state = "passed"
    comparisons = document["comparisons"]
    if state == "failed" or not comparisons:
        hypothesis = "inconclusive"
    elif all(row["passed"] for row in comparisons):
        hypothesis = "supported"
    else:
        hypothesis = "refuted"
    passed = sum(1 for value in states if value == "passed")
    negative = sum(1 for value in states if value == "negative")
    failed = sum(1 for value in states if value == "failed")
    summary = "%d 臂 × %d 次：通过 %d、阴性 %d、失败 %d；假设 %s" % (
        len(arms), repetitions, passed, negative, failed, hypothesis)
    if errors:
        summary += "；metrics 校验失败 %d 项" % len(errors)
    exit_codes = {row["exitCode"] for row in run_rows}
    logs_hash = hashlib.sha256(b"".join(path.read_bytes() for path in log_paths)).hexdigest()
    sandbox = _sandbox_meta()
    sandbox["codeSha256"] = environment["codeSha256"]
    sandbox["dataSha256"] = environment["dataSha256"] or None
    sandbox["authorizedBy"] = "user:cli"
    return {
        "state": state,
        "summary": summary,
        "hypothesis": hypothesis,
        "evidence": evidence,
        "logsSha256": logs_hash,
        "metrics": document,
        "metricsPath": str(aggregate_path),
        "metricsSha256": metrics_sha,
        "metricsErrors": errors,
        "runs": run_rows,
        "sandbox": sandbox,
        "exitCode": (next(iter(exit_codes)) if len(exit_codes) == 1 else None),
        "durationSeconds": round(time.time() - started, 2),
        "timedOut": any(row["state"] == "failed" and "超时" in str(row.get("error") or "")
                        for row in run_rows),
        "runDir": str(run_dir),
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
    if _measurement_mode(design):
        return _measurement_run(project_dir, script, authorize, timeout, design,
                                experiment_id, design_sha256)
    run_dir = _new_run_dir(project_dir)
    stdout_path = run_dir / "stdout.log"
    stderr_path = run_dir / "stderr.log"
    env = _base_env()
    exit_code, timed_out, duration = _run_one(
        script, script.parent, env, timeout, stdout_path, stderr_path)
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
