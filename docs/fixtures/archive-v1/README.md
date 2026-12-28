# 冻结测试向量

本目录保存 01—06 号文档所引用测试向量的机器可读版本。这些文件是规范的一部分：Python、Rust 和 Solidity 实现必须与它们逐字节一致，任何不一致都应视为实现缺陷，而不是规范可选项。

| 文件 | 覆盖规范 | 内容 | 对应文档 |
|---|---|---|---|
| `merkle-v1-test-vectors.json` | Merkle v1 | 空树、单叶、两叶、三叶奇数复制、重复 `object_id`、规范 UUID 两叶 | 06 §11 |
| `manifest-v1-test-vectors.json` | Manifest v1 | root / child 两个完整 Manifest、`metadata_snapshot`、九字段条目、`manifest_digest`、`merkle_root` | 03 §6.2、§6.3 |
| `commitment-v1-test-vectors.json` | ReleaseCommitment v1 | 链下 JCS 对象、`commitment_digest`、`anchorVersion` 全部 `bytes32` 参数与小写地址 | 03 §9.1、§9.1.1 |
| `subset-manifest-v1-test-vectors.json` | Subset Manifest v1 | 实验子集 Manifest 对象与 `subset_manifest_digest`，条目逐字段复制自 `manifest_root` 向量 | 03 §11.1 |

## 校验

```bash
python docs/fixtures/archive-v1/verify_vectors.py
```

脚本仅依赖标准库，会重算 JCS、SHA-256、Merkle 根、UUID 零扩展和 `keccak256` 算法标识，并与文件中的期望值逐项比对；全部通过返回 0，任一不符返回 1 并打印期望值与实际值（46 项断言全量通过）。

## 约定

1. 期望值只能由规范重新计算得出，禁止为了让实现通过而修改期望值；
2. 修改叶子字段、排序、编码、域分离、空树或奇数节点规则时，必须递增 `merkle_schema_version` 或 `manifest_schema_version` 并重新生成向量；
3. `merkle-v1-test-vectors.json` 中的 `OBJ001`、`OBJ002`、`OBJ003` 只是算法级输入，不是合法 Manifest 成员；规范 UUID 向量见 `two-leaves-uuid-v1`；
4. Solidity 合约测试应直接使用 `commitment-v1-test-vectors.json` 中的 `chain_encoding` 字段作为 `anchorVersion` 入参。
