import hashlib
import http.client
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import prereg  # noqa: E402
from app.server import Handler, build_api  # noqa: E402

ACCESSED = "2026-12-03T00:00:00Z"


class M4ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data_dir = Path(cls.tmp.name)
        Handler.api = build_api(cls.data_dir)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def request(self, method, path, body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if payload else {}
        connection.request(method, path, body=payload, headers=headers)
        response = connection.getresponse()
        raw = response.read()
        connection.close()
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = raw
        return response.status, parsed

    def new_project(self, name="M4 项目"):
        status, project = self.request("POST", "/api/projects", {"name": name})
        self.assertEqual(status, 201)
        return project["id"]

    def create(self, project_id, entity_type, payload):
        status, record = self.request(
            "POST", "/api/projects/%s/entities/%s" % (project_id, entity_type), payload)
        self.assertEqual(status, 201, record)
        return record

    def gap_payload(self):
        return {
            "statement": "提示注入防御缺少可验证的来源约束。",
            "regionType": "uncovered",
            "confidence": 0.5,
            "searchBoundary": {"queries": ["prompt injection defense"], "databases": ["arxiv"],
                               "accessedAt": ACCESSED},
            "scores": {"novelty": 0.5, "feasibility": 0.5, "impact": 0.5, "evidenceStrength": 0.3},
            "priority": 50,
            "status": "candidate",
        }

    def candidate_payload(self, gap_id):
        return {
            "gapId": gap_id,
            "problemStatement": "为工具调用增加来源约束。",
            "contributionType": "method",
            "falsifiableHypothesis": "引入来源约束可降低注入成功率。",
            "successCriteria": ["攻击成功率下降 30%"],
            "failureCriteria": ["攻击成功率无变化"],
            "ccfTarget": {"minRank": "B", "venues": ["USENIX Security"],
                          "rationale": "系统安全方向", "catalogId": "ccf-seed",
                          "catalogVersion": "7th-seed"},
            "status": "screened",
        }

    def experiment_design(self):
        return {"baseline": "无约束基线", "treatment": "来源约束",
                "metrics": ["攻击成功率"], "stoppingRule": "单轮 200 样本"}

    def write_metrics(self, project_id, design, path="experiments/run-test/metrics.json"):
        document = {
            "schema": "research-metrics/v1",
            "experimentId": "exp-test",
            "designSha256": prereg.design_sha256(design),
            "startedAt": ACCESSED,
            "finishedAt": ACCESSED,
            "environment": {"codeSha256": "a" * 64, "dataSha256": "b" * 64},
            "runs": [{"arm": "strict", "repeat": 1, "exitCode": 0, "values": {}}],
            "aggregates": {},
        }
        target = self.data_dir / project_id / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(document), encoding="utf-8")
        return {"metricsPath": path,
                "metricsSha256": hashlib.sha256(target.read_bytes()).hexdigest()}

    def experiment_payload(self, candidate_id, state="not-run", metrics=None):
        design = self.experiment_design()
        result = {"state": state, "summary": "测试状态：" + state}
        if state != "not-run":
            result["hypothesis"] = "supported"
            if metrics:
                result.update(metrics)
        return {
            "candidateId": candidate_id,
            "design": design,
            "sandbox": {"isolation": "local-restricted-process(not-a-security-boundary)",
                        "permissions": "read-only project copy",
                        "authorizedBy": "user:test" if state != "not-run" else "none",
                        "authorizedAt": ACCESSED},
            "result": result,
        }

    def decision_payload(self, candidate_id, experiment_id, verdict="augment"):
        return {"candidateId": candidate_id, "experimentId": experiment_id,
                "verdict": verdict, "rationale": "测试决策"}

    def test_reports_list_and_read(self):
        project_id = self.new_project("报告项目")
        reports_dir = self.data_dir / project_id / "reports"
        reports_dir.mkdir(parents=True)
        (reports_dir / "stage1-20261203-000000.md").write_text("# 阶段一\n内容\n", encoding="utf-8")
        (reports_dir / "stage2-20261203-000001.json").write_text('{"ok": true}\n', encoding="utf-8")
        (reports_dir / "notes.txt").write_text("ignore me", encoding="utf-8")

        status, payload = self.request("GET", "/api/projects/%s/reports" % project_id)
        self.assertEqual(status, 200)
        names = [row["name"] for row in payload["reports"]]
        self.assertIn("stage1-20261203-000000.md", names)
        self.assertIn("stage2-20261203-000001.json", names)
        self.assertNotIn("notes.txt", names)
        kinds = {row["name"]: row["kind"] for row in payload["reports"]}
        self.assertEqual(kinds["stage1-20261203-000000.md"], "stage1")

        status, record = self.request(
            "GET", "/api/projects/%s/reports/stage1-20261203-000000.md" % project_id)
        self.assertEqual(status, 200)
        self.assertIn("# 阶段一", record["content"])
        self.assertEqual(len(record["sha256"]), 64)
        self.assertIn("markdown", record["mediaType"])

        status, _ = self.request("GET", "/api/projects/%s/reports/missing.md" % project_id)
        self.assertEqual(status, 404)
        status, _ = self.request("GET", "/api/projects/%s/reports/notes.txt" % project_id)
        self.assertEqual(status, 404)

    def test_gap_confirmation_updates_status_and_audit(self):
        project_id = self.new_project("空白确认")
        gap = self.create(project_id, "gap", self.gap_payload())
        status, payload = self.request(
            "POST", "/api/projects/%s/confirmations/gap" % project_id,
            {"gapId": gap["id"], "decision": "approve", "note": "值得验证"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["status"], "approved")
        stored = payload["gap"]["payload"]
        self.assertEqual(stored["status"], "approved")
        self.assertIn("值得验证", stored["notes"])

        status, audit = self.request("GET", "/api/projects/%s/audit" % project_id)
        actions = [row["action"] for row in audit["audit"]]
        self.assertIn("confirmation.gap", actions)

        status, _ = self.request(
            "POST", "/api/projects/%s/confirmations/gap" % project_id,
            {"gapId": gap["id"], "decision": "maybe"})
        self.assertEqual(status, 400)

    def test_gated_gap_approval_requires_screened(self):
        project_id = self.new_project("空白门槛")
        payload = self.gap_payload()
        payload.update({
            "protocolId": "sp-20261204-01",
            "protocolSha256": "a" * 64,
            "screeningLogId": "sp-20261204-01",
            "screeningLogSha256": "b" * 64,
            "dimension": "robustness",
            "evidenceClaimIds": ["clm-abc"],
            "counterexampleSearch": {"executed": True, "queryIds": ["q1"],
                                     "sourcesOk": ["openalex"], "foundCount": 0},
        })
        gap = self.create(project_id, "gap", payload)
        status, body = self.request(
            "POST", "/api/projects/%s/confirmations/gap" % project_id,
            {"gapId": gap["id"], "decision": "approve"})
        self.assertEqual(status, 409)
        self.assertEqual(body["error"]["code"], "CONFLICT")
        status, body = self.request(
            "POST", "/api/projects/%s/confirmations/gap" % project_id,
            {"gapId": gap["id"], "decision": "reject"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["status"], "rejected")

    def test_decision_confirmation_blocks_not_run_proceed(self):
        project_id = self.new_project("决策确认-未执行")
        gap = self.create(project_id, "gap", self.gap_payload())
        candidate = self.create(project_id, "candidate", self.candidate_payload(gap["id"]))
        experiment = self.create(project_id, "experiment", self.experiment_payload(candidate["id"]))
        decision = self.create(project_id, "decision",
                               self.decision_payload(candidate["id"], experiment["id"]))

        status, payload = self.request(
            "POST", "/api/projects/%s/confirmations/decision" % project_id,
            {"decisionId": decision["id"], "verdict": "proceed"})
        self.assertEqual(status, 409)
        self.assertEqual(payload["error"]["code"], "CONFLICT")

        status, payload = self.request(
            "POST", "/api/projects/%s/confirmations/decision" % project_id,
            {"decisionId": decision["id"], "verdict": "revise", "note": "先补实验"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["verdict"], "revise")
        self.assertTrue(payload["decision"]["payload"]["approvals"])

    def test_decision_confirmation_allows_passed_proceed(self):
        project_id = self.new_project("决策确认-已执行")
        gap = self.create(project_id, "gap", self.gap_payload())
        candidate = self.create(project_id, "candidate", self.candidate_payload(gap["id"]))
        metrics = self.write_metrics(project_id, self.experiment_design())
        experiment = self.create(project_id, "experiment",
                                 self.experiment_payload(candidate["id"], state="passed",
                                                         metrics=metrics))
        decision = self.create(project_id, "decision",
                               self.decision_payload(candidate["id"], experiment["id"]))
        status, payload = self.request(
            "POST", "/api/projects/%s/confirmations/decision" % project_id,
            {"decisionId": decision["id"], "verdict": "proceed", "note": "通过，继续写作"})
        self.assertEqual(status, 200, payload)
        self.assertEqual(payload["verdict"], "proceed")
        self.assertEqual(payload["experimentState"], "passed")
        approvals = payload["decision"]["payload"]["approvals"]
        self.assertEqual(approvals[-1]["by"], "user:workbench")

    def test_decision_confirmation_blocks_prereg_without_metrics(self):
        project_id = self.new_project("决策确认-缺指标")
        gap = self.create(project_id, "gap", self.gap_payload())
        candidate = self.create(project_id, "candidate", self.candidate_payload(gap["id"]))
        payload = self.experiment_payload(candidate["id"], state="passed")
        payload["result"].pop("hypothesis", None)
        payload["result"].pop("metricsPath", None)
        payload["result"].pop("metricsSha256", None)
        experiment = self.create(project_id, "experiment", payload)
        decision = self.create(project_id, "decision",
                               self.decision_payload(candidate["id"], experiment["id"]))
        status, body = self.request(
            "POST", "/api/projects/%s/confirmations/decision" % project_id,
            {"decisionId": decision["id"], "verdict": "proceed"})
        self.assertEqual(status, 409, body)
        self.assertEqual(body["error"]["code"], "CONFLICT")

    def test_candidate_scores_reject_unknown_evidence(self):
        project_id = self.new_project("候选评分-引用不存在")
        gap = self.create(project_id, "gap", self.gap_payload())
        payload = self.candidate_payload(gap["id"])
        payload["scores"] = {"validity": {"value": 0.7, "rationale": "缺少依据",
                                          "evidenceRefs": ["clm-00000000"]}}
        status, body = self.request(
            "POST", "/api/projects/%s/entities/candidate" % project_id, payload)
        self.assertEqual(status, 422, body)
        self.assertIn("evidenceRefs", body["error"]["message"])

    def test_claim_conflicts_reject_unknown_claim(self):
        project_id = self.new_project("claim 冲突-引用不存在")
        payload = {"paperId": "pap-12345678", "text": "结论相反", "kind": "result",
                   "status": "unverified",
                   "conflicts": [{"againstClaimId": "clm-00000000", "grade": 4,
                                  "reason": "相反", "comparableConditions": True}]}
        status, body = self.request(
            "POST", "/api/projects/%s/entities/claim" % project_id, payload)
        self.assertEqual(status, 422, body)
        self.assertIn("againstClaimId", body["error"]["message"])

    def test_decision_confirmation_blocks_missing_metrics_file(self):
        project_id = self.new_project("决策确认-指标文件缺失")
        gap = self.create(project_id, "gap", self.gap_payload())
        candidate = self.create(project_id, "candidate", self.candidate_payload(gap["id"]))
        metrics = {"metricsPath": "experiments/missing/metrics.json",
                   "metricsSha256": "d" * 64}
        experiment = self.create(project_id, "experiment",
                                 self.experiment_payload(candidate["id"], state="passed",
                                                         metrics=metrics))
        decision = self.create(project_id, "decision",
                               self.decision_payload(candidate["id"], experiment["id"]))
        status, body = self.request(
            "POST", "/api/projects/%s/confirmations/decision" % project_id,
            {"decisionId": decision["id"], "verdict": "proceed"})
        self.assertEqual(status, 409, body)
        self.assertIn("不存在", body["error"]["message"])

    def test_decision_confirmation_blocks_metrics_hash_mismatch(self):
        project_id = self.new_project("决策确认-指标哈希不一致")
        gap = self.create(project_id, "gap", self.gap_payload())
        candidate = self.create(project_id, "candidate", self.candidate_payload(gap["id"]))
        metrics = self.write_metrics(project_id, self.experiment_design())
        metrics["metricsSha256"] = "e" * 64
        experiment = self.create(project_id, "experiment",
                                 self.experiment_payload(candidate["id"], state="passed",
                                                         metrics=metrics))
        decision = self.create(project_id, "decision",
                               self.decision_payload(candidate["id"], experiment["id"]))
        status, body = self.request(
            "POST", "/api/projects/%s/confirmations/decision" % project_id,
            {"decisionId": decision["id"], "verdict": "proceed"})
        self.assertEqual(status, 409, body)
        self.assertIn("不一致", body["error"]["message"])

    def test_handoff_requires_proceed_then_writes_bundle(self):
        project_id = self.new_project("论文交接")
        gap = self.create(project_id, "gap", self.gap_payload())
        candidate = self.create(project_id, "candidate", self.candidate_payload(gap["id"]))
        paper = self.create(project_id, "paper", {
            "title": "Prompt Injection Defense", "sourceId": "src-1234abcd",
            "ccfRank": "unknown", "paperType": "unknown", "fullTextStatus": "parsed",
            "peerReviewed": False})
        claim = self.create(project_id, "claim", {
            "paperId": paper["id"], "text": "现有防御缺少来源约束。", "kind": "limitation",
            "status": "unverified", "spanIds": ["spn-aaaaaaaa"]})
        self.create(project_id, "evidence_span", {
            "id": "spn-aaaaaaaa", "claimId": claim["id"], "locator": {"page": 3},
            "quote": "existing defenses lack provenance", "sourceSha256": "a" * 64,
            "verified": True, "verifier": "test"})

        metrics = self.write_metrics(project_id, self.experiment_design())
        experiment = self.create(project_id, "experiment",
                                 self.experiment_payload(candidate["id"], state="passed",
                                                         metrics=metrics))
        blocked = self.create(project_id, "decision",
                              self.decision_payload(candidate["id"], experiment["id"]))
        status, payload = self.request(
            "POST", "/api/projects/%s/handoff" % project_id, {"decisionId": blocked["id"]})
        self.assertEqual(status, 409, payload)

        proceed = self.create(project_id, "decision",
                              self.decision_payload(candidate["id"], experiment["id"],
                                                    verdict="proceed"))
        status, payload = self.request(
            "POST", "/api/projects/%s/handoff" % project_id, {"decisionId": proceed["id"]})
        self.assertEqual(status, 201, payload)
        path = Path(payload["path"])
        self.assertTrue(path.is_file())
        self.assertEqual(len(payload["bundleSha256"]), 64)
        bundle = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(bundle["schema"], "research-paper-handoff/v1")
        self.assertEqual(bundle["target"], "paper-author")
        self.assertEqual(bundle["decision"]["id"], proceed["id"])
        self.assertEqual(bundle["checks"]["claims"], 1)
        self.assertTrue(bundle["checks"]["allClaimsHaveSpans"])
        claim_row = bundle["evidence"]["claims"][0]
        self.assertEqual(claim_row["spans"][0]["quote"], "existing defenses lack provenance")
        self.assertTrue(any("provisional" in caveat for caveat in bundle["caveats"]))
        self.assertEqual(len(bundle["bundleSha256"]), 64)
        status, audit = self.request("GET", "/api/projects/%s/audit" % project_id)
        self.assertIn("handoff.export", [row["action"] for row in audit["audit"]])

        status, payload = self.request(
            "POST", "/api/projects/%s/outline" % project_id, {"decisionId": blocked["id"]})
        self.assertEqual(status, 409, payload)

        status, payload = self.request(
            "POST", "/api/projects/%s/outline" % project_id, {"decisionId": proceed["id"]})
        self.assertEqual(status, 201, payload)
        outline_path = Path(payload["path"])
        self.assertTrue(outline_path.is_file())
        self.assertEqual(payload["counts"]["claims"], 1)
        text = outline_path.read_text(encoding="utf-8")
        self.assertIn("# 论文大纲", text)
        self.assertIn("## 2 相关工作", text)
        self.assertIn("## 证据映射", text)
        self.assertIn("existing defenses lack provenance", text)
        self.assertIn("CCF unknown（未匹配本地 CCF seed）", text)
        self.assertIn("本地 CCF seed 目录未包含该 venue", text)
        self.assertEqual(len(payload["outlineSha256"]), 64)
        status, audit = self.request("GET", "/api/projects/%s/audit" % project_id)
        self.assertIn("outline.generate", [row["action"] for row in audit["audit"]])


if __name__ == "__main__":
    unittest.main()
