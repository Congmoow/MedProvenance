# 核验与基线索引

本目录保存当前有效的协议分段哈希基线与纯净绿地原生数据库验收记录（历史过程评审与四段旧迁移验收已随绿地收口清理，核心决策摘要见 [研究决策记录](../05-decision-log.md)）。

## 现行校验脚本与基线记录

- [冻结协议分段校验脚本](./verify_protocol_sections.py)：只读校验 `03` 协议分段与 D-091 哈希基线（同时核对未变更的 `§11.1` / `§12.1` 逐字节一致）。
- [2026-12-26 D-091 协议分段哈希基线](./2026-12-26-d091-protocol-hashes.json)：记录经用户批准升级为病例分片双层 `Manifest v4` + `CaseShard v1` + `Merkle v2` 后的五段协议哈希基准。
- [2026-12-26 纯净绿地原生 PostgreSQL 验收](./2026-12-26-greenfield-native-pg.json)：在隔离原生 PostgreSQL 16.6 中一次性执行 42 表 `greenfield-baseline.sql`（含 D-089/D-090/D-091 约束、23 项拒绝用例、G4 与 Ref 真实双会话锁竞争及 `signer-sqlite-schema.sql` SQLite WAL 校验）的复跑基线。

## 2026-12-28 开工复核

[运行完整检查](../../README.md#81-开工前基线与实施顺序)时使用隔离目录和合成输入。以下结果覆盖 D-091 契约及现有工程骨架。

| 范围 | 本次复核结果 |
|---|---|
| 协议与契约 | 5 段冻结协议、v1/v3/v4 向量通过。OpenAPI 生成结果一致，59 条路径、69 项操作、117 个类型、35 个错误码 |
| 跨语言与恢复 | Python、JavaScript、Rust 共 172 项比对，含 v4 清单与承诺摘要。7 项属性测试、3 项恢复请求测试通过。Merkle v2 证明由专用向量和 Rust 测试覆盖 |
| 存储 | 隔离 PostgreSQL 16.6 建立 42 张表，23 项拒绝检查、G4 与 Ref 双会话锁测试通过。Signer SQLite WAL 验证通过，临时数据库已停止 |
| 工程 | .NET Release 构建通过，8 项 .NET 测试、10 项 Python 包测试、12 项 Rust 测试、15 项 Foundry 测试通过。Web 类型生成、类型检查及 ESLint 通过 |

另用独立临时容器核对了 PostgreSQL 应用与 Temporal 角色隔离、MinIO 重复初始化及读写删除权限、Orthanc 健康探针和匿名访问拒绝。完整业务 API、真实医学影像导入、Temporal 故障恢复和四节点 Besu 发布仍需在后续阶段验收。

## 2026-12-28 Stage 1A

使用 Windows x64、.NET 10、Python 3.12、PostgreSQL 16.6、MinIO、Temporal 1.25.2 和单验证者 Besu 24.12.2 验收。复跑入口见[业务检查说明](../../tests/MedProvenance.Integration.Tests/README.md)。[服务端测试](../../tests/MedProvenance.Integration.Tests/)使用隔离容器，桌面测试使用 Avalonia 无窗口渲染。每次重新生成部署身份、测试钱包和 TLS 证书，不保留原始医学数据或测试凭据。

| 范围 | 观察结果 |
|---|---|
| A0、A1 | 两种协议组合可往返，混配被拒绝。六个并发重试只创建一个数据集。审计失败时版本引用、成员和幂等结果共同回滚。未授权运维账号无法读取数据。数据库、存储及桶版本控制异常时拒绝就绪 |
| A2 | C# 对照冻结向量，10 份 ObjectState 经真实 PostgreSQL JSONB 读回后规范字节与摘要相同 |
| A3 | 两个 LIDC 数据集首次预检均未命中，154 条数据集绑定复用 77 份物理文件。512 MiB 合成文件上传与存储读回相符。76 份本地样片的 C# 和 Python 语义摘要一致。快检覆盖灰阶、RGB、SEG、SR、US 与 NIfTI |
| A4—A6 | 桌面 1,001 份输入按 1,000 加 1 分片。部分提交保留剩余编辑，Ref 竞争只推进一个候选。main 与 WORK 可独立提交和恢复，恢复后根摘要与历史来源一致，清单摘要不同 |
| A7 | 实际部署 AnchorRegistry，验证签名器证书访问限制、受理幂等、交易及合约字段。中断签名器和 Worker 后重试同一发布，每个版本各产生一个事件 |
| A8 | [十步驱动](../contracts/validation/e2e_acceptance.py)通过。停止业务库、对象存储、API、Worker、签名器和链节点后，桌面全量核验通过。修改文件后 FULL 报 FILE_MISMATCH，EVIDENCE_REPLAY 仍通过。缺少祖先清单时为 INCOMPLETE |

以上 43 项业务操作按[开发方案](../10-development-roadmap.md#9-业务接口分工)归类。单节点结果仅用于开发联调。链上发布演示使用合成影像，真实文件的同步头检查不代表像素与几何质检已完成。离线核验以独立固定的信任根和先前核实的锚定材料为前提。

## 2026-12-28 Stage 1B

[联合回归入口](../../infra/scripts/stage1b-check.ps1)使用独立 Compose 项目、受限应用账号、临时测试身份与测试链。运行命令及依赖见[跨端验收说明](../../tests/MedProvenance.Integration.Tests/README.md)。以下为本机观察，公开复跑可省略 `-LocalSamples`。

本轮从根目录执行 `pwsh -NoProfile -File infra/scripts/stage0-check.ps1 -Strict -Full -NativePostgres`、`pwsh -NoProfile -File infra/scripts/stage1b-check.ps1 -LocalSamples` 和 `pwsh -NoProfile -File infra/scripts/stage1a-check.ps1 -LocalSamples -LargeUpload`。基线 23 组无失败，.NET 31 项通过，1A 十步恢复、512 MiB 上传和 76 份本地样本跨语言检查通过。补账、短链过期、质检后隔离和同一实验多版本定位另外单独复跑。

| 范围 | 观察与复核入口 |
|---|---|
| 服务契约 | [运行时检查](../../tests/MedProvenance.Integration.Tests/run_routes.py)对照 59 条 OpenAPI 路径、69 个操作的名称、方法、参数化路径及服务授权元数据。HTTP 成功响应另由隔离测试客户端做模式校验。 |
| B1、B2 | 四种身份、即时撤权、工作区关闭、审计、子集导出、报告读取和五种索引通过。删除临时库父索引后可重建。签名器不可用时把请求留在可重试状态，未签名尝试经围栏、链查询与审计后才能永久放弃。并未用此用例论证所有已签名或链重组情形。 |
| 发布补账 | [独立故障用例](../../tests/MedProvenance.Integration.Tests/run_reconcile.py)在单验证者测试链已有真实回执时回滚本地确认事务。重启 Worker 后交易哈希、唯一事件和单条交易记录不变。向本轮 Worker 提供区块标识不符的回执副本时，三表一致转为 `RECONCILE_FAILED` 并拒绝重复发布。 |
| B3 | [质检](../../tests/MedProvenance.Integration.Tests/run_qc.py)用合成 RGB 烧录文字、体数据和错位掩码验证深度检查。风险检出后保留历史，阻断工作区新引用、提交、取件、发布和实验登记。与[代理检查](../../tests/MedProvenance.Integration.Tests/run_viewer.py)合用，核对同一 SOP UID 不同文件、投影中断与恢复。 |
| B4 | 分支前移不改变分片或子集翻页结果。独立 Python 验证器检出两层兄弟哈希改动。跨划分同病例及文件均阻断。另在临时库中将 LIDC-IDRI 同一 CT 登记为两个测试病例重做文件重合检查。该测试没有增加独立病例数。 |
| B5、B6 | [登记](../../tests/MedProvenance.Integration.Tests/run_b5.py)在 202 时没有输入行，同键重试生成本次重放记录。显式空子集与完整输入分开。两病例、两快照、两条 Ref 和两项实验的[撤回验收](../../tests/MedProvenance.Integration.Tests/run_b6.py)只命中实际引用病例的输入和运行。main 清理后 WORK 仍保留原成员，历史事件数量不变，未执行物理回收。 |
| 门户与桌面 | [浏览器](../../apps/web/tests/portal.mjs)与[桌面](../../tests/MedProvenance.E2E.Tests/DesktopTests.cs)核对同一数据集、Ref、Commit 与 Manifest。合成数据在 Chromium 1488 × 1058 和 390 × 844 上回归六个视图、主题与字号、授权和服务异常。OHIF 3.11.0 首次读取 DICOM JSON 未能加载，改用[包含相关修复的 3.12.0](https://ohif.org/release-notes/3p12/)后两个视口均显示版本对应的像素。NiiVue 体绘制、标注空间配对、报告下载与清理工作区提交均使用实际接口。 |

当前演示仅供科研和工程验证。OCR 未发现文字不能证明已经彻底去标识。需要人工复核的病例及无法可靠对应的多帧 SEG 不自动叠加。一次通过不能替代后续权限、质检、证据可用性及临床质量复核。

## 2026-12-28 Stage 2

在 Windows x64 使用 `pwsh -NoProfile -File infra/scripts/stage2-check.ps1`，为本轮指定独立 Cargo 目标目录。全量重建仍是校验对照，仅对已经核对原文和成员的病例复用既有承诺。每次提交仍需物化当前成员，分片复用量不能直接解释为整次提交的加速比。

| 核对项 | 实测结果 |
|---|---|
| [C ABI](../../crates/hash-engine/README.md) | Rust 13 项、.NET 37 项和 SDK 7 项通过。覆盖四组冻结档案、规范化拒绝例、原生缓冲区与句柄、流式取消、Windows 中文长路径、纯托管回退与显式缺库失败。 |
| [双引擎提交](../../tests/MedProvenance.Integration.Tests/run_c2.py) | 先由托管引擎提交两例，切换原生 Worker。改动一例，另一例没有向对象存储发出写请求。损坏父分片的读回副本会拒绝提交，原头和暂存保留。恢复来源的两例均复用。以隔离 QBFT 发布事件中的根复核单对象和整病例，改变条目、分片和上下层兄弟均被检出。 |
| [路径大小](../../tests/scale/proof_sizes.cs) | 合成 100,000 条目、111 例，选中 901 条目的分片。单对象和整例分别使用 544 B 和 224 B 兄弟哈希，完整 JCS 证明为 2,672 B 和 955 B，选中分片原文 317,335 B，未读影像。修改一例复用 110 例，两个引擎与全量重建的摘要及根相同。数值仅适用于这份输入。 |
| [逐次鉴权缓存](../../tests/MedProvenance.Integration.Tests/run_c3.py) | 原生、托管两种模式均通过。8 个同对象并发请求只有一次回源。本机损坏由只读服务恢复，两层均损坏由中心恢复。两层损坏且源不可用时拒绝返回字节。已撤权、隔离或授权 API 停机也拒绝交付缓存。只读服务与本机服务在不同回环端口，尚不能外推物理 LAN 的时延。 |

上述测试使用合成数据。Stage 3 单独固定正式测量的真实抽样、负载、时钟、缓存状态及测量边界。

## Stage 3 研究与交付

从[实测索引](./stage3/README.md)按问题查找版本、缓存、实际文件读取、恢复、四验证者发布、病例抽检及撤回记录。[复演手册](../11-research-deployment-and-reproduction.md)分开说明合成验收、只读真实来源、监控与统计复算。公开记录不含医学文件或密钥。

## Stage 4 合成科研加工

[复演记录](../13-research-pipeline-replay.md)包含执行版本、材料摘要、空间坐标、重试和失败对照。严格基线 23 项通过，含 .NET 62 项、Python 包测试 43 项、Rust 14 项、Solidity 15 项以及隔离 PostgreSQL 契约验收。专项检查 37 项通过，其中 24 项 Worker 检查与 Python 包测试重叠。预检提示未安装仅供旧版 PyO3 使用的 Maturin，npm 提示现有 ESLint 9.39.5 已停止维护。两项提示均未阻断基线。

## Stage 5 工程验收

[定向补测](./stage5/README.md)记录节点响应、逐文件差异、并发提交、同批暂存、分割帧与本机质检。相关操作见[运行指南](../14-engineering-and-release.md)。前面各阶段保留当时的依赖和运行环境，开发工具与核验页面的当前行为以本节为准。
