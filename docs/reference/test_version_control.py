"""Behavioral acceptance tests. Run: python -I docs/reference/test_version_control.py"""
import importlib.util
from pathlib import Path
import sys
import threading
import unittest
from copy import deepcopy

spec = importlib.util.spec_from_file_location("version_control", Path(__file__).with_name("version_control.py"))
v = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = v
spec.loader.exec_module(v)

DATASET = "018f2b1c-0000-7000-8000-000000000001"
AUTHOR = "018f2b1c-0000-7000-8000-0000000000a1"
IMAGE = "018f2b1c-0000-7000-8000-000000000101"
OTHER = "018f2b1c-0000-7000-8000-000000000102"
MASK = "018f2b1c-0000-7000-8000-000000000103"


def state(oid=IMAGE, path="image.json", text="original", role="image"):
    return {"object_state_schema_version": "1.0", "object_id": oid, "case_id": "CASE-1",
            "role": role, "format": "JSON", "relative_path": path, "size_bytes": len(text.encode()),
            "sha256": v.hashlib.sha256(text.encode()).hexdigest(), "metadata_snapshot": {"label": "original"}}


def annotation(image):
    item = state(MASK, "mask.json", "mask", "annotation")
    item["metadata_snapshot"]["annotation_targets"] = [{"object_id": image["object_id"],
        "file_sha256": image["sha256"], "semantic_metadata_digest": v.entry(image)["semantic_metadata_digest"]}]
    return item


class VersionControlTests(unittest.TestCase):
    def setUp(self):
        self.repo = v.Repository(DATASET, clock=lambda: "2026-11-08T12:00:00.000Z")
        self.ws = self.repo.workspace()
        self.image = state()
        self.repo.edit(self.ws, IMAGE, self.image)
        self.repo.stage(self.ws, IMAGE)
        self.root = self.save(self.ws, "root")

    def save(self, ws, key):
        return self.repo.commit(ws, AUTHOR, key, key, ws.revision)

    def check_error(self, code, fn):
        with self.assertRaises(v.ContractError) as context:
            fn()
        self.assertEqual(code, context.exception.code)

    def test_workspace_omitted_and_explicit_head(self):
        empty = v.Repository(DATASET)
        self.assertIsNone(empty.workspace(base_commit_id=None).base_commit_id)
        head = self.repo.head
        self.assertEqual(self.repo.workspace().base_commit_id, head)
        self.assertEqual(self.repo.workspace(base_commit_id=head).base_commit_id, head)
        self.check_error("REF_MOVED", lambda: self.repo.workspace(base_commit_id=None))

    def test_blank_branch_identity(self):
        def create(name, purpose):
            self.repo.create_branch(self.repo.main_ref_id, self.repo.head, name, purpose, AUTHOR, "request")
        self.check_error("BRANCH_NAME_INVALID", lambda: create("  ", "study"))
        self.check_error("VALIDATION_ERROR", lambda: create("research", "  "))

    def test_root_replay_is_complete_and_detached_from_inputs(self):
        self.image["metadata_snapshot"]["label"] = "edited externally"
        self.assertEqual("original", self.root["states"][IMAGE]["metadata_snapshot"]["label"])
        self.assertEqual(self.root["states"], v.apply_changes({}, self.root["changeset"]["items"]))
        self.assertTrue(v.verify_commit(self.root, self.root["manifest_digest"]))

    def test_metadata_only_edit_is_modified(self):
        modified = deepcopy(self.root["states"][IMAGE])
        modified["metadata_snapshot"]["label"] = "reviewed"
        self.repo.edit(self.ws, IMAGE, modified)
        self.repo.stage(self.ws, IMAGE)
        child = self.save(self.ws, "metadata")
        self.assertEqual("MODIFIED", child["changeset"]["items"][0]["change_type"])
        self.assertEqual(self.root["states"][IMAGE]["sha256"], child["states"][IMAGE]["sha256"])
        self.assertNotEqual(self.root["merkle_root"], child["merkle_root"])
        self.assertEqual(child["states"], v.apply_changes(self.root["states"], child["changeset"]["items"]))

    def test_stage_a_edit_b_commit_a_keep_b(self):
        a, b = state(text="A"), state(text="B")
        self.repo.edit(self.ws, IMAGE, a)
        self.repo.stage(self.ws, IMAGE)
        self.repo.edit(self.ws, IMAGE, b)
        child = self.save(self.ws, "stage-a")
        self.assertEqual(a, child["states"][IMAGE])
        self.assertEqual(b, self.ws.working[IMAGE])
        self.assertEqual({}, self.ws.staged)
        self.repo.stage(self.ws, IMAGE)
        self.assertEqual(b, self.save(self.ws, "stage-b")["states"][IMAGE])

    def test_unstaged_new_object_survives_partial_commit(self):
        new = state(OTHER, "other.json")
        self.repo.edit(self.ws, OTHER, new)
        self.repo.edit(self.ws, IMAGE, state(text="changed"))
        self.repo.stage(self.ws, IMAGE)
        child = self.save(self.ws, "partial")
        self.assertNotIn(OTHER, child["states"])
        self.assertEqual(new, self.ws.working[OTHER])

    def test_reverting_working_edit_does_not_mutate_stage(self):
        a = state(text="A")
        self.repo.edit(self.ws, IMAGE, a)
        self.repo.stage(self.ws, IMAGE)
        self.repo.edit(self.ws, IMAGE, self.image)
        child = self.save(self.ws, "stage-then-revert")
        self.assertEqual(a, child["states"][IMAGE])
        self.assertEqual(self.image, self.ws.working[IMAGE])

    def test_stage_then_delete_added_object_retains_pending_deletion(self):
        other = state(OTHER, "other.json")
        self.repo.edit(self.ws, OTHER, other)
        self.repo.stage(self.ws, OTHER)
        self.repo.edit(self.ws, OTHER, None)
        child = self.save(self.ws, "add")
        self.assertIn(OTHER, child["states"])
        self.assertIn(OTHER, self.ws.working)
        self.assertIsNone(self.ws.working[OTHER])

    def test_unstage_keeps_working_state(self):
        self.repo.edit(self.ws, IMAGE, state(text="A"))
        self.repo.stage(self.ws, IMAGE)
        self.repo.unstage(self.ws, IMAGE)
        self.assertEqual({}, self.ws.staged)
        self.assertIn(IMAGE, self.ws.working)

    def test_optimistic_final_cas_prevents_lost_update(self):
        a, b = self.repo.workspace(), self.repo.workspace()
        for ws, oid, path in ((a, OTHER, "other.json"), (b, MASK, "extra.json")):
            self.repo.edit(ws, oid, state(oid, path))
            self.repo.stage(ws, oid)
        ka = self.repo.prepare(a, AUTHOR, "A", "A", a.revision)
        kb = self.repo.prepare(b, AUTHOR, "B", "B", b.revision)
        saved = self.repo.finish(ka)
        before = deepcopy(b.staged)
        self.check_error("REF_MOVED", lambda: self.repo.finish(kb))
        self.assertEqual(saved["manifest"]["commit_id"], self.repo.head)
        self.assertEqual(2, len(self.repo._commits))
        self.assertEqual(before, b.staged)
        self.assertEqual("OPEN", b.status)
        self.repo.refresh(b, b.revision)
        merged = self.save(b, "B-retry")
        self.assertEqual({IMAGE, OTHER, MASK}, set(merged["states"]))
        self.assertEqual(saved["manifest"]["commit_id"], merged["manifest"]["parent_commit_id"])

    def test_two_threads_only_one_head_update(self):
        barrier, results = threading.Barrier(2), []
        def submit(ws, key, oid):
            self.repo.edit(ws, oid, state(oid, key + ".json"))
            self.repo.stage(ws, oid)
            ticket = self.repo.prepare(ws, AUTHOR, key, key, ws.revision)
            barrier.wait(timeout=5)
            try:
                self.repo.finish(ticket)
                results.append("OK")
            except v.ContractError as error:
                results.append(error.code)
        threads = [threading.Thread(target=submit, args=(self.repo.workspace(), key, oid))
                   for key, oid in (("thread-a", OTHER), ("thread-b", MASK))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        self.assertCountEqual(["OK", "REF_MOVED"], results)
        self.assertEqual(2, len(self.repo._commits))

    def test_same_object_refresh_conflict_preserves_workspace(self):
        other_ws = self.repo.workspace()
        self.repo.edit(other_ws, IMAGE, state(text="B"))
        self.repo.stage(other_ws, IMAGE)
        self.repo.edit(self.ws, IMAGE, state(text="A"))
        self.repo.stage(self.ws, IMAGE)
        self.save(self.ws, "A")
        before = deepcopy(other_ws)
        self.check_error("OBJECT_CONFLICT", lambda: self.repo.refresh(other_ws, other_ws.revision))
        self.assertEqual(before, other_ws)

    def test_refresh_checks_cross_object_path_collisions(self):
        other_ws = self.repo.workspace()
        self.repo.edit(other_ws, OTHER, state(OTHER, "new.json"))
        self.repo.stage(other_ws, OTHER)
        self.repo.edit(self.ws, MASK, state(MASK, "new.json"))
        self.repo.stage(self.ws, MASK)
        self.save(self.ws, "same-path")
        self.check_error("PATH_CONFLICT", lambda: self.repo.refresh(other_ws, other_ws.revision))

    def test_commit_retry_is_idempotent_after_workspace_advanced(self):
        self.repo.edit(self.ws, IMAGE, state(text="A"))
        self.repo.stage(self.ws, IMAGE)
        revision = self.ws.revision
        first = self.repo.commit(self.ws, AUTHOR, "same", "retry", revision)
        self.assertEqual(first, self.repo.commit(self.ws, AUTHOR, "same", "retry", revision))
        self.check_error("IDEMPOTENCY_KEY_REUSED", lambda: self.repo.commit(self.ws, AUTHOR, "different", "retry", revision))
        self.assertEqual(2, len(self.repo._commits))

    def test_migrated_request_retries_original_main_payload_only(self):
        self.repo.edit(self.ws, IMAGE, state(text="before migration"))
        self.repo.stage(self.ws, IMAGE)
        revision = self.ws.revision
        saved = self.repo.commit(self.ws, AUTHOR, "old message", "old-key", revision)
        record = self.repo._requests[AUTHOR, "old-key"]
        self.assertEqual(2, record["request_digest_version"])
        legacy_payload = {"workspace_id": self.ws.id, "author_id": AUTHOR, "message": "old message",
                          "expected_workspace_lock_version": revision}
        # Recreate the persisted fields of a single-main request after SQL backfill.
        record.update(request_digest_version=1, request_digest=v.digest(legacy_payload))
        self.assertEqual(saved, self.repo.commit(self.ws, AUTHOR, "old message", "old-key", revision))
        self.check_error("IDEMPOTENCY_KEY_REUSED", lambda: self.repo.commit(
            self.ws, AUTHOR, "changed", "old-key", revision))
        wrong_ref = deepcopy(self.ws)
        wrong_ref.target_ref_id = self.repo.create_branch(
            self.repo.main_ref_id, self.repo.head, "other", "review", AUTHOR, "fork").id
        self.check_error("IDEMPOTENCY_KEY_REUSED", lambda: self.repo.commit(
            wrong_ref, AUTHOR, "old message", "old-key", revision))
        self.assertEqual(v.digest(legacy_payload), record["request_digest"])
        self.assertEqual(2, len(self.repo._commits))

    def test_preparing_workspace_rejects_edit(self):
        self.repo.edit(self.ws, IMAGE, state(text="A"))
        self.repo.stage(self.ws, IMAGE)
        self.repo.prepare(self.ws, AUTHOR, "prepare", "prepare", self.ws.revision)
        self.check_error("WORKSPACE_BUSY", lambda: self.repo.edit(self.ws, IMAGE, state(text="B")))

    def test_stale_workspace_revision_rejected(self):
        self.check_error("WORKSPACE_MOVED", lambda: self.repo.commit(self.ws, AUTHOR, "stale", "stale", -1))

    def test_restore_parent_is_current_head_with_old_content(self):
        self.repo.edit(self.ws, IMAGE, state(text="new image"))
        self.repo.stage(self.ws, IMAGE)
        child = self.save(self.ws, "child")
        restored = self.save(self.repo.restore(self.root["manifest"]["commit_id"]), "restore")
        self.assertEqual(child["manifest"]["commit_id"], restored["manifest"]["parent_commit_id"])
        self.assertEqual(self.root["manifest"]["commit_id"], restored["changeset"]["restored_from_commit_id"])
        self.assertEqual(self.root["states"], restored["states"])
        self.assertEqual(self.root["merkle_root"], restored["merkle_root"])
        self.assertNotEqual(self.root["manifest_digest"], restored["manifest_digest"])
        self.assertTrue(v.verify_commit(restored, restored["manifest_digest"], child, self.root))

    def test_work_restore_checks_preview_and_preserves_edits_if_head_moves(self):
        root_id = self.root["manifest"]["commit_id"]
        ref = self.repo.create_branch(self.repo.main_ref_id, root_id, "work", "review", AUTHOR, "create-work")
        editor = self.repo.workspace(ref.id)
        self.repo.edit(editor, IMAGE, state(text="work edit"))
        self.repo.stage(editor, IMAGE)
        self.save(editor, "work-edit")

        def restore_at(head, revision):
            return self.repo.restore(root_id, ref.id, expected_ref_target=head, expected_ref_lock_version=revision)

        self.check_error("REF_MOVED", lambda: restore_at(root_id, ref.lock_version))
        self.check_error("REF_MOVED", lambda: restore_at(editor.base_commit_id, ref.lock_version))
        self.check_error("REF_MOVED", lambda: restore_at(None, editor.base_ref_lock_version))
        self.check_error("VALIDATION_ERROR", lambda: self.repo.restore(root_id, ref.id, expected_ref_target=root_id))
        restore_ws = restore_at(editor.base_commit_id, editor.base_ref_lock_version)
        pending = self.repo.prepare(restore_ws, AUTHOR, "restore", "restore-preview", restore_ws.revision)
        before = deepcopy((restore_ws.working, restore_ws.staged))
        self.repo.edit(editor, OTHER, state(OTHER, "late.json"))
        self.repo.stage(editor, OTHER)
        latest = self.save(editor, "work-after-preview")
        self.check_error("REF_MOVED", lambda: self.repo.finish(pending))
        self.assertEqual("OPEN", restore_ws.status)
        self.assertEqual(before, (restore_ws.working, restore_ws.staged))
        self.check_error("RESTORE_RESTART_REQUIRED", lambda: self.repo.refresh(restore_ws, restore_ws.revision))
        restored = self.save(restore_at(editor.base_commit_id, editor.base_ref_lock_version), "restore-work")
        self.assertEqual(latest["manifest"]["commit_id"], restored["manifest"]["parent_commit_id"])
        self.assertEqual(root_id, restored["changeset"]["restored_from_commit_id"])
        self.assertEqual(self.root["states"], restored["states"])
        self.assertEqual(self.root["merkle_root"], restored["merkle_root"])
        self.assertNotEqual(self.root["manifest_digest"], restored["manifest_digest"])
        self.assertEqual(root_id, self.repo.head)
        self.assertTrue(v.verify_commit(restored, restored["manifest_digest"], latest, self.root))

    def test_work_restore_rejects_pre_fork_and_sibling_commits(self):
        root_id = self.root["manifest"]["commit_id"]
        self.repo.edit(self.ws, IMAGE, state(text="later base"))
        self.repo.stage(self.ws, IMAGE)
        fork = self.save(self.ws, "fork-base")["manifest"]["commit_id"]
        ref = self.repo.create_branch(self.repo.main_ref_id, fork, "work", "review", AUTHOR, "create-work")
        self.repo.edit(self.ws, IMAGE, state(text="main only"))
        self.repo.stage(self.ws, IMAGE)
        sibling = self.save(self.ws, "main-only")["manifest"]["commit_id"]
        for outside in (root_id, sibling):
            with self.subTest(commit=outside):
                self.check_error("RESTORE_OUTSIDE_BRANCH_HISTORY", lambda: self.repo.restore(
                    outside, ref.id, expected_ref_target=fork, expected_ref_lock_version=ref.lock_version))

    def test_annotation_requires_exact_image_version(self):
        self.repo.edit(self.ws, MASK, annotation(self.image))
        self.repo.stage(self.ws, MASK)
        paired = self.save(self.ws, "pair")
        self.repo.edit(self.ws, IMAGE, state(text="resampled"))
        self.repo.stage(self.ws, IMAGE)
        self.check_error("ANNOTATION_TARGET_STALE", lambda: self.save(self.ws, "stale-mask"))
        self.assertEqual(paired["manifest"]["commit_id"], self.repo.head)
        self.assertEqual("OPEN", self.ws.status)
        self.repo.edit(self.ws, MASK, annotation(state(text="resampled")))
        self.repo.stage(self.ws, MASK)
        self.save(self.ws, "paired-update")

    def test_restore_refresh_requires_rebuilding_full_restore_diff(self):
        ws = self.repo.restore(self.root["manifest"]["commit_id"])
        self.repo.edit(self.ws, OTHER, state(OTHER, "new-after-restore.json"))
        self.repo.stage(self.ws, OTHER)
        self.save(self.ws, "new-after-restore")
        self.check_error("REF_MOVED", lambda: self.save(ws, "stale-restore"))
        self.check_error("RESTORE_RESTART_REQUIRED", lambda: self.repo.refresh(ws, ws.revision))
        rebuilt = self.repo.restore(self.root["manifest"]["commit_id"])
        restored = self.save(rebuilt, "fresh-restore")
        self.assertNotIn(OTHER, restored["states"])

    def test_annotation_rejects_semantic_only_image_change(self):
        image = state()
        image["format"] = "DICOM"
        image["metadata_snapshot"]["semantic"] = dict.fromkeys(v.SEMANTIC_KEYS["DICOM"])
        image["metadata_snapshot"]["semantic"]["Rows"] = 512
        mask = annotation(image)
        image["metadata_snapshot"]["semantic"]["Rows"] = 256
        self.check_error("ANNOTATION_TARGET_STALE", lambda: v.validate_snapshot({IMAGE: image, MASK: mask}))

    def test_missing_and_duplicate_annotation_targets_fail(self):
        mask = annotation(self.image)
        self.check_error("ANNOTATION_TARGET_MISSING", lambda: v.validate_snapshot({MASK: mask}))
        mask["metadata_snapshot"]["annotation_targets"] *= 2
        self.check_error("INVALID_TARGET_ORDER", lambda: v.validate_snapshot({IMAGE: self.image, MASK: mask}))

    def test_author_tamper_detected_even_if_merkle_unchanged(self):
        tampered = deepcopy(self.root)
        tampered["changeset"]["author_id"] = OTHER
        self.assertEqual(self.root["merkle_root"], tampered["merkle_root"])
        self.check_error("COMMIT_INTEGRITY_ERROR", lambda: v.verify_commit(tampered, self.root["manifest_digest"]))

    def test_recomputed_local_digests_do_not_defeat_external_anchor(self):
        changed = deepcopy(self.root["changeset"])
        changed["message"] = "forged explanation"
        rebuilt = v.build_commit(self.root["manifest"]["commit_id"], changed)
        self.check_error("COMMIT_INTEGRITY_ERROR", lambda: v.verify_commit(rebuilt, self.root["manifest_digest"]))

    def test_replay_rejects_wrong_before_state_and_duplicate_items(self):
        changes = v.delta(self.root["states"], {IMAGE: state(text="new")})
        changes[0]["before_state"]["case_id"] = "wrong"
        self.check_error("BEFORE_STATE_MISMATCH", lambda: v.apply_changes(self.root["states"], changes))
        added = self.root["changeset"]["items"]
        self.check_error("DUPLICATE_CHANGE", lambda: v.apply_changes({}, added + added))

    def test_path_swap_is_atomic_and_move_is_distinct(self):
        base = {IMAGE: self.image, OTHER: state(OTHER, "other.json")}
        target = deepcopy(base)
        target[IMAGE]["relative_path"], target[OTHER]["relative_path"] = "other.json", "image.json"
        changes = v.delta(base, target)
        self.assertEqual(["MOVED", "MOVED"], [i["change_type"] for i in changes])
        self.assertEqual(target, v.apply_changes(base, changes))
        target[IMAGE]["case_id"] = "new-case"
        self.assertEqual("MOVED_AND_MODIFIED", v.delta(base, target)[0]["change_type"])

    def test_delete_to_empty_snapshot(self):
        self.repo.edit(self.ws, IMAGE, None)
        self.repo.stage(self.ws, IMAGE)
        child = self.save(self.ws, "empty")
        self.assertEqual([], child["manifest"]["files"])
        self.assertEqual(v.merkle_root([]), child["merkle_root"])

    def test_returned_commit_cannot_mutate_stored_history(self):
        exposed = self.repo.get(self.repo.head)
        exposed["states"][IMAGE]["case_id"] = "changed"
        self.assertEqual(self.root, self.repo.get(self.repo.head))

    def test_jcs_uses_utf16_order_and_rejects_non_profile_values(self):
        self.assertEqual('{"😀":2,"\ue000":1}'.encode(), v.canonical({"\ue000": 1, "😀": 2}))
        self.check_error("INVALID_JSON_TYPE", lambda: v.canonical(1.25))
        self.check_error("UNSAFE_INTEGER", lambda: v.canonical(2**53))
        self.check_error("INVALID_UNICODE", lambda: v.canonical("\ud800"))

    def test_paths_and_uuid_contract(self):
        bad = state(path="../image.json")
        self.check_error("INVALID_PATH", lambda: v.validate_state(bad))
        bad = state(path="e\u0301.json")
        self.check_error("INVALID_PATH", lambda: v.validate_state(bad))
        self.check_error("INVALID_UUID", lambda: v.valid_uuid("00000000-0000-0000-0000-000000000000"))

    def test_two_branches_from_same_point_commit_independently(self):
        a = self.repo.create_branch(self.repo.main_ref_id, self.root["manifest"]["commit_id"],
                                    "segmentation-a", "segmentation", AUTHOR, "branch-a")
        b = self.repo.create_branch(self.repo.main_ref_id, self.root["manifest"]["commit_id"],
                                    "classification-b", "classification", AUTHOR, "branch-b")
        ws_a, ws_b = self.repo.workspace(a.id), self.repo.workspace(b.id)
        self.repo.edit(ws_a, OTHER, state(OTHER, "a.json", "a"))
        self.repo.stage(ws_a, OTHER)
        commit_a = self.repo.commit(ws_a, AUTHOR, "A", "commit-a", ws_a.revision)
        self.repo.edit(ws_b, MASK, state(MASK, "b.json", "b"))
        self.repo.stage(ws_b, MASK)
        commit_b = self.repo.commit(ws_b, AUTHOR, "B", "commit-b", ws_b.revision)
        self.assertEqual(self.root["manifest"]["commit_id"], self.repo.head)
        self.assertEqual(self.root["manifest"]["commit_id"], commit_a["manifest"]["parent_commit_id"])
        self.assertEqual(self.root["manifest"]["commit_id"], commit_b["manifest"]["parent_commit_id"])
        self.assertNotEqual(commit_a["manifest"]["commit_id"], commit_b["manifest"]["commit_id"])

    def test_branch_creation_is_idempotent_and_source_head_is_frozen(self):
        ref = self.repo.create_branch(self.repo.main_ref_id, self.root["manifest"]["commit_id"],
                                      "explore", "purpose", AUTHOR, "branch-key",
                                      expected_source_head=self.repo.head,
                                      expected_source_lock_version=self.repo.ref_version)
        replay = self.repo.create_branch(self.repo.main_ref_id, self.root["manifest"]["commit_id"],
                                         "explore", "purpose", AUTHOR, "branch-key",
                                         expected_source_head=self.repo.head,
                                         expected_source_lock_version=self.repo.ref_version)
        self.assertEqual(ref.id, replay.id)
        self.check_error("IDEMPOTENCY_KEY_REUSED", lambda: self.repo.create_branch(
            self.repo.main_ref_id, self.root["manifest"]["commit_id"], "explore", "other", AUTHOR, "branch-key"))
        self.check_error("BRANCH_NAME_EXISTS", lambda: self.repo.create_branch(
            self.repo.main_ref_id, self.root["manifest"]["commit_id"], "explore", "purpose", AUTHOR, "branch-other"))

    def test_branch_can_fork_from_another_branch_history(self):
        source = self.repo.create_branch(self.repo.main_ref_id, self.root["manifest"]["commit_id"],
                                         "source", "source", AUTHOR, "source-key")
        ws = self.repo.workspace(source.id)
        self.repo.edit(ws, OTHER, state(OTHER, "source.json", "source"))
        self.repo.stage(ws, OTHER)
        source_commit = self.repo.commit(ws, AUTHOR, "source commit", "source-commit", ws.revision)
        child = self.repo.create_branch(source.id, self.root["manifest"]["commit_id"],
                                        "child", "child", AUTHOR, "child-key")
        self.assertEqual(self.root["manifest"]["commit_id"], child.target_commit_id)
        self.assertEqual(source_commit["manifest"]["commit_id"], child.origin_head_commit_id)

    def test_archived_branch_rejects_writes_but_keeps_history(self):
        ref = self.repo.create_branch(self.repo.main_ref_id, self.root["manifest"]["commit_id"],
                                      "archive-me", "temporary", AUTHOR, "archive-key")
        ws = self.repo.workspace(ref.id)
        archived = self.repo.archive_branch(ref.id, ref.lock_version, AUTHOR)
        self.assertEqual("ARCHIVED", archived.state)
        self.check_error("BRANCH_ARCHIVED", lambda: self.repo.edit(ws, OTHER, state(OTHER, "x.json", "x")))
        self.assertEqual(self.root, self.repo.get(ref.target_commit_id))
        self.check_error("MAIN_ARCHIVE_FORBIDDEN", lambda: self.repo.archive_branch(
            self.repo.main_ref_id, self.repo.ref_version, AUTHOR))

    def test_branch_commit_request_targets_ref_when_refs_share_head_and_lock(self):
        ref = self.repo.create_branch(self.repo.main_ref_id, self.root["manifest"]["commit_id"],
                                      "same-head", "purpose", AUTHOR, "same-head-key")
        ws = self.repo.workspace(ref.id)
        self.repo.edit(ws, OTHER, state(OTHER, "branch.json", "branch"))
        self.repo.stage(ws, OTHER)
        key = self.repo.prepare(ws, AUTHOR, "branch commit", "branch-commit", ws.revision)
        main_ws = self.repo.workspace()
        self.repo.edit(main_ws, MASK, state(MASK, "main.json", "main"))
        self.repo.stage(main_ws, MASK)
        main_commit = self.repo.commit(main_ws, AUTHOR, "main commit", "main-commit", main_ws.revision)
        branch_commit = self.repo.finish(key)
        self.assertEqual(main_commit["manifest"]["commit_id"], self.repo.head)
        self.assertEqual(ref.id, ws.target_ref_id)
        self.assertEqual(self.root["manifest"]["commit_id"], branch_commit["manifest"]["parent_commit_id"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
