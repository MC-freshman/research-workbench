import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import conflict  # noqa: E402
from app.contracts import ContractSet  # noqa: E402
from app.store import ProjectStore  # noqa: E402


def claim_payload(status="unverified", **overrides):
    payload = {
        "paperId": "pap-12345678",
        "text": "门控在未决时仍然放行",
        "kind": "result",
        "status": status,
        "spanIds": ["spn-12345678"],
    }
    payload.update(overrides)
    return payload


def high_conflict():
    return {"againstClaimId": "clm-87654321", "grade": 4,
            "reason": "同数据集同指标下结论相反", "comparableConditions": True}


class FakeClient:
    def complete_json(self, *args, **kwargs):
        return {"grade": 4, "comparableConditions": True,
                "reason": "条件可比且方向相反"}, {"totalTokens": 1}


class P6ConflictTest(unittest.TestCase):
    def setUp(self):
        self.contracts = ContractSet(ROOT / "contracts")

    def test_claim_schema_accepts_verification_and_conflicts(self):
        payload = claim_payload(id="clm-12345678", conflicts=[high_conflict()],
                                verification={"state": "contradicted",
                                              "contradictedBy": ["clm-87654321"],
                                              "checkedAt": "2026-12-04T00:00:00Z"})
        self.assertEqual(self.contracts.validate("claim", payload), [])

    def test_claim_schema_rejects_corroborated(self):
        payload = claim_payload(verification={"state": "corroborated"})
        self.assertTrue(self.contracts.validate("claim", payload),
                        "本步不得引入 corroborated 空枚举")
        payload = claim_payload(verification={"state": "unverified",
                                              "corroboratedBy": ["clm-87654321"]})
        self.assertTrue(self.contracts.validate("claim", payload))

    def test_high_grade_sets_contested_and_contradicted(self):
        updated, audit = conflict.apply_conflicts(
            claim_payload(id="clm-12345678"), [high_conflict()],
            checked_at="2026-12-04T00:00:00Z")
        self.assertEqual(updated["status"], "contested")
        self.assertEqual(updated["verification"]["state"], "contradicted")
        self.assertEqual(updated["verification"]["contradictedBy"], ["clm-87654321"])
        self.assertTrue(audit["statusChanged"])
        self.assertFalse(audit["humanPriority"])

    def test_human_supported_wins(self):
        updated, audit = conflict.apply_conflicts(
            claim_payload(id="clm-12345678", status="supported"), [high_conflict()],
            human_status=True, checked_at="2026-12-04T00:00:00Z")
        self.assertEqual(updated["status"], "supported")
        self.assertTrue(audit["humanPriority"])
        self.assertFalse(audit["statusChanged"])

    def test_low_grade_keeps_status_and_marks_single_source(self):
        low = {"againstClaimId": "clm-87654321", "grade": 2,
               "reason": "条件不同，暂不可比", "comparableConditions": False}
        updated, audit = conflict.apply_conflicts(
            claim_payload(id="clm-12345678"), [low],
            checked_at="2026-12-04T00:00:00Z")
        self.assertEqual(updated["status"], "unverified")
        self.assertEqual(updated["verification"]["state"], "single-source")
        self.assertFalse(audit["statusChanged"])

    def test_detect_conflict_uses_llm_judgement(self):
        row, _ = conflict.detect_conflict(FakeClient(), {"id": "clm-12345678"},
                                          {"id": "clm-87654321", "text": "相反结论"})
        self.assertEqual(row["grade"], 4)
        self.assertTrue(row["comparableConditions"])

    def test_record_conflicts_writes_audit(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ProjectStore(Path(tmp), self.contracts)
            project = store.create_project("冲突审计")
            first = store.create_entity(project["id"], "claim",
                                        claim_payload(status="unverified"))
            second = store.create_entity(project["id"], "claim",
                                         claim_payload(status="unverified"))
            record, audit = conflict.record_conflicts(
                store, project["id"], first["id"],
                [dict(high_conflict(), againstClaimId=second["id"])],
                checked_at="2026-12-04T00:00:00Z")
            self.assertEqual(record["payload"]["status"], "contested")
            actions = [row["action"] for row in store.audit(project["id"], 20)]
            self.assertIn("claim.conflict", actions)


if __name__ == "__main__":
    unittest.main()
