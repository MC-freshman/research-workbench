import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.limitations import aggregate_limitations  # noqa: E402
from app.server import build_api  # noqa: E402
from app.stage1 import _shared_limitations_section  # noqa: E402


class LimitationTests(unittest.TestCase):
    def _claims(self):
        return [
            {"id": "clm-1", "payload": {"paperId": "pap-1", "kind": "limitation",
                                        "text": "现有防御缺少来源约束和评测。"}},
            {"id": "clm-2", "payload": {"paperId": "pap-2", "kind": "limitation",
                                        "text": "现有防御缺少来源约束与评测。"}},
            {"id": "clm-3", "payload": {"paperId": "pap-3", "kind": "limitation",
                                        "text": "现有防御缺少来源约束，也缺少评测。"}},
            {"id": "clm-4", "payload": {"paperId": "pap-4", "kind": "limitation",
                                        "text": "数据集规模过小。"}},
        ]

    def test_aggregate_shared_limitations(self):
        shared = aggregate_limitations(self._claims())
        self.assertEqual(len(shared), 1)
        self.assertEqual(shared[0]["count"], 3)
        self.assertEqual(shared[0]["paperCount"], 3)
        self.assertEqual(shared[0]["claimIds"], ["clm-1", "clm-2", "clm-3"])

    def test_report_section_mentions_threshold(self):
        lines = _shared_limitations_section(self._claims())
        text = "\n".join(lines)
        self.assertIn("共享局限", text)
        self.assertIn("至少 3 篇", text)
        self.assertIn("clm-1", text)

    def test_api_endpoint(self):
        with tempfile.TemporaryDirectory() as tmp:
            api = build_api(Path(tmp))
            project = api.store.create_project("共享局限测试")
            for index, claim in enumerate(self._claims()):
                payload = dict(claim["payload"])
                payload["id"] = claim["id"]
                api.store.create_entity(project["id"], "claim", payload)
            status, data = api.handle("GET", "/api/projects/%s/limitations/shared" % project["id"], None)
            self.assertEqual(status, 200)
            self.assertEqual(data["minCount"], 3)
            self.assertEqual(len(data["shared"]), 1)
            self.assertEqual(data["shared"][0]["count"], 3)


if __name__ == "__main__":
    unittest.main()
