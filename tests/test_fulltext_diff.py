import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.contracts import ContractSet  # noqa: E402
from app.diff import build_diff_table  # noqa: E402
from app.stage2 import _fulltext_digests  # noqa: E402
from app.store import ProjectStore  # noqa: E402


class FakeClient:
    def __init__(self):
        self.user = None

    def complete_json(self, system, user, temperature=0.2, max_tokens=3000):
        self.user = user
        requests = json.loads(user)["neighbors"]
        return {
            "rows": [{"neighborId": item["neighborId"], "risk": "low",
                      "difference": "主题不同", "evidence": "摘要"} for item in requests],
            "overallRisk": "low", "summary": "整体较低",
        }, {"total_tokens": 10}


def _neighbors():
    return [{"neighborId": "nb-%d" % index, "title": "Paper %d" % index,
             "year": 2024, "venue": "arXiv", "source": "arxiv", "abstract": "A"}
            for index in range(1, 4)]


class FulltextDiffTests(unittest.TestCase):
    def test_fulltext_rows_are_marked_and_floor_only_applies_to_abstract(self):
        client = FakeClient()
        diff, _ = build_diff_table(client, {"problemStatement": "p"}, _neighbors(),
                                   fulltext={"nb-1": "全文贡献：新的权限模型"}, compare_limit=3)
        self.assertEqual(diff["rows"][0]["compareLevel"], "fulltext")
        self.assertEqual(diff["rows"][0]["risk"], "low")
        self.assertEqual(diff["rows"][1]["compareLevel"], "abstract-only")
        self.assertEqual(diff["rows"][1]["risk"], "medium")
        self.assertEqual(diff["raisedCount"], 2)
        self.assertEqual(diff["compareLevel"], "mixed")
        self.assertEqual(diff["overallRisk"], "medium")
        self.assertIn("全文贡献：新的权限模型", client.user)
        self.assertIn("fulltext", client.user)

    def test_compare_limit_caps_fulltext(self):
        diff, _ = build_diff_table(FakeClient(), {"problemStatement": "p"}, _neighbors(),
                                   fulltext={"nb-1": "F1", "nb-2": "F2"}, compare_limit=1)
        self.assertEqual([row["compareLevel"] for row in diff["rows"]],
                         ["fulltext", "abstract-only", "abstract-only"])
        self.assertEqual(diff["compareLevel"], "mixed")

    def test_digest_matches_parsed_paper(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "projects"
            store = ProjectStore(data, ContractSet(ROOT / "contracts"))
            project = store.create_project("全文比较")
            paper = store.create_entity(project["id"], "paper", {
                "title": "Prior Defense", "fullTextStatus": "parsed", "year": 2023})
            store.create_entity(project["id"], "claim", {
                "paperId": paper["id"], "text": "过滤器可降低注入成功率", "kind": "result",
                "status": "unverified", "spanIds": []})
            digest = _fulltext_digests(store, project["id"],
                                       [{"neighborId": "nb-1", "title": "Prior Defense"}], limit=3)
            self.assertIn("nb-1", digest)
            self.assertIn("过滤器可降低注入成功率", digest["nb-1"]["text"])
            self.assertEqual(digest["nb-1"]["unitCount"], 1)


if __name__ == "__main__":
    unittest.main()
