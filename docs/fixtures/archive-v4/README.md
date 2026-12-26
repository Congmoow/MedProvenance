# `archive-v4` — Case-Sharded Manifest v4 & Merkle v2 冻结测试向量（D-091）

本目录保存经用户批准采纳的 **D-091** 现行协议冻结测试向量：

- **协议组合**：`Manifest v4 (4.0)` + `CaseShard v1 (1.0)` + `Merkle v2 (2.0)` + `Changeset v1 (1.0)` + `ObjectState v1 (1.0)` + `Subset Manifest v1 (1.0)` + `ReleaseCommitment`（11 字段形状不变，`manifest_schema_version = "4.0" -> 0x0400 (1024)`，`merkle_schema_version = "2.0" -> 0x0200 (512)`）。
- **历史基线保留**：`archive-v1/v2/v3` 与 `l0-v1` 原样保留，其中 `archive-v3`（扁平 Manifest v3 + Merkle v1）继续作为论文 E1c/E1d 的扁平基线对照。

## 文件清单

| 文件 | 覆盖场景 |
|---|---|
| `manifest-v4-test-vectors.json` | `empty`、`root`（多病例 `CASE-0001` 2 对象 + `CASE-0002` 1 对象）、`child`（仅改 `CASE-0001`，验证 `CASE-0002` 分片逐字节结构共享）、`delete_case`（删除 `CASE-0002`，验证 `CASE-0001` 零重算）、`restore`（`child` 恢复 `root`，验证 `case_shards` 与 `merkle_root` 逐位一致且 `manifest_digest` 重算） |
| `merkle-v2-test-vectors.json` | 域分离常量（`0x00` 叶子 / `0x01` 内部节点 / `0x02` 空树 `MVM-MERKLE-V2-EMPTY` / `0x03` 上层病例分片节点）与每个对象的两级包含证明（`case_siblings` + `dataset_siblings`） |
| `commitment-v4-test-vectors.json` | `root`、`child`、`delete_case`、`restore` 的链下 JCS 承诺与 `AnchorRegistry.sol` 12 参数 `bytes32`/`0x0400`/`0x0200` 链上编码 |
| `verify_vectors.py` | 只读校验器（从不覆写期望值） |

## 运行校验

```powershell
python -I -B -X utf8 docs/reference/test_manifest_v4.py
python -I -B -X utf8 docs/fixtures/archive-v4/verify_vectors.py
```
