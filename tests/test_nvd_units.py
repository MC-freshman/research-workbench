import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import nvd  # noqa: E402

SAMPLE = {
    "id": "CVE-2026-12345",
    "published": "2026-01-02T03:04:05.000",
    "descriptions": [{"lang": "en", "value": "A sandbox escape in an LLM agent runtime."}],
    "metrics": {"cvssMetricV31": [{"cvssData": {"baseSeverity": "HIGH", "baseScore": 8.1}}]},
    "weaknesses": [{"description": [{"lang": "en", "value": "CWE-693"}]}],
}


class NvdTests(unittest.TestCase):
    def test_normalize(self):
        item = nvd._normalize(SAMPLE)
        self.assertEqual(item["id"], "CVE-2026-12345")
        self.assertEqual(item["severity"], "HIGH")
        self.assertEqual(item["score"], 8.1)
        self.assertIn("CWE-693", item["cwes"])
        self.assertIn("sandbox escape", item["description"])

    def test_missing_metrics(self):
        item = nvd._normalize({"id": "CVE-2026-0001", "descriptions": []})
        self.assertEqual(item["severity"], "unknown")
        self.assertIsNone(item["score"])

    def test_weakness_dedup(self):
        sample = dict(SAMPLE)
        sample["weaknesses"] = [{"description": [{"value": "CWE-693"}, {"value": "CWE-693"}]}]
        item = nvd._normalize(sample)
        self.assertEqual(item["cwes"], ["CWE-693"])


if __name__ == "__main__":
    unittest.main()
