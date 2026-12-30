"""校验运行的授权、输入对象状态和执行身份。执行端从已批准的本地任务中解析这些值。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass

from medprovenance_sdk import AuthorizedDataset, Member, SnapshotPin
from medprovenance_sdk.proof import hash_text, identifier, require

from .engine import MAX_BYTES, REPOSITORY, Recipe, digest, sha


def verify_state(state: dict, member: Member, expected: str) -> None:
    """沿用 ObjectState v1 到 ManifestEntry 的投影，不向协议增加执行字段。"""
    require(digest(state) == expected)
    require(state["object_state_schema_version"] == "1.0")
    require(member.format == "NIfTI" and member.role == "image")
    fields = asdict(member)
    meta = state["metadata_snapshot"]
    require(digest(meta) == fields.pop("metadata_digest"))
    require(digest(meta["semantic"]) == fields.pop("semantic_metadata_digest"))
    require(set(state) == set(fields) | {"metadata_snapshot", "object_state_schema_version"})
    require(all(state[key] == value for key, value in fields.items()))
    require(type(state["size_bytes"]) is int and 352 <= member.size_bytes <= MAX_BYTES)


@dataclass(frozen=True)
class Admission:
    owner_id: str
    experiment_id: str
    run_id: str
    frozen_digest: str
    state_digest: str
    pin: SnapshotPin
    recipe: Recipe

    def __post_init__(self) -> None:
        for value in (self.owner_id, self.experiment_id, self.run_id):
            identifier(value)
        hash_text(self.frozen_digest)
        hash_text(self.state_digest)

    @property
    def workflow_id(self) -> str:
        return "research/" + self.run_id

    def check(self, actor: str, detail: dict, *, status: str = "RUNNING") -> dict:
        require(actor == detail["owner_id"] == self.owner_id)
        require(detail["id"] == self.experiment_id)
        (run,) = (r for r in detail["runs"] if r["id"] == self.run_id)
        require(run["experiment_id"] == self.experiment_id and run["status"] == status)
        (frozen,) = (f for f in detail["inputs"] if f["id"] == run["experiment_input_id"])
        require(digest(frozen) == self.frozen_digest)
        require(frozen["experiment_id"] == self.experiment_id and len(frozen["object_list"]) == 1)
        require(frozen["dataset_id"] == self.pin.dataset_id)
        require(frozen["dataset_commit_id"] == self.pin.commit_id)
        require(frozen["dataset_manifest_digest"] == self.pin.manifest_digest)
        require(frozen["dataset_merkle_root"] == self.pin.merkle_root)
        require(run["code_repository"] == REPOSITORY)
        require(run["code_commit_id"] == frozen["code_commit_id"] == self.recipe.code_commit_id)
        require(run["environment"] == self.recipe.environment)
        require(run["container_image_digest"] == self.recipe.image_digest)
        require(frozen["preprocess_config_digest"] == self.recipe.config_digest)
        require(digest(run["parameters"]) == run["parameters_digest"] == self.recipe.config_digest)
        return frozen


@dataclass(frozen=True)
class Source:
    """两项回调由受信调度端提供，读取详情时重新获取当前用户和授权实验。"""

    admission: Admission
    api_url: str
    token: Callable[[], str]
    lookup: Callable[[], tuple[str, dict]]
    state: dict

    def authorize(self) -> dict:
        return self.admission.check(*self.lookup())

    def read(self) -> bytes:
        frozen = self.authorize()
        dataset = AuthorizedDataset.from_experiment(
            self.api_url, self.token, frozen, pin=self.admission.pin, proof_mode="case"
        )
        require(len(dataset) == 1)
        verify_state(self.state, dataset.members[0], self.admission.state_digest)
        member, data, _ = dataset.read(0)
        require(sha(data) == member.sha256)
        return data
