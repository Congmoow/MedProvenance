"""Temporal 的 JSON I/O 契约；Python 3.10+，只用标准库，不导入 ORM/SDK。"""
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
import json
import re
from typing import Optional


class Stage(str, Enum):
    LOADED = 'LOADED'
    FILES_VERIFIED = 'FILES_VERIFIED'
    MANIFEST_BUILT = 'MANIFEST_BUILT'
    MERKLE_BUILT = 'MERKLE_BUILT'
    DIGESTS_VERIFIED = 'DIGESTS_VERIFIED'
    COMMITMENT_BUILT = 'COMMITMENT_BUILT'
    PERSISTED = 'PERSISTED'
    SUBMITTED = 'SUBMITTED'
    RECEIPT_FOUND = 'RECEIPT_FOUND'
    RECONCILED = 'RECONCILED'
    FINALIZED = 'FINALIZED'


@dataclass(frozen=True)
class ReleaseWorkflowInput:
    release_request_id: str
    dataset_commit_id: str


@dataclass(frozen=True)
class BlobRef:
    """不可变File Object定位；不携带签名URL、临时凭据或原文大数组。"""
    file_object_id: str
    sha256: str
    size_bytes: int
    storage_object_id: str
    storage_version_id: Optional[str]


@dataclass(frozen=True)
class ReceiptRef:
    transaction_id: str
    tx_hash: str
    block_number: int
    block_hash: str
    log_index: Optional[int]  # 重复幂等交易无新事件时为None，须读取历史Anchor
    receipt_status: str      # SUCCESS；revert转入分类失败，不作为成功输出


@dataclass(frozen=True)
class FrozenCommitContext:
    """唯一跨Activity业务载体；每一步 dataclasses.replace 产生新值。

    stage之前字段不可变；后续字段仅从None填入经校验结果。Workflow history只记录引用。
    context_schema_version与业务Manifest版本分离。
    """
    context_schema_version: str
    stage: Stage
    release_request_id: str
    release_record_id: str
    dataset_id: str
    dataset_commit_id: str
    parent_commit_id: Optional[str]
    parent_manifest_digest: Optional[str]
    manifest_digest: str
    merkle_root: str
    changeset_digest: str
    file_count: int
    publisher_address: str
    published_by_user_id: str
    network_id: str
    contract_address: str
    trust_profile_digest: str
    contract_profile_digest: str
    signer_key_id: str
    manifest: BlobRef
    changeset: BlobRef
    member_snapshot: BlobRef
    manifest_schema_version: str
    merkle_schema_version: str
    hash_algorithm: str = 'SHA-256'
    canonicalization_scheme: str = 'RFC8785-JCS'
    file_check_report: Optional[BlobRef] = None
    candidate_manifest: Optional[BlobRef] = None
    candidate_merkle_root: Optional[str] = None
    commitment: Optional[BlobRef] = None
    commitment_digest: Optional[str] = None
    chain_anchor_id: Optional[str] = None
    transaction_id: Optional[str] = None
    tx_hash: Optional[str] = None
    receipt: Optional[ReceiptRef] = None


def to_json(context: FrozenCommitContext) -> str:
    def encode(value):
        if is_dataclass(value): return {f.name: encode(getattr(value, f.name)) for f in fields(value)}
        if isinstance(value, Enum): return value.value
        return value
    validate_context(context)
    return json.dumps(encode(context), ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def from_json(payload: str) -> FrozenCommitContext:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result: raise ValueError('duplicate field: ' + key)
            result[key] = value
        return result
    raw = json.loads(payload, object_pairs_hook=unique)
    # 仅兼容版本字段尚未引入时的历史工作流。新建上下文必须显式传入冻结版本对。
    if 'manifest_schema_version' not in raw and 'merkle_schema_version' not in raw:
        raw.update(manifest_schema_version='3.0', merkle_schema_version='1.0')
    elif 'manifest_schema_version' not in raw or 'merkle_schema_version' not in raw:
        raise ValueError('protocol')
    raw['stage'] = Stage(raw['stage'])
    for name in ('manifest','changeset','member_snapshot','file_check_report','candidate_manifest','commitment'):
        if raw.get(name) is not None: raw[name] = BlobRef(**raw[name])
    if raw.get('receipt') is not None: raw['receipt'] = ReceiptRef(**raw['receipt'])
    value = FrozenCommitContext(**raw)
    validate_context(value)
    return value


def validate_context(c: FrozenCommitContext) -> None:
    def require(test, message):
        if not test: raise ValueError(message)
    digest = lambda s: isinstance(s, str) and re.fullmatch('[0-9a-f]{64}', s) is not None
    uuid = lambda s: isinstance(s, str) and s != '00000000-0000-0000-0000-000000000000' and re.fullmatch('[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', s) is not None
    require(c.context_schema_version == '1.0', 'context schema')
    require(isinstance(c.stage, Stage), 'stage')
    for name in ('release_request_id','release_record_id','dataset_id','dataset_commit_id','published_by_user_id'):
        require(uuid(getattr(c,name)), name)
    require((c.parent_commit_id is None) == (c.parent_manifest_digest is None), 'parent pair')
    if c.parent_commit_id is not None: require(uuid(c.parent_commit_id) and digest(c.parent_manifest_digest), 'parent')
    for name in ('manifest_digest','merkle_root','changeset_digest','trust_profile_digest','contract_profile_digest'):
        require(digest(getattr(c,name)), name)
    for name in ('publisher_address','contract_address'):
        require(isinstance(getattr(c,name),str) and re.fullmatch('0x[0-9a-f]{40}',getattr(c,name)),name)
    require(type(c.file_count) is int and 0 <= c.file_count <= 2**53-1, 'file count')
    require(isinstance(c.network_id,str) and bool(c.network_id) and isinstance(c.signer_key_id,str) and bool(c.signer_key_id), 'configuration references')
    require((c.manifest_schema_version, c.merkle_schema_version) in (('4.0','2.0'), ('3.0','1.0'))
            and c.hash_algorithm == 'SHA-256' and c.canonicalization_scheme == 'RFC8785-JCS', 'protocol')
    for name in ('manifest','changeset','member_snapshot','file_check_report','candidate_manifest','commitment'):
        b = getattr(c,name)
        if b is not None:
            require(isinstance(b,BlobRef) and uuid(b.file_object_id) and uuid(b.storage_object_id) and digest(b.sha256), name)
            require(type(b.size_bytes) is int and 0 <= b.size_bytes <= 2**53-1, name+' size')
            require(b.storage_version_id is None or isinstance(b.storage_version_id,str),name+' version')
    require(c.manifest is not None and c.changeset is not None and c.member_snapshot is not None,'required objects')
    require(c.manifest.sha256 == c.manifest_digest and c.changeset.sha256 == c.changeset_digest,'source object digest')
    rank = list(Stage).index(c.stage)
    required=[(Stage.FILES_VERIFIED,'file_check_report'),(Stage.MANIFEST_BUILT,'candidate_manifest'),(Stage.MERKLE_BUILT,'candidate_merkle_root'),(Stage.COMMITMENT_BUILT,'commitment'),(Stage.COMMITMENT_BUILT,'commitment_digest'),(Stage.PERSISTED,'chain_anchor_id'),(Stage.SUBMITTED,'transaction_id'),(Stage.SUBMITTED,'tx_hash'),(Stage.RECEIPT_FOUND,'receipt')]
    for minimum,name in required:
        require((getattr(c,name) is not None) == (rank >= list(Stage).index(minimum)), name+' stage')
    if c.candidate_merkle_root is not None:require(digest(c.candidate_merkle_root),'candidate root')
    if rank >= list(Stage).index(Stage.DIGESTS_VERIFIED):
        require(c.candidate_manifest.sha256 == c.manifest_digest and c.candidate_merkle_root == c.merkle_root,'verified candidates')
    if c.commitment is not None:require(digest(c.commitment_digest) and c.commitment.sha256 == c.commitment_digest,'commitment')
    if c.chain_anchor_id is not None:require(uuid(c.chain_anchor_id),'anchor id')
    if c.transaction_id is not None:require(uuid(c.transaction_id),'transaction id')
    if c.tx_hash is not None:require(isinstance(c.tx_hash,str) and re.fullmatch('0x[0-9a-f]{64}',c.tx_hash),'transaction hash')
    if c.receipt is not None:
        r=c.receipt
        require(isinstance(r,ReceiptRef) and r.transaction_id == c.transaction_id and r.tx_hash == c.tx_hash,'receipt identity')
        require(type(r.block_number) is int and r.block_number >= 0 and re.fullmatch('0x[0-9a-f]{64}',r.block_hash),'receipt block')
        require(r.log_index is None or type(r.log_index) is int and r.log_index >= 0,'log index')
        require(r.receipt_status == 'SUCCESS','receipt status')
