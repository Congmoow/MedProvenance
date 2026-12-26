# 数据模型与版本规范

## 0. 文档信息

- 文档版本：`0.24`
- 更新时间：2026-12-26
- 状态：业务系统尚未开工；经用户批准（D-091），正式版本协议升级为 **病例分片双层 `Manifest v4 (4.0)` + `CaseShard v1 (1.0)` + `Merkle v2 (2.0)`**（`Changeset v1`、`ObjectState v1`、`Subset Manifest v1` 与 `ReleaseCommitment` 11 字段/链上 12 参数 ABI 形状保持不变，`archive-v3` 扁平协议原样保留作为论文 E1c/E1d 性能基线对照）
- 本文件是 ObjectState、Changeset、Manifest、ReleaseCommitment、状态机和实验快照的唯一契约来源；Merkle v1/v2 算法细节引用 06；02 号文档描述时序，04 号文档描述研究指标，均不重复定义字段规则
- 配套测试向量（现行 `archive-v4` + 扁平对照 `archive-v3`）：[Manifest v4 / CaseShard v1](./fixtures/archive-v4/manifest-v4-test-vectors.json)、[Merkle v2 与两级包含证明](./fixtures/archive-v4/merkle-v2-test-vectors.json)、[ReleaseCommitment v4](./fixtures/archive-v4/commitment-v4-test-vectors.json)（校验脚本 `fixtures/archive-v4/verify_vectors.py`）；[archive-v3](./fixtures/archive-v3/manifest-v3-test-vectors.json)（含 `Subset Manifest v1`、`Changeset v1` 与扁平 v3 基线）及 `archive-v1`（Merkle v1 原子向量）保留作扁平基线对照，用法见 [fixtures/README.md](./fixtures/README.md)

## 1. 设计目标

数据模型需要同时支持：

1. 医学影像领域的病例、Study、Series、Instance 层级；
2. 文件、对象存储和 Orthanc 资源之间的映射；
3. 数据集版本的成员关系和父子关系；
4. Manifest、Merkle Root 和链上交易的可追溯关系；
5. 实验对确切数据版本的引用；
6. 发布后不可变和失败可恢复。

## 2. 标识符规范

新建逻辑对象的 `object_id` 必须使用 UUIDv7，由服务端生成；其他业务实体使用非 NIL UUID。链下 JSON 使用小写连字符规范形式。UUIDv7 是生成/入库策略，不改变冻结协议对历史非 NIL UUID 的解码能力；历史向量和已有身份不改写。链上合约使用固定长度的 `bytes32` 标识，UUID 到 `bytes32` 的唯一映射及根父版本零值规则见第 9 节。

UUIDv7 的毫秒时间前缀不能保证跨进程、同毫秒随机尾部、时钟回拨或先生成后提交场景的全局顺序。每次追加必须实际比较新 ID 与父快照最大 ID；只有全部大于它才走 L0 B 类追加路径，否则回退。服务端不得为命中缓存重新分配已有 object_id。E1d 单独报告真实追加命中率。

至少需要以下标识符：

| 标识符 | 用途 |
|---|---|
| `dataset_id` | 数据集身份 |
| `dataset_commit_id` | Dataset Commit 身份 |
| `object_id` | 跨版本稳定的逻辑数据对象身份 |
| `file_object_id` | 平台级文件对象身份 |
| `subject_id` | 脱敏后的研究对象身份 |
| `experiment_id` | 实验身份 |
| `commit_request_id` | 一次提交请求的幂等身份 |
| `release_request_id` | 一次发布请求的幂等身份 |
| `release_record_id` | 一个 Commit 的唯一发布记录身份 |
| `chain_anchor_id` | 数据库中的链上锚定身份 |
| `transaction_id` | 数据库中的交易尝试身份 |
| `manifest_id` | 一个 Commit 的冻结 Manifest 身份 |
| `experiment_input_id` | 一次实验输入快照身份 |

`object_id` 是跨版本稳定的逻辑数据对象身份，用于识别病例、影像实例或标注对象。`file_object_id` 是某一组确定文件字节的物理对象身份。路径和对象存储键都不能代替 `object_id`。

Orthanc 的 `patient_id`、`study_id`、`series_id` 和 `instance_id` 只作为外部系统映射字段，不代替平台级 ID。

## 3. 数据库实体关系概览（42 表绿地基线）

全库共 **42 张物理表**，唯一权威 DDL 真源为 [greenfield-baseline.sql](./contracts/greenfield-baseline.sql)（0 条 `NOT VALID` 约束，已涵盖核心版本快照、受控分支、D-085 运维/授权/幂等/异步任务 5 表、D-089 晚锁与 `READY`/`PURGED` 门禁、D-090 人机双轨 WAL/`MERKLE_TREE` 派生索引，以及 D-091 `Manifest v4`/`Merkle v2` 成对校验）；早期 37 表历史静态 ER 图已随纯绿地收口清理，完整表与外键清单以 §3.4、§9.5 及 `greenfield-baseline.sql` 为准。

### 3.1 读图约定

- 每个方框是一张表，标题下依次列出 `PK`（主键）、`FK`（外键）、`UQ`（唯一约束）等关键列，完整字段见第 4、9、10、11 节；
- 连线表示外键关系：竖线端是 `1`，鸦爪端是 `N`，边上的 `1:N`、`1:1`、`1:0..1` 是基数；
- 颜色按领域区分：身份与数据集、影像与内容寻址、工作区与暂存、版本与快照、发布与链上、验证与实验、审计与性能实验；
- `dataset_commits` 右上角的小回环表示 `parent_commit_id` 自引用（单父版本）；
- 图中只画数据库中真实存在的外键列；`outbox_events.aggregate_id`、`audit_events.resource_id` 这类多态关联不画线，只在方框内文字说明。

### 3.2 对象与文件的绑定路径

早期 ER 图里有两条边没有对应列，已在总表中删除，改为明确路径：

1. `DATA_OBJECT → FILE_OBJECT`：`data_objects` 不保存 `file_object_id`。逻辑对象与物理文件的绑定是「按版本」的，记录在 `commit_items.file_object_id`；工作区内尚未提交的绑定保存在 `workspace_changes.after_state_json`；数据集级文件上传授权与可用性另由非协议表 `dataset_file_objects` 显式登记，阻止跨数据集 SHA-256 探测。
2. `IMAGE_INSTANCE → FILE_OBJECT`：早期 ER 图不画此边；D-085 改为按物理文件对象投影 DICOM 实例（在 `image_instances` 增加 `file_object_id` 唯一外键并取消 `studies`/`series`/`image_instances` 全局 UID 唯一约束），使同一 `SOPInstanceUID` 但不同像素字节的多合法版本能够共存；版本快照中的对象到文件绑定仍以 `commit_items` 为唯一权威。

因此“一个文件被多个逻辑对象复用”表现为：`file_objects.sha256` 唯一，多个 `commit_items.file_object_id` 指向同一行，而不是 `data_objects` 上出现重复列。

### 3.3 关键链路

按写入顺序，主链路只有四段，其余表都是从属或派生：

```text
datasets → workspaces → workspace_changes → staging_items
        → changesets/changeset_items → dataset_commits/commit_items
        → manifests/manifest_entries → dataset_refs
        → release_requests → release_records → chain_anchors → chain_transactions
```

`derived_indexes`、`verification_*`、`experiment_*`、`audit_events`、`hash_benchmark_*` 都引用上述链路中的实体，但不构成主链路，可按需重建或只追加写入。

### 3.4 关系索引（图的文字副本）

下表第 1–37 行与图 3-1（D-082 37 表基线）一一对应，第 38–42 行列出 D-085 新增的 5 张非协议运维/授权/任务表（合计 **42 张表**），用于检索和代码评审时快速定位；图与表冲突时，以 §9.5 的约束和本节说明为准。

| # | 领域 | 表 | 主键 | 外键 → 引用目标 | 关系与基数 | 定义 |
|---|---|---|---|---|---|---|
| 1 | 身份与数据集 | `users` | `id` | — | 1:n `datasets.owner_id`、`workspaces.owner_id`、`dataset_refs.updated_by`、`dataset_commits.created_by`、`audit_events.actor_user_id` | §4.1 |
| 2 | 身份与数据集 | `datasets` | `id` | `owner_id` → `users.id` | 1:n `dataset_members`、`changesets`、`dataset_commits`、`manifests`、`workspaces`、`dataset_refs`、`derived_indexes`、`release_requests` | §4.2 |
| 3 | 身份与数据集 | `dataset_members` | (`dataset_id`, `user_id`) | `dataset_id` → `datasets.id`；`user_id`、`granted_by` → `users.id` | n:1 数据集，n:1 用户 | §4.2.1 |
| 4 | 身份与数据集 | `subjects` | `id` | — | 1:n `studies`、`data_objects` | §4.3 |
| 5 | 影像层级 | `studies` | `id` | `subject_id` → `subjects.id` | n:1 研究对象；1:n `series` | §4.4 |
| 6 | 影像层级 | `series` | `id` | `study_id` → `studies.id` | n:1 Study；1:n `image_instances` | §4.4 |
| 7 | 影像层级 | `image_instances` | `id` | `series_id` → `series.id`；`file_object_id` → `file_objects.id`（唯一，D-085 按文件投影） | n:1 Series；1:1 物理文件投影 | §4.4 |
| 8 | 对象与文件 | `data_objects` | `id` | `subject_id` → `subjects.id` | 1:n `commit_items`、`workspace_changes`、`changeset_items`、`manifest_entries`、`verification_items` | §4.5 |
| 9 | 对象与文件 | `file_objects` | `id` | — | 1:n `commit_items`、`manifest_entries`、`changeset_items`、`storage_objects`、`derived_indexes.payload_object_id`、`experiment_artifacts`、验证报告及验证/实验的证据包描述对象；`sha256` 全局唯一 | §4.6 |
| 10 | 对象与文件 | `storage_objects` | `id` | `file_object_id` → `file_objects.id`（唯一） | n:1 文件对象 | §4.19 |
| 11 | 工作区 | `workspaces` | `id` | `dataset_id` → `datasets.id`；(`dataset_id`, `base_commit_id`) → `dataset_commits`；`owner_id` → `users.id` | n:1 数据集；1:n `workspace_changes`、`staging_items` | §4.8 |
| 12 | 工作区 | `workspace_changes` | `id` | `workspace_id` → `workspaces.id`；`object_id` → `data_objects.id` | n:1 工作区 | §4.10 |
| 13 | 工作区 | `staging_items` | (`workspace_id`, `object_id`) | `workspace_id` → `workspaces.id`；`object_id` → `data_objects.id`；`change_id` → `workspace_changes.id` | n:1 工作区/变化 | §4.9 |
| 14 | 版本与快照 | `changesets` | `id` | `dataset_id` → `datasets.id`；(`dataset_id`, `parent_commit_id`) → `dataset_commits`；`workspace_id` → `workspaces.id`；`author_id` → `users.id` | 1:1 生成它的 Commit；1:n `changeset_items` | §4.11 |
| 15 | 版本与快照 | `changeset_items` | (`changeset_id`, `object_id`) | `changeset_id` → `changesets.id`；`before_file_object_id`、`after_file_object_id` → `file_objects.id` | n:1 Changeset | §4.12 |
| 16 | 版本与快照 | `dataset_commits` | `id` | `dataset_id` → `datasets.id`；`changeset_id` → `changesets.id`（唯一）；(`dataset_id`, `parent_commit_id`) → `dataset_commits`；`created_by` → `users.id`；`manifest_object_id` → `file_objects.id` | 自引用 n:1（单父）；1:1 Changeset；1:n `commit_items`；1:0..1 `manifests` | §4.7 |
| 17 | 版本与快照 | `commit_items` | (`commit_id`, `object_id`) | `commit_id` → `dataset_commits.id`；`object_id` → `data_objects.id`；`file_object_id` → `file_objects.id` | n:1 Commit/对象/文件 | §4.13 |
| 18 | 版本与快照 | `manifests` | `id` | `commit_id` → `dataset_commits.id`（唯一）；`dataset_id` → `datasets.id`；(`dataset_id`, `parent_commit_id`) → `dataset_commits` | 1:1 Commit；1:n `manifest_entries` | §4.14 |
| 19 | 版本与快照 | `manifest_entries` | (`manifest_id`, `object_id`) | `manifest_id` → `manifests.id`；`object_id` → `data_objects.id`；`file_object_id` → `file_objects.id` | n:1 Manifest/对象/文件 | §4.14 |
| 20 | 版本与快照 | `dataset_refs` | `id` | `dataset_id` → `datasets.id`；(`dataset_id`, `target_commit_id`) → `dataset_commits`；`updated_by` → `users.id` | n:1 Commit | §4.15 |
| 21 | 版本与快照 | `derived_indexes` | `id` | `dataset_id` → `datasets.id`；`commit_id` → `dataset_commits.id`；`payload_object_id` → `file_objects.id` | n:1 Commit；父索引摘要为逻辑引用，可递归重建 | §4.16 |
| 22 | 发布与链上 | `release_requests` | `id` | (`dataset_id`, `commit_id`) → `dataset_commits`；`requested_by_user_id` → `users.id` | 1:n 每 Commit（`commit_id` 部分唯一，至多一条非 `FAILED`）；1:1 `release_records` | §9.4 |
| 23 | 发布与链上 | `release_records` | `id` | 身份五列 → `release_requests`；锚定五列 → `chain_anchors`；(`dataset_id`, `commit_id`) → `dataset_commits` | 1:1 请求；0..1 锚定；每 Commit 至多一条非 `FAILED` | §4.17 |
| 24 | 发布与链上 | `chain_anchors` | `id` | (`dataset_id`, `commit_id`) → `dataset_commits` | 0..1 记录；1:n `chain_transactions` | §9.2 |
| 25 | 发布与链上 | `chain_transactions` | `id` | `chain_anchor_id` → `chain_anchors.id` | n:1 锚定；`tx_hash` 唯一 | §9.3 |
| 26 | 发布与链上 | `outbox_events` | `id` | `aggregate_id` → `release_requests.id`（逻辑引用，不建外键） | n:1 请求 | §9.4 |
| 27 | 验证 | `verification_records` | `id` | `commit_id` → `dataset_commits.id`；`report_object_id`、`evidence_bundle_object_id` → `file_objects.id` | 1:n 每 Commit；报告处理中可空、定稿非空；证据包可空，须记录可获取性 | §10 |
| 28 | 验证 | `verification_items` | (`verification_id`, `object_id`) | `verification_id` → `verification_records.id`；`object_id` → `data_objects.id` | n:1 验证 | §10 |
| 29 | 实验 | `experiments` | `id` | `owner_id` → `users.id` | 1:n `experiment_inputs`、`experiment_runs` | §11 |
| 30 | 实验 | `experiment_inputs` | `id` | `experiment_id` → `experiments.id`；`evidence_bundle_object_id` → `file_objects.id`；`evidence_verification_id` 等复合列 → `verification_records` | n:1 实验/登记核验；固定包摘要与 PASS 依据 | §11 |
| 31 | 实验 | `experiment_runs` | `id` | `experiment_id` → `experiments.id`；`experiment_input_id` → `experiment_inputs.id` | n:1 实验/输入 | §11 |
| 32 | 实验 | `experiment_artifacts` | `id` | `run_id` → `experiment_runs.id`；`file_object_id` → `file_objects.id` | n:1 运行 | §11 |
| 33 | 审计与性能 | `audit_events` | `id` | `actor_user_id` → `users.id`；`resource_id` 多态（逻辑引用） | n:1 操作者 | §4.20 |
| 34 | 审计与性能 | `hash_benchmark_runs` | `id` | — | 1:n `hash_benchmark_results` | §4.18 |
| 35 | 审计与性能 | `hash_benchmark_results` | (`run_id`, `file_object_id`) | `run_id` → `hash_benchmark_runs.id`；`file_object_id` → `file_objects.id` | n:1 运行/文件 | §4.18 |
| 36 | 版本请求 | `commit_requests` | `id` | dataset_id → datasets；workspace_id → workspaces；requested_by_user_id → users；commit_id → dataset_commits；prepared_payload_object_id → file_objects | n:1 工作区；0..1 成功提交 | §4.21 |
| 37 | 版本请求 | `branch_requests` | `id` | dataset_id、requested_by_user_id、source_ref_id、base_commit_id、result_ref_id | 数据集、用户、幂等键联合唯一 | §4.15 |
| 38 | 身份与数据集 | `dataset_subjects` | (`dataset_id`, `subject_id`) | `dataset_id` → `datasets.id`；`subject_id` → `subjects.id`；`registered_by` → `users.id` | n:1 数据集/病例，替代审计 JSONB 扫描 | §4.3.1 |
| 39 | 对象与文件 | `dataset_file_objects` | (`dataset_id`, `file_object_id`) | `dataset_id` → `datasets.id`；`file_object_id` → `file_objects.id`；`uploaded_by` → `users.id` | n:1 数据集/文件，阻断跨数据集 SHA-256 探测 | §4.6.1 |
| 40 | 运维与任务 | `idempotency_records` | `id` | `actor_user_id` → `users.id` | 通用 POST/PATCH/DELETE 幂等只追加冻结存储 | §4.22 |
| 41 | 运维与任务 | `export_jobs` | `id` | (`dataset_id`, `commit_id`) → `dataset_commits`；(`commit_id`, `manifest_digest`) → `manifests`；`requested_by_user_id` → `users.id`；`artifact_file_object_id` → `file_objects.id` | n:1 Commit 异步导出任务持久化 | §4.22 |
| 42 | 运维与任务 | `evidence_build_jobs` | `id` | (`dataset_id`, `commit_id`) → `dataset_commits`；(`commit_id`, `expected_manifest_digest`) → `manifests`；`requested_by_user_id` → `users.id`；(`evidence_bundle_object_id`, `evidence_bundle_digest`) → `file_objects`；`evidence_verification_id` → `verification_records.id` | n:1 Commit 证据包构建任务持久化 | §4.22 |

### 3.5 相对早期版本的键补齐

图 3-1 与索引表对以下对象首次显式声明了主键或唯一约束，字段细节仍由对应小节定义：

- `studies`、`series`、`image_instances` 以 `id` 为主键；
- `verification_items` 主键为 `(verification_id, object_id)`；
- `experiment_runs`、`experiment_artifacts` 以 `id` 为主键，`experiment_artifacts(run_id, file_object_id)` 唯一；
- `hash_benchmark_results` 主键为 `(run_id, file_object_id)`；
- `storage_objects.file_object_id` 唯一。


## 4. 核心实体和表设计

### 4.1 `users`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | 主键 |
| `username` | VARCHAR | 登录名 |
| `display_name` | VARCHAR | 显示名称 |
| `platform_role` | VARCHAR | NOT NULL，默认 `RESEARCHER`，允许 `RESEARCHER`、`DATA_STEWARD`、`REVIEWER`、`SYS_ADMIN` |
| `oidc_issuer` | TEXT/NULL | OIDC 签发者标识，与 `oidc_subject` 成对为空或非空串 |
| `oidc_subject` | TEXT/NULL | OIDC 主体标识；局部唯一索引 `users_oidc_identity_key (oidc_issuer, oidc_subject) WHERE oidc_issuer IS NOT NULL` |
| `status` | VARCHAR | `ACTIVE`、`DISABLED` |
| `created_at` | TIMESTAMPTZ | 创建时间 |

### 4.2 `datasets`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | 主键 |
| `name` | VARCHAR | 数据集名称 |
| `description` | TEXT | 数据集描述 |
| `data_type` | VARCHAR | `DICOM`、`NIFTI`、`MIXED` |
| `owner_id` | UUID | 负责人 |
| `status` | VARCHAR | `ACTIVE`、`ARCHIVED` |
| `created_at` | TIMESTAMPTZ | 创建时间 |
| `updated_at` | TIMESTAMPTZ | 修改时间 |

### 4.2.1 `dataset_members`

数据集成员表实现数据集级访问控制，不把系统管理员自动视为数据浏览者。

| 字段 | 类型 | 说明 |
|---|---|---|
| `dataset_id` | UUID | 数据集 |
| `user_id` | UUID | 用户 |
| `role` | VARCHAR | `OWNER`、`EDITOR`、`REVIEWER`、`VIEWER` |
| `granted_by` | UUID | 授权者 |
| `created_at` | TIMESTAMPTZ | 授权时间 |

主键为 `(dataset_id, user_id)`。权限校验同时检查平台角色和该表中的数据集范围。

### 4.3 `subjects`

只保存脱敏后的研究对象身份，不保存真实患者身份映射。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | 主键 |
| `subject_code` | VARCHAR | 脱敏研究对象编码 |
| `source_system` | VARCHAR | 数据来源 |
| `deidentification_profile` | VARCHAR | 脱敏规则版本 |
| `created_at` | TIMESTAMPTZ | 创建时间 |

### 4.3.1 `dataset_subjects`

显式维护数据集与脱敏研究对象的登记归属，替代通过扫描 `audit_events` JSONB 判定病例授权范围：

| 字段 | 类型 | 说明 |
|---|---|---|
| `dataset_id` | UUID | 所属数据集，外键 `REFERENCES datasets(id) ON DELETE RESTRICT` |
| `subject_id` | UUID | 脱敏研究对象，外键 `REFERENCES subjects(id) ON DELETE RESTRICT` |
| `registered_by` | UUID | 登记操作者，外键 `REFERENCES users(id) ON DELETE RESTRICT` |
| `created_at` | TIMESTAMPTZ | 登记时间 |

主键为 `(dataset_id, subject_id)`。

### 4.4 `studies`、`series`、`image_instances`

这三类表保存 DICOM 领域层级和必要索引，不将所有原始 DICOM 标签无约束地平铺到核心表。完整扩展标签可保存为 JSONB 或独立属性表。三张表均以 `id`（UUID）为主键，并分别以 `subject_id`、`study_id`、`series_id` 引用上级记录。为支持相同 `SOPInstanceUID` 但不同像素/脱敏字节的多合法版本共存（D-085），`studies.study_instance_uid`、`series.series_instance_uid` 与 `image_instances.sop_instance_uid` 不设全局 `UNIQUE` 约束，改建非唯一 btree 索引（`studies_uid_idx`、`series_uid_idx`、`image_instances_sop_uid_idx`）；同时 `image_instances` 增加 `file_object_id`（`nonnil_uuid UNIQUE REFERENCES file_objects(id) ON DELETE RESTRICT`）按物理文件对象投影实例元数据。版本快照内逻辑对象与物理文件的权威绑定仍以 `commit_items` 为准。

关键字段包括：

- `subject_id`
- `file_object_id`（`image_instances` 按物理文件唯一投影）
- `orthanc_resource_id`
- `study_instance_uid`
- `series_instance_uid`
- `sop_instance_uid`
- `modality`
- `study_date`
- `metadata_json`

### 4.5 `data_objects`

逻辑数据对象在版本之间保持稳定，用于区分内容变化和路径变化。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | 稳定的 `object_id` |
| `object_type` | VARCHAR | `CASE`、`IMAGE`、`ANNOTATION`、`METADATA`、`OTHER`（与 `ObjectState.role` 完整对齐） |
| `subject_id` | UUID | 关联脱敏研究对象 |
| `stable_key` | VARCHAR | 在平台内稳定且唯一的业务键 |
| `created_at` | TIMESTAMPTZ | 创建时间 |

本表不保存 `file_object_id`：逻辑对象只表达“这是同一个对象”，它与具体字节的绑定按版本记录在 `commit_items`。同一对象在不同版本指向不同文件，正是 `MODIFIED` 的来源。

首版对象粒度固定为：DICOM 每个 SOP Instance 一个 `object_id`，NIfTI 每个文件一个 `object_id`，标注每个独立标注文件或标注集合一个 `object_id`。如果以后需要以 Series 或病例为粒度，必须通过新的对象类型和规范版本扩展，不能在同一 Manifest 规范中混用。

Manifest v3 中每个版本成员必须关联一个 `subject_id`。`CASE` 默认只是病例聚合对象，不作为无文件的版本成员；只有实际关联不可变 File Object 的 CASE 才能进入 `commit_items` 和 Manifest，此时必须保存真实文件（例如病例级 JSON 元数据），并使用 `role = metadata` 和相应格式。不得为 CASE 构造空文件、零长度占位文件或虚拟 SHA-256。

### 4.6 `file_objects`

文件对象表示内容寻址后的不可变字节内容，可被多个病例、逻辑对象和 Dataset Commit 共同引用。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | 主键 |
| `media_type` | VARCHAR | MIME 类型 |
| `size_bytes` | BIGINT | 文件大小 |
| `sha256` | CHAR(64) | 内容寻址值，唯一约束 |
| `content_status` | VARCHAR | `UPLOADING`、`READY`、`QUARANTINED`、`PURGED`（D-089：`PURGED` 为受控 GC 终态，仅允许从未被任何正式版本/验证/实验/活跃任务/READY 索引引用的临时或已淘汰对象迁入，禁止删行或回滚状态） |
| `created_at` | TIMESTAMPTZ | 创建时间 |

File Object 表示内容字节，不绑定单一逻辑对象。SHA-256 是内容寻址值并具有唯一约束；多个逻辑对象可以在各自版本的 `commit_items` 中引用同一个 `file_object_id`。插入时若已存在相同 SHA-256，则复用已有 File Object，并校验大小和内容；同 SHA-256 不同大小或读回校验不一致时按完整性故障处理，不覆盖原对象。BLAKE3 不属于正式 File Object 身份和正式 Manifest。

### 4.6.1 `dataset_file_objects`

在保持 `file_objects.sha256` 全局物理去重的同时，显式登记每个数据集已上传/授权可用的物理文件对象，消除跨数据集 SHA-256 内容探测与劫持风险：

| 字段 | 类型 | 说明 |
|---|---|---|
| `dataset_id` | UUID | 所属数据集，外键 `REFERENCES datasets(id) ON DELETE RESTRICT` |
| `file_object_id` | UUID | 物理文件对象，外键 `REFERENCES file_objects(id) ON DELETE RESTRICT` |
| `uploaded_by` | UUID | 上传/绑定操作者，外键 `REFERENCES users(id) ON DELETE RESTRICT` |
| `created_at` | TIMESTAMPTZ | 绑定时间 |

主键为 `(dataset_id, file_object_id)`，另建索引 `dataset_file_objects_file(file_object_id)`。工作区记录变更引用 `after_state.sha256` 时，必须验证目标文件属于该数据集的 `dataset_file_objects` 或本数据集历史 Commit 成员；未授权引用拒绝返回 `422 FILE_NOT_IN_DATASET`（越权探测返回 `403 FORBIDDEN`）。

### 4.7 `dataset_commits`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | `dataset_commit_id` 主键 |
| `dataset_id` | UUID | NOT NULL，所属数据集，外键引用 `datasets(id)` |
| `commit_number` | INTEGER | 数据集内递增编号 |
| `label` | VARCHAR | 展示名称 |
| `status` | VARCHAR | 仅 COMMITTED；处理中和失败状态属于 commit_requests |
| `parent_commit_id` | UUID | 直接父 Commit，可为空；必须属于同一 `dataset_id` |
| `changeset_id` | UUID | NOT NULL + UNIQUE，外键 `REFERENCES changesets(id) ON DELETE RESTRICT` |
| `manifest_digest` | CHAR(64) | Manifest 摘要，`COMMITTED` 后 NOT NULL |
| `merkle_root` | CHAR(64) | Merkle Root，`COMMITTED` 后 NOT NULL |
| `created_by` | UUID | 创建者 |
| `manifest_object_id` | UUID | 完整 Manifest 文件对象 |
| `created_at` | TIMESTAMPTZ | Commit 创建时间 |

Commit 进入 `COMMITTED` 前必须已经生成完整 Manifest、计算 `SHA256(JCS(manifest_object))`、构建 Merkle Tree 并保存 Merkle Root。进入 `COMMITTED` 后，`parent_commit_id`、`changeset_id`、成员关系、Manifest 文件、Manifest Digest 和 Merkle Root 全部冻结，不得更新。根 Commit 的 `parent_commit_id` 必须为 NULL。

`changeset_id` 与 `parent_commit_id` 的完整性规则：

1. `changeset_id` 为 NOT NULL + UNIQUE 外键，保证“每个 Commit 恰好对应一个 Changeset”，根 Commit 也必须有自己的 Changeset；
2. Changeset 必须属于同一数据集：通过复合外键 `(dataset_id, changeset_id) REFERENCES changesets(dataset_id, id)` 实现，`changesets` 侧需有 `UNIQUE(dataset_id, id)`；
3. 父版本禁止跨数据集：通过自引用复合外键 `(dataset_id, parent_commit_id) REFERENCES dataset_commits(dataset_id, id)` 实现，`dataset_commits` 侧需有 `UNIQUE(dataset_id, id)`；
4. `parent_commit_id` 不得指向自身，由 `CHECK (parent_commit_id <> id)` 约束；
5. 若迁移工具难以维护复合外键，可用数据库触发器实现同等校验，但校验语义不得减少。

`manifests.entry_count` 必须等于该 Commit 的 `commit_items` 行数，也是 `ReleaseCommitment.file_count` 的唯一来源；三者在 Commit 事务内一次写入，此后只读。

publisher、ReleaseCommitment、链上交易和发布时间只属于独立的 Release Record，本表不保存这些字段。Release 重新计算的候选摘要只能与冻结值比较，不能回写本表。

### 4.8 `workspaces`

Workspace 管理用户正在修改的数据集状态。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | `workspace_id` 主键 |
| `dataset_id` | UUID | 所属数据集 |
| `base_commit_id` | UUID | 基准 Dataset Commit |
| `owner_id` | UUID | Workspace 所有者 |
| `status` | VARCHAR | `OPEN`、`COMMITTING`、`CLOSED` |
| `lock_version` | BIGINT | 乐观并发版本 |
| `target_ref_id` | UUID | 创建时固定的同数据集目标 Ref，迁移前的工作区回填所属数据集的 main |
| `base_ref_lock_version` | BIGINT | 创建或成功 refresh 时目标 Ref 的并发版本 |
| `restored_from_commit_id` | UUID/NULL | 恢复来源，与 base_commit_id 分开，受同数据集外键约束 |
| `created_at` | TIMESTAMPTZ | 创建时间 |
| `updated_at` | TIMESTAMPTZ | 更新时间 |

### 4.9 `staging_items`

Staging Index 记录本次 Commit 计划纳入的变化。

| 字段 | 类型 | 说明 |
|---|---|---|
| `workspace_id` | UUID | Workspace |
| `object_id` | UUID | 逻辑对象 |
| `change_id` | UUID | 来源变化，仅用于追踪，提交不能读取其当前 after_state |
| `source_change_revision` | BIGINT | 暂存时来源修订号 |
| `before_state_json` | JSONB/NULL | 基准对象完整 ObjectState v1 |
| `staged_state_json` | JSONB/NULL | 暂存时固定的目标 ObjectState；删除为 NULL |
| `staged_state_digest` | CHAR(64) | SHA256(JCS(staged_state_json))，删除散列 JSON null |
| `selected` | BOOLEAN | 是否纳入本次 Commit |
| `created_at` | TIMESTAMPTZ | 加入时间 |

主键为 `(workspace_id, object_id)`。每个对象暂存的是选中时的净变化快照，后续编辑不改变它。未选中项不进入 Commit。再次暂存显式替换快照；取消暂存保留工作区内容；部分提交按 §12.3 保留剩余修改。

### 4.10 `workspace_changes`

Workspace Change 表示工作区当前对象相对基准 Commit 的净变化。Workspace 内同一对象的多次编辑折叠为一条最终变化；原始操作历史可另存追加审计事件。Changeset 创建时只固化已选中的净变化。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | `change_id` 主键 |
| `workspace_id` | UUID | Workspace |
| `object_id` | UUID | 稳定逻辑对象 |
| `change_type` | VARCHAR | 五类变化；另可用 UNCHANGED 保留仍被暂存引用的已撤销净变化行 |
| `change_revision` | BIGINT | 每次编辑递增，与 Workspace lock_version 同步推进 |
| `before_state_json` | JSONB | 基准状态，可为空 |
| `after_state_json` | JSONB | 当前状态，可为空 |
| `detected_at` | TIMESTAMPTZ | 检测时间 |
| `created_at` | TIMESTAMPTZ | 创建时间 |

### 4.11 `changesets`

Changeset 是一次 Commit 的追加式增量记录。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | `changeset_id` 主键 |
| `dataset_id` | UUID | 数据集 |
| `parent_commit_id` | UUID | 父 Commit，根 Changeset 为 NULL |
| `workspace_id` | UUID | 来源 Workspace |
| `author_id` | UUID | 变化作者 |
| `message` | TEXT | 变更说明，进入 Changeset 摘要 |
| `changeset_schema_version` | VARCHAR | 固定 1.0 |
| `changeset_digest` | CHAR(64) | SHA256(JCS(Changeset v1))，冻结后不可更新 |
| `changeset_object_id` | UUID | 规范 Changeset 文件，外键引用不可变 file_objects |
| `parent_manifest_digest` | CHAR(64)/NULL | 与父 Commit 身份成对冻结 |
| `authored_at` | TIMESTAMPTZ | 服务端生成，规范化为 UTC 毫秒时间串 |
| `restored_from_commit_id` | UUID/NULL | 同数据集恢复来源 |
| `restored_from_manifest_digest` | CHAR(64)/NULL | 与恢复来源 ID 成对冻结 |
| `item_count` | BIGINT | 变化项数量 |
| `created_at` | TIMESTAMPTZ | 创建时间 |

根 Commit 仍必须具有 Changeset，其 `parent_commit_id = NULL`，初始成员记录为 `ADDED`。非根 Changeset 的 `parent_commit_id` 必须等于所生成 Commit 的直接父版本，禁止用零值 UUID 代替数据库 NULL。

### 4.12 `changeset_items`

| 字段 | 类型 | 说明 |
|---|---|---|
| `changeset_id` | UUID | Changeset |
| `object_id` | UUID | 逻辑对象 |
| `change_type` | VARCHAR | `ADDED`、`MODIFIED`、`DELETED`、`MOVED`、`MOVED_AND_MODIFIED` |
| `before_file_object_id` | UUID | 前一物理对象，可为空 |
| `after_file_object_id` | UUID | 当前物理对象，可为空 |
| `before_path` | TEXT | 前路径，可为空 |
| `after_path` | TEXT | 当前路径，可为空 |
| `before_state_json` | JSONB/NULL | 完整 ObjectState v1，新增为 NULL |
| `after_state_json` | JSONB/NULL | 完整 ObjectState v1，删除为 NULL |
| `metadata_diff_json` | JSONB | 派生展示数据，不作为重放输入或 Changeset 摘要输入 |

主键为 `(changeset_id, object_id)`。完整前后 ObjectState 是唯一重放输入，不得临时查询当前病例或 Orthanc 补全。File Object ID、路径等旧列为查询副本，必须与完整状态一致。路径及其他版本化字段同时变化使用 MOVED_AND_MODIFIED，规则见 §12。

### 4.13 `commit_items`

表示 Dataset Commit 中包含的完整逻辑数据对象及其物理文件。

| 字段 | 类型 | 说明 |
|---|---|---|
| `commit_id` | UUID | Dataset Commit |
| `object_id` | UUID | 稳定逻辑对象 |
| `file_object_id` | UUID | 实际文件对象，不允许为空 |
| `case_id` | VARCHAR | 从 `subject_id` 解析并冻结的 `subjects.subject_code` |
| `format` | VARCHAR | 导入检测并在 Commit 时冻结的格式标识 |
| `relative_path` | TEXT | 版本内规范路径 |
| `role` | VARCHAR | `IMAGE`、`ANNOTATION`、`METADATA`、`OTHER` |
| `metadata_snapshot` | JSONB | Commit 时冻结的规范元数据对象 |

主键为 `(commit_id, object_id)`，并约束同一 Commit 中一个逻辑对象只能有一个规范路径。这样同一 `object_id` 的路径变化可识别为 `MOVED`，而不是简单的删除加新增。

`case_id`、`format` 和 `metadata_snapshot` 是 Manifest 重建的冻结输入。首次导入时解析病例编码到完整 ObjectState，Commit 从父快照和暂存状态复制 case_id；此后即使业务 subject 表被错误修改，也不能改变已提交版本。格式由导入检测器根据文件内容识别，经 Workspace 变化带入 Commit，不允许 Manifest 构建器仅凭扩展名猜测。

### 4.14 `manifests` 和 `manifest_entries`

`manifests` 保存 Commit 阶段冻结的版本级摘要，`manifest_entries` 保存同一阶段的文件级快照。

唯一来源与冗余副本必须分清：Manifest 对象及其 Digest 的唯一来源是 `manifests` + `manifest_entries`；`dataset_commits.manifest_digest` 和 `dataset_commits.merkle_root` 是版本级冗余副本，用于状态判断、接口输出和查询。两份值在同一 Commit 事务内写入，必须完全相等：`manifests.manifest_digest = dataset_commits.manifest_digest`；`merkle_root` 只能由 `manifest_entries` 按 Merkle v1 重算并与 `dataset_commits.merkle_root` 比较。任一方不一致即判定为数据损坏，验证与 Release 复核一律以 `manifests`/`manifest_entries` 的重算结果为准。`merkle_root` 不在 `manifests` 中重复存储，因为它不是 Manifest 对象字段，而是条目集合的派生值。

`manifests` 关键字段：

| 字段 | 类型 | 约束与说明 |
|---|---|---|
| `id` | UUID | 主键，即 `manifest_id` |
| `dataset_id` | UUID | NOT NULL，Manifest 顶层 `dataset_id` 的冻结副本 |
| `commit_id` | UUID | NOT NULL，UNIQUE，外键引用 `dataset_commits(id)` |
| `parent_commit_id` | UUID | 允许 NULL（根版本），Manifest 顶层 `parent_commit_id` 的冻结副本 |
| `parent_manifest_digest` | CHAR(64) | 与父 Commit ID 同空或同非空；等于父 Manifest 摘要 |
| `changeset_digest` | CHAR(64) | NOT NULL，等于本 Commit 对应 Changeset 的冻结摘要 |
| `manifest_digest` | CHAR(64) | NOT NULL，必须等于同 Commit 的 `dataset_commits.manifest_digest` |
| `canonicalization_scheme` | VARCHAR | NOT NULL，固定 `RFC8785-JCS` |
| `manifest_schema_version` | VARCHAR | NOT NULL，现行正式版本为 `4.0`（保留 `3.0` 作扁平对照） |
| `merkle_schema_version` | VARCHAR | NOT NULL，与前者严格成对：`(4.0, 2.0)` 或 `(3.0, 1.0)` |
| `hash_algorithm` | VARCHAR | NOT NULL，固定 `SHA-256` |
| `entry_count` | BIGINT | NOT NULL，必须等于对应 `manifest_entries` 行数（亦等于 `Manifest v4.total_entry_count`） |
| `case_shard_count` | BIGINT | NOT NULL DEFAULT 0，等于 `jsonb_array_length(case_shards_json)`（`4.0` 下为该版非空病例分片数） |
| `case_shards_json` | JSONB | NOT NULL DEFAULT `'[]'`，保存 `Manifest v4` 按 `case_id` 排序的 `CaseShardRef[]`（每项对应内容寻址于 `file_objects` 的不可变 `CaseShard v1` 原文） |
| `created_at` | TIMESTAMPTZ | NOT NULL |

一个 Commit 只能有一个 `manifests` 行，因此 `commit_id` 唯一约束是 1:1 关系的实际保证；不允许用 `commit_id` 充当主键，以免后续版本需要多 Manifest 时无法平滑扩展。

`manifests` 必须自带 Manifest v3 的全部顶层字段，否则“Manifest 只由 `manifests` 和 `manifest_entries` 重建”不成立。`dataset_id` 和 `parent_commit_id` 是从 `dataset_commits` 复制并冻结的副本，写入后不可修改，其一致性规则为：

1. `manifests.dataset_id`、`manifests.parent_commit_id` 必须与对应 `dataset_commits` 行逐值相等，使用 `IS NOT DISTINCT FROM` 语义比较，以覆盖根版本两侧同为 NULL 的情形；
2. 该比较由 Commit 事务内的触发器或等价校验实现；仅在服务层校验不足，因为迁移、导入工具和人工修数都会绕过服务层；
3. 复合外键 `(dataset_id, parent_commit_id) REFERENCES dataset_commits(dataset_id, id)` 可额外防止跨数据集父版本，`parent_commit_id` 为 NULL 时按 MATCH SIMPLE 自动跳过；
4. 不允许在 Manifest 构建时临时读取 `dataset_commits` 来补齐顶层字段：`COMMITTED` 之后的重建只能读 `manifests` 与 `manifest_entries`；
5. `parent_manifest_digest` 在 Commit 事务内从父 Commit 的 `manifests.manifest_digest` 复制，由复合外键 `(parent_commit_id, parent_manifest_digest) REFERENCES manifests(commit_id, manifest_digest)` 保证指向真实的父 Manifest（`manifests` 侧提供 `UNIQUE (commit_id, manifest_digest)`；根版本两列同为 NULL，按 MATCH SIMPLE 跳过），并以 `CHECK ((parent_commit_id IS NULL) = (parent_manifest_digest IS NULL))` 禁止只填一列。父 Manifest 必须先于子 Manifest 写入，这与 Commit 只能基于已提交父版本的规则一致。

`manifest_entries` 关键字段（主键为 `(manifest_id, object_id)`，与 `commit_items` 的复合主键风格一致，不引入额外代理键）：

| 字段 | 类型 | 约束与说明 |
|---|---|---|
| `manifest_id` | UUID | NOT NULL，外键 `REFERENCES manifests(id) ON DELETE RESTRICT` |
| `object_id` | UUID | NOT NULL，同一 Manifest 内唯一 |
| `case_id` | VARCHAR | NOT NULL，冻结的脱敏病例编码 |
| `role` | VARCHAR | NOT NULL，与 `commit_items.role` 一致 |
| `format` | VARCHAR | NOT NULL，Manifest v3 允许值之一 |
| `relative_path` | TEXT | NOT NULL，同一 Manifest 内唯一 |
| `file_object_id` | UUID | NOT NULL，外键引用 `file_objects(id)` |
| `size_bytes` | BIGINT | NOT NULL，Commit 时从 `file_objects` 复制 |
| `sha256` | CHAR(64) | NOT NULL，Commit 时从 `file_objects` 复制 |
| `metadata_digest` | CHAR(64) | NOT NULL |
| `semantic_metadata_digest` | CHAR(64) | NULL，仅非 DICOM/NIfTI 条目为空 |
| `leaf_hash` | CHAR(64) | NULL，持久化时写入，可按需重算 |

`manifest_entries` 不包含 BLAKE3。这样 BLAKE3 的结果不会影响 `manifest_digest`、Merkle Root 或 ReleaseCommitment。`file_object_id` 和 `leaf_hash` 是数据库内部字段，不进入 Manifest JSON 或 Merkle 叶子的规范字节；规范文件条目只包含第 6 节列出的九个字段。

`manifest_entries` 是 Manifest JSON 的唯一物化来源，也是跨语言实现的唯一输入：

1. `case_id`、`role`、`format`、`relative_path`、`metadata_digest`、`semantic_metadata_digest` 在 Commit 事务内由 `commit_items` 的冻结快照写入；
2. `size_bytes` 和 `sha256` 在同一个 Commit 事务内从对应 `file_objects` 复制并复核，Manifest 构建器不得在构建时再读 `file_objects`，以免 File Object 被误改后产生第二套摘要；
3. `leaf_hash` 允许在 Commit 时一并写入，也允许按需重算，但不得影响 `manifest_digest`；
4. 约束为 `manifest_entries(manifest_id, object_id)` 唯一且 `manifest_entries(manifest_id, relative_path)` 唯一；
5. `manifests.entry_count` 必须等于该 `manifest_id` 的行数，Merkle 叶子数量也必须与之相等；`entry_count = 0` 的版本合法，此时 `files` 为空数组并使用 [Merkle v1 空树根](./06-merkle-tree-specification.md#71-空树)，但不得用空数组代替加载失败或权限过滤后的结果。

Manifest Digest 必须能够仅由 `manifests` 和 `manifest_entries` 两张表重建，不依赖 `dataset_commits`、`subjects`、`studies`、`series`、`image_instances` 或 Orthanc 的当前状态。顶层字段的来源固定为：

| Manifest v3 顶层字段 | 唯一来源列 |
|---|---|
| `manifest_schema_version` | `manifests.manifest_schema_version` |
| `merkle_schema_version` | `manifests.merkle_schema_version` |
| `canonicalization_scheme` | `manifests.canonicalization_scheme` |
| `dataset_id` | `manifests.dataset_id` |
| `commit_id` | `manifests.commit_id` |
| `parent_commit_id` | `manifests.parent_commit_id`（根版本为 NULL） |
| `parent_manifest_digest` | `manifests.parent_manifest_digest`（根版本为 NULL） |
| `changeset_digest` | `manifests.changeset_digest` |
| `hash_algorithm` | `manifests.hash_algorithm` |
| `files` | `manifest_entries` 的九个规范字段，按 `object_id` 排序 |

`dataset_commits` 只保存同一批摘要的冗余副本用于状态判断和查询，不参与 Manifest 重建；因此重建结果只由 `manifests` 决定，副本被错误修改时会被一致性校验和验证流程发现。

### 4.15 `dataset_refs`

Dataset Ref 保存数据集内 main 或 WORK 分支的当前头。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | Ref 主键 |
| `dataset_id` | UUID | 数据集 |
| `name` | VARCHAR | 数据集内唯一，MAIN 使用 `main`，WORK 使用用途分支名称 |
| `kind` | VARCHAR | MAIN 或 WORK |
| `state` | VARCHAR | ACTIVE 或 ARCHIVED |
| `target_commit_id` | UUID/NULL | 当前指向的同数据集 COMMITTED Commit，仅尚无 Commit 的 main 可空 |
| `fork_commit_id`、`fork_manifest_digest` | UUID/NULL、CHAR(64)/NULL | WORK 固定基点及其 Manifest 摘要 |
| `origin_ref_id`、`origin_head_commit_id`、`origin_ref_lock_version` | UUID/NULL、UUID/NULL、BIGINT/NULL | WORK 创建时固定观察到的来源 Ref、头和锁版本 |
| `purpose` | TEXT | 用途说明 |
| `created_by`、`created_at` | UUID、TIMESTAMPTZ | 创建者及创建时间 |
| `archived_by`、`archived_at` | UUID/NULL、TIMESTAMPTZ/NULL | WORK 归档者及归档时间 |
| `updated_by` | UUID | 最后更新者 |
| `lock_version` | BIGINT | 乐观并发版本 |
| `updated_at` | TIMESTAMPTZ | 更新时间 |

`dataset_refs(dataset_id, target_commit_id)` 通过复合外键引用 `dataset_commits(dataset_id, id)`，引用不能跨数据集。

每个数据集创建时建立唯一 main，头为空且锁版本为 0。根提交以 CAS 推进 main。WORK Ref 从固定基点创建，推进时比较目标 Ref 的预期头和锁版本，细则见 §12.7。

分支请求保存来源、基点、请求摘要及结果 Ref。新增请求同时保存原始分支名称和用途，终态冻结。编号由全库 `dataset_commit_number_seq` 分配，事务回滚和跨数据集写入均可能令局部编号跳跃，历史顺序按父指针读取。

### 4.16 `derived_indexes`

Derived Index 保存可重建的查询加速数据。`OBJECT_HISTORY`、`CASE_HISTORY` 采用父索引递归派生；`DIFF`、`STATS` 暂保留独立快照构建。此扩展只改变派生层，不进入 Manifest v3、Merkle v1 或 ReleaseCommitment。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | 主键 |
| `dataset_id` | UUID | 数据集 |
| `commit_id` | UUID | 来源 Commit |
| `index_type` | VARCHAR | `OBJECT_HISTORY`、`CASE_HISTORY`、`DIFF`、`STATS` |
| `source_manifest_digest` | CHAR(64) | 来源 Manifest Digest |
| `source_changeset_digest` | CHAR(64) | 来源 Manifest v3 内绑定的 Changeset Digest |
| `against_manifest_digest` | CHAR(64)/NULL | Diff 另一侧摘要；其他类型为 NULL |
| `builder_version` | VARCHAR | 构建器版本，与来源摘要和类型共同构成缓存身份 |
| `parent_index_digest` | CHAR(64)/NULL | 历史索引的直接父索引身份；根 Commit 及独立快照类型为 NULL |
| `payload_digest` | CHAR(64)/NULL | 规范索引载荷字节的 SHA-256；READY 时非空 |
| `index_digest` | CHAR(64)/NULL | 下述索引描述对象的 SHA-256；READY 时非空且唯一 |
| `build_mode` | VARCHAR | `INCREMENTAL`、`FULL_REBUILD`、`FULL_SNAPSHOT`，只用于观测，不参与摘要 |
| `status` | VARCHAR | `BUILDING`、`READY`、`STALE`、`FAILED` |
| `payload_object_id` | UUID/NULL | 外键引用 `file_objects(id)`；READY 时为不可变载荷对象 |
| `built_at` | TIMESTAMPTZ | 构建时间 |

索引的逻辑查找键仍为 `(dataset_id, source_manifest_digest, index_type, builder_version, against_manifest_digest)`；摘要身份另外绑定父索引和载荷。禁止靠修改查找键掩盖同输入、同构建器却产生不同摘要的非确定性故障。

### 4.16.1 递归语义与载荷摘要链

对同一 `index_type`、`builder_version`，令 `C` 为已成功提交的 Commit、`P` 为其直接父 Commit：

```text
index(root) = apply(empty_index, changeset(root))
index(C)    = apply(index(P), changeset(C))
payload_digest = SHA256(canonical_payload_bytes)
index_digest   = SHA256(JCS(index_descriptor))
```

`index_descriptor` 固定包含 `index_schema_version = "1.0"`、`dataset_id`、`source_manifest_digest`、`source_changeset_digest`、`index_type`、`builder_version`、`against_manifest_digest`、`parent_index_digest`、`payload_digest`，所有字段显式出现。构建时间、数据库 UUID、存储位置、调度方式和 `build_mode` 不参与摘要。`parent_index_digest` 递归承诺父描述对象及其 `payload_digest`，形成可检查的载荷摘要链；它不构成新的链上可信承诺。

1. 历史索引载荷使用构建器版本固定的 JCS 格式与事件排序，保存本次变化的事件及父索引引用所需的查询数据；未变历史通过不可变父载荷共享，不重新复制全部历史数组。载荷字节的摘要必须等于 `file_objects.sha256`。
2. `OBJECT_HISTORY` 为每个变化对象追加事件，保留删除记录；`CASE_HISTORY` 根据完整 `before_state`/`after_state` 的病例归属追加事件，跨病例移动须覆盖旧、新病例，二者相同时去重。路径、纯元数据修改和恢复同样产生历史事件。单父历史中的无变化恢复可以产生空增量载荷，但仍绑定本次 Commit 和父索引。
3. 非根历史索引的父摘要必须指向同数据集、同类型、同构建器的**直接父 Commit** 索引，且该父索引来源摘要等于本次 Manifest 的 `parent_manifest_digest`。仅凭某个 READY 索引存在，不能将它用作任意后继的父索引。
   精确定义为 `child.parent_index_digest = parent.index_digest`；不得填入 `parent.payload_digest` 或 `parent.source_manifest_digest`。
4. `FULL_REBUILD` 从根 Changeset 开始递归执行同一构建规则，不能仅扫描当前 Manifest 来推导已经删除的对象或历史事件；给定相同链和构建器，其最终事件、载荷摘要和索引摘要必须与 `INCREMENTAL` 相同。全量重建的起点和校验强度见 04 E1a。
5. `DIFF` 绑定双方 Manifest，`STATS` 绑定来源 Manifest，二者使用 `FULL_SNAPSHOT`、`parent_index_digest = NULL`，不宣称递归更新。以后启用新的表示或检查点策略须提升 `builder_version`；新增服务端索引类型不要求客户端了解内部载荷。

### 4.16.2 构建、失效和成本边界

构建可在 Commit 成功后主动异步执行（eager），也可由首次查询触发（lazy）；均不进入 Commit 最终事务。只有 READY 且来源、父身份、构建器与载荷校验匹配的索引可用。父索引缺失、损坏或版本不匹配时，从最近可验证的同构建器祖先逐步重建；无可用祖先则从根重建，不静默回退为不完整历史。`parent_index_digest` 是可重建对象的逻辑引用，不设阻止缓存回收的强外键；查询遇到被回收的依赖必须补建，不能返回部分结果冒充完整结果。

READY 载荷和摘要不可原地覆盖，失败重建保留诊断信息。索引失效不改写 Commit，历史索引按来源摘要复用。并发构建同一逻辑键时只发布一个 READY 结果，其他任务必须核对摘要相同。数据库可缓存索引描述对象，但必须能按固定字段重算它。

父索引已验证且可复用时，增量构建只处理本次变化事件与必要查询结构；若实现仍复制或哈希完整历史载荷，其成本仍随历史规模增长，不能称为增量收益。根索引、冷启动补建、父链校验、长链查询以及可选压实分别计时。统一使用 04 §9.1 的符号：`N_t` 为当前成员数，`N_0` 为根成员数，`H` 为根之后的提交数。历史事件索引从零构建受 `N_0 + ΣΔ` 影响；若同时逐版读取/核验完整清单，另计 `ΣN_t` 项，不能笼统写成每次 O(Δ)。

### 4.17 `release_records`

Release Record 表示 Dataset Commit 已经或正在进行链上正式发布。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | Release Record 主键 |
| `release_request_id` | UUID | NOT NULL，UNIQUE，与下方身份列一起构成复合外键，指向 `release_requests(id, dataset_id, commit_id, publisher_address, requested_by_user_id)` |
| `dataset_id` | UUID | NOT NULL，与 `commit_id` 一起通过复合外键引用 `dataset_commits(dataset_id, id)`，因此必须等于该 Commit 的 `dataset_id` |
| `commit_id` | UUID | NOT NULL，被发布的 Dataset Commit，同时受上述复合外键约束；部分唯一 `UNIQUE (commit_id) WHERE status <> 'FAILED'`，同一 Commit 至多一条非 `FAILED` 记录（见规则 12） |
| `publisher_address` | CHAR(42) | 服务端配置的机构发布钱包，小写地址 |
| `published_by_user_id` | UUID | 实际发起发布的平台用户 |
| `commitment_digest` | CHAR(64) | ReleaseCommitment 摘要，核验通过前可为空；写入后 UNIQUE 且不可修改 |
| `chain_anchor_id` | UUID | 允许 NULL，UNIQUE，复合外键引用 `chain_anchors`（见下方规则 6）；生成 Chain Anchor 后才回填 |
| `status` | VARCHAR | `PENDING`、`VERIFYING`、`READY_TO_ANCHOR`、`ANCHORING`、`RETRYABLE`、`RELEASED`、`FAILED`、`RECONCILE_FAILED`、`ABANDONED` |
| `created_at` | TIMESTAMPTZ | 请求时间 |
| `released_at` | TIMESTAMPTZ | 正式发布时间，未完成时为空 |

关联与空值规则：

1. `release_request_id` 是 Release 主链的实际关联键，`release_records(release_request_id)` 唯一，保证“一次请求对应一条记录”；`release_requests` 与 `release_records` 的 `commit_id` 均为部分唯一（排除 `FAILED`），保证同一 Commit 同一时刻至多一次进行中或已完成的发布；
2. 身份快照由复合外键强制一致：`release_records(release_request_id, dataset_id, commit_id, publisher_address, published_by_user_id)` 引用 `release_requests(id, dataset_id, commit_id, publisher_address, requested_by_user_id)`。一条外键同时保证四件事：同一数据集、同一 Commit、同一机构发布钱包、链下实际操作者与请求发起人一致；
3. `dataset_id` 与 `commit_id` 再通过 `(dataset_id, commit_id) REFERENCES dataset_commits(dataset_id, id)` 绑定到真实版本，防止“请求与记录互相一致但都指向错误数据集”；
4. `commit_id` 仍是便于查询的冗余列，与请求的一致性由第 2 条外键保证，不再依赖触发器；
5. `chain_anchor_id` 初始为 NULL：Release Record 在请求事务中就会创建，而 Chain Anchor 必须在文件复核与 ReleaseCommitment 冻结之后才创建，避免提前构造未完成的链上记录；
6. 状态进入 `READY_TO_ANCHOR` 或 `ANCHORING` 时必须已创建 Chain Anchor 并回填 `chain_anchor_id`；`RELEASED` 时该列不得为 NULL；
7. 反向不设 `chain_anchors.release_record_id` 外键，避免两表循环依赖；链上锚定通过 `release_records.chain_anchor_id` 单向关联；
8. `chain_anchor_id` 必须是 UNIQUE 列，保证一个 Chain Anchor 不会被多个 Release Record 引用；
9. 跨表一致性使用复合外键而不是仅靠 `id` 外键：`chain_anchors` 提供 `UNIQUE (id, dataset_id, commit_id, commitment_digest, publisher_address)`，`release_records` 以 `(chain_anchor_id, dataset_id, commit_id, commitment_digest, publisher_address)` 引用该唯一键。这样数据库层直接保证“同一 Commit、同一承诺摘要、同一机构地址”，不需要额外触发器；
10. 复合外键按 MATCH SIMPLE 语义工作：`chain_anchor_id` 为 NULL 时整条外键跳过；一旦回填 `chain_anchor_id`，则要求 `commitment_digest` 同时非空，由 `CHECK ((chain_anchor_id IS NULL) OR (commitment_digest IS NOT NULL))` 保证；
11. 若目标数据库或迁移工具无法声明五列复合外键，必须用触发器实现同一组比较（`dataset_id`、`commit_id`、`commitment_digest`、`publisher_address` 四项全部相等），语义不得减少；
12. `CHECK ((status <> 'FAILED') OR (chain_anchor_id IS NULL AND commitment_digest IS NULL))`：Release Record 只能在创建 Chain Anchor 之前进入 `FAILED`，因此 `FAILED` 记录不持有承诺摘要和锚定。重新发起时生成的承诺与旧记录不冲突，`commitment_digest`、`chain_anchor_id` 的 UNIQUE 约束保持不变。

由于 Release Record 在请求事务内创建，`published_by_user_id` 与 `requested_by_user_id` 必然指向同一用户；后续自动重试不会改变这两个字段，因此“链下实际操作者”指发起本次 Release 请求的人，不是重试的执行者。`FAILED` 后重新发起属于新的请求，由新请求记录其发起人。重试者只记录在 `audit_events` 和 `chain_transactions` 的提交上下文中。

每个 Dataset Commit 同一时刻最多有一条非 `FAILED` 的 Release Record，最终最多一条 `RELEASED`；`FAILED` 记录作为失败历史保留，不改写、不复用。每次请求创建时固定机构 publisher 和实际操作者；只有 Release 复核通过后才生成并冻结 ReleaseCommitment。承诺一旦写入便不得修改，后续交易重试复用同一承诺并追加 `chain_transactions`。状态字段和交易尝试可以随工作流推进，但已冻结的承诺字段不可变。

### 4.18 `hash_benchmark_runs` 和 `hash_benchmark_results`

性能实验使用独立表保存，不改变正式版本摘要。

`hash_benchmark_runs` 记录一次实验：

- `id`
- `algorithm`：`SHA-256` 或 `BLAKE3`
- `implementation`：`PYTHON_HASHLIB`、`CSHARP_PIPELINES` 或 `RUST_C_ABI_RAYON`
- `parallelism`
- `file_count`
- `total_bytes`
- `io_time_ms`
- `hash_time_ms`
- `total_time_ms`
- `cpu_time_ms`
- `peak_memory_bytes`
- `environment_digest`
- `created_at`

`hash_benchmark_results` 记录文件级样本：

- `run_id`
- `file_object_id`
- `size_bytes`
- `digest`
- `elapsed_ms`

性能实验表可以保存 BLAKE3 摘要，但这些摘要不参与正式 Manifest、Merkle Tree 或 ReleaseCommitment。

### 4.19 `storage_objects` 和对象存储不可变规则

`storage_objects` 保存对象存储层的实际位置和校验信息：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | 主键 |
| `file_object_id` | UUID | 对应物理文件对象 |
| `bucket` | VARCHAR | S3 Bucket |
| `object_key` | TEXT | 不可变对象键 |
| `etag` | VARCHAR | 存储服务返回的校验标识 |
| `storage_version_id` | VARCHAR | S3 对象版本号，可为空 |
| `checksum_sha256` | CHAR(64) | 对象存储层 SHA-256 |
| `retention_until` | TIMESTAMPTZ | 保留期限，可为空 |
| `created_at` | TIMESTAMPTZ | 创建时间 |

对象存储规则：

1. 上传先进入临时前缀，例如 `staging/{upload_id}`；
2. 记录适用的去标识配置及检查结论，文件校验和导入要求满足后写入不可变键 `objects/{file_object_id}`；
3. 已存在的 `object_key` 不允许覆盖；
4. 发布后的对象不允许删除、替换或原地重命名；
5. 需要修改内容时创建新的 `file_object_id` 和新的对象键；
6. 优先启用 S3 Versioning、Object Lock 或等效 WORM 策略；
7. 数据库只记录对象位置和摘要，不把对象存储 ETag 当作唯一内容哈希；
8. 删除操作只能标记逻辑归档，不能删除已发布版本引用的物理对象。

### 4.20 `audit_events`

审计事件采用追加写入：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | 主键 |
| `actor_user_id` | UUID | 平台操作者 |
| `action` | VARCHAR | 操作类型 |
| `resource_type` | VARCHAR | 资源类型 |
| `resource_id` | UUID | 资源身份 |
| `before_json` | JSONB | 修改前状态，可为空 |
| `after_json` | JSONB | 修改后状态，可为空 |
| `request_id` | UUID | API 请求身份 |
| `created_at` | TIMESTAMPTZ | 操作时间 |

普通业务用户没有更新和删除 `audit_events` 的权限。

### 4.21 `commit_requests`

请求与不可变 Commit 分开；失败请求不产生可见 Commit。

| 字段 | 类型 | 说明 |
|---|---|---|
| id | UUID | 请求主键 |
| dataset_id、workspace_id | UUID | 同数据集工作区，复合外键校验 |
| requested_by_user_id | UUID | 认证用户，与 Changeset author_id 一致 |
| idempotency_key | TEXT | 唯一范围为 dataset_id、requested_by_user_id、key |
| request_digest | CHAR(64) | 规范请求体与认证用户摘要；同键异载荷拒绝 |
| request_digest_version | SMALLINT | 分支迁移前已有请求标为 1，保留其原始键和摘要。新增请求固定为 2，摘要覆盖工作区绑定的 target_ref_id。版本在写入后冻结。 |
| workspace_lock_version | BIGINT | 请求指定的工作区修订号 |
| target_ref_id | UUID | 与 Workspace 一致且不可替换的同数据集目标 Ref |
| expected_ref_target | UUID/NULL | 冻结的预期目标 Ref 头，非空时为同数据集外键 |
| expected_ref_lock_version | BIGINT | 冻结的预期 Ref 版本 |
| staging_digest | CHAR(64) | 选中规范变化项按 object_id 排序后的 SHA256(JCS(items)) |
| candidate_commit_uuid | UUID | 预分配结果身份，尚未落库时不是外键 |
| authored_at | TIMESTAMPTZ | 首次接受请求时固定，重试复用 |
| prepared_payload_object_id | UUID/NULL | 不可变候选快照及剩余编辑，引用 file_objects |
| commit_id | UUID/NULL | 成功后引用 dataset_commits，等于 candidate_commit_uuid |
| status | VARCHAR | PENDING、PREPARING、READY、COMMITTED、FAILED |
| error_code | VARCHAR/NULL | 终态失败原因 |
| created_at、updated_at | TIMESTAMPTZ | 请求处理时间 |

同键同载荷返回同一请求及最终结果，包括工作区已推进后的正常重试。失败请求保留；修改输入或 refresh 后使用新键。基础设施中断在非终态续跑，复用候选 UUID、authored_at、冻结输入；确认冲突或数据错误才置 FAILED 并释放工作区。详见 §12.4。

### 4.22 `idempotency_records`、`export_jobs` 和 `evidence_build_jobs`

D-085 新增三张非协议运维/任务表，承载通用 HTTP 写接口幂等与异步作业持久化，不进入任何冻结摘要协议：

1. **`idempotency_records`**：用于没有专用请求表的 `POST`/`PATCH`/`DELETE` 写端点。字段为 `id`（PK）、`actor_user_id`（FK `users`）、`method`（`POST`/`PATCH`/`DELETE`）、`route_key`、`idempotency_key`、`request_digest`（`sha256_hex`）、`status_code`、`response_json`（JSONB）、`resource_id`（可空 UUID）、`created_at`。约束 `UNIQUE(actor_user_id, method, route_key, idempotency_key)`；插入后由 `freeze_idempotency` 触发器只追加冻结（禁止更新/删除）。
2. **`export_jobs`**：持久化按需导出作业。字段为 `id`（PK）、`dataset_id`、`commit_id`、`manifest_digest`、`requested_by_user_id`（FK `users`）、`idempotency_key`、`request_digest`、`object_ids_json`（JSONB）、`subset_manifest_digest`、`status`（`PENDING`/`RUNNING`/`COMPLETED`/`FAILED`）、`artifact_file_object_id`（可空 FK `file_objects`）、`error_code`、`workflow_id`、`created_at`、`updated_at`。约束 `UNIQUE(dataset_id, requested_by_user_id, idempotency_key)`，复合外键绑定 `(dataset_id, commit_id) → dataset_commits` 与 `(commit_id, manifest_digest) → manifests`，由 `export_job_guard` 触发器冻结终态与 `workflow_id`。
3. **`evidence_build_jobs`**：持久化版本证据包构建与实验登记前置核验作业。字段为 `id`（PK）、`dataset_id`、`commit_id`、`expected_manifest_digest`、`requested_by_user_id`（FK `users`）、`status`（`PENDING`/`RUNNING`/`COMPLETED`/`FAILED`）、`evidence_bundle_object_id`、`evidence_bundle_digest`、`evidence_verification_id`（可空 FK `verification_records`）、`error_code`、`workflow_id`、`created_at`、`updated_at`。复合外键绑定 `(dataset_id, commit_id) → dataset_commits`、`(commit_id, expected_manifest_digest) → manifests` 与 `(evidence_bundle_object_id, evidence_bundle_digest) → file_objects(id, sha256)`，由 `evidence_build_job_guard` 触发器冻结终态与 `workflow_id`，并由部分唯一索引 `evidence_build_jobs_one_active(commit_id, expected_manifest_digest) WHERE status IN ('PENDING','RUNNING')`（D-089）防止并发重复构建同一证据包。

## 5. Commit、Release 和 Chain Anchor 状态机

```text
Commit Request：
PENDING → PREPARING → READY → COMMITTED
前三种非终态 → FAILED（确认冲突或数据错误）
最终成功事务才写入 Dataset Commit（COMMITTED）并推进目标 Ref
失败不写入 Dataset Commit，保留 Workspace 和 Staging

Release Request：
PENDING → RUNNING → CONFIRMED
              ↕
          RETRYABLE
RUNNING → FAILED
RUNNING / RETRYABLE / CONFIRMED → RECONCILE_FAILED（与 Anchor/Record 同事务同步）
RUNNING / RETRYABLE → ABANDONED（与 Anchor/Record 同事务终结）

Release Record：
PENDING → VERIFYING → READY_TO_ANCHOR → ANCHORING → RELEASED
   上述任一未完成状态 → RETRYABLE → 最近可重入阶段
   PENDING / VERIFYING，或尚未创建 Chain Anchor 的 RETRYABLE → FAILED
   READY_TO_ANCHOR / ANCHORING / RETRYABLE / RELEASED → RECONCILE_FAILED（与 Anchor/Request 同事务同步）
   READY_TO_ANCHOR / ANCHORING / RETRYABLE → ABANDONED（已有 Anchor 且满足人工终结条件）

Chain Anchor：
PENDING → SUBMITTED → CONFIRMED
PENDING / SUBMITTED / CONFIRMED → RECONCILE_FAILED（已观察到确认锚定但对账不一致，与 Record/Request 同事务同步）
PENDING / SUBMITTED → ABANDONED（人工确认永久终结，条件见 03 §5）
```

可重试基础设施故障使用 `RETRYABLE`；完整性核验或规范校验失败使用 `FAILED`；已确认锚定的对账异常使用 `RECONCILE_FAILED`。`chain_transactions.receipt_status` 独立保存单次交易尝试，不与上述业务状态混用。Release 重试不得修改 Dataset Commit、Changeset、Manifest、Manifest Digest 或 Merkle Root。

**失败后重新发布与 `RECONCILE_FAILED` 原子传播**：`FAILED` 是单次发布尝试的终态，不是 Commit 的终态。Release Record 只在 Chain Anchor 创建之前进入 `FAILED`；Chain Anchor 创建之后的故障按 `RETRYABLE` 处理，对账异常则由同一数据库事务原子地将 `chain_anchors`、`release_records` 与 `release_requests` 同步置为终态 `RECONCILE_FAILED`（包括从 `CONFIRMED`/`RELEASED` 事后发现对账异常的迁移，完整保留已冻结的 `anchored_at`/`released_at`、承诺和交易历史，且仍占据 `WHERE status <> 'FAILED'` 唯一槽位，转入人工复核而不允许静默重发）。这样划分的原因是：承诺一旦冻结并写入锚定记录，合约的 `commitmentByDatasetCommit` 已保证一个 Commit 只锚定一个承诺，重新发起没有意义。Release Request 与 Release Record 在同一事务内一起进入 `FAILED`。排除故障后，用户使用新的 `Idempotency-Key` 对同一 Commit 重新发起：系统创建新的 Release Request 和 Release Record，旧的 `FAILED` 行原样保留。两表 `commit_id` 上的部分唯一索引（`WHERE status <> 'FAILED'`）保证同一 Commit 同一时刻至多一次进行中或已完成的发布；已有非 `FAILED` 请求时再次发起返回 `409 INVALID_STATE_TRANSITION`，`details` 中给出现有 `release_request_id`。

从历史 Commit 恢复时，按请求明确指定的目标 Ref、预期目标头和锁版本创建 Workspace，并计算从该头到历史状态的变化。base_commit_id 记录目标 Ref 当前头，restored_from_commit_id 记录历史来源，来源摘要同时冻结。来源须在 §12.7 定义的祖先区间内。默认将恢复差异全部暂存，允许继续编辑。

例如当前 V3 恢复 V1，生成 V4 的父节点为 V3、恢复来源为 V1。未追加编辑时 V4 的状态与 V1 一致；追加编辑后保留恢复来源，但不宣称内容相同。若目标 Ref 已移动，恢复提交返回 REF_MOVED，须以目标 Ref 的新头重新创建恢复工作区；首版禁止自动 refresh 恢复工作区，防止漏掉期间新增成员。

恢复产生的新 Commit 使用新的 `commit_id` 和父版本关系，这些顶层字段和 Changeset Digest 参与 Manifest Digest。因此，恢复一致性只要求文件 SHA-256、Manifest 文件条目和 Merkle Root 与目标历史版本一致；新 Commit 的 Manifest Digest 必须根据新版本身份重新计算，不要求与原 Manifest Digest 相同。

恢复验证的固定检查项：

1. 每个 `object_id` 的 `sha256` 与 `size_bytes` 与目标历史版本一致；
2. Manifest 文件条目的九个规范字段逐项一致（不含 `file_object_id`、`leaf_hash` 等内部字段）；
3. Merkle Root 一致；
4. 新 Commit 的 Manifest Digest 按全部 v3 字段重新计算，包含新的版本身份、父摘要和 changeset_digest，并作为新版本的权威摘要写入 dataset_commits 和 manifests。

第 4 项与第 3 项并不矛盾：[Manifest v3 测试向量](./fixtures/archive-v3/manifest-v3-test-vectors.json)中的 root 与 restore 条目相同，Merkle Root 相同而 Manifest Digest 不同。

### 5.1 永久放弃 ABANDONED

`ABANDONED` 是 Release Request、Release Record 和 Chain Anchor 的同步终态，适用于已经冻结承诺、尚无成功锚定且决定停止发布的情况。它保留承诺、交易尝试及审计历史；不是交易回执状态。进入条件全部满足才允许执行：

1. 管理员明确提交 `reason`、`expected_status`（及可选 `operator_notes`）发起放弃请求；服务端锁定请求/记录/锚定、关闭签名服务对应栅栏并暂停重试，随后由服务端自行汇总本地/数据库/链上全部尝试并生成持久化不可变放弃证据（不由调用方预上传或伪造证据对象）。Worker 使用该记录的状态作为签名前/广播前的栅栏。签名服务的每个 nonce 与已签交易必须先登记后交付，不能存在未登记的在途签名。
2. 独立读取已固定信任根对应的链状态，确认目标 Commit 尚无成功锚定。已确认但对账异常走 RECONCILE_FAILED，不得放弃掩盖历史。
3. 逐项覆盖全部已签/已广播尝试：从未签名且发送栅栏已关闭，或者相应 nonce 已被最终确认的回滚交易/其他替换交易消耗，并提供区块、回执及交易身份。仅本地 mempool 消失、RPC 超时、重试耗尽或钱包余额不足都不证明未来不能落链；无法证明时继续保持可恢复状态并人工排查。
4. 一个数据库事务将三行置 ABANDONED，在 chain_anchors 保存放弃人、时间、原因和结构化证据，并追加 audit_events。已 ABANDONED 重复请求返回同一结果，禁止恢复成进行中，也禁止 FinalizeReleaseActivity 越过终态。

`WHERE status <> 'FAILED'` 的部分唯一索引保持不变，ABANDONED 仍占用该 Commit 的发布身份，因此**同一 Commit 放弃后不允许重新发起**。需要再次发布时，以所选目标 Ref 当前头为父生成新 Commit（可使用相同文件内容），使用新承诺。该规则避免晚到交易与新承诺竞争；前锚定 FAILED 仍按 D-052 允许同 Commit 新请求。未确认且未满足放弃条件时，Release 始终不能标 RELEASED。

## 6. Manifest 规范

Manifest 是数据集版本的标准化文件清单，必须是确定性的。现行规范为 Manifest v3，结构如下：

```json
{
  "manifest_schema_version": "3.0",
  "merkle_schema_version": "1.0",
  "canonicalization_scheme": "RFC8785-JCS",
  "dataset_id": "...",
  "commit_id": "...",
  "parent_commit_id": "...",
  "parent_manifest_digest": "...",
  "changeset_digest": "...",
  "hash_algorithm": "SHA-256",
  "files": [
    {
      "object_id": "...",
      "case_id": "...",
      "role": "image",
      "format": "DICOM",
      "relative_path": "dicom/study-001/series-001/image-001.dcm",
      "size_bytes": 123456,
      "sha256": "...",
      "metadata_digest": "...",
      "semantic_metadata_digest": "..."
    }
  ]
}
```

规范化要求：

- 所有字符串使用 UTF-8；
- 路径使用统一分隔符和大小写规则；
- `files` 按 `object_id` 的规范字节序排序；
- 使用 RFC 8785 JSON Canonicalization Scheme（JCS）进行确定性序列化；
- 禁止浮点数和孤立 Unicode 代理项；整数限制在 ±(2^53−1)，文件大小为非负安全整数；JCS 键按 UTF-16 码元排序，不能用默认 Unicode 码点排序替代；
- 摘要统一使用小写十六进制字符串；
- 字段缺失和空值规则固定；
- `canonicalization_scheme` 固定记录 `RFC8785-JCS`；
- `manifest_schema_version` 和 `merkle_schema_version` 必须显式记录。

正式 Manifest 的 `hash_algorithm` 固定为 `SHA-256`。`object_id` 是稳定逻辑对象身份，不能由路径临时生成。路径变化时，`object_id` 保持不变，系统将其识别为 `MOVED`。

### 6.1 Manifest 字段和编码约束

Manifest v3 的字段必须全部出现，字段顺序由 JCS 决定，不依赖源代码中的声明顺序：

| 字段 | 类型 | 约束 |
|---|---|---|
| `manifest_schema_version` | string | 固定为 `"3.0"` |
| `merkle_schema_version` | string | 固定为 `"1.0"` |
| `canonicalization_scheme` | string | 固定为 `"RFC8785-JCS"` |
| `dataset_id` | string | 小写规范 UUID |
| `commit_id` | string | 小写规范 UUID |
| `parent_commit_id` | string/null | 根版本为 `null` |
| `parent_manifest_digest` | string/null | 父 Commit 的 `manifest_digest`，64 位小写十六进制；根版本为 `null`，且必须与 `parent_commit_id` 同为 `null` 或同非 `null` |
| `changeset_digest` | string | 对应 Changeset v1 的 SHA-256，64 位小写十六进制 |
| `hash_algorithm` | string | 固定为 `"SHA-256"` |
| `files` | array | 按 `object_id` 排序，不得为空值占位 |

文件条目字段必须全部出现：

| 字段 | 类型 | 约束 |
|---|---|---|
| `object_id` | string | 稳定逻辑对象 UUID，版本内唯一 |
| `case_id` | string | 脱敏病例编码 |
| `role` | string | `image`、`annotation`、`metadata` 或 `other` |
| `format` | string | `DICOM`、`NIfTI`、`JSON`、`CSV`、`PNG`、`OTHER` |
| `relative_path` | string | 规范化相对路径 |
| `size_bytes` | integer | 大于等于 0，不使用浮点数 |
| `sha256` | string | 64 位小写十六进制 |
| `metadata_digest` | string | 64 位小写十六进制 |
| `semantic_metadata_digest` | string/null | 64 位小写十六进制或 JSON `null` |

不允许省略字段、增加未定义字段、使用浮点数、使用大写摘要字符或将 BLAKE3 写入正式 Manifest。

路径规范：

- 使用 `/` 作为分隔符；
- 使用 Unicode NFC 规范化；
- 不允许开头 `/`、盘符、任意冒号、NUL、`..`、`.`、重复分隔符和反斜杠；
- 路径区分大小写；
- 路径只作为版本内展示和定位字段，不能替代 `object_id`。

### 6.2 领域对象到 Manifest 的确定映射

Manifest 构建器只能使用 `manifests` 和 `manifest_entries` 的冻结快照，不得临时读取可变的 subject、Study、Series、`file_objects` 或 Orthanc 记录来改变条目。`manifest_entries` 本身的字段来源在 Commit 事务内固定如下：

| Manifest 字段 | 唯一来源与转换规则 |
|---|---|
| `object_id` | `manifest_entries.object_id`（源自 `commit_items.object_id`），输出小写连字符 UUID |
| `case_id` | `manifest_entries.case_id`；首次导入时解析并冻结至 ObjectState；后续 Commit 从父版本或暂存状态继承，不读取当前 subject 表 |
| `role` | `manifest_entries.role` 转为小写，数据库 `IMAGE` 对应 JSON `image`，其余同理 |
| `format` | `manifest_entries.format`，由导入内容检测器根据文件内容识别，经 `commit_items` 冻结 |
| `relative_path` | `manifest_entries.relative_path`，按本节路径规则校验，不做平台相关转换 |
| `size_bytes` | `manifest_entries.size_bytes`；Commit 时从 `file_objects.size_bytes` 复制，Release 时必须与实际读取字节数复核 |
| `sha256` | `manifest_entries.sha256`；新增字节须在导入阶段读回校验后进入 READY，Commit 仅引用校验通过的不可变对象；Release 仍读取实际字节复核 |
| `metadata_digest` | `SHA256(JCS(commit_items.metadata_snapshot))`，结果写入 `manifest_entries.metadata_digest` 后冻结 |
| `semantic_metadata_digest` | 对下述白名单语义对象计算 `SHA256(JCS(semantic_metadata_object))`；仅当条目格式不属于 DICOM 或 NIfTI 时为 JSON `null` |

Manifest 顶层字段（`manifest_schema_version`、`merkle_schema_version`、`canonicalization_scheme`、`dataset_id`、`commit_id`、`parent_commit_id`、`parent_manifest_digest`、`changeset_digest`、`hash_algorithm`）全部来自 `manifests`，映射见 §4.14；构建器不得从 `dataset_commits`、`datasets` 或 Workspace 读取这些值。

Manifest v3 的 `format` 只允许 `DICOM`、`NIfTI`、`JSON`、`CSV`、`PNG`、`OTHER`。导入器必须根据文件内容识别格式并校验 `file_objects.media_type`；不能仅根据文件名后缀推断。新增格式标识必须递增 Manifest 规范版本。

`metadata_snapshot` 必须是 JSON 对象，并在 Commit 后不可变。它保存版本化技术元数据及 `semantic` 语义对象，不包含请求 ID、上传时间、存储 ETag、对象存储键、Orthanc 内部 ID、原始路径或患者隐私字段。摘要输入中不使用浮点数：整数使用 JSON integer，十进制测量值使用规范化十进制字符串，数组顺序按字段定义固定。相同快照在任何服务中都必须先经 RFC 8785 JCS 序列化再计算 SHA-256，禁止直接散列 PostgreSQL JSONB 文本或语言原生对象表示。

DICOM 语义对象使用固定键 `Modality`、`Rows`、`Columns`、`NumberOfFrames`、`PixelSpacing`、`SliceThickness`、`ImageOrientationPatient`、`ImagePositionPatient`。八个键必须全部出现，标签缺失时为 JSON `null`；多值字段保持 DICOM 定义顺序，十进制值使用规范字符串。

NIfTI 语义对象使用固定键 `dimensions`、`datatype`、`voxel_sizes`、`qform_code`、`sform_code`、`qform_matrix`、`sform_matrix`。`dimensions` 来自 `dim[1..dim[0]]`，`voxel_sizes` 来自对应 `pixdim`，空间变换矩阵按 4×4 行优先数组表示；`qform_code = 0` 时 `qform_matrix = null`，`sform_code = 0` 时 `sform_matrix = null`。其余字段不得加入该摘要输入。

`format` 为 `DICOM` 或 `NIfTI` 的条目必须计算语义摘要：即使键值全部为 `null`，也要对含全部键的语义对象计算 `SHA256(JCS(...))`，不得退化为 `null`。只有 `JSON`、`CSV`、`PNG`、`OTHER` 等格式才使用 `null`，避免“标签缺失”与“格式不支持”产生同一种表达。

无实际文件的 CASE 不生成 Manifest 条目；带实际病例元数据文件的 CASE 按普通文件条目处理，其 `format` 取实际文件格式（通常为 `JSON`），因此语义摘要为 `null`。

### 6.3 Manifest Digest

先按 Manifest v3 规则构造完整对象，再执行 JCS UTF-8 序列化：

```text
manifest_digest = SHA256(JCS(manifest_object))
```

Manifest Digest 的输入包含顶层数据集、版本、父版本、父 Manifest Digest、Changeset Digest、规范版本、算法和全部文件条目。改变任一字段都必须产生新的 Manifest Digest。

**父摘要链（v2 新增）**：`parent_manifest_digest` 让每个 Manifest 直接承诺其父 Manifest 的完整内容，版本链因此成为一条哈希链。验证者只要持有某个版本的 Manifest 和链上锚定的 `manifest_digest`，就能沿父摘要逐级取回并离线校验全部祖先 Manifest，不需要信任数据库中的 `parent_commit_id` 关系；任何历史 Manifest 被替换都会使其所有后代的摘要校验失败。v1 只记录父 `commit_id`，父版本内容被替换后无法从子版本本身发现。该字段不进入 Merkle 叶子，因此不改变 Merkle v1，也不改变“恢复后 Merkle Root 一致、Manifest Digest 重算”的结论。

**变化记录绑定（v3 新增）**：Changeset v1 摘要包含完整前后状态、作者、服务端时间、说明及恢复来源。Manifest 绑定该摘要，ReleaseCommitment 经 manifest_digest 间接承诺。只改作者或说明也改变 Manifest Digest，即使 Merkle Root 不变。验证必须采用链上或可信后代摘要，不能只比较同库副本。

**版本迁移**：v2 增加父摘要链，v3 再增加 changeset_digest。Merkle v1、文件条目九字段、子集 Manifest v1 和 ReleaseCommitment 字段集合不变。现无业务存量，新提交从 v3 开始；archive-v1/v2 原样保留并分别验证。禁止补写旧 Manifest 或静默替换历史摘要。未来迁移须以新提交桥接并保留原证据。

现行 [Manifest 向量](./fixtures/archive-v3/manifest-v3-test-vectors.json) 和 [Changeset 向量](./fixtures/archive-v3/changeset-v1-test-vectors.json) 包含 root、child、restore。restore 以 child 为父、内容恢复 root。具体摘要以 JSON 为唯一来源，不在文档复制旧常量。

### 6.4 病例分片双层 Manifest v4 与 CaseShard v1（D-091 现行正式基线）

经用户批准（D-091），正式版本清单由扁平 `Manifest v3` 升级为贴合医学影像 `Dataset → Case → Object` 天然层级的**病例分片双层 `Manifest v4` + `CaseShard v1`**；上文 §6.1—§6.3 的扁平 `Manifest v3` 与 `archive-v3` 向量完整保留，作为论文 E1c/E1d 扁平基线对照。

#### 6.4.1 `CaseShard v1`（按 `case_id` 隔离的不可变内容寻址分片）

每个在当前版本包含至少 1 个成员对象的 `case_id` 生成一份独立的 `CaseShard v1` 规范 JSON 对象，存为不可变内容寻址 `file_object`（按 `case_manifest_digest = SHA256(JCS(case_shard_object))` 去重共享）：

```json
{
  "case_shard_schema_version": "1.0",
  "merkle_schema_version": "2.0",
  "canonicalization_scheme": "RFC8785-JCS",
  "hash_algorithm": "SHA-256",
  "case_id": "CASE-0001",
  "entry_count": 2,
  "entries": [
    {
      "object_id": "...",
      "case_id": "CASE-0001",
      "role": "image",
      "format": "DICOM",
      "relative_path": "...",
      "size_bytes": 123456,
      "sha256": "...",
      "metadata_digest": "...",
      "semantic_metadata_digest": "..."
    }
  ]
}
```

约束：
1. **不含 `dataset_id`/`commit_id`/`parent_commit_id`/`changeset_digest`**：因此跨版本（包括普通提交、删除其他病例、历史恢复）未发生变化的病例分片具有逐字节相同的 `case_manifest_digest` 与 `case_merkle_root`，实现零重算、零重序列化、零重复存储的结构共享；
2. `entries` 逐字段复用 §6.1 九字段白名单，按 `object_id` UTF-8 原始字节序升序排列且不重复，每项 `entry.case_id == shard.case_id`，`entry_count == len(entries) >= 1`（某病例成员全被删除后不出现在 `case_shards` 中）；
3. `case_merkle_root` 对该分片 `entries` 按 `0x00` 叶子域与 `0x01` 内部节点域构建标准二叉树得到；
4. 跨分片全局约束：同一 `Manifest v4` 展开的全部 `CaseShard v1` 中，`object_id` 与 `relative_path` 仍必须全局唯一。

#### 6.4.2 顶层 `Manifest v4`

```json
{
  "manifest_schema_version": "4.0",
  "merkle_schema_version": "2.0",
  "canonicalization_scheme": "RFC8785-JCS",
  "dataset_id": "...",
  "commit_id": "...",
  "parent_commit_id": "...",
  "parent_manifest_digest": "...",
  "changeset_digest": "...",
  "hash_algorithm": "SHA-256",
  "total_entry_count": 100633,
  "case_shards": [
    {
      "case_id": "ProstateX-0000",
      "entry_count": 908,
      "case_manifest_digest": "...",
      "case_merkle_root": "..."
    }
  ]
}
```

`manifest_digest = SHA256(JCS(manifest_v4_object))`。11 个顶层字段必须全部出现：`case_shards` 按 `case_id` UTF-8 原始字节序升序排列且无重复 `case_id`；`total_entry_count == sum(s.entry_count)` 且等于 `ReleaseCommitment.file_count`；空版本 `total_entry_count = 0, case_shards = []`。以 `prostatex-subset`（111 例、100,633 DICOM）为例，顶层 `Manifest v4` 体积由 `v3` 的 ~40 MB 缩减至 **~25 KB（约 1,600×）**，编辑或删除单个病例仅重算对应分片（$O(\Delta_{\text{cases}} + \log C)$）。

冻结测试向量与只读校验器见 [archive-v4](./fixtures/archive-v4/README.md)（覆盖 `empty`、`root`、`child` 结构共享、`delete_case` 零重算、`restore` 根一致且 Manifest Digest 重算）。

## 7. 版本差异规范

版本差异同时提供字节级和语义级两层结果：

| 变化 | 字节级结果 | 语义级说明 |
|---|---|---|
| 字节、病例编码、角色、格式或元数据变化 | `MODIFIED` | 纯元数据更新也构成版本变化，字节与语义分别解释 |
| 路径变化且 `object_id` 不变 | `MOVED` | 逻辑对象相同，仅规范路径变化 |
| 路径和内容同时变化且 `object_id` 不变 | `MOVED_AND_MODIFIED` | 同时保留前后路径、File Object 和元数据差异 |
| 新对象 | `ADDED` | 新增病例、影像、标注或元数据 |
| 对象消失 | `DELETED` | 当前版本不再包含对象 |
| 完整 ObjectState 相同 | `UNCHANGED` | 不进入 Changeset，不能仅比较文件哈希和路径 |

DICOM 和 NIfTI 语义差异使用第 6.2 节冻结的同一份字段白名单与规范化规则。患者身份等隐私字段不进入链上承诺。文件字节变化和语义字段变化分别报告，不能互相替代。

## 8. Merkle Tree 规范

正式算法见 [Merkle Tree 技术规范](./06-merkle-tree-specification.md)。现行正式基线为 **Merkle v2（`merkle_schema_version = "2.0"`，病例分片双层层次化树，D-091）**，扁平 **Merkle v1（`"1.0"`）** 保留作基线对照：

```text
下层病例分片子树（per case_id，按 object_id 排序）：
  leaf_hash       = SHA256(0x00 || canonical_leaf_entry_bytes)
  node_hash       = SHA256(0x01 || left_32B || right_32B)        # 奇数节点复制末位
  case_merkle_root = BinaryTree(leaf_hashes)

上层数据集根树（按 case_id 排序）：
  empty_root_v2   = SHA256(0x02 || UTF8("MVM-MERKLE-V2-EMPTY"))  # 空版本
  shard_leaf_hash = SHA256(0x03 || JCS(case_shard_ref))          # case_shard_ref 四字段
  merkle_root     = BinaryTree(shard_leaf_hashes)                # 单病例直接取 shard_leaf_hash
```

Merkle v2 保留“叶子不含 `dataset_id`/`commit_id`/`parent_commit_id`”的核心不变量，因此历史恢复版本仍满足 `merkle_root` 与原版逐位一致、`manifest_digest` 按新版本身份重算；同时任意删除或中间插入仅使受影响 `case_id` 分片与上层路径重算，并原生支持两级轻量包含证明（下层 `case_siblings` + 上层 `dataset_siblings`，100K 规模单叶总计约 544 B，整病例抽检仅需分片原文 + 约 224 B 上层兄弟节点）。

## 9. ReleaseCommitment 和链上锚定模型

`ReleaseCommitment` 是对 Release 发布元数据的确定性承诺，JSON 字段集合固定为：

```text
dataset_id
dataset_commit_id
parent_commit_id
manifest_digest
merkle_root
file_count
hash_algorithm
manifest_schema_version
merkle_schema_version
canonicalization_scheme
publisher
```

Commit 创建时不生成 ReleaseCommitment。Release 阶段先重新读取文件、重算 SHA-256，并在内存中重建候选 Manifest 和 Merkle Root；只有文件摘要、候选 Manifest Digest 和候选 Merkle Root 都与 Commit 冻结值一致，才生成承诺。`commitment_digest` 固定为：

```text
commitment_digest = SHA256(JCS(release_commitment_object))
```

首版 `publisher` 是服务端配置的机构发布钱包，不使用平台内部用户 UUID。实际操作者通过链下 `published_by_user_id` 保存，链上身份通过 `publisher_address` 和合约 `msg.sender` 保存。个人钱包代签不是地址绑定问题，未来必须采用用户自签名交易或独立定义的 EIP-712 授权机制。

### 9.1 链下 JCS 与链上编码契约

链下 JCS 对象和链上 Solidity 参数是同一承诺的两种表达，不得各自隐式转换。固定规则如下：

| 字段或类型 | 链下 JCS 表达 | 链上表达 |
|---|---|---|
| `dataset_id`、`dataset_commit_id` | 小写连字符 UUID 字符串 | `uuid_to_bytes32` 的 32 字节结果 |
| 非根 `parent_commit_id` | 小写连字符 UUID 字符串 | 同一 UUID 映射 |
| 根 `parent_commit_id` | JSON `null` | 32 字节全零 `bytes32` |
| `manifest_digest`、`merkle_root`、`commitment_digest` | 64 位小写十六进制字符串 | 对应的 32 字节原始摘要，不是 ASCII 文本 |
| `file_count` | 非负 JSON integer | `uint64` |
| `hash_algorithm` | 固定字符串 `"SHA-256"` | `hashAlgorithmId = keccak256(UTF8("SHA-256"))` |
| `canonicalization_scheme` | 固定字符串 `"RFC8785-JCS"` | `canonicalizationSchemeId = keccak256(UTF8("RFC8785-JCS"))` |
| `manifest_schema_version`、`merkle_schema_version` | 现行正式基线为 `"4.0"`、`"2.0"`（扁平对照基线保留 `"3.0"`、`"1.0"`，严禁跨代混配） | `uint16(major * 256 + minor)`：现行 `4.0 → 0x0400`（1024）、`2.0 → 0x0200`（512）；对照基线 `3.0 → 0x0300`（768）、`1.0 → 0x0100`（256） |
| `publisher` | `0x` 加 40 位小写十六进制字符 | 对应的 20 字节 EVM `address`，必须等于 `msg.sender` |

UUID 映射采用零扩展而非散列：先将规范 UUID 按 RFC 4122 字段顺序解析为 16 字节，再在左侧补 16 个零字节：

```text
uuid_to_bytes32(uuid) = 0x00000000000000000000000000000000 || uuid_bytes_16
```

例如 `00112233-4455-6677-8899-aabbccddeeff` 映射为 `0x0000000000000000000000000000000000112233445566778899aabbccddeeff`。实体 ID 禁止使用 NIL UUID，避免与根父版本的链上零值混淆。`keccak256` 算法标识的输入仅为括号内 ASCII/UTF-8 字符串字节，不包含引号、`0x` 前缀或结尾零字节。

链上承诺摘要仍是链下 JCS 字节计算出的 SHA-256 原始 32 字节；`keccak256` 只用于算法和规范标识及业务键，不替代正式承诺摘要。验证时必须按本表重新构造两种表达并逐项核对，以检测父 Commit、文件数量、算法、规范版本和发布者地址等元数据是否被篡改。完整 Manifest 保存在链下。

### 9.1.1 承诺对象的固定取值规则

除上表编码外，`release_commitment_object` 还必须满足：

1. `commitment_digest` 本身不进入 JCS 对象，避免自引用；它只作为计算结果出现在数据库、链上参数和事件中；
2. `parent_commit_id` 只能取“小写规范 UUID 字符串”或 JSON `null` 两种值，禁止空字符串、零值 UUID 字符串或省略键；
3. `publisher` 固定为小写地址，来自服务端机构钱包配置，并作为 `anchorVersion` 的 `commitmentPublisher` 参数；校验时先小写归一，不接受 EIP-55 大小写形式直接进入 JCS；
4. `file_count` 等于 `manifests.entry_count`，也等于该 Commit 的 `commit_items` 行数；
5. `dataset_id`、`dataset_commit_id`、`manifest_digest`、`merkle_root` 必须与该 Commit 的冻结值逐字节一致，不得在 Release 阶段从候选值重新写入；
6. 时间戳、区块号、交易哈希、`network_id`、`contract_address` 等不稳定或部署相关字段不得进入承诺对象，它们只保存在 `chain_anchors` 和 `chain_transactions`；
7. 字段集合不得增加或删减，字段顺序由 JCS 决定。

冻结测试向量见 [commitment-v4-test-vectors.json](./fixtures/archive-v4/commitment-v4-test-vectors.json)（现行 `0x0400`/`0x0200`）与 [commitment-v3-test-vectors.json](./fixtures/archive-v3/commitment-v3-test-vectors.json)（扁平对照 `0x0300`/`0x0100`）。ReleaseCommitment 11 字段集合与 `AnchorRegistry.sol` 12 参数 ABI 形状保持不变；合约严格接受成对的 `(0x0400, 0x0200)` 与 `(0x0300, 0x0100)`，混配 `(0x0400, 0x0100)` 或 `(0x0300, 0x0200)` 一律以 `InvalidAnchorParameters()` 拒绝：

| 项 | 冻结值 |
|---|---|
| `commitment_digest` | 读取 `archive-v4`（现行）或 `archive-v3`（对照）对应向量的 `expected_commitment_digest` |
| `hashAlgorithmId` | `0xa43c6e9e5e4663c93fbf7aac5f84be0879b278e0ceb5bc67aed93230075257aa` |
| `canonicalizationSchemeId` | `0xc096a9253eefaa488186a87da0d65d45bef954bfb5ff31b94af44e975332cbaf` |
| `manifestSchemaVersion` | 现行 `1024`（`0x0400`）；扁平对照 `768`（`0x0300`） |
| `merkleSchemaVersion` | 现行 `512`（`0x0200`）；扁平对照 `256`（`0x0100`） |
| `parentCommitId`（根版本） | `0x0000000000000000000000000000000000000000000000000000000000000000` |
| `datasetId` | `0x00000000000000000000000000000000018f2b1c000070008000000000000001` |

### 9.2 `chain_anchors`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | 主键 |
| `network_id` | VARCHAR | Besu 网络标识 |
| `contract_address` | CHAR(42) | 合约地址 |
| `dataset_id` | UUID | 数据集 |
| `commit_id` | UUID | Dataset Commit |
| `parent_commit_id` | UUID | 父 Commit，可为空 |
| `manifest_digest` | CHAR(64) | Manifest Digest |
| `merkle_root` | CHAR(64) | Merkle Root |
| `commitment_digest` | CHAR(64) | NOT NULL，Commitment Digest，唯一 |
| `file_count` | BIGINT | 文件条目数 |
| `hash_algorithm` | VARCHAR | 固定为 `SHA-256` |
| `manifest_schema_version` | VARCHAR | `3.0` |
| `merkle_schema_version` | VARCHAR | `1.0` |
| `canonicalization_scheme` | VARCHAR | `RFC8785-JCS` |
| `publisher_address` | CHAR(42) | NOT NULL，机构发布钱包，小写 EVM 地址 |
| `status` | VARCHAR | `PENDING`、`SUBMITTED`、`CONFIRMED`、`RECONCILE_FAILED`、`ABANDONED` |
| `anchored_at` | TIMESTAMPTZ | 确认时间 |
| `abandoned_at` | TIMESTAMPTZ/NULL | 仅 ABANDONED 非空，终态不可改 |
| `abandoned_by_user_id` | UUID/NULL | 放弃操作者，外键 users.id；仅 ABANDONED 非空 |
| `abandon_reason` | TEXT/NULL | 非空白的人工原因；仅 ABANDONED 非空 |
| `abandon_evidence_json` | JSONB/NULL | §5.1 的签名栅栏、逐 nonce 终结证据、链上查询区块及无锚定观测；不包含私钥或原始签名交易 |

复合唯一键：`UNIQUE (id, dataset_id, commit_id, commitment_digest, publisher_address)`。该键只作为 `release_records` 复合外键的引用目标，保证一个 Release Record 只能在“同一 Commit、同一承诺摘要、同一机构钱包”的前提下引用某个 Chain Anchor；它不替代 `UNIQUE (dataset_id, commit_id)` 与 `UNIQUE (commitment_digest)` 的业务唯一性。

创建时机：`chain_anchors` 行在文件复核通过、`ReleaseCommitment` 已冻结并持久化之后创建（此时状态为 `PENDING`），随后回填 `release_records.chain_anchor_id`，再提交交易。因此并非所有 Release Record 都有 Chain Anchor：复核失败或停留在 `PENDING`/`VERIFYING` 的记录 `chain_anchor_id` 为 NULL。`chain_anchors` 不反向持有 `release_record_id`，避免与 `release_records` 形成循环外键；两者通过 `release_records.chain_anchor_id` 单向关联，且必须属于同一 `commit_id`。

### 9.3 `chain_transactions`

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | 主键 |
| `chain_anchor_id` | UUID | 链上锚定 |
| `idempotency_key` | VARCHAR | 业务唯一键 |
| `tx_hash` | CHAR(66) | 交易哈希，确认后唯一 |
| `block_number` | BIGINT | 区块号 |
| `block_hash` | TEXT | 新定稿回执须有区块号及小写 0x 区块哈希，定稿后冻结。旧回执可能缺少哈希，独立核验需取链上原文。 |
| `receipt_status` | VARCHAR | `PREPARED`、`SUBMITTED`、`CONFIRMED`、`REVERTED`、`UNKNOWN`；PREPARED表示已登记签名尝试但尚未广播 |
| `prepared_at` | TIMESTAMPTZ | NOT NULL，签名尝试登记时间，写入后由 `protect_chain_transaction()` 永久冻结 |
| `submitted_at` | TIMESTAMPTZ/NULL | 广播提交时间；`PREPARED` 状态必须为 NULL，离开 `PREPARED` 时一次性写入并永久冻结 |
| `confirmed_at` | TIMESTAMPTZ | 确认时间 |
| `error_message` | TEXT | 错误信息 |

### 9.4 `release_requests` 和 `outbox_events`

实施补充：release_requests在创建时冻结network_id、contract_address、signer_key_id、trust_profile_digest（trust-root原始字节SHA-256）、contract_profile_digest（静态profile原始字节SHA-256）；不以重试时的新配置替换。chain_transactions保存attempt_number、nonce、signer_attempt_ref以定位签名服务持久日志；签名原文只保存在私密签名服务中。三张发布表持有相同的abandoned_at、abandoned_by_user_id、abandon_reason、abandon_evidence_json，Anchor是对外权威副本，延迟触发器核对一致性与审计。精确类型见DDL/映射文档。

`release_requests` 负责对外暴露一次发布请求的状态，`outbox_events` 负责把数据库事务可靠地交给 Temporal Worker。

`release_requests` 关键字段：

| 字段 | 类型 | 约束 |
|---|---|---|
| `id` | UUID | 主键和幂等请求身份 |
| `dataset_id` | UUID | NOT NULL，数据集身份快照，与 `commit_id` 一起构成复合外键 |
| `commit_id` | UUID | NOT NULL，与 `dataset_id` 一起通过复合外键引用 `dataset_commits(dataset_id, id)`；部分唯一 `UNIQUE (commit_id) WHERE status <> 'FAILED'` |
| `idempotency_key` | VARCHAR | 数据集与用户范围唯一 `UNIQUE (dataset_id, requested_by_user_id, idempotency_key)` |
| `release_note` | TEXT | 链下发布说明，允许为空；不进入 `ReleaseCommitment`，不写链 |
| `requested_by_user_id` | UUID | 实际发起请求的平台用户 |
| `publisher_address` | CHAR(42) | 服务端配置的机构发布钱包，小写地址 |
| `status` | VARCHAR | `PENDING`、`RUNNING`、`RETRYABLE`、`CONFIRMED`、`FAILED`、`RECONCILE_FAILED`、`ABANDONED` |
| `error_code` | VARCHAR | 可重试或不可重试错误分类 |
| `created_at` | TIMESTAMPTZ | 创建时间 |
| `updated_at` | TIMESTAMPTZ | 更新时间 |

`release_requests` 同时提供 `UNIQUE (id, dataset_id, commit_id, publisher_address, requested_by_user_id)`，作为 `release_records` 复合外键的目标键，使请求与记录的身份快照在数据库层强制一致。

`release_note` 只属于发布请求的链下记录：它不参与 `commitment_digest`、Manifest、Merkle 或任何链上字段，也不写入 `outbox_events.payload_json`。修改发布说明不得改变已冻结的承诺；若需要保留修订历史，应写入 `audit_events` 而不是覆盖原值。

`outbox_events` 关键字段：

| 字段 | 类型 | 约束 |
|---|---|---|
| `id` | UUID | 主键 |
| `aggregate_type` | VARCHAR | 固定为 `release_request` |
| `aggregate_id` | UUID | 发布请求 ID |
| `event_type` | VARCHAR | `ReleaseRequested` |
| `payload_json` | JSONB | 事件快照 |
| `status` | VARCHAR | `PENDING`、`DISPATCHED`、`FAILED` |
| `attempts` | INTEGER | 重试次数 |
| `available_at` | TIMESTAMPTZ | 下次可执行时间 |
| `created_at` | TIMESTAMPTZ | 创建时间 |

`release_requests.commit_id`（部分唯一，排除 `FAILED`）、`outbox_events.aggregate_id` 和 `chain_anchors` 必须有唯一约束或业务唯一键，确保同一 Dataset Commit 的 Release 流程可重入、失败后可重新发起，但不可重复锚定。Outbox 的 `PENDING`、`DISPATCHED`、`FAILED` 只表达事件投递，不使用 `READY_TO_ANCHOR` 等 Release Record 状态。

### 9.5 数据库约束和索引

本节的约束是跨表完整性的唯一依据；§3 的 ER 图与关系索引只作实体索引和基数说明，不产生约束，实际约束见本节。

可执行落实见唯一纯净绿地 DDL 基线 [greenfield-baseline.sql](./contracts/greenfield-baseline.sql)（42 表，0 条 `NOT VALID` 约束）和 [逐字段映射/补充列](./contracts/object-state-mapping.md)。映射文档明确略写实体的落库列，不改变冻结协议。SQL不能自行证明JCS原像、文件读回或RPC真实性；这些校验由规范模块和Activity完成，不能用JSONB文本摘要替代。

**数据集与版本**

- `datasets.name` 在同一负责人范围内唯一；
- `dataset_commits(dataset_id, commit_number)` 唯一；
- 迁移前基础 DDL 以 `UNIQUE NULLS NOT DISTINCT(dataset_id, parent_commit_id)` 限制每数据集一个根和每父一个后继。D-082 迁移后，用 `parent_commit_id IS NULL` 的部分唯一索引约束每数据集至多一个根，同一父 Commit 可有多个直接后继。目标 Ref 通过最终 CAS 串行推进。
- `dataset_commits` 提供 `UNIQUE (dataset_id, id)`，作为父版本与外键目标的引用键；
- `dataset_commits.changeset_id` 为 NOT NULL + UNIQUE，外键引用 `changesets(id)`；
- Changeset 与 Commit 必须同数据集：`(dataset_id, changeset_id) REFERENCES changesets(dataset_id, id)`，`changesets` 侧提供 `UNIQUE (dataset_id, id)`；
- 父版本不得跨数据集：`(dataset_id, parent_commit_id) REFERENCES dataset_commits(dataset_id, id)`；`CHECK (parent_commit_id <> id)` 禁止自引用；根 Commit 的 `parent_commit_id` 为 NULL；
- `dataset_refs(dataset_id, target_commit_id)` 复合外键引用 `dataset_commits(dataset_id, id)`，禁止跨数据集引用；
- `commit_items(commit_id, object_id)` 唯一；
- `commit_items(commit_id, relative_path)` 唯一；
- `commit_items.case_id`、`commit_items.format`、`commit_items.file_object_id` 均为 NOT NULL；
- `file_objects.sha256` 全局唯一；多个逻辑对象通过 `commit_items.file_object_id` 复用同一 File Object。

**Manifest**

- `manifests.id` 为主键；`manifests.commit_id` 为 NOT NULL + UNIQUE，外键引用 `dataset_commits(id)`；
- `manifests.dataset_id` 为 NOT NULL；`manifests.parent_commit_id`、`parent_manifest_digest` 允许 NULL，`CHECK ((parent_commit_id IS NULL) = (parent_manifest_digest IS NULL))`；
- `manifests` 提供 `UNIQUE (commit_id, manifest_digest)`；`(parent_commit_id, parent_manifest_digest) REFERENCES manifests(commit_id, manifest_digest)`，保证父摘要指向真实存在的父 Manifest；
- `manifests` 的 `dataset_id`、`parent_commit_id` 必须与对应 `dataset_commits` 行 `IS NOT DISTINCT FROM` 相等，由 Commit 事务内触发器保证；并通过 `(dataset_id, parent_commit_id) REFERENCES dataset_commits(dataset_id, id)` 防止跨数据集父版本；
- `manifests.manifest_digest` 必须等于 `dataset_commits.manifest_digest`，由同一事务写入并校验；
- `manifest_entries.manifest_id` 为 NOT NULL 外键（引用 `manifests(id)`），主键为 `(manifest_id, object_id)`；
- `manifest_entries(manifest_id, object_id)` 唯一，`manifest_entries(manifest_id, relative_path)` 唯一；
- `manifests.entry_count` 等于对应 `manifest_entries` 行数，二者在同一事务内写入。

**发布**

- `release_requests.dataset_id`、`commit_id` 均为 NOT NULL，`release_requests(commit_id)` 为部分唯一索引（`WHERE status <> 'FAILED'`），`(dataset_id, commit_id) REFERENCES dataset_commits(dataset_id, id)`；
- `release_requests` 提供 `UNIQUE (id, dataset_id, commit_id, publisher_address, requested_by_user_id)`，作为记录侧复合外键的目标键；
- `release_requests.release_note` 只作链下记录，不参与 Manifest、Merkle 或 ReleaseCommitment；
- `release_records.release_request_id` 为 NOT NULL + UNIQUE，`(release_request_id, dataset_id, commit_id, publisher_address, published_by_user_id)` 复合外键引用 `release_requests(id, dataset_id, commit_id, publisher_address, requested_by_user_id)`；
- `release_records(commit_id)` 为部分唯一索引（`WHERE status <> 'FAILED'`）；`CHECK ((status <> 'FAILED') OR (chain_anchor_id IS NULL AND commitment_digest IS NULL))`；`(dataset_id, commit_id) REFERENCES dataset_commits(dataset_id, id)`；
- `release_records.chain_anchor_id` 允许 NULL 且 UNIQUE，`(chain_anchor_id, dataset_id, commit_id, commitment_digest, publisher_address)` 复合外键引用 `chain_anchors(id, dataset_id, commit_id, commitment_digest, publisher_address)`；
- `CHECK ((chain_anchor_id IS NULL) OR (commitment_digest IS NOT NULL))`；进入 `READY_TO_ANCHOR`、`ANCHORING`、`RELEASED` 时 `chain_anchor_id` 必须非空；
- `release_records.commitment_digest` 一旦写入即 UNIQUE 且不可更新，后续交易重试复用同一承诺；
- `chain_anchors` 提供 `UNIQUE (id, dataset_id, commit_id, commitment_digest, publisher_address)` 作为复合外键目标，并保留 `UNIQUE (dataset_id, commit_id)` 与 `UNIQUE (commitment_digest)`；
- `chain_anchors.commitment_digest`、`publisher_address` 为 NOT NULL；
- `release_requests.idempotency_key` 由全局唯一收窄为 `UNIQUE (dataset_id, requested_by_user_id, idempotency_key)`；
- `chain_transactions.tx_hash` 唯一；`prepared_at` 为 `NOT NULL` 且永久冻结，`submitted_at` 在 `PREPARED` 为 `NULL`、离开 `PREPARED` 时一次性写入并由 `protect_chain_transaction()` 冻结；
- `RECONCILE_FAILED` 在 `chain_anchors`、`release_records` 与 `release_requests` 三表间原子同步传播：`protect_release()` 允许在对应 Anchor 为 `RECONCILE_FAILED` 时由未确认态或已确认态（`CONFIRMED`/`RELEASED`）同步迁入 `RECONCILE_FAILED` 并保留 `anchored_at`/`released_at`，延迟触发器 `check_release_end()` 强制 `(a.status = 'RECONCILE_FAILED') = (r.status = 'RECONCILE_FAILED')` 且 `(r.status = 'RECONCILE_FAILED') = (q.status = 'RECONCILE_FAILED')`；该终态不可回退且继续占据 `WHERE status <> 'FAILED'` 唯一槽位；
- ABANDONED 的三表状态必须在同一事务同步且不可逆，Record 的 chain_anchor_id/commitment_digest 及 Anchor 四个放弃字段非空；非 ABANDONED 的放弃字段均为空。数据库核对结构与关联，链回执真实性由管理服务在事务前验证并保留证据，不能声称 SQL 能验证 RPC 真实性；
- 请求与记录在同一事务内创建，写入顺序为先 `release_requests` 后 `release_records`；若迁移框架或测试夹具需要先写记录，可将上述复合外键声明为 `DEFERRABLE INITIALLY DEFERRED`，但不得取消校验。

**版本操作补充约束（v3）**

- workspace_changes(workspace_id, object_id) 唯一，并提供 (workspace_id, object_id, id) 引用键；staging_items 三列复合外键必须指向同一工作区/对象。仍被暂存引用的无变化行保留至取消暂存或提交消费。
- dataset_refs(dataset_id, name) 唯一；非空目标必须是同数据集 COMMITTED；仅没有提交时允许空 main。
- commit_requests(dataset_id, requested_by_user_id, idempotency_key) 唯一；工作区和成功 Commit 使用同数据集复合外键，workspaces 提供 UNIQUE(dataset_id,id)。每个 Workspace 至多一个 PENDING/PREPARING/READY 请求（部分唯一索引）。
- CHECK ((status = 'COMMITTED') = (commit_id IS NOT NULL))，成功时 commit_id=candidate_commit_uuid；成功 commit_id 唯一。request_digest、预期 Ref、工作区修订、候选身份和 authored_at 首次写入后冻结。
- Changeset 父 ID 等于对应 Commit 的父 ID；父摘要和恢复来源 ID/摘要均受成对空值及指向真实同数据集 Manifest 的复合外键保护。工作区恢复来源也受同数据集外键保护。
- manifests.changeset_digest 必须等于对应 Changeset 摘要，由提交事务内触发器校验；JCS 重算使用规范模块，不能使用 JSONB 默认文本表示。
- 成功 Commit 的 changesets、changeset_items、commit_items、manifests、manifest_entries 全部不可更新/删除；查询副本必须与规范状态一致。为消除 100K 成员批量提交时的逐行触发器查询瓶颈，`new_changeset_item`、`new_commit_item`、`new_manifest_entry` 采用 PostgreSQL 16 `AFTER INSERT ... REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT` 语句级转换表触发器，按 `SELECT DISTINCT` 父 ID 一次性核对 `created_in_xact = pg_current_xact_id()`，兼容批量 `COPY` 且事后追加仍被以 `55000` 拒绝。
- 成功请求结果、完整 Commit、目标 Ref 条件更新、剩余工作区变化、暂存清理和 REF_ADVANCED 审计同事务生效，失败全部回滚。
- 派生索引唯一身份为 (dataset_id, source_manifest_digest, index_type, builder_version, against_manifest_digest)，NULL 按相同值处理，使用 NULLS NOT DISTINCT 或等价唯一约束。
- 派生索引的 `source_changeset_digest` 必须等于来源 Manifest 的冻结值。READY 行的 payload_object_id、payload_digest、index_digest 非空，payload_digest 与 File Object 的 sha256 一致；index_digest 非空时 UNIQUE。历史索引的根/非根父摘要规则、直接父来源与构建器相等性按 §4.16 校验，不能用可空父摘要规避递归约束。

**其他**

- `users.platform_role` 约束为 `RESEARCHER`/`DATA_STEWARD`/`REVIEWER`/`SYS_ADMIN`（默认 `RESEARCHER`）；`oidc_issuer`/`oidc_subject` 成对可空且非空串，受局部唯一索引 `users_oidc_identity_key` 保护；
- `dataset_subjects(dataset_id, subject_id)` 与 `dataset_file_objects(dataset_id, file_object_id)`（另建 `dataset_file_objects_file(file_object_id)` 索引）均以复合主键和 `ON DELETE RESTRICT` 外键显式隔离数据集病例与文件授权边界；`data_objects.object_type` 扩展包含 `OTHER`；
- `idempotency_records` 按 `(actor_user_id, method, route_key, idempotency_key)` 唯一并由 `freeze_idempotency` 触发器只追加冻结；`export_jobs` 按 `(dataset_id, requested_by_user_id, idempotency_key)` 唯一并由 `export_job_guard` 冻结终态与 `workflow_id`；`evidence_build_jobs` 绑定 Commit/Manifest/File Object/Verification 外键并由 `evidence_build_job_guard` 冻结终态与 `workflow_id`；
- `studies`、`series`、`image_instances` 以 `id` 为主键，外键分别引用 `subjects(id)`、`studies(id)`、`series(id)`；取消全局 DICOM UID 唯一约束并改建非唯一索引 `studies_uid_idx`、`series_uid_idx`、`image_instances_sop_uid_idx`，`image_instances.file_object_id` 唯一外键引用 `file_objects(id)`；
- `workspaces.base_commit_id` 通过 `(dataset_id, base_commit_id)` 引用 `dataset_commits(dataset_id, id)`，禁止以其他数据集的 Commit 作为基准；
- `storage_objects.file_object_id` 唯一，一个文件对象只有一个对象存储位置；
- `verification_items` 主键为 `(verification_id, object_id)`，外键引用 `verification_records(id)` 与 `data_objects(id)`；
- `experiment_runs`、`experiment_artifacts` 以 `id` 为主键；`experiment_artifacts(run_id, file_object_id)` 唯一；
- `hash_benchmark_results` 主键为 `(run_id, file_object_id)`；
- `experiment_inputs` 以 `id` 为主键，`(experiment_id, dataset_commit_id, dataset_manifest_digest)` 唯一，一个实验对同一 Commit 登记一份输入。对照同一 Commit 的不同子集、预处理配置或代码时，首版分别建立实验并登记输入；
- `experiment_inputs.evidence_bundle_object_id` 和 `verification_records.evidence_bundle_object_id` 外键引用 `file_objects(id)`；前者 NOT NULL，后者仅在成功取得包时填写。实验包摘要必须等于对象 SHA-256，包目标、Changeset 摘要和输入版本一致；在创建事务前校验规范字节，事务内核对冻结对象及版本身份，避免在事务内执行外部 I/O；
- `verification_records` 增加 `UNIQUE(id, commit_id, manifest_digest_expected, evidence_bundle_object_id, evidence_bundle_digest_actual)`，供登记证据引用；`experiment_inputs(evidence_verification_id, dataset_commit_id, dataset_manifest_digest, evidence_bundle_object_id, evidence_bundle_digest)` 的五列均 NOT NULL，并通过复合外键引用上述五列，`ON DELETE RESTRICT`；
- 复合外键负责验证身份、目标 Manifest 和实际包对象/摘要一致；§11 的成功状态、scope、信任依据等谓词由输入创建触发器在事务内检查，服务层提前校验。不能用普通跨表 CHECK 代替该触发器，也不能只检查验证 ID 存在。完成的验证记录及其 verification_items 不得原地更新或删除，重验使用新 ID；
- 已完成验证的事务后不可改写由 §10 的数据库终态冻结触发器强制：保护 verification_records 全行与所属 verification_items，服务层只作提前拒绝；§11 的 `FOR SHARE` 仅负责登记事务期间的并发保护，不能替代终态冻结；
- 已提交 Commit 的摘要、成员关系和父 Commit 由数据库触发器及服务层双重保护；运行角色 `mvm_runtime` 不拥有 `TRUNCATE`/DDL/触发器管理权限，且对 `audit_events` 无 `UPDATE`/`DELETE` 权、对 `idempotency_records`/`branch_requests`/`dataset_subjects`/`dataset_file_objects`/`export_jobs`/`evidence_build_jobs` 无 `DELETE` 权；
- 所有外键使用 `ON DELETE RESTRICT`，避免历史 Commit 级联删除。

以上约束按“主键明确、外键单向、可空列有明确回填时机、跨表一致性优先用复合外键”的规则统一：不出现两表互指的非空外键，不用业务键替代主键承担关联，也不把必须有的一致性只留给服务层。

## 10. 验证记录模型

`verification_records` 保存一次 FULL 或 EVIDENCE_REPLAY 验证，`verification_items` 保存具体差异。普通 Release 的局部复核不写入这两张表，结果归属 Release Request/Record 状态与 Activity 日志（02 §5.3）；不得将局部复核标为 FULL。

`verification_records` 关键字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | 验证身份 |
| `commit_id` | UUID | 被验证版本 |
| `manifest_digest_expected` | CHAR(64) | 本次验证采用的目标冻结 Manifest Digest；来源由 trust_basis 区分链上锚定与本地快照 |
| `manifest_digest_actual` | CHAR(64)/NULL | 对实际取得的目标 Manifest 规范字节重算；两种 scope 的证据阶段均写入；未取得或未完成该计算时为 NULL |
| `changeset_digest_expected` | CHAR(64)/NULL | 从已核验 Manifest v3 读取；Manifest 尚不可得时为 NULL |
| `changeset_digest_actual` | CHAR(64)/NULL | 对实际取得的目标 Changeset v1 规范字节重算；两种 scope 的证据阶段均写入；未取得或未完成该计算时为 NULL |
| `merkle_root_expected` | CHAR(64) | 本次验证采用的目标冻结 Merkle Root；来源由 trust_basis 区分 |
| `merkle_root_actual` | CHAR(64)/NULL | 从根至目标重放所得目标条目计算的根；两种 scope 均写入；未完成该计算时为 NULL，不因 EVIDENCE_REPLAY 而留空 |
| `commitment_digest_expected` | CHAR(64)/NULL | 发布承诺摘要；未发布本地验证为 NULL |
| `commitment_digest_actual` | CHAR(64)/NULL | 本地重算承诺；未取得承诺对象时为 NULL |
| `verification_scope` | VARCHAR | `FULL`（证据重放及当前文件字节）或 `EVIDENCE_REPLAY`（仅证据重放） |
| `trust_basis` | VARCHAR | `CHAIN_ANCHOR` 或 `LOCAL_SNAPSHOT`；未发布版本不得标为链上验证 |
| `evidence_bundle_object_id` | UUID/NULL | 取得并保存的证据包描述对象，外键引用 `file_objects(id)` |
| `evidence_bundle_digest_expected` | CHAR(64)/NULL | 实验输入或调用者预先固定的包摘要；仅持链上锚定时可为空 |
| `evidence_bundle_digest_actual` | CHAR(64)/NULL | 实际描述对象的 SHA-256；取得失败则为 NULL |
| `evidence_availability` | VARCHAR | `AVAILABLE`、`MISSING`、`UNREACHABLE`、`ACCESS_DENIED`、`NOT_CHECKED` |
| `changeset_replay_status` | VARCHAR | `PASS`、`MISMATCH`、`NOT_RUN` |
| `evidence_issues_json` | JSONB | 缺失/不可访问/不匹配的对象摘要、Commit、组件与原因；不得记录凭据或签名 URL |
| `status` | VARCHAR | 验证结果 |
| `started_at` | TIMESTAMPTZ | 开始时间 |
| `completed_at` | TIMESTAMPTZ/NULL | 未完成时为 NULL；定稿事务填入后作为终态冻结标记，不得清空或修改 |
| `report_object_id` | UUID/NULL | 处理中为 NULL；先保存不可变报告 File Object，在定稿事务与 completed_at 一起回填，完成后非空且不可修改 |

验证结果建议包括：

- `PASS`
- `FILE_MISMATCH`
- `MANIFEST_MISMATCH`
- `CHANGESET_MISMATCH`
- `EVIDENCE_MISMATCH`
- `MERKLE_MISMATCH`
- `CHAIN_MISMATCH`
- `INCOMPLETE`
- `ERROR`

验证必须保留数据库副本、外部锚定、本地重算摘要和差异文件列表，不能用同库副本互相比对替代外部参照。`LOCAL_SNAPSHOT` 的承诺 expected/actual 均可为 NULL；其他未执行的 actual 也必须为 NULL，不能复制 expected 填充。

`AVAILABLE` 只表示本次检查已成功读取完整证据依赖，不表示内容正确。缺失对象返回 `INCOMPLETE`，暂时不可达或无访问权限也不能判为 PASS；报告保留各对象原因，多个可获取性问题按 MISSING、UNREACHABLE、ACCESS_DENIED 的顺序选汇总值。已检测到摘要不匹配或重放不一致时保留对应 MISMATCH 结果，并同时列出缺失项，不能让 INCOMPLETE 掩盖已证实的错误。证据包描述对象不匹配使用 `EVIDENCE_MISMATCH`；Changeset 摘要或重放不匹配使用 `CHANGESET_MISMATCH`。

只有指定 scope 的全部检查通过才能为 `PASS`。`EVIDENCE_REPLAY` 的 PASS 只证明证据链及完整状态重放一致，不证明当前医学文件字节完整；界面和报告必须同时展示 scope 与 trust_basis。现有完整性验证接口默认 `FULL`，仍读回目标 Commit 全部文件。可获取性是带时间的观测，旧报告的 AVAILABLE 不保证以后仍可下载。

`EVIDENCE_REPLAY` 与 `FULL` 共享完整证据阶段，均必须重算并保存目标 `manifest_digest_actual`、`changeset_digest_actual`、`merkle_root_actual`：前两项取实际取得的规范字节摘要，Merkle Root 取完整重放所得目标条目；重放状态重建的 Manifest 内容还须与取得的目标 Manifest 一致。两种 scope 的 PASS 均要求这三项非空且与期望值相同，不能复制 expected 伪填 actual。FULL 只额外增加当前目标文件字节的读回与 SHA-256 比对；文件差异写入 verification_items/报告并影响总 status，不覆盖共同证据阶段的三项 actual。计算尚未完成的失败/不完整记录允许对应 actual 为 NULL。

处理中以 `status=RUNNING`、`completed_at=NULL`、`report_object_id=NULL` 表示尚未定稿，RUNNING 不属于验证结论。完成时以非空 `completed_at` 一次保存终态结果、差异项及报告引用；数据库 CHECK 保证三者同步：RUNNING 时两个字段均为空，其余终态时两个字段均非空。报告写入失败则保持 RUNNING 并重试定稿，不制造无报告终态。完成后的身份、摘要、status、scope、trust_basis、可获取性、重放结果、时间和报告不可原地改写，相关报告对象也须保留。实验输入通过 §11 的 `evidence_verification_id` 指向登记时采用的这份原始记录。以后发现证据丢失或重验失败，应追加新验证及其观测时间，不覆盖旧 PASS；旧 PASS 仅证明当次观测，不宣称持续可用。

终态冻结必须在数据库层实现，不能只依赖服务调用约定或登记时的行锁：

1. `verification_records` 设置 `BEFORE UPDATE OR DELETE` 行级冻结触发器。只要 `OLD.completed_at IS NOT NULL` 就拒绝该操作，包括修改 report_object_id、摘要、status 或将 completed_at 清空；该规则不依赖是否已有实验输入引用，也适用于失败终态。
2. `verification_items` 设置 `BEFORE INSERT OR UPDATE OR DELETE` 保护触发器。对操作涉及的 OLD/NEW.verification_id 的父记录按固定 ID 顺序获取 `FOR UPDATE` 锁；任一父记录已完成就拒绝，不能通过更换 verification_id 把差异项移入/移出已完成记录。该锁与验证定稿使用的父行锁串行化，避免检查未完成后再越过定稿写入。
3. 定稿事务先锁定未完成的父记录，写齐结果、差异项和不可变报告引用，最后将 completed_at 从 NULL 设置为非空并一次提交；之后重验只能创建新 ID。报告原文先按 §4.6 的不可变 File Object 规则保存，不能以覆盖报告对象字节或重写其内容摘要绕过报告引用冻结。
4. 应用运行角色不得拥有表所有权、禁用触发器或 TRUNCATE 权限；服务层增加提前校验以返回清晰错误。数据库验收以运行角色直接执行 SQL，绕过服务层仍须被拒绝；不把登记事务结束前的 `FOR SHARE` 当作持久保护。

### 10.1 不可变版本证据包 v1

证据包用于让有权限的外部验证者取得并重放原始证据。它是独立链下容器，复用 `file_objects`、`storage_objects`，不新增业务表，不修改 Manifest v3、Changeset v1、Merkle v1、Subset Manifest v1 或 ReleaseCommitment 字段。

包由一个不可变 JCS 描述对象和它引用的规范对象组成。描述对象固定字段为：

| 字段 | 约束 |
|---|---|
| `evidence_bundle_schema_version` | 固定字符串 `1.0` |
| `canonicalization_scheme` | 固定 `RFC8785-JCS` |
| `dataset_id`、`dataset_commit_id` | 目标数据集和 Commit |
| `manifest_digest` | 目标 Manifest v3 摘要 |
| `nodes` | 从根到目标的完整单父链，按祖先先于后继排序 |

每个 node 固定包含 `commit_id`、`manifest_digest`、`changeset_digest`、`parent_commit_id`、`parent_manifest_digest`。根节点父字段均为 null，其他节点父字段必须与前一 node 对应；不允许缺口、循环、重复或链外节点。每个 node 引用两份原始 JCS 字节对象：Manifest v3 与 Changeset v1，按各自 SHA-256 定位，证据身份固定在 Commit。`evidence_bundle_digest = SHA256(JCS(bundle_descriptor))`，描述对象存为不可变 File Object；各节点原始对象复用已有内容寻址存储。

导出目录至少包含 `bundle.json` 与 `objects/{sha256}` 下全部引用的原始对象，可压缩传输。包摘要只标识规范 `bundle.json`，不对 ZIP 时间戳或压缩顺序求摘要；必须另外逐一核验引用对象，只有描述对象可下载不算完整包可获取。包不含医学文件本体、访问凭据或可过期 URL。在线响应可在摘要对象之外附临时下载地址。文件字节校验使用 Manifest 中的 SHA-256 另行获取目标文件。

包按固定 Commit 确定性构建，可在提交后异步或首次请求时生成；生成后按摘要获取。外部完整验证和创建实验输入必须读回完整包依赖，未生成完成或依赖不可得时不得宣称已具备独立重放条件。普通 Release 仅按 02 §5.3 复核当前快照和本次 Changeset，不等待整包或根至目标重放；Release 成功不等于历史证据可获取性验证通过。包不包含 Release 或当前可获取性，因此同一 Commit 在发布前后的包摘要相同。版本、Release 或实验仍引用的描述对象和 Manifest/Changeset 原始对象必须被保留；回收时遍历包内摘要引用，不能只看数据库直接外键。新副本可恢复相同字节，不能覆盖旧对象或重写期望摘要。

深度为 H 的包包含 H+1 份 Manifest、H+1 份 Changeset 及所引用的唯一不可变 `CaseShard v1` 分片原文：
- 在扁平 `Manifest v3` 对照下，离线字节随 `ΣN_t·e + (N_0+ΣΔ)·s` 增长（100K × H=100 约 4 GB）；
- 在现行病例分片 `Manifest v4` 下，每个 `node` 仅携带 ~25 KB 顶层 Manifest + 增量 Changeset，全部未变更病例的 `CaseShard v1` 原文按 `case_manifest_digest` 在 `objects/{sha256}` 内跨全部祖先去重共享一次，使离线证据包总字节从 $O(H \cdot N)$ 降至 $O(H \cdot C + N_0 + \Sigma \Delta_{\text{case\_entries}})$。

### 10.2 从链上摘要到独立复核

链/合约上下文通过独立的trust-root.json交付，原始字节SHA-256由带外可信渠道固定；包含chainId/network_id、创世块、地址/运行时代码摘要、检查点与机构地址生效窗口。字段schema、取得和升级方法见[配置契约](./contracts/configuration-contract.md)。此载体不加入冻结承诺或证据包描述对象；从待验证服务同时取得根和摘要不能自建外部信任。

摘要校验与对象定位分别处理。验证者需要链/合约上下文及目标 dataset/commit；可从交易、事件或既有 `anchorsByCommitment` 查询取得目标身份。若手中只有承诺摘要，须先在已知链/合约中定位锚定，再从有权限的解析服务或发布记录取得 ReleaseCommitment 原像，并与外部摘要比对；单个哈希本身不是下载地址。服务按固定 Commit 和预期 Manifest 摘要返回证据包，验证者也可从镜像或离线导出获取相同字节，不依赖服务声称“已验证”。

独立验证顺序为：

1. 先校验 ReleaseCommitment 原像与可信链上摘要、合约字段和目标身份一致，取得可信的目标 Manifest Digest；本地未发布验证则显式标为 `LOCAL_SNAPSHOT`。
2. 取得目标 Manifest，重算摘要并与外部参照比较；从已验证对象读取 `changeset_digest` 与 `parent_manifest_digest`，不能信任包目录或数据库提供的 expected 值。
3. 沿父摘要逐级读取并核验所有 Manifest、Changeset、父身份及包内 node，直到父字段为 null 的根。父 Commit 不要求各自已上链，其摘要由可信后代逐级绑定。只有哈希一致但内容违反冻结字段规则也必须拒绝。
4. 从空状态应用根 Changeset，再按链应用后续 Changeset，逐次检查完整 `before_state`、路径和标注约束；将重放状态按既有规则映射成每一版完整 Manifest 条目、元数据摘要及 Merkle Root 并比对。EVIDENCE_REPLAY 和 FULL 都在这一共同证据阶段写入目标 manifest_digest_actual、changeset_digest_actual 和 merkle_root_actual，并保存各祖先的核验结果。仅父 Manifest 的摘要条目不能还原完整 metadata_snapshot，因此不得跳过根至父的 Changeset 原像。
5. `FULL` 只额外读回当前目标文件字节，重算文件 SHA-256 并与已验证的目标条目比对；文件差异及读取失败写入 verification_items/报告，决定总 status，不重新定义或覆盖步骤 4 的证据 actual。EVIDENCE_REPLAY 不执行这一步，仍须填齐步骤 4 的三项 actual 才能 PASS。

`evidence_bundle_digest` 用于冻结交付对象和实验输入，并不是新加入链上的信任根。即使包摘要与本地记录一致，仍须以上述链上 Manifest 摘要链验证其内容；独立复核无需读取 Derived Index。证据被删除或未同步只能报告验证不完整，不能由链上摘要恢复丢失原文，也不能据此断言内容已被篡改。

## 11. 实验追溯模型

`experiment_inputs` 必须引用 `dataset_commit_id`，并把当时使用的 Changeset、版本摘要、Release 承诺摘要、实际病例和对象清单及实验子集摘要保存为独立快照。实验输入快照不随数据集后续升级、Ref 移动或后续 Release 自动改变。

`experiments` 关键字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | 实验身份 |
| `name` | VARCHAR | 实验名称 |
| `owner_id` | UUID | 负责人 |
| `purpose` | TEXT | 实验目的 |
| `created_at` | TIMESTAMPTZ | 创建时间 |

`experiment_inputs` 关键字段：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | UUID | `experiment_input_id` 主键 |
| `experiment_id` | UUID | 实验 |
| `dataset_id` | UUID | 输入数据集身份快照 |
| `dataset_commit_id` | UUID | 输入版本 |
| `changeset_id` | UUID | 输入版本对应的 Changeset 快照 |
| `changeset_digest` | CHAR(64) | 从目标 Manifest v3 复制的 Changeset 摘要 |
| `dataset_manifest_digest` | CHAR(64) | 输入版本创建时冻结的 Manifest Digest |
| `dataset_merkle_root` | CHAR(64) | 输入版本创建时冻结的 Merkle Root |
| `release_commitment_digest` | CHAR(64) | 创建实验输入时已成功 Release 的承诺摘要；未发布输入为 NULL |
| `evidence_bundle_object_id` | UUID | NOT NULL，外键引用证据包描述对象 `file_objects(id)` |
| `evidence_bundle_digest` | CHAR(64) | NOT NULL，证据包描述对象摘要，必须等于该 File Object 的 SHA-256 |
| `evidence_verification_id` | UUID | NOT NULL，登记时所依据的已完成完整核验；与版本、Manifest、包对象/摘要组成复合外键，引用 `verification_records` |
| `case_list_json` | JSONB | 实际病例范围，按规范顺序保存 |
| `object_list_json` | JSONB | 实际影像和标注对象，按 `object_id` 排序 |
| `subset_manifest_digest` | CHAR(64) | 实验子集 Manifest Digest |
| `preprocess_config_digest` | CHAR(64) | 预处理配置摘要 |
| `code_commit_id` | VARCHAR | 代码版本 |

上述字段在实验输入创建时复制并冻结，不使用数据库外键实时值替代快照值。创建前必须按 §10 读取并核验完整证据依赖，确认包的目标 Commit/Manifest 和 Changeset 摘要与本次输入一致；后续独立复核仍要重新检查可获取性。证据字段不加入六字段 Subset Manifest v1。`release_commitment_digest = NULL` 明确表示创建输入时尚未成功 Release；若研究要求链上可追溯，必须选用已发布 Commit 并保存非空承诺摘要。实验输入创建后不允许原地修改冻结字段；更换 Commit 时可登记新的实验输入。同一 Commit 的不同子集、预处理配置或代码版本通过另建实验登记。已有实验运行保留原输入引用。

`evidence_bundle_object_id NOT NULL` 有意使首次实验登记依赖包就绪。lazy 未命中时先返回构建/核验任务，等待期间不创建 experiment_inputs 行；失败时保留任务诊断，成功后重新登记并一次写入冻结引用。包构建、依赖获取、完整重放和首次登记等待分别计时；已有包也不能跳过本次可获取性检查。此约束不改变 COMMITTED 的完整物化语义。

登记必须先保存本次核验记录，并按以下规则固定“当时依据哪一次 PASS”。身份/摘要等值由 §9.5 的复合外键约束；输入创建触发器在同一事务中锁定所引用的已完成记录（例如 `FOR SHARE`），检查下列条件后才允许插入，事务内不读取对象存储。事务提交后的记录保护由 §10 的终态冻结触发器承担：

1. `status = PASS`、`changeset_replay_status = PASS`、`verification_scope IN (EVIDENCE_REPLAY, FULL)`、`evidence_availability = AVAILABLE`，且 `completed_at`、`report_object_id` 均非空。
2. `commit_id = dataset_commit_id`，Manifest expected/actual 均等于 `dataset_manifest_digest`；Changeset expected/actual 均等于输入 `changeset_digest`，Merkle expected/actual 均等于 `dataset_merkle_root`。所需摘要必须非空，不能让 SQL NULL 比较绕过条件。
3. 记录的 `evidence_bundle_object_id` 与输入相同，包 expected/actual 均非空并等于输入 `evidence_bundle_digest`；登记核验请求须预先固定该期望包摘要，不能借用仅取回包描述对象的记录。
4. 输入有非空 `release_commitment_digest` 时，验证须为 `CHAIN_ANCHOR`，承诺 expected/actual 均等于该值；未发布输入则为 `LOCAL_SNAPSHOT`，输入及验证的承诺摘要均为 NULL。不能将本地快照 PASS 表述为链上验证。

所引用的记录来自本次登记流程的完整核验；幂等重试可复用该流程已完成的记录，不因旧报告曾为 AVAILABLE 就跳过新登记的可获取性检查。输入创建后 `evidence_verification_id` 与其他冻结字段一样不可修改；后续重验追加新记录，不替换原登记依据。以上均为链下业务约束，不进入证据包描述、Subset Manifest v1 或其他冻结摘要协议。

### 11.1 实验子集 Manifest v1

`subset_manifest_digest` 必须由确定性子集 Manifest 计算，不得使用对象清单的临时拼接或数据库导出的非规范 JSON。子集 Manifest 对象固定为：

```json
{
  "subset_manifest_schema_version": "1.0",
  "canonicalization_scheme": "RFC8785-JCS",
  "dataset_id": "...",
  "dataset_commit_id": "...",
  "dataset_manifest_digest": "...",
  "entries": []
}
```

```text
subset_manifest_digest = SHA256(JCS(subset_manifest_object))
```

约束：

1. `entries` 的元素与正式 Manifest 的文件条目字段集合完全一致，按 `object_id` 排序，JCS 序列化；
2. `entries` 必须逐字段复制自该 Commit 的 `manifest_entries`，不得为子集重新推导路径、格式、元数据摘要或语义摘要；
3. `entries` 必须是该 Commit 文件条目的子集，出现不属于该 Commit 的 `object_id` 时视为错误；
4. 即使子集覆盖全部条目，`subset_manifest_digest` 也不会等于 `dataset_manifest_digest`，因为顶层对象不同；两者不得互相替代；
5. 子集 Manifest 对象建议写入不可变对象存储并在实验记录中保存其对象标识，便于复核，但不参与 Release 摘要；
6. 子集为空时 `entries = []` 合法，但必须显式记录，不能与“未记录子集”混用（后者应拒绝创建实验输入）；
7. `subset_manifest_schema_version` 固定为 `"1.0"`，条目字段白名单与 [6.1 节](#61-manifest-字段和编码约束) 完全一致，新增字段必须递增版本号。

子集 Manifest 不是 Release 承诺的一部分，也不进入 `merkle_root`；它只表达“这次实验实际用了哪些对象”，因此无法用 `dataset_manifest_digest` 替代。

冻结测试向量见 [subset-manifest-v1-test-vectors.json](./fixtures/archive-v3/subset-manifest-v1-test-vectors.json)。子集 Manifest 六字段结构仍为 v1；archive-v3 复制 v3 冻结条目并绑定新的 dataset_manifest_digest，重新计算子集摘要。

实验运行建议保存：

- 代码仓库地址和 commit；
- 参数规范化摘要；
- Python、Rust 和依赖版本；
- 容器镜像摘要；
- 运行时间和硬件信息；
- 输入版本和输出产物。

## 12. 版本操作的确定性契约

### 12.1 ObjectState v1 与 Changeset v1

ObjectState 必须完整包含以下字段，不允许额外顶层字段：

| 字段 | 约束 |
|---|---|
| object_state_schema_version | 固定字符串 1.0 |
| object_id | 稳定、非 NIL、小写规范 UUID |
| case_id、role、format、relative_path | 与 Manifest 约束相同；role 为小写 |
| size_bytes、sha256 | 已验证不可变文件的大小与内容摘要 |
| metadata_snapshot | 完整规范元数据；含适用的 semantic 与 annotation_targets |

File Object ID、存储位置和 Orthanc ID 不进入规范对象；物理文件通过 sha256 解析到 READY 的 File Object。`object_state_digest = SHA256(JCS(ObjectState))`。状态不得从当前业务表动态补齐，纯元数据更新也属于版本变化。

Changeset v1 固定为十个字段：changeset_schema_version、dataset_id、parent_commit_id、parent_manifest_digest、author_id、authored_at、message、restored_from_commit_id、restored_from_manifest_digest、items。schema 为 1.0；时间为服务端 UTC 毫秒串 `YYYY-MM-DDTHH:mm:ss.sssZ`；author 来自认证用户。数据库 Changeset ID、workspace_id 不参与摘要；Changeset 不引用自身摘要或子 Commit 摘要，避免循环。

items 按 object_id 规范字节顺序排序且不重复；每项仅含 object_id、change_type、before_state、after_state。前后为完整 ObjectState 或 null：新增 before=null，删除 after=null；禁止两者同空或相等。类型由状态比较决定，不能信任客户端标签。根提交所有成员为 ADDED；空根合法，非根无变化提交只允许显式恢复操作。

重放先校验 before_state 等于父快照，再应用全部项，最后验证路径唯一性和标注关联。原子交换路径、成对替换影像/标注不应因中间状态暂时冲突而失败。必须满足 `Apply(parent_snapshot, changeset.items) == commit_snapshot`，随后生成 Manifest 并验证 Changeset 摘要绑定。

### 12.2 影像—标注版本绑定

annotation 的 metadata_snapshot 必须包含非空 annotation_targets 数组，每项严格为 object_id、file_sha256、semantic_metadata_digest。目标按 object_id 排序且不重复；必须存在于同一候选快照、role=image、病例相同，文件与语义摘要均须匹配。非 DICOM/NIfTI 目标的语义摘要可以为 null。Series 级标注展开为确定的成员列表，不能动态查询当前 Series。

影像内容或语义改变导致 ANNOTATION_TARGET_STALE；被引用影像删除导致 ANNOTATION_TARGET_MISSING。用户必须同时提交经确认的新标注/新绑定，或显式移除旧标注，系统不得自动重绑。仅路径变化不会使绑定失效。该机制验证关联一致性，不证明临床标注正确或空间配准有效。

annotation_targets 已经由 metadata_digest 和完整 Changeset 状态承诺，不增加 Merkle 叶子字段。非 annotation 对象禁止携带该字段；原始患者身份信息不进入规范元数据。

### 12.3 暂存与部分提交

Stage 固定当前净变化的 before/after 状态、来源修订和状态摘要。后续编辑只推进工作区状态及 lock_version。“暂存 A 后编辑 B”必须提交 A，B 保留为新基准上的剩余修改；暂存后撤销到旧基准，也不能隐式取消已暂存 A。

成功提交后，以提交前的工作区可见状态为目标、新 Commit 为基准，重算剩余净变化；只清理已消费的暂存项。未暂存新增、删除、修改以及暂存后的编辑均保留。Workspace 回到 OPEN，更新基准和 Ref 版本并递增 lock_version。失败不清理工作区或暂存内容。

### 12.4 并发、幂等与事务边界

1. 接受请求时校验权限、Idempotency-Key 和 expected_workspace_lock_version。规范请求摘要覆盖 workspace_id、target_ref_id、author_id、message、expected_workspace_lock_version。目标 Ref 取自工作区的固定绑定，作者取自认证上下文。同键同载荷返回原结果，即使工作区后来已推进。新请求固定候选 UUID、服务端时间、工作区修订号、暂存摘要、目标 Ref 身份及其预期头部和版本，工作区进入 COMMITTING。
2. 准备候选：根据冻结输入，在最终数据库事务之外计算 Changeset、完整状态、Manifest 和 Merkle，保存可恢复候选载荷。重试复用身份、时间和输入；瞬时故障续跑原请求，确定冲突或数据错误才置 FAILED。
3. 最终事务遵循**晚锁 `dataset_refs` 顺序（D-089）**：先无锁预检目标 Ref 跳过已明显过期的候选；依次写入 Changeset、Commit、Manifest 并批量 `COPY` 成员表（语句级转换表触发器一次性核对 `created_in_xact` 与全部新引用 `file_objects.content_status='READY'`）；最后按固定的 `dataset_id`、`target_ref_id` 单行锁定目标 Ref，复核写权限、ACTIVE 状态、工作区和冻结输入，仅当该行的 `target_commit_id` 与 `expected_target` 相同（允许同为空）、`lock_version` 等于 `expected_version` 且新 Commit 直接以该头部为父时，推进该 Ref 并递增 `lock_version`。头部或版本变化时回滚并返回 `REF_MOVED`，目标已归档时返回 `BRANCH_ARCHIVED`。
4. 同一事务保存剩余编辑、清理已消费暂存、写入请求成功结果和 REF_ADVANCED 审计。最终事务不进行外部对象 I/O、全文件哈希或链上调用，但全量成员写入仍随 N 增长。候选未成功时不是可发布 Commit。
5. 首版不暴露 detached Commit：候选准备与目标 Ref 推进分阶段，最终可见 Commit、目标 Ref 更新及推进审计原子生效。同一 Ref 的 CAS 是串行竞争点，其代价由 04 E1b 测量。Release 独立处理，不进入 Commit 事务。

普通 OPEN Workspace 的 refresh 使用保守三方比较：本地工作区或暂存涉及的任何 object_id，只要旧基准与目标 Ref 新头的对象状态不同，就返回 OBJECT_CONFLICT，展示 base/local/remote。无对象冲突仍要检查最终路径唯一性与标注绑定；全部通过才整体更新基准与 Ref 版本，否则工作区保持原样。解决后重新暂存、以新键提交。首版不自动合并 DICOM、NIfTI 或二进制标注内容。恢复工作区返回 RESTORE_RESTART_REQUIRED，必须从目标 Ref 新头重新生成完整恢复差异。

### 12.5 增量处理与按需读取边界

只有服务端读回校验通过、READY 且不可覆盖的 File Object 可复用摘要。普通 Release 和 FULL 均读回当前目标快照的全部引用文件。EVIDENCE_REPLAY 依 §10.2 检查原始证据并重放历史。

每个 Commit 保留完整状态、清单和规范 Manifest，因此快照写入/规范化包含 O(N) 工作；Changeset 项数才随改动量 Δ 增长。完整清单是为可验证性和直接恢复付出的代价。内容寻址去重减少存储，Rust 并行哈希针对计算成本，递归派生仅针对指定历史索引；各项收益分别实测，不能归并成“借鉴 Scion 使整个提交达到 O(Δ)”。首版使用批量写入、受控内存、按需读取与异步派生索引，不改变正式摘要算法。

分页、导出和实验输入必须固定 commit_id，贯穿整个遍历。导出冻结授权后的具体 object_id 集合及子集 Manifest，缓存命中仍需授权。服务端数据库索引可加速对象定位，但冷启动独立验证者仍须取得和解析完整扁平 Manifest；分页 API 不等于协议已经支持可独立验证的稀疏清单。

共享树和分块清单的立项判据见 04 E1c：量化清单解析时间、子集定位时间、元数据读取字节和增量更新成本，并保持同等验证强度。原型只作为派生查询表示，不替换 Manifest v3；只有达到预先规定的瓶颈与收益阈值，才讨论新的正式协议。不得宣称当前平面 SHA-256 或位置式 Merkle v1 的插入删除天然为 O(log N)。

### 12.6 L0 实现优化与延期边界

L0 不改变任何规范字节或 COMMITTED 语义，允许以下优化：

1. **Merkle 层节点缓存。** 缓存绑定来源 Manifest Digest、Merkle v1 和构建器版本，使用前确认来源及缓存完整性。成员不变时重算变化叶子到根的去重路径；排序末尾纯追加时更新边界，奇数节点仍按 06 的复制规则计算。前者哈希工作为 O(Δ_t log N_t)，批量纯追加为 O(Δ_t+log N_t)。任何删除或中间插入可保守回退全量，不能把“新增对象”自动视为末尾追加。层缓存持久空间 O(N_t)，构建/读取/复制/校验成本另计。
2. **规范条目字节缓存。** 对已验证的不可变条目生成 JCS 字节及 SHA-256 内容身份；未变条目复用引用，变更条目重新规范化。按 object_id 的冻结顺序将条目与顶层字段拼接成与 JCS 完全相同的字节流，再计算完整 Manifest Digest；必须正确处理 UTF-16 键序、逗号、转义及空数组。只减少重复 JCS，仍扫描 M_t 字节。不得相信客户端给出的摘要与另一份条目内容相符，缓存取回只能指向已验证的固定字节。
3. **不可变派生对象缓存。** 以来源摘要、类型/参数和构建器版本定位，内容以 payload/index digest 寻址，可跨 Ref 推进复用。简写 `(source_manifest_digest, builder_version)` 仅在 builder_version 已唯一标识类型与所有参数时成立；DIFF 的另一侧摘要不能省略，实际查找键继续遵守 §4.16。并发任务去重仍受唯一约束控制，权限、容量回收、损坏校验和缺失补建仍需处理，不能概括为“完全不需协调”。

所有优化路径都必须与未修改的全量参考实现比较，`incremental_root == full_root`、`streamed_manifest_bytes == JCS(manifest)`，一致率必须 100%。独立验证者不能把来源标签当成证据，仍读取声明验证范围的规范原文。补充向量与跨实现测试入口见 04 E1d/§14.2。

L1 暂不采纳：成功 Commit 仍要求完整成员、Manifest 和冻结摘要与目标 Ref 更新原子可见，不能先写摘要再后台补全成员。可确定性重建说明有派生性质，不自动撤销当前物化保证；未来改变必须另立决策、迁移和恢复方案。L2 的新树形协议只保留 E1c 的立项判据。本轮可执行 L0 模块仅演示算法核，未接入 Commit Service；其可变工作缓存是调用者独占的临时状态，不是可修改的历史共享对象。

## 12.7 命名分支与固定目标 Ref

2026-11-19 按 D-082 采纳分支扩展。一个 Dataset 只有一个 `main` Ref，`main` 持续维护基础数据；WORK Ref 以稳定 ID 表示用途或加工方案路径。WORK Ref 创建时固定 `source_ref_id`、明确 `base_commit_id`、`fork_manifest_digest`、来源头部和来源 `lock_version`，基点必须是来源头部同数据集祖先链中的已提交 Commit。创建分支不生成空 Commit，也不复制已有 File Object 或快照成员。

Commit 仍是完整、不可变、单父快照。父 Commit 可以有多个后继，分支不提供 merge、rebase、自动同步或强制移动引用。Workspace 和 Commit Request 都保存不可替换的 `target_ref_id`，提交最终事务锁定该 Ref，并同时校验 `target_commit_id`、`lock_version`、Workspace 修订和 `new_commit.parent_commit_id`。不同 Ref 即使指向同一 Commit，也不能通过 Commit 反查目标。冲突返回 `REF_MOVED`，归档目标返回 `BRANCH_ARCHIVED`，编辑内容和暂存保持可恢复。

WORK Ref 只允许 ACTIVE → ARCHIVED，main 不可归档。归档不删除 Commit、Manifest、Release 或实验输入；已有 Workspace 可读但不能继续编辑、暂存、refresh 或提交。需要续作时从归档历史的明确 Commit 创建新 Ref。WORK 的恢复区间为从 fork 基点到当前头的自身祖先区间，main 的恢复区间为从根到当前头的自身祖先区间，两者均包含端点。越界返回 `RESTORE_OUTSIDE_BRANCH_HISTORY`。

分支元数据用于组织和权限检查，不进入 Manifest v3、Merkle v1 或 ReleaseCommitment。发布、导出、验证和实验输入固定具体 `commit_id` 及摘要，不能以可变分支名作为证据身份。分支隔离不等于读取权限隔离，完整加工来源证明也不由普通导入自动产生。物化成员表与 Manifest 条目仍按每个不同 Commit 保存，单纯创建 Ref 不增加成员行。

## 13. 首版之后的扩展问题

以下事项不影响已经冻结的 Manifest v3 / Merkle v1 契约：

- 是否扩展多父版本和跨分支合并；
- 是否保存全部 Merkle proof；
- NIfTI 语义差异是否进入首轮论文主实验；
- 是否增加个人钱包用户签名或 EIP-712 授权发布。

`manifest_digest` 绑定版本身份、父摘要及 changeset_digest。`commitment_digest` 使用相同 JCS 规范和 SHA-256。数据库内部共享或检查点以容量实测和完整重建等价性为依据。若改变权威清单字节、Merkle 承诺或独立验证规则，须另定协议版本及历史兼容方案。

