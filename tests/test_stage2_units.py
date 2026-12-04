import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import adversarial, ccf, diff, neighbors, runner  # noqa: E402
from app.candidates import CandidateError, build_candidate  # noqa: E402
from app.experiment_design import ExperimentDesignError, design_experiment  # noqa: E402
from app.stage2 import _decision, _diff_section  # noqa: E402

CATALOG = {"id": "ccf-7th-2026", "version": "2026-03-31", "completeness": "seed"}


class FakeClient:
    def __init__(self, payload):
        self.payload = payload

    def complete_json(self, *args, **kwargs):
        return self.payload, {"total_tokens": 10}


VALID_CANDIDATE = {
    "problemStatement": "系统评测智能体工具权限边界",
    "searchQuery": "LLM agent tool permission boundary",
    "contributionType": "empirical",
    "falsifiableHypothesis": "权限白名单可把越权调用率降到 1% 以下且任务成功率下降不超过 5%",
    "successCriteria": ["越权调用率 < 1%"],
    "failureCriteria": ["越权调用率 >= 5%"],
    "ccfTarget": {"minRank": "B", "venues": ["NDSS"], "rationale": "系统与实证贡献"},
    "risks": ["任务集偏差"],
}


class CandidateTests(unittest.TestCase):
    def test_valid(self):
        candidate, query, _ = build_candidate(FakeClient(VALID_CANDIDATE), {"statement": "gap"}, CATALOG)
        self.assertEqual(candidate["contributionType"], "empirical")
        self.assertEqual(candidate["ccfTarget"]["catalogId"], "ccf-7th-2026")
        self.assertIn("agent", query)

    def test_invalid_contribution(self):
        payload = dict(VALID_CANDIDATE)
        payload["contributionType"] = "blog"
        with self.assertRaises(CandidateError):
            build_candidate(FakeClient(payload), {"statement": "gap"}, CATALOG)


class NeighborDedupTests(unittest.TestCase):
    def test_merge_same_doi(self):
        records = [
            {"source": "openalex", "doi": "10.1/x", "title": "A", "abstract": "short", "kind": "paper"},
            {"source": "semanticscholar", "doi": "10.1/X", "title": "A", "abstract": "longer abstract", "kind": "paper"},
        ]
        merged = neighbors._dedup(records)
        self.assertEqual(len(merged), 1)
        self.assertEqual(sorted(merged[0]["sources"]), ["openalex", "semanticscholar"])
        self.assertEqual(merged[0]["abstract"], "longer abstract")


class DiffTests(unittest.TestCase):
    def test_missing_neighbors_get_defaults(self):
        client = FakeClient({"rows": [{"neighborId": "nb-01", "difference": "差异",
                                       "risk": "high", "evidence": "标题重合"}],
                             "overallRisk": "high", "summary": "有撞题"})
        rows, _ = diff.build_diff_table(client, {"problemStatement": "p"}, [
            {"neighborId": "nb-01", "title": "t1", "source": "openalex"},
            {"neighborId": "nb-02", "title": "t2", "source": "arxiv"},
        ])
        self.assertEqual(len(rows["rows"]), 2)
        self.assertEqual(rows["rows"][1]["risk"], "medium")
        self.assertEqual(rows["rows"][1]["difference"], "未评估")
        self.assertEqual(rows["compareLevel"], "abstract-only")
        self.assertTrue(all(row["compareLevel"] == "abstract-only" for row in rows["rows"]))

    def test_abstract_only_low_is_raised(self):
        client = FakeClient({"rows": [{"neighborId": "nb-01", "difference": "仅主题相关",
                                       "risk": "low", "evidence": "摘要线索"}],
                             "overallRisk": "low", "summary": "整体低风险"})
        table, _ = diff.build_diff_table(client, {"problemStatement": "p"}, [
            {"neighborId": "nb-01", "title": "t1", "source": "openalex"},
        ])
        self.assertEqual(table["rows"][0]["risk"], "medium")
        self.assertEqual(table["rows"][0]["compareLevel"], "abstract-only")
        self.assertEqual(table["raisedCount"], 1)
        self.assertEqual(table["overallRisk"], "medium")


class ReportSectionTests(unittest.TestCase):
    def test_diff_section_mentions_compare_level(self):
        table = {
            "rows": [{"neighborId": "nb-01", "title": "t", "source": "openalex", "year": 2025,
                      "risk": "medium", "compareLevel": "abstract-only", "difference": "差异"}],
            "overallRisk": "medium",
            "compareLevel": "abstract-only",
            "raisedCount": 1,
            "summary": "部分重合",
        }
        text = "\n".join(_diff_section(table))
        self.assertIn("compareLevel", text)
        self.assertIn("abstract-only", text)
        self.assertIn("比较层级", text)
        self.assertIn("1 条原判 low", text)


class AdversarialTests(unittest.TestCase):
    def test_dimension_and_severity_normalization(self):
        client = FakeClient({"blocking": [{"severity": "critical", "claim": "撞题严重",
                                           "evidence": "e", "whyItBlocks": "w"}],
                             "overclaims": [{"claim": "过度", "why": "无证据"}],
                             "checkedDimensions": []})
        result, _ = adversarial.red_team(client, {"problemStatement": "p"}, [], {})
        self.assertEqual(result["blocking"][0]["severity"], "medium")
        self.assertEqual(result["checkedDimensions"], ["unreported"])
        self.assertEqual(len(result["overclaims"]), 1)

    def test_evidence_excuse_is_demoted(self):
        client = FakeClient({"blocking": [{"severity": "high", "claim": "缺少实验证据",
                                           "evidence": "无实验数据支持",
                                           "whyItBlocks": "缺乏实验证据支持该假设"}],
                             "checkedDimensions": ["evaluation"]})
        result, _ = adversarial.red_team(client, {"problemStatement": "p"}, [], {})
        self.assertEqual(result["blocking"], [])
        self.assertEqual(len(result["demoted"]), 1)
        self.assertEqual(result["demoted"][0]["severity"], "medium")


class CcfTests(unittest.TestCase):
    def test_seed_caps_a_to_b(self):
        client = FakeClient({"rank": "A", "venues": ["S&P"], "rationale": "r", "shortfalls": []})
        result, _ = ccf.assess_ccf(client, {"problemStatement": "p"}, {}, {"blocking": []}, CATALOG)
        self.assertEqual(result["rank"], "B")
        self.assertTrue(result["provisional"])
        self.assertEqual(result["shortfalls"], ["未提供短板说明"])

    def test_high_blocker_unknown(self):
        client = FakeClient({"rank": "B", "venues": ["NDSS"], "rationale": "r", "shortfalls": ["s"]})
        result, _ = ccf.assess_ccf(client, {"problemStatement": "p"}, {},
                                   {"blocking": [{"severity": "high"}]}, CATALOG)
        self.assertEqual(result["rank"], "unknown")

    def test_venues_filtered_by_catalog(self):
        catalog = dict(CATALOG)
        catalog["venues"] = [{"name": "Network and Distributed System Security Symposium",
                              "short": "NDSS", "rank": "A"}]
        client = FakeClient({"rank": "B", "venues": ["NDSS", "Journal of Irrelevant"],
                             "rationale": "r", "shortfalls": ["s"]})
        result, _ = ccf.assess_ccf(client, {"problemStatement": "p"}, {}, {"blocking": []}, catalog)
        self.assertEqual(result["venues"], ["NDSS"])


class DesignTests(unittest.TestCase):
    def test_valid_design(self):
        client = FakeClient({"baseline": "无防护", "treatment": "白名单", "ablations": ["去参数校验"],
                             "metrics": ["越权率"], "stoppingRule": "两轮差异<1%", "repetitions": 2,
                             "threatModel": "恶意工具输出", "negativeTests": ["合法调用被拒"],
                             "scriptHint": "统计越权调用"})
        design, notes, _ = design_experiment(client, {"problemStatement": "p"}, {"rank": "B"})
        self.assertEqual(design["repetitions"], 2)
        self.assertIn("威胁模型", notes)

    def test_missing_metrics_rejected(self):
        client = FakeClient({"baseline": "b", "treatment": "t", "metrics": [],
                             "stoppingRule": "s", "repetitions": 1})
        with self.assertRaises(ExperimentDesignError):
            design_experiment(client, {"problemStatement": "p"}, {"rank": "B"})


class RunnerTests(unittest.TestCase):
    def test_unauthorized_not_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = runner.run_experiment(Path(tmp), Path(tmp) / "x.py", False)
            self.assertEqual(result["state"], "not-run")

    def test_authorized_passed(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            script = project / "exp.py"
            script.write_text("print('ok')\n", encoding="utf-8")
            result = runner.run_experiment(project, script, True, timeout=30,
                                           isolation="local", consent=True)
            self.assertEqual(result["state"], "passed")
            self.assertTrue(result["sandbox"]["codeSha256"])
            self.assertIn("not-a-security-boundary", result["sandbox"]["isolation"])

    def test_negative_exit_code(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            script = project / "exp.py"
            script.write_text("import sys; sys.exit(3)\n", encoding="utf-8")
            result = runner.run_experiment(project, script, True, timeout=30,
                                           isolation="local", consent=True)
            self.assertEqual(result["state"], "negative")

    def test_timeout(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            script = project / "exp.py"
            script.write_text("import time; time.sleep(3)\n", encoding="utf-8")
            result = runner.run_experiment(project, script, True, timeout=1,
                                           isolation="local", consent=True)
            self.assertEqual(result["state"], "failed")
            self.assertTrue(result["timedOut"])

    def test_script_outside_project_rejected(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as other:
            script = Path(other) / "exp.py"
            script.write_text("print('ok')\n", encoding="utf-8")
            with self.assertRaises(runner.RunnerError):
                runner.run_experiment(Path(tmp), script, True)


class DecisionTests(unittest.TestCase):
    def _experiment(self, state):
        return {"payload": {"result": {"state": state}}}

    def test_high_blocker_stop(self):
        verdict, _ = _decision({}, self._experiment("not-run"),
                               {"blocking": [{"severity": "high", "claim": "撞题"}]},
                               {"rank": "B"})
        self.assertEqual(verdict, "stop")

    def test_not_run_augment(self):
        verdict, _ = _decision({}, self._experiment("not-run"), {"blocking": []}, {"rank": "B"})
        self.assertEqual(verdict, "augment")

    def test_passed_and_b_without_prereg_is_not_conclusion(self):
        verdict, rationale = _decision({}, self._experiment("passed"),
                                       {"blocking": []}, {"rank": "B"})
        self.assertEqual(verdict, "augment")
        self.assertIn("不构成", rationale)

    def test_negative_revise(self):
        verdict, _ = _decision({}, self._experiment("negative"), {"blocking": []}, {"rank": "B"})
        self.assertEqual(verdict, "revise")


if __name__ == "__main__":
    unittest.main()
