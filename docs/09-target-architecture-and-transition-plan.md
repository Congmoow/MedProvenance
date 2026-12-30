# 目标架构与转型迁移方案

## 0. 文档信息

- 文档版本：`0.27`
- 迁移方案定于 2026-12-28，2026-12-29 补充实测与复演入口。
- 状态：目标架构与迁移设计，尚未代表目标系统已经实现
- 关联决策：[D-086](./05-decision-log.md#d-086五语协同双端互补目标架构2026-12-22) · [D-087](./05-decision-log.md#d-087五语协同终局优化net-10-升级与契约闭环2026-12-25) · [D-088](./05-decision-log.md#d-088基于真实医学影像子集的接入语义规范化与渲染适配细则2026-12-25) · [D-089](./05-decision-log.md#d-089100k-批量版本控制契约质检隔离门禁绿地-sql-晚锁gc-与跨语言细则补全2026-12-26) · [D-090](./05-decision-log.md#d-090git--scion-融合增强与六项医学影像领域版本控制扩展2026-12-26) · [D-091](./05-decision-log.md#d-091经用户批准的协议升级病例分片双层-manifest-v4--caseshard-v1--merkle-v22026-12-26)
- [Stage 0 实施记录](./07-version-control-implementation.md)保留立项起点。功能与性能分别以[分阶段核验](./reviews/README.md)和[实验记录](./reviews/stage3/README.md)为准。

本文把仓库从“Python 参考实现加 Web 服务脚手架”的实施前状态，收口为面向终局质量的“五语协同、双端互补”设计。它定义工程启动后的目标边界、跨语言契约和渐进式交付顺序，不改写已经冻结的五段版本协议、42 表核心约束或历史验证证据。

## 1. 转型目标

最终成品面向医学影像科研团队，提供两个互补入口：

1. **Avalonia 11 + .NET 10 (LTS) 桌面科研工作台**：聚焦“本地大体积 + 上传前 + 断网离线”——承担几十 GB 本地影像的 Rust C ABI 流式扫描（支持 Windows 长路径）、按 1000 项自动分片的数据集作用域秒传预检、**本地 2D DICOM/NIfTI 切片快检**（覆盖 16-bit `MONOCHROME2` 窗宽窗位、8-bit `RGB` Secondary Capture、1-bit `SEG` 掩码叠加、多帧 `US` 播放与无像素 `SR` 树视图）、类 Git 工作区/暂存/多目标标注绑定/结构化 Diff/本地检出、断网离线独立核验，以及一键唤起 Web 审阅门户定位到同一固定 Commit。
2. **Next.js Web 审阅与专业影像门户**：聚焦“零安装协作 + 研究级 3D/MPR + 审阅审计”——承担审核、发布/对账状态监控、验证报告、血缘可视化，以及基于 Orthanc/DICOMweb + OHIF Viewer（按 `SOPClassUID` 区分可 MPR/3D 序列与 2D SC/RGB 截图）与 NiiVue 的研究级检视及双 Commit 并排影像/语义对比。

两个入口共享同一个 `.NET 10` 业务主干和同一套冻结协议。桌面端可深度链接唤起 Web 审阅页或嵌入局部 WebView，但不会复制业务规则；Web 端也不能绕过主干直接写数据库、对象存储或链上节点。

## 2. 终局架构蓝图

```text
┌──────────────────────────────────────────┐    ┌──────────────────────────────────────────┐
│ Avalonia 11 + .NET 10 桌面科研工作台      │    │ Web 审阅与专业影像门户（Next.js）          │
│ Semi/Ursa UI，Win/Linux 跨平台            │    │ OHIF Viewer + DICOMweb + NiiVue           │
│ · 本地流式扫描 + 数据集作用域秒传预检      │    │ · 零安装审核、发布/对账监控、报告与血缘     │
│ · 本地 2D DICOM/NIfTI 切片快检与标注叠加  │    │ · 研究级 MPR/3D 检视与双 Commit 并排对比   │
│ · 类 Git 工作区/Diff/检出与断网离线核验   │    └───────────────────┬──────────────────────┘
└──────────────────┬───────────────────────┘                        │ REST / DICOMweb
                   └──────────────────────┬─────────────────────────┘
                                          ▼
             ┌───────────────────────────────────────────────────────┐
             │      C# / .NET 10 (LTS) 平台主干（唯一业务事实源）      │
             │ ASP.NET Core 10 · MedProvenance.Protocol              │
             │ SQL-First + Npgsql COPY / EF Core 10 · OIDC · RBAC    │
             │ 同步头解析：fo-dicom + 轻量 C# NIfTI 头读取（保 201）   │
             └───────────┬──────────────────────────┬────────────────┘
                         │                          │
         ┌───────────────▼───────┐      ┌───────────▼──────────────────────────┐
         │ Rust C ABI 原生算力核  │      │ Temporal 跨语言可靠编排控制面         │
         │ crates/hash-engine    │      │ · C# Worker (mvm-default)：          │
         │ SHA-256/BLAKE3/JCS    │      │   发布、核验、证据包、导出、派生索引   │
         │ 流式 Merkle 句柄 +     │      │ · Python Worker (mvm-imaging-qc /     │
         │ Rayon 线程复用池       │      │   mvm-research-pipeline)：            │
         └───────────────┬───────┘      │   pydicom 像素 PHI 扫描、nibabel/    │
                         │ P/Invoke/ABI │   SimpleITK 3D 空间核查、MONAI 加工   │
                         └──────┬───────┴───────────┬──────────────────────────┘
                                ▼                   ▼
┌─────────────────────┐  ┌─────────────────────────────┐  ┌─────────────────────────┐
│ Orthanc (C++)       │  │ 独立 Signer (C#/Nethereum)   │  │ Hyperledger Besu (QBFT) │
│ 标准 PACS/DICOMweb   │  │ 私钥隔离、mTLS、Nonce 围栏   │  │ AnchorRegistry.sol 存证 │
└─────────────────────┘  └─────────────────────────────┘  └─────────────────────────┘
        ＋ PostgreSQL 16（42 表 SQL-First 业务状态 + 独立 Temporal DB/角色）
        ＋ 零信任三层 CAS 缓存：mvm-cache-daemon（本机）→ 实验室 LAN Cache → MinIO（不可变对象 + 受限 IAM）
        ＋ OpenTelemetry / Prometheus / Grafana（观测与实验）
        ＋ Python 科研 SDK（medprovenance-sdk：ProofCarryingDataset 临床稀疏读取 + 实时 SHA-256 校验，直连 PyTorch/MONAI）
```

### 2.1 单一业务事实源与 SQL-First 持久层

ASP.NET Core 10（`.NET 10 LTS`）是业务规则、权限判断、事务边界、版本状态机、幂等、审计和对外 API 的唯一拥有者。它负责：

- 读取并校验 `Manifest v3`、`Changeset v1`、`ObjectState v1`、`Merkle v1`、`Subset Manifest v1` 和 `ReleaseCommitment v3` 的业务语义；
- 维护 42 表数据库契约、工作区、暂存、Commit、Release、验证和实验输入状态；
- 采用 **SQL-First + 双轨数据访问**：[greenfield-baseline.sql](./contracts/greenfield-baseline.sql) 与版本化原生 SQL 迁移是唯一 DDL 事实源（禁止 EF Core Code-First 接管 PostgreSQL `DOMAIN`、延迟约束或触发器）；常规查询使用无追踪 EF Core 10 或 Dapper，100K 成员快照写入、Ref CAS、Release 三表同步与验证定稿统一走 **Npgsql 原生事务 + `NpgsqlBinaryImporter`（二进制 `COPY`）**，全链路异步并设连接池与语句超时；
- 通过 Transactional Outbox 与持久化任务表驱动 Temporal 工作流；
- 对所有桌面端、Web 端、Python SDK 和后台 Activity 执行相同的授权、幂等和状态转换规则。

Python、Rust、Temporal、Orthanc、Signer 和 Besu 都通过明确契约协作，不形成并列业务 API 或第二套版本状态机。Stage 0 保留 Python 协议包、影像 Worker 骨架和验证脚本作为契约参考；业务 API 的最终所有者是 ASP.NET Core 10。

### 2.2 桌面端与 Web 端的互补边界

| 入口 | 适合承担的工作 | 不能拥有的权威 |
|---|---|---|
| Avalonia 桌面工作台 | 本地大批量扫描、数据集作用域预检秒传、本地 2D DICOM/NIfTI 切片快检（窗宽窗位/标注叠加/上传前初检）、工作区编辑、结构化 Diff、文件检出、断网离线证据核验、深度链接唤起 Web | 业务状态转换、权限绕过、跨数据集哈希探测、链上签名、独立摘要协议 |
| Next.js Web 门户 | 零安装审核、发布与对账监控、验证报告、审计查询、血缘图谱、OHIF（MPR/3D）与 NiiVue 专业检视、双 Commit 影像/语义并排对比 | 直接写 PG/MinIO/Besu、替代 .NET 授权、把 Temporal UI 当作业务血缘真相 |
| ASP.NET Core 10 API | 统一业务命令、查询、鉴权、事务、幂等、审计、状态机与同步快速影像头提取（`201`） | 深度像素级 PHI 扫描/3D 空间质检、原生并行算力核、私钥保管 |
| Temporal Web UI | 工作流运行状态、重试、事件历史和运维排障 | 完整业务血缘图或版本关系的唯一来源 |

OHIF、NiiVue、Orthanc 与桌面 2D 快检只提供研究级浏览和质检能力，不代表临床认证、诊断结论或医疗器械合规能力。

## 3. 语言与运行时职责矩阵

| 技术栈 | 目标职责 | 明确不承担 | 主要边界 |
|---|---|---|---|
| C# / `.NET 10 (LTS)` | ASP.NET Core 10 主干、Avalonia 11 桌面端（含本地 2D 切片快检）、Temporal C# Worker（`mvm-default`）、独立 Signer、共享协议类型、`fo-dicom` + 轻量 NIfTI 头同步解析（保 `201`） | 不把 Python 业务 API 作为并列主干；不把私钥放在 API；不让 EF Core Code-First 改写 SQL DDL | OpenAPI、Npgsql/COPY + EF Core 10、Temporal .NET SDK、P/Invoke |
| Python 3.12 | 独立 Temporal Python Worker（`mvm-imaging-qc` / `mvm-research-pipeline`）：`pydicom` 像素级烧录文字/PHI 扫描与复杂压缩传输语法校验、`nibabel`/`SimpleITK` 3D 体素与标注 Mask 空间几何一致性核查、`MONAI` 确定性加工；`medprovenance-sdk`（直连 PyTorch/MONAI）；E3 参考基线与 C#/Python 语义提取黄金对照 | 不拥有业务状态机、权限、事务和正式发布 HTTP API；不阻塞同步 `201` 上传链路 | Temporal Task Queue、SDK 包、冻结向量、C ABI `ctypes`/`cffi` |
| Rust | SHA-256/BLAKE3 流式并行哈希（线程本地 64 KiB 缓冲 + 复用 Rayon 池）、受限 JCS、流式 Merkle v1 构建器句柄（支持 L0 预计算叶哈希）与纯计算协议核 | 不解析业务权限、不访问数据库、不签名、不决定状态转换 | 稳定 C ABI（`cdylib`）、.NET P/Invoke、`ctypes`/`cffi` |
| TypeScript / Next.js | Web 审阅、报告展示、血缘视图和 OHIF/NiiVue 影像门户编排 | 不直接访问数据库、链、对象存储或修改 Commit | REST/OpenAPI、DICOMweb、受限代理 Viewer URL |
| Solidity / EVM | `AnchorRegistry` 链上承诺、构造期白名单防抢注、事件和幂等业务键 | 不存放影像、Manifest 全文或患者身份 | Contract ABI、ReleaseCommitment 编码、`trust-root.json` |

“五语协同”确保每种语言都站在其生态最不可替代的位置上协作。语言数量本身不构成论文贡献，论文贡献仍然是确定性版本演化、可恢复发布、独立核验及可复现实验输入。

## 4. 跨边界契约

### 4.1 OpenAPI：桌面端、Web 端与 .NET 主干

`docs/contracts/openapi.yaml` 继续作为 REST 契约唯一生成源（由 `build_openapi.py` 生成），当前为 **59 paths / 69 operations / 117 schemas / 35 error codes**（含 D-087 `preflight`、D-089 批量端点/`FILE_QUARANTINED`、D-090 六项领域扩展与 D-091 `/commits/{commit_id}/shards` 及两级 `Merkle v2` 证明）。迁移到 ASP.NET Core 10 后，路径、字段、错误码、幂等要求和异步轮询语义必须逐项兼容；客户端可由 OpenAPI 生成类型，但不能从客户端重新推导业务规则。

### 4.2 C ABI：.NET/Python 与 Rust

Rust 原生核（`crates/hash-engine/src/ffi.rs`）暴露稳定、与业务无关的 C ABI，消除 100K 条目传大 JSON 字符串的跨边界开销：

- **定长摘要（零 Rust 堆分配）**：`mvm_sha256_canonical_jcs`、`mvm_merkle_leaf_hash_v1`、`mvm_hash_file_sha256` 直接写入调用方提供的 32 字节缓冲区（C# 使用 `stackalloc byte[32]`）；
- **变长输出（成对释放）**：`mvm_canonical_jcs` 由 Rust 分配并经 `mvm_free_buffer` 释放，C# 侧集中在 `MedProvenance.HashInterop` 内以 `SafeHandle` 配对管理；
- **100K 流式 Merkle 构建器句柄与 Merkle v2 分片/证明核验**：通过 `mvm_merkle_builder_new` → `mvm_merkle_builder_push_entry_json` / `mvm_merkle_builder_push_leaf_hash` → `mvm_merkle_builder_finalize` → `mvm_merkle_builder_free` 流式喂入；同时提供 D-091 新增的 `mvm_merkle_v2_root_from_shards` 与 `mvm_verify_merkle_v2_proof` C ABI，直接支撑病例分片双层根计算与 544 B 单切片 / 224 B 整病例包含证明毫秒级离线核验；
- **文件流式哈希与线程池复用**：工作线程复用线程本地 64 KiB 缓冲区与按并发度缓存的 Rayon 线程池，消除 100K 文件场景下的重复堆分配与线程重建；
- 所有 `extern "C"` 入口用 `catch_unwind` 隔离 panic 并返回结构化状态码，Python 侧通过 `ctypes`/`cffi` 复用同一动态库。

Rust 不持有数据库连接、ORM 对象、身份上下文或工作流状态。正式存证仍使用 SHA-256，BLAKE3 只进入独立 E3 性能实验。

### 4.3 Temporal Task Queue：跨语言可靠编排与两级影像流水线

Temporal 按队列隔离职责，所有输入采用序列化业务 ID 与冻结上下文 JSON（如 `FrozenCommitContext`），不跨边界传递 ORM：

- **C# Worker（`mvm-default` 队列）**：负责 `ReleaseCommitWorkflow`、完整性验证、证据包构建、导出、派生索引、Outbox 消费、状态协调、Signer 调用和 Besu 回执对账；
- **Python Worker（`mvm-imaging-qc` 与 `mvm-research-pipeline` 队列）**：
  - `mvm-imaging-qc`：承接异步深度影像质检——`pydicom` 像素级烧录文字/PHI 扫描（将 `Secondary Capture`、`RGB` 或缺失 `BurnedInAnnotation=NO` 的对象置为高优先级队列）与复杂 DICOM 压缩传输语法兼容性检查、`nibabel`/`SimpleITK` 3D 体素维度与标注 Mask 仿射空间对齐校验，质检结论作为独立审计/质检记录落盘，不阻塞同步 `201` 上传接口；
  - `mvm-research-pipeline`：承接 Stage 4 确定性影像加工流水线（`MONAI`/`SimpleITK`）与科研任务。
- **跨语言语义一致性门禁与真实样片契约**：严格执行 [影像接入契约 §6](./contracts/imaging-ingest-contract.md#6-基于真实医学影像子集的接入与跨语言提取细则d-088)（DICOM 顶层 8 键、`SR→metadata`、精确十进制规范化与 NIfTI `datatype`/16 元素矩阵/`-0.0` 归零规则），直接从 `datasets/` 实测的 `remind`/`prostatex`/`ct-org`/`brats`/`lidc` 抽取黄金样本，CI 校验 `.NET 10` 同步解析与 Python（`pydicom`/`nibabel`）生成的 `semantic_metadata_digest` 逐字节一致。单文件流式上传上限 ≥ 512 MiB（覆盖 60.51 MiB `ct-org` 3D NIfTI）。

### 4.4 DICOMweb：影像服务边界

Orthanc 负责 PACS/DICOMweb 能力，.NET 10 主干负责数据集授权、版本身份和受限代理 Viewer URL。OHIF 通过受限代理 DICOMweb 获取影像；NiiVue 获取经过授权的 NIfTI 或派生体数据。任何影像展示都必须带固定的 `dataset_id`、`commit_id` 和授权上下文，不能把可变 `main` 头部当作历史快照。

### 4.5 Contract ABI：独立签名与 Besu

Signer 以 C# / `.NET 10` 实现，使用 Nethereum，运行在内部隔离网络中并强制 Worker-only mTLS 双向认证，持有机构级发布钱包并串行管理 SQLite WAL nonce 围栏。它只接受经过 .NET/Temporal 固定的 ReleaseCommitment 和允许的合约调用，不提供任意消息代签。Besu QBFT 只保存链上轻量承诺和事件；合约 ABI、链上编码、`authorizedPublishers` 构造白名单与密钥轮换/泄露处置（部署新合约地址并更新带外固定的 `trust-root.json` 区块窗口）严格遵循 [配置与信任根契约](./contracts/configuration-contract.md#3-钱包保管与轮换) 与 [合约分支规格](./contracts/contract-branches.md)。

## 5. Stage 0 现状与迁移边界

仓库当前处于 **Stage 0 契约收口与工程脚手架就绪（D-087—D-091）**：

- 已有 42 表绿地基线（含 D-089 晚锁/门禁/GC、D-090 人机来源/分层叠加/`MERKLE_TREE`/反向血缘索引与 D-091 `Manifest v4`/`Merkle v2` 分片列及成对校验）、OpenAPI 3.1（59 paths / 69 ops / 117 schemas / 35 errors）、现行 `archive-v4` 与对照 `archive-v3` 测试向量；
- 已有 `crates/hash-engine/`（含流式 `MerkleV1Builder`、`Merkle v2` 分片根与两级证明 C ABI、Windows 长路径词法规整与单算法隔离基准，12/12 测试通过）、`packages/contracts/`（`AnchorRegistry.sol` 支持成对 `(0x0400,0x0200)|(0x0300,0x0100)`，Foundry v1.11.0 + Solc 0.8.28 已实跑 **15/15 PASS**）、`services/imaging-worker/`、`infra/oidc-mock/`、`apps/web/`、最小权限隔离的 Docker Compose、`.dockerignore` 和Stage 0 检查脚本；
- 真实 ASP.NET Core 10 API、Avalonia 桌面工作台、C# Temporal Worker、Python 深度质检 Worker、C# Signer、`mvm-cache-daemon`、真实业务 HTTP、DICOM/NIfTI 业务导入、Besu 发布和端到端系统实验尚未完成。

因此，Stage 0 的测试通过只证明契约、协议核或脚手架范围内的事实，不代表目标业务系统已经实现。迁移期间允许 Python 协议包和 Worker 骨架承接参考逻辑，每项业务能力都有明确的最终所有者和退出条件。

## 6. 目标目录布局

下列目录表示终局目标；带“待实现”的目录不能被当前存在的同名脚手架误读为已完成：

```text
repo/
├─ apps/
│  ├─ desktop/                      # Avalonia 11 + .NET 10 桌面工作台（待实现）
│  └─ web/                          # Next.js Web 审阅与影像门户（Stage 0 骨架）
├─ src/
│  ├─ MedProvenance.Api/            # ASP.NET Core 10 业务主干 + 同步头解析（待实现）
│  ├─ MedProvenance.Application/    # 用例、状态机、授权和事务边界（待实现）
│  ├─ MedProvenance.Domain/         # 版本、发布、验证领域模型（待实现）
│  ├─ MedProvenance.Infrastructure/ # SQL-First Npgsql/COPY、EF Core 10、MinIO、OIDC（待实现）
│  ├─ MedProvenance.HashInterop/    # .NET 10 P/Invoke + SafeHandle（待实现）
│  ├─ MedProvenance.CacheDaemon/    # mvm-cache-daemon 零信任本机 CAS 缓存与虚拟挂载（待实现）
│  ├─ MedProvenance.Worker/         # Temporal C# Worker (mvm-default)（待实现）
│  ├─ MedProvenance.Signer/         # C# / Nethereum mTLS 独立签名器（待实现）
│  └─ MedProvenance.Protocol/       # .NET 10 共享协议类型与纯 C# 基线核（待实现）
├─ services/
│  ├─ imaging-worker/               # Python Temporal Worker (mvm-imaging-qc / research)（待实现）
│  └─ oidc-mock/                    # dev/test OIDC Mock
├─ crates/hash-engine/              # Rust C ABI 原生算力核（含流式 Merkle 句柄与 C ABI）
├─ packages/
│  ├─ protocol/                     # Python 协议包（逐步迁出对 docs/ 的运行时依赖）
│  ├─ sdk-python/                   # medprovenance-sdk（PyTorch/MONAI 训练直连，待实现）
│  └─ contracts/                    # Solidity/Foundry 合约与向量
├─ infra/                           # 最小权限 Compose、分服务 Dockerfile、Besu、监控与预检
└─ docs/                            # 规范、迁移、实验和核验记录
```

目录迁移遵循“先接入、再切换、最后退役”：Python 参考实现和 Worker 骨架在目标 `.NET 10` 主干通过契约回归前保留，不能把参考包误用为并列业务 API。

## 7. 分阶段迁移路线

| 阶段 | 目标 | 主要交付 | 退出证据 |
|---|---|---|---|
| 0. 契约、C ABI 核与基建收口 | 保持 Stage 0 基线并完成 D-091 `Manifest v4`/`Merkle v2` 跨语言契约闭环 | 42 表、OpenAPI 59/69/117/35、`archive-v4` + `archive-v3` 向量、Rust C ABI（含 Merkle v2）、15/15 合约测试、最小权限 Compose、`.dockerignore` 与 `.NET 10` 全栈预检 | 原生 PG 16.6 全量 + D-089/D-090/D-091 用例 PASS、OpenAPI 69/69 未打桩 PASS、Foundry 15/15 PASS、Rust 12/12 PASS、`archive-v4` 68/68 PASS、`preflight-check.ps1` 0 MISSING |
| 1A. 垂直闭环最小切片 | 尽早形成可运行、可演示的端到端产品路径 | 纯 C# `MedProvenance.Protocol`（支持 `Manifest v4`/`CaseShard v1`/`Merkle v2`）、ASP.NET Core 10 + SQL-First Npgsql/`COPY` 最小主干（含 `fo-dicom`/NIfTI 同步头解析、`preflight`/`objects:batch-register`/`changes:batch`（含 `actor_kind`/`source_layer`）与晚锁 `dataset_refs` 提交）、Avalonia 核心流程（含本地 2D 快检与临时后缀过滤）、离线核验、C# Signer(mTLS) 与单节点 Besu | 桌面端完成扫描、预检秒传、导入、提交、发布及离线核验同一 Commit；`archive-v4` 与 `archive-v3` 冻结向量通过 C# 校验；保留失败与恢复证据 |
| 1B. 全量契约、双端、领域门禁与深度质检补齐 | 完整实现平台契约、双端审阅体验、D-090/D-091 领域治理与两级影像流水线 | 补齐 OpenAPI 至 69/69（含 `commits/{commit_id}/shards`、`StagingPreview` Antique 语义异常折叠、`splits:validate` 防泄露门禁、`source_layers` 分层暂存、`blast-radius` 与 `redaction-workspace` 合规清理）、Next.js 门户、OHIF(MPR/3D)/NiiVue/双版对比、C# Temporal Worker（`mvm-default`）、Python 深度质检 Worker（`mvm-imaging-qc` 与隔离门禁）、Orthanc/DICOMweb、fail-closed `/readyz` 与多语言 CI | 69/69 操作兼容；C#/Python 语义提取黄金样本（含 `prostatex`）100% 一致；跨划分病例/像素泄露拦截与病例撤回爆炸半径端到端通过；桌面与 Web 状态一致；Worker 重启、RPC 超时、像素质检隔离和影像链路均有端到端证据 |
| 2. Rust C ABI 加速、Merkle v2 抽检与零信任缓存 | 接入可插拔原生流式算力核、病例级 544 B/224 B 抽检证明与三级零信任 CAS 缓存 | `MedProvenance.HashInterop`（.NET 10 P/Invoke + `SafeHandle`）与 Python `ctypes`/`cffi` 接入 `mvm_merkle_builder_*`、文件哈希、`mvm_merkle_v2_root_from_shards` 与 `mvm_verify_merkle_v2_proof`；落地 `CaseShard v1` 结构共享与 `proofs/merkle` 端点；落地 `MedProvenance.CacheDaemon`（本机 CAS → 实验室 LAN Cache → MinIO） | C#、Rust、Python 对 `archive-v4` 与 `archive-v3`/`l0-v1` 冻结向量 100% 一致；100K 单病例 544 B / 整病例 224 B 抽检离线验真通过且缓存损坏自动回源告警；性能对照包含纯 C# 基线与 v3 扁平对照 |
| 3. 观测、稀疏虚拟挂载与论文实验 | 形成论文和答辩级实证成品 | OTel、Prometheus/Grafana、`medprovenance-sdk`（`ProofCarryingDataset` 临床语义稀疏读取 + 实时 SHA-256 校验，及可选 WinFsp/ProjFS/FUSE 虚拟挂载）、三组哈希性能与单算法冷读隔离实验、1K/10K/100K 交叉轴、E1e/E4b 与四节点 QBFT 实验 | 原始实验记录、三语言 SHA-NI 硬件状态声明、跨语言确定性、稀疏挂载/三级缓存/抽检/爆炸半径实测与风险边界完整 |
| 4. 可选科研扩展 | 验证可重跑医学影像科研流水线 | `mvm-research-pipeline` 确定性 `MONAI`/`SimpleITK` 影像加工，或实际读回文件的抽样审计 | 输入输出绑定、可取回材料、干净环境独立重跑或检出概率与读回耗时证据 |

### 7.1 数据集作用域秒传预检与隐私边界（D-087）

`D-087` 新增 `POST /api/v1/datasets/{dataset_id}/files/preflight` 闭合桌面端秒传链路，同时严守零跨库存在性泄露红线：

- 仅允许已认证且具备目标数据集上传权限的成员调用，批量请求上限 1000 项，通过 POST Body 传递 `{sha256, size_bytes}` 避免摘要进入 URL 日志，并携带 `Idempotency-Key`；
- 服务端**仅查询当前数据集的 `dataset_file_objects` 与本数据集历史 Commit 成员中的 `READY` 文件**，**绝不查询全局 `file_objects`**；
- 即使相同字节已存在于其他数据集的物理存储中，本数据集预检也必须返回 `missing_in_dataset`，强制走完整上传、脱敏检查（`IMPORT_CHECK`）与本数据集 `dataset_file_objects` 绑定后才复用底层内容寻址存储。

## 8. 答辩演示验收场景

以下场景保留目标成品的演示脚本。执行步骤见[复演手册](./11-research-deployment-and-reproduction.md)，通过与受限项见[演示记录](./reviews/stage3/defense.md)。[抽检实测](./reviews/stage3/e4b-proof-and-withdrawal.md)中的 544 B 只计算两层兄弟哈希，完整证明还要携带成员与分片信息。真实数据的折叠计数必须使用现场质控状态。

1. 桌面端拖入大批量 DICOM/NIfTI，展示 Rust 流式扫描、数据集作用域秒传预检、本地 2D 切片快检（窗宽窗位/标注叠加）、病例/Study/Series/Instance 索引与工作区暂存；同时展示 Python `mvm-imaging-qc` 异步检出含烧录文字像素的反例。
2. 桌面端展示结构化 Diff，一键唤起 Web 端打开同一固定 Commit 的审阅页，通过 OHIF 进行 2D/MPR/3D 研究级浏览与双 Commit 并排影像对比。
3. 通过 NiiVue 打开授权的 NIfTI 或派生体数据，展示固定版本身份和对象血缘。
4. 强制停止发布 Worker，Temporal 恢复同一请求并继续执行；重复请求不产生重复 Commit 或锚定。
5. 修改本地 DICOM 一个字节，运行桌面离线核验器，以证据包、带外固定 `trust-root.json` 和链上承诺定位文件级差异。
6. 在受控测试环境中修改数据库版本字段，核验器报告数据库摘要与链上承诺冲突。
7. 观察 Grafana 中的 API、哈希、对象存储、Temporal、Signer、Besu 延迟和失败率，并把演示数据与论文实验数据分开标记。
8. **D-090 领域亮点演示**：① 在 100K `prostatex` 上用 Antique 语义折叠面板展示全绿项自动折叠与异常切片高亮，实际数量以运行报告为准，并对合成泄露划分触发 `409 SUBJECT_SPLIT_LEAKAGE` 阻断；② 仅下载单病例 + 544 B Merkle 包含证明离线对照链上 `merkleRoot` 秒级验真；③ 模拟某病例伦理撤回，秒级反演受影响 Commit/实验爆炸半径并一键生成合规重训工作区，随后通过 `ProofCarryingDataset` + 零信任三级缓存懒加载新版本完成校验训练。

离线核验仍需要预先取得的证据包、可信根和适用的链上或外部承诺；它不自动消除信任根、链访问和证据可获取性前提。

## 9. 论文实验与工程验收的衔接

目标架构把性能实验扩展为三组可归因实现：

1. Python `hashlib` 参考基线（`PYTHON_HASHLIB`）；
2. C# / `.NET 10` `System.IO.Pipelines`、`Span<T>` 和托管流式实现（`CSHARP_PIPELINES`）；
3. Rust C ABI + Rayon 原生并行流式实现（`RUST_C_ABI_RAYON`）。

三组必须读取同一组 `archive-v1/v3` 和 `l0-v1` 冻结向量，比较规范字节、文件摘要、Manifest、Merkle Root 和失败行为。E3 冷读实验必须按单算法独立执行（使用 `benchmark_hash_files_single` 与显式缓存隔离/独立副本），严禁单次调用顺序跑多算法造成 OS 页缓存串扰，并显式记录三语言 SHA-256 硬件指令集（SHA-NI / OpenSSL / Windows CNG）启用状态。

系统级实验继续使用 `N_t = 1K/10K/100K`、变化比例、历史深度、冷/热缓存、CPU/I/O/内存/WAL/持久化空间和四节点 Besu QBFT 口径。OHIF/NiiVue 和桌面 2D 快检效果可作为系统工程演示指标，但不写成临床性能或认证结论。

## 10. 迁移映射与主要风险

| 现有资产 | 目标归属 | 迁移动作 |
|---|---|---|
| OpenAPI 59/69/117 与 42 表 `greenfield-baseline.sql` | `.NET 10` 主干（`src/MedProvenance.Api`） | 纯绿地直接落地 ASP.NET Core 10 端点与 SQL-First Npgsql/`COPY`（Stage 0 旧 Python 占位服务已清理） |
| Temporal 工作流契约（`workflow-contract.md` / `workflow_types.py`） | `MedProvenance.Worker` + `services/imaging-worker/` | C# Worker 承载 `mvm-default` 状态协调，Python 独立承载 `mvm-imaging-qc` 深度质检与 `mvm-research-pipeline` |
| 签名契约与 `signer-sqlite-schema.sql` | `MedProvenance.Signer`（C# / Nethereum） | 直接按签名服务契约、mTLS 与 SQLite WAL 架构实施，私钥不迁入 API 或浏览器 |
| `crates/hash-engine/` | Rust C ABI 算力核 | 已补齐 `src/ffi.rs`、流式 `MerkleV1Builder`、Merkle v2 分片根/证明核验与单算法隔离基准（12/12 PASS）；Stage 2 接入 .NET P/Invoke 与 Python `ctypes`/`cffi` |
| `apps/web/` | Next.js Web 审阅门户 | 保留 OpenAPI 驱动查询与受限代理 Viewer 入口，补齐审阅、双版影像对比、报告、血缘和权限状态 |
| `packages/contracts/` | Besu QBFT 存证合约 | `AnchorRegistry.sol` 已通过 15/15 Foundry 测试（支持 v4/v2 与 v3/v1 成对校验），Stage 1B 部署联调 |

主要风险是跨语言协议与语义提取漂移、桌面端离线权限边界、DICOMweb 与版本快照身份错配、Temporal 双队列与数据库状态不一致、Signer nonce 并发、冷读缓存污染、同机 QBFT 实验被过度外推，以及把研究级影像浏览描述成临床能力。每项风险都以冻结向量、跨语言黄金对照、日志和明确验收范围约束。
