import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.contracts import ContractError, ContractSet  # noqa: E402


VALID_SOURCE = {
    "kind": "bibliographic",
    "title": "Example paper",
    "retrievedAt": "2026-12-03T00:00:00Z",
    "url": "https://example.org/paper",
    "trustTier": "peer-reviewed-a",
}


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.contracts = ContractSet(ROOT / "contracts")

    def test_eight_types_loaded(self):
        self.assertEqual(
            set(self.contracts.types()),
            {"source", "paper", "claim", "evidence_span", "gap", "candidate", "experiment", "decision"},
        )

    def test_valid_source_passes(self):
        self.assertEqual(self.contracts.validate("source", VALID_SOURCE), [])

    def test_missing_required_field(self):
        payload = dict(VALID_SOURCE)
        payload.pop("retrievedAt")
        errors = self.contracts.validate("source", payload)
        self.assertTrue(any(err["rule"] == "required" for err in errors))

    def test_enum_violation(self):
        payload = dict(VALID_SOURCE)
        payload["kind"] = "blog"
        errors = self.contracts.validate("source", payload)
        self.assertTrue(any(err["rule"] == "enum" for err in errors))

    def test_additional_property_rejected(self):
        payload = dict(VALID_SOURCE)
        payload["surprise"] = 1
        errors = self.contracts.validate("source", payload)
        self.assertTrue(any(err["rule"] == "additionalProperties" for err in errors))

    def test_id_pattern(self):
        payload = dict(VALID_SOURCE)
        payload["id"] = "Bad Id!"
        errors = self.contracts.validate("source", payload)
        self.assertTrue(any(err["rule"] == "pattern" for err in errors))

    def test_invalid_datetime(self):
        payload = dict(VALID_SOURCE)
        payload["retrievedAt"] = "2026/12/03"
        errors = self.contracts.validate("source", payload)
        self.assertTrue(any(err["rule"] == "format" for err in errors))

    def test_unknown_keyword_rejected_at_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "type": "object",
                "anyOf": [{"required": ["a"]}],
            }
            Path(tmp, "thing.schema.json").write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(ContractError):
                ContractSet(tmp)

    def test_gap_requires_search_boundary(self):
        payload = {
            "statement": "缺口",
            "regionType": "uncovered",
            "confidence": 0.5,
            "scores": {"novelty": 0.5, "feasibility": 0.5, "impact": 0.5, "evidenceStrength": 0.5},
            "status": "candidate",
        }
        errors = self.contracts.validate("gap", payload)
        self.assertTrue(any(err["rule"] == "required" and "searchBoundary" in err["detail"]
                            for err in errors))

    def test_valid_gap_passes(self):
        payload = {
            "statement": "智能体工具权限边界缺少系统化评测",
            "regionType": "partially-covered",
            "confidence": 0.6,
            "searchBoundary": {
                "queries": ["agent permission boundary"],
                "databases": ["openalex"],
                "accessedAt": "2026-12-03T00:00:00Z",
                "unvisited": ["专利库"],
            },
            "scores": {"novelty": 0.6, "feasibility": 0.7, "impact": 0.6, "evidenceStrength": 0.5},
            "status": "candidate",
        }
        self.assertEqual(self.contracts.validate("gap", payload), [])

    def test_unknown_type_raises(self):
        with self.assertRaises(KeyError):
            self.contracts.validate("note", {})

    def test_local_defs_ref_loads_and_validates(self):
        with tempfile.TemporaryDirectory() as tmp:
            schema = {
                "$schema": "https://json-schema.org/draft/2020-12/schema",
                "$defs": {
                    "evidenceRef": {
                        "type": "object",
                        "required": ["claimId"],
                        "properties": {"claimId": {"type": "string", "pattern": "^clm-[a-f0-9]{8}$"}},
                        "additionalProperties": False,
                    }
                },
                "type": "object",
                "required": ["evidence"],
                "properties": {
                    "evidence": {"type": "array", "items": {"$ref": "#/$defs/evidenceRef"}}
                },
                "additionalProperties": False,
            }
            Path(tmp, "thing.schema.json").write_text(json.dumps(schema), encoding="utf-8")
            contracts = ContractSet(tmp)
            self.assertEqual(contracts.validate("thing", {"evidence": [{"claimId": "clm-1234abcd"}]}), [])
            errors = contracts.validate("thing", {"evidence": [{"claimId": "bad"}]})
            self.assertTrue(any(err["rule"] == "pattern" for err in errors))
            errors = contracts.validate("thing", {"evidence": [{"claimId": "clm-1234abcd", "extra": 1}]})
            self.assertTrue(any(err["rule"] == "additionalProperties" for err in errors))

    def test_external_ref_rejected_at_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = {"$defs": {}, "type": "object",
                   "properties": {"x": {"$ref": "other.schema.json#/$defs/a"}}}
            Path(tmp, "thing.schema.json").write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(ContractError):
                ContractSet(tmp)

    def test_unknown_defs_rejected_at_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = {"$defs": {}, "type": "object",
                   "properties": {"x": {"$ref": "#/$defs/missing"}}}
            Path(tmp, "thing.schema.json").write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(ContractError):
                ContractSet(tmp)

    def test_cyclic_ref_rejected_at_load(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = {
                "$defs": {"a": {"$ref": "#/$defs/b"}, "b": {"$ref": "#/$defs/a"}},
                "type": "object",
                "properties": {"x": {"$ref": "#/$defs/a"}},
            }
            Path(tmp, "thing.schema.json").write_text(json.dumps(bad), encoding="utf-8")
            with self.assertRaises(ContractError):
                ContractSet(tmp)


if __name__ == "__main__":
    unittest.main()
