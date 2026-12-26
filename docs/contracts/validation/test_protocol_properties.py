"""Deterministic domain-level negative properties, complementary to three runtimes."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import random
import sys
import unittest

DOCS = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("version_control", DOCS / "reference/version_control.py")
v = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = v
spec.loader.exec_module(v)
VECTORS = json.loads((DOCS / "fixtures/archive-v3/changeset-v1-test-vectors.json").read_text(encoding="utf-8"))["vectors"]


class DomainProperties(unittest.TestCase):
    def setUp(self):
        self.changeset = deepcopy(VECTORS[0]["changeset_object"])
        self.state = deepcopy(self.changeset["items"][0]["after_state"])

    def reject(self, code, fn):
        with self.assertRaises(v.ContractError) as ctx:
            fn()
        self.assertEqual(code, ctx.exception.code)

    def test_unknown_or_missing_state_fields(self):
        for key in sorted(v.STATE_KEYS):
            state = deepcopy(self.state); del state[key]
            self.reject("INVALID_OBJECT_STATE", lambda: v.validate_state(state))
        self.state["unexpected"] = 1
        self.reject("INVALID_OBJECT_STATE", lambda: v.validate_state(self.state))

    def test_unknown_changeset_field(self):
        self.changeset["unexpected"] = None
        self.reject("INVALID_CHANGESET_SCHEMA", lambda: v.validate_changeset(self.changeset))

    def test_duplicate_object_id(self):
        items = [self.changeset["items"][0]] * 2
        self.reject("DUPLICATE_CHANGE", lambda: v.apply_changes({}, items))

    def test_shuffled_changes_are_rejected_not_silently_sorted(self):
        items = list(reversed(self.changeset["items"]))
        self.reject("INVALID_CHANGE_ORDER", lambda: v.apply_changes({}, items))

    def test_metadata_permutations_preserve_state_entry(self):
        expected = v.entry(self.state)
        rng = random.Random(20261111)
        for _ in range(100):
            pairs = list(self.state["metadata_snapshot"]["semantic"].items()); rng.shuffle(pairs)
            self.state["metadata_snapshot"]["semantic"] = dict(pairs)
            self.assertEqual(expected, v.entry(self.state))

    def test_invalid_paths(self):
        for path in ["../x", "x//y", "x\\y", "x/./y", "C:x", "e\u0301.json", "x\x00"]:
            state = deepcopy(self.state); state["relative_path"] = path
            self.reject("INVALID_PATH", lambda: v.validate_state(state))

    def test_numbers_and_surrogates(self):
        for value in [1.0, float("nan"), float("inf")]:
            self.reject("INVALID_JSON_TYPE", lambda: v.canonical(value))
        self.reject("UNSAFE_INTEGER", lambda: v.canonical(2**53))
        self.reject("INVALID_UNICODE", lambda: v.canonical("\ud800"))


if __name__ == "__main__":
    unittest.main()
