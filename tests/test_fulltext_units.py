"""B3：全文比较的确定性贡献切分。"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import fulltext  # noqa: E402


def _claim(claim_id, kind, text, paper_id="pap-1"):
    return {"id": claim_id, "payload": {"paperId": paper_id, "kind": kind,
                                        "text": text}}


def _span(span_id, claim_id, page, quote="q"):
    return {"id": span_id, "payload": {"claimId": claim_id,
                                       "locator": {"page": page},
                                       "quote": quote}}


class ContributionUnitTests(unittest.TestCase):
    def test_units_sorted_by_page_and_kind(self):
        claims = [_claim("clm-b", "result", "结果单元"),
                  _claim("clm-a", "method", "方法单元")]
        spans = [_span("spn-2", "clm-b", 5), _span("spn-1", "clm-a", 3)]
        units = fulltext.contribution_units("pap-1", claims, spans)
        self.assertEqual([unit["text"] for unit in units], ["方法单元", "结果单元"])
        self.assertEqual(units[0]["pages"], [3])
        self.assertEqual(units[0]["section"], "方法/机制")
        self.assertFalse(units[0]["degraded"])
        self.assertEqual(units[0]["unitId"], "u-pap-1-01")

    def test_missing_span_marks_degraded(self):
        units = fulltext.contribution_units(
            "pap-1", [_claim("clm-a", "method", "方法单元")], [])
        self.assertTrue(units[0]["degraded"])
        self.assertEqual(units[0]["pages"], [])

    def test_unknown_kind_marks_degraded(self):
        units = fulltext.contribution_units(
            "pap-1", [_claim("clm-a", "unknown-kind", "x")],
            [_span("spn-1", "clm-a", 3)])
        self.assertTrue(units[0]["degraded"])
        self.assertEqual(units[0]["section"], "未标注")

    def test_digest_is_deterministic_and_bounded(self):
        claims = [_claim("clm-a", "method", "m" * 2000)]
        spans = [_span("spn-1", "clm-a", 3)]
        first = fulltext.digest("pap-1", claims, spans)
        second = fulltext.digest("pap-1", claims, spans)
        self.assertEqual(first, second)
        self.assertLessEqual(len(first["text"]), 1200)
        self.assertIn("p.3", first["text"])
        self.assertFalse(first["degraded"])


if __name__ == "__main__":
    unittest.main()
