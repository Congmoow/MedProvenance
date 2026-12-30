# MedProvenance 分阶段开发与验收方案

本方案制定于 2026-12-28，起点是 [Web 原型](../design-prototypes/web-portal/README.md)合入后的 `main`（`95d5f73`）。阶段编号沿用[总体设计 §12](./02-system-overall-design.md#12-分阶段交付)与[迁移方案 §7](./09-target-architecture-and-transition-plan.md#7-分阶段迁移路线)。下文按交付依赖安排开发，实际进度以[验收记录](./reviews/README.md)为准。

**先做 A0 和 A1。** 第一次演示只需两个账号。数据管理员登录并创建数据集，重启 API 后仍能查到唯一的 `main`。另一位未获授权的系统管理员看不到该数据集。同期补齐工作流的版本兼容测试，为后续发布做准备。

[首轮开发](#2-首轮开发) · [桌面端](#3-stage-1a-从导入走到独立核验) · [Web 六个视图](#六个视图的验收) · [数据与回归](#8-数据与回归安排) · [接口分工](#9-业务接口分工)

## 1. 交付顺序

| 阶段 | 可以演示什么 | 进入下一阶段前要留下的证据 |
|---|---|---|
| 0 · 开工基线 | 运行协议、契约和工程骨架检查，独立浏览六个原型视图 | [已有核验记录](./reviews/README.md)和[原型评审](../design-prototypes/web-portal/design-qa.md)分别保留 |
| 1A · 桌面端首次完整演示 | 从两份影像出发，部分提交、发布、离线核验、检出改动、恢复历史版本 | 同一 Commit 的数据库记录、单节点链回执、离线核验报告和故障恢复记录 |
| 1B · 双端协作 | 桌面端交给 Web 审阅，追到实验输入和撤回影响 | 现有 69 项操作逐项验证，六视图使用真实服务，权限、质检和故障反例通过 |
| 2 · 校验加速和缓存 | 对同一快照切换托管与原生计算，独立抽检一个病例 | 三种实现逐项一致，篡改检出、缓存回源和撤权记录齐全 |
| 3 · 研究与交付 | 用可复跑实验回答版本成本、摘要效率和发布恢复三个问题 | 原始测量、重现步骤、论文图表、部署说明和答辩演示可分别复核 |
| 4 · 可选扩展 | 从一个固定输入独立重跑一次影像加工 | 新环境能取回材料、核对输入和输出。首版交付不依赖此项 |
| [5 · 系统完善与最终交付](#10-stage-5-系统完善与最终交付) | 定位异常、复核影像、优化提交与审阅、准备工程交付 | 专项回归、可安装版本、PR 检查和合入版本可独立核对 |

开发期间始终按 [D-091](./05-decision-log.md) 写入 **Manifest v4 + CaseShard v1 + Merkle v2**。保留 v3/v1 扁平对照及旧向量。新协议、多父合并、前置双人审批均需单独决策。业务状态以 ASP.NET Core 和 PostgreSQL 为准，端侧及 Worker 共用同一套契约。

## 2. 首轮开发

### A0 · 补齐工作流的版本兼容

起点版本的 [FrozenCommitContext](./contracts/workflow_types.py) 只接受默认的 `3.0/1.0`。显式传入 `4.0/2.0` 时，`to_json` 报 `ValueError('protocol')`。A0 已修复此问题，并将下列回归条件纳入[契约检查](./contracts/validate_contracts.py)。

1. 先在契约测试中复现。用同一份合法上下文只变更版本对，在 `LOADED` 和 `FINALIZED` 两端做 JSON 往返。`4.0/2.0` 和 `3.0/1.0` 均应通过，两种混配和未知版本均应拒绝。
2. 新请求从冻结 Commit 显式取得版本对，保留历史载荷的读取语义。同步[配置表](./contracts/configuration-contract.md)和[工作流活动表](./contracts/workflow-contract.md)的版本选择规则。不得通过重写历史向量或把所有输入强制改成 v4 来消除差异。
3. 复跑契约、v4 与 v3 向量及[五段协议哈希](./reviews/verify_protocol_sections.py)。后续 C# Worker 和独立核验器复用相同通过与拒绝用例。

### A1 · 首个可运行的业务流程

按下表顺序交付。每一步同时补测试，建议先写出失败用例再实现。

| 顺序 | 实施位置与交付 | 验收动作 |
|---|---|---|
| A1.1 数据库与存储 | 在 [Infrastructure](../src/MedProvenance.Infrastructure/) 实现连接和存储端口。建库账号在空库应用[唯一 DDL](./contracts/greenfield-baseline.sql)，API 用继承 `mvm_runtime` 的受限账号。用真实探测替换 [API](../src/MedProvenance.Api/Program.cs) 的固定拒绝逻辑 | 核对业务表可读、正式桶版本控制和受限读写。停掉任一必需依赖，`/healthz` 仍可用、`/readyz` 返回 `503 DEPENDENCY_UNAVAILABLE`，恢复后重新就绪。无连接串和凭据泄露 |
| A1.2 身份与授权 | 用 [开发身份服务](../infra/oidc-mock/README.md) 走授权码与 PKCE，按签发方和主体映射本地有效用户。公开认证配置，保护当前用户接口。业务动作同时检查平台角色和数据集成员资格 | 合法登录可读本人资料。无凭证、过期、错误受众、已停用账号均不能读取受保护数据。按[权限矩阵](./01-system-requirements-specification.md#45-权限矩阵)验证未授权的系统管理员 |
| A1.3 创建与读取 | [Application](../src/MedProvenance.Application/) 编排一次事务，写入数据集、OWNER、唯一空头 `main`、审计与幂等记录。提供列表、详情和 Ref 查询 | 同键同请求只创建一次，同键不同载荷返回 `409 IDEMPOTENCY_KEY_REUSED`。中途失败无残留。重启后能读回同一 ID，另一账号的列表、详情和 Ref 查询都不能泄露该库 |

在[集成测试](../tests/MedProvenance.Integration.Tests/)中补上真实 HTTP 服务与隔离 PostgreSQL 的联合测试，保留请求 ID、脱敏响应、事务行数和依赖断开前后的状态。已有的健康检查、协议元数据和静态类型生成均不计入六项业务操作。

## 3. Stage 1A 从导入走到独立核验

A2 可以和 A1 并行。A3 依赖 A1，A4、A5 复用 A2 的规范字节和 A3 的对象。A5 完成后，分支恢复与单节点发布可并行联调。A8 使用 A7 的真实发布结果做外部比对，最终串起全部步骤。

| 工作包 | 实施内容 | 通过条件 |
|---|---|---|
| A2 · 纯 C# 协议 | 在 [Protocol](../src/MedProvenance.Protocol/) 补齐受限 JCS、ObjectState、Changeset、分片清单、双层根、子集及发布承诺。以[冻结向量](./fixtures/README.md)为准 | [协议测试](../tests/MedProvenance.Protocol.Tests/)逐项对照规范字节与摘要。覆盖空树、奇数叶、非法输入、恢复和标注绑定。数据库往返后重新规范化，禁止直接哈希 JSONB 文本 |
| A3 · 桌面扫描与导入 | [Avalonia](../apps/desktop/MedProvenance.Desktop/) 扫描长路径，排除临时文件并拒绝空文件。按 1000 项分批预检、注册，缺失文件流式上传。服务端读回、计算 SHA-256、解析 DICOM/NIfTI 头、脱敏检查并绑定本库 | 单文件上限至少 512 MiB，测试 1001 项拆批和中断重试。LIDC 两库 77 份重合文件在第二库首次预检全部未命中，独立上传校验后可物理去重。同库重试可复用。按[影像契约](./contracts/imaging-ingest-contract.md)验收五类 DICOM 与 NIfTI 预览 |
| A4 · 工作区与暂存 | 上传与工作区变更分开。支持单项及批量编辑、按修订暂存、取消、预览和来源记录 | 暂存 A 后再改 A，同时保留未暂存的 B。预览只含暂存时的 A。过期修订、跨库引用、隔离文件、失效标注均能被识别并保留编辑 |
| A5 · 冻结与查询 | 接入 C# Temporal Worker 的最小任务路径。任务先持久化，以稳定 ID 派发。准备候选、完整物化、Npgsql `COPY`，最后对目标 Ref 的头和锁版本做条件更新 | 两工作区竞争同一头只成功一次，失败方得到 `409 REF_MOVED`，无半成品且编辑仍在。重试不重复提交。查询 V1、V2 的对象、差异与 Changeset 能重建快照 |
| A6 · 分支与恢复 | 从明确基点建 WORK，按各自目标 Ref 提交、刷新或恢复。归档保留历史 | 不同 Ref 可独立推进。V3 以 V2 为父恢复 V1，文件和根等于 V1，清单摘要不同。恢复目标过期须重新建恢复工作区，另一分支头不动 |
| A7 · 单节点发布 | A0 通过后接入 [Outbox 与后台任务](./contracts/background-jobs-contract.md)、[独立签名器](./contracts/signing-service-contract.md)和[开发链](../infra/docker/besu/README.md)。逐文件读回，复核本次 Changeset、直接父绑定和冻结摘要。仅发布 Worker 持 mTLS 调用权 | 信任根未固定、文件变化或未决高危质检均阻断发布。成功后请求为 `CONFIRMED`，记录为 `RELEASED`，Commit 仍是 `COMMITTED`。超时查原交易，重启可恢复，链上只有一条对应事件 |
| A8 · 独立核验 | 生成按摘要固定的[证据包](./03-data-model-and-version-specification.md#101-不可变版本证据包-v1)，包含祖先清单、Changeset 和去重分片。桌面端预取带外固定的信任根、可信链上承诺，另备目标文件 | 断开业务库和网络后仍可重放。只改文件 1 字节时 `FULL` 报 `FILE_MISMATCH`，证据未变时 `EVIDENCE_REPLAY` 仍可通过。仅缺祖先时报告 `INCOMPLETE`。复原后新核验通过，旧报告保留 |

**中途演示**安排在 A5。用两份合成影像创建 V1，保留未选中的修改，再提交 V2。此时断开链节点仍须能提交和查看差异。发现提交与链服务耦合时，先修复再接发布。

**1A 验收演示**使用[十步端到端驱动](./contracts/validation/e2e_acceptance.py)。先在专用环境实现[故障适配器](./contracts/validation/README.md)，保存两份合成 DICOM 的导入、部分暂存、V1、发布、篡改与复原、V2、双分支恢复、RPC 超时、Worker 重启和重复发布的实测结果。再用桌面端回放同一流程，记录离线结果。仅运行 `--describe` 会得到 `NOT_RUN`。深度质检接入前，发布演示限已核准的测试样本，未决高危项不得自动放行。

## 4. Stage 1B 双端协作与真实数据

原型只供对照布局、交互和异常状态。正式网页在 [apps/web](../apps/web/) 中实现，使用 [OpenAPI](./contracts/openapi.yaml) 生成类型。A1 可先验证登录，A5 后可并行制作只读总览。联调时由服务端提供身份、业务结果和权限，移除原型角色切换、场景开关、固定统计和模拟回执。

| 工作包 | 交付与依赖 | 必测场景 |
|---|---|---|
| B1 · 成员与协作 | 在 A1、A4 上补齐成员变更、数据集归档、工作区管理、审计与浏览器登录 | 撤权后重新请求、翻页、轮询或下载均重新鉴权。所有者不可被普通授权覆盖，归档后保留历史可查 |
| B2 · 可靠任务和运维 | 在 A5—A8 上补齐导出、派生索引、定稿与对账、永久放弃和依赖探测。各任务可从持久记录恢复 | 删除测试索引后重建结果相同。链已确认而库未更新能补账。`RECONCILE_FAILED` 仅对账。放弃必须有签名围栏和不可再执行证据，`ABANDONED` 后同 Commit 不可重发 |
| B3 · 深度质检与影像 | A3、A5 后接入 [Python Worker](../services/imaging-worker/)、Orthanc 投影、受权 DICOMweb 代理、OHIF 和 NiiVue | 验证同步 `201` 与异步质检分离。高危结果隔离后阻断新的工作区引用、提交、发布和实验登记，历史保留。相同对象在两个 Commit 中按各自摘要取图，过期地址不可复用 |
| B4 · 语义审阅和证明 | 补齐按来源层暂存、异常汇总、划分检查、分片分页、临床视图及纯 C# 两级证明 | 跨划分同病例或相同文件 SHA-256 触发阻断。区分审核警告与硬阻断。证明和稀疏视图固定到同一 Commit 与清单摘要，翻页期间 Ref 变化不影响结果 |
| B5 · 实验登记 | 在 A8、B3、B4 上冻结输入、记录运行参数、结果和产物 | 证据未就绪返回 `202`，无输入占位。原键原载荷重试，本次完整重放通过后原子写入 `201`。旧验证 ID 不可替代，分支前移后实验仍定位原对象及子集摘要 |
| B6 · 病例撤回 | 用 B2 的索引与 B5 的实验反查受影响的 Commit、Ref、发布、运行和产物，创建清理工作区 | 用已知关联清单核对漏报与误报。目标头过期时拒绝。提交产生干净新版本，保留旧锚点和审计。物理清理另走授权、引用和保活检查 |

### 六个视图的验收

| 原型视图 | 正式端数据来源 | 联调时现场验证 |
|---|---|---|
| 数据集总览 | A1、A5、A6、B4 | 切换 main 与 WORK，核对父版本、恢复来源、分片和根摘要。刷新后保持选中的固定快照 |
| 暂存审阅 | A4、B3、B4 | 按来源与层筛选只改变可见项和明确选择。全库汇总不漂移，已隔离对象不能提交 |
| 影像对比 | A5、B3 | 两个版本并排，切换掩码和窗宽窗位。CT/MR 与二维 RGB 截图区分显示，空间配对存疑时明确提示 |
| 发布存证 | A7、B2 | 有发布权限者直接发起，审核人员复核结果。断线后回到原请求，交易哈希为空时不构造回执 |
| 完整性核验 | A8、B2、B4 | 同时展示核验范围、信任依据、证据可获取性和差异对象。抽检通过不能代替全量通过 |
| 合规与实验 | B5、B6 | 从撤回病例追到受影响的实验，返回登记时的固定快照，并核对清理后的新版本 |

**原计划的两处接口缺口已补齐。** [契约生成源](./contracts/build_openapi.py)在提交详情中提供 `creator_display_name`，核验记录提供授权的 `report_download_url` 和有效期。[浏览器差异验收](../apps/web/tests/report.mjs)还核对了对象定位、预期与实测摘要、历史告警和撤权。

每个视图覆盖加载、空结果、失权、失败恢复和正常路径。按[原型评审记录](../design-prototypes/web-portal/design-qa.md)回归四角色、深浅色、三档字号、窄屏和桌面屏。用同一组 `dataset_id / ref_id / commit_id / manifest_digest` 联查桌面与 Web，切换用户或数据集时清除上一上下文的可见数据。

## 5. Stage 2 校验加速和缓存

1B 先交付能工作的证明接口。Stage 2 使用同一份输入测试原生加速和断网抽检，保留纯 C# 对照。测量前先验证结果，任何摘要差异都应停止该组性能比较。

| 工作包 | 交付 | 验收方法 |
|---|---|---|
| C1 · 接入 Rust | [HashInterop](../src/MedProvenance.HashInterop/) 使用 P/Invoke 与 SafeHandle，Python 通过 C ABI 接入[哈希核](../crates/hash-engine/)。保留纯托管运行路径 | Python、C#、Rust 对共同向量的字节、摘要、根和拒绝结果一致。测试取消、句柄释放、缺少原生库和 Windows 长路径 |
| C2 · 分片与抽检 | 未变病例复用原始分片。单对象校验下层及上层路径，整病例由原始分片重算后核对上层路径 | 对照已固定的链上根。改变条目、分片或兄弟哈希必须检出。分别计量证明、分片和文件字节。示例 544 B 与 224 B 只计特定树路径的兄弟哈希 |
| C3 · 缓存 | [CacheDaemon](../src/MedProvenance.CacheDaemon/) 依次查询本机、实验室只读缓存与中心存储。每次先验授权，命中后核对文件 SHA-256 | 损坏时告警并回源，源不可用时拒绝交付损坏字节。撤权后即使已缓存也不能继续通过平台取件 |

## 6. Stage 3 实验、论文和答辩

本节记录预设目标。复跑步骤见[部署与复演手册](./11-research-deployment-and-reproduction.md)，各组实测与未通过的尝试见[实验索引](./reviews/stage3/README.md)，结论与局限见[研究结果与讨论](./12-research-results-and-discussion.md)。

先让 [Python SDK](../packages/sdk-python/README.md) 从本地文件校验扩展到固定子集的授权按需读取，接入 C3。文件系统挂载作为可选入口。用 OpenTelemetry 分开记录数据库、文件、队列、签名和链上耗时。按[研究设计](./04-research-design-and-open-questions.md#10-实验设计)固定负载与采样方法，再运行正式实验。

| 研究问题 | 实验与对照 | 交付指标 |
|---|---|---|
| 版本管理节省了什么 | E1、E1a—E1e 对比全量复制与内容复用、全量与增量索引、同 Ref 与分散竞争、扁平与分片、L0 和稀疏缓存 | 索引与摘要一致率、写入量、WAL、锁等待、冲突率、有效吞吐、读取字节和峰值内存 |
| 版本能否恢复 | E2 覆盖新增、删除、移动、修改、移动并修改、纯元数据变化和标注失效 | 已知变更清单与实际 Diff、重放和恢复结果逐项比对，单列误报、漏报 |
| 摘要瓶颈在哪里 | E3 同机同输入比较 Python、C#、Rust。按算法隔离冷读，另测热读，记录 SHA-NI 状态。BLAKE3 仅参与实验 | I/O、CPU、总耗时、文件数和字节吞吐、p50 与 p95 |
| 发布能否恢复并独立复核 | E4、E4b 在[四节点 QBFT](../infra/docker/besu/README.md)测试故障恢复、证据缺失、篡改、抽检和撤回影响反查 | 发布与历史重放分别计时，统计重复事件、恢复时间、证据可获取性、首次实验登记等待、定位准确率 |

以当前成员数 `N_t = 1K / 10K / 100K` 分组。先用 1K 验证采集与复跑，再扩展规模。用于拟合的每个规模点至少重复 5 次，按研究设计控制变化比例、历史深度和总字节。100K 深历史压力点单列预算。同机四节点的结果仅描述该部署下的行为。

交付时从干净检出复演[答辩场景](./09-target-architecture-and-transition-plan.md#8-答辩演示验收场景)，将部署手册、实验脚本、脱敏原始记录、失败与重试、图表及论文结论逐一关联。演示截图和正式实验样本分开保留。

## 7. Stage 4 可选科研扩展

已选择固定种子的 SimpleITK 三维裁剪。输入从两个合成对象中冻结一个，输出在独立 WORK 分支登记。独立检出从归档复演后，文件摘要、全部体素和空间位置一致。参见[命令、验收与限制](./13-research-pipeline-replay.md)。下面保留原计划。

Stage 3 通过后，再评估一条 `mvm-research-pipeline` 的确定性 MONAI 或 SimpleITK 加工。固定输入子集、代码、参数、随机种子和环境，在干净环境取回材料、重跑并比对输出摘要。若研究重点改为抽样巡检，单独设计实际读回文件的实验，记录损坏模型、检出概率、读取量和耗时。

## 8. 数据与回归安排

| 使用时机 | 输入 | 核心检查 |
|---|---|---|
| 每次改动 | [合成影像与冻结向量](./contracts/validation/README.md) | 公开 CI 不依赖本机医学文件、个人凭据或已部署链。协议、HTTP、权限和提交行为分开记录 |
| A3、A4 | LIDC-IDRI 冒烟与主子集、LUNG-PET-CT-DX | 跨库预检隔离、物理复用、长路径、RGB 截图。含全库标注的 ZIP 不直接展开写入当前病例 |
| B3、B4 | ReMIND、HCC-TACE-Seg、CT-ORG、BraTS、PROSTATEx、LIDC-IDRI | 覆盖缺少直接引用的 SEG、多帧 US、HCC_001 配对异常、LAS/RAS、强度缩放、sform/qform 优先级、科学计数法与标注绑定。C# 与 Python 在约定样本上的语义摘要逐字节一致 |
| C2、C3 与 Stage 3 | PROSTATEx 规模子集与 CT 对照 | 固定抽样清单并记录实际病例、对象、唯一文件、字节和冷热状态。冒烟副本不重复计入规模 |

本地原始子集按[数据集清单](../datasets/README.md#子集容量与选取依据)控制在 **10 GB** 内。数据库、对象存储和缓存另计。真实样片只在具备访问条件的环境回归，保留来源、许可和脱敏结果。缺真实输入时将对应检查记为未运行，不用合成数据替代该项结论。

**每个工作包的完成依据**为可重复的成功路径、至少一个相关失败路径，以及涉及持久化或异步任务时的重试和恢复记录。每次保存代码版本、输入标识、环境、命令、期望与实测、未通过项。故障注入只作用于专用测试资源。阶段验收前复跑[开工基线](../README.md#81-开工前基线与实施顺序)和新增业务测试，分别记录结果。进度受限时优先保留 1A 的可运行演示，推迟可选挂载和 Stage 4，明确标记其余未验收项。

## 9. 业务接口分工

以下按 [OpenAPI 的 operationId](./contracts/openapi.yaml) 归入首次交付的工作包，每项只列一次。**1A 计划覆盖 43 项，1B 追加 26 项，共 69 项。** A0、A2 提供内部契约与算法。每项验收时核对真实路由、响应结构、权限、错误码及适用的幂等、分页或异步终态。契约增删时同步更新表格与总数。

| 工作包 | 数量 | operationId |
|---|---:|---|
| A1 | 6 | `getAuthConfiguration`、`getCurrentUser`、`createDataset`、`listDatasets`、`getDataset`、`listRefs` |
| A3 | 6 | `createSubject`、`listSubjects`、`preflightDatasetFiles`、`uploadObject`、`uploadFile`、`batchRegisterObjects` |
| A4 | 10 | `createWorkspace`、`getWorkspace`、`listWorkspaceChanges`、`recordChange`、`recordChangesBatch`、`getStagingIndex`、`stageChanges`、`unstageObject`、`unstageChangesBatch`、`previewStaging` |
| A5 | 7 | `createCommit`、`getCommitRequest`、`getCommit`、`getCommitChangeset`、`listCommitObjects`、`diffCommit`、`listHistory` |
| A6 | 5 | `createBranch`、`listBranches`、`archiveBranch`、`refreshWorkspace`、`restoreCommit` |
| A7 | 4 | `releaseCommit`、`getRelease`、`getReleaseRequest`、`getChainTransaction` |
| A8 | 5 | `resolveEvidence`、`getEvidence`、`getEvidenceJob`、`verifyCommit`、`getVerification` |
| B1 | 7 | `updateDataset`、`listMembers`、`grantMember`、`revokeMember`、`listAudit`、`listWorkspaces`、`closeWorkspace` |
| B2 | 5 | `listCommitVerifications`、`abandonRelease`、`createExport`、`getExport`、`listIndexes` |
| B3 | 1 | `resolveViewer` |
| B4 | 4 | `listCommitCaseShards`、`getMerkleInclusionProof`、`resolveClinicalView`、`validateDatasetSplit` |
| B5 | 7 | `listExperiments`、`createExperiment`、`getExperiment`、`registerExperimentInput`、`createExperimentRun`、`recordRunResult`、`registerArtifact` |
| B6 | 2 | `getSubjectBlastRadius`、`createRedactionWorkspace` |

## 10. Stage 5 系统完善与最终交付

[验收记录](./reviews/stage5/README.md)和[运行指南](./14-engineering-and-release.md)分别列出实测与复核步骤。本阶段从 `654bdd5` 出发。保留 Stage 3 的方案和实测记录，按受影响路径补测，新增结果单独记录。阶段交付以复核证据为准。

| 顺序 | 工作 | 验收依据 |
|---|---|---|
| P0.1 | 排查发布后核验不完整与实验登记异常 | 对照原始中断、已修正的空响应和隔离故障，能区分依赖不可用、证据缺失和字节不符。诊断不暴露请求内容、凭据或文件路径。缺少原始证据时保留未知原因 |
| P0.2 | 核验页定位异常对象 | 真实接口返回差异报告，浏览器显示对象、差异类型与两项摘要，恢复后重新核验，旧报告与历史告警仍可查，撤权后访问被拒绝 |
| P1.1 | 大工作区与并发提交 | 用同一组本机 MR 补测暂存、预览及翻页。固定并发负载对照重试与完成情况，保留过期编辑，禁止跨用户覆盖或弱化 Ref 条件更新 |
| P1.2 | 影像配对与深度质检 | 依据来源、位置和几何证据复核 SEG 候选。逐项检查固定 MR 选集，记录实际读取、通过、待复核、隔离及中断，不能把未检查或有歧义的对象计作通过 |
| 工程 | 界面、依赖和持续集成 | 以 [Web 原型](../design-prototypes/web-portal/)为准，对照六视图、窄屏、主题、字号和角色。迁移 ESLint，建立仅用合成数据和公开向量的自动检查 |
| 交付 | 桌面分发和隔离部署 | 从干净环境制作可检验的 MSI 和便携包，核实文件、离线启动和服务就绪。发布范围不含临床原件和凭据 |
| 发布 | 开发分支、PR、主分支与版本标签 | 通过开工基线及本阶段专项验收后统一推送。核对 PR 上实际提交与 CI 结果，全部通过后合并，并在合入提交创建 `v1.0.0` |

本轮交付范围为工程和发布。毕业论文、答辩 PPT 和正式演示视频另行安排。可选文件系统挂载、正式训练平台、跨机构容灾和临床生产部署单列后续工作。实验室环境不能代替真实机构认证。
