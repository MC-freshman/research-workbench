import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.contracts import ContractSet  # noqa: E402
from app.store import ProjectStore, StoreError  # noqa: E402


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = ProjectStore(Path(self.tmp.name), ContractSet(ROOT / "contracts"))
        self.project = self.store.create_project("测试项目", "security-agent", "unit test")

    def tearDown(self):
        self.tmp.cleanup()

    def test_project_files_created(self):
        directory = Path(self.tmp.name) / self.project["id"]
        self.assertTrue((directory / "project.json").is_file())
        self.assertTrue((directory / "db.sqlite").is_file())

    def test_list_and_get_project(self):
        projects = self.store.list_projects()
        self.assertEqual([item["id"] for item in projects], [self.project["id"]])
        self.assertEqual(self.store.get_project(self.project["id"])["name"], "测试项目")

    def test_entity_roundtrip(self):
        record = self.store.create_entity(self.project["id"], "source", {
            "kind": "production",
            "title": "CVE-2026-0001 记录",
            "retrievedAt": "2026-12-03T00:00:00Z",
        })
        fetched = self.store.get_entity(self.project["id"], "source", record["id"])
        self.assertEqual(fetched["payload"]["title"], "CVE-2026-0001 记录")
        self.assertEqual(fetched["sha256"], record["sha256"])
        listed = self.store.list_entities(self.project["id"], "source")
        self.assertEqual(len(listed), 1)

    def test_duplicate_id_conflict(self):
        payload = {"id": "src-abcdef12", "kind": "code", "title": "repo", "retrievedAt": "2026-12-03T00:00:00Z"}
        self.store.create_entity(self.project["id"], "source", payload)
        with self.assertRaises(StoreError) as ctx:
            self.store.create_entity(self.project["id"], "source", payload)
        self.assertEqual(ctx.exception.code, "CONFLICT")

    def test_update_changes_hash(self):
        record = self.store.create_entity(self.project["id"], "source", {
            "kind": "code", "title": "repo", "retrievedAt": "2026-12-03T00:00:00Z"})
        updated = self.store.update_entity(self.project["id"], "source", record["id"], {
            "kind": "code", "title": "repo v2", "retrievedAt": "2026-12-03T00:00:00Z"})
        self.assertNotEqual(updated["sha256"], record["sha256"])
        self.assertEqual(updated["payload"]["title"], "repo v2")

    def test_delete_entity(self):
        record = self.store.create_entity(self.project["id"], "source", {
            "kind": "code", "title": "repo", "retrievedAt": "2026-12-03T00:00:00Z"})
        self.store.delete_entity(self.project["id"], "source", record["id"])
        with self.assertRaises(StoreError):
            self.store.get_entity(self.project["id"], "source", record["id"])

    def test_stats_and_audit(self):
        self.store.create_entity(self.project["id"], "source", {
            "kind": "code", "title": "repo", "retrievedAt": "2026-12-03T00:00:00Z"})
        stats = self.store.stats(self.project["id"])
        self.assertEqual(stats["total"], 1)
        self.assertEqual(stats["byType"]["source"], 1)
        actions = [row["action"] for row in self.store.audit(self.project["id"])]
        self.assertIn("project.create", actions)
        self.assertIn("entity.create", actions)

    def test_invalid_project_id(self):
        with self.assertRaises(StoreError):
            self.store.get_project("../escape")

    def test_export_bundle(self):
        self.store.create_entity(self.project["id"], "source", {
            "kind": "code", "title": "repo", "retrievedAt": "2026-12-03T00:00:00Z"})
        bundle = self.store.export_bundle(self.project["id"])
        self.assertEqual(bundle["counts"]["source"], 1)
        self.assertEqual(len(bundle["bundleSha256"]), 64)


if __name__ == "__main__":
    unittest.main()
