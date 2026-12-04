"""实验隔离适配层：真隔离（WSL root + mount/net/pid namespace）与 fail-closed 两档。

- 真隔离 ``wsl-root-namespaces(...)``：项目整份复制到 ext4 临时目录后只读 bind 到
  ``/work``；运行目录可写 bind 到 ``/out``；``/mnt`` 用 tmpfs 遮蔽；网络命名空间
  只有 ``lo``；``ulimit`` 限制 CPU/内存/文件大小并由 ``timeout`` 兜底。
- fail-closed ``local-restricted-process(not-a-security-boundary)``：探测不到真隔离
  时默认拒绝执行；只有当次显式同意才在本机受限子进程运行，并在证据里标注
  ``not-a-security-boundary``。

两档都会写隔离证据文件（JSON + sha256）。退出码 0 只表示脚本正常退出，
不构成安全边界，也不构成研究结论。
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

TIER_WSL = "wsl-root-namespaces(read-only-project-copy,network-off,ulimit,timeout)"
TIER_LOCAL = "local-restricted-process(not-a-security-boundary)"
TIER_NOT_RUN = "not-run"
CONSENT_LABEL = "user:explicit-consent(not-a-security-boundary)"
MEMORY_LIMIT_KB = 2 * 1024 * 1024
FILE_SIZE_LIMIT_KB = 1024 * 1024
PROBE_TTL_SECONDS = 600
ENV_WHITELIST = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC",
                 "PYTHONUTF8", "PYTHONIOENCODING", "PYTHONDONTWRITEBYTECODE")

_PROBE_CACHE = {}


class IsolationUnavailable(Exception):
    """没有可用真隔离且未取得当次同意；调用方应拒绝执行。"""

    code = "ISOLATION_UNAVAILABLE"


class IsolationError(Exception):
    code = "ISOLATION_FAILED"


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            digest.update(block)
    return digest.hexdigest()


def _run_capture(argv, timeout):
    try:
        done = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout)
        return done.returncode, done.stdout, done.stderr
    except (OSError, subprocess.SubprocessError) as exc:
        return None, b"", str(exc).encode("utf-8", "replace")


def _decode_wsl(raw):
    if not raw:
        return ""
    if b"\x00" in raw:
        return raw.decode("utf-16-le", "ignore")
    return raw.decode("utf-8", "ignore")


def _wsl_distros():
    if not shutil.which("wsl.exe"):
        return []
    code, out, _ = _run_capture(["wsl.exe", "-l", "-q"], 20)
    if code != 0:
        return []
    text = _decode_wsl(out).replace("\ufeff", "").replace("\x00", "")
    return [line.strip() for line in text.splitlines() if line.strip()]


def _docker_status():
    exe = shutil.which("docker")
    if not exe:
        return {"present": False, "usable": False, "serverVersion": None}
    code, out, _ = _run_capture([exe, "info", "--format", "{{.ServerVersion}}"], 8)
    version = out.decode("utf-8", "replace").strip() if code == 0 else None
    return {"present": True, "usable": code == 0, "serverVersion": version}


def _windows_sandbox_present():
    if shutil.which("WindowsSandbox.exe"):
        return True
    root = os.environ.get("SystemRoot") or "C:\\Windows"
    return Path(root, "System32", "WindowsSandbox.exe").is_file()


def probe(force=False):
    """探测可用隔离后端；结果缓存 10 分钟，便于每次 run 复用。"""
    cached = _PROBE_CACHE.get("value")
    if cached and not force and time.time() - _PROBE_CACHE.get("at", 0) < PROBE_TTL_SECONDS:
        return cached
    distros = _wsl_distros()
    preferred = os.environ.get("RESEARCH_WSL_DISTRO")
    chosen = None
    if distros:
        if preferred and preferred in distros:
            chosen = preferred
        elif "Ubuntu2204" in distros:
            chosen = "Ubuntu2204"
        else:
            chosen = distros[0]
    root_unshare = False
    if chosen:
        code, _, _ = _run_capture(
            ["wsl.exe", "-d", chosen, "-u", "root", "--", "unshare", "-n", "true"], 60)
        root_unshare = code == 0
    value = {
        "probedAt": _now(),
        "host": platform.platform(),
        "docker": _docker_status(),
        "windowsSandbox": {"present": _windows_sandbox_present()},
        "wsl": {"present": bool(distros), "distros": distros,
                "distro": chosen, "rootUnshare": root_unshare},
        "availableTier": TIER_WSL if root_unshare else None,
    }
    _PROBE_CACHE.update({"value": value, "at": time.time()})
    return value


def probe_hint(value):
    docker = value.get("docker") or {}
    wsl = value.get("wsl") or {}
    return ("docker=%s/%s windowsSandbox=%s wsl=%s/%s rootUnshare=%s" % (
        "present" if docker.get("present") else "missing",
        "usable" if docker.get("usable") else "unusable",
        "present" if (value.get("windowsSandbox") or {}).get("present") else "missing",
        wsl.get("distro") or "-",
        ",".join(wsl.get("distros") or []) or "-",
        bool(wsl.get("rootUnshare"))))


def win_to_wsl(path):
    """把 Windows 绝对路径映射为 WSL 的 /mnt/<drive>/... 形式。"""
    resolved = Path(path).resolve()
    if not resolved.drive:
        raise IsolationError("path has no drive: %s" % path)
    rest = str(resolved)[len(resolved.drive):].replace("\\", "/").lstrip("/")
    return "/mnt/" + resolved.drive[0].lower() + "/" + rest


def base_env():
    return {name: os.environ[name] for name in ENV_WHITELIST if name in os.environ}


def _map_env(env, project_dir, out_dir):
    """把指向项目副本/输出目录的绝对路径改写为 guest 内的 /work 与 /out。"""
    mapped = {}
    for key, value in (env or {}).items():
        text = "" if value is None else str(value)
        path = Path(text) if text and Path(text).is_absolute() and Path(text).drive else None
        if path is not None:
            try:
                rel = path.resolve().relative_to(out_dir)
                mapped[key] = "/out/" + rel.as_posix()
                continue
            except ValueError:
                pass
            try:
                rel = path.resolve().relative_to(project_dir)
                mapped[key] = "/work/" + rel.as_posix()
                continue
            except ValueError:
                pass
        mapped[key] = text
    return mapped


def _parse_kv(text):
    values = {}
    for line in (text or "").splitlines():
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


class Session:
    """一次实验运行的隔离会话：prepare 建隔离环境，run 跑单元，close 清理。"""

    def __init__(self, project_dir, out_dir, isolation="auto", consent=False, timeout=120):
        self.project_dir = Path(project_dir).resolve()
        self.out_dir = Path(out_dir).resolve()
        self.requested = str(isolation or "auto").strip().lower()
        self.consent = bool(consent)
        self.timeout = int(timeout)
        self.probe = None
        self.backend = None
        self.tier = None
        self.distro = None
        self.iso_root = None
        self.copy_manifest = {}
        self.reason = ""

    # --- lifecycle -------------------------------------------------------
    def prepare(self):
        self.probe = probe()
        if self.requested not in ("auto", "wsl", "local"):
            raise IsolationUnavailable("未知隔离档位 %r（可选 auto|wsl|local）" % self.requested)
        available = self.probe.get("availableTier") == TIER_WSL
        if self.requested in ("auto", "wsl") and available:
            self.backend = "wsl"
            self.tier = TIER_WSL
            self.distro = (self.probe.get("wsl") or {}).get("distro")
            self._prepare_wsl()
            return self
        if self.requested == "wsl":
            raise IsolationUnavailable(
                "请求 wsl 真隔离但探测不可用：%s" % probe_hint(self.probe))
        # fail-closed：没有真隔离时默认拒绝，只有当次显式同意才降级。
        if not self.consent:
            raise IsolationUnavailable(
                "未探测到真隔离，按 fail-closed 拒绝执行不可信脚本；"
                "如确需在本机受限进程运行，请当次显式同意并标注 not-a-security-boundary。"
                "探测结果：%s" % probe_hint(self.probe))
        self.backend = "local"
        self.tier = TIER_LOCAL
        self.reason = probe_hint(self.probe)
        return self

    def close(self):
        if self.backend == "wsl" and self.iso_root:
            self._wsl_exec("rm -rf %s" % shlex.quote(self.iso_root), 60, None, None)
            self.iso_root = None

    # --- wsl backend -----------------------------------------------------
    def _wsl_exec(self, body, timeout, stdout_path, stderr_path):
        script = Path(self.out_dir) / ".isolation" / ("run-%s.sh" % uuid.uuid4().hex[:8])
        script.parent.mkdir(parents=True, exist_ok=True)
        script.write_text(body, encoding="utf-8", newline="\n")
        try:
            command = ["wsl.exe", "-d", self.distro, "-u", "root", "--", "bash", "-c",
                       "bash " + shlex.quote(win_to_wsl(script))]
            if stdout_path and stderr_path:
                with open(stdout_path, "wb") as out, open(stderr_path, "wb") as err:
                    done = subprocess.run(command, stdout=out, stderr=err,
                                          timeout=max(1, int(timeout)))
                return done.returncode
            done = subprocess.run(command, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=max(1, int(timeout)))
            return done.returncode
        finally:
            try:
                script.unlink()
            except OSError:
                pass

    def _prepare_wsl(self):
        self.iso_root = "/tmp/rsw-iso-" + uuid.uuid4().hex[:12]
        project = win_to_wsl(self.project_dir)
        body = "\n".join([
            "set -u",
            "ISO=%s" % shlex.quote(self.iso_root),
            "rm -rf \"$ISO\"",
            "mkdir -p \"$ISO/work\" || exit 95",
            "cp -a %s/. \"$ISO/work/\" || exit 95" % shlex.quote(project),
            "find \"$ISO/work\" -type f | wc -l > /dev/null || exit 95",
            "exit 0",
            "",
        ])
        code = self._wsl_exec(body, 600, None, None)
        if code != 0:
            self.iso_root = None
            raise IsolationError("WSL 项目副本准备失败（exit %s）" % code)
        entries = []
        for path in sorted(self.project_dir.rglob("*")):
            if path.is_file():
                entries.append("%s:%d" % (path.relative_to(self.project_dir).as_posix(),
                                          path.stat().st_size))
        self.copy_manifest = {
            "files": len(entries),
            "sha256": hashlib.sha256("\n".join(entries).encode("utf-8")).hexdigest(),
        }

    def _run_wsl(self, script, timeout, env, stdout_path, stderr_path):
        rel_script = Path(script).resolve().relative_to(self.project_dir).as_posix()
        rel_parent = Path(rel_script).parent.as_posix()
        rel_parent = "" if rel_parent == "." else rel_parent
        unit_dir = Path(stdout_path).resolve().parent
        try:
            evidence_rel = unit_dir.relative_to(self.out_dir).as_posix()
        except ValueError:
            evidence_rel = "."
        evidence_guest = "/out/" + ("" if evidence_rel == "." else evidence_rel + "/") + \
            ".isolation-evidence.txt"
        # 只把 RESEARCH_* 变量带进 guest；Windows 的 PATH 等会破坏 WSL 内的命令查找。
        guest_env = {key: value for key, value in
                     _map_env(env, self.project_dir, self.out_dir).items()
                     if key.startswith("RESEARCH_")}
        exports = "\n".join("export %s=%s" % (key, shlex.quote(value))
                            for key, value in sorted(guest_env.items()))
        work_cd = "/work/" + (rel_parent + "/" if rel_parent else "")
        inner = "\n".join([
            "set -u",
            "ISO=%s" % shlex.quote(self.iso_root),
            "emit() {",
            "  rc=$1",
            "  {",
            "    echo \"tier=wsl-root-namespaces\"",
            "    echo \"distro=%s\"" % self.distro,
            "    echo \"net_interfaces=$(tail -n +3 /proc/net/dev 2>/dev/null | "
            "awk -F: '{gsub(/ /,\"\",$1); print $1}' | tr '\\n' ',')\"",
            "    if timeout 2 bash -c 'exec 3<>/dev/tcp/1.1.1.1/443' 2>/dev/null; then "
            "echo 'net_probe=reachable'; else echo 'net_probe=blocked'; fi",
            "    echo \"mnt_tmpfs=$(grep -c ' /mnt tmpfs ' /proc/mounts 2>/dev/null || true)\"",
            "    if touch /work/.rsw-probe 2>/dev/null; then "
            "echo 'project_mount=writable'; rm -f /work/.rsw-probe; "
            "else echo 'project_mount=read-only'; fi",
            "    if touch /out/.rsw-probe 2>/dev/null; then "
            "echo 'out_mount=writable'; rm -f /out/.rsw-probe; "
            "else echo 'out_mount=read-only'; fi",
            "    echo \"pid1_comm=$(cat /proc/1/comm 2>/dev/null | tr -d ' ')\"",
            "    echo \"exit_code=$rc\"",
            "  } > %s 2>&1" % shlex.quote(evidence_guest),
            "}",
            "cd %s || { emit 96; exit 96; }" % shlex.quote(work_cd),
            "ulimit -t %d 2>/dev/null || true" % max(1, int(timeout)),
            "ulimit -v %d 2>/dev/null || true" % MEMORY_LIMIT_KB,
            "ulimit -f %d 2>/dev/null || true" % FILE_SIZE_LIMIT_KB,
            exports,
            "timeout -k 5 %d %s /work/%s" % (max(1, int(timeout)), "python3", rel_script),
            "rc=$?",
            "emit $rc",
            "exit $rc",
            "",
        ])
        outer = "\n".join([
            "set -u",
            "if [ \"${RSW_STAGE:-}\" != \"inner\" ]; then",
            "  ISO=%s" % shlex.quote(self.iso_root),
            "  mkdir -p \"$ISO\" || exit 95",
            "  cp \"$0\" \"$ISO/inner.sh\" || exit 95",
            "  RSW_STAGE=inner RSW_ISO=\"$ISO\" exec unshare -m -n -p -f --mount-proc "
            "bash \"$ISO/inner.sh\"",
            "fi",
            "ISO=\"${RSW_ISO:-}\"",
            "mkdir -p /work /out",
            "mount --make-rprivate / 2>/dev/null || true",
            "mount --bind \"$ISO/work\" /work || { echo 'bind /work failed'; exit 97; }",
            "mount -o remount,bind,ro /work || { echo 'remount /work ro failed'; exit 97; }",
            "mount --bind %s /out || { echo 'bind /out failed'; exit 98; }" % shlex.quote(
                win_to_wsl(self.out_dir)),
            "mount -t tmpfs none /mnt 2>/dev/null || echo 'tmpfs /mnt failed'",
            inner,
        ])
        started = time.time()
        timed_out = False
        error = ""
        try:
            exit_code = self._wsl_exec(outer, int(timeout) + 90, stdout_path, stderr_path)
        except subprocess.TimeoutExpired:
            timed_out = True
            exit_code = None
            error = "wsl 执行超时（%ss）" % timeout
        duration = round(time.time() - started, 2)
        evidence_windows = unit_dir / ".isolation-evidence.txt"
        raw = ""
        if evidence_windows.is_file():
            raw = evidence_windows.read_text(encoding="utf-8", errors="replace")
        self_check = _parse_kv(raw) if raw else {}
        interfaces = [item for item in (self_check.get("net_interfaces") or "").split(",") if item]
        ok = (self_check.get("project_mount") == "read-only"
              and self_check.get("out_mount") == "writable"
              and (self_check.get("mnt_tmpfs") or "0") not in ("0", "")
              and interfaces == ["lo"]
              and self_check.get("net_probe") == "blocked")
        if not ok and not error:
            error = "隔离自检未通过：%s" % (raw.strip()[:500] or "没有证据文件")
        return exit_code, timed_out, duration, error, self_check, ok

    # --- local backend ---------------------------------------------------
    def _run_local(self, script, timeout, env, stdout_path, stderr_path):
        started = time.time()
        merged = base_env()
        merged.update({key: str(value) for key, value in (env or {}).items()})
        exit_code = None
        timed_out = False
        error = ""
        with open(stdout_path, "wb") as stdout, open(stderr_path, "wb") as stderr:
            try:
                done = subprocess.run(
                    [sys.executable, "-B", str(script)],
                    cwd=str(Path(script).resolve().parent), env=merged,
                    stdout=stdout, stderr=stderr, timeout=max(1, int(timeout)))
                exit_code = done.returncode
            except subprocess.TimeoutExpired:
                timed_out = True
                error = "执行超时（%ss）" % timeout
        duration = round(time.time() - started, 2)
        self_check = {"tier": TIER_LOCAL, "network": "host",
                      "project_mount": "host-direct", "out_mount": "host-direct"}
        return exit_code, timed_out, duration, error, self_check, True

    # --- public ----------------------------------------------------------
    def run(self, script, timeout, env, stdout_path, stderr_path):
        if self.backend is None:
            raise IsolationError("prepare() must be called before run()")
        if self.backend == "wsl":
            exit_code, timed_out, duration, error, self_check, ok = self._run_wsl(
                script, timeout, env, stdout_path, stderr_path)
        else:
            exit_code, timed_out, duration, error, self_check, ok = self._run_local(
                script, timeout, env, stdout_path, stderr_path)
        if exit_code == 124:
            timed_out = True
        evidence = {
            "tier": self.tier,
            "backend": self.backend,
            "distro": self.distro,
            "network": "off" if self.backend == "wsl" else "host",
            "projectMount": "read-only-copy" if self.backend == "wsl" else "host-direct",
            "limits": {"wallSeconds": int(timeout),
                       "cpuSeconds": int(timeout) if self.backend == "wsl" else None,
                       "virtualMemoryKb": MEMORY_LIMIT_KB if self.backend == "wsl" else None,
                       "fileSizeKb": FILE_SIZE_LIMIT_KB if self.backend == "wsl" else None},
            "projectCopy": self.copy_manifest or None,
            "probe": self.probe,
            "selfCheck": self_check,
            "selfCheckOk": bool(ok),
            "script": Path(script).resolve().relative_to(self.project_dir).as_posix(),
            "scriptSha256": _sha256_file(script),
            "env": _map_env(env, self.project_dir, self.out_dir),
            "consent": CONSENT_LABEL if self.tier == TIER_LOCAL else None,
            "fallbackReason": self.reason or None,
            "exitCode": exit_code,
            "timedOut": bool(timed_out),
            "durationSeconds": duration,
            "error": error or None,
        }
        evidence_path = Path(stdout_path).resolve().parent / "isolation-evidence.json"
        evidence_path.write_text(
            json.dumps(evidence, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
            encoding="utf-8", newline="\n")
        return {
            "tier": self.tier,
            "evidence": evidence,
            "evidencePath": str(evidence_path),
            "evidenceSha256": hashlib.sha256(_canonical(evidence).encode("utf-8")).hexdigest(),
            "selfCheckOk": bool(ok),
            "exitCode": exit_code,
            "timedOut": bool(timed_out),
            "durationSeconds": duration,
            "error": error or None,
        }
