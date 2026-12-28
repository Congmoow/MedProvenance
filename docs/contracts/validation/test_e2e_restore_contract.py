"""Check the HTTP fixture's Ref selection and restore request against OpenAPI."""

from pathlib import Path
from runpy import run_path
import unittest
from uuid import UUID

from jsonschema import Draft202012Validator
import yaml


HERE = Path(__file__).resolve().parent
DRIVER = run_path(str(HERE / "e2e_acceptance.py"))
SPEC = yaml.safe_load((HERE.parent / "openapi.yaml").read_text(encoding="utf-8"))
OPERATION = SPEC["paths"]["/datasets/{dataset_id}/commits/{commit_id}/restore"]["post"]
SCHEMA_NAME = OPERATION["requestBody"]["content"]["application/json"]["schema"]["$ref"].split("/")[-1]
VALIDATOR = Draft202012Validator(SPEC["components"]["schemas"][SCHEMA_NAME])


class RestoreContractTest(unittest.TestCase):
    def setUp(self):
        self.dataset_id = str(UUID(int=1))
        self.main = self.ref("MAIN", "main", ref_id=2, head=4, lock_version=3)
        self.work = self.ref("WORK", "e2e-restore", ref_id=3, head=4, lock_version=3)

    def ref(self, kind, name, *, ref_id, head, lock_version):
        return {
            "dataset_id": self.dataset_id,
            "id": str(UUID(int=ref_id)),
            "kind": kind,
            "name": name,
            "state": "ACTIVE",
            "target_commit_id": str(UUID(int=head)),
            "lock_version": lock_version,
        }

    def test_explicit_main_and_work_have_distinct_requests_with_same_head(self):
        select_ref = DRIVER["require_ref"]
        items = [self.work, dict(self.main, dataset_id=str(UUID(int=9))), self.main]
        cases = [
            select_ref(items, self.dataset_id, "MAIN"),
            select_ref(items, self.dataset_id, "WORK", ref_id=self.work["id"]),
        ]
        for target in cases:
            request = DRIVER["restore_request"](target)
            VALIDATOR.validate(request)
            self.assertEqual(request["expected_ref_target"], self.main["target_commit_id"])
            self.assertEqual(request["expected_ref_lock_version"], self.main["lock_version"])
        self.assertEqual(cases, [self.main, self.work])
        self.assertNotEqual(*(DRIVER["restore_request"](target) for target in cases))
        with self.assertRaises(AssertionError):
            select_ref([dict(self.work, state="ARCHIVED")], self.dataset_id, "WORK", ref_id=self.work["id"])
        with self.assertRaises(AssertionError):
            select_ref([self.main, self.main], self.dataset_id, "MAIN")

    def test_recorded_expectation_survives_a_later_work_head(self):
        advanced = dict(self.work, target_commit_id=str(UUID(int=5)), lock_version=4)
        stale_request = DRIVER["restore_request"](self.work)
        fresh_request = DRIVER["restore_request"](advanced)
        VALIDATOR.validate(stale_request)
        VALIDATOR.validate(fresh_request)
        self.assertEqual(stale_request["target_ref_id"], fresh_request["target_ref_id"])
        self.assertEqual(stale_request["expected_ref_target"], self.work["target_commit_id"])
        self.assertEqual(stale_request["expected_ref_lock_version"], self.work["lock_version"])
        self.assertNotEqual(stale_request["expected_ref_target"], fresh_request["expected_ref_target"])
        self.assertEqual(stale_request["expected_ref_lock_version"] + 1, fresh_request["expected_ref_lock_version"])
        self.assertIn("409", OPERATION["responses"])

    def test_legacy_main_field_is_rejected(self):
        legacy = {
            "expected_main_commit_id": self.main["target_commit_id"],
            "expected_ref_lock_version": self.main["lock_version"],
        }
        self.assertFalse(VALIDATOR.is_valid(legacy))


if __name__ == "__main__":
    unittest.main()
