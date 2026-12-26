-- 42 表全新绿地基线 DDL（PostgreSQL 16+）；唯一数据库架构真源，用于新部署环境一次性建库（含 D-089 100K 晚锁/质检门禁/GC 与并发防重修缮、D-090 人机双轨 WAL/分层叠加/MERKLE_TREE 派生索引/爆炸半径索引，以及 D-091 病例分片 Manifest v4 + Merkle v2 双协议成对校验）。
-- 纯净绿地基线，不含任何历史过渡字段（request_digest_version=1）或 NOT VALID 约束包袱。
-- ID 均由应用预分配；data_objects.id 必须 UUIDv7，其余身份使用非 NIL UUID。
-- JCS / Merkle / 字节读回属于规范模块，禁止使用 jsonb::text 计算协议摘要。
-- 100K 最终提交事务推荐晚锁顺序：先无锁预检 dataset_refs 跳过过期候选 -> INSERT 头记录并 COPY 200K 成员行 ->
-- 最后单行锁并 CAS UPDATE dataset_refs + 更新 workspace/commit_requests + 写 REF_ADVANCED 审计 -> COMMIT，
-- 将 dataset_refs 行锁持有时间压缩到单行更新与延迟验证窗口内。
BEGIN;
CREATE SCHEMA mvm;
SET LOCAL search_path = mvm, pg_catalog;

CREATE DOMAIN nonnil_uuid AS uuid CHECK (VALUE <> '00000000-0000-0000-0000-000000000000');
CREATE DOMAIN sha256_hex AS text CHECK (VALUE ~ '^[0-9a-f]{64}$');
CREATE DOMAIN evm_address AS text CHECK (VALUE ~ '^0x[0-9a-f]{40}$');
CREATE DOMAIN safe_size AS bigint CHECK (VALUE BETWEEN 0 AND 9007199254740991);
CREATE DOMAIN object_format AS text CHECK (VALUE IN ('DICOM','NIfTI','JSON','CSV','PNG','OTHER'));

CREATE SEQUENCE dataset_commit_number_seq AS integer;

CREATE TABLE users (
 id nonnil_uuid PRIMARY KEY, username text NOT NULL UNIQUE, display_name text NOT NULL,
 status text NOT NULL CHECK (status IN ('ACTIVE','DISABLED')),
 platform_role text NOT NULL DEFAULT 'RESEARCHER' CHECK (platform_role IN ('RESEARCHER','DATA_STEWARD','REVIEWER','SYS_ADMIN')),
 oidc_issuer text, oidc_subject text,
 created_at timestamptz NOT NULL,
 CHECK ((oidc_issuer IS NULL) = (oidc_subject IS NULL)),
 CHECK (oidc_issuer IS NULL OR (oidc_issuer ~ '[^[:space:]]' AND oidc_subject ~ '[^[:space:]]'))
);
CREATE UNIQUE INDEX users_oidc_identity_key ON users(oidc_issuer, oidc_subject) WHERE oidc_issuer IS NOT NULL;

CREATE TABLE datasets (
 id nonnil_uuid PRIMARY KEY, name text NOT NULL, description text NOT NULL DEFAULT '',
 data_type text NOT NULL CHECK (data_type IN ('DICOM','NIFTI','MIXED')),
 owner_id nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 status text NOT NULL CHECK (status IN ('ACTIVE','ARCHIVED')),
 created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL, UNIQUE(owner_id,name)
);
CREATE TABLE dataset_members (
 dataset_id nonnil_uuid NOT NULL REFERENCES datasets ON DELETE RESTRICT,
 user_id nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 role text NOT NULL CHECK (role IN ('OWNER','EDITOR','REVIEWER','VIEWER')),
 granted_by nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 created_at timestamptz NOT NULL, PRIMARY KEY(dataset_id,user_id)
);
CREATE TABLE subjects (
 id nonnil_uuid PRIMARY KEY, subject_code text NOT NULL UNIQUE,
 source_system text NOT NULL, deidentification_profile text NOT NULL, created_at timestamptz NOT NULL
);
CREATE TABLE dataset_subjects (
 dataset_id nonnil_uuid NOT NULL REFERENCES datasets ON DELETE RESTRICT,
 subject_id nonnil_uuid NOT NULL REFERENCES subjects ON DELETE RESTRICT,
 registered_by nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 created_at timestamptz NOT NULL, PRIMARY KEY(dataset_id,subject_id)
);
CREATE TABLE studies (
 id nonnil_uuid PRIMARY KEY, subject_id nonnil_uuid NOT NULL REFERENCES subjects ON DELETE RESTRICT,
 orthanc_resource_id text, study_instance_uid text NOT NULL, study_date date,
 metadata_json jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(metadata_json)='object')
);
CREATE TABLE series (
 id nonnil_uuid PRIMARY KEY, study_id nonnil_uuid NOT NULL REFERENCES studies ON DELETE RESTRICT,
 orthanc_resource_id text, series_instance_uid text NOT NULL, modality text NOT NULL,
 metadata_json jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(metadata_json)='object')
);
CREATE TABLE data_objects (
 id nonnil_uuid PRIMARY KEY CHECK (id::text ~ '^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$'),
 object_type text NOT NULL CHECK (object_type IN ('CASE','IMAGE','ANNOTATION','METADATA','OTHER')),
 subject_id nonnil_uuid NOT NULL REFERENCES subjects ON DELETE RESTRICT,
 stable_key text NOT NULL UNIQUE, created_at timestamptz NOT NULL
);
CREATE TABLE file_objects (
 id nonnil_uuid PRIMARY KEY, media_type text NOT NULL, size_bytes safe_size NOT NULL,
 sha256 sha256_hex NOT NULL UNIQUE,
 content_status text NOT NULL CHECK (content_status IN ('UPLOADING','READY','QUARANTINED','PURGED')),
 created_at timestamptz NOT NULL, UNIQUE(id,sha256), UNIQUE(id,size_bytes,sha256)
);
CREATE TABLE dataset_file_objects (
 dataset_id nonnil_uuid NOT NULL REFERENCES datasets ON DELETE RESTRICT,
 file_object_id nonnil_uuid NOT NULL REFERENCES file_objects ON DELETE RESTRICT,
 uploaded_by nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 created_at timestamptz NOT NULL, PRIMARY KEY(dataset_id,file_object_id)
);
CREATE TABLE image_instances (
 id nonnil_uuid PRIMARY KEY, series_id nonnil_uuid NOT NULL REFERENCES series ON DELETE RESTRICT,
 orthanc_resource_id text, sop_instance_uid text NOT NULL,
 file_object_id nonnil_uuid UNIQUE REFERENCES file_objects ON DELETE RESTRICT,
 metadata_json jsonb NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(metadata_json)='object')
);
CREATE TABLE storage_objects (
 id nonnil_uuid PRIMARY KEY, file_object_id nonnil_uuid NOT NULL UNIQUE REFERENCES file_objects ON DELETE RESTRICT,
 bucket text NOT NULL, object_key text NOT NULL, etag text, storage_version_id text,
 checksum_sha256 sha256_hex NOT NULL, retention_until timestamptz, created_at timestamptz NOT NULL,
 UNIQUE(bucket,object_key), FOREIGN KEY(file_object_id,checksum_sha256) REFERENCES file_objects(id,sha256) ON DELETE RESTRICT
);
-- 相互依赖的 FK 在相关表全部建立后补齐；实际插入仍有明确顺序。
CREATE TABLE workspaces (
 id nonnil_uuid PRIMARY KEY, dataset_id nonnil_uuid NOT NULL REFERENCES datasets ON DELETE RESTRICT,
 target_ref_id nonnil_uuid NOT NULL, base_commit_id nonnil_uuid,
 owner_id nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 status text NOT NULL CHECK (status IN ('OPEN','COMMITTING','CLOSED')),
 lock_version bigint NOT NULL CHECK(lock_version>=0), base_ref_lock_version bigint NOT NULL CHECK(base_ref_lock_version>=0),
 restored_from_commit_id nonnil_uuid, created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
 UNIQUE(dataset_id,id), UNIQUE(dataset_id,id,target_ref_id)
);
CREATE TABLE workspace_changes (
 id nonnil_uuid PRIMARY KEY, workspace_id nonnil_uuid NOT NULL REFERENCES workspaces ON DELETE RESTRICT,
 object_id nonnil_uuid NOT NULL REFERENCES data_objects ON DELETE RESTRICT,
 change_type text NOT NULL CHECK(change_type IN ('ADDED','MODIFIED','DELETED','MOVED','MOVED_AND_MODIFIED','UNCHANGED')),
 change_revision bigint NOT NULL CHECK(change_revision>=0), before_state_json jsonb, after_state_json jsonb,
 actor_kind text NOT NULL DEFAULT 'HUMAN' CHECK(actor_kind IN ('HUMAN','QC_WORKER','AI_AGENT')),
 source_layer text NOT NULL DEFAULT 'default' CHECK(length(trim(source_layer))>0),
 provenance_meta jsonb NOT NULL DEFAULT '{}' CHECK(jsonb_typeof(provenance_meta)='object'),
 detected_at timestamptz NOT NULL, created_at timestamptz NOT NULL,
 UNIQUE(workspace_id,object_id), UNIQUE(workspace_id,object_id,id)
);
CREATE TABLE staging_items (
 workspace_id nonnil_uuid NOT NULL, object_id nonnil_uuid NOT NULL, change_id nonnil_uuid NOT NULL,
 source_change_revision bigint NOT NULL CHECK(source_change_revision>=0), before_state_json jsonb,
 staged_state_json jsonb, staged_state_digest sha256_hex NOT NULL, selected boolean NOT NULL,
 created_at timestamptz NOT NULL, PRIMARY KEY(workspace_id,object_id),
 FOREIGN KEY(workspace_id,object_id,change_id) REFERENCES workspace_changes(workspace_id,object_id,id) ON DELETE RESTRICT,
 CHECK(before_state_json IS NOT NULL OR staged_state_json IS NOT NULL)
);
CREATE TABLE changesets (
 id nonnil_uuid PRIMARY KEY, dataset_id nonnil_uuid NOT NULL REFERENCES datasets ON DELETE RESTRICT,
 parent_commit_id nonnil_uuid, workspace_id nonnil_uuid NOT NULL, author_id nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 message text NOT NULL, changeset_schema_version text NOT NULL CHECK(changeset_schema_version='1.0'),
 changeset_digest sha256_hex NOT NULL, changeset_object_id nonnil_uuid NOT NULL,
 parent_manifest_digest sha256_hex, authored_at timestamptz NOT NULL,
 restored_from_commit_id nonnil_uuid, restored_from_manifest_digest sha256_hex,
 item_count bigint NOT NULL CHECK(item_count>=0), created_at timestamptz NOT NULL,
 created_in_xact xid8 NOT NULL DEFAULT pg_current_xact_id(),
 UNIQUE(dataset_id,id), FOREIGN KEY(dataset_id,workspace_id) REFERENCES workspaces(dataset_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(changeset_object_id,changeset_digest) REFERENCES file_objects(id,sha256) ON DELETE RESTRICT,
 CHECK((parent_commit_id IS NULL)=(parent_manifest_digest IS NULL)),
 CHECK((restored_from_commit_id IS NULL)=(restored_from_manifest_digest IS NULL)),
 CHECK(authored_at=date_trunc('milliseconds',authored_at))
);
CREATE TABLE dataset_commits (
 id nonnil_uuid PRIMARY KEY, dataset_id nonnil_uuid NOT NULL REFERENCES datasets ON DELETE RESTRICT,
 commit_number integer NOT NULL DEFAULT nextval('dataset_commit_number_seq') CHECK(commit_number>0),
 label text NOT NULL, status text NOT NULL CHECK(status='COMMITTED'), parent_commit_id nonnil_uuid,
 changeset_id nonnil_uuid NOT NULL UNIQUE, manifest_digest sha256_hex NOT NULL, merkle_root sha256_hex NOT NULL,
 created_by nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT, manifest_object_id nonnil_uuid NOT NULL,
 created_at timestamptz NOT NULL,
 created_in_xact xid8 NOT NULL DEFAULT pg_current_xact_id(),
 UNIQUE(dataset_id,id), UNIQUE(dataset_id,commit_number),
 FOREIGN KEY(dataset_id,changeset_id) REFERENCES changesets(dataset_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(dataset_id,parent_commit_id) REFERENCES dataset_commits(dataset_id,id) MATCH SIMPLE ON DELETE RESTRICT,
 FOREIGN KEY(manifest_object_id,manifest_digest) REFERENCES file_objects(id,sha256) ON DELETE RESTRICT,
 CHECK(parent_commit_id<>id)
);
CREATE UNIQUE INDEX dataset_commits_one_root ON dataset_commits(dataset_id) WHERE parent_commit_id IS NULL;

ALTER TABLE workspaces ADD FOREIGN KEY(dataset_id,base_commit_id) REFERENCES dataset_commits(dataset_id,id) MATCH SIMPLE ON DELETE RESTRICT;
ALTER TABLE workspaces ADD FOREIGN KEY(dataset_id,restored_from_commit_id) REFERENCES dataset_commits(dataset_id,id) MATCH SIMPLE ON DELETE RESTRICT;
ALTER TABLE changesets ADD FOREIGN KEY(dataset_id,parent_commit_id) REFERENCES dataset_commits(dataset_id,id) MATCH SIMPLE ON DELETE RESTRICT;
ALTER TABLE changesets ADD FOREIGN KEY(dataset_id,restored_from_commit_id) REFERENCES dataset_commits(dataset_id,id) MATCH SIMPLE ON DELETE RESTRICT;

CREATE TABLE changeset_items (
 changeset_id nonnil_uuid NOT NULL REFERENCES changesets ON DELETE RESTRICT,
 object_id nonnil_uuid NOT NULL REFERENCES data_objects ON DELETE RESTRICT,
 change_type text NOT NULL CHECK(change_type IN ('ADDED','MODIFIED','DELETED','MOVED','MOVED_AND_MODIFIED')),
 before_file_object_id nonnil_uuid REFERENCES file_objects ON DELETE RESTRICT,
 after_file_object_id nonnil_uuid REFERENCES file_objects ON DELETE RESTRICT,
 before_path text, after_path text, before_state_json jsonb, after_state_json jsonb,
 metadata_diff_json jsonb NOT NULL DEFAULT '{}', PRIMARY KEY(changeset_id,object_id),
 CHECK(before_state_json IS NOT NULL OR after_state_json IS NOT NULL),
 CHECK(before_state_json IS DISTINCT FROM after_state_json),
 CHECK((before_state_json IS NULL)=(before_file_object_id IS NULL)),
 CHECK((after_state_json IS NULL)=(after_file_object_id IS NULL)),
 CHECK((before_state_json IS NULL)=(before_path IS NULL)),
 CHECK((after_state_json IS NULL)=(after_path IS NULL))
);
CREATE TABLE commit_items (
 commit_id nonnil_uuid NOT NULL REFERENCES dataset_commits ON DELETE RESTRICT,
 object_id nonnil_uuid NOT NULL REFERENCES data_objects ON DELETE RESTRICT,
 file_object_id nonnil_uuid NOT NULL REFERENCES file_objects ON DELETE RESTRICT,
 case_id text NOT NULL CHECK(case_id<>''), format object_format NOT NULL, relative_path text NOT NULL,
 role text NOT NULL CHECK(role IN ('IMAGE','ANNOTATION','METADATA','OTHER')),
 metadata_snapshot jsonb NOT NULL CHECK(jsonb_typeof(metadata_snapshot)='object'),
 PRIMARY KEY(commit_id,object_id), UNIQUE(commit_id,relative_path)
);
CREATE TABLE manifests (
 id nonnil_uuid PRIMARY KEY, dataset_id nonnil_uuid NOT NULL, commit_id nonnil_uuid NOT NULL UNIQUE,
 parent_commit_id nonnil_uuid, parent_manifest_digest sha256_hex,
 changeset_digest sha256_hex NOT NULL, manifest_digest sha256_hex NOT NULL,
 canonicalization_scheme text NOT NULL CHECK(canonicalization_scheme='RFC8785-JCS'),
 manifest_schema_version text NOT NULL CHECK(manifest_schema_version IN ('3.0','4.0')),
 merkle_schema_version text NOT NULL CHECK(merkle_schema_version IN ('1.0','2.0')),
 hash_algorithm text NOT NULL CHECK(hash_algorithm='SHA-256'),
 entry_count bigint NOT NULL CHECK(entry_count>=0),
 case_shard_count bigint NOT NULL DEFAULT 0 CHECK(case_shard_count>=0),
 case_shards_json jsonb NOT NULL DEFAULT '[]' CHECK(jsonb_typeof(case_shards_json)='array'),
 created_at timestamptz NOT NULL,
 created_in_xact xid8 NOT NULL DEFAULT pg_current_xact_id(),
 UNIQUE(commit_id,manifest_digest), UNIQUE(dataset_id,commit_id,manifest_digest,changeset_digest),
 FOREIGN KEY(dataset_id,commit_id) REFERENCES dataset_commits(dataset_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(dataset_id,parent_commit_id) REFERENCES dataset_commits(dataset_id,id) MATCH SIMPLE ON DELETE RESTRICT,
 FOREIGN KEY(parent_commit_id,parent_manifest_digest) REFERENCES manifests(commit_id,manifest_digest) MATCH SIMPLE ON DELETE RESTRICT,
 CHECK((parent_commit_id IS NULL)=(parent_manifest_digest IS NULL)),
 CHECK((manifest_schema_version='4.0' AND merkle_schema_version='2.0')
    OR (manifest_schema_version='3.0' AND merkle_schema_version='1.0')),
 CHECK(case_shard_count=jsonb_array_length(case_shards_json))
);
ALTER TABLE changesets ADD FOREIGN KEY(parent_commit_id,parent_manifest_digest) REFERENCES manifests(commit_id,manifest_digest) MATCH SIMPLE ON DELETE RESTRICT;
ALTER TABLE changesets ADD FOREIGN KEY(restored_from_commit_id,restored_from_manifest_digest) REFERENCES manifests(commit_id,manifest_digest) MATCH SIMPLE ON DELETE RESTRICT;

CREATE TABLE manifest_entries (
 manifest_id nonnil_uuid NOT NULL REFERENCES manifests ON DELETE RESTRICT,
 object_id nonnil_uuid NOT NULL REFERENCES data_objects ON DELETE RESTRICT,
 case_id text NOT NULL CHECK(case_id<>''), role text NOT NULL CHECK(role IN ('image','annotation','metadata','other')),
 format object_format NOT NULL, relative_path text NOT NULL,
 file_object_id nonnil_uuid NOT NULL, size_bytes safe_size NOT NULL, sha256 sha256_hex NOT NULL,
 metadata_digest sha256_hex NOT NULL, semantic_metadata_digest sha256_hex, leaf_hash sha256_hex,
 PRIMARY KEY(manifest_id,object_id), UNIQUE(manifest_id,relative_path),
 FOREIGN KEY(file_object_id,size_bytes,sha256) REFERENCES file_objects(id,size_bytes,sha256) ON DELETE RESTRICT,
 CHECK((format IN ('DICOM','NIfTI'))=(semantic_metadata_digest IS NOT NULL))
);
CREATE TABLE dataset_refs (
 id nonnil_uuid PRIMARY KEY, dataset_id nonnil_uuid NOT NULL REFERENCES datasets ON DELETE RESTRICT,
 name text NOT NULL, target_commit_id nonnil_uuid,
 updated_by nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 lock_version bigint NOT NULL CHECK(lock_version>=0), updated_at timestamptz NOT NULL,
 kind text NOT NULL CHECK(kind IN ('MAIN','WORK')),
 state text NOT NULL CHECK(state IN ('ACTIVE','ARCHIVED')),
 fork_commit_id nonnil_uuid, fork_manifest_digest sha256_hex,
 origin_ref_id nonnil_uuid, origin_head_commit_id nonnil_uuid, origin_ref_lock_version bigint,
 purpose text NOT NULL,
 created_by nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT, created_at timestamptz NOT NULL,
 archived_by nonnil_uuid REFERENCES users ON DELETE RESTRICT, archived_at timestamptz,
 UNIQUE(dataset_id,name), UNIQUE(dataset_id,id),
 FOREIGN KEY(dataset_id,target_commit_id) REFERENCES dataset_commits(dataset_id,id) MATCH SIMPLE ON DELETE RESTRICT,
 FOREIGN KEY(dataset_id,fork_commit_id) REFERENCES dataset_commits(dataset_id,id) MATCH SIMPLE ON DELETE RESTRICT,
 FOREIGN KEY(dataset_id,origin_head_commit_id) REFERENCES dataset_commits(dataset_id,id) MATCH SIMPLE ON DELETE RESTRICT,
 FOREIGN KEY(dataset_id,origin_ref_id) REFERENCES dataset_refs(dataset_id,id) MATCH SIMPLE ON DELETE RESTRICT,
 CONSTRAINT ref_text_nonblank CHECK(name ~ '[^[:space:]]' AND purpose ~ '[^[:space:]]'),
 CHECK((state='ACTIVE' AND archived_by IS NULL AND archived_at IS NULL)
    OR (state='ARCHIVED' AND archived_by IS NOT NULL AND archived_at IS NOT NULL)),
 CHECK((kind='MAIN' AND fork_commit_id IS NULL AND fork_manifest_digest IS NULL AND origin_ref_id IS NULL
        AND origin_head_commit_id IS NULL AND origin_ref_lock_version IS NULL AND name='main')
    OR (kind='WORK' AND fork_commit_id IS NOT NULL AND fork_manifest_digest IS NOT NULL AND origin_ref_id IS NOT NULL
        AND origin_head_commit_id IS NOT NULL AND origin_ref_lock_version IS NOT NULL AND name<>'main'))
);
ALTER TABLE workspaces ADD CONSTRAINT workspaces_target_ref_fk
 FOREIGN KEY(dataset_id,target_ref_id) REFERENCES dataset_refs(dataset_id,id) ON DELETE RESTRICT;

CREATE TABLE branch_requests (
 id nonnil_uuid PRIMARY KEY, dataset_id nonnil_uuid NOT NULL REFERENCES datasets ON DELETE RESTRICT,
 requested_by_user_id nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 idempotency_key text NOT NULL, request_digest sha256_hex NOT NULL,
 source_ref_id nonnil_uuid NOT NULL, base_commit_id nonnil_uuid NOT NULL, result_ref_id nonnil_uuid,
 branch_name text NOT NULL CHECK(branch_name ~ '[^[:space:]]' AND branch_name<>'main'),
 purpose text NOT NULL CHECK(purpose ~ '[^[:space:]]'),
 status text NOT NULL CHECK(status IN ('PENDING','COMMITTED','FAILED')), error_code text,
 created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
 UNIQUE(dataset_id,requested_by_user_id,idempotency_key),
 FOREIGN KEY(dataset_id,source_ref_id) REFERENCES dataset_refs(dataset_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(dataset_id,base_commit_id) REFERENCES dataset_commits(dataset_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(dataset_id,result_ref_id) REFERENCES dataset_refs(dataset_id,id) ON DELETE RESTRICT,
 CHECK((status='COMMITTED')=(result_ref_id IS NOT NULL))
);
CREATE TABLE derived_indexes (
 id nonnil_uuid PRIMARY KEY, dataset_id nonnil_uuid NOT NULL, commit_id nonnil_uuid NOT NULL,
 index_type text NOT NULL CHECK(index_type IN ('OBJECT_HISTORY','CASE_HISTORY','DIFF','STATS','MERKLE_TREE')),
 source_manifest_digest sha256_hex NOT NULL, source_changeset_digest sha256_hex NOT NULL,
 against_manifest_digest sha256_hex, builder_version text NOT NULL, parent_index_digest sha256_hex,
 payload_digest sha256_hex, index_digest sha256_hex UNIQUE,
 build_mode text NOT NULL CHECK(build_mode IN ('INCREMENTAL','FULL_REBUILD','FULL_SNAPSHOT')),
 status text NOT NULL CHECK(status IN ('BUILDING','READY','STALE','FAILED')),
 payload_object_id nonnil_uuid, built_at timestamptz,
 UNIQUE NULLS NOT DISTINCT(dataset_id,source_manifest_digest,index_type,builder_version,against_manifest_digest),
 FOREIGN KEY(dataset_id,commit_id,source_manifest_digest,source_changeset_digest)
  REFERENCES manifests(dataset_id,commit_id,manifest_digest,changeset_digest) ON DELETE RESTRICT,
 FOREIGN KEY(payload_object_id,payload_digest) REFERENCES file_objects(id,sha256) MATCH SIMPLE ON DELETE RESTRICT,
 CHECK((payload_object_id IS NULL)=(payload_digest IS NULL)),
 CHECK(status<>'READY' OR (payload_object_id IS NOT NULL AND payload_digest IS NOT NULL AND index_digest IS NOT NULL AND built_at IS NOT NULL)),
 CHECK((index_type='DIFF')=(against_manifest_digest IS NOT NULL))
);
CREATE TABLE release_requests (
 id nonnil_uuid PRIMARY KEY, dataset_id nonnil_uuid NOT NULL, commit_id nonnil_uuid NOT NULL,
 idempotency_key text NOT NULL, release_note text,
 requested_by_user_id nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 publisher_address evm_address NOT NULL,
 status text NOT NULL CHECK(status IN ('PENDING','RUNNING','RETRYABLE','CONFIRMED','FAILED','ABANDONED','RECONCILE_FAILED')),
 network_id text NOT NULL, contract_address evm_address NOT NULL, signer_key_id text NOT NULL,
 trust_profile_digest sha256_hex NOT NULL, contract_profile_digest sha256_hex NOT NULL,
 error_code text, created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
 abandoned_at timestamptz, abandoned_by_user_id nonnil_uuid REFERENCES users ON DELETE RESTRICT,
 abandon_reason text, abandon_evidence_json jsonb,
 UNIQUE(dataset_id,requested_by_user_id,idempotency_key),
 UNIQUE(id,dataset_id,commit_id,publisher_address,requested_by_user_id),
 FOREIGN KEY(dataset_id,commit_id) REFERENCES dataset_commits(dataset_id,id) ON DELETE RESTRICT,
 CHECK((status='ABANDONED')=(abandoned_at IS NOT NULL)),
 CHECK(status='ABANDONED' OR (abandoned_by_user_id IS NULL AND abandon_reason IS NULL AND abandon_evidence_json IS NULL)),
 CHECK(status<>'ABANDONED' OR (abandoned_by_user_id IS NOT NULL AND abandon_reason IS NOT NULL AND length(trim(abandon_reason))>0 AND abandon_evidence_json IS NOT NULL AND jsonb_typeof(abandon_evidence_json)='object'))
);
CREATE UNIQUE INDEX release_requests_active_commit ON release_requests(commit_id) WHERE status<>'FAILED';

CREATE TABLE chain_anchors (
 id nonnil_uuid PRIMARY KEY, network_id text NOT NULL, contract_address evm_address NOT NULL,
 dataset_id nonnil_uuid NOT NULL, commit_id nonnil_uuid NOT NULL, parent_commit_id nonnil_uuid,
 manifest_digest sha256_hex NOT NULL, merkle_root sha256_hex NOT NULL, commitment_digest sha256_hex NOT NULL UNIQUE,
 file_count bigint NOT NULL CHECK(file_count>=0), hash_algorithm text NOT NULL CHECK(hash_algorithm='SHA-256'),
 manifest_schema_version text NOT NULL CHECK(manifest_schema_version IN ('3.0','4.0')),
 merkle_schema_version text NOT NULL CHECK(merkle_schema_version IN ('1.0','2.0')),
 canonicalization_scheme text NOT NULL CHECK(canonicalization_scheme='RFC8785-JCS'),
 publisher_address evm_address NOT NULL,
 status text NOT NULL CHECK(status IN ('PENDING','SUBMITTED','CONFIRMED','RECONCILE_FAILED','ABANDONED')),
 anchored_at timestamptz, abandoned_at timestamptz, abandoned_by_user_id nonnil_uuid REFERENCES users ON DELETE RESTRICT,
 abandon_reason text, abandon_evidence_json jsonb,
 UNIQUE(dataset_id,commit_id), UNIQUE(id,dataset_id,commit_id,commitment_digest,publisher_address),
 FOREIGN KEY(dataset_id,commit_id) REFERENCES dataset_commits(dataset_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(dataset_id,parent_commit_id) REFERENCES dataset_commits(dataset_id,id) MATCH SIMPLE ON DELETE RESTRICT,
 CHECK((manifest_schema_version='4.0' AND merkle_schema_version='2.0')
    OR (manifest_schema_version='3.0' AND merkle_schema_version='1.0')),
 CHECK(status<>'CONFIRMED' OR anchored_at IS NOT NULL),
 CHECK((status='ABANDONED')=(abandoned_at IS NOT NULL)),
 CHECK(status='ABANDONED' OR (abandoned_by_user_id IS NULL AND abandon_reason IS NULL AND abandon_evidence_json IS NULL)),
 CHECK(status<>'ABANDONED' OR (anchored_at IS NULL AND abandoned_by_user_id IS NOT NULL AND abandon_reason IS NOT NULL AND length(trim(abandon_reason))>0 AND abandon_evidence_json IS NOT NULL AND jsonb_typeof(abandon_evidence_json)='object'))
);
CREATE TABLE release_records (
 id nonnil_uuid PRIMARY KEY, release_request_id nonnil_uuid NOT NULL UNIQUE,
 dataset_id nonnil_uuid NOT NULL, commit_id nonnil_uuid NOT NULL,
 publisher_address evm_address NOT NULL, published_by_user_id nonnil_uuid NOT NULL,
 commitment_digest sha256_hex UNIQUE, chain_anchor_id nonnil_uuid UNIQUE,
 status text NOT NULL CHECK(status IN ('PENDING','VERIFYING','READY_TO_ANCHOR','ANCHORING','RETRYABLE','RELEASED','FAILED','ABANDONED','RECONCILE_FAILED')),
 created_at timestamptz NOT NULL, released_at timestamptz,
 abandoned_at timestamptz, abandoned_by_user_id nonnil_uuid REFERENCES users ON DELETE RESTRICT,
 abandon_reason text, abandon_evidence_json jsonb,
 FOREIGN KEY(release_request_id,dataset_id,commit_id,publisher_address,published_by_user_id)
  REFERENCES release_requests(id,dataset_id,commit_id,publisher_address,requested_by_user_id) ON DELETE RESTRICT,
 FOREIGN KEY(dataset_id,commit_id) REFERENCES dataset_commits(dataset_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(chain_anchor_id,dataset_id,commit_id,commitment_digest,publisher_address)
  REFERENCES chain_anchors(id,dataset_id,commit_id,commitment_digest,publisher_address) MATCH SIMPLE ON DELETE RESTRICT,
 CHECK(chain_anchor_id IS NULL OR commitment_digest IS NOT NULL),
 CHECK(status NOT IN ('READY_TO_ANCHOR','ANCHORING','RELEASED','ABANDONED','RECONCILE_FAILED') OR chain_anchor_id IS NOT NULL),
 CHECK(status<>'FAILED' OR (chain_anchor_id IS NULL AND commitment_digest IS NULL)),
 CHECK((status<>'RELEASED' OR released_at IS NOT NULL) AND (status IN ('RELEASED','RECONCILE_FAILED') OR released_at IS NULL)),
 CHECK((status='ABANDONED')=(abandoned_at IS NOT NULL)),
 CHECK(status='ABANDONED' OR (abandoned_by_user_id IS NULL AND abandon_reason IS NULL AND abandon_evidence_json IS NULL)),
 CHECK(status<>'ABANDONED' OR (abandoned_by_user_id IS NOT NULL AND abandon_reason IS NOT NULL AND length(trim(abandon_reason))>0 AND abandon_evidence_json IS NOT NULL AND jsonb_typeof(abandon_evidence_json)='object'))
);
CREATE UNIQUE INDEX release_records_active_commit ON release_records(commit_id) WHERE status<>'FAILED';

CREATE TABLE chain_transactions (
 id nonnil_uuid PRIMARY KEY, chain_anchor_id nonnil_uuid NOT NULL REFERENCES chain_anchors ON DELETE RESTRICT,
 idempotency_key text NOT NULL UNIQUE, tx_hash text UNIQUE CHECK(tx_hash ~ '^0x[0-9a-f]{64}$'),
 attempt_number integer NOT NULL CHECK(attempt_number>0), nonce numeric(20,0) NOT NULL CHECK(nonce>=0),
 signer_attempt_ref text NOT NULL UNIQUE, UNIQUE(chain_anchor_id,attempt_number),
 block_number bigint CHECK(block_number>=0),
 block_hash text CHECK(block_hash ~ '^0x[0-9a-f]{64}$'),
 receipt_status text NOT NULL CHECK(receipt_status IN ('PREPARED','SUBMITTED','CONFIRMED','REVERTED','UNKNOWN')),
 prepared_at timestamptz NOT NULL, submitted_at timestamptz, confirmed_at timestamptz, error_message text,
 CONSTRAINT receipt_block_evidence CHECK (
  (block_hash IS NULL OR block_number IS NOT NULL) AND
  (receipt_status NOT IN ('CONFIRMED','REVERTED') OR (block_hash IS NOT NULL AND block_number IS NOT NULL)) AND
  (receipt_status <> 'PREPARED' OR (block_hash IS NULL AND block_number IS NULL))
 ),
 CONSTRAINT chain_transactions_timestamps_check CHECK (
  (receipt_status='PREPARED' AND submitted_at IS NULL) OR
  (receipt_status<>'PREPARED' AND submitted_at IS NOT NULL)
 )
);
CREATE TABLE outbox_events (
 id nonnil_uuid PRIMARY KEY, aggregate_type text NOT NULL CHECK(aggregate_type='release_request'),
 aggregate_id nonnil_uuid NOT NULL UNIQUE, event_type text NOT NULL CHECK(event_type='ReleaseRequested'),
 payload_json jsonb NOT NULL CHECK(jsonb_typeof(payload_json)='object' AND NOT payload_json ? 'release_note'),
 status text NOT NULL CHECK(status IN ('PENDING','DISPATCHED','FAILED')), attempts integer NOT NULL CHECK(attempts>=0),
 available_at timestamptz NOT NULL, created_at timestamptz NOT NULL
);
CREATE TABLE verification_records (
 id nonnil_uuid PRIMARY KEY, commit_id nonnil_uuid NOT NULL REFERENCES dataset_commits ON DELETE RESTRICT,
 manifest_digest_expected sha256_hex NOT NULL, manifest_digest_actual sha256_hex,
 changeset_digest_expected sha256_hex, changeset_digest_actual sha256_hex,
 merkle_root_expected sha256_hex NOT NULL, merkle_root_actual sha256_hex,
 commitment_digest_expected sha256_hex, commitment_digest_actual sha256_hex,
 verification_scope text NOT NULL CHECK(verification_scope IN ('FULL','EVIDENCE_REPLAY')),
 trust_basis text NOT NULL CHECK(trust_basis IN ('CHAIN_ANCHOR','LOCAL_SNAPSHOT')),
 evidence_bundle_object_id nonnil_uuid REFERENCES file_objects ON DELETE RESTRICT,
 evidence_bundle_digest_expected sha256_hex, evidence_bundle_digest_actual sha256_hex,
 evidence_availability text NOT NULL CHECK(evidence_availability IN ('AVAILABLE','MISSING','UNREACHABLE','ACCESS_DENIED','NOT_CHECKED')),
 changeset_replay_status text NOT NULL CHECK(changeset_replay_status IN ('PASS','MISMATCH','NOT_RUN')),
 evidence_issues_json jsonb NOT NULL DEFAULT '[]' CHECK(jsonb_typeof(evidence_issues_json)='array'),
 status text NOT NULL CHECK(status IN ('RUNNING','PASS','FILE_MISMATCH','MANIFEST_MISMATCH','CHANGESET_MISMATCH','EVIDENCE_MISMATCH','MERKLE_MISMATCH','CHAIN_MISMATCH','INCOMPLETE','ERROR')),
 started_at timestamptz NOT NULL, completed_at timestamptz,
 report_object_id nonnil_uuid REFERENCES file_objects ON DELETE RESTRICT,
 UNIQUE(id,commit_id,manifest_digest_expected,evidence_bundle_object_id,evidence_bundle_digest_actual),
 CHECK((completed_at IS NULL)=(status='RUNNING')),
 CHECK((completed_at IS NULL)=(report_object_id IS NULL)), CHECK(completed_at>=started_at),
 CHECK(trust_basis<>'LOCAL_SNAPSHOT' OR (commitment_digest_expected IS NULL AND commitment_digest_actual IS NULL)),
 CHECK(trust_basis<>'CHAIN_ANCHOR' OR commitment_digest_expected IS NOT NULL),
 CHECK(status IS DISTINCT FROM 'PASS' OR (
  changeset_replay_status='PASS' AND evidence_availability='AVAILABLE'
  AND manifest_digest_actual IS NOT NULL AND manifest_digest_actual=manifest_digest_expected
  AND changeset_digest_expected IS NOT NULL AND changeset_digest_actual IS NOT NULL AND changeset_digest_actual=changeset_digest_expected
  AND merkle_root_actual IS NOT NULL AND merkle_root_actual=merkle_root_expected
  AND evidence_bundle_object_id IS NOT NULL AND evidence_bundle_digest_actual IS NOT NULL
  AND (evidence_bundle_digest_expected IS NULL OR evidence_bundle_digest_actual=evidence_bundle_digest_expected)
  AND (trust_basis='LOCAL_SNAPSHOT' OR (commitment_digest_actual IS NOT NULL AND commitment_digest_actual=commitment_digest_expected))))
);
CREATE TABLE verification_items (
 verification_id nonnil_uuid NOT NULL REFERENCES verification_records ON DELETE RESTRICT,
 object_id nonnil_uuid NOT NULL REFERENCES data_objects ON DELETE RESTRICT,
 issue_code text NOT NULL CHECK(issue_code IN ('FILE_MISMATCH','MISSING','UNREACHABLE','ACCESS_DENIED','ERROR')),
 expected_sha256 sha256_hex, actual_sha256 sha256_hex, details_json jsonb NOT NULL DEFAULT '{}',
 PRIMARY KEY(verification_id,object_id)
);
CREATE TABLE experiments (
 id nonnil_uuid PRIMARY KEY, name text NOT NULL, owner_id nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 purpose text NOT NULL, created_at timestamptz NOT NULL
);
CREATE TABLE experiment_inputs (
 id nonnil_uuid PRIMARY KEY, experiment_id nonnil_uuid NOT NULL REFERENCES experiments ON DELETE RESTRICT,
 dataset_id nonnil_uuid NOT NULL, dataset_commit_id nonnil_uuid NOT NULL, changeset_id nonnil_uuid NOT NULL,
 changeset_digest sha256_hex NOT NULL, dataset_manifest_digest sha256_hex NOT NULL, dataset_merkle_root sha256_hex NOT NULL,
 release_commitment_digest sha256_hex, evidence_bundle_object_id nonnil_uuid NOT NULL,
 evidence_bundle_digest sha256_hex NOT NULL, evidence_verification_id nonnil_uuid NOT NULL,
 case_list_json jsonb NOT NULL CHECK(jsonb_typeof(case_list_json)='array'),
 object_list_json jsonb NOT NULL CHECK(jsonb_typeof(object_list_json)='array'),
 subset_manifest_digest sha256_hex NOT NULL, preprocess_config_digest sha256_hex NOT NULL, code_commit_id text NOT NULL,
 UNIQUE(experiment_id,dataset_commit_id,dataset_manifest_digest), UNIQUE(experiment_id,id),
 FOREIGN KEY(dataset_id,dataset_commit_id) REFERENCES dataset_commits(dataset_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(dataset_id,changeset_id) REFERENCES changesets(dataset_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(evidence_bundle_object_id,evidence_bundle_digest) REFERENCES file_objects(id,sha256) ON DELETE RESTRICT,
 FOREIGN KEY(evidence_verification_id,dataset_commit_id,dataset_manifest_digest,evidence_bundle_object_id,evidence_bundle_digest)
  REFERENCES verification_records(id,commit_id,manifest_digest_expected,evidence_bundle_object_id,evidence_bundle_digest_actual) ON DELETE RESTRICT
);
CREATE TABLE experiment_runs (
 id nonnil_uuid PRIMARY KEY, experiment_id nonnil_uuid NOT NULL REFERENCES experiments ON DELETE RESTRICT,
 experiment_input_id nonnil_uuid NOT NULL, status text NOT NULL CHECK(status IN ('PENDING','RUNNING','SUCCEEDED','FAILED')),
 code_repository text NOT NULL, code_commit_id text NOT NULL, parameters jsonb NOT NULL,
 parameters_digest sha256_hex NOT NULL, environment jsonb NOT NULL, container_image_digest sha256_hex NOT NULL,
 started_at timestamptz, completed_at timestamptz, metrics_json jsonb NOT NULL DEFAULT '{}', error_code text,
 FOREIGN KEY(experiment_id,experiment_input_id) REFERENCES experiment_inputs(experiment_id,id) ON DELETE RESTRICT
);
CREATE TABLE experiment_artifacts (
 id nonnil_uuid PRIMARY KEY, run_id nonnil_uuid NOT NULL REFERENCES experiment_runs ON DELETE RESTRICT,
 file_object_id nonnil_uuid NOT NULL REFERENCES file_objects ON DELETE RESTRICT,
 artifact_type text NOT NULL, created_at timestamptz NOT NULL, UNIQUE(run_id,file_object_id)
);
CREATE TABLE audit_events (
 id nonnil_uuid PRIMARY KEY, actor_user_id nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 action text NOT NULL, resource_type text NOT NULL, resource_id nonnil_uuid NOT NULL,
 before_json jsonb, after_json jsonb, request_id nonnil_uuid NOT NULL, created_at timestamptz NOT NULL
);
CREATE TABLE hash_benchmark_runs (
 id nonnil_uuid PRIMARY KEY, algorithm text NOT NULL CHECK(algorithm IN ('SHA-256','BLAKE3')),
 implementation text NOT NULL CHECK(implementation IN ('PYTHON_HASHLIB','CSHARP_PIPELINES','RUST_C_ABI_RAYON')),
 parallelism integer NOT NULL CHECK(parallelism>0), file_count bigint NOT NULL CHECK(file_count>=0),
 total_bytes bigint NOT NULL CHECK(total_bytes>=0), io_time_ms double precision NOT NULL CHECK(io_time_ms>=0),
 hash_time_ms double precision NOT NULL CHECK(hash_time_ms>=0), total_time_ms double precision NOT NULL CHECK(total_time_ms>=0),
 cpu_time_ms double precision NOT NULL CHECK(cpu_time_ms>=0), peak_memory_bytes bigint NOT NULL CHECK(peak_memory_bytes>=0),
 environment_digest sha256_hex NOT NULL, created_at timestamptz NOT NULL
);
CREATE TABLE hash_benchmark_results (
 run_id nonnil_uuid NOT NULL REFERENCES hash_benchmark_runs ON DELETE RESTRICT,
 file_object_id nonnil_uuid NOT NULL REFERENCES file_objects ON DELETE RESTRICT, size_bytes safe_size NOT NULL,
 digest sha256_hex NOT NULL, elapsed_ms double precision NOT NULL CHECK(elapsed_ms>=0), PRIMARY KEY(run_id,file_object_id)
);
CREATE TABLE commit_requests (
 id nonnil_uuid PRIMARY KEY, dataset_id nonnil_uuid NOT NULL, workspace_id nonnil_uuid NOT NULL,
 target_ref_id nonnil_uuid NOT NULL,
 requested_by_user_id nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 idempotency_key text NOT NULL, request_digest sha256_hex NOT NULL,
 request_digest_version smallint NOT NULL DEFAULT 2 CHECK(request_digest_version=2),
 workspace_lock_version bigint NOT NULL CHECK(workspace_lock_version>=0),
 expected_ref_target nonnil_uuid, expected_ref_lock_version bigint NOT NULL CHECK(expected_ref_lock_version>=0),
 staging_digest sha256_hex NOT NULL, candidate_commit_uuid nonnil_uuid NOT NULL UNIQUE, authored_at timestamptz NOT NULL,
 prepared_payload_object_id nonnil_uuid REFERENCES file_objects ON DELETE RESTRICT, commit_id nonnil_uuid UNIQUE,
 status text NOT NULL CHECK(status IN ('PENDING','PREPARING','READY','COMMITTED','FAILED')), error_code text,
 created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
 UNIQUE(dataset_id,requested_by_user_id,idempotency_key),
 FOREIGN KEY(dataset_id,workspace_id,target_ref_id) REFERENCES workspaces(dataset_id,id,target_ref_id) ON DELETE RESTRICT,
 FOREIGN KEY(dataset_id,commit_id) REFERENCES dataset_commits(dataset_id,id) MATCH SIMPLE ON DELETE RESTRICT,
 FOREIGN KEY(dataset_id,expected_ref_target) REFERENCES dataset_commits(dataset_id,id) MATCH SIMPLE ON DELETE RESTRICT,
 CHECK((status='COMMITTED')=(commit_id IS NOT NULL)), CHECK(commit_id=candidate_commit_uuid)
);
CREATE UNIQUE INDEX commit_requests_one_active ON commit_requests(workspace_id) WHERE status IN ('PENDING','PREPARING','READY');

CREATE TABLE idempotency_records (
 id nonnil_uuid PRIMARY KEY,
 actor_user_id nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 method text NOT NULL CHECK(method IN ('POST','PATCH','DELETE')),
 route_key text NOT NULL CHECK(route_key ~ '[^[:space:]]'),
 idempotency_key text NOT NULL CHECK(idempotency_key ~ '[^[:space:]]'),
 request_digest sha256_hex NOT NULL,
 status_code integer NOT NULL CHECK(status_code BETWEEN 200 AND 599),
 response_json jsonb NOT NULL,
 resource_id nonnil_uuid,
 created_at timestamptz NOT NULL,
 UNIQUE(actor_user_id,method,route_key,idempotency_key)
);
CREATE TABLE export_jobs (
 id nonnil_uuid PRIMARY KEY, dataset_id nonnil_uuid NOT NULL, commit_id nonnil_uuid NOT NULL,
 manifest_digest sha256_hex NOT NULL,
 requested_by_user_id nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 idempotency_key text NOT NULL CHECK(idempotency_key ~ '[^[:space:]]'),
 request_digest sha256_hex NOT NULL,
 object_ids_json jsonb NOT NULL CHECK(jsonb_typeof(object_ids_json)='array'),
 subset_manifest_digest sha256_hex NOT NULL,
 status text NOT NULL CHECK(status IN ('PENDING','RUNNING','COMPLETED','FAILED')),
 artifact_file_object_id nonnil_uuid REFERENCES file_objects ON DELETE RESTRICT,
 error_code text, workflow_id text,
 created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
 UNIQUE(dataset_id,requested_by_user_id,idempotency_key),
 FOREIGN KEY(dataset_id,commit_id) REFERENCES dataset_commits(dataset_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(commit_id,manifest_digest) REFERENCES manifests(commit_id,manifest_digest) ON DELETE RESTRICT,
 CHECK((status='COMPLETED')=(artifact_file_object_id IS NOT NULL)),
 CHECK((status='FAILED')=(error_code IS NOT NULL))
);
CREATE TABLE evidence_build_jobs (
 id nonnil_uuid PRIMARY KEY, dataset_id nonnil_uuid NOT NULL, commit_id nonnil_uuid NOT NULL,
 expected_manifest_digest sha256_hex NOT NULL,
 requested_by_user_id nonnil_uuid NOT NULL REFERENCES users ON DELETE RESTRICT,
 status text NOT NULL CHECK(status IN ('PENDING','RUNNING','COMPLETED','FAILED')),
 evidence_bundle_object_id nonnil_uuid REFERENCES file_objects ON DELETE RESTRICT,
 evidence_bundle_digest sha256_hex,
 evidence_verification_id nonnil_uuid REFERENCES verification_records ON DELETE RESTRICT,
 error_code text, workflow_id text,
 created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,
 FOREIGN KEY(dataset_id,commit_id) REFERENCES dataset_commits(dataset_id,id) ON DELETE RESTRICT,
 FOREIGN KEY(commit_id,expected_manifest_digest) REFERENCES manifests(commit_id,manifest_digest) ON DELETE RESTRICT,
 FOREIGN KEY(evidence_bundle_object_id,evidence_bundle_digest)
  REFERENCES file_objects(id,sha256) MATCH SIMPLE ON DELETE RESTRICT,
 CHECK((evidence_bundle_object_id IS NULL)=(evidence_bundle_digest IS NULL)),
 CHECK((status='COMPLETED')=(evidence_bundle_object_id IS NOT NULL)),
 CHECK((status='FAILED')=(error_code IS NOT NULL))
);

-- 以下为跨表约束、不可变规则和登记门禁。
CREATE FUNCTION immutable_row() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
BEGIN RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='IMMUTABLE_RECORD:'||TG_TABLE_NAME; END $$;
CREATE TRIGGER freeze_commit BEFORE UPDATE OR DELETE ON dataset_commits FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE TRIGGER freeze_manifest BEFORE UPDATE OR DELETE ON manifests FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE TRIGGER freeze_changeset BEFORE UPDATE OR DELETE ON changesets FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE TRIGGER freeze_commit_item BEFORE UPDATE OR DELETE ON commit_items FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE TRIGGER freeze_manifest_entry BEFORE UPDATE OR DELETE ON manifest_entries FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE TRIGGER freeze_changeset_item BEFORE UPDATE OR DELETE ON changeset_items FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE TRIGGER freeze_input BEFORE UPDATE OR DELETE ON experiment_inputs FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE TRIGGER freeze_audit BEFORE UPDATE OR DELETE ON audit_events FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE TRIGGER freeze_storage BEFORE UPDATE OR DELETE ON storage_objects FOR EACH ROW EXECUTE FUNCTION immutable_row();
CREATE TRIGGER freeze_idempotency BEFORE UPDATE OR DELETE ON idempotency_records FOR EACH ROW EXECUTE FUNCTION immutable_row();

CREATE FUNCTION freeze_file_identity() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
BEGIN
 IF TG_OP='DELETE' OR (to_jsonb(OLD)-'content_status') IS DISTINCT FROM (to_jsonb(NEW)-'content_status') THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='FILE_IDENTITY_FROZEN';
 END IF;
 IF OLD.content_status='PURGED' AND NEW.content_status IS DISTINCT FROM 'PURGED' THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='FILE_PURGED_TERMINAL';
 END IF;
 IF NEW.content_status='PURGED' AND OLD.content_status IS DISTINCT FROM 'PURGED' THEN
  IF EXISTS(SELECT 1 FROM commit_items WHERE file_object_id=OLD.id)
   OR EXISTS(SELECT 1 FROM manifest_entries WHERE file_object_id=OLD.id)
   OR EXISTS(SELECT 1 FROM changesets WHERE changeset_object_id=OLD.id)
   OR EXISTS(SELECT 1 FROM dataset_commits WHERE manifest_object_id=OLD.id)
   OR EXISTS(SELECT 1 FROM verification_records WHERE evidence_bundle_object_id=OLD.id OR report_object_id=OLD.id)
   OR EXISTS(SELECT 1 FROM experiment_inputs WHERE evidence_bundle_object_id=OLD.id)
   OR EXISTS(SELECT 1 FROM experiment_artifacts WHERE file_object_id=OLD.id)
   OR EXISTS(SELECT 1 FROM commit_requests WHERE prepared_payload_object_id=OLD.id AND status IN ('PENDING','PREPARING','READY'))
   OR EXISTS(SELECT 1 FROM export_jobs WHERE artifact_file_object_id=OLD.id AND status IN ('PENDING','RUNNING'))
   OR EXISTS(SELECT 1 FROM evidence_build_jobs WHERE evidence_bundle_object_id=OLD.id AND status IN ('PENDING','RUNNING'))
   OR EXISTS(SELECT 1 FROM derived_indexes WHERE payload_object_id=OLD.id AND status IN ('BUILDING','READY')) THEN
   RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='FILE_IN_USE_CANNOT_PURGE';
  END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER freeze_file BEFORE UPDATE OR DELETE ON file_objects FOR EACH ROW EXECUTE FUNCTION freeze_file_identity();

CREATE FUNCTION mark_creation_xact() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
BEGIN NEW.created_in_xact:=pg_current_xact_id(); RETURN NEW; END $$;
CREATE TRIGGER mark_creation BEFORE INSERT ON changesets FOR EACH ROW EXECUTE FUNCTION mark_creation_xact();
CREATE TRIGGER mark_creation BEFORE INSERT ON dataset_commits FOR EACH ROW EXECUTE FUNCTION mark_creation_xact();
CREATE TRIGGER mark_creation BEFORE INSERT ON manifests FOR EACH ROW EXECUTE FUNCTION mark_creation_xact();

CREATE FUNCTION ensure_new_parent() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
DECLARE parent_xact xid8;
BEGIN
 SELECT created_in_xact INTO parent_xact FROM dataset_commits WHERE id=NEW.commit_id;
 IF parent_xact IS DISTINCT FROM pg_current_xact_id() THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='SNAPSHOT_ALREADY_FROZEN';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER new_manifest BEFORE INSERT ON manifests FOR EACH ROW EXECUTE FUNCTION ensure_new_parent();

CREATE FUNCTION ensure_new_changeset_parent() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
BEGIN
 IF EXISTS (
  SELECT 1
  FROM (SELECT DISTINCT changeset_id FROM new_rows) nr
  LEFT JOIN changesets p ON p.id=nr.changeset_id
  WHERE p.created_in_xact IS DISTINCT FROM pg_current_xact_id()
 ) THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='SNAPSHOT_ALREADY_FROZEN';
 END IF;
 IF EXISTS (
  SELECT 1
  FROM (SELECT DISTINCT after_file_object_id FROM new_rows WHERE after_file_object_id IS NOT NULL) nr
  JOIN file_objects f ON f.id=nr.after_file_object_id
  WHERE f.content_status<>'READY'
 ) THEN
  RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='FILE_NOT_READY_FOR_COMMIT';
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER new_changeset_item AFTER INSERT ON changeset_items
 REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION ensure_new_changeset_parent();

CREATE FUNCTION ensure_new_commit_parent() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
BEGIN
 IF EXISTS (
  SELECT 1
  FROM (SELECT DISTINCT commit_id FROM new_rows) nr
  LEFT JOIN dataset_commits p ON p.id=nr.commit_id
  WHERE p.created_in_xact IS DISTINCT FROM pg_current_xact_id()
 ) THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='SNAPSHOT_ALREADY_FROZEN';
 END IF;
 IF EXISTS (
  SELECT 1
  FROM (SELECT DISTINCT file_object_id FROM new_rows) nr
  JOIN file_objects f ON f.id=nr.file_object_id
  WHERE f.content_status<>'READY'
 ) THEN
  RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='FILE_NOT_READY_FOR_COMMIT';
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER new_commit_item AFTER INSERT ON commit_items
 REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION ensure_new_commit_parent();

CREATE FUNCTION ensure_new_manifest_parent() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
BEGIN
 IF EXISTS (
  SELECT 1
  FROM (SELECT DISTINCT manifest_id FROM new_rows) nr
  LEFT JOIN manifests p ON p.id=nr.manifest_id
  WHERE p.created_in_xact IS DISTINCT FROM pg_current_xact_id()
 ) THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='SNAPSHOT_ALREADY_FROZEN';
 END IF;
 IF EXISTS (
  SELECT 1
  FROM (SELECT DISTINCT file_object_id FROM new_rows) nr
  JOIN file_objects f ON f.id=nr.file_object_id
  WHERE f.content_status<>'READY'
 ) THEN
  RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='FILE_NOT_READY_FOR_COMMIT';
 END IF;
 RETURN NULL;
END $$;
CREATE TRIGGER new_manifest_entry AFTER INSERT ON manifest_entries
 REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT EXECUTE FUNCTION ensure_new_manifest_parent();

CREATE FUNCTION check_manifest_binding() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
DECLARE c dataset_commits; s changesets;
BEGIN
 SELECT * INTO STRICT c FROM dataset_commits WHERE id=NEW.commit_id;
 SELECT * INTO STRICT s FROM changesets WHERE id=c.changeset_id;
 IF NEW.dataset_id IS DISTINCT FROM c.dataset_id OR NEW.parent_commit_id IS DISTINCT FROM c.parent_commit_id
 OR NEW.manifest_digest IS DISTINCT FROM c.manifest_digest OR NEW.changeset_digest IS DISTINCT FROM s.changeset_digest
 OR s.parent_commit_id IS DISTINCT FROM c.parent_commit_id OR s.author_id IS DISTINCT FROM c.created_by
 OR NEW.parent_manifest_digest IS DISTINCT FROM s.parent_manifest_digest THEN
  RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='MANIFEST_COMMIT_BINDING_MISMATCH';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER manifest_binding BEFORE INSERT ON manifests FOR EACH ROW EXECUTE FUNCTION check_manifest_binding();

CREATE FUNCTION check_commit_at_end() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
DECLARE m manifests; s changesets; r commit_requests; refrow dataset_refs; n bigint;
BEGIN
 SELECT * INTO m FROM manifests WHERE commit_id=NEW.id;
 SELECT * INTO s FROM changesets WHERE id=NEW.changeset_id;
 SELECT count(*) INTO n FROM commit_items WHERE commit_id=NEW.id;
 IF m.id IS NULL OR m.entry_count<>n OR n<>(SELECT count(*) FROM manifest_entries WHERE manifest_id=m.id)
 OR s.item_count<>(SELECT count(*) FROM changeset_items WHERE changeset_id=s.id) THEN
  RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='SNAPSHOT_COUNT_MISMATCH';
 END IF;
 IF EXISTS (
  SELECT 1 FROM (SELECT * FROM commit_items WHERE commit_id=NEW.id) ci
  FULL JOIN (SELECT * FROM manifest_entries WHERE manifest_id=m.id) me ON ci.object_id=me.object_id
  WHERE ci.commit_id IS DISTINCT FROM NEW.id OR me.manifest_id IS DISTINCT FROM m.id
   OR ROW(ci.case_id,lower(ci.role),ci.format,ci.relative_path,ci.file_object_id)
      IS DISTINCT FROM ROW(me.case_id,me.role,me.format,me.relative_path,me.file_object_id)
 ) THEN
  RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='MEMBER_COPY_MISMATCH';
 END IF;
 SELECT * INTO r FROM commit_requests WHERE commit_id=NEW.id AND status='COMMITTED';
 SELECT * INTO refrow FROM dataset_refs WHERE id=r.target_ref_id;
 IF r.id IS NULL OR r.requested_by_user_id<>NEW.created_by OR r.workspace_id<>s.workspace_id
 OR r.target_ref_id IS NULL OR r.authored_at<>s.authored_at OR r.expected_ref_target IS DISTINCT FROM NEW.parent_commit_id
 OR refrow.target_commit_id IS DISTINCT FROM NEW.id OR refrow.lock_version<>r.expected_ref_lock_version+1
 OR NOT EXISTS(SELECT 1 FROM audit_events WHERE request_id=r.id AND action='REF_ADVANCED' AND resource_id=NEW.id) THEN
  RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='COMMIT_TRANSACTION_INCOMPLETE';
 END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER commit_complete AFTER INSERT ON dataset_commits DEFERRABLE INITIALLY DEFERRED
 FOR EACH ROW EXECUTE FUNCTION check_commit_at_end();

CREATE FUNCTION check_ref_move() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
DECLARE p nonnil_uuid; source_ref dataset_refs;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='REF_DELETE_FORBIDDEN'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.kind='MAIN' THEN
   IF NEW.state<>'ACTIVE' OR NEW.target_commit_id IS NOT NULL OR NEW.lock_version<>0
   OR EXISTS(SELECT 1 FROM dataset_commits WHERE dataset_id=NEW.dataset_id) THEN
    RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='MAIN_INITIAL_STATE'; END IF;
  ELSE
   IF NEW.state<>'ACTIVE' OR NEW.target_commit_id IS NULL OR NEW.lock_version<>0 OR NEW.fork_commit_id<>NEW.target_commit_id THEN
    RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='BRANCH_INITIAL_STATE'; END IF;
   SELECT * INTO source_ref FROM dataset_refs WHERE dataset_id=NEW.dataset_id AND id=NEW.origin_ref_id FOR SHARE;
   IF NOT FOUND OR source_ref.target_commit_id IS NULL
   OR source_ref.target_commit_id IS DISTINCT FROM NEW.origin_head_commit_id
   OR source_ref.lock_version IS DISTINCT FROM NEW.origin_ref_lock_version THEN
    RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='BRANCH_SOURCE_MISMATCH'; END IF;
   IF NOT EXISTS (
    WITH RECURSIVE ancestors(id,parent_commit_id,manifest_digest) AS (
     SELECT id,parent_commit_id,manifest_digest FROM dataset_commits
     WHERE dataset_id=NEW.dataset_id AND id=source_ref.target_commit_id
     UNION
     SELECT c.id,c.parent_commit_id,c.manifest_digest FROM dataset_commits c
     JOIN ancestors a ON c.id=a.parent_commit_id WHERE c.dataset_id=NEW.dataset_id
    )
    SELECT 1 FROM ancestors WHERE id=NEW.fork_commit_id AND manifest_digest=NEW.fork_manifest_digest
   ) THEN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='BRANCH_FORK_MISMATCH'; END IF;
  END IF;
 ELSE
  IF NEW.id<>OLD.id OR NEW.dataset_id<>OLD.dataset_id OR NEW.name<>OLD.name OR NEW.kind<>OLD.kind
  OR NEW.fork_commit_id IS DISTINCT FROM OLD.fork_commit_id OR NEW.fork_manifest_digest IS DISTINCT FROM OLD.fork_manifest_digest
  OR NEW.origin_ref_id IS DISTINCT FROM OLD.origin_ref_id OR NEW.origin_head_commit_id IS DISTINCT FROM OLD.origin_head_commit_id
  OR NEW.origin_ref_lock_version IS DISTINCT FROM OLD.origin_ref_lock_version OR NEW.created_by<>OLD.created_by
  OR NEW.created_at<>OLD.created_at THEN
   RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='REF_IDENTITY_FROZEN'; END IF;
  IF OLD.state='ACTIVE' AND NEW.state='ARCHIVED' THEN
   IF OLD.kind<>'WORK' OR NEW.target_commit_id IS DISTINCT FROM OLD.target_commit_id OR NEW.lock_version<>OLD.lock_version+1
   OR NEW.archived_by IS NULL OR NEW.archived_at IS NULL THEN
    RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='INVALID_REF_ARCHIVE'; END IF;
  ELSIF OLD.state='ACTIVE' AND NEW.state='ACTIVE' THEN
   IF NEW.target_commit_id IS NULL OR NEW.target_commit_id IS NOT DISTINCT FROM OLD.target_commit_id
   OR NEW.lock_version<>OLD.lock_version+1 THEN
    RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='INVALID_REF_ADVANCE'; END IF;
   SELECT parent_commit_id INTO p FROM dataset_commits
   WHERE dataset_id=NEW.dataset_id AND id=NEW.target_commit_id AND created_in_xact=pg_current_xact_id();
   IF NOT FOUND OR p IS DISTINCT FROM OLD.target_commit_id THEN
    RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='NON_LINEAR_REF'; END IF;
  ELSE
   RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='REF_STATE_FROZEN';
  END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER ref_move BEFORE INSERT OR UPDATE OR DELETE ON dataset_refs FOR EACH ROW EXECUTE FUNCTION check_ref_move();

CREATE FUNCTION freeze_workspace_ref() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
BEGIN
 IF NEW.dataset_id IS DISTINCT FROM OLD.dataset_id OR NEW.target_ref_id IS DISTINCT FROM OLD.target_ref_id THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='WORKSPACE_REF_FROZEN';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER workspace_ref_frozen BEFORE UPDATE ON workspaces FOR EACH ROW EXECUTE FUNCTION freeze_workspace_ref();

CREATE FUNCTION freeze_commit_request() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
BEGIN
 IF TG_OP='DELETE' OR OLD.status IN ('COMMITTED','FAILED') OR
  (to_jsonb(NEW)-ARRAY['prepared_payload_object_id','commit_id','status','error_code','updated_at']) IS DISTINCT FROM
  (to_jsonb(OLD)-ARRAY['prepared_payload_object_id','commit_id','status','error_code','updated_at']) THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='COMMIT_REQUEST_FROZEN';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER commit_request_frozen BEFORE UPDATE OR DELETE ON commit_requests FOR EACH ROW EXECUTE FUNCTION freeze_commit_request();

CREATE FUNCTION protect_branch_request() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='BRANCH_REQUEST_DELETE'; END IF;
 IF TG_OP='UPDATE' THEN
  IF OLD.status<>'PENDING' OR
   (to_jsonb(NEW)-ARRAY['status','result_ref_id','error_code','updated_at'])
   IS DISTINCT FROM (to_jsonb(OLD)-ARRAY['status','result_ref_id','error_code','updated_at']) THEN
   RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='BRANCH_REQUEST_FROZEN'; END IF;
 END IF;
 IF (NEW.status='FAILED') IS DISTINCT FROM (NEW.error_code IS NOT NULL) THEN
  RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='BRANCH_REQUEST_ERROR'; END IF;
 IF NEW.status='COMMITTED' AND NOT EXISTS (
  SELECT 1 FROM dataset_refs r WHERE r.id=NEW.result_ref_id AND r.dataset_id=NEW.dataset_id
   AND r.kind='WORK' AND r.origin_ref_id=NEW.source_ref_id AND r.fork_commit_id=NEW.base_commit_id
   AND r.created_by=NEW.requested_by_user_id AND r.name=NEW.branch_name AND r.purpose=NEW.purpose
 ) THEN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='BRANCH_RESULT_MISMATCH'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER branch_request_guard BEFORE INSERT OR UPDATE OR DELETE ON branch_requests
 FOR EACH ROW EXECUTE FUNCTION protect_branch_request();

CREATE FUNCTION protect_export_job() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='EXPORT_JOB_DELETE_FORBIDDEN'; END IF;
 IF OLD.status IN ('COMPLETED','FAILED') THEN RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='EXPORT_JOB_FROZEN'; END IF;
 IF (to_jsonb(NEW)-ARRAY['status','artifact_file_object_id','error_code','workflow_id','updated_at']) IS DISTINCT FROM
    (to_jsonb(OLD)-ARRAY['status','artifact_file_object_id','error_code','workflow_id','updated_at']) THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='EXPORT_JOB_IDENTITY_FROZEN'; END IF;
 IF OLD.workflow_id IS NOT NULL AND NEW.workflow_id IS DISTINCT FROM OLD.workflow_id THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='EXPORT_JOB_WORKFLOW_FROZEN'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER export_job_guard BEFORE UPDATE OR DELETE ON export_jobs
 FOR EACH ROW EXECUTE FUNCTION protect_export_job();

CREATE FUNCTION protect_evidence_build_job() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='EVIDENCE_JOB_DELETE_FORBIDDEN'; END IF;
 IF OLD.status IN ('COMPLETED','FAILED') THEN RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='EVIDENCE_JOB_FROZEN'; END IF;
 IF (to_jsonb(NEW)-ARRAY['status','evidence_bundle_object_id','evidence_bundle_digest','evidence_verification_id','error_code','workflow_id','updated_at']) IS DISTINCT FROM
    (to_jsonb(OLD)-ARRAY['status','evidence_bundle_object_id','evidence_bundle_digest','evidence_verification_id','error_code','workflow_id','updated_at']) THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='EVIDENCE_JOB_IDENTITY_FROZEN'; END IF;
 IF OLD.workflow_id IS NOT NULL AND NEW.workflow_id IS DISTINCT FROM OLD.workflow_id THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='EVIDENCE_JOB_WORKFLOW_FROZEN'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER evidence_build_job_guard BEFORE UPDATE OR DELETE ON evidence_build_jobs
 FOR EACH ROW EXECUTE FUNCTION protect_evidence_build_job();

CREATE FUNCTION freeze_completed_verification() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
BEGIN
 IF OLD.completed_at IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='VERIFICATION_FROZEN'; END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 IF NEW.id<>OLD.id OR NEW.commit_id<>OLD.commit_id OR NEW.started_at<>OLD.started_at
 OR NEW.manifest_digest_expected<>OLD.manifest_digest_expected OR NEW.merkle_root_expected<>OLD.merkle_root_expected
 OR NEW.verification_scope<>OLD.verification_scope OR NEW.trust_basis<>OLD.trust_basis
 OR NEW.commitment_digest_expected IS DISTINCT FROM OLD.commitment_digest_expected
 OR NEW.evidence_bundle_digest_expected IS DISTINCT FROM OLD.evidence_bundle_digest_expected THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='VERIFICATION_REQUEST_FROZEN'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER verification_frozen BEFORE UPDATE OR DELETE ON verification_records FOR EACH ROW EXECUTE FUNCTION freeze_completed_verification();

CREATE FUNCTION lock_verification_parent() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
DECLARE old_id uuid; new_id uuid; v record;
BEGIN
 IF TG_OP<>'INSERT' THEN old_id:=OLD.verification_id; END IF;
 IF TG_OP<>'DELETE' THEN new_id:=NEW.verification_id; END IF;
 FOR v IN SELECT id,completed_at FROM verification_records WHERE id=old_id OR id=new_id ORDER BY id FOR UPDATE LOOP
  IF v.completed_at IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='VERIFICATION_ITEMS_FROZEN'; END IF;
 END LOOP;
 IF TG_OP='DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
END $$;
CREATE TRIGGER verification_items_frozen BEFORE INSERT OR UPDATE OR DELETE ON verification_items FOR EACH ROW EXECUTE FUNCTION lock_verification_parent();

CREATE FUNCTION check_experiment_registration() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
DECLARE v verification_records; c dataset_commits; s changesets;
BEGIN
 SELECT * INTO STRICT v FROM verification_records WHERE id=NEW.evidence_verification_id FOR SHARE;
 SELECT * INTO STRICT c FROM dataset_commits WHERE id=NEW.dataset_commit_id;
 SELECT * INTO STRICT s FROM changesets WHERE id=c.changeset_id;
 IF v.status IS DISTINCT FROM 'PASS' OR v.changeset_replay_status IS DISTINCT FROM 'PASS'
 OR v.verification_scope NOT IN ('EVIDENCE_REPLAY','FULL') OR v.evidence_availability IS DISTINCT FROM 'AVAILABLE'
 OR v.completed_at IS NULL OR v.report_object_id IS NULL
 OR v.commit_id IS DISTINCT FROM NEW.dataset_commit_id
 OR v.manifest_digest_expected IS DISTINCT FROM NEW.dataset_manifest_digest OR v.manifest_digest_actual IS DISTINCT FROM NEW.dataset_manifest_digest
 OR v.changeset_digest_expected IS DISTINCT FROM NEW.changeset_digest OR v.changeset_digest_actual IS DISTINCT FROM NEW.changeset_digest
 OR v.merkle_root_expected IS DISTINCT FROM NEW.dataset_merkle_root OR v.merkle_root_actual IS DISTINCT FROM NEW.dataset_merkle_root
 OR v.evidence_bundle_object_id IS DISTINCT FROM NEW.evidence_bundle_object_id
 OR v.evidence_bundle_digest_expected IS DISTINCT FROM NEW.evidence_bundle_digest OR v.evidence_bundle_digest_actual IS DISTINCT FROM NEW.evidence_bundle_digest
 OR c.dataset_id IS DISTINCT FROM NEW.dataset_id OR c.changeset_id IS DISTINCT FROM NEW.changeset_id
 OR c.manifest_digest IS DISTINCT FROM NEW.dataset_manifest_digest OR c.merkle_root IS DISTINCT FROM NEW.dataset_merkle_root
 OR s.changeset_digest IS DISTINCT FROM NEW.changeset_digest THEN
  RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='REGISTRATION_EVIDENCE_INVALID'; END IF;
 IF NEW.release_commitment_digest IS NULL THEN
  IF v.trust_basis<>'LOCAL_SNAPSHOT' OR v.commitment_digest_expected IS NOT NULL OR v.commitment_digest_actual IS NOT NULL THEN
   RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='REGISTRATION_TRUST_MISMATCH'; END IF;
 ELSE
  IF v.trust_basis<>'CHAIN_ANCHOR' OR v.commitment_digest_expected IS DISTINCT FROM NEW.release_commitment_digest
  OR v.commitment_digest_actual IS DISTINCT FROM NEW.release_commitment_digest
  OR NOT EXISTS(SELECT 1 FROM release_records WHERE commit_id=NEW.dataset_commit_id AND status='RELEASED' AND commitment_digest=NEW.release_commitment_digest) THEN
   RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='REGISTRATION_TRUST_MISMATCH'; END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER experiment_registration BEFORE INSERT ON experiment_inputs FOR EACH ROW EXECUTE FUNCTION check_experiment_registration();

CREATE FUNCTION protect_release() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
DECLARE mutable_keys text[];
BEGIN
 IF TG_OP='DELETE' OR OLD.status IN ('ABANDONED','FAILED','RELEASED','CONFIRMED','RECONCILE_FAILED') THEN
  IF TG_OP='UPDATE' AND NEW.status='RECONCILE_FAILED' THEN
   IF TG_TABLE_NAME='chain_anchors' THEN
    IF OLD.status='CONFIRMED' AND (to_jsonb(OLD)-'status')=(to_jsonb(NEW)-'status') THEN
     RETURN NEW;
    END IF;
   ELSIF TG_TABLE_NAME='release_records' THEN
    IF OLD.status='RELEASED'
       AND (to_jsonb(OLD)-'status')=(to_jsonb(NEW)-'status')
       AND EXISTS(SELECT 1 FROM chain_anchors WHERE id=OLD.chain_anchor_id AND status='RECONCILE_FAILED') THEN
     RETURN NEW;
    END IF;
   ELSIF TG_TABLE_NAME='release_requests' THEN
    IF OLD.status='CONFIRMED'
       AND (to_jsonb(OLD)-ARRAY['status','error_code','updated_at'])=(to_jsonb(NEW)-ARRAY['status','error_code','updated_at'])
       AND EXISTS(SELECT 1 FROM release_records r JOIN chain_anchors a ON a.id=r.chain_anchor_id
                  WHERE r.release_request_id=OLD.id AND a.status='RECONCILE_FAILED') THEN
     RETURN NEW;
    END IF;
   END IF;
  END IF;
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='RELEASE_TERMINAL_FROZEN';
 END IF;
 mutable_keys:=ARRAY['status','abandoned_at','abandoned_by_user_id','abandon_reason','abandon_evidence_json'];
 IF TG_TABLE_NAME='release_records' THEN
  mutable_keys:=mutable_keys||ARRAY['chain_anchor_id','commitment_digest','released_at'];
  IF (OLD.commitment_digest IS NOT NULL AND NEW.commitment_digest IS DISTINCT FROM OLD.commitment_digest)
   OR (OLD.chain_anchor_id IS NOT NULL AND NEW.chain_anchor_id IS DISTINCT FROM OLD.chain_anchor_id)
   OR (OLD.released_at IS NOT NULL AND NEW.released_at IS DISTINCT FROM OLD.released_at) THEN
   RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='COMMITMENT_FROZEN'; END IF;
  IF NEW.status='RECONCILE_FAILED' AND NOT EXISTS(
   SELECT 1 FROM chain_anchors WHERE id=NEW.chain_anchor_id AND status='RECONCILE_FAILED') THEN
   RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='RECONCILE_ANCHOR_REQUIRED'; END IF;
 ELSIF TG_TABLE_NAME='release_requests' THEN
  mutable_keys:=mutable_keys||ARRAY['error_code','updated_at'];
  IF NEW.status='RECONCILE_FAILED' AND NOT EXISTS(
   SELECT 1 FROM release_records r JOIN chain_anchors a ON a.id=r.chain_anchor_id
   WHERE r.release_request_id=NEW.id AND a.status='RECONCILE_FAILED') THEN
   RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='RECONCILE_ANCHOR_REQUIRED'; END IF;
 ELSE
  mutable_keys:=mutable_keys||ARRAY['anchored_at'];
  IF OLD.anchored_at IS NOT NULL AND NEW.anchored_at IS DISTINCT FROM OLD.anchored_at THEN
   RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='ANCHOR_CONFIRMATION_FROZEN'; END IF;
  IF OLD.status<>NEW.status AND NOT (
   (OLD.status='PENDING' AND NEW.status IN ('SUBMITTED','CONFIRMED','RECONCILE_FAILED','ABANDONED')) OR
   (OLD.status='SUBMITTED' AND NEW.status IN ('CONFIRMED','RECONCILE_FAILED','ABANDONED'))) THEN
   RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='INVALID_ANCHOR_TRANSITION'; END IF;
 END IF;
 IF (to_jsonb(NEW)-mutable_keys) IS DISTINCT FROM (to_jsonb(OLD)-mutable_keys) THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='RELEASE_IDENTITY_FROZEN'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER release_request_frozen BEFORE UPDATE OR DELETE ON release_requests FOR EACH ROW EXECUTE FUNCTION protect_release();
CREATE TRIGGER release_record_frozen BEFORE UPDATE OR DELETE ON release_records FOR EACH ROW EXECUTE FUNCTION protect_release();
CREATE TRIGGER chain_anchor_frozen BEFORE UPDATE OR DELETE ON chain_anchors FOR EACH ROW EXECUTE FUNCTION protect_release();

CREATE FUNCTION protect_chain_transaction() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
DECLARE anchor_status text;
BEGIN
 IF TG_OP='DELETE' THEN RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='CHAIN_ATTEMPT_DELETE_FORBIDDEN'; END IF;
 IF TG_OP='UPDATE' AND
  (to_jsonb(NEW)-ARRAY['tx_hash','receipt_status','block_number','block_hash','submitted_at','confirmed_at','error_message']) IS DISTINCT FROM
  (to_jsonb(OLD)-ARRAY['tx_hash','receipt_status','block_number','block_hash','submitted_at','confirmed_at','error_message']) THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='CHAIN_ATTEMPT_IDENTITY_FROZEN'; END IF;
 SELECT status INTO STRICT anchor_status FROM chain_anchors WHERE id=NEW.chain_anchor_id FOR UPDATE;
 IF anchor_status='ABANDONED' OR (TG_OP='INSERT' AND anchor_status NOT IN ('PENDING','SUBMITTED')) THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='CHAIN_ATTEMPT_PARENT_TERMINAL'; END IF;
 IF TG_OP='INSERT' THEN
  IF NEW.receipt_status<>'PREPARED' OR NEW.tx_hash IS NOT NULL OR NEW.submitted_at IS NOT NULL THEN
   RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='CHAIN_ATTEMPT_MUST_START_PREPARED'; END IF;
 ELSE
  IF OLD.tx_hash IS NOT NULL AND NEW.tx_hash IS DISTINCT FROM OLD.tx_hash THEN
   RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='SIGNED_TX_HASH_FROZEN'; END IF;
  IF OLD.submitted_at IS NOT NULL AND NEW.submitted_at IS DISTINCT FROM OLD.submitted_at THEN
   RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='SUBMITTED_AT_FROZEN'; END IF;
  IF OLD.receipt_status IN ('CONFIRMED','REVERTED') AND NEW IS DISTINCT FROM OLD THEN
   RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='CHAIN_RECEIPT_FROZEN'; END IF;
  IF NEW.receipt_status='PREPARED' AND OLD.receipt_status<>'PREPARED' THEN
   RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='CHAIN_ATTEMPT_CANNOT_UNSEND'; END IF;
 END IF;
 IF NEW.receipt_status<>'PREPARED' AND (NEW.tx_hash IS NULL OR NEW.submitted_at IS NULL) THEN
  RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='SIGNED_TX_SUBMISSION_REQUIRED'; END IF;
 IF NEW.receipt_status='PREPARED' AND NEW.submitted_at IS NOT NULL THEN
  RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='PREPARED_CANNOT_HAVE_SUBMITTED_AT'; END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER chain_transaction_guard BEFORE INSERT OR UPDATE OR DELETE ON chain_transactions
 FOR EACH ROW EXECUTE FUNCTION protect_chain_transaction();

CREATE FUNCTION check_release_end() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
DECLARE r release_records; q release_requests; a chain_anchors; c dataset_commits; m manifests;
BEGIN
 IF TG_TABLE_NAME='release_requests' THEN SELECT * INTO r FROM release_records WHERE release_request_id=NEW.id;
 ELSIF TG_TABLE_NAME='chain_anchors' THEN SELECT * INTO r FROM release_records WHERE chain_anchor_id=NEW.id;
 ELSE SELECT * INTO r FROM release_records WHERE id=NEW.id; END IF;
 IF r.id IS NULL THEN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='RELEASE_RECORD_REQUIRED'; END IF;
 SELECT * INTO STRICT q FROM release_requests WHERE id=r.release_request_id;
 SELECT * INTO a FROM chain_anchors WHERE id=r.chain_anchor_id;
 IF (r.status='FAILED') IS DISTINCT FROM (q.status='FAILED')
 OR (r.status='RELEASED') IS DISTINCT FROM (q.status='CONFIRMED')
 OR (r.status='ABANDONED') IS DISTINCT FROM (q.status='ABANDONED')
 OR (r.status='RECONCILE_FAILED') IS DISTINCT FROM (q.status='RECONCILE_FAILED') THEN
  RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='RELEASE_STATUS_MISMATCH'; END IF;
 IF a.id IS NOT NULL THEN
  SELECT * INTO STRICT c FROM dataset_commits WHERE id=r.commit_id;
  SELECT * INTO STRICT m FROM manifests WHERE commit_id=r.commit_id;
  IF a.parent_commit_id IS DISTINCT FROM c.parent_commit_id OR a.manifest_digest<>c.manifest_digest OR a.merkle_root<>c.merkle_root OR a.file_count<>m.entry_count THEN
   RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='ANCHOR_SNAPSHOT_MISMATCH'; END IF;
  IF a.network_id<>q.network_id OR a.contract_address<>q.contract_address THEN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='ANCHOR_NETWORK_MISMATCH'; END IF;
  IF r.status='RELEASED' AND a.status<>'CONFIRMED' THEN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='ANCHOR_NOT_CONFIRMED'; END IF;
  IF a.status='CONFIRMED' AND (r.status<>'RELEASED' OR q.status<>'CONFIRMED') THEN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='CONFIRMATION_NOT_ATOMIC'; END IF;
  IF (a.status='RECONCILE_FAILED') IS DISTINCT FROM (r.status='RECONCILE_FAILED') THEN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='RECONCILE_NOT_ATOMIC'; END IF;
  IF (r.status='ABANDONED') IS DISTINCT FROM (a.status='ABANDONED') THEN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='ABANDONMENT_NOT_ATOMIC'; END IF;
  IF a.status='ABANDONED' AND (
   ROW(a.abandoned_at,a.abandoned_by_user_id,a.abandon_reason,a.abandon_evidence_json) IS DISTINCT FROM
   ROW(r.abandoned_at,r.abandoned_by_user_id,r.abandon_reason,r.abandon_evidence_json) OR
   ROW(a.abandoned_at,a.abandoned_by_user_id,a.abandon_reason,a.abandon_evidence_json) IS DISTINCT FROM
   ROW(q.abandoned_at,q.abandoned_by_user_id,q.abandon_reason,q.abandon_evidence_json)) THEN
   RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='ABANDONMENT_EVIDENCE_MISMATCH'; END IF;
 END IF;
 IF r.status='ABANDONED' THEN
  IF ROW(r.abandoned_at,r.abandoned_by_user_id,r.abandon_reason,r.abandon_evidence_json) IS DISTINCT FROM
     ROW(q.abandoned_at,q.abandoned_by_user_id,q.abandon_reason,q.abandon_evidence_json)
  OR ROW(r.abandoned_at,r.abandoned_by_user_id,r.abandon_reason,r.abandon_evidence_json) IS DISTINCT FROM
     ROW(a.abandoned_at,a.abandoned_by_user_id,a.abandon_reason,a.abandon_evidence_json)
  OR r.abandon_evidence_json->>'proof_kind' IS DISTINCT FROM 'ALL_ATTEMPTS_NON_EXECUTABLE'
  OR r.abandon_evidence_json->>'operator_checked_chain' IS DISTINCT FROM 'true'
  OR r.abandon_evidence_json->>'signer_fenced' IS DISTINCT FROM 'true'
  OR NOT EXISTS(SELECT 1 FROM audit_events WHERE resource_id=a.id AND action='RELEASE_ABANDONED'
      AND actor_user_id=a.abandoned_by_user_id AND request_id=q.id)
  OR jsonb_typeof(r.abandon_evidence_json->'attempts') IS DISTINCT FROM 'array'
  OR EXISTS(SELECT 1 FROM chain_transactions t WHERE t.chain_anchor_id=a.id AND
     NOT EXISTS(SELECT 1 FROM jsonb_array_elements(r.abandon_evidence_json->'attempts') e
      WHERE e->>'transaction_id'=t.id::text AND
       (e->>'resolution' IN ('REVERTED_FINAL','NONCE_CONSUMED_FINAL') OR
        (e->>'resolution'='NEVER_SIGNED_FENCED' AND t.tx_hash IS NULL AND t.receipt_status='PREPARED'))))
  OR EXISTS(SELECT 1 FROM chain_transactions WHERE chain_anchor_id=a.id AND receipt_status='CONFIRMED') THEN
   RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='ABANDONMENT_PROOF_REQUIRED'; END IF;
 END IF;
 RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER release_request_complete AFTER INSERT OR UPDATE ON release_requests DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_release_end();
CREATE CONSTRAINT TRIGGER release_record_complete AFTER INSERT OR UPDATE ON release_records DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_release_end();
CREATE CONSTRAINT TRIGGER chain_anchor_complete AFTER INSERT OR UPDATE ON chain_anchors DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_release_end();

CREATE FUNCTION check_index() RETURNS trigger LANGUAGE plpgsql SET search_path=mvm,pg_catalog AS $$
DECLARE c dataset_commits;
BEGIN
 IF TG_OP='UPDATE' AND OLD.index_digest IS NOT NULL AND
 (to_jsonb(NEW)-'status') IS DISTINCT FROM (to_jsonb(OLD)-'status') THEN
  RAISE EXCEPTION USING ERRCODE='55000', MESSAGE='INDEX_PAYLOAD_FROZEN'; END IF;
 IF NEW.status='READY' THEN
  SELECT * INTO STRICT c FROM dataset_commits WHERE id=NEW.commit_id;
  IF NEW.index_type IN ('DIFF','STATS') THEN
   IF NEW.parent_index_digest IS NOT NULL OR NEW.build_mode<>'FULL_SNAPSHOT' THEN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='INDEX_MODE'; END IF;
  ELSIF NEW.index_type='MERKLE_TREE' THEN
   IF NEW.build_mode='FULL_SNAPSHOT' THEN
    IF NEW.parent_index_digest IS NOT NULL THEN RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='INDEX_MODE'; END IF;
   ELSE
    IF (c.parent_commit_id IS NULL)<>(NEW.parent_index_digest IS NULL) THEN
     RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='INDEX_PARENT_REQUIRED'; END IF;
    IF c.parent_commit_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM derived_indexes p
     WHERE p.index_digest=NEW.parent_index_digest AND p.commit_id=c.parent_commit_id AND p.dataset_id=NEW.dataset_id
     AND p.index_type='MERKLE_TREE' AND p.builder_version=NEW.builder_version AND p.status='READY') THEN
     RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='INDEX_PARENT_MISMATCH'; END IF;
   END IF;
  ELSE
   IF NEW.build_mode='FULL_SNAPSHOT' OR ((c.parent_commit_id IS NULL)<>(NEW.parent_index_digest IS NULL)) THEN
    RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='INDEX_PARENT_REQUIRED'; END IF;
   IF c.parent_commit_id IS NOT NULL AND NOT EXISTS(SELECT 1 FROM derived_indexes p
    WHERE p.index_digest=NEW.parent_index_digest AND p.commit_id=c.parent_commit_id AND p.dataset_id=NEW.dataset_id
    AND p.index_type=NEW.index_type AND p.builder_version=NEW.builder_version AND p.status='READY') THEN
    RAISE EXCEPTION USING ERRCODE='23514', MESSAGE='INDEX_PARENT_MISMATCH'; END IF;
  END IF;
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER index_binding BEFORE INSERT OR UPDATE ON derived_indexes FOR EACH ROW EXECUTE FUNCTION check_index();

-- 性能索引与非唯一业务查询索引
CREATE INDEX dataset_subjects_subject ON dataset_subjects(subject_id,dataset_id);
CREATE INDEX dataset_file_objects_file ON dataset_file_objects(file_object_id);
CREATE INDEX studies_uid_idx ON studies(study_instance_uid);
CREATE INDEX series_uid_idx ON series(series_instance_uid);
CREATE INDEX image_instances_sop_uid_idx ON image_instances(sop_instance_uid);
CREATE INDEX workspaces_dataset ON workspaces(dataset_id,owner_id);
CREATE INDEX workspace_changes_triage ON workspace_changes(workspace_id,source_layer,actor_kind);
CREATE INDEX commit_history ON dataset_commits(dataset_id,commit_number DESC);
CREATE INDEX object_history ON commit_items(object_id,commit_id);
CREATE INDEX commit_items_case_lookup ON commit_items(case_id,commit_id);
CREATE INDEX commit_items_file_lookup ON commit_items(file_object_id,commit_id);
CREATE INDEX experiment_inputs_commit_lookup ON experiment_inputs(dataset_id,dataset_commit_id);
CREATE INDEX verification_history ON verification_records(commit_id,started_at DESC,id);
CREATE INDEX outbox_dispatch ON outbox_events(available_at,id) WHERE status='PENDING';
CREATE INDEX transactions_anchor ON chain_transactions(chain_anchor_id,submitted_at);
CREATE INDEX transactions_anchor_prepared ON chain_transactions(chain_anchor_id,prepared_at);
CREATE INDEX experiments_owner ON experiments(owner_id,created_at DESC);
CREATE INDEX audit_resource ON audit_events(resource_type,resource_id,created_at DESC);
CREATE INDEX idempotency_records_created ON idempotency_records(created_at DESC);
CREATE INDEX export_jobs_dataset ON export_jobs(dataset_id,created_at DESC);
CREATE INDEX export_jobs_active ON export_jobs(status,created_at) WHERE status IN ('PENDING','RUNNING');
CREATE INDEX evidence_build_jobs_dataset ON evidence_build_jobs(dataset_id,commit_id,created_at DESC);
CREATE INDEX evidence_build_jobs_active ON evidence_build_jobs(status,created_at) WHERE status IN ('PENDING','RUNNING');
CREATE UNIQUE INDEX evidence_build_jobs_one_active ON evidence_build_jobs(commit_id,expected_manifest_digest) WHERE status IN ('PENDING','RUNNING');

-- 迁移所有者持有表；运行角色只是组角色，不含密码、不允许登录或提升权限。
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='mvm_runtime') THEN CREATE ROLE mvm_runtime NOLOGIN; END IF;
 IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='mvm_runtime' AND (rolsuper OR rolcreaterole OR rolbypassrls)) THEN
  RAISE EXCEPTION 'mvm_runtime 必须为普通运行组角色'; END IF;
END $$;
REVOKE ALL ON SCHEMA mvm FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA mvm FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA mvm FROM PUBLIC;
GRANT USAGE ON SCHEMA mvm TO mvm_runtime;
GRANT USAGE ON SEQUENCE dataset_commit_number_seq TO mvm_runtime;
GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA mvm TO mvm_runtime;
REVOKE UPDATE,DELETE ON audit_events FROM mvm_runtime;
REVOKE DELETE ON branch_requests, dataset_subjects, dataset_file_objects, idempotency_records, export_jobs, evidence_build_jobs FROM mvm_runtime;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA mvm FROM PUBLIC;
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA mvm TO mvm_runtime;
COMMIT;
