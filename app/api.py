"""HTTP API：路由、错误码、请求体上限与路径防护。

错误码约定见 ARCHITECT 冻结的接口契约：
BAD_JSON 400 / FORBIDDEN_PATH 400 / METHOD_NOT_ALLOWED 405 / NOT_FOUND 404 /
CONFLICT 409 / PAYLOAD_TOO_LARGE 413 / SCHEMA_INVALID 422。
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import __version__
from . import graph as graph_mod
from . import recombine as recombine_mod
from .gap_gate import GapGateError, assert_approvable
from .handoff import HandoffError, build_handoff, write_handoff
from .limitations import aggregate_limitations
from .metrics_v1 import MetricsError, verify_file
from .outline import OutlineError, build_outline, write_outline
from .prereg import PreregError, assert_design_unchanged, preregister
from .store import StoreError, utc_now


class HttpError(Exception):
    def __init__(self, status, code, message, details=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.details = details or []


def _error(status, code, message, details=None):
    body = {"error": {"code": code, "message": message}}
    if details:
        body["error"]["details"] = details
    return status, body


class Api:
    def __init__(self, contracts, store, domain, data_dir):
        self.contracts = contracts
        self.store = store
        self.domain = domain
        self.data_dir = Path(data_dir)

    # ---------- 健康 ----------
    def health(self):
        writable = True
        try:
            with tempfile.NamedTemporaryFile(dir=str(self.data_dir), delete=True):
                pass
        except OSError:
            writable = False
        summary = self.domain.summary()
        return {
            "status": "ok",
            "version": __version__,
            "dataDir": str(self.data_dir),
            "dataDirWritable": writable,
            "contractsLoaded": len(self.contracts.types()),
            "contractTypes": self.contracts.types(),
            "domainId": summary["id"],
            "catalogCompleteness": summary["catalog"]["completeness"],
            "catalogReady": summary["catalogReady"],
            "projects": len(self.store.list_projects()),
        }

    def _domain_payload(self):
        return {"summary": self.domain.summary(), "catalog": self.domain.venue_catalog(),
                "sources": self.domain.document.get("sources", []),
                "terms": self.domain.document.get("terms", {}),
                "baselineTemplates": self.domain.document.get("baselineTemplates", []),
                "processTemplates": self.domain.document.get("processTemplates", []),
                "safetyChecks": self.domain.document.get("safetyChecks", [])}

    # ---------- 主入口 ----------
    def handle(self, method, raw_path, body):
        split = urlsplit(raw_path)
        segments = [unquote(part) for part in split.path.split("/") if part]
        if any(part in (".", "..") or "\\" in part for part in segments):
            return _error(400, "FORBIDDEN_PATH", "path traversal is not allowed")
        query = parse_qs(split.query)
        try:
            return self._dispatch(method.upper(), segments, query, body)
        except HttpError as exc:
            return _error(exc.status, exc.code, exc.message, exc.details)
        except StoreError as exc:
            status = {"NOT_FOUND": 404, "CONFLICT": 409,
                      "INVALID_PAYLOAD": 422, "INVALID_PROJECT": 422}.get(exc.code, 500)
            return _error(status, exc.code, exc.message)
        except Exception as exc:  # noqa: BLE001 - 本地工作台需要可读错误而不是栈
            return _error(500, "INTERNAL", str(exc))

    def _dispatch(self, method, segments, query, body):
        if not segments or segments[0] != "api":
            raise HttpError(404, "NOT_FOUND", "unknown path")
        parts = segments[1:]

        if parts == ["health"]:
            if method != "GET":
                raise HttpError(405, "METHOD_NOT_ALLOWED", "use GET")
            return 200, self.health()
        if parts == ["contracts"]:
            if method != "GET":
                raise HttpError(405, "METHOD_NOT_ALLOWED", "use GET")
            return 200, {"validator": "2020-12-strict-subset", "types": self.contracts.list_types()}
        if len(parts) == 2 and parts[0] == "contracts":
            if method != "GET":
                raise HttpError(405, "METHOD_NOT_ALLOWED", "use GET")
            try:
                contract = self.contracts.require(parts[1])
            except KeyError as exc:
                raise HttpError(404, "NOT_FOUND", "unknown contract: " + parts[1]) from exc
            return 200, {"type": contract["type"], "file": contract["file"],
                         "title": contract["title"], "schema": contract["schema"]}
        if parts == ["domain"]:
            if method != "GET":
                raise HttpError(405, "METHOD_NOT_ALLOWED", "use GET")
            return 200, self._domain_payload()

        if parts == ["projects"]:
            if method == "GET":
                return 200, {"projects": self.store.list_projects()}
            if method == "POST":
                payload = self._json_body(body)
                meta = self.store.create_project(
                    payload.get("name"), payload.get("domain", "security-agent"),
                    payload.get("description", ""))
                return 201, meta
            raise HttpError(405, "METHOD_NOT_ALLOWED", "use GET or POST")

        if len(parts) == 2 and parts[0] == "projects":
            if method != "GET":
                raise HttpError(405, "METHOD_NOT_ALLOWED", "use GET")
            return 200, self.store.get_project(parts[1])

        if len(parts) == 3 and parts[0] == "projects" and parts[2] == "stats" and method == "GET":
            return 200, self.store.stats(parts[1])

        if len(parts) == 3 and parts[0] == "projects" and parts[2] == "audit" and method == "GET":
            limit = int((query.get("limit") or ["50"])[0])
            return 200, {"audit": self.store.audit(parts[1], limit)}

        if len(parts) == 3 and parts[0] == "projects" and parts[2] == "export" and method == "GET":
            return 200, self.store.export_bundle(parts[1])

        if len(parts) == 4 and parts[0] == "projects" and parts[2] == "limitations" and parts[3] == "shared":
            if method != "GET":
                raise HttpError(405, "METHOD_NOT_ALLOWED", "use GET")
            return 200, self._shared_limitations(parts[1])

        if len(parts) == 3 and parts[0] == "projects" and parts[2] == "graph":
            if method != "GET":
                raise HttpError(405, "METHOD_NOT_ALLOWED", "use GET")
            return 200, self._read_graph(parts[1])

        if len(parts) == 4 and parts[0] == "projects" and parts[2] == "graph" \
                and parts[3] in ("rules", "bipartite"):
            if method != "GET":
                raise HttpError(405, "METHOD_NOT_ALLOWED", "use GET")
            if parts[3] == "rules":
                return 200, self._graph_rules(parts[1])
            return 200, self._graph_bipartite(parts[1])

        if len(parts) == 3 and parts[0] == "projects" and parts[2] == "reports" and method == "GET":
            return 200, {"reports": self.store.list_reports(parts[1])}

        if len(parts) == 4 and parts[0] == "projects" and parts[2] == "reports" and method == "GET":
            return 200, self.store.read_report(parts[1], parts[3])

        if len(parts) == 4 and parts[0] == "projects" and parts[2] == "confirmations":
            if method != "POST":
                raise HttpError(405, "METHOD_NOT_ALLOWED", "use POST")
            if parts[3] == "gap":
                return 200, self._confirm_gap(parts[1], self._json_body(body))
            if parts[3] == "decision":
                return 200, self._confirm_decision(parts[1], self._json_body(body))
            raise HttpError(404, "NOT_FOUND", "unknown confirmation: " + parts[3])

        if len(parts) == 3 and parts[0] == "projects" and parts[2] == "handoff":
            if method != "POST":
                raise HttpError(405, "METHOD_NOT_ALLOWED", "use POST")
            return 201, self._export_handoff(parts[1], self._json_body(body))

        if len(parts) == 3 and parts[0] == "projects" and parts[2] == "outline":
            if method != "POST":
                raise HttpError(405, "METHOD_NOT_ALLOWED", "use POST")
            return 201, self._generate_outline(parts[1], self._json_body(body))

        if len(parts) == 4 and parts[0] == "projects" and parts[2] == "candidates" \
                and parts[3] in ("facets", "recombine"):
            if parts[3] == "facets":
                if method != "GET":
                    raise HttpError(405, "METHOD_NOT_ALLOWED", "use GET")
                run_id = (query.get("runId") or [None])[0] or None
                pool = recombine_mod.latest_pool(self.store, parts[1], run_id)
                return 200, recombine_mod.pool_view(pool)
            if method != "POST":
                raise HttpError(405, "METHOD_NOT_ALLOWED", "use POST")
            return 201, self._recombine_candidate(parts[1], self._json_body(body))

        if len(parts) == 4 and parts[0] == "projects" and parts[2] == "entities":
            project_id, entity_type = parts[1], parts[3]
            self._require_contract(entity_type)
            if method == "GET":
                limit = int((query.get("limit") or ["100"])[0])
                offset = int((query.get("offset") or ["0"])[0])
                return 200, {"entities": self.store.list_entities(project_id, entity_type, limit, offset),
                             "type": entity_type}
            if method == "POST":
                payload = self._json_body(body)
                if entity_type == "experiment":
                    try:
                        payload = preregister(payload, registered_by="user:api")
                    except PreregError as exc:
                        raise HttpError(409, "CONFLICT", exc.message) from exc
                self._validate(entity_type, payload)
                self._validate_references(project_id, entity_type, payload)
                record = self.store.create_entity(project_id, entity_type, payload)
                if entity_type == "experiment":
                    self.store.audit_event(project_id, "experiment.preregister", {
                        "experimentId": record["id"],
                        "registeredAt": payload["design"]["prereg"]["registeredAt"],
                        "designSha256": payload["design"]["prereg"]["designSha256"]})
                return 201, record
            raise HttpError(405, "METHOD_NOT_ALLOWED", "use GET or POST")

        if len(parts) == 5 and parts[0] == "projects" and parts[2] == "claims" and parts[4] == "evidence":
            if method != "GET":
                raise HttpError(405, "METHOD_NOT_ALLOWED", "use GET")
            return 200, self._claim_evidence(parts[1], parts[3])

        if len(parts) == 5 and parts[0] == "projects" and parts[2] == "experiments" and parts[4] == "provenance":
            if method != "GET":
                raise HttpError(405, "METHOD_NOT_ALLOWED", "use GET")
            return 200, self._experiment_provenance(parts[1], parts[3])

        if len(parts) == 5 and parts[0] == "projects" and parts[2] == "entities":
            project_id, entity_type, entity_id = parts[1], parts[3], parts[4]
            self._require_contract(entity_type)
            if method == "GET":
                return 200, self.store.get_entity(project_id, entity_type, entity_id)
            if method == "PUT":
                payload = self._json_body(body)
                if entity_type == "experiment":
                    existing = self.store.get_entity(project_id, entity_type, entity_id)
                    try:
                        assert_design_unchanged(existing["payload"], payload)
                    except PreregError as exc:
                        raise HttpError(409, "CONFLICT", exc.message) from exc
                    stored_prereg = ((existing["payload"].get("design") or {}).get("prereg"))
                    design = payload.get("design")
                    if stored_prereg and isinstance(design, dict) and "prereg" not in design:
                        payload = dict(payload)
                        payload["design"] = dict(design, prereg=stored_prereg)
                self._validate(entity_type, payload)
                self._validate_references(project_id, entity_type, payload)
                return 200, self.store.update_entity(project_id, entity_type, entity_id, payload)
            if method == "DELETE":
                return 200, self.store.delete_entity(project_id, entity_type, entity_id)
            raise HttpError(405, "METHOD_NOT_ALLOWED", "use GET, PUT or DELETE")

        raise HttpError(404, "NOT_FOUND", "unknown path")

    def _shared_limitations(self, project_id):
        claims = self.store.list_entities(project_id, "claim", limit=500)
        return {"minCount": 3, "claimsScanned": len(claims),
                "shared": aggregate_limitations(claims)}

    # ---------- P7 证据图谱（只读；默认不参与阶段二结论） ----------
    def _read_graph(self, project_id):
        try:
            document = graph_mod.read_graph(self.data_dir, project_id)
        except graph_mod.GraphError as exc:
            status = 404 if exc.code == "NOT_FOUND" else 422
            raise HttpError(status, exc.code, exc.message) from exc
        return {"graph": document, "graphSha256": graph_mod.graph_sha256(document)}

    def _graph_rules(self, project_id):
        graph_payload = self._read_graph(project_id)
        try:
            report = graph_mod.compute_findings(graph_payload["graph"])
        except graph_mod.GraphError as exc:
            raise HttpError(422, exc.code, exc.message) from exc
        return report

    def _graph_bipartite(self, project_id):
        graph_payload = self._read_graph(project_id)
        try:
            return graph_mod.contribution_limitation_bipartite(graph_payload["graph"])
        except graph_mod.GraphError as exc:
            raise HttpError(422, exc.code, exc.message) from exc

    # ---------- 证据链（只读） ----------
    def _claim_evidence(self, project_id, claim_id):
        claim = self.store.get_entity(project_id, "claim", claim_id)
        payload = claim["payload"]
        span_ids = payload.get("spanIds") or []
        spans, missing = [], []
        for span_id in span_ids:
            try:
                span = self.store.get_entity(project_id, "evidence_span", span_id)
            except StoreError:
                missing.append(span_id)
                continue
            spans.append({"id": span["id"], **(span.get("payload") or {})})
        paper = None
        source = None
        if payload.get("paperId"):
            try:
                paper_row = self.store.get_entity(project_id, "paper", payload["paperId"])
                paper = {"id": paper_row["id"], **(paper_row.get("payload") or {})}
                if paper.get("sourceId"):
                    try:
                        source_row = self.store.get_entity(project_id, "source", paper["sourceId"])
                        source = {"id": source_row["id"], **(source_row.get("payload") or {})}
                    except StoreError:
                        source = None
            except StoreError:
                paper = None
        caveats = []
        if not span_ids:
            caveats.append("该主张没有绑定证据片段。")
        for span_id in missing:
            caveats.append("证据片段 %s 缺失，需补链。" % span_id)
        if paper is None:
            caveats.append("未找到关联论文，无法核对全文状态。")
        else:
            full = paper.get("fullTextStatus")
            if full == "metadata-only":
                caveats.append("该论文仅有元数据（摘要/题录），不能作为全文证据。")
            elif full == "missing":
                caveats.append("该论文全文缺失，当前不能作为直接证据。")
            elif full != "parsed":
                caveats.append("该论文全文状态为 %s，引用其结论前需核对原文。" % full)
            if paper.get("retracted"):
                caveats.append("该论文标记为已撤稿，不能作为支持证据。")
            if paper.get("peerReviewed") is False:
                caveats.append("该论文未同行评审（预印本），不能作为正式同行评审证据。")
            if paper.get("ccfRank") == "unknown":
                caveats.append("CCF 等级为 unknown：未匹配本地 CCF seed 目录，"
                               "不代表达到或低于任何 CCF 等级。")
        if source and source.get("trustTier") == "preprint":
            caveats.append("来源为预印本源，未经过同行评审。")
        return {"claim": {"id": claim["id"], **payload}, "paper": paper, "source": source,
                "spans": spans, "missingSpanIds": missing, "caveats": caveats}

    def _experiment_provenance(self, project_id, experiment_id):
        experiment = self.store.get_entity(project_id, "experiment", experiment_id)
        payload = experiment.get("payload") or {}
        design = payload.get("design") or {}
        sandbox = payload.get("sandbox") or {}
        result = payload.get("result") or {}
        evidence = result.get("evidence") or []
        caveats = []
        if result.get("state") == "not-run":
            caveats.append("实验未执行（not-run），不能据此继续写作。")
        tier = str(result.get("isolationTier") or sandbox.get("isolation") or "")
        if result.get("isolationConsent") or "not-a-security-boundary" in tier:
            caveats.append("隔离档位为本机受限进程（%s），不构成安全边界，"
                           "退出码 0 不构成安全或研究结论。" % tier)
        elif tier and tier != "not-run":
            caveats.append("隔离档位为 %s；以 result.isolationEvidenceSha256 回读证据。" % tier)
        if result.get("state") in ("passed", "negative") and not result.get("isolationEvidenceSha256"):
            caveats.append("缺少隔离证据哈希，结果不能作为隔离执行证据。")
        if not evidence:
            caveats.append("没有实验证据文件，结果不可复核。")
        if not result.get("logsSha256"):
            caveats.append("缺少日志哈希，无法校验证据文件未被替换。")
        if result.get("state") in ("passed", "failed", "negative") and not evidence:
            caveats.append("已有结果状态但无证据文件，状态不可复核。")
        return {"experiment": {"id": experiment["id"], **payload},
                "candidateId": payload.get("candidateId"),
                "design": design, "sandbox": sandbox, "result": result,
                "evidence": evidence, "caveats": caveats}

    # ---------- G1 facet 重组 ----------
    def _recombine_catalog(self):
        catalog = self.domain.summary()["catalog"]
        venues = [{"name": row.get("name")}
                  for row in self.domain.venue_catalog().get("venues") or []
                  if row.get("name")]
        return {"id": catalog.get("id"), "version": catalog.get("version"),
                "venues": venues}

    def _recombine_candidate(self, project_id, body):
        gap_id = str(body.get("gapId") or "").strip()
        if not gap_id:
            raise HttpError(400, "BAD_JSON", "need gapId")
        gap = self.store.get_entity(project_id, "gap", gap_id)
        run_id = str(body.get("runId") or "").strip() or None
        pool = recombine_mod.latest_pool(self.store, project_id, run_id)
        try:
            result = recombine_mod.recombine(
                pool, gap, purpose_ids=body.get("purpose") or [],
                mechanism_ids=body.get("mechanism") or [],
                catalog=self._recombine_catalog())
        except recombine_mod.RecombineError as exc:
            status = 409 if exc.code in ("NO_POOL", "NOT_FOUND") else 422
            raise HttpError(status, exc.code, exc.message) from exc
        self._validate("candidate", result["candidate"])
        record = self.store.create_entity(project_id, "candidate", result["candidate"])
        self.store.audit_event(project_id, "candidate.recombine", {
            "candidateId": record["id"], "gapId": gap_id, "runId": result.get("runId"),
            "mode": result.get("mode"), "selections": result.get("selections"),
            "deterministic": True})
        return {"candidate": record, "mode": result.get("mode"),
                "runId": result.get("runId"), "selections": result.get("selections"),
                "caveats": result.get("caveats") or []}

    # ---------- 人工确认点 ----------
    def _confirm_gap(self, project_id, body):
        gap_id = str(body.get("gapId") or "").strip()
        decision = str(body.get("decision") or "").strip()
        note = str(body.get("note") or "").strip()[:500]
        if not gap_id or decision not in ("approve", "reject"):
            raise HttpError(400, "BAD_JSON", "need gapId and decision=approve|reject")
        gap = self.store.get_entity(project_id, "gap", gap_id)
        payload = dict(gap["payload"])
        if decision == "approve":
            try:
                assert_approvable(payload)
            except GapGateError as exc:
                raise HttpError(409, "CONFLICT", exc.message) from exc
        payload["status"] = "approved" if decision == "approve" else "rejected"
        if note:
            payload["notes"] = ((payload.get("notes") or "") + "\n[人工确认] " + note).strip()[:2000]
        self._validate("gap", payload)
        updated = self.store.update_entity(project_id, "gap", gap_id, payload)
        confirmation = {"at": utc_now(), "by": "user:workbench", "decision": decision, "note": note}
        self.store.audit_event(project_id, "confirmation.gap",
                               {"gapId": gap_id, "status": payload["status"], "note": note})
        return {"gapId": gap_id, "status": payload["status"], "gap": updated,
                "confirmation": confirmation}

    def _confirm_decision(self, project_id, body):
        decision_id = str(body.get("decisionId") or "").strip()
        verdict = str(body.get("verdict") or "").strip()
        note = str(body.get("note") or "").strip()[:500]
        if not decision_id or verdict not in ("proceed", "revise", "augment", "stop"):
            raise HttpError(400, "BAD_JSON",
                            "need decisionId and verdict=proceed|revise|augment|stop")
        decision = self.store.get_entity(project_id, "decision", decision_id)
        payload = dict(decision["payload"])
        experiment_state = None
        experiment_id = payload.get("experimentId")
        if verdict == "proceed":
            if not experiment_id:
                raise HttpError(409, "CONFLICT", "决策未绑定实验，不能确认继续写作")
            experiment = self.store.get_entity(project_id, "experiment", experiment_id)
            experiment_payload = experiment["payload"]
            result = experiment_payload.get("result") or {}
            experiment_state = result.get("state")
            if experiment_state == "not-run":
                raise HttpError(409, "CONFLICT",
                                "实验 %s 未执行（not-run），不能确认继续写作；先授权并运行最小实验"
                                % experiment_id)
            design = experiment_payload.get("design") or {}
            if isinstance(design.get("prereg"), dict) and design["prereg"]:
                if not result.get("metricsPath") or not result.get("metricsSha256"):
                    raise HttpError(409, "CONFLICT",
                                    "实验 %s 缺少 metrics.json 或哈希，不能确认继续写作"
                                    % experiment_id)
                metrics_path = Path(str(result["metricsPath"]))
                if not metrics_path.is_absolute():
                    metrics_path = self.store.project_dir(project_id) / metrics_path
                try:
                    verify_file(metrics_path, result["metricsSha256"],
                                design["prereg"].get("designSha256"),
                                design.get("metricSpecs"))
                except MetricsError as exc:
                    raise HttpError(409, "CONFLICT",
                                    "实验 %s 的 metrics 校验失败：%s"
                                    % (experiment_id, exc.message)) from exc
                if result.get("hypothesis") != "supported":
                    raise HttpError(409, "CONFLICT",
                                    "实验 %s 的假设状态为 %s，主指标未全部达标，不能 proceed"
                                    % (experiment_id, result.get("hypothesis") or "缺失"))
        payload["verdict"] = verdict
        approvals = list(payload.get("approvals") or [])
        scope = "人工确认继续写作" if verdict == "proceed" else "人工确认：" + verdict
        if note:
            scope += "；" + note
        approvals.append({"by": "user:workbench", "at": utc_now(), "scope": scope[:500]})
        payload["approvals"] = approvals
        self._validate("decision", payload)
        updated = self.store.update_entity(project_id, "decision", decision_id, payload)
        self.store.audit_event(project_id, "confirmation.decision",
                               {"decisionId": decision_id, "verdict": verdict,
                                "experimentState": experiment_state, "note": note})
        return {"decisionId": decision_id, "verdict": verdict, "experimentState": experiment_state,
                "decision": updated}

    def _export_handoff(self, project_id, body):
        decision_id = str(body.get("decisionId") or "").strip() or None
        try:
            bundle = build_handoff(self.store, project_id, decision_id)
        except HandoffError as exc:
            raise HttpError(409, "CONFLICT", str(exc)) from exc
        path = write_handoff(self.store, project_id, bundle)
        self.store.audit_event(project_id, "handoff.export",
                               {"decisionId": bundle["decision"]["id"], "path": str(path),
                                "bundleSha256": bundle["bundleSha256"]})
        return {"path": str(path), "decisionId": bundle["decision"]["id"],
                "bundleSha256": bundle["bundleSha256"], "checks": bundle["checks"],
                "caveats": bundle["caveats"]}

    def _generate_outline(self, project_id, body):
        decision_id = str(body.get("decisionId") or "").strip() or None
        try:
            outline = build_outline(self.store, project_id, decision_id)
        except (HandoffError, OutlineError) as exc:
            raise HttpError(409, "CONFLICT", str(exc)) from exc
        md_path, json_path = write_outline(self.store, project_id, outline)
        self.store.audit_event(project_id, "outline.generate",
                               {"decisionId": outline.get("decisionId"),
                                "path": str(md_path), "jsonPath": str(json_path),
                                "outlineSha256": outline.get("outlineSha256"),
                                "counts": outline.get("counts")})
        return {"path": str(md_path), "jsonPath": str(json_path),
                "decisionId": outline.get("decisionId"),
                "outlineSha256": outline.get("outlineSha256"),
                "counts": outline.get("counts"), "caveats": outline.get("caveats")}

    # ---------- 辅助 ----------
    def _require_contract(self, entity_type):
        try:
            self.contracts.require(entity_type)
        except KeyError as exc:
            raise HttpError(404, "NOT_FOUND", "unknown entity type: " + entity_type) from exc

    def _json_body(self, body):
        if not body:
            raise HttpError(400, "BAD_JSON", "request body is required")
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise HttpError(400, "BAD_JSON", "invalid JSON body") from exc
        if not isinstance(payload, dict):
            raise HttpError(400, "BAD_JSON", "JSON body must be an object")
        return payload

    def _validate(self, entity_type, payload):
        errors = self.contracts.validate(entity_type, payload)
        if errors:
            raise HttpError(422, "SCHEMA_INVALID",
                            "%s payload violates %s contract" % (entity_type, entity_type), errors)

    def _validate_references(self, project_id, entity_type, payload):
        if entity_type == "candidate":
            scores = payload.get("scores") or {}
            if not scores:
                return
            known = {row["id"] for row in self.store.list_entities(project_id, "claim", 500)}
            known |= {row["id"] for row in self.store.list_entities(project_id, "paper", 500)}
            known |= set(payload.get("nearestNeighborIds") or [])
            missing = sorted({ref for row in scores.values()
                              for ref in (row.get("evidenceRefs") or [])
                              if ref not in known})
            if missing:
                raise HttpError(422, "SCHEMA_INVALID",
                                "评分 evidenceRefs 不存在：%s" % ", ".join(missing))
        elif entity_type == "claim":
            conflicts = payload.get("conflicts") or []
            if not conflicts:
                return
            known = {row["id"] for row in self.store.list_entities(project_id, "claim", 500)}
            missing = sorted({row.get("againstClaimId") for row in conflicts
                              if row.get("againstClaimId") not in known})
            if missing:
                raise HttpError(422, "SCHEMA_INVALID",
                                "conflicts.againstClaimId 不存在：%s" % ", ".join(missing))
