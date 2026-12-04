import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import bridge_store  # noqa: E402
from app.bridge import BridgeClient, BridgePending, BridgeTaskFailed  # noqa: E402
from app.bridge_store import BridgeError, BridgeStore  # noqa: E402


class BridgeStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = BridgeStore(self.temp.name, "prj-test", "stage1-test")

    def tearDown(self):
        self.temp.cleanup()

    def _task(self):
        return self.store.ensure_task(
            self.store.task_id("extract_claims", "v1", "S", "U"),
            "extract_claims", "v1", "S", "U")

    def test_same_input_same_task_id(self):
        first = self.store.task_id("extract_claims", "v1", "S", "U")
        second = self.store.task_id("extract_claims", "v1", "S", "U")
        other = self.store.task_id("extract_claims", "v1", "S", "U2")
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)
        self.assertRegex(first, r"^req-[0-9a-f]{24}$")

    def test_submit_is_idempotent_and_conflict_rejected(self):
        task = self._task()
        result = {"claims": [{"kind": "method", "text": "t", "quote": "q"}]}
        first = self.store.submit_result(task["taskId"], result)
        second = self.store.submit_result(task["taskId"], result)
        self.assertEqual(first["status"], "accepted")
        self.assertEqual(second["status"], "replayed")
        with self.assertRaises(BridgeError) as ctx:
            self.store.submit_result(task["taskId"], {"claims": []})
        self.assertEqual(ctx.exception.code, "IDEMPOTENCY_CONFLICT")

    def test_forbidden_system_fields_are_rejected(self):
        task = self._task()
        with self.assertRaises(BridgeError) as ctx:
            self.store.validate_result(task["taskId"],
                                       {"claims": [{"quote": "q", "verified": True}]})
        self.assertEqual(ctx.exception.code, "FORBIDDEN_FIELD")
        with self.assertRaises(BridgeError):
            self.store.validate_result(task["taskId"],
                                       {"sourceSha256": "a" * 64})

    def test_result_size_is_capped(self):
        task = self._task()
        with self.assertRaises(BridgeError) as ctx:
            self.store.validate_result(task["taskId"], {"claims": ["x" * 300000]})
        self.assertEqual(ctx.exception.code, "RESULT_TOO_LARGE")

    def test_path_traversal_rejected(self):
        with self.assertRaises(BridgeError):
            BridgeStore(self.temp.name, "../escape", "run")
        with self.assertRaises(BridgeError):
            self.store.status("../req-000000000000000000000000")

    def test_deadline_expiry_rejects_late_submit(self):
        task = self.store.ensure_task(
            self.store.task_id("extract_claims", "v1", "S", "late"),
            "extract_claims", "v1", "S", "late", ttl_seconds=1)
        future = bridge_store.utcnow() + timedelta(seconds=5)
        with mock.patch("app.bridge_store.utcnow", return_value=future):
            status = self.store.status(task["taskId"])
            self.assertEqual(status["status"], "expired")
            with self.assertRaises(BridgeError) as ctx:
                self.store.submit_result(task["taskId"], {"claims": []})
        self.assertEqual(ctx.exception.code, "TASK_EXPIRED")

    def test_task_budget_rejects_new_tasks_only(self):
        store = BridgeStore(self.temp.name, "prj-budget", "run-budget", max_tasks=1)
        first = store.ensure_task(store.task_id("extract_claims", "v1", "S", "U1"),
                                  "extract_claims", "v1", "S", "U1")
        self.assertEqual(first["status"], "queued")
        self.assertEqual(store.ensure_task(first["taskId"], "extract_claims", "v1",
                                           "S", "U1")["taskId"], first["taskId"])
        with self.assertRaises(BridgeError) as ctx:
            store.ensure_task(store.task_id("extract_claims", "v1", "S", "U2"),
                              "extract_claims", "v1", "S", "U2")
        self.assertEqual(ctx.exception.code, "TASK_BUDGET")

    def test_lease_then_result(self):
        task = self._task()
        leased = self.store.next_task()
        self.assertEqual(leased["taskId"], task["taskId"])
        self.assertEqual(leased["status"], "leased")
        self.assertIsNone(self.store.next_task())
        self.store.submit_result(task["taskId"], {"claims": []})
        self.assertEqual(self.store.status(task["taskId"])["status"], "accepted")


class BridgeClientExpiryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.temp.cleanup()

    def test_expired_task_fails_instead_of_pausing_forever(self):
        client = BridgeClient(self.temp.name, "prj-test", "stage1-test",
                              "synthesize_gaps", ttl_seconds=1)
        with self.assertRaises(BridgePending):
            client.complete_json("S", "U")
        future = bridge_store.utcnow() + timedelta(seconds=5)
        with mock.patch("app.bridge_store.utcnow", return_value=future):
            with self.assertRaises(BridgeTaskFailed):
                client.complete_json("S", "U")


if __name__ == "__main__":
    unittest.main()
