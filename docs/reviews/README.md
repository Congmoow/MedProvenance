# 核验与基线索引

本目录保存当前有效的协议分段哈希基线与纯净绿地原生数据库验收记录（历史过程评审与四段旧迁移验收已随绿地收口清理，核心决策摘要见 [研究决策记录](../05-decision-log.md)）。

## 现行校验脚本与基线记录

- [冻结协议分段校验脚本](./verify_protocol_sections.py)：只读校验 `03` 协议分段与 D-091 哈希基线（同时核对未变更的 `§11.1` / `§12.1` 逐字节一致）。
- [2026-12-26 D-091 协议分段哈希基线](./2026-12-26-d091-protocol-hashes.json)：记录经用户批准升级为病例分片双层 `Manifest v4` + `CaseShard v1` + `Merkle v2` 后的五段协议哈希基准。
- [2026-12-26 纯净绿地原生 PostgreSQL 验收](./2026-12-26-greenfield-native-pg.json)：在隔离原生 PostgreSQL 16.6 中一次性执行 42 表 `greenfield-baseline.sql`（含 D-089/D-090/D-091 约束、20 项拒绝用例、G4 与 Ref 真实双会话锁竞争及 `signer-sqlite-schema.sql` SQLite WAL 校验）的复跑基线。
