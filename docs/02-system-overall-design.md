# 系统总体设计说明书

## 0. 文档信息

- 文档版本：`0.27`
- 更新时间：2026-12-26
- 当前状态：业务系统尚未开工；仓库已有 Stage 0 契约、参考实现、工程脚手架与 `datasets/` 真实医学影像子集。D-086—D-091 已确定“五语协同、双端互补”的 `.NET 10 (LTS)` 终局架构、实测影像接入细则、100K 批量/质检门禁/晚锁契约、Git+Scion 六项领域扩展及经用户批准的**病例分片双层 `Manifest v4` + `CaseShard v1` + `Merkle v2`** 正式协议基线，目标业务系统尚未实现。
- 契约依赖：Manifest v3、Merkle v1、ReleaseCommitment 编码契约、版本与发布状态字段均以 03 号文档为准，本文只描述职责和时序
- 目标架构详述：[目标架构与转型迁移方案](./09-target-architecture-and-transition-plan.md)

## 1. 设计原则

1. 以不可变版本为可信追溯的基本单位；
2. 影像文件和患者隐私数据留在链下；
3. 区块链只保存可验证的摘要和必要证明信息；
4. C# / .NET 10 (LTS) 平台主干是业务规则、权限、事务、状态机、审计与同步快速影像头提取的唯一事实源；
5. Temporal 负责跨语言可靠编排（C# Worker 负责核心状态工作流，Python Worker 负责像素级脱敏/3D 空间深度质检与科研加工），区块链负责外部存证，Orthanc 负责标准 DICOM 服务；
6. Rust 通过稳定 C ABI 与流式 Merkle 句柄提供纯计算算力，Python 专注 `pydicom`/`nibabel`/`SimpleITK`/`MONAI` 深度质检 Activity、科研 SDK 和实验基线；
7. 先交付桌面端驱动的最小发布与核验闭环，再补齐全量 API、Web 影像门户、Temporal 故障实验和原生加速。

## 2. 总体架构

```text
┌────────────────────────────────────────┐    ┌──────────────────────────────────────────┐
│ Avalonia 11 + .NET 10 桌面科研工作台    │    │ Web 审阅与专业影像门户（Next.js）          │
│ Semi/Ursa UI，Win/Linux 跨平台          │    │ OHIF Viewer + DICOMweb + NiiVue           │
│ 本地扫描/秒传预检、2D 快检、Diff、离线  │    │ 审核、发布、报告、血缘与 MPR/3D 双版对比   │
└──────────────────┬─────────────────────┘    └───────────────────┬──────────────────────┘
                   └─────────────────────┬────────────────────────┘
                                         │ REST / DICOMweb
             ┌───────────────────────────▼───────────────────────────┐
             │      C# / .NET 10 (LTS) 平台主干（唯一业务事实源）      │
             │ ASP.NET Core 10 · MedProvenance.Protocol              │
             │ SQL-First Npgsql/COPY + EF Core 10 · OIDC · RBAC      │
             │ 同步头解析：fo-dicom + NIfTI 头读取（保 201 契约）      │
             └──────────────┬───────────────────────┬────────────────┘
                            │                       │
                 ┌──────────▼──────────┐  ┌─────────▼──────────────────────┐
                 │ Rust C ABI 算力核     │  │ Temporal 跨语言编排             │
                 │ SHA-256/JCS/流式Merkle│  │ C# Worker(mvm-default)：主流程  │
                 │ Rayon 复用池与缓冲    │  │ Python Worker(imaging-qc)：深度 │
                 └──────────┬──────────┘  └─────────┬──────────────────────┘
                            │                       │
       ┌────────────────────▼──────┐  ┌─────────────▼──────────┐
       │ PostgreSQL 16 + MinIO      │  │ Orthanc / DICOMweb      │
       │ 业务状态 + 不可变 CAS 对象  │  │ 标准 PACS 与影像服务     │
       └───────────────────────────┘  └─────────────────────────┘

       ┌──────────────────────────┐  ┌────────────────────────────┐
       │ C# Signer + Nethereum     │  │ Hyperledger Besu + QBFT     │
       │ 私钥隔离、mTLS、Nonce 围栏 │  │ AnchorRegistry.sol 存证    │
       └──────────────────────────┘  └────────────────────────────┘
       ＋ OpenTelemetry / Prometheus / Grafana
```

上图中的 .NET 10 业务主干、C# Worker、C# Signer、Avalonia 桌面工作台、Python 深度质检 Worker 和真实 Temporal 执行链路均将在纯净绿地 `src/` 与 `services/imaging-worker/` 中直接实施（Stage 0 旧 Python 占位目录已清理）。

版本控制核心链路为：

```text
Workspace + Staging Index
          ↓
Changeset Engine
          ↓
Content-addressed File Objects
          ↓
Snapshot + Manifest Engine
          ↓
Dataset Commit
          ↓
Merkle Verification Engine
          ↓
Blockchain Release Record
```

Derived Index 从 Dataset Commit、Changeset 和 Manifest 派生，用于加速对象历史、病例历史、版本 Diff 和统计查询。Derived Index 可删除并重建，不作为可信状态的唯一来源。

## 3. 模块边界

### 3.1 客户端与交互模块

负责 Workspace、Staging、Changeset 预览、Commit 状态、Release 状态、任务查询和影像浏览入口。Next.js Web 端面向审阅和专业影像门户；Avalonia 桌面端面向本地批量处理、离线核验和科研工作台。两个入口都不直接决定版本摘要，也不直接修改已创建的 Commit，所有版本和存证操作通过 ASP.NET Core API 发起。

### 3.2 数据集模块

负责数据集元数据、数据对象归属、病例和影像索引。数据集模块不负责区块链交易，也不在业务表中复制大文件内容。

### 3.3 版本模块

负责 Workspace、Staging Index、Changeset、Dataset Commit、Dataset Ref、父子关系、差异计算和恢复。Commit 创建后不可直接编辑，Release 失败不影响 Commit。

### 3.4 指纹模块

负责文件级哈希、Manifest 规范化和 Merkle Tree。目标实现由 Rust C ABI 提供纯计算核，由 .NET 通过 P/Invoke 调用，Python Activity 通过 `ctypes`/`cffi` 或专用绑定调用。Rust 不拥有业务规则、数据库连接或状态转换。

### 3.5 存证模块

负责链上业务键、合约调用、交易提交、回执确认、事件解析和链上查询。目标实现由 C# Signer/Nethereum 隔离私钥并串行管理 nonce；存证模块不读取医学影像内容。

### 3.6 验证模块

负责取得不可变版本证据包、核验 Changeset 和父摘要链、独立重放，并从链下文件重新构建摘要，与数据库和链上摘要逐级比较。目标实现由 C# Temporal Worker 协调；桌面端可以在取得证据包和适用信任根后离线执行同一套协议核。报告区分内容不匹配、证据不可获取及验证范围，字段规则见 03 §10。

### 3.7 实验模块

负责记录实验所使用的版本、摘要、代码、参数、环境和产物。实验模块引用版本，不复制版本内容。

### 3.8 Workspace 和 Staging 模块

Workspace 绑定一个基准 Dataset Commit，保存用户尚未提交的文件、元数据和对象关系变化。Staging Index 保存本次 Commit 明确选择的变化项，并支持最终状态预览。

### 3.9 Changeset 模块

Changeset 采用追加式记录，保存父 Commit、变化类型、逻辑对象、前后状态和操作者。Changeset 只记录相对于父 Commit 的增量变化，不复制未变化对象。

### 3.10 内容寻址存储模块

File Object 以 SHA-256 作为内容身份，数据库通过唯一约束实现相同字节复用。对象存储键与摘要身份分离，已发布物理对象禁止覆盖。

### 3.11 快照和派生索引模块

Snapshot & Manifest Engine 根据 Staging 后的完整状态生成不可变 Manifest 和 Dataset Commit。Derived Data Engine 用同类型父索引加本次 Changeset 递归派生对象历史和病例历史；Diff、统计暂独立构建。索引丢失时必须能够重建，索引摘要和原始证据包职责分开。

## 4. REST API 设计

字段级权威实现契约为[OpenAPI 3.1](./contracts/openapi.yaml)（59 paths / 69 ops / 117 schemas / 35 errors），包含分页、请求体、异步状态、完整类型与错误响应；[错误映射](./contracts/errors.md)区分 HTTP 错误与验证结论。目标实现由 ASP.NET Core 10（`.NET 10 LTS`）提供；Stage 0 的 Python 协议包、Worker 骨架和验证脚本只承担参考与迁移承接，不形成并列业务 API。D-087/D-089/D-090/D-091 新增的数据集作用域预检、批量对象注册、批量工作区变更、批量取消暂存、临床语义稀疏视图解析、病例分片列表、病例级 Merkle v2 两级包含证明、训练划分防泄露门禁、病例撤回爆炸半径反演与合规清理工作区端点均在该文件定义，桌面端和 Web 端可据此生成类型或 mock。

API 基础路径为 `/api/v1`。所有写操作返回资源状态或异步任务状态，前端不直接访问 PostgreSQL、对象存储或区块链节点。

### 4.1 数据集和版本

| 方法 | 路径 | 用途 | 成功响应 |
|---|---|---|---|
| `POST` | `/datasets` | 创建数据集 | `201 Dataset` |
| `GET` | `/datasets` | 分页查询数据集 | `200 DatasetPage` |
| `GET` | `/datasets/{dataset_id}` | 查询数据集详情 | `200 Dataset` |
| `PATCH` | `/datasets/{dataset_id}` | 更新数据集名称/描述或归档 | `200 Dataset` |
| `POST` | `/datasets/{dataset_id}/files` | 上传物理文件字节并绑定至数据集（用于既有对象修订） | `201 FileUpload` |
| `POST` | `/datasets/{dataset_id}/files/preflight` | 数据集作用域秒传预检（仅核对当前数据集已授权 READY 文件） | `200 FilePreflightResponse` |
| `POST` | `/datasets/{dataset_id}/objects` | 创建逻辑对象并上传文件 | `201 ObjectUpload` |
| `POST` | `/datasets/{dataset_id}/objects:batch-register` | 基于本数据集已授权 READY 文件免传字节批量注册新逻辑对象（上限 1000 项） | `201 ObjectBatchRegisterResponse` |
| `POST` | `/datasets/{dataset_id}/workspaces` | 创建 Workspace | `201 Workspace` |
| `GET` | `/workspaces/{workspace_id}` | 查询 Workspace 状态 | `200 Workspace` |
| `GET` | `/workspaces/{workspace_id}/changes` | 分页查询工作区未提交变更清单 | `200 WorkspaceChangePage` |
| `POST` | `/workspaces/{workspace_id}/changes` | 在 Workspace 中记录单个变化 | `201 WorkspaceChange` |
| `POST` | `/workspaces/{workspace_id}/changes:batch` | 批量记录工作区净变化（单批 1–1000 项，单事务推进一次修订） | `200 BatchChangeResponse` |
| `GET` | `/workspaces/{workspace_id}/staging` | 查询工作区当前暂存索引 | `200 StagingIndex` |
| `POST` | `/workspaces/{workspace_id}/staging` | 将指定或全部变化（`stage_all`）加入 Staging Index | `200 StagingIndex` |
| `POST` | `/workspaces/{workspace_id}/staging:unstage-batch` | 批量取消指定或全部已暂存项，保留编辑 | `200 StagingIndex` |
| `GET` | `/workspaces/{workspace_id}/staging/preview` | 预览最终状态 | `200 StagingPreview` |
| `POST` | `/workspaces/{workspace_id}/close` | 关闭不再使用的工作区 | `200 Workspace` |
| `POST` | `/workspaces/{workspace_id}/commit` | 接受幂等提交请求 | `202 CommitRequest` |
| `GET` | `/commit-requests/{request_id}` | 查询提交状态及成功 Commit | `200 CommitRequest` |
| `POST` | `/workspaces/{workspace_id}/refresh` | 将无冲突普通工作区调整到目标 Ref 新头部 | `200 Workspace` |
| `DELETE` | `/workspaces/{workspace_id}/staging/{object_id}` | 取消暂存，保留编辑 | `200 StagingIndex` |
| `GET` | `/datasets/{dataset_id}/commits/{commit_id}/objects` | 分页读取固定快照 | `200 ObjectPage` |
| `GET` | `/datasets/{dataset_id}/commits/{commit_id}/changeset` | 分页查询冻结 Changeset 元数据与变更项 | `200 ChangesetDetail` |
| `POST` | `/datasets/{dataset_id}/commits/{commit_id}/exports` | 冻结成员清单的按需导出 | `202 ExportJob` |
| `GET` | `/datasets/{dataset_id}/commits/{commit_id}` | 查询 Commit 和摘要 | `200 DatasetCommitDetail` |
| `GET` | `/datasets/{dataset_id}/commits/{commit_id}/diff?against={id}` | 比较两个 Commit | `200 CommitDiff` |
| `POST` | `/datasets/{dataset_id}/commits/{commit_id}/restore` | 从历史 Commit 创建 Workspace | `201 Workspace` |
| `GET` | `/datasets/{dataset_id}/refs` | 查询 Dataset Ref | `200 DatasetRefPage` |

### 4.2 验证、链上和实验

| 方法 | 路径 | 用途 | 成功响应 |
|---|---|---|---|
| `POST` | `/datasets/{dataset_id}/commits/{commit_id}/verify` | 发起完整性验证 | `202 VerificationJob` |
| `GET` | `/datasets/{dataset_id}/commits/{commit_id}/verifications` | 分页查询 Commit 的完整性验证历史 | `200 VerificationPage` |
| `GET` | `/verification/{verification_id}` | 查询验证结果 | `200 VerificationRecord` |
| `GET` | `/datasets/{dataset_id}/commits/{commit_id}/evidence?expected_manifest_digest={digest}` | 按固定 Commit 解析、生成并获取证据包 | `200 EvidenceBundle` 或 `202 EvidenceBuildJob` |
| `GET` | `/datasets/{dataset_id}/commits/{commit_id}/evidence/{evidence_bundle_digest}` | 获取已固定摘要的证据包，支持完整离线导出 | `200 EvidenceBundle` |
| `POST` | `/datasets/{dataset_id}/commits/{commit_id}/release` | 发起链上 Release | `202 ReleaseRequest` |
| `GET` | `/datasets/{dataset_id}/commits/{commit_id}/release` | 查询 Release Record | `200 ReleaseRecord` |
| `GET` | `/release-requests/{release_request_id}` | 轮询发布请求状态 | `200 ReleaseRequest` |
| `GET` | `/chain/transactions/{tx_hash}` | 查询链上交易 | `200 ChainTransaction` |
| `GET` | `/experiments` | 分页查询当前用户有权访问的实验列表 | `200 ExperimentPage` |
| `POST` | `/experiments` | 创建实验记录 | `201 Experiment` |
| `POST` | `/experiments/{experiment_id}/inputs` | 登记固定证据包的实验输入；包未就绪先构建 | `201 ExperimentInput` 或 `202 EvidenceBuildJob` |
| `POST` | `/experiments/{experiment_id}/runs` | 记录实验运行 | `201 ExperimentRun` |
| `GET` | `/experiments/{experiment_id}` | 查询实验及输入版本 | `200 ExperimentDetail` |
| `GET` | `/datasets/{dataset_id}/workspaces` | 列出可编辑工作区 | `200 WorkspacePage` |
| `GET` | `/exports/{export_id}` | 轮询导出任务 | `200 ExportJob` |
| `POST` | `/datasets/{dataset_id}/branches` | 创建用途分支 | `201 DatasetRef` |
| `GET` | `/datasets/{dataset_id}/branches` | 按名称、用途、状态筛选分支 | `200 DatasetRefPage` |
| `POST` | `/datasets/{dataset_id}/branches/{ref_id}/archive` | 归档用途分支 | `200 DatasetRef` |
| `GET` | `/evidence-jobs/{job_id}` | 轮询证据包构建 | `200 EvidenceBuildJob` |
| `POST` | `/release-requests/{release_request_id}/abandon` | 发起发布放弃（服务端关闭栅栏并自行组装不可变放弃证据） | `200 ReleaseRequest` |
| `GET` | `/auth/configuration` | 获取机构登录配置 | `200 AuthConfiguration` |
| `GET` | `/datasets/{dataset_id}/commits/{commit_id}/objects/{object_id}/viewer` | 获取指定版本的浏览地址 | `200 ViewerSource` |
| `GET` | `/users/me` | 读取当前身份 | `200 UserProfile` |
| `GET` | `/datasets/{dataset_id}/members` | 查看成员 | `200 MemberPage` |
| `POST` | `/datasets/{dataset_id}/members` | 授予成员角色 | `200 DatasetMember` |
| `DELETE` | `/datasets/{dataset_id}/members/{user_id}` | 撤销成员 | `200 DatasetMember` |
| `POST` | `/datasets/{dataset_id}/subjects` | 登记去标识病例 | `201 Subject` |
| `GET` | `/datasets/{dataset_id}/subjects` | 查询已授权病例 | `200 SubjectPage` |
| `GET` | `/datasets/{dataset_id}/commits` | 读取固定分支头的祖先历史 | `200 CommitPage` |
| `GET` | `/datasets/{dataset_id}/audit-events` | 查看数据集审计 | `200 AuditPage` |
| `GET` | `/datasets/{dataset_id}/commits/{commit_id}/indexes` | 获取可用派生索引（含 `MERKLE_TREE`） | `200 IndexPage` |
| `POST` | `/datasets/{dataset_id}/commits/{commit_id}/views:resolve` | 解析固定 Commit 的临床语义稀疏视图与冻结子集摘要 | `200 ClinicalViewManifest` |
| `GET` | `/datasets/{dataset_id}/commits/{commit_id}/proofs/merkle` | 导出单对象或病例级轻量 `Merkle v2`/`v1` 包含证明（100K 单叶 ~544 B） | `200 MerkleProofBundle` |
| `GET` | `/datasets/{dataset_id}/commits/{commit_id}/shards` | 分页获取 `Manifest v4` 病例分片承诺及可选 `CaseShard v1` 下载链接 | `200 CaseShardPage` |
| `POST` | `/datasets/{dataset_id}/splits:validate` | 校验固定 Commit 跨划分零病例与零物理像素泄露 | `200 SplitGuardReport` |
| `GET` | `/datasets/{dataset_id}/subjects/{subject_id}/blast-radius` | 反向追踪指定病例受影响的 Commit、Ref、发布与实验血缘 | `200 SubjectBlastRadius` |
| `POST` | `/datasets/{dataset_id}/subjects/{subject_id}/redaction-workspace` | 一键创建伦理撤回/脏病例合规清理工作区 | `201 RedactionWorkspaceResponse` |
| `POST` | `/experiments/{experiment_id}/runs/{run_id}/result` | 登记运行结果 | `200 ExperimentRun` |
| `POST` | `/experiments/{experiment_id}/runs/{run_id}/artifacts` | 登记运行产物 | `201 ExperimentArtifact` |

### 4.3 发布请求契约

首版采用**机构级发布钱包模式**。每个区块链网络由平台配置一个受授权的发布钱包，私钥只保存在独立签名服务中。研究人员不提交钱包地址，也不能让 Worker 代签其个人钱包交易。

`POST /datasets/{dataset_id}/commits/{commit_id}/release` 接受：

```json
{
  "release_note": "..."
}
```

请求必须携带 `Idempotency-Key`。`release_note` 只作为链下发布说明保存在 `release_requests.release_note`，不进入 `ReleaseCommitment`、Manifest、Merkle Root 或任何链上字段。后端验证当前用户对该数据集的发布权限，从服务端配置中选择机构发布钱包，并在同一数据库事务中创建 `release_request`、初始 `release_record`（`chain_anchor_id` 为空，等待复核通过后创建锚定记录）和 Outbox 事件。`release_requests.requested_by_user_id` 与 `release_records.published_by_user_id` 记录实际操作人员，`publisher_address` 记录机构钱包。响应为：

```json
{
  "release_request_id": "018f2b1c-0000-7000-8000-000000000001",
  "dataset_commit_id": "018f2b1c-0000-7000-8000-000000000002",
  "manifest_digest": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "merkle_root": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "commitment_digest": null,
  "publisher_address": "0x1111111111111111111111111111111111111111",
  "published_by_user_id": "018f2b1c-0000-7000-8000-000000000003",
  "tx_hash": null,
  "anchor_status": null,
  "status": "PENDING",
  "poll_url": "/api/v1/release-requests/018f2b1c-0000-7000-8000-000000000001",
  "release_note": null,
  "error_code": null,
  "created_at": "2026-11-26T12:00:00Z",
  "updated_at": "2026-11-26T12:00:00Z"
}
```

请求从冻结 Commit 取得 manifest_digest、merkle_root，从请求取得操作者和创建时间，从对应 Release Record 取得可空 commitment_digest，并在已创建 Chain Anchor 时返回可空 `anchor_status`（`PENDING`/`SUBMITTED`/`CONFIRMED`/`RECONCILE_FAILED`/`ABANDONED`）。交易网络取自所属 Anchor。两种发布响应优先选已确认且与该锚定事件匹配的交易，否则取已发送（SUBMITTED、UNKNOWN、REVERTED）且有哈希的最大 attempt_number；无结果返回 null。出现不同成功事件须同事务将三张发布表同步转入 `RECONCILE_FAILED`。`PREPARED` 尝试记录 `prepared_at`，`submitted_at` 在广播前可空。

发布完成后响应必须包含 `manifest_digest`、`merkle_root`、`commitment_digest`、`publisher_address`、`published_by_user_id`、`tx_hash`、`anchor_status` 和最终状态。链上 `publisher` 是机构钱包，链下 `published_by_user_id` 是实际操作者，两者不得混用。

同一 Commit 已有非 `FAILED` 的 Release Request 时，再次发起返回 `409 INVALID_STATE_TRANSITION`，`details` 中给出现有 `release_request_id`。上一次请求进入 `FAILED` 后，可以用新的 `Idempotency-Key` 对同一 Commit 重新发起，系统创建新的请求与记录，旧的失败记录保留为历史，规则见 [数据模型与版本规范第 5 节](./03-data-model-and-version-specification.md#5-commitrelease-和-chain-anchor-状态机)。

未来若支持研究人员使用个人钱包，必须新增用户自签名交易或 EIP-712 授权机制；仅绑定钱包地址不能证明用户授权 Worker 代签。

### 4.4 API 通用约束

- 分页使用 `limit`、`cursor`，默认按创建时间倒序；
- 所有写操作（`POST`、`PATCH`、`DELETE`）必须携带 `Idempotency-Key`，由专用请求表或通用 `idempotency_records` 持久化；
- 已提交版本（包括尚未 Release）的修改返回 `409 VERSION_IMMUTABLE`；
- 并发冲突分别返回 `409 REF_MOVED`、`WORKSPACE_MOVED`、`WORKSPACE_BUSY`；
- 对象/路径冲突返回 `409 OBJECT_CONFLICT` / `PATH_CONFLICT`，details 只包含授权可见条目；
- 恢复工作区 refresh 返回 `409 RESTORE_RESTART_REQUIRED`；
- 同键异载荷返回 `409 IDEMPOTENCY_KEY_REUSED`；
- 工作区变更或批量对象注册引用未绑定至当前数据集（`dataset_file_objects` 或本数据集历史成员）的 `sha256` 返回 `422 FILE_NOT_IN_DATASET`（越权探测返回 `403 FORBIDDEN`）；引用已被深度质检或人工隔离（`QUARANTINED`）的文件，或对含隔离文件的 Commit 发起 Release，统一返回 `409 FILE_QUARANTINED`；
- 训练/验证/测试划分校验或领域防泄露门禁检测到同一病例（`case_id`/`subject_id`）或相同物理像素（`sha256`）跨划分重叠时，返回 `409 SUBJECT_SPLIT_LEAKAGE`；
- 标注错误返回 `422 ANNOTATION_TARGET_REQUIRED` / `ANNOTATION_TARGET_MISSING` / `ANNOTATION_TARGET_STALE` / `INVALID_TARGET_ORDER`；
- 状态不允许转换时返回 `409 INVALID_STATE_TRANSITION`；
- 参数不满足契约模型（OpenAPI / 请求校验器）时返回 `422 VALIDATION_ERROR`；
- 资源不存在返回 `404 NOT_FOUND`；
- Orthanc、对象存储、Temporal 或 Besu 暂时不可用时返回 `503 DEPENDENCY_UNAVAILABLE`；
- 错误响应统一包含 `code`、`message`、`request_id` 和可选 `details`。

## 5. 数据流设计

### 5.1 数据导入（两级影像流水线）

```text
[可选] 桌面端 Rust 流式扫描 → POST /datasets/{id}/files/preflight（仅查本数据集授权域）
  ↓ 仅对 missing_in_dataset 发起上传
第一级：同步入库（.NET 10 主干，保持 201 契约）
  → 文件类型和大小校验 → 写入 staging 对象 → 读回计算 SHA-256
  → fo-dicom / 轻量 C# NIfTI 头解析器提取冻结白名单语义摘要与基础头字段脱敏检查
  → 复用或创建不可变 file_object(READY) 并绑定 dataset_file_objects
  → 追加 IMPORT_CHECK 审计并写入病例 / Study / Series / Instance 映射
  → DICOM 文件进入 Orthanc 内部投影索引
  ↓ 异步派发至 Temporal `mvm-imaging-qc` 队列（不阻塞 201）
第二级：深度质检（Python Worker：pydicom / nibabel / SimpleITK）
  → 像素级烧录文字/PHI 风险扫描、复杂压缩传输语法兼容性校验
  → 3D 体素维度与标注 Mask 仿射空间对齐校验 → 落盘结构化质检报告与审计
```

对象存储中的原始文件是文件内容的权威来源。Orthanc 负责 DICOM 服务和浏览，不使用 Orthanc 内部 ID 作为平台级唯一文件 ID。`.NET 10` 同步头解析与 Python `pydicom`/`nibabel` 必须遵循 [影像接入契约 §6](./contracts/imaging-ingest-contract.md#6-基于真实医学影像子集的接入与跨语言提取细则d-088)（DICOM 顶层 8 键、`SR→metadata`、三级标注目标展开、`DS`/NIfTI `datatype` 与 `-0.0` 精确规范化、`tcia-idc-ps315-v1` 脱敏 Profile、≥512 MiB 流式上传、`1000` 项预检/批量注册/批量变更分片与下载临时后缀过滤），并通过真实 `remind`/`prostatex`/`ct-org`/`brats`/`lidc` 样片交叉测试保证产出的 `semantic_metadata_digest` 100% 逐字节一致。

### 5.2 Workspace 到 Dataset Commit

上传阶段完成新增文件读回验证并登记不可变 READY 对象（按 `dataset_file_objects` 绑定所属数据集）；对 `preflight` 命中的本数据集既有 `READY` 文件可通过 `POST /datasets/{id}/objects:batch-register` 免传字节批量注册新逻辑对象。Workspace 保存净变化（100K 规模通过 `POST /workspaces/{id}/changes:batch` 每批 1–1000 项单事务写入），Stage 固定某次修订的完整状态（支持 `stage_all=true` 一键全选与 `staging:unstage-batch` 批量取消）。Commit 请求只接受 message 与 expected_workspace_lock_version，并要求 Idempotency-Key；作者来自认证上下文。响应包含 `request_id`、`target_ref_id`、`status`、`poll_url`，以及可空的 `commit_id`、`changeset_digest`、`manifest_digest`、`merkle_root`（进入 `COMMITTED` 后全部非空）。

顺序：持久化请求、冻结输入 → 准备完整 Changeset 与快照 → 计算 Changeset Digest、Manifest v3、Merkle v1 → 保存可恢复候选 → 最终数据库事务遵循**晚锁 `dataset_refs` 顺序（D-089）**（先无锁预检目标 Ref 跳过过期候选，写入 Changeset/Commit/Manifest 并批量 `COPY` 成员表且经语句级触发器一次性核对全部新引用 `file_objects.content_status='READY'`，最后单行锁并 CAS 推进目标 Ref）→ 保留剩余编辑、清理已消费暂存、记录 Ref 审计 → 请求 COMMITTED。摘要和外部 I/O 在最终事务外；全量快照批量写入仍在原子事务内。

CAS 必须同时匹配 Ref 目标与 lock_version，不能仅在准备前检查。最终冲突全部回滚，请求 FAILED，工作区 OPEN 并保留内容。普通工作区 refresh 请求包含 expected_workspace_lock_version；无对象冲突且路径/标注关联有效时更新基准，用户确认预览后使用新幂等键。恢复工作区遇到 Ref 移动必须重新生成恢复差异。

COMMITTED 表示完整状态、Changeset、Manifest 与摘要已冻结。首版不暴露 detached Commit，只有成功推进目标 Ref 的候选形成可见版本。这保留了准备与推进的阶段分离，但为审计主链选择了可见性与推进原子耦合，不能称为 Scion 的独立创建/独立 ref 模式。同一 Ref 的 CAS 竞争及失败候选的重算成本由 04 E1b 衡量。字段、幂等、失败恢复及事务边界见 03 §4.21、§12。Commit 不要求区块链在线。

### 5.2.1 命名分支与目标 Ref

每个数据集保留唯一 main，并允许多个稳定 ID 的 WORK Ref。分支创建固定来源 Ref、明确基点 Commit、来源头部和 lock_version；Workspace、Commit Request、refresh、restore 和最终提交都使用不可替换的 target_ref_id。分支之间不自动同步、不合并，发布和实验输入继续固定具体 Commit 与摘要。WORK Ref 只能 ACTIVE → ARCHIVED，main 不可归档。

### 5.2.2 服务端查询与派生索引

历史、Diff、统计由服务端计算；索引可在提交后主动异步构建，也可首次查询时按需构建，不阻塞 Commit。对象/病例历史按 `index(C) = apply(index(parent), changeset(C))` 生成不可变增量载荷，并绑定父索引和本次载荷摘要；具体类型与确定性规则以 03 §4.16 为准。缺失父索引从最近可用祖先递归补建；没有祖先时全量重建。来源摘要和 builder_version 必须匹配，Diff 还绑定另一侧摘要。main 推进不会使历史摘要对应索引失效。

对象分页按病例/对象过滤，但始终固定 commit_id。ExportJob 创建时固定 commit_id 和授权后的具体 object_id 集合，按需取文件并输出子集 Manifest v1；执行中不能重新解析 main。所有读取先检查数据集权限，内容哈希缓存不能绕过授权。

当前扁平 Manifest 的冷读取/独立核验仍须处理全量清单。服务端分页和文件按需下载的收益必须与清单解析、子集定位及增量更新成本分开测量；分块/层次化清单只按 04 E1c 的研究判据开展原型比较，不改变现行协议。

### 5.2.3 版本证据获取

证据解析接口必须匹配请求给定的 commit_id 与 expected_manifest_digest，不通过 main 自动换版；不匹配返回 `409 MANIFEST_MISMATCH`。包未构建时返回 202 和固定目标的 poll_url，构建完成后返回包摘要、描述对象及全部规范对象的授权下载方式。按包摘要获取时也必须校验其目标身份。下载地址是响应元数据，不进入包摘要；每次读取重新校验数据集和历史证据权限，摘要不能充当访问凭据。

解析服务通过现有 Commit、Changeset、Manifest 与 File Object 关系定位原始字节，按 03 §10.1 生成可缓存描述对象；取得过的包可直接按 SHA-256 解析，不新增证据业务表。描述对象及所有祖先原始对象组成离线可携带包，外部完整验证和实验输入登记检查其完整可获取性。普通 Release 不等待整包生成或祖先重放，亦不因此声称历史证据已全部可获取。接口可以返回缺失、权限或暂时不可达的明确原因，不能以数据库 JSON 副本替代缺失原文并报告成功。调用者仍须从外部锚定独立验证所有摘要。

首次登记实验输入时，若证据包尚未生成或核验完成，先返回 `202 EvidenceBuildJob` 与 poll_url，此时实验输入行尚未创建、不能启动运行；待整包可获取且重放通过，调用者重试登记，才在事务中写入非空包引用。失败返回明确原因，不能创建缺包输入再异步补 NULL。该等待是 lazy 构建转入必需工作后的可见延迟，E4 单独测量；不能隐藏在 Commit 或普通 Release 耗时中。

登记流程须先将本次完整核验保存为已完成、不可变的 `verification_records`，再把该记录的 `id` 写入 `experiment_inputs.evidence_verification_id`，与包引用同事务冻结。按 03 §11 的复合外键和创建触发器校验目标、摘要、PASS、重放、scope、可获取性及信任依据；单有包摘要或客户端声称 PASS 不足以登记。任务完成响应及成功登记响应返回该验证 ID，幂等重试复用同一次登记流程的结果；其他历史 PASS 不能自动替代本次可获取性检查。以后重验追加新验证记录，不改写登记时依据的记录或输入引用。

### 5.2.4 Git + Scion 融合增强与医学影像领域版本控制扩展（D-090）

在不修改五段冻结协议（Manifest v3 / Changeset v1 / ObjectState v1 / Merkle v1 / Subset Manifest v1 / ReleaseCommitment v3）和 42 表物理表总数的前提下，系统在工作区协作、派生视图、领域门禁、合规溯源与内容分发五层引入六项融合增强：

1. **带实时校验的临床语义稀疏虚拟挂载（Proof-Carrying Clinical-Sparse Mount）**：`POST /datasets/{dataset_id}/commits/{commit_id}/views:resolve` 绑定固定 `expected_manifest_digest`，按 `case_ids`/`roles`/`formats`/`modalities`/`split_tag` 过滤并默认剔除 `QUARANTINED`，返回按冻结 Subset Manifest v1 计算的 `subset_manifest_digest`、分页成员与可选短期授权下载链接。`medprovenance-sdk`（`ProofCarryingDataset` / PyTorch & MONAI `DataLoader`）与本地 `mvm-cache-daemon`（可选 Windows ProjFS/WinFsp 或 Linux FUSE 只读虚拟目录）按需拉取字节并经 Rust `mvm_hash_engine` 流式核验 `sha256 == entry.sha256`（失配 fail-closed 阻断），无需下载全量 100GB 数据集即可可信训练。
2. **病例分片双层 Manifest v4 + Merkle v2 与 544 B 抽检协议（D-090 + D-091）**：经用户批准将正式版本协议升级为按 `case_id` 分片的双层 `Manifest v4 (4.0)` + `CaseShard v1 (1.0)` + `Merkle v2 (2.0)`（上层 `0x03` 域分离、顶层 100K 清单由 ~40 MB 压至 ~25 KB、编辑或删除任意病例实现未变分片零重算结构共享）；`GET /datasets/{dataset_id}/commits/{commit_id}/shards` 直接暴露紧凑分片清单，`GET /datasets/{dataset_id}/commits/{commit_id}/proofs/merkle` 导出下层 `case_siblings` + 上层 `dataset_siblings` 两级包含证明（100K 单叶 ~544 B，整病例抽检 ~224 B 上层兄弟节点），配合 Rust C ABI `mvm_verify_merkle_v2_proof` 离线对照链上 `merkleRoot`（`0x0400`/`0x0200`）验真；`derived_indexes.MERKLE_TREE` 同时兼容 v2 缓存与 v1 扁平对照基线。
3. **人机双轨 WAL Staging 与 Antique 风格语义异常折叠审阅**：`workspace_changes` 扩展非协议列 `actor_kind`（`HUMAN`/`QC_WORKER`/`AI_AGENT`）、`source_layer` 与 `provenance_meta`（不进入冻结 Manifest/Changeset），支撑桌面批量导入、Python 质检 Worker 与 AI 预标注 Agent 并发写入待审草稿；`StagingPreview` 返回 `semantic_triage`，将 100K 级变更按病例/序列/叠加层与 6 类异常桶折叠（区分 `BLOCKING`/`WARNING`），双端自动折叠全绿条目、仅高亮异常切片交人工裁决。
4. **领域防泄露门禁与分层叠加暂存**：`POST /datasets/{dataset_id}/splits:validate` 与 `StagingPreview.domain_guard_checks` 在固定快照上执行跨划分零病例重叠（`case_id`/`subject_id` 互斥）与跨病例零物理像素重合（`sha256` 互斥）检查，违规返回冲突明细或 `409 SUBJECT_SPLIT_LEAKAGE`；`StageRequest.source_layers` 支持按 `raw-imaging`/`annotations`/`curation` 逻辑叠加层分批暂存，最终 Commit 时扁平冻结为标准 Manifest v3。
5. **病例撤回/脏数据爆炸半径反演与一键合规重训工作区**：`GET /datasets/{dataset_id}/subjects/{subject_id}/blast-radius` 结合 `CASE_HISTORY`、`commit_items_case_lookup` 与 `experiment_inputs_commit_lookup` 反向列出受影响的 Commit、Ref 头、Release 与 ExperimentRun；`POST /datasets/{dataset_id}/subjects/{subject_id}/redaction-workspace` 原子开启清理工作区、预填该病例全部对象的 `DELETED` 变更并记 `SUBJECT_REDACTION_INITIATED` 审计，提交后产生干净新 Commit 驱动重训/Machine Unlearning，并衔接 D-089 `PURGED` 受控 GC 审批流，历史链上锚点仍保持不可抵赖审计留痕。
6. **零信任三层内容寻址缓存拓扑**：仿 Scion 三层缓存（`mvm-cache-daemon` 本地 CAS → 实验室局域网只读穿透缓存代理 → 中心权威 MinIO），每次访问先经 API 授权签发短链，一/二级缓存命中一律由本地 Rust `mvm_hash_engine` 复核 `sha256`（失配自动回源告警），确保缓存层零信任且永不绕过权限。

### 5.3 Dataset Commit 到 Blockchain Release

```text
选择 COMMITTED Dataset Commit
  → 创建 Release Request、初始 Release Record 和 Outbox
  → Temporal 读取已冻结的 Commit、Manifest 和存储版本
  → 重新读取文件并计算当前 SHA-256
  → 在内存中重建候选 Manifest 和 Merkle Root
  → 读取本次 Changeset 原像并重算摘要，检查直接父身份/冻结摘要的绑定，再与冻结文件摘要、Manifest Digest、Merkle Root 逐项比较
  → 全部一致后生成并冻结 ReleaseCommitment
  → 同一事务创建 Chain Anchor（PENDING）并回填 release_records.chain_anchor_id
  → Worker 使用机构发布钱包提交 Besu 交易
  → 查询交易回执和合约事件
  → 对账 publisher、commitment、manifest digest 和 merkle root
  → 将 Release Record 标记为 RELEASED
```

Release 阶段重建的 Manifest 和 Merkle Tree 只是用于核验的临时候选值，不得回写 Dataset Commit、Manifest 或其冻结摘要。任何文件或摘要不一致都必须在提交交易前终止发布；Release 失败不影响 Commit。

按 D-066 修订 D-035：普通 Release 复核当前完整已物化快照及本次 Changeset 的规范字节/摘要，不重新执行根至目标的 Apply，也不遍历祖先证据包。直接父引用从冻结 Manifest/Commit 记录核对，不把这种局部检查称为完整历史验证。完整重放由 §5.4 的外部 FULL/EVIDENCE_REPLAY 与 E4 独立执行。保留 COMMITTED 完整物化语义并不要求 Release 重做历史重放；两者是可分别选择的契约。当前文件 I/O、候选摘要计算和链上等待分别计时。

普通 Release 的局部复核（包括 `VerifyFrozenDigestsActivity`）不产生 `verification_records`；结果由关联的 Release Request/Record 状态与 Activity 日志体现，不登记为 FULL 或 EVIDENCE_REPLAY，也不能用作实验输入的 `evidence_verification_id`。需要上述完整验证记录时，另行执行 §5.4 的验证任务。

### 5.4 Dataset Commit 验证

```text
选择已发布 Dataset Commit
  → 读取可信链上摘要及 ReleaseCommitment 原像
  → 按固定 Commit/Manifest Digest 获取证据包及全部祖先原始对象
  → 核验 Manifest、Changeset、父摘要链并从根独立重放
  → 写入共同证据阶段的 Manifest Digest、Changeset Digest、Merkle Root actual
  → FULL 额外读取当前目标文件字节、计算 SHA-256 并比对文件级差异
  → 汇总证据阶段与文件字节阶段结果
  → 查询数据库摘要
  → 查询链上摘要
  → 生成验证报告
```

完整性接口默认 FULL；单独执行证据重放必须在请求、报告和界面明确标为 EVIDENCE_REPLAY。未发布 Commit 允许按本地冻结快照验证，但不得呈现为链上验证。包缺失、不同步或无权限时记录 INCOMPLETE 与组件原因；摘要/重放不一致记录相应 MISMATCH，详见 03 §10。

两种 scope 均须在证据阶段写入 manifest_digest_actual、changeset_digest_actual 和重放所得 merkle_root_actual，PASS 时三项均非空。FULL 仅额外增加当前目标文件字节读回，文件检查结果不覆盖这三项证据 actual。验证完成后由 03 §10 的数据库冻结触发器保护记录与差异项；登记事务的行锁不承担长期不可改写职责。

## 6. Commit、Release 和 Chain Anchor 状态

CommitRequest：PENDING → PREPARING → READY → COMMITTED；确认失败进入 FAILED。基础设施中断续跑同一请求，不改变候选身份。Workspace 处理中为 COMMITTING，结束后回 OPEN；存储契约见 03 §4.21。

Commit Request 表达提交处理；Commit、Release Request、Release Record、Chain Anchor 分别表达内部版本、发布请求、发布记录和链上锚定，不使用 `RELEASE_FAILED` 等混合命名。状态字段、允许转换、失败分类和唯一约束以 [数据模型与版本规范第 5 节](./03-data-model-and-version-specification.md#5-commitrelease-和-chain-anchor-状态机) 为准，本节只说明时序语义。

```text
Dataset Commit：
CommitRequest 最终事务成功 → 新建 COMMITTED Commit
CommitRequest 失败 → 无新 Commit，保留工作区

Release Request：
PENDING → RUNNING → CONFIRMED
              ↕
          RETRYABLE
RUNNING → FAILED
RUNNING / RETRYABLE / CONFIRMED → RECONCILE_FAILED（与 Anchor/Record 同事务同步）
RUNNING / RETRYABLE → ABANDONED（与 Anchor/Record 同事务终结）

Release Record：
PENDING → VERIFYING → READY_TO_ANCHOR → ANCHORING → RELEASED
   上述任一未完成状态 → RETRYABLE → 恢复到最近可重入阶段
   PENDING / VERIFYING，或尚未创建 Chain Anchor 的 RETRYABLE → FAILED
   READY_TO_ANCHOR / ANCHORING / RETRYABLE / RELEASED → RECONCILE_FAILED（与 Anchor/Request 同事务同步）
   READY_TO_ANCHOR / ANCHORING / RETRYABLE → ABANDONED（已有 Anchor 且满足人工终结条件）

Chain Anchor：
PENDING → SUBMITTED → CONFIRMED
PENDING / SUBMITTED / CONFIRMED → RECONCILE_FAILED（已观察到确认锚定但对账不一致，与 Record/Request 同事务同步）
PENDING / SUBMITTED → ABANDONED（人工确认永久终结，条件见 03 §5）
```

`COMMITTED` 表示 Changeset、完整快照、Manifest、Manifest Digest 和 Merkle Root 已成功保存并冻结。Release Record 的 `RELEASED`、Release Request 的 `CONFIRMED` 和 Chain Anchor 的 `CONFIRMED` 必须同时以交易确认、事件解析和 ReleaseCommitment 对账成功为条件。交易回执状态仍由 `chain_transactions.receipt_status` 独立记录。状态转换只能由后端服务或 Activity 执行，前端不直接修改状态字段。

`RETRYABLE` 只用于可重试的基础设施故障；文件、Manifest、Merkle 或承诺不一致属于不可重试完整性错误，Release Record 进入 `FAILED`。Chain Anchor 对账发现不一致（包括已进入 `CONFIRMED` 后的事后对账异常）时，同一数据库事务必须同步将 Chain Anchor、Release Record 与 Release Request 一起置为终态 `RECONCILE_FAILED`（保留所有已冻结承诺与交易历史，且仍占用 `WHERE status <> 'FAILED'` 唯一槽位，禁止对同一 Commit 静默重新发布），不得出现 Anchor 已 `RECONCILE_FAILED` 而 Request/Record 停留在 `CONFIRMED`/`RELEASED` 的状态机割裂。Release Record 只在 Chain Anchor 创建之前进入 `FAILED`；`FAILED` 只结束本次发布尝试，排除故障后可对同一 Commit 重新发起。

### 6.1 Temporal Release Workflow 和 Activity

每个Activity的输入、输出、幂等、失败分类和超时见[工作流契约](./contracts/workflow-contract.md)，唯一JSON载体见[FrozenCommitContext](./contracts/workflow_types.py)。不得跨Activity传ORM；配置/信任根摘要在请求时冻结，签名尝试先持久化后广播。

工作流名称为 `ReleaseCommitWorkflow`，输入为 `release_request_id` 和 `dataset_commit_id`。目标实现由 C# Temporal Worker 承载；Workflow 只保存可序列化状态，不在 Workflow 代码中执行文件读取、数据库查询或 RPC 调用。Dataset Commit 创建由 ASP.NET Core Commit Service 完成，Temporal 负责 Release 复核、完整性验证、证据包构建和链上发布。Python Worker/Activity 只承担 `pydicom`/`nibabel` 专业质检和可选科研任务，不拥有发布状态机。

Activity 顺序为：

1. `LoadFrozenCommitActivity`：读取 `COMMITTED` Commit 的冻结成员、Manifest、摘要和对象存储版本，核验该 Commit 全部引用物理文件均处于 `file_objects.content_status='READY'`（未被异步深度质检/人工隔离为 `QUARANTINED`）且符合数据集质检策略，不执行锁定后的修改；
2. `ComputeSha256Activity`：重新读取正式文件并计算当前 SHA-256，与冻结文件条目逐项比较；
3. `BuildManifestActivity`：使用冻结的版本上下文和成员快照，在内存中重建候选 JCS Manifest；
4. `BuildMerkleRootActivity`：按照 Merkle v1 规范为候选文件条目构建根哈希；
5. `VerifyFrozenDigestsActivity`：读回本次 Changeset 原像、校验规范字段并重算 Changeset Digest，与当前 Manifest 的绑定值比较，核对直接父 ID/摘要及候选 Manifest Digest、Merkle Root；不获取全部祖先、不执行历史 Apply、不等待证据包构建。任一不一致即不可重试失败且不写链；本次必需对象暂时不可达按已有退避重试，确认丢失或权限配置错误则失败并保留原因。祖先证据缺失由独立验证返回 INCOMPLETE，不能伪造 Release 已完成完整历史验证。局部结果只进入 Release 状态与 Activity 日志，不写 verification_records；
6. `BuildReleaseCommitmentActivity`：核验全部通过后，使用机构钱包地址生成 ReleaseCommitment 和 `commitment_digest`；
7. `PersistReleaseCommitmentActivity`：幂等保存 Release Record 的承诺字段，并在同一事务中创建 `chain_anchors` 初始行（`PENDING`）、回填 `release_records.chain_anchor_id`、将状态推进到 `READY_TO_ANCHOR`；不得修改 Commit、Manifest 或其摘要，重试复用已冻结承诺；
8. `SubmitAnchorActivity`：Worker 按尝试引用调用独立签名服务提交 Besu 交易；
9. `WaitForReceiptActivity`：轮询交易回执和 `VersionAnchored` 事件；
10. `ReconcileAnchorActivity`：核对链上字段、`msg.sender`、publisher、commitment、Manifest Digest 和 Merkle Root；
11. `FinalizeReleaseActivity`：对账成功后将 Chain Anchor 标记为 `CONFIRMED`、Release Record 标记为 `RELEASED`、Release Request 标记为 `CONFIRMED`。

Activity 重试策略：

- 网络超时、RPC 暂时不可用、对象存储暂时不可用：指数退避重试，Request 和 Record 可进入 `RETRYABLE`；
- 参数校验、重复 `object_id`、Manifest 规范错误、冻结摘要不一致：不可重试，进入 `FAILED`；这些错误都在 Chain Anchor 创建之前发生；
- 已提交交易但回执未知：先查询交易状态，不直接发送新交易；
- Worker 重启：依靠 Temporal 持久化状态恢复；
- 所有写入使用 `release_request_id` 和业务唯一键幂等。

## 7. 数据库与区块链的一致性

数据库和区块链之间没有天然的原子事务。系统采用以下机制：

1. Dataset Commit 事务已经独立完成并冻结全部版本摘要；随后数据库事务写入 `release_request`、初始 `release_record` 和 Outbox 事件；
2. Outbox 将事件可靠投递给 Temporal，事件投递后只更新自身的 `DISPATCHED` 状态，不承担发布业务状态；
3. Temporal Worker 重新计算文件哈希并重建候选 Manifest、Merkle Root，与 Commit 冻结值比较；
4. 核验一致后生成 ReleaseCommitment，以幂等事务保存 Release Record 的承诺字段，同时创建 `PENDING` 状态的 Chain Anchor 并回填 `chain_anchor_id`，最后将 Record 更新为 `READY_TO_ANCHOR`；
5. Temporal Activity 使用机构发布钱包提交 Besu 交易；
6. 根据交易哈希查询回执和合约事件，保存交易和事件信息；
7. 只有满足链上回执确认、事件解析和承诺核验条件后，Chain Anchor、Release Record 和 Release Request 才能分别进入 `CONFIRMED`、`RELEASED` 和 `CONFIRMED`；
8. 超时或 Worker 重启时，根据版本业务键和链上承诺查询已有交易，避免重复登记。

建议业务唯一键至少包含：

```text
dataset_id + dataset_commit_id + commitment_digest + contract_address + network_id
```

发布流程不应把“交易已发送”视为“版本已存证”。正式发布必须以链上交易确认、事件解析和 ReleaseCommitment 对账均成功为条件。

## 8. Rust C ABI 与跨语言算力边界

Rust 模块以稳定 C ABI 暴露纯计算能力。目标实现由 .NET 通过 P/Invoke 或源生成绑定调用，Python Activity 和科研 SDK 通过 `ctypes`、`cffi` 或专用轻量绑定调用。绑定层只传递长度明确的缓冲区、文件路径和可序列化结果，不传递 ORM、身份上下文或业务状态。

概念接口保持如下边界（对应 `crates/hash-engine/src/ffi.rs` 稳定 C ABI，避免 100K 条目跨边界序列化整段大 JSON）：

```text
mvm_hash_file_sha256(path) -> 32B digest + size + io_ns + hash_ns
hash_files_sha256(files, workers) / benchmark_hash_files_single(files, algorithm, workers)
mvm_canonical_jcs(json) -> utf8 buffer (freed via mvm_free_buffer)
mvm_sha256_canonical_jcs(json) / mvm_merkle_leaf_hash_v1(entry_json) -> 32B caller buffer
mvm_merkle_builder_{new, push_entry_json, push_leaf_hash, finalize, free} -> streaming 32B root
```

Rust 模块负责：

- 并行读取文件；
- 计算 SHA-256 和 BLAKE3；
- 执行受限 JCS 和 Merkle v1 纯计算；
- 返回文件级结果、规范字节或结构化错误。

Rust 不负责：

- 用户认证、RBAC、审计和数据库事务；
- Commit、Release、验证或实验输入状态转换；
- 私钥管理、链上 RPC 或 Temporal 工作流决策。

正式版本摘要只使用 SHA-256。Commit 和 Release 的业务编排由 .NET 主干及 C# Worker 控制；Rust 结果用于计算或复核，不回写已冻结 Commit Manifest 或 Merkle Root。Python Activity 负责 `pydicom`/`nibabel` 的专业解析和质检，不能把 Python 参考实现升级为并列业务 API。BLAKE3 只写入 `hash_benchmark_runs` 和 `hash_benchmark_results`，不影响正式版本摘要。

## 9. 发布承诺和智能合约职责

### 9.1 ReleaseCommitment

ReleaseCommitment 是对 Release 发布状态的确定性承诺，字段集合固定为：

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

Commit 阶段不生成 ReleaseCommitment。Release 阶段只有在文件 SHA-256、候选 Manifest Digest 和候选 Merkle Root 与 Commit 冻结值全部一致后，才生成一次承诺并在后续重试中复用。

`publisher` 固定为服务端配置的机构发布钱包，格式为 `0x` 加 40 位小写十六进制字符。平台用户 UUID 通过链下 `published_by_user_id` 保存。合约以 `msg.sender` 为链上权威身份，并要求承诺中的 publisher 与 `msg.sender` 一致，事件中的发布者直接使用 `msg.sender`。

链下承诺摘要固定为 `SHA256(JCS(release_commitment_object))`。UUID、根父版本、摘要、地址、算法标识和规范版本的链下 JCS 表达与链上 Solidity 表达之间的确定性转换，统一遵循 [数据模型与版本规范第 9 节](./03-data-model-and-version-specification.md#9-releasecommitment-和链上锚定模型)，不允许各服务自行选择编码。

编码契约的机器可读样例保存在 [commitment-v3-test-vectors.json](./fixtures/archive-v3/commitment-v3-test-vectors.json)，同时包含链下 JCS 对象、`commitment_digest` 和 `anchorVersion` 的 `bytes32` 参数。Python、Rust、Solidity 测试必须与该样例逐字段一致。`file_count` 必须等于该 Commit 的 Manifest 条目数，并与 `manifests.entry_count` 相等。

链上保存必要字段和承诺摘要，完整 Manifest 保存在链下。验证时除了比较 Merkle Root，还需要重新计算 ReleaseCommitment，以检测父 Commit、文件数量、算法版本或发布者地址等元数据是否被修改。

### 9.2 智能合约职责

合约只保存版本证明信息，不保存文件内容。建议接口包含：

```solidity
function anchorVersion(
    bytes32 datasetId,
    bytes32 datasetCommitId,
    bytes32 parentCommitId,
    bytes32 manifestDigest,
    bytes32 merkleRoot,
    bytes32 commitmentDigest,
    uint64 fileCount,
    bytes32 hashAlgorithmId,
    uint16 manifestSchemaVersion,
    uint16 merkleSchemaVersion,
    bytes32 canonicalizationSchemeId,
    address commitmentPublisher
) external;

function getAnchor(
    bytes32 datasetId,
    bytes32 datasetCommitId
) external view returns (Anchor memory);
```

建议事件包含：

```solidity
event VersionAnchored(
    bytes32 indexed datasetId,
    bytes32 indexed datasetCommitId,
    bytes32 manifestDigest,
    bytes32 merkleRoot,
    bytes32 commitmentDigest,
    uint64 fileCount,
    address indexed publisher,
    uint16 manifestSchemaVersion,
    uint16 merkleSchemaVersion,
    bytes32 canonicalizationSchemeId
);
```

合约在构造函数中固定授权发布者白名单（`constructor(address[] memory initialPublishers)` 写入只读 `mapping(address => bool) public authorizedPublishers`，空列表或零地址回滚 `InvalidPublisherConfig()`；不设可升级代理或链上修改方法，与部署 `trust-root.json` 的发布者名单一致；密钥轮换或泄露处置通过部署携带新白名单的新合约地址并发布带外固定新 `trust-root.json` 区块窗口完成，详见[配置与信任根契约 §3](./contracts/configuration-contract.md#3-钱包保管与轮换)），防止联盟链上任意未授权账户抢注 `commitmentByDatasetCommit` 业务键。`anchorVersion` 保持 12 参数 ABI 与 `getAnchor` / `VersionAnchored` 不变，校验顺序固定为：① `if (!authorizedPublishers[msg.sender]) revert UnauthorizedPublisher(msg.sender);`；② `if (commitmentPublisher != msg.sender) revert PublisherMismatch(msg.sender, commitmentPublisher);`；③ 参数合法性校验（失败回滚 `InvalidAnchorParameters()`）；④ 重复 `commitmentDigest` 全 12 字段比对（完全一致则无副作用返回、不发新事件；任一字段不符回滚 `CommitmentPayloadMismatch(commitmentDigest)`）；⑤ 业务键唯一校验（冲突回滚 `CommitAlreadyAnchored(datasetId, datasetCommitId, existing)`）；⑥ 落盘并发出事件（事件中的 `publisher` 固定使用 `msg.sender`）。全部 14 项合约分支与 Foundry 断言见[合约分支规格](./contracts/contract-branches.md)。

合约存储建议：

```solidity
struct Anchor {
    bytes32 datasetId;
    bytes32 datasetCommitId;
    bytes32 parentCommitId;
    bytes32 manifestDigest;
    bytes32 merkleRoot;
    bytes32 commitmentDigest;
    uint64 fileCount;
    bytes32 hashAlgorithmId;
    uint16 manifestSchemaVersion;
    uint16 merkleSchemaVersion;
    bytes32 canonicalizationSchemeId;
    address publisher;
    uint64 anchoredAt;
    bool exists;
}

mapping(address => bool) public authorizedPublishers;
mapping(bytes32 => Anchor) public anchorsByCommitment;
mapping(bytes32 => bytes32) public commitmentByDatasetCommit;
```

`anchorsByCommitment` 以 `commitmentDigest` 为幂等索引，`commitmentByDatasetCommit` 的键为 `keccak256(datasetId || datasetCommitId)`，用于保证同一 Dataset Commit 不会锚定多个不同承诺。合约使用 `keccak256("SHA-256")` 和 `keccak256("RFC8785-JCS")` 作为链上算法标识；正式承诺摘要仍使用链下 SHA-256。

## 10. 安全和隐私边界

- 默认只使用脱敏或去标识化数据；
- 患者身份映射与科研数据分离；
- 链上不保存姓名、身份证号、病历号、影像内容或可直接识别的路径；
- 对象存储使用权限校验和短期访问凭证；
- API 对数据集、实验和验证结果进行权限控制；
- 关键变更写入审计日志；
- 论文实验中记录所用数据是否为合成、公开或脱敏数据。

原型选用合成数据或获准使用的公开脱敏样本。导入验收记录去标识配置的名称、版本、适用模态和实际检查项。用含模拟身份文字的头字段和烧录像素分别作为反例，记录检出、转人工复核和未覆盖范围。结论限定于本次配置和样本。首期交付为检查报告；若以后研究零知识证明，须另行定义能与输入字节绑定的字段谓词。

## 11. 工程目录和部署建议

Docker Compose 按 `dev` 与 `research` 分档精简编排（MVP 阶段不引入未使用的 Redis 与 Viem，HTTP 幂等和异步任务状态由 PostgreSQL 承载，工作流状态由 Temporal 承载）：

- **精简开发环境（`infra/docker/docker-compose.dev.yml`）**：`postgres`（PostgreSQL 16，含 `mvm_owner` / `mvm_app` / 独立非超级用户 `mvm_temporal` 角色与 `temporal`/`temporal_visibility` 独立库隔离）、`minio`（拆分 root 凭据与无 `mvm-datasets` 删除权的受限应用 IAM 账号，开启桶 Versioning）、`orthanc`、`temporal`（含 Temporal UI）、单节点 `besu`、`oidc-mock`（受 `MVM_ENV=dev|test` 保护）、`signer`（独立内部网络 mTLS 签名服务）以及应用层 API、C# Worker、Python 深度质检 Worker 与双端客户端；不包含 Redis、Prometheus/Grafana。
- **研究实验叠加配置（`infra/docker/docker-compose.research.yml`）**：四节点 Besu QBFT 网络，并提供可选 `monitoring` profile（按需启用 `prometheus` 与 `grafana`）。

Monorepo 纯净绿地目录架构（按职责分层，与目标 `.NET 10` 五语协同架构一致）：

```text
MedProvenance/
├─ MedProvenance.sln                 # .NET 10 统一解决方案（串联 src/ + apps/desktop/ + tests/，已建可编译）
├─ global.json / Directory.*.props   # .NET 10 SDK 锁定、统一编译选项与集中包管理（CPM）
├─ .venv/                            # 全项目唯一 Python 3.12 虚拟环境（本地开发与契约验证，已 gitignore）
├─ apps/
│  ├─ desktop/MedProvenance.Desktop/ # Avalonia 11 + .NET 10 桌面科研工作台（已建骨架，含 longPathAware）
│  └─ web/                           # Next.js 15 审阅与影像门户（已建 App Router + OpenAPI 类型骨架）
├─ src/
│  ├─ MedProvenance.Domain/          # 版本、发布、验证领域模型与 35 错误码（已建骨架）
│  ├─ MedProvenance.Application/     # 用例、授权、存储与解析端口抽象（已建骨架）
│  ├─ MedProvenance.Infrastructure/  # SQL-First Npgsql/COPY、EF Core 10、MinIO、fo-dicom（已建骨架）
│  ├─ MedProvenance.Protocol/        # .NET 10 共享协议核（Manifest v4/Merkle v2/v3/v1，已建骨架）
│  ├─ MedProvenance.HashInterop/     # .NET 10 P/Invoke + SafeHandle + 托管回退（已建骨架）
│  ├─ MedProvenance.Api/             # ASP.NET Core 10 业务主干（/healthz、fail-closed /readyz，已建骨架）
│  ├─ MedProvenance.Worker/          # Temporal C# Worker (mvm-default，已建骨架)
│  ├─ MedProvenance.Signer/          # C# / Nethereum mTLS 独立签名器 + SQLite WAL（已建骨架）
│  └─ MedProvenance.CacheDaemon/     # mvm-cache-daemon 零信任本地 CAS 守护进程（已建骨架）
├─ tests/                            # .NET 10 协议、集成与端到端 xUnit 测试项目（7/7 冒烟通过）
├─ services/
│  └─ imaging-worker/                # Python Temporal Worker (mvm-imaging-qc / research，已建骨架)
├─ crates/
│  └─ hash-engine/                   # Rust C ABI + 流式 Merkle 句柄 + Merkle v2 + Rayon 算力核（12/12 PASS）
├─ packages/
│  ├─ contracts/                     # Foundry、AnchorRegistry.sol、15 项已通过测试与部署脚本
│  ├─ protocol/                      # Python 协议参考包（供 imaging-worker 与验证驱动复用）
│  └─ sdk-python/                    # medprovenance-sdk（ProofCarryingDataset，已建骨架）
├─ infra/
│  ├─ docker/                        # 最小权限 docker-compose.dev/research.yml、Besu 与 Postgres 初始化
│  ├─ oidc-mock/                     # dev/test 轻量 OIDC IdP / JWKS 模拟服务（6/6 测试通过）
│  └─ scripts/                       # preflight-check.ps1（.NET 10/五语环境预检）
├─ docs/                             # 设计规范（01–09）、可执行契约（contracts/）、冻结向量（fixtures/）、参考实现（reference/）与基线报告（reviews/）
├─ datasets/                         # 本地公开医学影像子集（已 gitignore，仅索引与摘要入库）
└─ .dockerignore / .env.example      # 镜像上下文排除与最小权限环境变量模板
```

旧 Stage 0 Python 业务服务目录已随纯净绿地收口清理，业务代码直接在上述 `.NET 10` `src/` 与 `apps/desktop/` 目录中实施；`services/imaging-worker/` 和 `infra/oidc-mock/` 分别保留为 Python 影像 Worker 与开发测试身份组件。

开发阶段可以使用单节点 Besu 完成联调，论文实验阶段使用四节点 Besu QBFT 网络。四节点配置用于模拟在正常网络假设下容忍一个验证节点故障；如果四个节点运行在同一台主机上，实验结论仅覆盖协议配置和节点故障处理，不代表跨机构容灾能力。

### 11.1 环境配置

实例字段、密钥轮换、构建器/schema版本和对象锁取值以[配置与信任根契约](./contracts/configuration-contract.md)为准；静态profile与部署trust-root各有唯一来源，环境变量只提供路径/私密句柄。首版Object Lock关闭、Versioning开启，Release仍全量读回当前文件；不存在以配置开关降低校验强度的路径。

- 机密配置只通过环境变量或本地机密文件注入，不进入 Git；
- 数据库、对象存储和链节点的连接串分离；
- 机构发布钱包私钥只在独立签名服务中使用，API 不接收用户私钥，也不根据请求中的地址选择签名账户；
- API、Worker 和合约部署脚本分别使用开发、测试和实验网络配置；
- Docker Compose 提供健康检查，Temporal Activity 依赖健康状态后再启动。

### 11.2 监控指标

- API 请求量、p95 延迟和错误率；
- 发布工作流成功率、失败率和 `PENDING` 持续时间；
- 哈希吞吐量、I/O 时间和 CPU 时间；
- Besu RPC 错误率、交易确认延迟和重复提交数；
- 对象存储上传失败和验证失败数量。
- 按数据集记录 CAS 尝试数、REF_MOVED 数、逻辑提交重试数、有效 Commit/s 与端到端 p95，分母见 04 E1b；
- 递归索引增量/全量构建时间、父依赖补建成本、载荷读取/写入字节及查询延迟；
- 证据包完整可获取率、Changeset 重放结果和缺失组件数量，不与内容篡改检测率混算。

## 12. 分阶段交付

### 12.1 部署配置档位

| 配置档位 | 组件 | 用途 |
|---|---|---|
| `dev` | PostgreSQL 16、MinIO、Orthanc、Temporal、单节点 Besu、`oidc-mock`、`signer`、单 Worker | 本地开发和接口联调（精简 MVP 栈，不含 Redis/Prometheus） |
| `test` | PostgreSQL 16、单节点 Besu、Temporal、`oidc-mock`、`signer`、完整 API/Worker | 自动化集成和端到端测试 |
| `research` | 四节点 Besu QBFT、独立 Worker、固定测试数据、可选 `monitoring` profile（Prometheus/Grafana） | 论文性能、故障和共识实验 |

四节点 QBFT 是拟建的论文环境。实际部署后记录验证者数量及管理域、链 ID、合约地址、部署区块和独立固定的检查点。同机四节点实验的结论限于该配置下的共识与故障行为。

### 12.2 实施顺序

下表是工程启动后的交付顺序。D-086 将原先“先做 Python 服务、再补前端”的路线调整为先建立 .NET 最小主干并通过 Avalonia 桌面端、单节点 Besu 和离线核验形成垂直闭环，再补齐全量接口、Web/Temporal/影像链路，最后接入 Rust 加速与论文实验。分支方案的 P0—P3 表示该功能的范围，阶段 1A 优先验收其中已采纳的 P0/P1。论文保留版本演化、摘要计算与可恢复发布三项贡献，各阶段的结果须能由原始记录复核。

| 阶段 | 工作与依赖 | 验收证据 |
|---|---|---|
| 零、纯净绿地契约基线与开发基础设施（已就绪） | 已准备 42 表纯净绿地唯一 DDL 基线 `docs/contracts/greenfield-baseline.sql`（0 条 `NOT VALID`，含 D-089 晚锁/门禁/GC、D-090 人机来源/分层叠加/`MERKLE_TREE`/反向血缘索引与 D-091 `Manifest v4`/`Merkle v2` 分片列及成对校验）及 `docs/contracts/signer-sqlite-schema.sql`、OpenAPI 3.1（59 paths / 69 ops / 117 schemas / 35 errors）、`AnchorRegistry.sol` 构造白名单与 `(0x0400,0x0200)\|(0x0300,0x0100)` 双协议成对校验、`archive-v4` + `archive-v3`/`archive-v1`/`l0-v1` 冻结向量、`crates/hash-engine/` Rust 稳定 C ABI（含 Merkle v2 分片根与两级证明核验）、最小权限 Compose、`infra/oidc-mock/`、`.dockerignore` 与 `preflight-check.ps1`。 | 已有原生 PostgreSQL 16.6 绿地验证器验证 42 表一次性建库 + 批量 `COPY` 语句级触发器 + 23 项拒绝检查 + G4 与 Ref 真实双会话锁竞争 + Signer SQLite WAL 核验 PASS；实跑未打桩 `validate_contracts.py`（OpenAPI 69/69、错误码 35/35 与 `openapi-spec-validator 0.9.0` 元模式全 PASS）；`apps/web` `openapi:types` + `tsc --noEmit` PASS；`packages/contracts/` 在 Foundry v1.11.0 + Solc 0.8.28 通过 **15/15** 测试（覆盖 v3 与 v4/v2 向量、256 轮 fuzz、64×32 轮 invariant）；`crates/hash-engine` `cargo test --locked` **12/12** PASS；`archive-v4` 68/68 + `manifest_v4` 6/6 PASS；`infra/oidc-mock` 6/6 PASS；`preflight-check.ps1` `PASS=12, MISSING=0, FAIL=0`。这些证据只覆盖契约、协议核、合约单测与基础设施范围，不代表业务系统已经实现。 |
| 一 A、垂直闭环最小切片 | 先实现纯 C# `MedProvenance.Protocol`、ASP.NET Core 10 + SQL-First Npgsql/`COPY` 最小业务主干（含 `fo-dicom`/NIfTI 同步头解析、≥512 MiB 流式上传、`tcia-idc-ps315-v1` 脱敏 Profile、`preflight`/`objects:batch-register`/`changes:batch` 等核心端点与晚锁 `dataset_refs` 提交）；完成 Avalonia 核心流程（含 1000 项预检与批量变更分片、`longPathAware`、下载临时后缀过滤、本地 5 类 + NIfTI `scl_slope` 2D 快检）、固定证据包离线核验、C# Signer(mTLS) 与单节点 Besu 发布。Rust C ABI 暂不作为启动门槛。 | 桌面端完成扫描、预检秒传、导入、提交、发布及离线核验；用 `lidc-idri-smoke` vs `lidc-idri-subset`（77 文件 100% SHA-256 重合）实测跨数据集零泄露预检与物理去重；核心冻结向量通过 C# 校验；保留逐项接口清单和失败恢复证据。 |
| 一 B、接口与平台补齐 | 在最小闭环上补齐其余 OpenAPI 操作至 69/69，落地 D-090/D-091 领域与分片能力（`commits/{commit_id}/shards`、`StagingPreview` Antique 风格语义异常折叠、`splits:validate` 病人级/像素级防泄露门禁、`source_layers` 分层叠加暂存、`blast-radius` 与 `redaction-workspace` 合规清理），接入 Next.js 审阅门户、OHIF(按 `SOPClassUID` 区分 MPR/3D 与 SC/RGB)/NiiVue/双版对比、C# Temporal Worker（`mvm-default`）、Python 深度质检 Worker（`mvm-imaging-qc`，含 RGB SC 优先像素 OCR 与 NIfTI `sform/qform` 优先级空间核查）、Orthanc/DICOMweb、fail-closed `/readyz` 和 Temporal 故障恢复。 | 69/69 操作有兼容实现；C#/Python 真实黄金样本（`remind`/`prostatex`/`ct-org`/`brats`/`lidc`）语义摘要 100% 一致；防泄露门禁检出合成跨划分同病例与 `lidc` 重复像素样本；病例撤回爆炸半径反演与清理工作区端到端通过；同一 Commit 在桌面与 Web 展示一致；Worker 重启、RPC 超时、像素质检隔离门禁和影像链路均有端到端记录。 |
| 二、Rust 加速、Merkle 抽检与零信任缓存 | 先确保纯 C# 协议核可独立运行，再将 Rust C ABI 作为可插拔加速实现，由 `MedProvenance.HashInterop`（.NET 10 P/Invoke + `SafeHandle`）和 Python `ctypes`/`cffi` 接入流式 `mvm_merkle_builder_*`、文件哈希、`mvm_merkle_v2_root_from_shards` 与 `mvm_verify_merkle_v2_proof`；落地 `Manifest v4`/`CaseShard v1`/`Merkle v2` 结构共享、`proofs/merkle` 病例级两级包含证明离线验真，以及 `MedProvenance.CacheDaemon`（`mvm-cache-daemon` 本地 CAS + 实验室局域网只读缓存零信任三层拓扑）。 | C#、Rust、Python 对 `archive-v4` 与 `archive-v3`/`l0-v1` 冻结向量逐项一致；100K `prostatex` 单病例 544 B / 整病例 224 B Merkle v2 包含证明对照链上 `merkleRoot`（`0x0400`/`0x0200`）离线验真通过且篡改 1 字节即检出；三级缓存损坏注入自动回源告警；性能对照包含纯 C# 基线与 v3 扁平对照。 |
| 三、观测、稀疏虚拟挂载与论文实验 | 接入 OpenTelemetry、Prometheus/Grafana、`medprovenance-sdk`（`ProofCarryingDataset` PyTorch/MONAI 稀疏按需读取 + 实时 SHA-256 校验，及可选 WinFsp/ProjFS/FUSE 虚拟目录挂载），执行 Python/C#/Rust 三组单算法冷读隔离性能与确定性实验（显式记录 SHA-NI 状态），以及 1K/10K/100K、临床稀疏挂载/三级缓存（E1e）、544 B 抽检/爆炸半径（E4b）和四节点 QBFT 系统实验。 | 保留原始样本、配置、代码 Commit、容器摘要、CPU/I/O/内存/WAL/空间和失败结果；三语言读取同一冻结向量；演示画面与论文测量分开记录。 |
| 四、可选科研扩展 | 首选一条经 `mvm-research-pipeline` 执行的可重跑确定性 `MONAI`/`SimpleITK` 影像加工；若课题转向海量文件巡检，可改选实际读回文件的抽样审计。 | 前者提交输入输出绑定、可取回的运行材料及独立重跑结果；后者提交损坏模型、检出概率、读回字节和实测耗时。两项均单独报告。 |

阶段一 A 的机构签名负责授权发布，QBFT 验证者负责区块共识。`AnchorRegistry` 合约在构造时即固定 `authorizedPublishers` 白名单（与部署 `trust-root.json` 的发布者名单一致），在 `PublisherMismatch` 与业务键检查之前先以 `UnauthorizedPublisher(msg.sender)` 拒绝未授权调用者，从链上阻断抢注 `commitmentByDatasetCommit` 业务键的风险；同时独立验证者仍核对 `trust-root.json` 的发布者生效窗口，密钥轮换后旧承诺仍可按原授权窗口核验。[合约分支规格](./contracts/contract-branches.md) · [部署信任根](./contracts/configuration-contract.md)

实验负载、立项阈值和采样方法见[研究设计](./04-research-design-and-open-questions.md)。若需要交换独立分支的成果，后续优先评估按对象选择、复核和保留来源。多父合并、门限签发与联邦副本各需独立提案，分别处理历史重放、机构权限和副本可用性。[研究决策 D-082/D-083](./05-decision-log.md)

阶段一 A/B 的持久化遵循 **SQL-First + 双轨数据访问**：`greenfield-baseline.sql` 与原生 SQL 迁移（DbUp / SQL Runner）为唯一 DDL 事实源，禁止 EF Core Code-First 改写 PostgreSQL `DOMAIN`、延迟约束或触发器；常规业务读取使用无追踪 EF Core 10 或 Dapper，大批量成员写入、Ref CAS、Release 三表同步与验证定稿采用 Npgsql 原生事务与 `NpgsqlBinaryImporter`（COPY），由单一数据库事务所有者管理延迟约束与语句级转换表触发器。原生 PostgreSQL 16.6 绿地验证器（`run_native_postgres.py`）已实测 42 表绿地建库、批量 `COPY` 语句级转换表触发器、D-089/D-090/D-091 约束与 G4/Ref 双会话锁序；真实 `.NET 10` 实现仍需对冻结样本执行 ObjectState → PostgreSQL → ObjectState 往返，并测量 10K/100K 写入、锁等待、WAL 和回滚可见状态。

首版 L0 缓存限进程内、按父 Manifest 摘要和算法版本隔离。跨进程持久化只在 E1d 计入序列化、加载、校验和峰值内存后仍有收益时启用，来源或摘要不符即回退全量。对象 GC 先标记候选，按期间最长任务及续租确定宽限期；提交、导出和构建任务在公开引用前登记保活。清理者与写者按同一对象键互斥，删除前重新核对不可变外键、包内引用及活跃保活。无法建立这种协调时，仅清理独立且已过期的 staging，保留正式对象。

首版每次运行绑定一个不可变输入。相同 Commit 的不同子集或预处理消融分别登记为不同实验，记录分组标识；同实验多输入或多模态联合训练需要另行迁移输入唯一键和运行关联。Rust 算力核已覆盖冻结算例的协议方向；C ABI、.NET P/Invoke、Python Activity 绑定和 Rayon 吞吐按 E1d/E3 在实现后共同测量。上游差异先用两个显式 Commit 的 diff 完成，自动提示仍属后续分支增强。

服务实现与故障用例见[签名服务](./contracts/signing-service-contract.md)、[后台任务](./contracts/background-jobs-contract.md)和[影像接入](./contracts/imaging-ingest-contract.md)。契约验收与核验基线见[纯净绿地原生验收](./reviews/2026-12-26-greenfield-native-pg.json)、[核验基线索引](./reviews/README.md)以及[契约索引](./contracts/README.md)。

### 12.3 工程实施前的分支契约验收

| 设计评审发现 | 已完成的修复和验收 |
|---|---|
| 旧库回填曾触发旧推进规则并报 `23514 INVALID_REF_ADVANCE`。 | 迁移在同一事务中替换旧触发器并补写目标 Ref，保留原请求键和摘要。原生 PostgreSQL 已验有历史及无历史的 main、活动工作区、暂存和请求的升级。 |
| 迁移后第一次插入 main 曾因触发器读取不存在的字段而报 `42703`。 | 使用同数据集复合外键约束引用归属。运行角色可在新库中创建 main、根 Commit 和 WORK。两会话竞争同一 Ref 时实际观察到锁等待，失败候选回滚、编辑保留；写不同 Ref 时两者均成功。 |
| 恢复驱动曾取列表首项并发送旧的 `expected_main_commit_id`。 | 驱动按目标 Ref 发送 `target_ref_id`、`expected_ref_target`、`expected_ref_lock_version`。OpenAPI 校验通过。main/WORK 的数据库恢复父节点、来源与另一 Ref 的头已核对；参考模型覆盖预览过期、提交期间头部移动、恢复范围及内容重建。 |

原生双会话测的是运行角色执行的数据库事务。参考模型验证恢复内容及冲突语义，OpenAPI 校验实际驱动构造的请求体。真实 ORM 往返和服务端 HTTP 恢复仍待工程接入。42 表纯净绿地建库与双会话锁序已合入最新原生验证基线。[纯净绿地原生验收](./reviews/2026-12-26-greenfield-native-pg.json) · [恢复请求回归](./contracts/validation/test_e2e_restore_contract.py) · [参考模型回归](./reference/test_version_control.py) · [核验基线索引](./reviews/README.md)
