"""Executable specification for ObjectState v1 / Changeset v1 / Manifest v3.

Standard-library reference, not a database, upload verifier or HTTP service.
File digests here must be supplied by the verified immutable-object registry.
The repository models one dataset, named refs and atomic compare-and-swap in one process.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import re
import threading
import unicodedata
import uuid


_UNSPECIFIED = object()


class ContractError(ValueError):
    def __init__(self, code: str, details=None):
        super().__init__(code)
        self.code, self.details = code, details


def require(condition, code, details=None):
    if not condition:
        raise ContractError(code, details)


def canonical(value) -> bytes:
    """RFC 8785 restricted profile: safe integers, no floats, UTF-16 key order."""
    def encode(v):
        if v is None:
            return "null"
        if type(v) is bool:
            return "true" if v else "false"
        if type(v) is int:
            require(abs(v) <= 2**53 - 1, "UNSAFE_INTEGER")
            return str(v)
        if isinstance(v, str):
            require(not any(0xD800 <= ord(c) <= 0xDFFF for c in v), "INVALID_UNICODE")
            return json.dumps(v, ensure_ascii=False, separators=(",", ":"))
        if isinstance(v, list):
            return "[" + ",".join(encode(x) for x in v) + "]"
        if isinstance(v, dict):
            require(all(isinstance(k, str) for k in v), "INVALID_JSON_KEY")
            for key in v:
                encode(key)
            keys = sorted(v, key=lambda k: k.encode("utf-16-be"))
            return "{" + ",".join(encode(k) + ":" + encode(v[k]) for k in keys) + "}"
        raise ContractError("INVALID_JSON_TYPE")
    return encode(value).encode("utf-8")


def digest(value) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def valid_uuid(value):
    try:
        parsed = uuid.UUID(value)
        require(str(parsed) == value and parsed.int != 0, "INVALID_UUID")
    except (ValueError, TypeError, AttributeError):
        raise ContractError("INVALID_UUID") from None


def valid_hash(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value), "INVALID_DIGEST")


STATE_KEYS = {"object_state_schema_version", "object_id", "case_id", "role", "format",
              "relative_path", "size_bytes", "sha256", "metadata_snapshot"}
SEMANTIC_KEYS = {
    "DICOM": {"Modality", "Rows", "Columns", "NumberOfFrames", "PixelSpacing",
              "SliceThickness", "ImageOrientationPatient", "ImagePositionPatient"},
    "NIfTI": {"dimensions", "datatype", "voxel_sizes", "qform_code", "sform_code",
              "qform_matrix", "sform_matrix"},
}


def validate_state(state):
    require(isinstance(state, dict) and set(state) == STATE_KEYS, "INVALID_OBJECT_STATE")
    require(state["object_state_schema_version"] == "1.0", "INVALID_STATE_SCHEMA")
    valid_uuid(state["object_id"])
    require(isinstance(state["case_id"], str) and bool(state["case_id"]), "INVALID_CASE")
    require(state["role"] in {"image", "annotation", "metadata", "other"}, "INVALID_ROLE")
    require(state["format"] in {"DICOM", "NIfTI", "JSON", "CSV", "PNG", "OTHER"}, "INVALID_FORMAT")
    path = state["relative_path"]
    require(isinstance(path, str) and path and path == unicodedata.normalize("NFC", path)
            and not any(c in path for c in ("\\", ":", "\x00"))
            and all(p not in {"", ".", ".."} for p in path.split("/")), "INVALID_PATH")
    require(type(state["size_bytes"]) is int and 0 <= state["size_bytes"] <= 2**53 - 1,
            "INVALID_SIZE")
    valid_hash(state["sha256"])
    meta = state["metadata_snapshot"]
    require(isinstance(meta, dict), "INVALID_METADATA")
    if state["format"] in SEMANTIC_KEYS:
        require(isinstance(meta.get("semantic"), dict)
                and set(meta["semantic"]) == SEMANTIC_KEYS[state["format"]], "INVALID_SEMANTIC_METADATA")
    if state["role"] != "annotation":
        require("annotation_targets" not in meta, "UNEXPECTED_ANNOTATION_TARGETS")
    canonical(state)


def entry(state):
    validate_state(state)
    return {**{k: state[k] for k in ("object_id", "case_id", "role", "format", "relative_path",
                                     "size_bytes", "sha256")},
            "metadata_digest": digest(state["metadata_snapshot"]),
            "semantic_metadata_digest": digest(state["metadata_snapshot"]["semantic"])
            if state["format"] in SEMANTIC_KEYS else None}


def validate_snapshot(states):
    paths = set()
    for object_id, state in states.items():
        validate_state(state)
        require(object_id == state["object_id"], "OBJECT_ID_MISMATCH")
        require(state["relative_path"] not in paths, "PATH_CONFLICT", state["relative_path"])
        paths.add(state["relative_path"])
    for state in states.values():
        if state["role"] != "annotation":
            continue
        targets = state["metadata_snapshot"].get("annotation_targets")
        require(isinstance(targets, list) and targets, "ANNOTATION_TARGET_REQUIRED")
        ids = []
        for target in targets:
            require(isinstance(target, dict) and set(target) == {
                "object_id", "file_sha256", "semantic_metadata_digest"}, "INVALID_ANNOTATION_TARGET")
            valid_uuid(target["object_id"])
            valid_hash(target["file_sha256"])
            if target["semantic_metadata_digest"] is not None:
                valid_hash(target["semantic_metadata_digest"])
            image = states.get(target["object_id"])
            require(image is not None and image["role"] == "image"
                    and image["case_id"] == state["case_id"], "ANNOTATION_TARGET_MISSING")
            require(image["sha256"] == target["file_sha256"]
                    and entry(image)["semantic_metadata_digest"] == target["semantic_metadata_digest"],
                    "ANNOTATION_TARGET_STALE", target["object_id"])
            ids.append(target["object_id"])
        require(ids == sorted(set(ids)), "INVALID_TARGET_ORDER")


def change_type(before, after):
    if before == after:
        return "UNCHANGED"
    if before is None:
        return "ADDED"
    if after is None:
        return "DELETED"
    moved = before["relative_path"] != after["relative_path"]
    modified = {k: v for k, v in before.items() if k != "relative_path"} != {
        k: v for k, v in after.items() if k != "relative_path"}
    return "MOVED_AND_MODIFIED" if moved and modified else "MOVED" if moved else "MODIFIED"


def delta(base, target):
    return [{"object_id": oid, "change_type": change_type(base.get(oid), target.get(oid)),
             "before_state": deepcopy(base.get(oid)), "after_state": deepcopy(target.get(oid))}
            for oid in sorted(base.keys() | target.keys()) if base.get(oid) != target.get(oid)]


def apply_changes(base, items):
    result = deepcopy(base)
    ids = []
    for item in items:
        require(set(item) == {"object_id", "change_type", "before_state", "after_state"}, "INVALID_CHANGE")
        oid, before, after = item["object_id"], item["before_state"], item["after_state"]
        valid_uuid(oid)
        require(oid not in ids, "DUPLICATE_CHANGE")
        ids.append(oid)
        for state in (before, after):
            if state is not None:
                validate_state(state)
                require(state["object_id"] == oid, "OBJECT_ID_MISMATCH")
        require(base.get(oid) == before, "BEFORE_STATE_MISMATCH", oid)
        require(before != after and change_type(before, after) == item["change_type"], "INVALID_CHANGE_TYPE")
        if after is None:
            result.pop(oid)
        else:
            result[oid] = deepcopy(after)
    require(ids == sorted(ids), "INVALID_CHANGE_ORDER")
    # Validate the final set, allowing atomic swaps of paths and image/annotation pairs.
    validate_snapshot(result)
    return result


CHANGESET_KEYS = {"changeset_schema_version", "dataset_id", "parent_commit_id", "parent_manifest_digest",
                  "author_id", "authored_at", "message", "restored_from_commit_id",
                  "restored_from_manifest_digest", "items"}


def validate_changeset(changeset):
    require(set(changeset) == CHANGESET_KEYS and changeset["changeset_schema_version"] == "1.0",
            "INVALID_CHANGESET_SCHEMA")
    valid_uuid(changeset["dataset_id"])
    valid_uuid(changeset["author_id"])
    for id_key, digest_key in (("parent_commit_id", "parent_manifest_digest"),
                               ("restored_from_commit_id", "restored_from_manifest_digest")):
        require((changeset[id_key] is None) == (changeset[digest_key] is None), "INVALID_PARENT_PAIR")
        if changeset[id_key] is not None:
            valid_uuid(changeset[id_key])
            valid_hash(changeset[digest_key])
    require(isinstance(changeset["message"], str), "INVALID_MESSAGE")
    timestamp = changeset["authored_at"]
    require(isinstance(timestamp, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z", timestamp),
            "INVALID_TIMESTAMP")
    try:
        datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError:
        raise ContractError("INVALID_TIMESTAMP") from None
    require(isinstance(changeset["items"], list), "INVALID_ITEMS")
    canonical(changeset)


def merkle_root(entries):
    leaves = [hashlib.sha256(b"\x00" + canonical(e)).digest()
              for e in sorted(entries, key=lambda e: e["object_id"])]
    if not leaves:
        return hashlib.sha256(b"\x02MVM-MERKLE-V1-EMPTY").hexdigest()
    while len(leaves) > 1:
        if len(leaves) % 2:
            leaves.append(leaves[-1])
        leaves = [hashlib.sha256(b"\x01" + leaves[i] + leaves[i+1]).digest()
                  for i in range(0, len(leaves), 2)]
    return leaves[0].hex()


def build_commit(commit_id, changeset, parent=None, restore_source=None):
    valid_uuid(commit_id)
    validate_changeset(changeset)
    parent_manifest = parent["manifest"] if parent else None
    require(changeset["parent_commit_id"] == (parent_manifest["commit_id"] if parent else None)
            and changeset["parent_manifest_digest"] == (parent["manifest_digest"] if parent else None),
            "PARENT_MISMATCH")
    if parent:
        require(changeset["dataset_id"] == parent_manifest["dataset_id"], "DATASET_MISMATCH")
    require(changeset["items"] or parent is None or changeset["restored_from_commit_id"] is not None,
            "EMPTY_CHANGESET")
    require(commit_id != changeset["parent_commit_id"], "SELF_PARENT")
    if changeset["restored_from_commit_id"] is not None:
        require(restore_source is not None and restore_source["manifest"]["dataset_id"] == changeset["dataset_id"]
                and restore_source["manifest"]["commit_id"] == changeset["restored_from_commit_id"]
                and restore_source["manifest_digest"] == changeset["restored_from_manifest_digest"], "RESTORE_SOURCE_MISMATCH")
    states = apply_changes(parent["states"] if parent else {}, changeset["items"])
    manifest = {"manifest_schema_version": "3.0", "merkle_schema_version": "1.0",
                "canonicalization_scheme": "RFC8785-JCS", "dataset_id": changeset["dataset_id"],
                "commit_id": commit_id, "parent_commit_id": changeset["parent_commit_id"],
                "parent_manifest_digest": changeset["parent_manifest_digest"],
                "changeset_digest": digest(changeset), "hash_algorithm": "SHA-256",
                "files": [entry(states[k]) for k in sorted(states)]}
    return {"manifest": manifest, "manifest_digest": digest(manifest),
            "merkle_root": merkle_root(manifest["files"]), "changeset": deepcopy(changeset), "states": states}


def verify_commit(commit, expected_digest, parent=None, restore_source=None):
    """expected_digest comes from a trusted anchor or a verified child, not the same DB row."""
    valid_hash(expected_digest)
    rebuilt = build_commit(commit["manifest"]["commit_id"], commit["changeset"], parent, restore_source)
    require(rebuilt == commit and rebuilt["manifest_digest"] == expected_digest, "COMMIT_INTEGRITY_ERROR")
    return True


def overlay(base, edits):
    result = deepcopy(base)
    for oid, state in edits.items():
        if state is None:
            result.pop(oid, None)
        else:
            result[oid] = deepcopy(state)
    return result


def edits_between(base, target):
    return {item["object_id"]: item["after_state"] for item in delta(base, target)}


@dataclass
class Workspace:
    id: str
    base_commit_id: str | None
    base_ref_lock_version: int
    revision: int = 0
    status: str = "OPEN"
    working: dict = field(default_factory=dict)
    staged: dict = field(default_factory=dict)
    restore_id: str | None = None
    target_ref_id: str | None = None

    @property
    def ref_version(self):
        """Compatibility alias for the pre-branch reference implementation."""
        return self.base_ref_lock_version

    @ref_version.setter
    def ref_version(self, value):
        self.base_ref_lock_version = value


@dataclass
class DatasetRef:
    id: str
    name: str
    kind: str
    state: str
    fork_commit_id: str | None
    fork_manifest_digest: str | None
    origin_ref_id: str | None
    origin_head_commit_id: str | None
    origin_ref_lock_version: int | None
    purpose: str
    created_by: str
    created_at: str
    target_commit_id: str | None = None
    lock_version: int = 0
    archived_by: str | None = None
    archived_at: str | None = None


_CURRENT_HEAD = object()


class Repository:
    def __init__(self, dataset_id, clock=None):
        valid_uuid(dataset_id)
        self.dataset_id = dataset_id
        self._clock = clock or (lambda: datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"))
        main_id = str(uuid.uuid4())
        self.main_ref_id = main_id
        self.refs = {main_id: DatasetRef(main_id, "main", "MAIN", "ACTIVE", None, None, None, None, None, "main", dataset_id, self._clock())}
        self._branch_requests, self._commits, self._requests = {}, {}, {}
        self._lock = threading.RLock()
        self.clock = self._clock

    @property
    def main(self):
        return self.refs[self.main_ref_id]

    @property
    def head(self):
        return self.main.target_commit_id

    @head.setter
    def head(self, value):
        self.main.target_commit_id = value

    @property
    def ref_version(self):
        return self.main.lock_version

    @ref_version.setter
    def ref_version(self, value):
        self.main.lock_version = value

    def _ref(self, ref_id):
        require(ref_id in self.refs, "REF_NOT_FOUND")
        return self.refs[ref_id]

    def _is_ancestor(self, ancestor_id, descendant_id):
        current = descendant_id
        while current is not None:
            if current == ancestor_id:
                return True
            current = self.get(current)["manifest"]["parent_commit_id"]
        return False

    def _sync_main_aliases(self):
        # head/ref_version remain public compatibility views for existing callers.
        return None

    def get(self, commit_id):
        require(commit_id in self._commits, "COMMIT_NOT_FOUND")
        return json.loads(self._commits[commit_id])

    def _base(self, workspace):
        return self.get(workspace.base_commit_id)["states"] if workspace.base_commit_id else {}

    def _require_workspace_writable(self, workspace):
        require(workspace.status == "OPEN", "WORKSPACE_BUSY")
        if workspace.target_ref_id is None:
            workspace.target_ref_id = self.main_ref_id
        ref = self._ref(workspace.target_ref_id)
        require(ref.state == "ACTIVE", "BRANCH_ARCHIVED")
        return ref

    def workspace(self, target_ref_id=None, *, base_commit_id=_CURRENT_HEAD):
        with self._lock:
            ref = self._ref(target_ref_id or self.main_ref_id)
            require(ref.state == "ACTIVE", "BRANCH_ARCHIVED")
            if base_commit_id is not _CURRENT_HEAD:
                require(base_commit_id == ref.target_commit_id, "REF_MOVED")
            return Workspace(str(uuid.uuid4()), ref.target_commit_id, ref.lock_version, target_ref_id=ref.id)

    def create_branch(self, source_ref_id, base_commit_id, name, purpose, author_id, key,
                      expected_source_head=None, expected_source_lock_version=None):
        valid_uuid(author_id)
        require(isinstance(name, str) and bool(name.strip()) and len(name) <= 128 and name != "main", "BRANCH_NAME_INVALID")
        require(isinstance(purpose, str) and bool(purpose.strip()), "VALIDATION_ERROR")
        require(isinstance(key, str) and bool(key), "IDEMPOTENCY_KEY_REQUIRED")
        payload = {"source_ref_id": source_ref_id, "base_commit_id": base_commit_id, "name": name,
                   "purpose": purpose, "author_id": author_id,
                   "expected_source_head": expected_source_head,
                   "expected_source_lock_version": expected_source_lock_version}
        request_digest = digest(payload)
        request_key = (author_id, key)
        with self._lock:
            previous = self._branch_requests.get(request_key)
            if previous:
                require(previous["request_digest"] == request_digest, "IDEMPOTENCY_KEY_REUSED")
                return deepcopy(self.refs[previous["ref_id"]])
            source = self._ref(source_ref_id)
            require(source.target_commit_id is not None, "BASE_COMMIT_NOT_READY")
            if expected_source_head is not None or expected_source_lock_version is not None:
                require(expected_source_head == source.target_commit_id and
                        expected_source_lock_version == source.lock_version, "SOURCE_REF_MOVED")
            valid_uuid(base_commit_id)
            require(base_commit_id in self._commits and self.get(base_commit_id)["manifest"]["dataset_id"] == self.dataset_id,
                    "BASE_COMMIT_NOT_READY")
            require(self._is_ancestor(base_commit_id, source.target_commit_id), "SOURCE_COMMIT_NOT_REACHABLE")
            require(not any(ref.name == name for ref in self.refs.values()), "BRANCH_NAME_EXISTS")
            base = self.get(base_commit_id)
            ref_id = str(uuid.uuid4())
            ref = DatasetRef(ref_id, name, "WORK", "ACTIVE", base_commit_id, base["manifest_digest"],
                             source.id, source.target_commit_id, source.lock_version, purpose, author_id, self.clock(),
                             target_commit_id=base_commit_id)
            self.refs[ref_id] = ref
            self._branch_requests[request_key] = {"request_digest": request_digest, "ref_id": ref_id}
            return deepcopy(ref)

    def list_refs(self, include_archived=True):
        with self._lock:
            refs = list(self.refs.values())
            if not include_archived:
                refs = [ref for ref in refs if ref.state == "ACTIVE"]
            return deepcopy(refs)

    def archive_branch(self, ref_id, expected_ref_lock_version, author_id):
        valid_uuid(author_id)
        with self._lock:
            ref = self._ref(ref_id)
            require(ref.kind != "MAIN", "MAIN_ARCHIVE_FORBIDDEN")
            if ref.state == "ARCHIVED":
                return deepcopy(ref)
            require(ref.state == "ACTIVE", "INVALID_STATE_TRANSITION")
            require(ref.lock_version == expected_ref_lock_version, "REF_MOVED")
            ref.state = "ARCHIVED"
            ref.lock_version += 1
            ref.archived_by, ref.archived_at = author_id, self.clock()
            return deepcopy(ref)

    def edit(self, workspace, object_id, state):
        with self._lock:
            self._require_workspace_writable(workspace)
            valid_uuid(object_id)
            if state is not None:
                validate_state(state)
                require(state["object_id"] == object_id, "OBJECT_ID_MISMATCH")
            if self._base(workspace).get(object_id) == state:
                workspace.working.pop(object_id, None)
            else:
                workspace.working[object_id] = deepcopy(state)
            workspace.revision += 1

    def stage(self, workspace, object_id):
        with self._lock:
            self._require_workspace_writable(workspace)
            if object_id in workspace.working:
                workspace.staged[object_id] = deepcopy(workspace.working[object_id])
            else:
                workspace.staged.pop(object_id, None)
            workspace.revision += 1

    def unstage(self, workspace, object_id):
        with self._lock:
            self._require_workspace_writable(workspace)
            workspace.staged.pop(object_id, None)
            workspace.revision += 1

    def refresh(self, workspace, expected_revision):
        """Conservative three-way reapplication. Failure does not mutate the workspace."""
        with self._lock:
            self._require_workspace_writable(workspace)
            require(workspace.revision == expected_revision, "WORKSPACE_MOVED")
            require(workspace.restore_id is None, "RESTORE_RESTART_REQUIRED")
            ref = self._ref(workspace.target_ref_id)
            require(ref.state == "ACTIVE", "BRANCH_ARCHIVED")
            old, new = self._base(workspace), self.get(ref.target_commit_id)["states"] if ref.target_commit_id else {}
            touched = workspace.working.keys() | workspace.staged.keys()
            conflicts = sorted(oid for oid in touched if old.get(oid) != new.get(oid))
            require(not conflicts, "OBJECT_CONFLICT", conflicts)
            validate_snapshot(overlay(new, workspace.staged))
            validate_snapshot(overlay(new, workspace.working))
            workspace.base_commit_id, workspace.base_ref_lock_version = ref.target_commit_id, ref.lock_version
            workspace.revision += 1

    def restore(self, target_id, target_ref_id=None, *,
                expected_ref_target=_UNSPECIFIED, expected_ref_lock_version=_UNSPECIFIED):
        """Create a restore workspace. An explicit preview supplies both Ref preconditions."""
        with self._lock:
            ref = self._ref(target_ref_id or self.main_ref_id)
            require(ref.state == "ACTIVE", "BRANCH_ARCHIVED")
            require((expected_ref_target is _UNSPECIFIED) == (expected_ref_lock_version is _UNSPECIFIED),
                    "VALIDATION_ERROR")
            if expected_ref_lock_version is not _UNSPECIFIED:
                require((ref.target_commit_id, ref.lock_version) == (expected_ref_target, expected_ref_lock_version),
                        "REF_MOVED")
            target = self.get(target_id)
            require(ref.target_commit_id is not None and self._is_ancestor(target_id, ref.target_commit_id),
                    "RESTORE_OUTSIDE_BRANCH_HISTORY")
            if ref.kind == "WORK":
                require(self._is_ancestor(ref.fork_commit_id, target_id), "RESTORE_OUTSIDE_BRANCH_HISTORY")
            workspace = self.workspace(ref.id)
            workspace.restore_id = target_id
            workspace.working = edits_between(self._base(workspace), target["states"])
            workspace.staged = deepcopy(workspace.working)
            workspace.revision += 1
            return workspace

    def prepare(self, workspace, author_id, message, key, expected_revision):
        if workspace.target_ref_id is None:
            workspace.target_ref_id = self.main_ref_id
        payload = {"workspace_id": workspace.id, "author_id": author_id,
                   "message": message, "expected_workspace_lock_version": expected_revision}
        request_key = (author_id, key)
        with self._lock:
            require(isinstance(key, str) and bool(key), "IDEMPOTENCY_KEY_REQUIRED")
            previous = self._requests.get(request_key)
            digest_version = previous["request_digest_version"] if previous is not None else 2
            if digest_version == 2:
                payload["target_ref_id"] = workspace.target_ref_id
            else:
                require(digest_version == 1, "VALIDATION_ERROR")
                require(previous["target_ref_id"] == workspace.target_ref_id == self.main_ref_id,
                        "IDEMPOTENCY_KEY_REUSED")
            request_digest = digest(payload)
            if previous is not None:
                require(previous["request_digest"] == request_digest, "IDEMPOTENCY_KEY_REUSED")
                return request_key
            self._require_workspace_writable(workspace)
            require(workspace.revision == expected_revision, "WORKSPACE_MOVED")
            ref = self._ref(workspace.target_ref_id)
            require(ref.state == "ACTIVE", "BRANCH_ARCHIVED")
            require((workspace.base_commit_id, workspace.base_ref_lock_version) == (ref.target_commit_id, ref.lock_version), "REF_MOVED")
            parent = self.get(ref.target_commit_id) if ref.target_commit_id else None
            before = self._base(workspace)
            selected = overlay(before, workspace.staged)
            require(workspace.staged or workspace.restore_id is not None or parent is None, "EMPTY_CHANGESET")
            changeset = {"changeset_schema_version": "1.0", "dataset_id": self.dataset_id,
                          "parent_commit_id": ref.target_commit_id,
                         "parent_manifest_digest": parent["manifest_digest"] if parent else None,
                         "author_id": author_id, "authored_at": self.clock(), "message": message,
                         "restored_from_commit_id": workspace.restore_id,
                         "restored_from_manifest_digest": self.get(workspace.restore_id)["manifest_digest"]
                         if workspace.restore_id else None, "items": delta(before, selected)}
            record = {"request_digest": request_digest, "request_digest_version": 2,
                       "status": "PREPARING", "workspace": workspace,
                       "revision": expected_revision, "target_ref_id": ref.id,
                       "head": ref.target_commit_id, "ref_version": ref.lock_version,
                      "working_state": overlay(before, workspace.working)}
            self._requests[request_key] = record
            workspace.status = "COMMITTING"
        try:
            candidate = build_commit(str(uuid.uuid4()), changeset, parent,
                                     self.get(workspace.restore_id) if workspace.restore_id else None)
        except Exception as error:
            with self._lock:
                record.update(status="FAILED", error=getattr(error, "code", "PREPARATION_FAILED"))
                workspace.status = "OPEN"
            raise
        with self._lock:
            record.update(status="READY", candidate=canonical(candidate))
        return request_key

    def finish(self, request_key):
        with self._lock:
            record = self._requests[request_key]
            if record["status"] == "COMMITTED":
                return self.get(record["commit_id"])
            if record["status"] == "FAILED":
                raise ContractError(record["error"])
            require(record["status"] == "READY", "REQUEST_IN_PROGRESS")
            workspace = record["workspace"]
            ref = self._ref(record["target_ref_id"])
            failure = "BRANCH_ARCHIVED" if ref.state != "ACTIVE" else None
            if failure is None and (ref.target_commit_id, ref.lock_version) != (record["head"], record["ref_version"]):
                failure = "REF_MOVED"
            if workspace.revision != record["revision"]:
                failure = "WORKSPACE_MOVED"
            if failure:
                record.update(status="FAILED", error=failure)
                workspace.status = "OPEN"
                raise ContractError(failure)
            candidate = json.loads(record["candidate"])
            remaining = edits_between(candidate["states"], record["working_state"])
            commit_id = candidate["manifest"]["commit_id"]
            # Production: all writes below belong to ONE PostgreSQL transaction.
            self._commits[commit_id] = record["candidate"]
            ref.target_commit_id, ref.lock_version = commit_id, ref.lock_version + 1
            workspace.base_commit_id, workspace.base_ref_lock_version = ref.target_commit_id, ref.lock_version
            workspace.working, workspace.staged = remaining, {}
            workspace.restore_id, workspace.status = None, "OPEN"
            workspace.revision += 1
            record.update(status="COMMITTED", commit_id=commit_id)
            return self.get(commit_id)

    def commit(self, workspace, author_id, message, key, expected_revision):
        return self.finish(self.prepare(workspace, author_id, message, key, expected_revision))
