# 基于区块链存证的医学影像数据集管理与可信版本追溯平台

本毕业设计旨在开发一个**面向医学影像科研团队的桌面科研工作台 + Web 审阅与专业影像门户**，对 DICOM 与 NIfTI 影像、标注文件及相关元数据提供统一管理。研究人员可在 Avalonia 桌面端整理本地数据、按需选择本次提交的修改、创建数据集版本、比较差异或离线核验。审核人员可在 Next.js Web 端查看报告、复核发布结果、追溯血缘并通过 OHIF/NiiVue 进行研究级影像检视。

项目的核心目标是让科研所用数据能够**“说得清楚、找得回来、核验一致”**——即随时能够明确回答：**实验究竟使用了哪个数据版本、包含哪些病例和文件、后续经历了哪些修改，以及当前拿到的数据是否仍与正式发布时完全一致。**

> **协议基线为 D-091。** 桌面工作台与 [Web 审阅门户](apps/web/README.md)共用真实 API。可在桌面导入、版本化和离线核验，在浏览器复核影像、登记实验与追溯撤回影响。[本地运行与验收](tests/MedProvenance.Integration.Tests/README.md)使用隔离服务和合成输入，真实样本检查单独启用。[Stage 3 复演手册](docs/11-research-deployment-and-reproduction.md)给出研究环境和实测步骤。[研究结果与讨论](docs/12-research-results-and-discussion.md)汇总收益、瓶颈与适用范围。[Stage 4 科研复演](docs/13-research-pipeline-replay.md)演示如何从固定实验输入重新生成一份合成 NIfTI 裁剪结果。
>
> [运行与打包](docs/14-engineering-and-release.md) · [Stage 5 工程验收](docs/reviews/stage5/README.md) · [首次检出与完整检查](#81-开工前基线与实施顺序) · [核验记录](docs/reviews/README.md) · [数据集来源](datasets/README.md#数据集来源) · [许可证](LICENSE)
>
> 当前协议为 `Manifest v4 + CaseShard v1 + Merkle v2`，保留 v3/v1 作为扁平对照。[Web 设计原型](design-prototypes/web-portal/README.md)使用模拟数据独立运行。正式门户和领域扩展按[分阶段开发与验收方案](docs/10-development-roadmap.md)推进。

## 1. 为什么要做这个项目

在医学影像科研流程中，数据集在脱敏、清洗、筛选、重新标注和实验迭代过程中会持续发生变化。例如，同一批 CT 影像可能先经过病例筛选，随后补充标注，再修正影像元数据。若仅依靠文件夹命名和人工台账登记，事后很难准确还原某次实验实际使用的究竟是哪一份数据内容。

本项目围绕科研协作中的五类核心痛点展开：

| 科研协作中的典型痛点 | 平台提供的核心能力 |
|---|---|
| 数据集历经反复修改，历史实验所用的那一版难以还原 | 为每次版本提交保存边界清晰、不可篡改的完整版本快照 |
| 难以厘清两个版本之间具体改动了哪些内容 | 精准区分文件新增、删除、内容修改、路径移动与元数据变化，并完整保留对象演化历史 |
| 底层影像更新后，失效的旧版标注仍可能被误用 | 将标注严格绑定至确切的影像内容与语义状态，自动检验关联关系是否依然有效 |
| 本地文件或清单被替换后，仅凭当前数据库记录难以自证 | 将正式发布摘要登记至联盟链，通过交叉比对底层文件、版本清单与链上记录来核验一致性 |
| 实验记录仅留存数据集名称，无法锁定实际输入范围 | 冻结实验所用的数据版本、病例与对象子集，并同步关联预处理配置摘要及代码版本 |

平台主要面向**研究人员**、**数据管理员**、**审核人员**和**系统管理员**四类角色，分别承担数据检索使用、数据整理维护、结果复核查验及平台基础运维职责。其中，系统管理员的平台运维权限与数据集数据访问权限采用**正交隔离**设计，运维身份并不自动拥有医学影像数据的浏览权。

## 2. 最终要做出什么样的系统

本项目预期交付一个由桌面科研工作台和 Web 审阅门户组成的原型平台，完整覆盖数据版本管理与可信验证全流程。桌面端适合本地大批量影像处理和断网核验，Web 端适合零安装审核、发布和专业影像浏览。核心功能模块如下：

| 功能模块 | 支持的核心操作 |
|---|---|
| **数据集与影像管理** | 创建科研数据集，导入脱敏影像和标注文件，查看病例详情、影像元数据并进行在线预览 |
| **工作区与暂存区** | 在独立工作区中整理数据，按需选择纳入本次提交的变更项，同时保留工作区内尚未提交的修改 |
| **版本历史、比较与恢复** | 追溯版本演进来源与变更说明，对比任意两版的数据差异，或将指定历史版本的内容恢复为一个新版本 |
| **正式发布与链上存证** | 对已提交的内部版本执行二次复核，发起联盟链存证，并跟踪交易广播、区块确认状态及失败重试结果 |
| **完整性验证** | 对底层文件、版本清单及发布摘要进行交叉比对，精准定位异常对象并生成结构化验证报告 |
| **实验输入追溯** | 登记并冻结实验使用的数据版本与实际子集，关联代码版本、预处理配置摘要及实验输出产物 |
| **权限与审计** | 按角色与数据集范围实施细粒度访问控制，全程记录数据导入、版本提交、存证发布、完整性验证等关键操作 |

在系统范围与协作规则上，首版设定如下边界：
- **影像格式支持**：以 **DICOM** 为主要业务对象；**NIfTI** 格式支持导入、摘要计算、版本管理和基础预览。
- **版本协作模型**：支持多个独立工作区并行工作，版本引用采用“唯一 `main` 主线 + 多个命名 `WORK` 分支（Ref）”的单父提交结构；各分支之间相互独立，不进行分支合并，也不自动同步。
- **远期扩展方向**：复杂的多分支合并、高级在线影像标注编辑以及全流程实验训练管理平台，均列为后续扩展方向。

## 3. 一个具体使用场景

以下以某科研团队开展“脱敏肺部 CT 影像研究”为例，说明平台的典型使用流程：

1. **导入初始数据**：数据管理员创建数据集，批量导入脱敏 CT 影像及对应标注文件，完成病例与影像元数据登记。
2. **按需选择并提交修改**：研究人员在独立工作区中筛选病例、修订标注，仅将确认就绪的修改放入暂存区并提交为内部版本 `V1`；其余尚未完成的修改继续保留在工作区中。
3. **正式发布 `V1`**：当 `V1` 需作为基准版本正式定稿时，平台重新读取底层文件并核验已冻结的版本摘要；确认一致后，将发布证明提交至联盟链，记录链上交易与区块确认结果。
4. **登记并冻结实验输入**：某次实验选取了 `V1` 中的一部分病例作为输入。平台据此固定该实验绑定的数据版本、对象清单和子集摘要，并记录预处理配置摘要与代码版本。即便数据集随后继续更新，也不会改变这次实验已固化的输入记录。
5. **迭代形成新版本**：团队后续新增病例或修正标注后提交生成版本 `V2`，可随时查看从 `V1` 到 `V2` 的具体变更明细；当底层影像发生变化时，系统还会检查原有标注是否仍对应正确的影像内容。
6. **完整性核验与历史恢复**：在成果复核阶段，可随时检验当前底层文件是否与已发布的链上记录一致。若团队需要回退到 `V1` 的数据内容，系统会以当前最新版本 `V2` 为父节点创建恢复版本 `V3`，在还原 `V1` 内容的同时，完整保留 `V1`、`V2` 的历史演进记录。

毕业设计演示将完整呈现上述标准流程，并重点演示**底层文件或清单被篡改后如何检出差异**，以及**链上发布中断或失败后如何安全恢复**。

## 4. 版本管理与区块链如何配合

为兼顾日常数据整理的高效性与正式发布的严谨性，平台通过五类核心对象将**日常修改、版本冻结与链上正式发布**解耦管理：

| 核心概念 | 在本项目中的定位与含义 |
|---|---|
| **Workspace（工作区）** | 基于某一既有版本派生出的独立操作空间，用于日常数据整理与编辑修改 |
| **Staging（暂存区）** | 归集本次准备提交的变更内容；执行暂存操作时即锁定所选对象当时的状态 |
| **Changeset（变更集）** | 记录相对于父版本改动了哪些对象，完整保留变更前后的状态、操作者及变更说明 |
| **Commit（版本提交）** | 冻结一份完整的数据集状态快照，固化该版本的文件组成、元数据及各项摘要 |
| **Release（正式发布）** | 对某个已提交的 Commit 执行完整性复核并完成链上存证，追加正式发布证明 |

```mermaid
flowchart TD
    W["导入与编辑工作区"] --> S["选择变化并暂存"]
    S --> C["Commit：冻结完整版本"]

    C --> D["比较版本与查看历史"]
    D --> N["创建历史恢复工作区"]
    N --> NC["提交新的恢复版本"]

    C --> R["Release：复核冻结内容"]
    R -->|一致| B["联盟链存证并确认发布"]
    R -->|不一致| F["定位差异，修复后重新复核"]
    B --> V["核验版本与追溯实验输入"]
```

围绕上述流程，版本控制与区块链存证按以下机制协同运作：

- **清单与 Merkle 摘要冻结**：每个版本均保存一份完整的 **Manifest（版本清单）**，详细列出版本成员、文件摘要及相关元数据，并绑定对应 Changeset 的摘要；**Merkle Tree** 则将规范化后的版本条目组织为可确定性重算的哈希树，生成用于整体比对的 **Merkle Root**。清单与各项摘要在 `Commit` 时即予以冻结；随后的 `Release` 阶段仅执行重新计算与比对，**绝不能用发布时的当前文件反写或覆盖原先冻结的摘要值**。
- **链下提交与链上发布解耦**：`Commit` 完全在链下即可完成。日常的版本比较与历史恢复均直接基于链下已冻结的快照进行；仅在需要正式存证时才按需执行 `Release`。即便链上发布因故失败，已成功提交的链下内部版本依然完好保留。
- **历史恢复与发布差异处置**：执行历史恢复时，系统会在选定的 `main` 或命名 `WORK` 分支上创建恢复工作区；新生成的恢复提交以该目标分支（Ref）的当前头部为父节点，并将所选的历史 Commit 记录为恢复来源。而在 `Release` 发布复核时，一旦发现底层数据与冻结摘要存在差异，须先定位问题，待修复底层异常后再重新核验；若确实需要变更已冻结版本的数据内容，则应创建新的 `Commit`，再对新版本发起 `Release`。
- **链上与链下的数据分工**：体量较大的影像、标注文件及完整清单保存在链下对象存储中，业务元数据与版本演进关系由数据库管理；联盟链上仅保存轻量且必要的发布摘要与证明信息，患者隐私身份与原始影像内容严格留在链下。链上记录作为不可篡改的外部基准，为后续核验提供可对照的发布依据。
- **“可信”与实验追溯的能力边界**：本项目所称的“可信”，是指在既定的联盟链共识与发布密钥信任假设下，系统能够可靠地发现当前数据与已存证版本之间的不一致；**它不等同于证明原始影像质量、人工标注精度或临床结论本身正确**。同理，实验追溯首先保证实验输入数据“可精确定位、可独立核对”；至于完整模型结果的复现，则还需要运行环境、模型权重和随机性控制等额外条件配合。

## 5. 毕业设计要研究和验证什么

本课题的研究主线是**“基于增量变更集与内容寻址的医学影像数据集可信版本管理机制”**，重点围绕以下三个核心问题展开研究：

1. **版本能否被准确比较和一致性恢复？**
   通过稳定的对象身份标识、增量变更集（Changeset）和完整快照来描述影像、标注与元数据的跨版本演化，并保证部分暂存提交、多工作区并行操作及历史恢复过程的一致性。
2. **能否减少多版本重复存储并提升大规模摘要计算效率？**
   按文件内容摘要进行内容寻址以跨版本复用相同内容；对比 Python、C# / `.NET 10` 托管流式和 Rust 原生并行三组计算策略（单算法冷读隔离并显式声明 SHA-NI 指令集状态），将底层文件 I/O 读取耗时与 CPU 摘要计算耗时解耦并分别测量。
3. **发布证明能否被可靠生成并有效用于篡改核验？**
   将链下版本快照与链上发布承诺可靠关联，妥善处理发布重试与服务中断恢复，并验证当底层文件、版本清单或版本父子关系被非法修改时，系统能否准确检出并定位异常。

论文计划通过以下七组实验构建实证证据链：

| 实验专题 | 重点考察内容与核心指标 |
|---|---|
| **全量复制、内容复用与 Changeset 管理对比** | 对比不同模式下的存储空间增量、快照写入开销、提交耗时与历史查询成本 |
| **历史索引全量重建与递归增量派生** | 在保证输出索引与摘要完全一致的前提下，对比构建成本、冷恢复耗时、I/O 读写量与长链历史查询性能 |
| **多 Workspace 并发与清单表示对照** | 测量并发提交下的 `REF_MOVED` 冲突率、重试率与有效吞吐量；评估清单解析、子集定位及增量更新成本 |
| **L0 局部重算与规范化缓存** | 覆盖“成员不变、末尾追加、中间增删”三类负载，分别评价摘要一致率、`SHA-256` 调用次数、缓存空间成本与实际业务耗时 |
| **版本差异识别、变更重放与历史恢复** | 验证文件及元数据变化分类识别、标注关联有效性检查、历史恢复一致性与并发冲突处理 |
| **Python、C# 与 Rust 摘要计算对比** | 对比 Python `hashlib`、C# / `.NET 10` `Pipelines` + `Span<T>` 托管流式实现及 Rust C ABI + Rayon 并行流式哈希（单算法冷读隔离）的吞吐量与系统资源开销 |
| **链上存证、故障恢复与篡改检测** | 评估端到端发布耗时、重复请求幂等性、超时重试恢复、证据包获取与独立重放能力，并严格区分“数据缺失”与“内容不匹配” |

在实验设计与方法学原则上，遵循以下约定：
- **实验规模与成本模型检验**：测试规模设定为**当前成员数 `N_t` = 1K、10K、100K**（根版本成员数另记为 `N_0`），同时控制总字节数、变化比例、历史深度和缓存冷热状态。实验过程分别独立记录 CPU 耗时、文件 I/O、墙钟时间（Wall-clock）、峰值内存和持久化空间占用，通过回归斜率、`R²` 及单变量独立变化来检验成本模型。业务功能验证使用公开脱敏医学影像；大规模压力测试可补充大小可控的测试文件。论文链上实验计划采用**四节点 Besu QBFT 网络**。
- **算法选型与归因诚实性**：正式版本协议统一使用 **SHA-256**，而 **BLAKE3** 仅用于独立性能对比实验。各项优化的收益分别独立实测与归因——内容寻址去重负责减少重复存储，Rust 并行哈希针对 CPU 计算成本，递归增量派生针对历史索引构建。需要明确的是，维护完整 Manifest 所需的 `O(N)` 处理开销，是为换取“独立可验证性”和“直接快照恢复能力”而付出的必要代价；**不能因为引入了增量变更集，就预先宣称整个提交过程只需处理变化部分**。分块清单（Chunked Manifest）仅在预定实验判据成立后，才另立协议扩展提案。

## 6. 拟采用的技术方案

系统采用 **`.NET 10 (LTS)` 平台主干、桌面端与 Web 端互补、跨语言异步编排和原生流式算力核**相配合的架构，按以下层次与职责组织（此表为目标技术路线，各模块的当前集成进度见第 7 节）：

| 架构层次 | 核心技术选型 | 主要职责与边界 |
|---|---|---|
| **桌面科研工作台** | Avalonia 11、`.NET 10 (LTS)`、Semi/Ursa UI | 本地影像流式扫描、数据集作用域秒传预检、本地 2D DICOM/NIfTI 切片快检、Workspace/Staging、结构化 Diff、离线证据核验 |
| **Web 审阅与影像门户** | Next.js、React、TypeScript、Tailwind CSS、shadcn/ui、TanStack Query、OHIF、NiiVue | 零安装审核、发布与对账监控、验证报告、血缘视图及 OHIF(MPR/3D)/NiiVue 双版研究级浏览 |
| **业务 API 与平台主干** | ASP.NET Core 10、C#、SQL-First Npgsql/`COPY` + 无追踪 EF Core 10、`fo-dicom` | 单一业务事实源、细粒度权限、数据集日常业务、同步快速影像头解析（保 `201`）、版本控制、审计及实验输入追溯 |
| **元数据与文件存储** | PostgreSQL 16、S3 兼容对象存储（MinIO） | PostgreSQL 管理版本演进关系、幂等记录与任务状态、安全审计日志（Temporal 独立 DB/非超级用户角色）；MinIO 拆分 root 与受限应用 IAM 账号存储不可变文件内容（MVP 阶段暂不引入 Redis） |
| **认证与签名** | OIDC IdP（`dev`/`test` 轻量 Mock）、独立 C# Signer（mTLS） | 统一身份认证、机构发布钱包私钥隔离托管、Worker-only mTLS 与链上 nonce 串行管理 |
| **医学影像浏览** | Orthanc、DICOMweb、OHIF Viewer、NiiVue | DICOM 影像接入与研究级 MPR/3D 在线浏览、NIfTI 影像预览与双 Commit 对比 |
| **摘要计算** | Rust C ABI（`src/ffi.rs` + 流式 Merkle 句柄）、C# P/Invoke、Python `ctypes`/`cffi`、Rayon | 线程本地 64 KiB 流式文件指纹、受限 JCS、Manifest 规范化及流式/L0 Merkle 摘要树纯计算 |
| **异步工作流** | Temporal、C# Worker（`mvm-default`）、Python Worker（`mvm-imaging-qc`/`mvm-research-pipeline`） | C# Worker 驱动正式发布、完整性验证、证据包、导出、派生索引和链上回执对账；Python Worker 分队列处理像素文字风险、三维空间质检和单次 SimpleITK 合成影像裁剪 |
| **可信存证** | Hyperledger Besu、QBFT、Solidity、Foundry、C# Signer、Nethereum | 存证智能合约、构造白名单防抢注、机构钱包交易提交、nonce 围栏和链上锚定证明查询 |
| **部署与监控** | Docker Compose（`dev` 最小权限精简栈；`research` 含四节点 QBFT 与可选 Prometheus/Grafana） | 本地开发原型部署、研究实验网络编排与可选可观测性指标采集 |

## 7. 当前进度与预期交付

当前系统以 **D-091（2026-12-26）** 为现行协议基线，D-086—D-090 的已采纳契约和研究决策均保留：
- **核心协议与重放分工**：正式协议为 `Manifest v4 + CaseShard v1 + Merkle v2`，`archive-v3` 的扁平 `Manifest v3 + Merkle v1` 仅作论文对照；版本进入 `COMMITTED` 状态要求完整物化快照，常规 `Release` 仅复核当前快照及直接父绑定，而从根版本到目标版本的完整历史证据重放则由“独立完整性验证”与“实验输入登记”承担。
- **论文主线与扩展**围绕版本与标注的确定性演化、大规模摘要计算成本、可恢复的链上发布展开。独立的[合成裁剪复演](docs/13-research-pipeline-replay.md)单列记录，不计入三项正式研究。参见[设计决策](docs/05-decision-log.md)和[研究计划](docs/04-research-design-and-open-questions.md)。

各交付模块的当前进展如下：

| 交付内容 | 当前状态与核验结果 |
|---|---|
| **需求、总体设计、数据模型、协议与研究方案** | 已完成 `0.27` 版（D-086—D-091）五语协同终局设计、`.NET 10 LTS` 升级、真实 100K 医学影像接入细则、批量/质检隔离门禁、病例分片协议与交叉轴实验矩阵收口 |
| **公开医学影像子集（`datasets/`）** | 已就绪 7 个主子集 + 1 个冒烟子集（136 病例、104,835 个真实 DICOM/NIfTI 文件、6.66 GiB、0 解析错误），其中 `prostatex-subset`（111 例、100,633 个 100% 唯一真实 DICOM、4.59 GiB）直接覆盖 `N_t = 1K / 10K / 100K` 全真实临床规模实验，并与 `~540 KiB` CT 子集形成真实跨 `B` 对照，同时支撑跨数据集零泄露去重验收与 C#/Python 语义一致性黄金样片 |
| **版本操作 Python 参考实现与冻结测试向量** | 37 项版本行为测试、6 项 Manifest v4 测试、10 项 L0 测试、`archive-v1`、`archive-v3`、`archive-v4` 向量及 5 段冻结协议哈希校验通过 |
| **数据库契约（42 表绿地基线）** | `greenfield-baseline.sql`（0 条 `NOT VALID`）、语句级 `COPY` 触发器、`READY`/`PURGED` 门禁、D-090/D-091 约束和最小权限运行角色，均已在隔离的原生 PostgreSQL 16.6 中验证；历史升级链不属于现行开工入口 |
| **OpenAPI 3.1 与服务间契约** | 共定义 59 paths / 69 ops / 117 schemas / 35 error codes；端点、错误码和 D-091 分片接口已通过契约生成与校验脚本，发布工作流上下文兼容 v4/v2 与 v3/v1 |
| **Rust 协议与流式哈希核** | [原生库](crates/hash-engine/README.md)已接入 .NET SafeHandle 和 Python ctypes，保留独立托管运行路径。使用相同向量对照规范字节、分片、包含证明、拒绝结果与取消行为。 |
| **分片复用与缓存** | 提交时复用与原始证据及候选成员一致的病例分片。单对象与整例均可复核路径。[本机缓存](src/MedProvenance.CacheDaemon/README.md)每次先验授权，可选实验室只读缓存，取件通过后才交付字节。 |
| **Solidity 存证合约（`packages/contracts/`）** | 已实现含构造期 `authorizedPublishers` 白名单与 `(0x0400,0x0200)\|(0x0300,0x0100)` 双协议校验的 `AnchorRegistry.sol` 及 15 项 Foundry 测试；宿主机 Foundry v1.11.0 + Solc 0.8.28 全量 `15/15 PASS` |
| **开发环境与预检** | [统一检查脚本](infra/scripts/stage0-check.ps1) 串联契约、各语言工程和 Compose 配置检查。开发栈为应用、Temporal 和 MinIO 设置不同的访问权限 |
| **桌面端、后端与 Web** | [69 项操作](docs/10-development-roadmap.md#9-业务接口分工)已注册。桌面和 Web 在相同快照上联合验收，覆盖成员、分片、发布、实验登记和病例撤回。可复查[运行时接口检查](tests/MedProvenance.Integration.Tests/run_routes.py)与[浏览器测试](apps/web/tests/portal.mjs)。 |
| **Web 设计原型** | [六个视图与评审场景](design-prototypes/web-portal/README.md)已合入。正式门户在 `apps/web/` 实现，[双端验收计划](docs/10-development-roadmap.md#六个视图的验收)逐一说明所需接口与验证动作 |
| **1K、10K、100K 交叉轴研究实验** | [实测与复算索引](docs/reviews/stage3/README.md)覆盖 188 组数据库竞争、150 个摘要批次和 41 个在线历史检查点等，包含原始统计、23 张复算表、7 张图和[答辩记录](docs/reviews/stage3/defense.md)。真实 MR 的逐文件复核和合成快照的四节点 QBFT 发布分开执行。 |

> **当前参考实现边界说明**：现行 Python 参考实现主要用于检验核心协议与单进程版本操作规则，尚未连接真实的 DICOM/NIfTI 文件处理、持久化数据库、HTTP 服务或链上节点。当前已通过测试的确切范围，请以[实施记录](docs/07-version-control-implementation.md)和[核验基线索引](docs/reviews/README.md)为准。

当前工程交付包含 Avalonia 桌面工作台、Next.js 审阅门户、.NET 服务、协议规范、部署与安装脚本及[验收记录](docs/reviews/README.md)。毕业论文、答辩 PPT 和正式演示视频另行安排。

## 8. 当前可以怎样验证

Windows 上先按[运行指南](docs/14-engineering-and-release.md)准备工具链。在仓库根目录运行 `pwsh -NoProfile -File infra/scripts/start-demo.ps1 -Prepare -Chain -CheckOnly` 即可准备依赖并检查服务。之后用 `pwsh -NoProfile -File infra/scripts/start-demo.ps1 -Desktop -Chain` 同时启动桌面、门户和隔离测试链。

完成[环境准备](#81-开工前基线与实施顺序)及[业务测试依赖](tests/MedProvenance.Integration.Tests/README.md)后，可直接在根目录启动一次独立演示。命令会提供两份合成 DICOM 的目录，并启动桌面科研工作台。无需链上发布时可省略 `--chain`。

```powershell
.venv/Scripts/python.exe -I -B -X utf8 infra/scripts/demo.py --desktop --chain
```

同时体验浏览器门户时，在上面的命令末尾添加 `--web`。按[门户说明](apps/web/README.md)准备依赖，打开终端给出的地址，使用内置本机测试身份登录。合成病例只用于联调，不能用于诊断。

点击「连接服务」，创建数据集，选择终端显示的合成目录并导入。在「暂存审阅」写入工作区，选择一份影像暂存并提交。到「版本历史」选择快照，再到「发布存证」和「完整性核验」复核。关闭演示会清理专用数据库、对象存储与临时密钥，只使用演示数据。需要离线复验时，应在关闭前另存证据、原文件、公开信任根及独立固定的摘要。

现阶段可直接运行参考实现的行为测试、L0 算法加速测试及冻结向量校验。环境要求 **Python 3.10+**，仅依赖标准库，请在本 `README.md` 所在的项目根目录下执行：

```powershell
python -I -B -X utf8 docs/reference/test_version_control.py
python -I -B -X utf8 docs/reference/test_manifest_v4.py
python -I -B -X utf8 docs/reference/test_l0_acceleration.py
python -I -B -X utf8 docs/fixtures/archive-v4/verify_vectors.py
python -I -B -X utf8 docs/fixtures/archive-v3/verify_vectors.py
python -I -B -X utf8 docs/fixtures/archive-v1/verify_vectors.py
python -I -B -X utf8 docs/reviews/verify_protocol_sections.py
```

其中，`-I` 启用隔离模式，`-B` 防止产生字节码缓存，`-X utf8` 固定使用 UTF-8 文本编码。以上命令只检查协议和参考实现。准备好依赖后，另按[业务验收说明](tests/MedProvenance.Integration.Tests/README.md)运行完整链路。

### 8.1 开工前基线与实施顺序

完整检查面向 **Windows x64 + PowerShell 7**。请准备 Git、Python 3.12、.NET 10 SDK、Node.js 24 LTS（也支持 22.18 及以上的 22.x 版本）与 npm、Rust 和可用的 C++ 链接器、Foundry、Docker Compose。首次安装依赖和下载 Solc 需要网络。检查不需要真实医学影像或部署密钥。

#### 首次检出

从仓库根目录执行以下命令。已有可用的 `.venv` 时跳过第一行。

```powershell
py -3.12 -m venv .venv
.venv/Scripts/python.exe -X utf8 -m pip install -r docs/contracts/validation/requirements.txt
npm ci --prefix docs/contracts/.native-validation --ignore-scripts
```

合约测试使用固定版本的 `forge-std`，仅在本地缺少依赖时克隆。

```powershell
$ForgeStdPath = 'packages/contracts/lib/forge-std'
if (-not (Test-Path -LiteralPath $ForgeStdPath)) {
    git clone --depth 1 --branch v1.18.0 --single-branch https://github.com/foundry-rs/forge-std.git $ForgeStdPath
}
if (Test-Path -LiteralPath (Join-Path $ForgeStdPath '.git')) {
    $revision = git -C $ForgeStdPath rev-parse HEAD
    if ($LASTEXITCODE -ne 0 -or $revision -ne '429be6ed31a005436cf769b5919680a53d3cefac') {
        throw 'forge-std 与锁定的 v1.18.0 提交不一致'
    }
} else {
    Write-Host '本地为非 Git 副本，请核对它与 forge-std v1.18.0 发布源码是否一致。'
}
```

Solc 版本由 [foundry.toml](packages/contracts/foundry.toml) 固定为 `0.8.28`。如默认端口已被其他服务占用，可先在当前 PowerShell 会话设置下列覆盖值。容器内部端口保持不变，宿主应用连接地址也需对应调整。

```powershell
$env:MVM_POSTGRES_HOST_PORT = '15432'
$env:MVM_MINIO_API_HOST_PORT = '19000'
$env:MVM_MINIO_CONSOLE_HOST_PORT = '19001'
$env:MVM_PROMETHEUS_HOST_PORT = '19090'
```

#### 运行验收

执行以下命令，检查任一环节失败时进程返回非零退出码。

```powershell
pwsh -NoProfile -File infra/scripts/stage0-check.ps1 -Strict -Full -NativePostgres
```

[脚本](infra/scripts/stage0-check.ps1) 会检查工具链与 Compose 配置，运行协议、数据库和各语言测试，并通过 `npm ci` 重装 Web 依赖、生成 API 类型、检查 TypeScript 和 ESLint。`-NativePostgres` 只使用专用临时数据库，结束后停止该实例。重跑报告保存在 `docs/contracts/.native-validation/reports/`，不会覆盖已提交的历史记录。

脚本不会拉起整套业务服务。API 可通过 `/healthz` 与 `/api/v1/system/protocol` 核对进程与协议版本。`/readyz` 实际探测数据库和对象存储，未就绪时返回 `503 DEPENDENCY_UNAVAILABLE`。

独立准备对象存储时，可运行 `docker compose -f infra/docker/docker-compose.dev.yml build minio`。首次构建会按 [Dockerfile](infra/docker/minio/Dockerfile) 中固定的提交下载 MinIO 与 mc 官方源码和依赖。部署 Besu 需要另外按[链配置说明](infra/docker/besu/README.md)生成本地密钥和创世配置。

与上述校验基线配套的演进决策、冻结哈希清单与原生验收索引见[研究决策记录](docs/05-decision-log.md)与[核验基线索引](docs/reviews/README.md)：
- **成本模型与 L0 加速约定**：首次为某版本登记实验输入时，若其完整证据包尚未构建完成，系统将阻塞该次登记与实验启动；这一等待成本在实验方案中按 **E4** 单独计量（D-066—D-070）。
- **登记证据引用与拟合可识别性补充**：关于登记验证记录引用、Release 局部复核日志归属及成本模型拟合可识别性的补充约定，详见 D-071—D-073（该补充不改变已有的算法测量结论）。
- **验证终态字段与数据库保护细化**：关于验证记录中 `actual` 实测字段的写入规则及终态数据库级防篡改保护的进一步细化，详见 D-074—D-075。

## 9. 文档导航与目录约定

您可以根据具体阅读目的，按以下索引快速查阅项目文档：

| 阅读目的 | 文档入口 |
|---|---|
| 确认首轮任务、各阶段依赖与 69 项业务接口分工 | [分阶段开发与验收方案](docs/10-development-roadmap.md) · [总体设计 §12](docs/02-system-overall-design.md#12-分阶段交付) |
| 查看全套文档的版本状态与总索引 | [文档索引](docs/README.md) |
| 了解系统功能范围、角色职责和验收条件 | [系统需求规格说明书](docs/01-system-requirements-specification.md) |
| 了解模块架构职责、API 接口与异步工作流 | [系统总体设计说明书](docs/02-system-overall-design.md) |
| 查询数据库字段、版本控制对象与摘要编码规则 | [数据模型与版本规范](docs/03-data-model-and-version-specification.md) |
| 核对医学影像的原始出处、下载渠道与 10 GB 子集预算 | [数据集来源与本地清单](datasets/README.md#数据集来源) |
| 了解论文核心问题、对比实验设计与研究边界 | [研究设计与待讨论问题](docs/04-research-design-and-open-questions.md) |
| 查看已确定的架构演进与设计取舍 | [研究决策记录](docs/05-decision-log.md) |
| 查询 Merkle Tree 的具体构造与计算规则 | [Merkle Tree 技术规范](docs/06-merkle-tree-specification.md) |
| 查看参考实现已落地改动及后续工程接入事项 | [版本控制实施记录](docs/07-version-control-implementation.md) |
| 查看五语协同、双端边界、迁移阶段和答辩演示场景 | [目标架构与转型迁移方案](docs/09-target-architecture-and-transition-plan.md) |
| 阅读可运行的参考代码与标准测试数据 | [参考实现](docs/reference/version_control.py)、[测试向量索引](docs/fixtures/README.md) |

**仓库目录架构与维护约定**：
- **分层目录职责**：`apps/` 承载端侧应用（`web/` 与 `desktop/`）；`src/` 与 `tests/` 承载 `.NET 10` 业务主干、Worker、Signer、CacheDaemon 及自动化测试；`services/` 仅保留非 `.NET` 业务服务（`imaging-worker/`）；`crates/hash-engine/` 为 Rust 原生算力核；`packages/` 承载独立语言包与智能合约（`contracts/`、`protocol/`）；`infra/` 统一承载 Docker 编排、`oidc-mock/` 与预检脚本；`docs/` 保存规范、唯一契约真源、冻结向量、参考实现与基线报告；`datasets/` 存放本地已忽略临床影像子集；根目录 `.venv/` 为全仓统一 Python 3.12 开发环境（完整分层见 [总体设计 §11](docs/02-system-overall-design.md#11-工程目录和部署建议)）。
- **测试向量与临时文件规范**：`docs/fixtures/archive-v4` 为现行正式基线，`archive-v3`、`archive-v1` 与 `l0-v1` 作为扁平基线对照及跨语言原子向量原样保留。日常验证产生的临时依赖、图表渲染、浏览器调试和一次性脚本均放入系统临时目录；新生成的候选测试向量须先写入独立目录，经人工审查确认后再纳入正式版本。

## 10. 许可证

除另有说明外，MedProvenance 的原创代码和随附技术文档采用 [Apache License 2.0](LICENSE)（SPDX 标识 `Apache-2.0`）。

医学影像、标注及上游元数据沿用各自的许可和使用条件，详见[数据集来源与使用约束](datasets/README.md#数据集来源)。第三方组件及容器镜像按各自的许可证使用和分发。
