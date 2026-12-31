# 系统需求规格说明书

## 1. 文档信息

- 项目名称：基于区块链存证技术的医学影像数据集管理与可信版本追溯系统的设计与实现
- 软件名称：MedProvenance
- 文档版本：`0.14`
- 更新时间：2026-12-26
- 文档状态：业务系统尚未开工的需求设计，采用 D-082 命名分支、D-084 服务契约、D-085 实施前契约收口基线、D-086/D-087 五语协同双端互补 `.NET 10 (LTS)` 终局架构与 D-088/D-089/D-090 真实影像/100K 批量/Git+Scion 六项扩展契约

## 2. 项目背景

医学影像数据集通常由病例、DICOM 影像、NIfTI 文件、标注、元数据和实验产物组成。数据在清洗、脱敏、筛选、标注和实验过程中会持续变化。仅依赖文件名、目录结构或普通数据库记录，难以同时满足以下要求：

1. 复现某一次研究使用的精确数据范围；
2. 追踪数据集从父版本到当前版本的演化关系；
3. 检测文件、清单或版本关系是否被篡改；
4. 证明某个版本摘要在某个时间已经完成存证；
5. 将实验结果与确切的数据版本和参数关联起来。

本系统拟采用模块化单体架构，通过对象存储保存医学影像文件，通过 PostgreSQL 管理业务元数据和版本关系，通过 Rust C ABI 算力核提高批量指纹计算性能，通过 Manifest 和 Merkle Tree 生成数据集版本摘要，并将必要的证明信息写入 Hyperledger Besu 联盟链。系统不在区块链上保存医学影像或患者隐私数据。

## 3. 建设目标

### 3.1 总体目标

设计并实现面向科研场景的医学影像数据集管理与可信版本追溯系统。系统支持在 Workspace 中修改数据，通过 Staging 选择变更，以 Changeset 记录增量并生成 Dataset Commit 快照。正式发布时，系统通过 Release 将发布承诺写入联盟链，为后续完整性核验提供依据。

### 3.2 研究目标

重点研究以下三个问题：

1. 如何对医学影像数据集进行细粒度、可恢复、可比较的版本管理；
2. 如何使用 Rust、文件哈希和 Merkle Tree 高效构建数据集版本指纹；
3. 如何通过链上链下协同机制验证版本完整性并追溯科研实验输入。

### 3.3 首个可演示版本目标

首个可演示版本必须完成以下闭环：

```text
导入数据 → 创建 Workspace → 修改并生成 Changeset
→ Staging 选择变化 → 生成 Dataset Commit 和完整 Manifest
→ 构建 Merkle Root → 提交 Besu Release
→ 确认交易 → 发布正式版本
→ 修改文件或元数据 → 执行验证 → 定位差异
```

本研究正式采用“可信版本闭环优先”方案：DICOM 完整支持，NIfTI 完成导入、哈希、版本管理和基础预览，复杂 NIfTI 编辑能力后置。

## 4. 用户和角色

### 4.1 研究人员

- 创建和浏览数据集；
- 创建 Workspace 组织变更；
- 查看版本差异和历史关系；
- 发起 Release 发布；
- 查询链上存证和验证结果；
- 创建实验并关联数据集版本。

### 4.2 数据管理员

- 导入和整理影像文件；
- 管理病例、影像、标注和元数据；
- 核对待导入影像采用的去标识配置及其检查记录，复核配置覆盖范围内的元数据和像素风险；
- 处理导入失败和数据质量问题。

### 4.3 审核人员

- 审核 Release 发布请求；
- 查看 Manifest、Merkle Root 和链上交易；
- 执行或复核完整性验证；
- 查看审计记录。

### 4.4 系统管理员

- 管理用户、平台角色（`users.platform_role`）和 OIDC 身份绑定；
- 管理存储、工作流、独立签名服务、链节点和服务配置；
- 查看系统运行状态、失败任务，并在满足条件时执行发布永久放弃（`ABANDONED`）运维操作；
- 不因系统管理员身份自动获得任何数据集的影像/标注读写权限，仅在被显式授予对应 `dataset_members` 角色后才可访问该数据集数据。

### 4.5 权限矩阵

| 操作 | 研究人员 | 数据管理员 | 审核人员 | 系统管理员 |
|---|---:|---:|---:|---:|
| 查看已授权数据集 | ✓ | ✓ | ✓ | 需数据集授权 |
| 导入文件和创建逻辑对象 | 读 | ✓ | 读 | 需数据集授权 |
| 创建 Workspace 和编辑 Staging | ✓ | ✓ | 读 | 需数据集授权 |
| 提交 Dataset Commit（冻结版本） | ✓ | ✓ | 可复核 | 需数据集授权 |
| 发起 Release 发布 | ✓ | ✓ | ✓ | 需数据集授权 |
| 复核发布结果和链上承诺 | ✓ | ✓ | ✓ | 需数据集授权 |
| 配置机构发布钱包与签名服务 | — | — | — | ✓ |
| 查询链上交易与系统运行状态 | ✓ | ✓ | ✓ | ✓ |
| 发起完整性验证 | ✓ | ✓ | ✓ | 需数据集授权 |
| 管理用户、平台角色、链节点与运维配置 | — | — | — | ✓ |

权限必须同时校验两个正交维度：平台角色（持久化于 `users.platform_role`，取值为 `RESEARCHER`、`DATA_STEWARD`、`REVIEWER`、`SYS_ADMIN`）与数据集访问范围（持久化于 `dataset_members`）。默认情况下，任何用户只能访问已获显式授权的数据集；系统管理员的运维权限（用户/角色管理、节点与签名配置、故障诊断与 `ABANDONED` 运维）不自动转化为数据集业务数据或医学影像的读写浏览权限。病例归属与文件引用同样按数据集边界隔离（`dataset_subjects`、`dataset_file_objects`），禁止跨数据集探测或复用未授权文件内容。所有发布、验证、导入和权限变更均写入审计日志。

首版不启用双人审核：具备发布权限的用户发起 Release 后直接进入发布工作流，审核人员负责复核结果而不是前置审批。若后续启用双人审核，必须新增审核状态并同步修改状态机，不能只在权限表上加一行。

## 5. 功能需求

### FR-01 用户、角色和审计

系统应支持基于 OIDC 的统一身份认证（`dev`/`test` 档位可使用受保护的轻量 OIDC Mock，生产环境接入机构 OIDC IdP）、平台角色与数据集成员双维权限校验和关键操作审计。至少需要记录登录、数据导入、版本创建、版本冻结、Release 发布、链上提交、发布放弃和验证操作。

### FR-02 数据集管理

系统应支持：

- 创建、编辑和归档数据集；
- 设置数据集名称、描述、用途、数据类型和负责人；
- 查看数据集的当前版本和历史 Commit；
- 管理数据集成员及其元数据。

### FR-03 医学影像管理

系统应支持：

- 数据集作用域秒传预检（仅在当前数据集授权域内校验已有 `READY` 文件，禁止跨数据集存在性探测）；
- DICOM 文件同步导入、头字段去标识规则检查与语义白名单登记（`.NET 10` 内置 `fo-dicom` 保同步 `201` 契约）；
- 异步深度影像质检（Python Worker `mvm-imaging-qc` 执行像素级烧录文字/PHI 扫描、复杂传输语法检查与 3D 标注空间对齐校验）；
- 桌面端本地 2D DICOM/NIfTI 切片快检（窗宽窗位、切片滑动、标注叠加与上传前初检）；
- 通过 Orthanc 和受限代理 DICOMweb 访问影像；
- Web 端 OHIF Viewer（MPR/3D）浏览 DICOM 影像与双 Commit 并排对比；
- NIfTI 文件导入、头字段语义摘要登记与 NiiVue 预览；
- 标注文件与病例或影像对象关联。

DICOM 语义摘要至少覆盖模态、图像尺寸、帧数、像素间距、层厚、方向和位置等非隐私字段。NIfTI 语义摘要至少覆盖维度、数据类型、体素尺寸、qform/sform 代码和空间变换矩阵。患者身份字段、原始路径和隐私标签不进入链上承诺。

### FR-04 版本管理

系统应支持：

- 为一个 Dataset Ref 创建多个独立 Workspace；
- 在 Workspace 中上传、修改、移动、删除和恢复数据对象；
- 计算 Workspace 相对于基准 Dataset Commit 的变化；
- 将变化选择性加入 Staging Index；
- 预览 Staging 后的最终数据集状态，并输出按病例/序列/来源角色/叠加层与异常桶折叠的语义审阅摘要及领域防泄露门禁结果（D-090）；
- 支持区分 `HUMAN`/`QC_WORKER`/`AI_AGENT` 变更来源及按逻辑叠加层（`source_layer`）选择性暂存，提交冻结时扁平化为标准不可变 Manifest；
- 支持基于固定 Commit 的训练/验证/测试防泄露校验（跨划分零病例重叠、跨病例零物理像素重合），违规阻断并返回 `409 SUBJECT_SPLIT_LEAKAGE`；
- 生成只记录增量变化的 Changeset；
- 基于单父 Commit 创建新的 Dataset Commit；
- 为每个 Commit 生成完整不可变 Manifest；
- 查看两个 Commit 之间的文件、路径、医学元数据和语义差异；
- 从历史 Commit 创建新的 Workspace 或恢复 Commit；
- 禁止直接修改已创建的 Dataset Commit。

### FR-05 Workspace、Staging 和 Changeset

系统应支持：

- Workspace 绑定一个基准 Dataset Commit；
- 同一数据集允许多个 Workspace 并行存在；
- Staging Index 记录本次提交计划纳入的对象变化；
- Changeset 保存父 Commit、变化项、前后对象状态和操作者；
- 根 Commit 仍必须具有 Changeset，其 `parent_commit_id` 使用数据库 NULL，不使用零值 UUID；
- 对同一对象同时发生路径和内容变化时，记录 `MOVED_AND_MODIFIED`，并保留完整前后状态；
- 暂存固定选中内容；暂存 A 后编辑 B 时提交 A 并保留 B；
- 部分提交后保留未暂存与暂存后的编辑，并相对新 Commit 重算剩余变化；
- 未被选入 Staging 的变化不影响本次 Commit；
- Changeset 保存完整 ObjectState，可从父快照确定性重放；纯元数据修改也记录；
- Changeset 摘要由 Manifest v3 绑定，覆盖作者、时间、说明和恢复来源；
- Changeset 采用追加式记录，已创建 Changeset 不原地修改。

### FR-06 指纹和摘要计算

系统应支持：

- 对版本内文件计算 SHA-256；
- 在独立性能实验中对版本内文件计算 BLAKE3；
- 生成规范化 Manifest；
- 构建 Merkle Tree 并得到 Merkle Root；
- Commit 阶段冻结 Manifest Digest 和 Merkle Root；
- 在 Release 复核通过后生成包含版本元数据的 `ReleaseCommitment`；
- 保存算法、规范版本和计算时间；
- 查看计算任务状态和失败原因。

正式存证固定使用 SHA-256，正式 Manifest、Merkle Tree 和 ReleaseCommitment 不包含 BLAKE3。BLAKE3 只写入独立性能实验记录。以后如需将 BLAKE3 纳入正式存证，必须使用新的规范版本。

摘要计算分为两个阶段，且不得混用：

| 阶段 | 计算动作 | 结果处理 |
|---|---|---|
| Commit | 生成完整 Manifest、计算 Manifest Digest、构建 Merkle Root | 冻结，写入 Commit，此后不可修改 |
| Release | 重新读取文件、重算 SHA-256、重建候选 Manifest 和 Merkle Root | 只与冻结值比较，不回写 Commit |

### FR-07 Commit 和区块链 Release

系统应支持：

- 创建平台内部不可变 Dataset Commit；
- 保存完整 Manifest、Manifest Digest 和 Merkle Root；
- 将 Commit 转换为 Release 请求；
- 记录 ReleaseCommitment、发布者和链上交易；
- 分别维护 Commit Request、Dataset Commit、Release Request、Release Record 和 Chain Anchor 的状态：
  - Commit Request：PENDING、PREPARING、READY、COMMITTED、FAILED；
  - Dataset Commit：仅成功时写入 COMMITTED；
  - Release Request：`PENDING`、`RUNNING`、`RETRYABLE`、`CONFIRMED`、`FAILED`、`RECONCILE_FAILED`、`ABANDONED`；
  - Release Record：`PENDING`、`VERIFYING`、`READY_TO_ANCHOR`、`ANCHORING`、`RETRYABLE`、`RELEASED`、`FAILED`、`RECONCILE_FAILED`、`ABANDONED`；
  - Chain Anchor：`PENDING`、`SUBMITTED`、`CONFIRMED`、`RECONCILE_FAILED`、`ABANDONED`；
- 链上失败不破坏已经形成的 Dataset Commit；
- 提交链上存证交易；
- 查询交易哈希、区块号、回执状态和合约事件；
- 支持因超时、服务中断导致的重试；
- 防止同一业务存证被重复登记；
- 不向链上写入医学影像内容和患者身份信息。

### FR-08 完整性验证

系统应支持：

- 对当前文件重新计算哈希；
- 与已发布版本 Manifest 比较；
- 重新计算本地 Merkle Root；
- 与数据库摘要和链上摘要比较；
- 定位新增、删除、替换和路径变化的文件；
- 区分 `ADDED`、`DELETED`、`MODIFIED`、`MOVED`、`MOVED_AND_MODIFIED` 和 `UNCHANGED`；
- 对 DICOM 和 NIfTI 提供独立的语义差异说明；
- 取得不可变版本证据包，核验 Changeset 摘要、父摘要链及根至目标的独立重放；
- 支持按单个对象或病例导出冻结 `Merkle v1` 轻量包含证明（100K 规模单叶约 544 B），供外部审稿人/监管方在不下载全量数据集的前提下对照链上 `merkleRoot` 离线抽检（D-090）；
- 分别报告证据缺失/不可访问和内容不匹配，缺少原文时不得返回验证通过；
- 生成可保存的验证报告。

字节级完整性和医学语义差异必须分开：SHA-256 判断原始文件字节是否一致，语义差异用于解释 DICOM 标签、NIfTI 维度或空间变换等内容发生了什么变化。

验证报告明确标识 FULL 或 EVIDENCE_REPLAY，以及链上锚定或本地快照的信任依据。证据重放通过不等于当前文件字节通过；摘要不能保证原始证据始终可下载。证据包、获取接口和字段分别以 03 §10、02 §5.2.3 为准。

### FR-09 引用、恢复和派生索引

系统应支持：

- Dataset Ref 指向当前目标 Commit；每个数据集保留唯一 `main`，并允许稳定 ID 的 WORK 用途分支；
- 从 Commit 派生病例历史、对象历史、版本 Diff、统计与可重建 `MERKLE_TREE` 索引缓存；
- 支持按临床语义（病例/模态/角色/划分，默认排除 `QUARANTINED`）解析固定 Commit 稀疏视图，并由 `medprovenance-sdk` / `mvm-cache-daemon` 在零信任三层 CAS 缓存（本机 → 实验室 LAN → MinIO）上实现边懒加载边 SHA-256 校验的虚拟读取（D-090）；
- 支持针对伦理撤回或脏病例反查受影响的 Commit、Ref、发布与实验运行（爆炸半径反演），并一键创建合规清理工作区生成重训/Unlearning 新版本，同时保留链上不可抵赖历史锚点（D-090）；
- 对象/病例历史使用同类型父索引与本次 Changeset 递归派生，保留父索引和载荷摘要；
- Derived Index 可以删除并从 Commit、Changeset 和 Manifest 重建；
- 恢复操作固定目标 Ref、预期头和锁版本，以目标 Ref 当前头建立新的 Workspace。来源必须位于该 Ref 可恢复的祖先区间，提交后生成新的 Commit，保留历史 Commit；
- 查询结果能够标识其来源 Commit 和索引生成时间。

### FR-10 实验追溯

系统应支持：

- 创建实验记录；
- 关联一个不可变数据集版本；
- 保存 Changeset、Manifest 摘要和 Merkle Root；
- 保存代码版本、参数摘要和运行环境摘要；
- 关联实验输入、输出和结果文件；
- 查询实验与数据版本之间的关系。

实验输入必须保存以下不可变快照字段，不得只保存可随数据集变化的外键：`dataset_id`、`dataset_commit_id`、`changeset_id`、`changeset_digest`、`dataset_manifest_digest`、`dataset_merkle_root`、`release_commitment_digest`、`evidence_bundle_object_id`、`evidence_bundle_digest`、`evidence_verification_id`、实际病例清单、实际影像和标注对象清单、`subset_manifest_digest`、预处理配置摘要和代码 Commit ID。登记前须获取并核验完整证据包，按 03 §11 引用本次已完成且重放通过的验证记录，保留当时的 scope、信任依据、可获取性与报告；后续重验追加新验证，不覆盖登记依据。首次登记若包未构建，按 02 §5.2.3 返回构建任务，等待完整父链证据与重放通过才写入输入记录、允许启动实验；不写入空包占位。`release_commitment_digest` 为空表示创建输入时该版本尚未成功 Release，需要链上追溯的实验必须选用已发布版本。证据字段不改变 Subset Manifest v1。

首版每个实验在同一 Commit 上登记一份输入。同一 Commit 的不同子集、预处理配置或代码版本通过不同实验分别登记，已有运行保留原输入引用。

## 6. 非功能需求

### NFR-01 一致性

Dataset Commit 与 Release Record 的冻结内容必须不可变。数据库、对象存储和区块链之间采用可恢复的异步流程，Commit 成功独立于发布结果。仅锚定记录创建前进入终态 FAILED 时，允许以新的幂等键对同一 Commit 发起发布。创建锚定记录后，沿既有请求重试或对账，满足条件时按 03 的规则进入 ABANDONED。ABANDONED 后如需再次发布相同内容，须创建新 Commit。

### NFR-02 可追溯性

Dataset Commit 与 Release Record 的追溯职责必须分开，不得把链上发布信息写回 Commit：

| 对象 | 必须能够定位到 |
|---|---|
| Dataset Commit | 父 Commit（根版本为空）、Changeset、完整 Manifest、Manifest Digest、Merkle Root、文件级 SHA-256 和条目数 |
| Release Record | 该 Commit、Release Request、publisher 地址、实际操作者、Commitment Digest、Chain Anchor、交易哈希、区块号和发布时间 |

Commit 阶段不依赖区块链即可完成上述追溯；Release 记录只追加链上证明信息，不改写 Commit 的 Manifest、摘要或成员关系。COMMITTED 保持“完整成员状态已物化且摘要冻结”；普通 Release 复核当前文件、本次 Changeset 原文与直接父绑定、候选摘要，不要求取回全部祖先并从根重放。完整历史重放属于独立验证和实验登记前证据核验，Release 成功不能替代该范围的 PASS（D-066）。

### NFR-03 可复现性

Manifest、Merkle Tree 和验证算法必须有明确的规范版本。相同输入、相同规范和相同排序规则应产生相同摘要。

### NFR-04 性能

系统应记录哈希吞吐量、Manifest 生成时间、Merkle Tree 构建时间、链上确认时间和端到端发布耗时，为 SHA-256 与 BLAKE3 对比实验提供数据。性能基线至少包括：

1. Python `hashlib` 参考基线；
2. C# / `.NET 10 (LTS)` `System.IO.Pipelines` + `Span<T>` 托管流式；
3. Rust C ABI + Rayon 原生并行（单算法冷读隔离基准）。

测试应分别记录文件读取耗时和哈希计算耗时，避免将 I/O 瓶颈误判为 CPU 计算性能。默认 N 为当前成员数 N_t，根成员数另记 N_0；按 04 §9.1—§9.4 记录阶段 CPU、I/O、墙钟、峰值内存和持久空间，并报告斜率、R²、残差以及随 Δ/N/H 的独立变化。L0 必须保持冻结协议摘要逐位一致，中间增删的全量回退列为边界证据。

### NFR-05 安全和隐私

- 区块链只保存摘要和证明信息；
- 患者身份信息应与科研数据分离；
- 原型演示与验收选用合成影像或已获授权的公开去标识化影像，记录去标识配置版本、元数据与像素检查范围，以及待人工复核的项目；
- 对象存储访问使用受控 URL 或权限校验；
- 关键操作写入审计日志；
- 生产部署时应接入密钥管理和传输加密。

### NFR-06 可维护性

系统采用模块化单体和跨语言独立工作进程。ASP.NET Core 10（`.NET 10 LTS`）是唯一业务主干并承担同步快速影像头提取与 SQL-First Npgsql/`COPY` 持久层；C# Temporal Worker（`mvm-default`）负责发布、核验、证据包、导出和索引编排；Python Temporal Worker（`mvm-imaging-qc` / `mvm-research-pipeline`）承担 `pydicom`/`nibabel`/`SimpleITK`/`MONAI` 像素级质检、3D 空间核查与科研流水线，并配套科研 SDK 和实验脚本，不单独维护并列业务 HTTP API；Rust 通过稳定 C ABI 与流式 Merkle 句柄提供纯计算加速。

### NFR-07 版本控制可恢复性

- 通过版本证据包取得根至目标的 Changeset 原像，确定性重放恢复完整状态，并比对各版 Manifest 与 Merkle Root；
- 任何派生索引都可以从 Commit、Changeset 和 Manifest 重建；
- 历史重放只作为校验和索引重建手段，不作为读取正式快照的唯一方式；
- Changeset 采用追加式记录，单个变化项具备稳定身份；
- 内容寻址文件对象允许跨病例、跨 Workspace 和跨 Commit 复用。

### NFR-08 威胁模型边界

系统用于发现链下记录与可信发布承诺之间的不一致，不承诺参与方、验证节点或密钥持有者全部诚实。若所有验证节点及其密钥同时被控制，联盟链不能单独保证数据来源真实。系统也不能证明最初导入的数据本身没有错误，只能证明发布后的摘要与当前验证对象是否一致。

管理员同时控制数据库和发布私钥时，在独立可信链视图及共识假设仍成立的条件下，已确认旧Commit承诺仍可作为篡改参照；攻击者仍可发布新的恶意Commit，系统不能据签名推断内容真实或个人意图。论文定位为“面向多机构联盟链审计的机制设计与原型验证，首版为单机构仿真”。TSA与日志方案的适用条件、部分妥协实验及同域对照见[威胁模型与相关工作](./08-threat-model-and-related-work.md)。

### NFR-09 权限、密钥和审计

- API 使用统一认证和角色授权；
- 数据集访问权限与平台角色同时生效；
- 发布钱包私钥只在 Worker 或独立签名环境中使用；
- 私钥、数据库密码、对象存储密钥和 JWT 签名密钥不得进入代码仓库；
- 关键操作必须包含操作者、资源、前后状态、请求 ID 和时间；
- 审计记录采用追加写入，不能由普通业务用户修改或删除。

## 7. 范围边界

### 首期包含

- DICOM 数据集管理；
- NIfTI 文件导入和基础预览；
- 数据集版本、差异和恢复草稿；
- SHA-256、独立性能实验中的 BLAKE3、Manifest、Merkle Tree 和 ReleaseCommitment；
- Besu 测试网络和 Solidity 存证合约；
- Temporal 发布工作流；
- 链上链下完整性验证；
- 实验与数据版本关联。

### 首期不包含

- 临床生产环境部署认证；
- 真实患者身份管理；
- 复杂的在线影像编辑；
- 多组织、多租户治理体系；
- 复杂版本分支合并算法；
- 大规模商业化数据交换市场；
- 全面的临床决策支持功能。

## 8. 初步验收标准

1. 能够导入一组脱敏 DICOM 文件并创建 File Object；
2. 能够创建 Workspace，并相对于基准 Commit 产生 Changeset；
3. 能够将部分变化加入 Staging Index 并预览最终状态；
4. 能够从 Staging 生成完整 Manifest 和 Dataset Commit；
5. 能够对 Commit 内文件计算 SHA-256，并在独立性能实验中计算 BLAKE3；
6. 能够生成确定性的 Manifest Digest 和 Merkle Root；
7. 能够将 Dataset Commit 转换为 Release，由机构发布钱包提交、查询 Besu 交易回执，并在链下区分实际发布操作者与链上 publisher；
8. 能够在链上失败时保留 Commit，并重新发起 Release；
9. 能够修改文件或元数据后检测版本不一致并定位对象；
10. 能够从历史 Commit 创建新的 Workspace 或恢复 Commit；
11. 能够让一次实验引用明确的 Dataset Commit、对象清单和摘要；
12. 能够记录发布失败、重试和最终状态；
13. 能够提供 1K、10K、100K 文件规模下的快照、Changeset、哈希、发布和恢复实验数据；
14. 能够分别报告字节级完整性和 DICOM/NIfTI 语义差异。

## 9. 测试方法和验收条件

### 9.1 功能验收

1. 导入脱敏 DICOM 文件后，能够生成 `data_object`、File Object 和 Orthanc 映射；
2. 创建两个单父 Dataset Commit，能够正确展示新增、删除、修改、移动和未变化对象；
3. Release 后，Manifest、Merkle Root 和 ReleaseCommitment 可由数据库和链上交易共同查询；
4. 修改文件字节、文件路径、Manifest 字段和父版本字段时，验证任务能够分别定位异常层级；
5. 从历史 Commit 恢复时创建新 Workspace，历史 Commit 不被更新；
6. 实验输入能够保存病例范围、对象清单、子集摘要、固定的版本证据包以及登记时依据的完整重放 PASS 记录；错误验证身份、摘要、状态、scope 或信任依据不能通过登记；
7. 外部验证者只依赖可信锚定、证据包和所需文件即可复核，不依赖业务数据库或派生索引；缺失祖先证据时报告不完整；
8. 对象/病例历史的全量与增量构建结果及摘要一致，删除父缓存后可重建；单数据集并发提交的 REF_MOVED 率、重试率和有效吞吐按 04 E1b 实测。

### 9.2 可靠性验收

1. 同一个 `Idempotency-Key` 重复提交不会生成两个逻辑发布请求；
2. Worker 重启后工作流能够继续；
3. RPC 超时后不会盲目重复发送交易；
4. 链上已确认、数据库未更新时，后台对账能够补齐 `chain_anchor`；
5. 交易未确认时 Release Record 保持未完成状态（`PENDING`、`VERIFYING`、`READY_TO_ANCHOR`、`ANCHORING` 或 `RETRYABLE`），不能提前标记为 `RELEASED`；只有满足 03 §5.1 的人工终结条件时才能同步进入 `ABANDONED`，其后同 Commit 禁止重新发布；
6. Dataset Ref 被其他 Workspace 推进时返回 `409 REF_MOVED`，原 Workspace 和 Staging 不被删除；
7. 同一 SHA-256 内容只登记一个 File Object，多个逻辑对象可以复用该对象。

### 9.3 性能和实验验收

1. 提供 1K、10K、100K 文件规模的测试记录；
2. 对比 Python `hashlib` 参考基线、C# / `.NET 10` 托管流式和 Rust C ABI + Rayon 原生并行（单算法隔离冷读，显式记录 SHA-NI 硬件状态）；
3. 分别记录 I/O、哈希、总耗时、CPU 和内存；
4. 提供版本差异分类的 Precision、Recall、F1；
5. 提供恢复后的三层一致性数据：文件 SHA-256 一致率、Manifest 文件条目一致率、Merkle Root 一致率；恢复生成的新 Commit 按新的 `commit_id` 和父版本关系重新计算 Manifest Digest，不要求与原 Manifest Digest 相同；
6. 提供可靠发布最终状态正确率、重复存证数量和故障恢复时间。

## 10. 当前研究基线

| 决策项 | 当前基线 |
|---|---|
| 版本控制模型 | Changeset 驱动、内容寻址、完整快照、Merkle 可验证、区块链 Release |
| 数据类型 | DICOM 完整支持，NIfTI 基础支持 |
| 数据规模 | 1K、10K、100K 文件三级测试 |
| 版本关系 | 单父版本、唯一 main 与多个 WORK Ref；每条 Ref 内部追加并执行最终 CAS，分支之间不合并、不自动同步 |
| Commit 与 Release | Commit 内部不可变，Release 完成链上存证 |
| 文件对象 | SHA-256 内容寻址，跨病例和跨版本复用 |
| 派生数据 | Ref、Diff、历史和统计索引可重建 |
| 区块链实验 | 四节点 Besu QBFT，开发联调可先单节点 |
| 实验追溯 | 轻量记录数据子集、Manifest 摘要和代码版本 |
| 标注归属 | 与影像统一进入 Manifest，通过 `role` 区分 |

## 11. 待讨论问题

- 是否需要在首版之外扩展通用版本合并算法；命名用途分支已纳入当前 P1，merge/rebase 仍后置；
- 是否需要双人审核后才能发布；
- 是否保存全部 Merkle 证明路径，还是按需重建；
- DICOM 语义差异字段白名单的最终范围；
- NIfTI 语义差异是否进入首轮论文实验；
- 四个 QBFT 节点是否分布到多台主机，还是只在同机模拟；
- 是否加入模型权重、容器镜像和随机种子等 AI 实验复现信息。

## 12. 版本操作验收补充（2026-11-08）

本节细化 FR-05、NFR-07；字段与操作规则以 03 §12 为准。

| 场景 | 必须满足的行为 |
|---|---|
| 重放 | 新增、删除、移动、纯元数据与影像/标注成对更新后，完整状态与冻结快照一致；错误 before_state 拒绝 |
| 暂存与部分提交 | 提交固定暂存内容，后续编辑和未选中变化全部保留 |
| 并发提交 | 相同目标 Ref 上的两个请求至多一个推进成功；不同 Ref 互不因 Ref CAS 产生冲突；失败方不丢编辑，不产生可见半成品 Commit |
| 冲突续作 | 普通工作区无冲突可 refresh；对象、路径及标注冲突明确反馈；恢复工作区重新创建 |
| 历史恢复 | 在 main 和 WORK 分别固定目标 Ref、预期头及锁版本。把当前头 V3 恢复到区间内 V1 时，以 V3 为父生成 V4。未追加编辑时内容与 V1 相同，Manifest Digest 按新身份重算。过期头返回 REF_MOVED，恢复工作区 refresh 返回 RESTORE_RESTART_REQUIRED，越界来源返回 RESTORE_OUTSIDE_BRANCH_HISTORY |
| 幂等 | 同键同载荷返回同一请求和 Commit；同键异载荷拒绝；修订输入后使用新键 |
| 标注关联 | 绑定确切影像内容与语义摘要；目标缺失、过期或重复均拒绝 |
| 变化记录篡改 | 作者、说明、时间和前后状态篡改导致对可信外部摘要的核验失败 |
| 按需读取 | 分页、导出和实验输入固定 Commit 与成员清单，不随 Ref 推进改变 |

当前保留单父版本和唯一 main，并支持多个命名 WORK Ref。分支核心语义已有参考模型回归；同 Ref 与不同 Ref 的数据库事务已在原生 PostgreSQL 双会话验证。应用请求的冲突映射、真实 HTTP 恢复、服务权限和跨系统故障恢复仍须分别验收。[分支契约验收](./02-system-overall-design.md#123-工程实施前的分支契约验收)
