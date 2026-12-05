import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import graph  # noqa: E402
from app.api import Api  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.domain import DomainProfile  # noqa: E402
from app.store import ProjectStore  # noqa: E402


def _nodes():
    return [
        {"id": "clm-method-a", "kind": "claim",
         "label": "SecBench evaluates tool-boundary sandboxing", "spanIds": ["spn-0001"],
         "family": "static-policy", "claimStatus": "supported"},
        {"id": "clm-method-b", "kind": "claim",
         "label": "GuardFlow static policy engine", "spanIds": ["spn-0002"],
         "family": "static-policy"},
        {"id": "clm-method-c", "kind": "claim",
         "label": "AsyncGuard concurrent scheduler", "spanIds": ["spn-0003"]},
        {"id": "clm-method-d", "kind": "claim",
         "label": "FailOpenGuard prompt filter", "spanIds": ["spn-0004"]},
        {"id": "clm-method-e", "kind": "claim",
         "label": "RateLimiter token bucket", "spanIds": ["spn-0005"]},
        {"id": "clm-method-f", "kind": "claim",
         "label": "CommitTimeAuthZ gate", "spanIds": ["spn-0006"],
         "claimStatus": "supported"},
        {"id": "clm-method-g", "kind": "claim",
         "label": "OrderGuard scheduler", "spanIds": ["spn-0014"],
         "family": "static-policy"},
        {"id": "asm-sequential", "kind": "assumption",
         "label": "tool calls are sequential", "spanIds": ["spn-0007"]},
        {"id": "asm-concurrent", "kind": "assumption",
         "label": "concurrent tool calls dominate", "spanIds": ["spn-0008"]},
        {"id": "bm-seqbench", "kind": "benchmark",
         "label": "SecBench sequential tool benchmark", "spanIds": ["spn-0009"],
         "testsAssumptions": ["asm-sequential"]},
        {"id": "bm-vision", "kind": "benchmark",
         "label": "image classification benchmark", "spanIds": ["spn-0010"]},
        {"id": "cnd-injection", "kind": "condition",
         "label": "adversarial prompt injection", "spanIds": ["spn-0011"]},
        {"id": "cnd-burst", "kind": "condition",
         "label": "burst traffic", "spanIds": ["spn-0012"]},
        {"id": "lim-cost", "kind": "limitation",
         "label": "inference cost overhead", "spanIds": ["spn-0013"]},
        {"id": "asm-tool-seq", "kind": "assumption",
         "label": "tool calls sequential", "spanIds": ["spn-0015"]},
        {"id": "bm-order", "kind": "benchmark",
         "label": "sequential tool benchmark", "spanIds": ["spn-0016"]},
        {"id": "lim-solved", "kind": "limitation", "label": "prompt leakage",
         "spanIds": ["spn-0017"], "resolution": "solved"},
        {"id": "lim-open", "kind": "limitation", "label": "cross-tenant isolation",
         "spanIds": ["spn-0018"], "resolution": "open"},
        {"id": "lim-unknown", "kind": "limitation", "label": "latency overhead",
         "spanIds": ["spn-0019"], "resolution": "unknown"},
        {"id": "ctr-incremental", "kind": "contribution", "label": "reuse prompt filter",
         "spanIds": ["spn-0020"]},
        {"id": "ctr-novel", "kind": "contribution", "label": "tenant-aware gate",
         "spanIds": ["spn-0021"]},
        {"id": "ctr-unknown", "kind": "contribution", "label": "latency-aware scheduler",
         "spanIds": ["spn-0022"]},
        {"id": "ctr-none", "kind": "contribution", "label": "unlinked idea",
         "spanIds": ["spn-0023"]},
    ]


def _edges():
    return [
        # R1：strong cover（benchmark 声明覆盖该假设）→ 不应出候选
        {"id": "e-001", "type": "assumes", "from": "clm-method-a", "to": "asm-sequential",
         "spanIds": ["spn-0007"]},
        {"id": "e-002", "type": "evaluated_on", "from": "clm-method-a", "to": "bm-seqbench",
         "spanIds": ["spn-0009"]},
        # R1：无任何 evaluated_on → 非降级候选
        {"id": "e-003", "type": "assumes", "from": "clm-method-b", "to": "asm-concurrent",
         "spanIds": ["spn-0008"]},
        # R1：有评估但语义不匹配 → 降级候选
        {"id": "e-004", "type": "assumes", "from": "clm-method-c", "to": "asm-concurrent",
         "spanIds": ["spn-0008"]},
        {"id": "e-005", "type": "evaluated_on", "from": "clm-method-c", "to": "bm-vision",
         "spanIds": ["spn-0010"]},
        # R2：有处理声明但不匹配该条件 → 降级候选
        {"id": "e-006", "type": "fails_under", "from": "clm-method-d", "to": "cnd-injection",
         "spanIds": ["spn-0011"]},
        {"id": "e-007", "type": "addresses", "from": "clm-method-d", "to": "lim-cost",
         "spanIds": ["spn-0013"]},
        # R2：同一条件被精确声明处理 → 不应出候选
        {"id": "e-008", "type": "fails_under", "from": "clm-method-e", "to": "cnd-burst",
         "spanIds": ["spn-0012"]},
        {"id": "e-009", "type": "addresses", "from": "clm-method-e", "to": "cnd-burst",
         "spanIds": ["spn-0012"]},
        # R2：无任何处理声明 → 非降级候选
        {"id": "e-010", "type": "fails_under", "from": "clm-method-f", "to": "cnd-injection",
         "spanIds": ["spn-0011"]},
        # 语义上无规则使用的边：确认 supports 被接受但不产生候选
        {"id": "e-011", "type": "supports", "from": "clm-method-f", "to": "clm-method-a",
         "spanIds": ["spn-0001"]},
        # R1 弱匹配：标签相似但无显式声明 → 默认为降级覆盖，阈值提高后变候选
        {"id": "e-012", "type": "assumes", "from": "clm-method-g", "to": "asm-tool-seq",
         "spanIds": ["spn-0015"]},
        {"id": "e-013", "type": "evaluated_on", "from": "clm-method-g", "to": "bm-order",
         "spanIds": ["spn-0016"]},
        # R3：同一 benchmark 被同一方法族的两个方法使用 → 上下文空白候选
        {"id": "e-014", "type": "evaluated_on", "from": "clm-method-g", "to": "bm-seqbench",
         "spanIds": ["spn-0009"]},
        # R4：两端均 supported → 非降级矛盾候选
        {"id": "e-015", "type": "contradicts", "from": "clm-method-a", "to": "clm-method-f",
         "spanIds": ["spn-0001"]},
        # R4：两端状态缺失 → 降级矛盾候选
        {"id": "e-016", "type": "contradicts", "from": "clm-method-d", "to": "clm-method-e",
         "spanIds": ["spn-0004"]},
        # C3：真实 contribution → limitation 边
        {"id": "e-017", "type": "addresses", "from": "ctr-incremental", "to": "lim-solved",
         "spanIds": ["spn-0020"]},
        {"id": "e-018", "type": "addresses", "from": "ctr-novel", "to": "lim-solved",
         "spanIds": ["spn-0021"]},
        {"id": "e-019", "type": "addresses", "from": "ctr-novel", "to": "lim-open",
         "spanIds": ["spn-0021"]},
        {"id": "e-020", "type": "addresses", "from": "ctr-unknown", "to": "lim-unknown",
         "spanIds": ["spn-0022"]},
    ]


def _graph():
    return graph.build_graph("prj-aaaaaaaa", _nodes(), _edges(),
                             created_at="2026-12-05T00:00:00Z")


class GraphBuildTests(unittest.TestCase):
    def test_build_validates_and_hashes(self):
        document = _graph()
        self.assertEqual(document["schema"], "research-evidence-graph/v1")
        self.assertEqual(len(document["nodes"]), 23)
        self.assertEqual(len(document["edges"]), 20)
        digest = graph.graph_sha256(document)
        self.assertEqual(len(digest), 64)
        self.assertEqual(digest, graph.graph_sha256(document))

    def test_edge_without_spans_is_rejected(self):
        edges = _edges()
        edges[0] = dict(edges[0])
        edges[0].pop("spanIds")
        with self.assertRaises(graph.GraphError) as caught:
            graph.build_graph("prj-aaaaaaaa", _nodes(), edges)
        self.assertEqual(caught.exception.code, "INVALID_GRAPH")
        self.assertIn("spanIds", caught.exception.message)

    def test_edge_with_empty_spans_is_rejected(self):
        edges = _edges()
        edges[0] = dict(edges[0], spanIds=[])
        with self.assertRaises(graph.GraphError):
            graph.build_graph("prj-aaaaaaaa", _nodes(), edges)

    def test_claim_node_without_spans_is_rejected(self):
        nodes = _nodes()
        nodes[0] = dict(nodes[0])
        nodes[0].pop("spanIds")
        with self.assertRaises(graph.GraphError):
            graph.build_graph("prj-aaaaaaaa", nodes, _edges())

    def test_edge_to_unknown_node_is_rejected(self):
        edges = _edges()
        edges[0] = dict(edges[0], to="asm-missing")
        with self.assertRaises(graph.GraphError) as caught:
            graph.build_graph("prj-aaaaaaaa", _nodes(), edges)
        self.assertIn("unknown node", caught.exception.message)

    def test_edge_ids_are_generated_deterministically(self):
        edges = [dict(item) for item in _edges()]
        for item in edges:
            item.pop("id")
        document = graph.build_graph("prj-aaaaaaaa", _nodes(), edges)
        self.assertEqual([row["id"] for row in document["edges"]],
                         ["e-%03d" % index for index in range(1, 21)])

    def test_roundtrip_write_and_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "prj-aaaaaaaa").mkdir()
            document = _graph()
            path = graph.write_graph(tmp, document)
            self.assertTrue(path.is_file())
            self.assertEqual(graph.read_graph(tmp, "prj-aaaaaaaa"), document)

    def test_read_missing_graph(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "prj-aaaaaaaa").mkdir()
            with self.assertRaises(graph.GraphError) as caught:
                graph.read_graph(tmp, "prj-aaaaaaaa")
            self.assertEqual(caught.exception.code, "NOT_FOUND")
            self.assertFalse((Path(tmp) / "prj-aaaaaaaa" / "graph").exists())


class RuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = graph.compute_findings(_graph())

    def _findings(self, rule):
        return [item for item in self.report["findings"] if item["rule"] == rule]

    def test_r1_hits_and_strong_cover(self):
        rows = self._findings("R1")
        subjects = {item["subject"]["id"] for item in rows}
        self.assertEqual(subjects, {"clm-method-b", "clm-method-c"})
        strong_covered = [item for item in self.report["covered"]
                          if item["rule"] == "R1" and item["subject"]["id"] == "clm-method-a"]
        self.assertEqual(len(strong_covered), 1)
        self.assertFalse(strong_covered[0]["degraded"])

    def test_r1_degraded_flag_is_honest(self):
        rows = {item["subject"]["id"]: item for item in self._findings("R1")}
        self.assertFalse(rows["clm-method-b"]["degraded"])
        self.assertTrue(rows["clm-method-c"]["degraded"])
        self.assertEqual(rows["clm-method-b"]["regionType"], "measurement-gap")
        self.assertEqual(rows["clm-method-c"]["edgeIds"], ["e-004", "e-005"])

    def test_r2_hits_and_exact_cover(self):
        rows = {item["subject"]["id"]: item for item in self._findings("R2")}
        self.assertEqual(set(rows), {"clm-method-d", "clm-method-f"})
        self.assertTrue(rows["clm-method-d"]["degraded"])
        self.assertFalse(rows["clm-method-f"]["degraded"])
        self.assertEqual(rows["clm-method-f"]["regionType"], "uncovered")
        exact = [item for item in self.report["covered"]
                 if item["rule"] == "R2" and item["subject"]["id"] == "clm-method-e"]
        self.assertEqual(len(exact), 1)
        self.assertFalse(exact[0]["degraded"])

    def test_r3_single_family_benchmark(self):
        rows = self._findings("R3")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["subject"]["id"], "bm-seqbench")
        self.assertEqual(row["regionType"], "context-gap")
        self.assertFalse(row["degraded"])
        self.assertEqual(sorted(row["edgeIds"]), ["e-002", "e-014"])

    def test_r4_strong_and_degraded(self):
        rows = {item["subject"]["id"] + "/" + item["target"]["id"]: item
                for item in self._findings("R4")}
        strong = rows["clm-method-a/clm-method-f"]
        self.assertFalse(strong["degraded"])
        self.assertEqual(strong["regionType"], "conflicting-evidence")
        degraded = rows["clm-method-d/clm-method-e"]
        self.assertTrue(degraded["degraded"])

    def test_findings_carry_rule_and_edge_ids(self):
        for item in self.report["findings"]:
            self.assertIn(item["rule"], ("R1", "R2", "R3", "R4"))
            self.assertTrue(item["edgeIds"])
            self.assertTrue(item["spanIds"])
            self.assertIsInstance(item["degraded"], bool)
        self.assertEqual(self.report["rules"]["notImplemented"], [])
        self.assertEqual(self.report["capabilities"]["C3"]["status"], "implemented")
        self.assertEqual(self.report["capabilities"]["C1"]["status"], "partial")

    def test_same_input_is_byte_identical(self):
        first = json.dumps(graph.compute_findings(_graph()), ensure_ascii=False,
                           sort_keys=True, separators=(",", ":"))
        second = json.dumps(graph.compute_findings(_graph()), ensure_ascii=False,
                            sort_keys=True, separators=(",", ":"))
        self.assertEqual(first, second)
        graph_a = _graph()
        graph_b = _graph()
        self.assertEqual(graph.graph_sha256(graph_a), graph.graph_sha256(graph_b))

    def test_no_llm_call(self):
        with mock.patch("app.llm.ChatClient.complete_json",
                        side_effect=AssertionError("rules must not call the model")):
            report = graph.compute_findings(_graph())
        self.assertEqual(report["schema"], "research-graph-rules/v1")

    def test_threshold_change_only_affects_weak_matches(self):
        default_subjects = {item["subject"]["id"] for item in self._findings("R1")}
        self.assertNotIn("clm-method-g", default_subjects)
        weak_cover = [item for item in self.report["covered"]
                      if item["rule"] == "R1" and item["subject"]["id"] == "clm-method-g"]
        self.assertEqual(len(weak_cover), 1)
        self.assertTrue(weak_cover[0]["degraded"])
        strict = graph.compute_findings(_graph(), threshold=0.95)
        strict_subjects = {item["subject"]["id"] for item in strict["findings"]
                           if item["rule"] == "R1"}
        self.assertIn("clm-method-g", strict_subjects)


class ApiRouteTests(unittest.TestCase):
    def _api(self, tmp):
        contracts = ContractSet(ROOT / "contracts")
        store = ProjectStore(tmp, contracts)
        project = store.create_project("p7", "security-agent", "")
        domain = DomainProfile.load(ROOT / "domain" / "security-agent.json")
        return Api(contracts, store, domain, tmp), project["id"]

    def test_graph_routes_are_read_only_and_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            api, project_id = self._api(tmp)
            status, body = api.handle("GET", "/api/projects/%s/graph" % project_id, None)
            self.assertEqual(status, 404)
            self.assertEqual(body["error"]["code"], "NOT_FOUND")
            graph.write_graph(tmp, graph.build_graph(project_id, _nodes(), _edges(),
                                                     created_at="2026-12-05T00:00:00Z"))
            status, body = api.handle("GET", "/api/projects/%s/graph" % project_id, None)
            self.assertEqual(status, 200)
            self.assertEqual(len(body["graphSha256"]), 64)
            status, body = api.handle("GET", "/api/projects/%s/graph/rules" % project_id, None)
            self.assertEqual(status, 200)
            self.assertEqual(body["schema"], "research-graph-rules/v1")
            self.assertEqual(body["summary"]["findings"], 7)
            status, body = api.handle("GET", "/api/projects/%s/graph/bipartite" % project_id,
                                      None)
            self.assertEqual(status, 200)
            self.assertEqual(body["schema"], "research-contribution-limitation-bipartite/v1")
            self.assertEqual(body["summary"]["edges"], 4)
            status, _ = api.handle("POST", "/api/projects/%s/graph" % project_id, b"{}")
            self.assertEqual(status, 405)


class BipartiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = graph.contribution_limitation_bipartite(_graph())
        cls.rows = {row["id"]: row for row in cls.result["contributions"]}

    def test_real_edges_keep_span_ids(self):
        self.assertTrue(self.result["implemented"])
        edges = {row["edgeId"]: row for row in self.result["edges"]}
        self.assertEqual(sorted(edges), ["e-017", "e-018", "e-019", "e-020"])
        for row in edges.values():
            self.assertTrue(row["spanIds"])
        ignored = {row["edgeId"] for row in self.result["ignoredAddresses"]}
        self.assertEqual(ignored, {"e-007", "e-009"})

    def test_positioning_labels(self):
        self.assertEqual(self.rows["ctr-incremental"]["positioning"], "incremental")
        self.assertFalse(self.rows["ctr-incremental"]["degraded"])
        self.assertEqual(self.rows["ctr-novel"]["positioning"], "novel-direction")
        self.assertFalse(self.rows["ctr-novel"]["degraded"])
        self.assertIsNone(self.rows["ctr-unknown"]["positioning"])
        self.assertTrue(self.rows["ctr-unknown"]["degraded"])
        self.assertEqual(self.rows["ctr-none"]["positioning"], "ungrounded")
        self.assertEqual(self.result["summary"]["undetermined"], 1)
        self.assertEqual(self.result["summary"]["byLabel"]["incremental"], 1)

    def test_report_renders_rules_and_bipartite(self):
        lines = (graph.render_findings_report(graph.compute_findings(_graph()))
                 + graph.render_bipartite_report(self.result))
        text = "\n".join(lines)
        self.assertIn("P7 证据图谱", text)
        self.assertIn("R1–R4", text)
        self.assertIn("贡献 × 局限二部图", text)
        self.assertIn("未判定", text)
        self.assertIn("降级覆盖", text)


if __name__ == "__main__":
    unittest.main()
