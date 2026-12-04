"""P8：search-v2 三个调用点的桥接往返与失败穿透。"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import contribution, neighbors, query_expand  # noqa: E402
from app.bridge import BridgeClient, BridgeTaskFailed  # noqa: E402
from app.bridge_store import BridgeStore  # noqa: E402

IDEA = {"problemStatement": "提示注入防御", "falsifiableHypothesis": "攻击率下降",
        "contributionType": "method",
        "problem": "提示注入防御", "method": "工具权限绑定", "innovation": "意图约束",
        "facets": {"purpose": "防御", "mechanism": "绑定", "evaluation": "攻击成功率",
                   "application": "LLM agent"}}
NEIGHBORS = [{"neighborId": "nb-1", "title": "Prior", "abstract": "prior work"}]


class _Fail:
    def complete_json(self, *args, **kwargs):
        raise BridgeTaskFailed("req-" + "b" * 24, "deadline exceeded")


class SearchV2BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        self.project = "prj-sv2"
        self.run_id = "run-sv2"

    def tearDown(self):
        self.tmp.cleanup()

    def _client(self, call_site):
        return BridgeClient(self.data, self.project, self.run_id, call_site)

    def _store(self):
        return BridgeStore(self.data, self.project, self.run_id)

    def test_contribution_roundtrip(self):
        client = self._client("contribution")
        with self.assertRaises(Exception) as pending:
            contribution.decompose(client, IDEA)
        task_id = pending.exception.task_id
        self._store().submit_result(task_id, {
            "problem": "提示注入", "method": "权限绑定", "innovation": "意图约束",
            "facets": {"purpose": "防御", "mechanism": "绑定", "evaluation": "攻击率",
                       "application": "agent"}})
        triplet, usage = contribution.decompose(client, IDEA)
        self.assertEqual(triplet["problem"], "提示注入")
        self.assertFalse(triplet["degraded"])

    def test_query_expand_roundtrip(self):
        client = self._client("query_expand")
        with self.assertRaises(Exception) as pending:
            query_expand.expand(client, IDEA, {}, per_dim=1, max_queries=3)
        task_id = pending.exception.task_id
        self._store().submit_result(task_id, {"queries": [
            {"text": "prompt injection defense", "dimension": "synonym"}]})
        queries, degraded, usage = query_expand.expand(client, IDEA, {}, per_dim=1, max_queries=3)
        self.assertFalse(degraded)
        self.assertTrue(any(item["text"] == "prompt injection defense" for item in queries))

    def test_facet_rerank_roundtrip(self):
        client = self._client("neighbors_rerank")
        with self.assertRaises(Exception) as pending:
            neighbors._facet_rerank(client, IDEA, NEIGHBORS, 1)
        task_id = pending.exception.task_id
        self._store().submit_result(task_id, {"scores": [
            {"neighborId": "nb-1", "purpose": 0.8, "mechanism": 0.7,
             "evaluation": 0.6, "application": 0.5}]})
        scores, clamp, status, usage = neighbors._facet_rerank(client, IDEA, NEIGHBORS, 1)
        self.assertEqual(status, "ok")
        self.assertIn("nb-1", scores)

    def test_task_failure_is_not_degraded(self):
        with self.assertRaises(BridgeTaskFailed):
            contribution.decompose(_Fail(), IDEA)
        with self.assertRaises(BridgeTaskFailed):
            query_expand.expand(_Fail(), IDEA, {}, per_dim=1, max_queries=2)
        with self.assertRaises(BridgeTaskFailed):
            neighbors._facet_rerank(_Fail(), IDEA, NEIGHBORS, 1)


if __name__ == "__main__":
    unittest.main()
