# ObjectState v1 到数据库的逐字段映射

规范唯一来源为 03 §12.1 和 reference/version_control.py。SQL 是持久化约束；JCS、元数据白名单、路径NFC和Changeset重放必须调用规范模块。JSONB不能保留原始键序/数字文本，**不允许以JSONB默认序列化计算或重建规范摘要**；Changeset/Manifest的原始JCS保存在不可变File Object。

| ObjectState九字段 | 成功快照落点 | 生成/读取规则 | 数据库与规范模块分工 |
|---|---|---|---|
| object_state_schema_version | 每个state JSONB内显式保存 `1.0`；commit_items副本读出时由固定解析版本补出 | 不能靠当前配置猜测历史版本；读取Changeset时先校验字段 | 规范模块拒绝未知/缺失字段与版本 |
| object_id | data_objects.id；commit_items.object_id；manifest_entries.object_id | 新身份UUIDv7；恢复/移动/内容替换复用旧身份 | PK/FK/新建UUIDv7 CHECK；历史协议仍允许非NIL UUID，不重写向量 |
| case_id | commit_items.case_id TEXT；manifest_entries.case_id TEXT | 按state原值保留，不能以subject_id实时关联替代 | NOT NULL与非空；不是subjects.id外键，避免把病例标签误转UUID |
| role | commit_items.role大写枚举；manifest_entries.role小写协议枚举；`data_objects.object_type` 同步包含 `OTHER` | 唯一映射 image→IMAGE、annotation→ANNOTATION、metadata→METADATA、other→OTHER；读回转小写 | 枚举与延迟快照副本核对；不能对format任意大小写转换 |
| format | commit_items.format / manifest_entries.format | 精确保持 `DICOM`、`NIfTI`、`JSON`、`CSV`、`PNG`、`OTHER` | domain枚举；NIfTI不是NIFTI（datasets.data_type另用NIFTI） |
| relative_path | commit_items.relative_path；manifest_entries.relative_path | 原值保留；仅规范模块接受的NFC相对路径可入库 | 每快照路径唯一；路径安全/NFC由规范模块负责 |
| size_bytes | file_objects.size_bytes；manifest_entries.size_bytes | commit_items.file_object_id连接不可变文件取得，不读当前磁盘大小补值 | safe_size 0..2^53−1；三列FK匹配文件身份、大小和SHA |
| sha256 | file_objects.sha256；manifest_entries.sha256 | 文件原始字节SHA-256；不等于metadata/leaf/manifest digest | SHA小写64位domain、全局内容唯一；数据集内可用性通过 `dataset_file_objects` 或历史成员核对，真实读回由文件服务负责 |
| metadata_snapshot | commit_items.metadata_snapshot JSONB；变化状态中的同名完整对象 | 保存完整ObjectState元数据，不只存semantic子集；原像权威仍是Changeset File Object | JSON对象CHECK；JCS和白名单验证在事务前规范模块执行 |

`metadata_snapshot.annotation_targets` 是有序JSON数组，每项精确为 `object_id`、`file_sha256`、`semantic_metadata_digest`。它直接存入上述完整JSONB，不单独拆分协议关系表；对象/病例/影像角色约束、目标存在、排序唯一、精确文件与语义摘要绑定均由候选完整状态验证执行。只增加外键到data_objects不能代替版本绑定。`metadata_snapshot.semantic`同理完整保留，metadata_digest=SHA256(JCS(完整metadata_snapshot))，semantic_metadata_digest按03白名单计算；不得把两个摘要混用。

| 工作阶段 | 库表列/对象 | 生命周期 |
|---|---|---|
| 工作区净变化 | workspace_changes.before_state_json / after_state_json | 相对base快照；每次编辑增加change_revision；DELETE的after为NULL |
| 暂存冻结 | staging_items.before_state_json / staged_state_json / staged_state_digest / source_change_revision | 暂存是深拷贝，随后工作区修改不影响已暂存状态；整项删除的staged_state为NULL |
| Changeset变更原像 | changeset_items.before_state_json / after_state_json | 包含完整九字段；同时投影before/after_file_object_id与path方便查询，投影必须与state一致 |
| 完整Commit | commit_items + file_objects | 按九字段表重建完整状态，不从当前DICOM业务表补元数据 |
| Manifest投影 | manifest_entries + manifests | 映射entry字段、metadata/semantic digest；成员与Commit同事务落库，Manifest对象摘要匹配Commit |
| 原始规范字节 | changesets.changeset_object_id；dataset_commits.manifest_object_id → file_objects → storage_objects | SHA校验和不覆盖；包引用的是这些原文，不是JSONB导出 |

写入顺序：事务外完成文件持久化、规范验证、Apply与候选Manifest计算；最终原子事务遵循**晚锁 `dataset_refs` 顺序（D-089）**——先无锁预检目标 Ref 跳过已明显过期的候选，再依次写 Changeset、Commit、Manifest 与批量 `COPY` 三张成员表（语句级转换表触发器一次性核对 `created_in_xact` 与全部新引用 `file_objects.content_status='READY'`），最后单行锁并条件 CAS 更新 `dataset_refs`、更新 `commit_requests`/工作区剩余变化及写 `REF_ADVANCED` 审计后整体提交，将 100K 规模下目标 Ref 行锁持有窗口压到最小。DDL的延迟触发器检查完整计数、身份和Ref推进；服务层必须在该事务核对每个state投影，不能把SQL的结构约束当作字节核验。

## 非协议表与 42 表绿地基线

协议核心对象（ObjectState v1 / Changeset v1 / Manifest v4 + CaseShard v1 + Merkle v2，以及保留对照的 Manifest v3 / Merkle v1 / Commitment）字节格式由 03/06 规范定义；数据库契约统一收口至无历史包袱的 42 表全新基线 [greenfield-baseline.sql](./greenfield-baseline.sql)（0 条 `NOT VALID` 约束，不含 `request_digest_version=1` 过渡逻辑），在核心版本/验证/实验/链上存证表基础上纳入受控分支与运维/授权/幂等/异步任务表：

- **核心与分支表（37 表）**：覆盖用户、数据集、影像元数据、工作区/暂存、Changeset/Commit/Manifest、受控 WORK 分支与 `branch_requests`、验证记录与差异项、实验输入/运行与链上发布/交易尝试（含 `chain_transactions.block_hash`、`receipt_block_evidence` 与 `dataset_commit_number_seq`）；`verification_items` 包含 `issue_code`/`expected_sha256`/`actual_sha256`/`details_json`，`experiment_runs` 绑定 `experiment_input_id`。API 的 `case_list`/`object_list` 映射 `experiment_inputs` 中 `*_json` 列；`VerificationRecord.evidence_issues` 映射 `evidence_issues_json`；`ReleaseRecord.published_at` 映射 `released_at`。
- **运维、授权、幂等与任务表（5 表，合计 42 表）**：
  - `dataset_subjects(dataset_id, subject_id, registered_by, created_at)`：病例-数据集显式授权关系表。
  - `dataset_file_objects(dataset_id, file_object_id, uploaded_by, created_at)`：显式登记数据集内已上传/绑定的文件对象（含 `(file_object_id)` 反向索引），阻止跨数据集 SHA-256 内容探测与劫持。
  - `idempotency_records`：通用 HTTP 写接口（`POST`/`PATCH`/`DELETE`）原子幂等响应存储，按 `(actor_user_id, method, route_key, idempotency_key)` 唯一，插入后由 `freeze_idempotency` 触发器只追加冻结。
  - `export_jobs`：导出作业持久化状态表，绑定 `(dataset_id, commit_id)` 与 `(commit_id, manifest_digest)`，按 `(dataset_id, requested_by_user_id, idempotency_key)` 幂等，由 `export_job_guard` 冻结终态与 `workflow_id`。
  - `evidence_build_jobs`：证据包构建作业持久化状态表，绑定 `(dataset_id, commit_id)`、`(commit_id, expected_manifest_digest)` 与 `(evidence_bundle_object_id, evidence_bundle_digest)`，由 `evidence_build_job_guard` 冻结终态与 `workflow_id`。
  - `users` 包含 `platform_role`（`RESEARCHER`/`DATA_STEWARD`/`REVIEWER`/`SYS_ADMIN`，默认 `RESEARCHER`）及成对可空且非空串唯一局部索引的 `oidc_issuer`/`oidc_subject`。
  - `release_requests.idempotency_key` 按 `UNIQUE(dataset_id, requested_by_user_id, idempotency_key)` 范围化唯一；`data_objects.object_type` 包含 `'OTHER'`。
  - `studies`/`series`/`image_instances` 使用非唯一 DICOM UID btree 索引，并在 `image_instances` 通过 `file_object_id nonnil_uuid UNIQUE REFERENCES file_objects` 按物理文件投影，支持相同 `SOPInstanceUID`、不同像素的多合法版本共存。
  - D-090/D-091 扩展列：`workspace_changes` 含 `actor_kind`/`source_layer`/`provenance_meta`；`derived_indexes` 支持 `MERKLE_TREE`；`manifests` 含 `case_shard_count`/`case_shards_json` 并与 `chain_anchors` 同步强制 `(4.0, 2.0) | (3.0, 1.0)` 成对校验。

## 内部事务标记与语句级触发器

`changesets`、`dataset_commits`、`manifests` 各有非协议内部列 `created_in_xact xid8`：`BEFORE INSERT` 触发器强制写入 `pg_current_xact_id()`，忽略调用者传值，因此支持事务内 `SAVEPOINT`，同时拒绝提交后事后追加。该字段不进入 ObjectState、API 或任何摘要，不能用行的 `xmin` 代替（子事务 `xmin` 不同）。

为避免 100K 文件提交时逐行触发器带来 200K 次父行查表瓶颈，`greenfield-baseline.sql` 在 `changeset_items`、`commit_items`、`manifest_entries` 上使用 `AFTER INSERT ... REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT` 转换表触发器，按 `SELECT DISTINCT` 父 ID 一次性核对 `created_in_xact = pg_current_xact_id()`；D-089 在同一语句级触发器内一次性核对 `after_file_object_id` / `file_object_id` 均处于 `file_objects.content_status = 'READY'`，在零逐行开销前提下从数据库层阻断 `QUARANTINED`/`UPLOADING`/`PURGED` 文件进入新快照（允许新版本删除已被隔离的旧成员）。同时，`file_objects.content_status` 扩展支持终态 `PURGED`，由 `freeze_file_identity()` 严格限制仅从未被任何正式版本/验证/实验/活跃任务/READY 索引引用的临时或已淘汰对象可迁入，使 GC 与不可变资产禁删红线并存；`evidence_build_jobs` 新增按 `(commit_id, expected_manifest_digest)` 的活跃作业部分唯一索引 `evidence_build_jobs_one_active` 防止并发重复构建同一大证据包。该机制与批量 `COPY` 完全兼容，语义 100% 等价且每语句仅执行一次父与状态校验查询。

## 链上发布、尝试时间戳与 RECONCILE_FAILED 原子性

`release_requests` 保存创建时冻结的 `network_id`、`contract_address`、`signer_key_id`、`trust_profile_digest`、`contract_profile_digest`。`chain_anchors` 复制同请求网络身份；三表 `ABANDONED` 保存相同四个放弃字段，延迟触发器检查原子一致，Anchor 为对外读取的权威副本。

`chain_transactions` 包含 `attempt_number`、`nonce`、`signer_attempt_ref`、`block_hash`、`prepared_at`（NOT NULL 且创建后永久冻结）与 `submitted_at`（在 `PREPARED` 阶段必须为 `NULL`，离开 `PREPARED` 广播时与 `tx_hash` 一同一次性写入，此后由 `protect_chain_transaction()` 永久冻结）。签名服务内部持久日志保留每个预留 nonce/签名原文，数据库保存其不透明引用；日志不可导出为证据包。每钱包跨 Anchor 的 nonce 串行分配由签名服务负责，DDL 本身不构成“已保证不重复签名”的证据。

`RECONCILE_FAILED` 状态机在 `greenfield-baseline.sql` 中实现三表原子闭环：`release_requests.status` 与 `release_records.status` 均允许 `RECONCILE_FAILED`；无论从未确认态还是从已确认态（`CONFIRMED`/`RELEASED`）进入 `RECONCILE_FAILED`，`release_records` 与 `release_requests` 均只能在对应 `chain_anchors.status = 'RECONCILE_FAILED'` 时同步迁移，并完整保留已冻结的 `anchored_at` 与 `released_at` 字段。延迟触发器 `check_release_end()` 强制 `(a.status='RECONCILE_FAILED') = (r.status='RECONCILE_FAILED')` 且 `(r.status='RECONCILE_FAILED') = (q.status='RECONCILE_FAILED')`，且 `r.status='RELEASED'` 时要求 `a.status='CONFIRMED'`。`RECONCILE_FAILED` 保持终态不可回退，并继续占据 `WHERE status<>'FAILED'` 唯一槽位。

## 交付与验收边界

`chain_transactions` 的身份、`nonce`、`attempt_number`、`signer_attempt_ref` 与 `prepared_at` 不可修改，记录不可删除，`tx_hash` 与 `submitted_at` 一旦写入不可清空或替换。尝试写入与放弃操作共同锁定父 Anchor；`ABANDONED` 后禁止增加或修改尝试；`CONFIRMED`/`REVERTED` 回执冻结。`derived_indexes` 一旦具有 `index_digest`，后续即使标记 `STALE` 也不能改载荷；重新校验同一载荷可恢复 `READY`。

DDL 使用 PostgreSQL 16+ 的 `NULLS NOT DISTINCT` 与语句级转换表；复合 FK 使用 `MATCH SIMPLE` 时对可空二元组加成对 NULL CHECK，对必须参与匹配的列用 `NOT NULL`。所有历史外键 `ON DELETE RESTRICT`。表所有者和运行角色分离；角色管理由迁移账号执行，`mvm_runtime` 无 `TRUNCATE`/DDL/触发器管理权，且对 `audit_events` 无 `UPDATE`/`DELETE` 权、对 `branch_requests`/`dataset_subjects`/`dataset_file_objects`/`idempotency_records`/`export_jobs`/`evidence_build_jobs` 无 `DELETE` 权。

原生 PostgreSQL 16.6 隔离验证（`validation/run_native_postgres.py`）覆盖全新 42 表 `greenfield-baseline.sql` 建库、语句级 `COPY` 触发器、D-089/D-090/D-091 约束、G4 与 Ref 真实双会话锁竞争以及 Signer SQLite WAL 架构核验；`.NET 10` 业务实现落地后仍须以冻结向量逐字段核对 ObjectState → PostgreSQL → ObjectState 端到端往返。
