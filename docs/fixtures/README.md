# 版本协议测试向量

| 目录 | 定位 | 组合 |
|---|---|---|
| [archive-v4](./archive-v4/README.md) | **现行正式基线（D-091）** | Changeset v1、**Manifest v4 + CaseShard v1、Merkle v2**、Subset v1、相应承诺（`0x0400`/`0x0200`） |
| archive-v3 | 扁平清单对照基线（原样保留，用于 E1c/E1d 性能对照与三语言核验） | Changeset v1、Manifest v3、Merkle v1、Subset v1、相应承诺（`0x0300`/`0x0100`） |
| [l0-v1](./l0-v1/README.md) | Merkle v1 扁平基线算法补充向量 | Merkle v1 增量路径与全量结果相同；不是新协议版本 |
| archive-v1 | Merkle v1 原子测试向量基线（供 Rust/Python 跨语言复用） | Merkle v1 原子向量及初始基线样本 |

v3 文件：[Changeset](./archive-v3/changeset-v1-test-vectors.json)、[Manifest](./archive-v3/manifest-v3-test-vectors.json)、[承诺及编码](./archive-v3/commitment-v3-test-vectors.json)、[子集](./archive-v3/subset-manifest-v1-test-vectors.json)。Merkle v1 原子向量读取 `archive-v1/merkle-v1-test-vectors.json`。

```powershell
python -I -B -X utf8 docs/reference/test_version_control.py
python -I -B -X utf8 docs/reference/test_manifest_v4.py
python -I -B -X utf8 docs/reference/test_l0_acceleration.py
python -I -B -X utf8 docs/fixtures/archive-v4/verify_vectors.py
python -I -B -X utf8 docs/fixtures/archive-v3/verify_vectors.py
python -I -B -X utf8 docs/fixtures/archive-v1/verify_vectors.py
```

v3 覆盖 `root → child → restore`，恢复以 `child` 为父、内容回到 `root`；v4 在此基础上扩展病例分片与两级 Merkle v2 包含证明。作者/说明绑定、暂存、冲突和标注失效由行为测试覆盖。摘要向量使用合成输入，不代表真实医学文件导入已经通过。

校验器只读冻结期望值，不在测试时重建期望值。规范变更须新建版本、保留原向量并执行跨实现验证。

[v4 说明](./archive-v4/README.md) 与 [核验基线索引](../reviews/README.md) 记录现行协议向量与原生验证范围；数据库/API、Rust/Solidity 和链上集成另行验收。
