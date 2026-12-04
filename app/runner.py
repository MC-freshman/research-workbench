"""阶段二 · 受限执行器：真隔离优先，探测不到时 fail-closed。

两种模式：
- 旧模式（design 没有 arms/metricSpecs）：跑一个脚本，行为与之前一致；
- 测量模式（design 同时声明 arms 与 metricSpecs）：按 arms × repetitions 循环，
  注入 RESEARCH_ARM / RESEARCH_SEED / RESEARCH_REPEAT / RESEARCH_METRICS_PATH，
  读取单次 metrics.json，聚合为 run-<ts>/metrics.json。失败只影响单次运行。

隔离由 ``app.isolation`` 适配层决定：优先 WSL root 命名空间（只读项目副本、
网络关闭、资源上限）；探测不到时默认拒绝执行，只有调用方当次显式同意才降级到
本机受限子进程并标注 ``not-a-security-boundary``。每次运行都把实际档位与证据
哈希写入结果；退出码 0 只表示脚本正常退出，不构成安全边界或研究结论。
"""
from __future__ import annotations

import hashlib
import json
import platform
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import isolation as isolation_mod
from . import metrics_v1
from .prereg import now_iso

ISOLATION = isolation_mod.TIER_LOCAL
PERMISSIONS = "cwd=script dir; env whitelist; no shell; timeout; stdout/stderr captured"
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


def _start_session(project_dir, run_dir, isolation, consent, timeout):
    session = isolation_mod.Session(project_dir, run_dir, isolation=isolation,
                                    consent=consent, timeout=timeout)
    try:
        session.prepare()
    except Exception:
        try:
            run_dir.rmdir()
        except OSError:
            pass
        raise
    return session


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


def _isolation_fields(session, unit_results, run_dir):
    hashes = [row["evidenceSha256"] for row in unit_results if row.get("evidenceSha256")]
    combined = (hashlib.sha256("".join(hashes).encode("utf-8")).hexdigest()
                if hashes else None)
    return {
        "isolationTier": session.tier,
        "isolationEvidenceSha256": combined,
        "isolationEvidencePath": str(run_dir),
        "isolationConsent": (isolation_mod.CONSENT_LABEL
                             if session.consent and session.tier == isolation_mod.TIER_LOCAL
                             else None),
    }


def _measurement_run(project_dir, script, timeout, design,
                     experiment_id, design_sha256, isolation, consent):
    arms = _iter_arms(design)
    specs = _metric_specs(design)
    repetitions = int(design.get("repetitions") or 1)
    repetitions = max(1, min(repetitions, 1000))
    deterministic = bool((design.get("prereg") or {}).get("deterministic"))
    run_dir = _new_run_dir(project_dir)
    session = _start_session(project_dir, run_dir, isolation, consent, timeout)
    started_at = now_iso()
    started = time.time()
    run_rows, evidence, log_paths, unit_results = [], [], [], []
    states = []
    try:
        for arm in arms:
            for repeat in range(1, repetitions + 1):
                unit_dir = run_dir / arm / str(repeat)
                unit_dir.mkdir(parents=True, exist_ok=True)
                stdout_path = unit_dir / "stdout.log"
                stderr_path = unit_dir / "stderr.log"
                metrics_path = unit_dir / "metrics.json"
                env = isolation_mod.base_env()
                env.update({
                    "RESEARCH_ARM": arm,
                    "RESEARCH_SEED": str(repeat),
                    "RESEARCH_REPEAT": str(repeat),
                    "RESEARCH_METRICS_PATH": str(metrics_path.resolve()),
                })
                unit = session.run(script, timeout, env, stdout_path, stderr_path)
                unit_results.append(unit)
                evidence.extend([str(stdout_path), str(stderr_path), unit["evidencePath"]])
                log_paths.extend([stdout_path, stderr_path, Path(unit["evidencePath"])])
                values, error = _unit_values(metrics_path, specs, design_sha256)
                if not unit["selfCheckOk"]:
                    state, error = "failed", unit.get("error") or "隔离自检未通过"
                elif unit["timedOut"]:
                    state, error = "failed", "执行超时（%ss）" % timeout
                elif error:
                    state = "failed"
                elif unit["exitCode"] == 0:
                    state = "passed"
                elif unit["exitCode"] == 3:
                    state = "negative"
                else:
                    state, error = "failed", "退出码 %s" % unit["exitCode"]
                states.append(state)
                run_rows.append({
                    "arm": arm, "repeat": repeat, "seed": repeat,
                    "exitCode": unit["exitCode"], "state": state,
                    "durationSeconds": unit["durationSeconds"],
                    "values": values or {},
                })
                if error:
                    run_rows[-1]["error"] = error
    finally:
        session.close()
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
    sandbox["isolation"] = session.tier
    sandbox["codeSha256"] = environment["codeSha256"]
    sandbox["dataSha256"] = environment["dataSha256"] or None
    sandbox["authorizedBy"] = "user:cli"
    result = {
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
    result.update(_isolation_fields(session, unit_results, run_dir))
    return result


def run_experiment(project_dir, script_path, authorize, timeout=120,
                   design=None, experiment_id=None, design_sha256=None,
                   isolation="auto", consent=False):
    project_dir = Path(project_dir).resolve()
    if not authorize:
        return {
            "state": "not-run",
            "summary": "未授权：默认不执行实验；需要 --authorize-experiment",
            "evidence": [],
            "sandbox": _sandbox_meta(),
            "exitCode": None,
            "durationSeconds": 0.0,
            "isolationTier": isolation_mod.TIER_NOT_RUN,
            "isolationEvidenceSha256": None,
        }
    script = Path(script_path).resolve()
    if not script.is_file():
        raise RunnerError("experiment script not found: " + str(script))
    if project_dir not in script.parents:
        raise RunnerError("experiment script must live inside the project directory")
    if _measurement_mode(design):
        return _measurement_run(project_dir, script, timeout, design,
                                experiment_id, design_sha256, isolation, consent)
    run_dir = _new_run_dir(project_dir)
    session = _start_session(project_dir, run_dir, isolation, consent, timeout)
    stdout_path = run_dir / "stdout.log"
    stderr_path = run_dir / "stderr.log"
    try:
        unit = session.run(script, timeout, isolation_mod.base_env(),
                           stdout_path, stderr_path)
    finally:
        session.close()
    if not unit["selfCheckOk"]:
        state, summary = "failed", "隔离自检未通过：%s" % (unit.get("error") or "")
    elif unit["timedOut"]:
        state, summary = "failed", "执行超时（%ss），按失败记录" % timeout
    elif unit["exitCode"] == 0:
        state, summary = "passed", "退出码 0（仅表示脚本正常退出，不构成安全边界或研究结论）"
    elif unit["exitCode"] == 3:
        state, summary = "negative", "退出码 3，按阴性结果记录"
    else:
        state, summary = "failed", "退出码 %s，按失败记录" % unit["exitCode"]
    logs_hash = hashlib.sha256(
        stdout_path.read_bytes() + stderr_path.read_bytes()
        + Path(unit["evidencePath"]).read_bytes()).hexdigest()
    sandbox = _sandbox_meta()
    sandbox["isolation"] = session.tier
    sandbox["codeSha256"] = _sha256_file(script)
    sandbox["authorizedBy"] = "user:cli"
    result = {
        "state": state,
        "summary": summary,
        "evidence": [str(stdout_path), str(stderr_path), unit["evidencePath"]],
        "logsSha256": logs_hash,
        "sandbox": sandbox,
        "exitCode": unit["exitCode"],
        "durationSeconds": unit["durationSeconds"],
        "timedOut": unit["timedOut"],
        "runDir": str(run_dir),
        "isolationTier": session.tier,
        "isolationEvidenceSha256": unit["evidenceSha256"],
        "isolationEvidencePath": unit["evidencePath"],
        "isolationConsent": (isolation_mod.CONSENT_LABEL
                             if session.consent and session.tier == isolation_mod.TIER_LOCAL
                             else None),
    }
    return result
