# 基于区块链存证技术的医学影像数据集管理与可信版本追溯系统的设计与实现

本页汇总毕业设计项目 **MedProvenance** 的文档索引与技术基线。系统定位、功能、使用场景和当前进度见[项目总览](../README.md)。

## 文档状态

- 方案修订：`0.27`（D-086—D-091 五语协同 `.NET 10 LTS` 终局架构、真实 100K 影像细则、批量/质检门禁、Git+Scion 六项扩展及经用户批准的**病例分片双层 `Manifest v4` + `CaseShard v1` + `Merkle v2`** 正式协议基线），原 `archive-v3` 扁平基线完整保留作性能对照
- 最近一次工程索引更新于 2027-01-01。
- 桌面工作台与 [Web 门户](../apps/web/README.md)已经接入 69 项业务操作，见[独立环境验收入口](../tests/MedProvenance.Integration.Tests/README.md)。契约检查和实际运行结果分别记录。
- 工程入口见[分阶段开发与验收方案](./10-development-roadmap.md)。[总体设计 §12](./02-system-overall-design.md#12-分阶段交付)规定阶段范围，[Web 设计原型](../design-prototypes/web-portal/README.md)提供六个视图的交互参考。
- [原生校验](../crates/hash-engine/README.md)、[缓存服务](../src/MedProvenance.CacheDaemon/README.md)和[Python SDK](../packages/sdk-python/README.md)分开部署。执行 [Stage 2 检查](../infra/scripts/stage2-check.ps1)复核绑定和故障场景。

## 开工前入口

首次检出请按[根目录开工指引](../README.md#81-开工前基线与实施顺序)准备 Python 环境、原生 PostgreSQL 验证依赖和固定版本的 `forge-std`。在仓库根目录运行以下命令。

```powershell
pwsh -NoProfile -File infra/scripts/stage0-check.ps1 -Strict -Full -NativePostgres
```

检查覆盖 [Stage 0 基线](./reviews/README.md)。业务验收另见[独立服务检查](../tests/MedProvenance.Integration.Tests/README.md)。要复算已有结果或从头测量，请使用[研究环境手册](./11-research-deployment-and-reproduction.md)。

## 文档索引

| 文档 | 内容 | 版本 | 状态 |
|---|---|---|---|
| [系统需求规格说明书](./01-system-requirements-specification.md) | 项目目标、范围、角色边界、功能（含 D-090 六项领域扩展）和验收标准 | `0.14` | 现行需求 |
| [系统总体设计说明书](./02-system-overall-design.md) | 双端架构、69 项 API、两级影像流水线、Git+Scion 六项扩展、Manifest v4/Merkle v2 与实施顺序 | `0.27` | 现行方案 |
| [数据模型与版本规范](./03-data-model-and-version-specification.md) | 42 表全清单与约束、**Manifest v4/CaseShard v1/Merkle v2**、目标 Ref、受控 GC/晚锁与登记证据 | `0.24` | 现行契约 |
| [研究设计与待讨论问题](./04-research-design-and-open-questions.md) | 跨语言确定性、单算法冷读隔离基准、真实 1K/10K/100K 子集、v3 vs v4 对照与 E1—E4/E1e/E4b 实验矩阵 | `0.27` | 现行研究计划 |
| [研究决策记录](./05-decision-log.md) | 既有决策、D-082—D-091（含经用户批准的病例分片 Manifest v4 + Merkle v2 协议升级） | `0.27` | 当前基线 |
| [Merkle Tree 技术规范](./06-merkle-tree-specification.md) | **Merkle v2**（`0x03` 病例分片双层树与两级包含证明）及保留的 Merkle v1 扁平对照规范 | `2.0` | 现行协议 |
| [版本控制实施记录](./07-version-control-implementation.md) | Python 参考实现边界、协议兼容、D-089—D-091 收口与目标架构迁移入口 | `0.27` | 参考与迁移说明 |
| [威胁模型与相关工作](./08-threat-model-and-related-work.md) | 部分妥协、TSA/日志对照、同域文献和贡献矩阵 | `1.0` | 论证基线 |
| [目标架构与转型迁移方案](./09-target-architecture-and-transition-plan.md) | 五语协同、双端互补、`.NET 10 LTS`、零信任三层 CAS 缓存、跨边界契约与演示验收 | `0.27` | 目标与[实测范围](./reviews/README.md)分列 |
| [分阶段开发与验收方案](./10-development-roadmap.md) | 首轮任务、阶段依赖、六个视图、[69 项接口分工](./10-development-roadmap.md#9-业务接口分工)及实验交付 | 基于 `0.27` | 实施路线 |
| [研究环境部署与复演](./11-research-deployment-and-reproduction.md) | 独立检出、合成演示、真实数据检查、四节点网络、监控、正式实验和制表 | D-091 | [Stage 3 实测索引](./reviews/stage3/README.md) |
| [研究结果与讨论](./12-research-results-and-discussion.md) | 版本成本、变更与恢复、摘要吞吐、四验证者发布、在线登记及撤回 | D-091 | [原始记录和复算表](./reviews/stage3/README.md) |
| [合成影像裁剪与独立复演](./13-research-pipeline-replay.md) | 固定实验输入、SimpleITK 裁剪、输出版本、镜像归档与失败对照 | D-091 | [联调入口](../tests/MedProvenance.Integration.Tests/run_research.py) |
| [工程交付与运行指南](./14-engineering-and-release.md) | 合成演示、项目级 Node、MSI 与便携版、校验清单和 CI | D-091 | [Stage 5 专项记录](./reviews/stage5/README.md) |
| [缺陷修复、CI 扩展与本地测试方案](./15-regression-and-ci-plan.md) | PR #1 五项回归、合并检查、分层本地测试和发布验收 | 基于 `4a56071` | [执行入口](../tests/MedProvenance.Integration.Tests/README.md#统一检查入口) |
| [实施前可执行契约](./contracts/README.md) | 42 表绿地基线与 Signer WAL DDL、OpenAPI 59/69/117/35、D-088—D-091 细则、15/15 合约单测与预检 | `1.7` | 工作流已支持 v4/v2 与 v3/v1 |

数据库契约以唯一纯净绿地基线 [greenfield-baseline.sql](./contracts/greenfield-baseline.sql)（42 表，0 条 `NOT VALID`）为准。现行协议为 **Manifest v4 + CaseShard v1 + Merkle v2 + Changeset v1 + ObjectState v1 + Subset Manifest v1**（ReleaseCommitment 11 字段形状不变，`manifestSchemaVersion = 0x0400 (1024)`、`merkleSchemaVersion = 0x0200 (512)`）；原 **Manifest v3 + Merkle v1**（`0x0300`/`0x0100`）与 `archive-v1`/`archive-v3`/`l0-v1` 原样保留作为论文扁平基线对照与原子测试向量。

单父分叉、多命名 WORK Ref、目标分支并发与恢复规则已全量吸收进 [03 数据模型与版本规范](./03-data-model-and-version-specification.md)、[greenfield-baseline.sql](./contracts/greenfield-baseline.sql) 与 [研究决策 D-082/D-083](./05-decision-log.md)；真实服务集成在 Stage 1 实施。

[实施记录](./07-version-control-implementation.md) 说明改动和范围；[参考实现](./reference/version_control.py)、[Manifest v4 参考实现](./reference/manifest_v4.py) 与 [行为测试](./reference/test_version_control.py) 可直接运行；[向量索引](./fixtures/README.md) 区分现行和对照基线。

在项目根目录运行（Python 3.10+ 标准库）：

```powershell
python -I -B -X utf8 docs/reference/test_version_control.py
python -I -B -X utf8 docs/reference/test_manifest_v4.py
python -I -B -X utf8 docs/reference/test_l0_acceleration.py
python -I -B -X utf8 docs/fixtures/archive-v4/verify_vectors.py
python -I -B -X utf8 docs/fixtures/archive-v3/verify_vectors.py
python -I -B -X utf8 docs/fixtures/archive-v1/verify_vectors.py
python -I -B -X utf8 docs/reviews/verify_protocol_sections.py
```

现行 D-091 协议哈希与纯净绿地原生 PostgreSQL 16.6 基线见[核验索引](./reviews/README.md)。参考实现不包含数据库、HTTP、真实上传、权限系统或链上集成，不等于服务已上线。

## 当前已确定的技术路线

以下为目标技术路线。各功能的实现和验证范围见[项目进度](../README.md#7-当前进度与预期交付)。

- 桌面端：Avalonia 11、`.NET 10 (LTS)`、Semi/Ursa UI（含本地 2D 切片快检、数据集作用域预检秒传与离线核验）
- Web 端：Next.js、React、TypeScript、Tailwind CSS、shadcn/ui、TanStack Query、OHIF Viewer（MPR/3D）、NiiVue
- 业务主干：ASP.NET Core 10、C#、SQL-First Npgsql/`COPY` + 无追踪 EF Core 10、`fo-dicom` + 轻量 C# NIfTI 头同步解析
- 数据库：PostgreSQL 16（42 表 SQL-First 业务状态 + 独立 Temporal DB/非超级用户角色；MVP 阶段暂不引入 Redis）
- 认证与签名：OIDC IdP（`dev`/`test` 使用受保护的轻量 `oidc-mock`）、C# / Nethereum 独立 mTLS 签名器
- 文件存储：S3 兼容对象存储（MinIO，拆分 root 与受限应用 IAM 账号）
- DICOM 服务：Orthanc、DICOMweb、OHIF Viewer
- NIfTI 浏览：NiiVue
- 高性能计算：Rust C ABI（`src/ffi.rs` + 流式 Merkle 句柄）+ Rayon 复用池；.NET 10 通过 P/Invoke + `SafeHandle`，Python 通过 `ctypes`/`cffi`
- 哈希：SHA-256（正式存证）、BLAKE3（独立 E3 单算法冷读隔离性能对比）
- 数据摘要：Manifest、Merkle Tree
- 工作流：Temporal、C# Worker（`mvm-default`）、Python 独立 Worker（`mvm-imaging-qc` 像素级 PHI/3D 空间质检与 `mvm-research-pipeline` 固定参数的 SimpleITK 裁剪）
- 区块链：Hyperledger Besu、QBFT、Solidity、Foundry
- 链交互：C# Signer、Nethereum、Contract ABI
- 部署与可选监控：Docker Compose（`dev` 最小权限精简栈；`research` 含四节点 QBFT 及可选 `monitoring` profile 的 Prometheus/Grafana）

## 当前研究基线

- 采用“可信版本闭环优先”方案，并以 Changeset 驱动、内容寻址和完整快照为版本控制核心；
- Commit 与 Release 分离：Commit 表示平台内部不可变快照，Release 表示完成链上可信存证；
- 摘要计算分两阶段：Commit 完整物化并冻结 Manifest、Manifest Digest 和 Merkle Root；普通 Release 复核当前文件、本次 Changeset、直接父绑定和候选摘要，通过后才生成 ReleaseCommitment；完整父链重放由独立验证和实验登记承担；
- Workspace、Staging Index、Changeset、Dataset Commit、Release Record、Dataset Ref 和 Derived Index 构成版本控制对象模型；
- File Object 使用 SHA-256 内容寻址，Manifest 保存完整版本状态；
- 目标支持 DICOM 完整导入与浏览，NIfTI 支持导入、摘要、版本管理和基础预览；
- 单父版本、唯一 main 与多个命名 WORK Ref；候选准备后按目标 Ref 执行最终 CAS，分支之间不合并、不自动同步；新建object_id必须UUIDv7，追加命中率实测；
- 暂存固定内容，Manifest v4 绑定 Changeset v1 的摘要，独立验证时重放完整历史。
- 恢复以目标 Ref 的当前头部为父，记录所选历史版本；标注绑定确切影像内容和语义摘要；
- 完整快照处理仍含 O(N)，对象/病例历史由父索引和 Changeset 递归派生，异步或按需构建；
- 验证者通过固定摘要的证据包取得原始 Manifest/Changeset 父链；缺失、不可访问与内容不匹配分别报告；
- E1a 比较全量/增量索引，E1b 比较单 main、分支分散和同分支 CAS 竞争，E1c 规定分块清单的实测立项门槛，E1d 验证 L0 增量 Merkle 与规范化缓存；
- 测试规模为当前成员数 N_t = 1K、10K、100K，根 N_0、逐版变化、历史深度和唯一文件字节另记；CPU/I/O、持久空间/峰值内存分开，报告斜率与 R²；
- 正式存证链使用 SHA-256，BLAKE3 作为性能对比算法且不进入正式 Manifest；
- 正式发布采用病例分片的 Merkle v2，Merkle v1 保留作扁平对照。
- 论文基线比较 Python `hashlib`、C# / `.NET 10` 托管流式和 Rust C ABI + Rayon 三组摘要实现（单算法冷读隔离并显式声明 SHA-NI 硬件指令集状态）；
- 常规开发联调使用单节点。[发布与恢复实验](./reviews/stage3/e4-publication.md)使用同机四节点 Besu QBFT 网络。
- 标注与影像统一进入 Manifest，通过 `role` 区分；
- 机构私钥由独立 Signer 保管，发布 Worker 经 mTLS 调用。链上 publisher 为机构地址，链下 `published_by_user_id` 记录实际操作者。
- 链下 JCS 与链上 `bytes32` 沿用固定编码规则（UUID 零扩展、根父版本 `null`/全零、小写地址、`keccak256` 算法标识）。正式版本对为 `0x0400/0x0200`，扁平对照为 `0x0300/0x0100`，不得混配。
- 实验追溯采用轻量记录，冻结 Changeset 及其摘要、版本摘要、Release 承诺摘要、证据包对象及摘要、登记验证 ID、病例与对象清单以及子集 Manifest 摘要；验证 ID 绑定当次完整重放的已完成 PASS；
- 首次登记实验输入若证据包未就绪，返回构建任务并等待完整核验，不写入空包占位、不提前启动实验；
- 恢复一致性只要求文件 SHA-256、Manifest 条目和 Merkle Root 一致，不要求新旧 Manifest Digest 相同；
- 论文明确区块链的威胁模型和能力边界。

## 使用约定

本文档中的“必须”表示系统基础能力或研究闭环所必需的约束；“建议”表示当前推荐方案；“待讨论”表示仍可能根据实验资源和论文篇幅调整的内容。已经采纳的研究基线记录在 [研究决策记录](./05-decision-log.md) 中。

当前不将以下内容视为已完成承诺：生产级多租户、高可用联盟链治理、复杂标注编辑、复杂版本合并、临床环境合规认证和大规模商业化部署。
