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
