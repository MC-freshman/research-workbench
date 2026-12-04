"""P6：空白归纳接桥后的失败分层——超时降级、等待穿透。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.bridge import BridgePending, BridgeTaskFailed  # noqa: E402
from app.coverage import synthesize_gaps  # noqa: E402

CLAIMS = [{"id": "clm-1", "payload": {"id": "clm-1", "paperId": "pap-1",
                                      "kind": "method", "text": "工具权限未绑定用户意图"}}]
COVERAGE = [{"term": "tool permission", "terms": ["tool permission"],
             "status": "uncovered", "papers": [], "claimCount": 0}]
META = {"query": "prompt injection", "databases": ["arxiv"],
        "accessedAt": "2026-12-04T00:00:00Z", "unvisited": ["openalex"]}


class _Failing:
    def complete_json(self, *args, **kwargs):
        raise BridgeTaskFailed("req-" + "a" * 24, "deadline exceeded")


class _Waiting:
    def complete_json(self, *args, **kwargs):
        raise BridgePending("req-" + "a" * 24, "run")


class GapBridgeFallbackTests(unittest.TestCase):
    def test_failure_falls_back_to_heuristic_with_error(self):
        gaps, stats = synthesize_gaps(_Failing(), "prompt injection", CLAIMS, COVERAGE, META)
        self.assertTrue(gaps)
        self.assertIn("deadline exceeded", stats.get("error") or "")
        self.assertEqual(gaps[0]["regionType"], "uncovered")

    def test_pending_is_not_swallowed(self):
        with self.assertRaises(BridgePending):
            synthesize_gaps(_Waiting(), "prompt injection", CLAIMS, COVERAGE, META)


if __name__ == "__main__":
    unittest.main()
