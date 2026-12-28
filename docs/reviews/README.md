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
