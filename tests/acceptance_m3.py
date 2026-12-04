#!/usr/bin/env python3
"""阶段二独立验收脚本（审计侧用例，不改实现）。

用法：python tests/acceptance_m3.py [--project prj-xxxxxxxx]
默认自动选取最新的 stage2-*.json 报告。
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.contracts import ContractSet  # noqa: E402
from app.store import ProjectStore  # noqa: E402

PY = sys.executable
RESULTS = []


def record(acceptance_id, ok, detail):
    RESULTS.append({"id": acceptance_id, "pass": bool(ok), "detail": str(detail)[:300]})


def latest_stage2():
    candidates = sorted((ROOT / "projects").glob("*/reports/stage2-*.json"),
                        key=lambda path: path.stat().st_mtime, reverse=True)
    return candidates[0] if candidates else None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", default=None)
    args = parser.parse_args()
    report_path = None
    if args.project:
        reports = sorted((ROOT / "projects" / args.project / "reports").glob("stage2-*.json"),
                         key=lambda path: path.stat().st_mtime, reverse=True)
        report_path = reports[0] if reports else None
    else:
        report_path = latest_stage2()
    record("PRE-REPORT", report_path is not None and report_path.is_file(),
           "report=%s" % report_path)
    if report_path is None:
        print(json.dumps({"acceptance": RESULTS, "passed": 0, "failed": len(RESULTS)},
                         ensure_ascii=False, indent=1))
        return 1
    report = json.loads(report_path.read_text(encoding="utf-8-sig"))
    md_path = report_path.with_suffix(".md")
    md_text = md_path.read_text(encoding="utf-8") if md_path.is_file() else ""
    project_id = report.get("projectId")
    store = ProjectStore(ROOT / "projects", ContractSet(ROOT / "contracts"))

    # S2-01 候选字段
    candidate = store.get_entity(project_id, "candidate", report["candidateId"])["payload"]
    record("S2-01", all(candidate.get(key) for key in
                        ("problemStatement", "falsifiableHypothesis", "contributionType",
                         "successCriteria", "failureCriteria", "ccfTarget")),
           "candidate=%s" % report["candidateId"])

    # S2-02 多源状态
    statuses = {row["source"]: row["status"] for row in report.get("sources", [])}
    attempted = [name for name, status in statuses.items() if status in ("ok", "unavailable", "error")]
    record("S2-02", len(attempted) >= 3 and statuses.get("openalex") == "ok"
           and statuses.get("arxiv") == "ok" and statuses.get("github-code") == "ok"
           and statuses.get("semanticscholar") in ("ok", "unavailable")
           and statuses.get("nvd") in ("ok", "unavailable", "skipped"),
           "statuses=%s" % statuses)

    # S2-03 去重与差异表
    neighbors = report.get("neighbors", [])
    rows = report.get("diff", {}).get("rows", [])
    ids = [row["neighborId"] for row in neighbors]
    row_ids = [row["neighborId"] for row in rows]
    dois = [item.get("doi") for item in neighbors if item.get("doi")]
    record("S2-03", len(ids) == len(set(ids)) and set(ids) == set(row_ids)
           and len(dois) == len(set(dois))
           and (len(neighbors) >= 3 or report.get("insufficientNeighbors") is True),
           "neighbors=%d rows=%d" % (len(ids), len(row_ids)))

    # S2-04 对抗反证
    redteam = report.get("redteam", {})
    severities = {item.get("severity") for item in redteam.get("blocking", [])}
    record("S2-04", bool(redteam.get("checkedDimensions"))
           and severities.issubset({"high", "medium", "low"}),
           "dims=%s blockers=%d" % (redteam.get("checkedDimensions"), len(redteam.get("blocking", []))))

    # S2-05 CCF provisional
    ccf = report.get("ccf", {})
    record("S2-05", ccf.get("provisional") is True
           and ccf.get("rank") in ("below-B", "B", "A", "unknown")
           and bool(ccf.get("shortfalls")) and bool(ccf.get("catalogVersion")),
           "rank=%s provisional=%s" % (ccf.get("rank"), ccf.get("provisional")))

    # S2-06 实验设计
    experiment = store.get_entity(project_id, "experiment", report["experimentId"])["payload"]
    design = experiment.get("design", {})
    notes = experiment.get("notes") or ""
    record("S2-06", all(design.get(key) for key in ("baseline", "treatment", "metrics", "stoppingRule"))
           and isinstance(design.get("repetitions"), int)
           and "威胁模型" in notes and "负面测试" in notes,
           "metrics=%d" % len(design.get("metrics") or []))

    # S2-07 受限执行
    sandbox = experiment.get("sandbox", {})
    result = experiment.get("result", {})
    record("S2-07", "not-a-security-boundary" in (sandbox.get("isolation") or "")
           and result.get("state") in ("passed", "failed", "negative", "not-run")
           and (result.get("state") != "not-run" or sandbox.get("authorizedBy") == "none"),
           "state=%s isolation=%s" % (result.get("state"), sandbox.get("isolation")))

    # S2-08 决策
    decision = store.get_entity(project_id, "decision", report["decisionId"])["payload"]
    if result.get("state") == "not-run":
        ok = decision.get("verdict") != "proceed"
    else:
        ok = True
    record("S2-08", decision.get("verdict") in ("proceed", "revise", "augment", "stop") and ok,
           "verdict=%s" % decision.get("verdict"))

    # S2-09 报告段落
    sections = ["## 候选", "## 多源检索", "## 最近邻差异表", "## 对抗反证",
                "## CCF 适配（provisional）", "## 最小实验", "## 决策", "## 限制与未做"]
    record("S2-09", md_path.is_file() and all(section in md_text for section in sections),
           "missing=%s" % [section for section in sections if section not in md_text])

    # S2-10 CLI
    done = subprocess.run([PY, "-B", str(ROOT / "stage2.py"), "--help"],
                          cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")
    help_text = (done.stdout or "") + (done.stderr or "")
    required = ["--project", "--gap", "--candidate", "--topic", "--max-neighbors",
                "--authorize-experiment", "--experiment-script"]
    record("S2-10", done.returncode == 0 and all(token in help_text for token in required),
           "rc=%s" % done.returncode)

    # S2-11 回归
    suite = subprocess.run([PY, "-B", "-m", "unittest", "discover", "-s", "tests"],
                           cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")
    output = (suite.stdout or "") + (suite.stderr or "")
    ran = next((line for line in output.splitlines() if line.startswith("Ran ")), "")
    count = int(ran.split()[1]) if ran else 0
    m1 = subprocess.run([PY, "-B", "tests/acceptance_m1.py"], cwd=str(ROOT),
                        capture_output=True, text=True, encoding="utf-8")
    try:
        m1_summary = json.loads(m1.stdout)
    except Exception:  # noqa: BLE001
        m1_summary = {"passed": 0, "failed": 1}
    record("S2-11", suite.returncode == 0 and count >= 70
           and m1_summary.get("failed") == 0, "tests=%s m1=%s" % (count, m1_summary.get("passed")))

    # S2-12 降级与结构化
    degraded = [row for row in report.get("sources", []) if row["status"] in ("unavailable", "skipped", "error")]
    record("S2-12", bool(degraded) and all(row.get("source") for row in degraded),
           "degraded=%s" % [row["source"] for row in degraded])

    # S2-13 凭据不外泄
    env_values = []
    env_path = ROOT / ".env"
    if env_path.is_file():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                value = line.split("=", 1)[1].strip()
                if len(value) >= 12:
                    env_values.append(value)
    text = json.dumps(report, ensure_ascii=False) + md_text
    leaked = [value for value in env_values if value in text]
    record("S2-13", not leaked, "leaked=%d" % len(leaked))

    # S2-14 口径
    record("S2-14", "not-a-security-boundary" in md_text and "provisional" in md_text
           and "CCF-A achieved" not in md_text and "已达到 CCF-A" not in md_text,
           "provisional=%s" % ("provisional" in md_text))

    passed = sum(1 for row in RESULTS if row["pass"])
    failed = len(RESULTS) - passed
    print(json.dumps({"acceptance": RESULTS, "passed": passed, "failed": failed,
                      "report": str(report_path)}, ensure_ascii=False, indent=1))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
