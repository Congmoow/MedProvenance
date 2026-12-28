# Merkle Tree 技术规范

- 现行正式规范版本：`merkle_schema_version = 2.0`（D-091 病例分片双层层次化树，见第 14 节）；扁平 `1.0`（第 1—13 节）保留作历史与 E1c/E1d 性能对照基线
- 更新时间：2026-12-26
- 配套数据：[Merkle v2 测试向量](./fixtures/archive-v4/merkle-v2-test-vectors.json)（现行） · [Merkle v1 测试向量](./fixtures/archive-v1/merkle-v1-test-vectors.json)（扁平对照）

## 1. 目的和适用范围

本文档冻结医学影像数据集版本使用的 Merkle Tree 计算规则，保证 Python、Rust 和其他实现能够对同一组 Manifest 文件条目产生相同的叶子哈希和 Merkle Root。

Merkle Tree 只表达一个版本的规范化文件条目集合。数据集、版本、父版本、发布者和算法规范等顶层元数据由 Manifest Digest 和 ReleaseCommitment 表达。

## 2. 规范版本

- `merkle_schema_version`：`1.0`
- 叶子哈希算法：SHA-256
- 内部节点哈希算法：SHA-256
- 字节序列化：RFC 8785 JSON Canonicalization Scheme（JCS）
- 字符编码：UTF-8
- 摘要内部表示：32 字节原始二进制
- 摘要外部表示：64 个小写十六进制字符

## 3. 叶子条目

每个叶子对应一个版本中的一个逻辑数据对象。叶子条目必须包含以下字段：

```json
{
  "object_id": "...",
  "case_id": "...",
  "role": "image",
  "format": "DICOM",
  "relative_path": "...",
  "size_bytes": 123,
  "sha256": "...",
  "metadata_digest": "...",
  "semantic_metadata_digest": "..."
}
```

叶子条目不包含 BLAKE3。BLAKE3 仅用于独立性能实验，不能改变正式 Manifest、叶子哈希或 Merkle Root。

叶子条目中的 `object_id` 必须在同一版本中唯一。重复 `object_id` 是输入错误，系统必须拒绝构建 Merkle Tree，不得通过去重或覆盖解决。

## 4. 排序规则

1. 先读取版本的全部叶子条目；
2. 按 `object_id` 的 UTF-8 原始字节序升序排序；
3. `object_id` 相同直接报错；
4. 不按文件路径、文件大小或文件摘要排序；
5. 排序后形成的叶子序列是所有实现的共同输入。

由于 `object_id` 是跨版本稳定的逻辑对象身份，路径移动不会改变叶子在版本集合中的身份，但会改变叶子内容和对应哈希。

## 5. JCS 序列化

对每个叶子条目使用 RFC 8785 JCS 序列化：

- JSON 对象键按 JCS 规则排序；
- 字符串使用 UTF-8；
- 不使用浮点数；
- `size_bytes` 使用十进制整数；
- 摘要使用小写十六进制字符串；
- 不添加无意义空白；
- 字段缺失、空值和 `null` 的规则必须与 Manifest 规范一致。

记 `canonical_leaf_entry_bytes` 为 JCS 序列化后的 UTF-8 字节序列。

## 6. 域分离和哈希规则

采用单字节域分离标记：

```text
LEAF_DOMAIN = 0x00
NODE_DOMAIN = 0x01
EMPTY_DOMAIN = 0x02
```

叶子哈希：

```text
leaf_hash = SHA256(0x00 || canonical_leaf_entry_bytes)
```

内部节点哈希：

```text
node_hash = SHA256(0x01 || left_digest_bytes || right_digest_bytes)
```

其中 `left_digest_bytes` 和 `right_digest_bytes` 都是 32 字节 SHA-256 原始摘要，不是十六进制文本。

## 7. 空树、单叶和奇数节点

### 7.1 空树

空版本的根哈希定义为：

```text
empty_root = SHA256(0x02 || UTF8("MVM-MERKLE-V1-EMPTY"))
```

### 7.2 单叶

只有一个叶子时，Merkle Root 等于该叶子的 `leaf_hash`，不额外包一层内部节点。

### 7.3 奇数节点

每一层节点数为奇数时，复制该层最后一个节点作为右节点：

```text
parent(last, last) = SHA256(0x01 || last || last)
```

复制规则适用于除空树以外的每一层，下一层继续按左右相邻节点两两计算。

## 8. 构建流程

```text
读取 Manifest 文件条目
  → 校验 object_id 唯一
  → 按 object_id 的 UTF-8 字节序排序
  → JCS 序列化每个条目
  → 计算叶子哈希
  → 两两组合计算父节点
  → 奇数节点复制最后一个节点
  → 直到只剩一个根节点
```

实现必须保留：

- `merkle_schema_version`；
- 叶子数量；
- 树高；
- Merkle Root；
- 输入 Manifest Digest。

是否持久化全部中间节点和证明路径由性能实验决定。即使不持久化中间节点，也必须能够使用 Manifest 条目重建相同根哈希。

## 9. 摘要职责边界

| 摘要 | 输入 | 表达内容 | 用途 |
|---|---|---|---|
| 文件 SHA-256 | 原始文件字节 | 单个文件内容 | 文件级完整性 |
| Leaf Hash | 一个规范化文件条目 | 单个版本成员 | Merkle Tree 叶子 |
| Merkle Root | 全部叶子序列 | 整个版本成员集合 | 数据集级快速验证 |
| Manifest Digest | 完整 JCS Manifest | 文件清单和版本上下文 | 清单完整性 |
| Commitment Digest | ReleaseCommitment | 版本发布承诺 | 链上链下对账 |

Merkle Root 不替代 Manifest Digest。Manifest Digest 包含数据集、版本、父版本、文件条目和规范字段；Merkle Root 主要针对规范化文件条目集合。

## 10. 跨实现一致性测试

Python 和 Rust 实现必须共享以下测试：

1. 空树；
2. 单叶；
3. 两叶；
4. 三叶并触发最后节点复制；
5. 输入顺序打乱但 `object_id` 相同；
6. 重复 `object_id`；
7. 路径变化；
8. 文件摘要变化；
9. 规范 UUID 向量 `two-leaves-uuid-v1`；
10. Unicode 字符串和转义字符；
11. 非法浮点数、缺失字段和非法摘要格式。

输入顺序打乱时，只要叶子集合相同，根哈希必须一致。重复 `object_id`、非法字段或不符合 JCS 约束的输入必须在构建前失败。

## 11. 固定测试向量

机器可读版本保存在 [Merkle v1 测试向量](./fixtures/archive-v1/merkle-v1-test-vectors.json)。

以下测试向量使用 ASCII 字符串和整数，JCS 序列化结果可直接用于 Python 和 Rust 实现对照。

**向量定位说明**：`OBJ001`、`OBJ002`、`OBJ003` 是刻意选择的短标识，只用于验证叶子序列化、排序、域分离、奇数节点复制和空树规则，**不是合法的正式 Manifest 版本成员**。正式版本的 `object_id` 必须是第 3 节要求的规范小写 UUID；这些向量不得被当作完整 Manifest 样例或 UUID 转换样例使用。规范 UUID 的等价向量见 11.6 节。

### 11.1 叶子 OBJ001

规范化字节内容：

```json
{"case_id":"CASE001","format":"DICOM","metadata_digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","object_id":"OBJ001","relative_path":"CASE001/CT/image001.dcm","role":"image","semantic_metadata_digest":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","sha256":"1111111111111111111111111111111111111111111111111111111111111111","size_bytes":10}
```

叶子哈希：

```text
6ba1373771b3e06fb5474d58997de88c16d55e529ca19450a6a74a007a86ac68
```

### 11.2 叶子 OBJ002

规范化字节内容：

```json
{"case_id":"CASE001","format":"NIfTI","metadata_digest":"cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc","object_id":"OBJ002","relative_path":"CASE001/annotation/mask.nii.gz","role":"annotation","semantic_metadata_digest":"dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd","sha256":"2222222222222222222222222222222222222222222222222222222222222222","size_bytes":20}
```

叶子哈希：

```text
5b3ee17d72e8ce2b797939945022316cfd06f74ccd00e5fdd36941ce939acc6c
```

### 11.3 两叶根哈希

按 `OBJ001`、`OBJ002` 排序后：

```text
81087b5f52e0f8b3e162f1ecc7f0f775fa008e569b32368b301b9451ad4669cc
```

### 11.4 空树根哈希

```text
f486eeea8267f18ee50589b2bde44efa294c6c61321e2fad8c723ab102573035
```

### 11.5 三叶根哈希

在前两叶之后加入 OBJ003，并按奇数节点复制最后一个叶子：

```text
2f167dc872eb138d9e8ee687e59d100b6e0887616debce8f346f560105723746
```

### 11.6 规范 UUID 向量

该向量使用规范小写 UUID 的 `object_id`，与历史 [Manifest v1 测试向量](./fixtures/archive-v1/manifest-v1-test-vectors.json) 中的 `manifest-root-version` 完全对应，可作为"原子算法的短标识向量 → 完整 Manifest 成员"的对照：

| `object_id` | 叶子哈希 |
|---|---|
| `018f2b1c-0000-7000-8000-000000000101` | `83eaa7e01ba9155cf86edaed706ce1db3e83c2c84b4fc6470cdbbc6dce513bd0` |
| `018f2b1c-0000-7000-8000-000000000102` | `bba0f01b70e37f4c4a79c225d5c9945d91a49d5c2826f7e7a6fa5185fd2199d3` |

两叶根哈希：

```text
94e575ee8c15552348d121afd5a31c335b7c9c53290f32d52fa07996b71eebbf
```

该根哈希与 Manifest 向量中的 `merkle_root` 相同；而两个版本的 `manifest_digest` 不同，因为 `commit_id` 和 `parent_commit_id` 只进入 Manifest Digest，不进入叶子。

## 12. 变更规则

修改以下任一内容必须递增 `merkle_schema_version`，并重新生成测试向量：

- 叶子字段集合；
- 字段类型或空值规则；
- 排序规则；
- JCS 或编码规则；
- 域分离字节；
- 空树根规则；
- 奇数节点规则；
- 内部节点输入格式；
- 使用的正式哈希算法。

## 13. Manifest v3 兼容说明

changeset_digest 仅在 Manifest 顶层，不进入叶子九字段；Merkle v1 算法与 archive-v1 原子向量不变。新标注 metadata_snapshot 增加目标绑定，因此 metadata_digest 和对应叶子改变，这是输入变化，不是 Merkle 协议升级。

## 14. Merkle v2：病例分片双层层次化 Merkle 树（D-091 现行正式基线）

为解决扁平位置式 Merkle v1 在删除或中间插入单个对象时必须全量重算 $O(N)$、以及扁平 Manifest 在 100K 规模下每版约 40 MB 的结构性瓶颈，经用户批准（D-091）新增 `merkle_schema_version = "2.0"`（链上 `uint16 = 0x0200 = 512`），与 `Manifest v4`（`0x0400 = 1024`）严格成对使用。

### 14.1 域分离常量

```text
LEAF_DOMAIN       = 0x00   # 下层单条目叶子：SHA256(0x00 || JCS(entry))
NODE_DOMAIN       = 0x01   # 上/下层内部节点：SHA256(0x01 || left_32B || right_32B)
EMPTY_DOMAIN      = 0x02   # 空版本根：SHA256(0x02 || UTF8("MVM-MERKLE-V2-EMPTY"))
CASE_SHARD_DOMAIN = 0x03   # 上层病例分片叶子：SHA256(0x03 || JCS(case_shard_ref))
```

显式引入 `0x03` 域分离字节及独立空树标签 `MVM-MERKLE-V2-EMPTY`，确保 Merkle v2 与 Merkle v1、以及上下两层节点之间零哈希碰撞与零二阶原像歧义。

### 14.2 双层构建规则

1. **下层病例分片子树（Per-Case Subtree）**：
   - 将版本内所有合法九字段条目按 `case_id` 分组（每组须非空，全局 `object_id` 与 `relative_path` 不重复）。
   - 每个 `case_id` 内部按 `object_id` UTF-8 原始字节序升序排列，复用第 3—7 节规则（`0x00` 叶子、`0x01` 内部节点、奇数尾节点复制）计算 `case_merkle_root`，同时对其 `CaseShard v1` 规范对象计算 `case_manifest_digest`。
   - 构造四字段分片承诺 `case_shard_ref`：`{"case_id", "entry_count", "case_manifest_digest", "case_merkle_root"}`。
2. **上层数据集根树（Dataset Root Tree）**：
   - 空数据集（0 个病例）直接返回 `SHA256(0x02 || UTF8("MVM-MERKLE-V2-EMPTY"))`（`upper_tree_height = 0`）。
   - 非空数据集将 `case_shard_ref` 按 `case_id` UTF-8 原始字节序升序排列（禁止重复 `case_id`），逐项计算 `shard_leaf_hash = SHA256(0x03 || JCS(case_shard_ref))`。
   - 对 `shard_leaf_hash` 序列按相同的二叉树规约（`0x01` 内部节点、奇数尾节点复制；单病例直接等于该 `shard_leaf_hash`）计算最终 `merkle_root`。

### 14.3 增量更新与结构共享复杂度

- 修改、新增或**删除**单个病例内任意对象，仅需重算受影响 `case_id` 的下层子树（$O(n_{\text{case}})$）与上层病例树（$O(C)$，$C$ 为病例数，100K ProstateX 中 $C = 111$），其余 $C - 1$ 个未变动病例的 `CaseShard v1`、`case_manifest_digest` 与 `case_merkle_root` 逐字节复用，**即使发生删除或中间插入也不再退化为全库 $O(N)$ 重算**。
- 删除整例病例时，其余所有未变病例分片零重算，仅重算上层 $C-1$ 节点树。

### 14.4 两级轻量包含证明（Inclusion Proof）

验证单个对象 `entry` 属于链上锚定的 `merkle_root` 时，按两阶段独立离线校验：

1. **下层校验**：计算 `leaf_hash = SHA256(0x00 || JCS(entry))`，沿 `case_siblings` 逐层折算 `0x01`，断言等于 `case_shard_ref.case_merkle_root`；
2. **上层校验**：计算 `shard_leaf_hash = SHA256(0x03 || JCS(case_shard_ref))`，沿 `dataset_siblings` 逐层折算 `0x01`，断言等于链上 `merkle_root`。

以 100K `prostatex-subset`（111 病例、均约 900 切片/例）为例：单切片证明路径为 `(10 + 7) × 32 B = 544 B`；整病例抽检仅需该病例 `CaseShard v1` 原文 + `7 × 32 B = 224 B` 上层兄弟节点，完全无需下载其他 110 个病例的元数据。

### 14.5 跨语言验证与冻结向量

Python 参考实现（[manifest_v4.py](./reference/manifest_v4.py)）、Rust 原生核及 C ABI（`crates/hash-engine/src/protocol.rs`、`ffi.rs` 中的 `mvm_merkle_v2_root_from_shards` 与 `mvm_verify_merkle_v2_proof`）以及 Solidity 合约（[AnchorRegistry.sol](../packages/contracts/src/AnchorRegistry.sol)）均已对 [archive-v4](./fixtures/archive-v4/README.md) 冻结向量完成逐字节一致验收。现行组合与运行方法见 [fixtures 索引](./fixtures/README.md)。
