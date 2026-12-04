#!/usr/bin/env python3
"""M5 独立验收脚本：关键负例回归 + 领域解耦审计。

用法：python tests/acceptance_m5.py
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import adversarial, coverage, diff, neighbors, runner  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.domain import DomainProfile  # noqa: E402
from app.handoff import build_handoff  # noqa: E402
from app.stage2 import _decision  # noqa: E402
from app.store import ProjectStore  # noqa: E402

PY = sys.executable
RESULTS = []
ACCESSED = "2026-12-03T00:00:00Z"


def record(acceptance_id, ok, detail):
    RESULTS.append({"id": acceptance_id, "pass": bool(ok), "detail": str(detail)[:300]})


class FakeClient:
    def __init__(self, payload):
        self.payload = payload

    def complete_json(self, *args, **kwargs):
        return self.payload, {"total_tokens": 1}


def paper(paper_id, abstract):
    return {"id": paper_id, "payload": {"id": paper_id, "title": paper_id, "abstract": abstract}}


def main():
    tmp = tempfile.TemporaryDirectory()
    try:
        # M5-01 同义词漏检：缺别名必须显式未覆盖，加别名后恢复
        document = {"terms": {"en": ["prompt injection"]}, "synonymGroups": []}
        papers = [paper("pap-aaaaaaaa", "instruction injection attacks"),
                  paper("pap-bbbbbbbb", "mitigating instruction injection")]
        missed = coverage.build_coverage(document, papers, [])
        configured = dict(document)
        configured["synonymGroups"] = [{"canonical": "prompt injection",
                                        "aliases": ["instruction injection"]}]
        restored = coverage.build_coverage(configured, papers, [])
        record("M5-01", missed[0]["status"] == "uncovered"
               and restored[0]["status"] == "covered",
               "missed=%s restored=%s" % (missed[0]["status"], restored[0]["status"]))

        # M5-02 已知已做反例：DOI 去重、差异表不漏邻居、高撞题阻断
        merged = neighbors._dedup([
            {"source": "openalex", "doi": "10.1000/XYZ", "title": "Known", "abstract": "a",
             "kind": "paper"},
            {"source": "semanticscholar", "doi": "10.1000/xyz", "title": "Known",
             "abstract": "longer", "kind": "paper"},
        ])
        diff_rows, _ = diff.build_diff_table(FakeClient({
            "rows": [{"neighborId": "nb-01", "risk": "high", "difference": "重合",
                      "evidence": "标题重合"}],
            "overallRisk": "high", "summary": "撞题"}), {"problemStatement": "p"}, [
            {"neighborId": "nb-01", "title": "same", "source": "openalex"},
            {"neighborId": "nb-02", "title": "other", "source": "arxiv"}])
        risks = {row["neighborId"]: row["risk"] for row in diff_rows["rows"]}
        verdict, _ = _decision({}, {"payload": {"result": {"state": "passed"}}},
                               {"blocking": [{"severity": "high", "claim": "撞题"}]},
                               {"rank": "B"})
        record("M5-02", len(merged) == 1 and sorted(merged[0]["sources"]) == ["openalex", "semanticscholar"]
               and risks == {"nb-01": "high", "nb-02": "medium"} and verdict == "stop",
               "merged=%d risks=%s verdict=%s" % (len(merged), risks, verdict))

        # M5-03 仅摘要防伪装：交接包标出 metadata-only 与未绑定片段
        store = ProjectStore(Path(tmp.name), ContractSet(ROOT / "contracts"))
        project = store.create_project("M5 验收项目", "security-agent", "acceptance")
        pid = project["id"]
        gap = store.create_entity(pid, "gap", {
            "statement": "空白", "regionType": "uncovered", "confidence": 0.5,
            "searchBoundary": {"queries": ["q"], "databases": ["arxiv"], "accessedAt": ACCESSED},
            "scores": {"novelty": 0.5, "feasibility": 0.5, "impact": 0.5, "evidenceStrength": 0.3},
            "priority": 50, "status": "approved"})
        candidate = store.create_entity(pid, "candidate", {
            "gapId": gap["id"], "problemStatement": "候选", "contributionType": "method",
            "falsifiableHypothesis": "假设", "successCriteria": ["成功"], "failureCriteria": ["失败"],
            "ccfTarget": {"minRank": "B", "venues": ["USENIX Security"], "rationale": "r",
                          "catalogId": "ccf-seed", "catalogVersion": "7th-seed"},
            "status": "screened"})
        paper_row = store.create_entity(pid, "paper", {
            "title": "Metadata only", "sourceId": "src-1234abcd", "ccfRank": "unknown",
            "paperType": "unknown", "fullTextStatus": "metadata-only", "peerReviewed": False})
        claim = store.create_entity(pid, "claim", {
            "paperId": paper_row["id"], "text": "仅摘要主张", "kind": "result",
            "status": "unverified"})
        experiment = store.create_entity(pid, "experiment", {
            "candidateId": candidate["id"],
            "design": {"baseline": "b", "treatment": "t", "metrics": ["m"], "stoppingRule": "s"},
            "sandbox": {"isolation": "local-restricted-process(not-a-security-boundary)",
                        "permissions": "read-only", "authorizedBy": "user:test",
                        "authorizedAt": ACCESSED},
            "result": {"state": "passed", "summary": "通过"}})
        decision = store.create_entity(pid, "decision", {
            "candidateId": candidate["id"], "experimentId": experiment["id"],
            "verdict": "proceed", "rationale": "继续"})
        bundle = build_handoff(store, pid, decision["id"])
        caveats = " ".join(bundle["caveats"])
        record("M5-03", bundle["checks"]["metadataOnlyPapers"] == 1
               and not bundle["checks"]["allClaimsHaveSpans"]
               and claim["id"] in bundle["checks"]["claimsWithoutSpan"]
               and "仅元数据" in caveats and claim["id"] in caveats,
               "metadataOnly=%d" % bundle["checks"]["metadataOnlyPapers"])

        # M5-04 撞题与过度主张的护栏
        excuse, _ = adversarial.red_team(FakeClient({
            "blocking": [{"severity": "high", "claim": "还缺实验", "evidence": "缺乏实验证据",
                          "whyItBlocks": "尚未实验"}],
            "checkedDimensions": ["evaluation"]}), {"problemStatement": "p"}, [], {})
        real, _ = adversarial.red_team(FakeClient({
            "blocking": [{"severity": "high", "claim": "不可检验", "evidence": "指标不可观测",
                          "whyItBlocks": "无法设计判别实验"}],
            "checkedDimensions": ["feasibility"]}), {"problemStatement": "p"}, [], {})
        stopped, _ = _decision({}, {"payload": {"result": {"state": "passed"}}}, real, {"rank": "B"})
        record("M5-04", excuse["blocking"] == [] and len(excuse["demoted"]) == 1
               and real["blocking"][0]["severity"] == "high" and stopped == "stop",
               "demoted=%d stopped=%s" % (len(excuse["demoted"]), stopped))

        # M5-05 沙箱四态与越界拒绝
        with tempfile.TemporaryDirectory() as sandbox_tmp, tempfile.TemporaryDirectory() as other:
            project_dir = Path(sandbox_tmp)
            failed_script = project_dir / "failed.py"
            failed_script.write_text("import sys; sys.exit(1)\n", encoding="utf-8")
            negative_script = project_dir / "negative.py"
            negative_script.write_text("import sys; sys.exit(3)\n", encoding="utf-8")
            outside = Path(other) / "outside.py"
            outside.write_text("print('ok')\n", encoding="utf-8")
            states = {
                "not-run": runner.run_experiment(project_dir, failed_script, False)["state"],
                "failed": runner.run_experiment(project_dir, failed_script, True, timeout=30,
                                                isolation="local", consent=True)["state"],
                "negative": runner.run_experiment(project_dir, negative_script, True, timeout=30,
                                                  isolation="local", consent=True)["state"],
            }
            outside_rejected = False
            try:
                runner.run_experiment(project_dir, outside, True)
            except runner.RunnerError:
                outside_rejected = True
            record("M5-05", states == {"not-run": "not-run", "failed": "failed",
                                       "negative": "negative"} and outside_rejected,
                   "states=%s outside=%s" % (states, outside_rejected))

        # M5-06 核心引擎领域常量审计
        forbidden = ["NDSS", "NeurIPS", "USENIX", "ICSE", "AAAI", "NSDI", "CCS",
                     "prompt injection", "sandbox escape", "CVE-", "TIFS"]
        violations = []
        for path in sorted((ROOT / "app").glob("*.py")):
            text = path.read_text(encoding="utf-8")
            for token in forbidden:
                if token in text:
                    violations.append("%s:%s" % (path.name, token))
        record("M5-06", not violations, "violations=%s" % violations)

        # M5-07 非计算机领域模板加载与覆盖
        profile = DomainProfile.load(ROOT / "domain" / "example-bio.json")
        summary = profile.summary()
        bio_rows = coverage.build_coverage(profile.document, [
            paper("pap-cccccccc", "antibiotic resistance in gut microbiota"),
            paper("pap-dddddddd", "antibiotic resistance genes in microbiota"),
        ], [])
        bio_by_term = {row["term"]: row["status"] for row in bio_rows}
        record("M5-07", summary["id"] == "biomed-microbiome"
               and summary["catalog"]["completeness"] == "seed"
               and summary["catalogReady"] is False
               and summary["catalog"]["venueCount"] >= 1
               and bio_by_term.get("antimicrobial resistance") == "covered"
               and bio_by_term.get("microbiome") == "covered",
               "id=%s terms=%s" % (summary["id"], bio_by_term.get("antimicrobial resistance")))

        # M5-08 回归
        suite = subprocess.run([PY, "-B", "-m", "unittest", "discover", "-s", "tests"],
                               cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")
        output = (suite.stdout or "") + (suite.stderr or "")
        ran = next((line for line in output.splitlines() if line.startswith("Ran ")), "")
        count = int(ran.split()[1]) if ran else 0
        record("M5-08", suite.returncode == 0 and count >= 100, "tests=%d" % count)
    finally:
        tmp.cleanup()

    passed = sum(1 for row in RESULTS if row["pass"])
    failed = len(RESULTS) - passed
    print(json.dumps({"acceptance": RESULTS, "passed": passed, "failed": failed},
                     ensure_ascii=False, indent=1))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
