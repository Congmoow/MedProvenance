# L0 增量算法补充向量

本目录补充测试现行 Merkle v1，没有新建协议版本。[冻结向量](./merkle-incremental-v1.json) 的 12 组 `before_root`/`after_root` 来自未修改的 [全量参考实现](../../reference/version_control.py)，测试只读期望值。Merkle 的叶子域、父节点域、UTF-8 object_id 排序、奇数复制和空树规则仍以 [06 规范](../../06-merkle-tree-specification.md) 为准；archive-v1/v2/v3 原样保留。

## 输入配方 v1

为避免重复存储数千条合成数据，JSON 保存如下确定性配方。不同语言必须按同一配方构造原始条目，不能用自己的增量实现重新生成期望 root。

初始对象按零起始整数 `i = 0..initial_count−1` 生成；每个条目恰有以下九个字段：

| 字段 | 值 |
|---|---|
| object_id | 将无符号 128 位整数 `2·(i+1)` 编码为小写、有连字符的 UUID；不是十进制字符串 |
| case_id | `CASE001` |
| role | `image` |
| format | `OTHER` |
| relative_path | `CASE001/` + i 的六位十进制零填充 + `.bin`，例如 `CASE001/000002.bin` |
| size_bytes | 整数 1024 |
| sha256 | UTF-8 字节串 `file:` + i 的普通十进制表示的 SHA-256，小写 hex；无换行 |
| metadata_digest | 两个 ASCII 字节 `{}` 的 SHA-256，小写 hex；无换行 |
| semantic_metadata_digest | JSON null |

变更按以下规则构造，未出现的参数相当于空列表、0 或 false：

1. `replace_indices`：复制相应初始条目，只将路径改成 `changed/` + 六位零填充 i + `.bin`。这是叶子内容变化，文件摘要本身不变。
2. `append_count`：继续按上述配方生成 `i = initial_count..initial_count+append_count−1` 的条目。其 object_id 严格大于原有全部成员，符合排序后的纯追加条件。
3. `insert_at_front = true`：以 `i = −1` 生成一条，其路径为 `CASE001/-00001.bin`，文件摘要输入为 `file:-1`；再把 object_id 改成整数 1 的 UUID `00000000-0000-0000-0000-000000000001`，因此排在所有初始成员之前。
4. `delete_indices`：删除相应初始条目的 object_id。
5. 从初始映射删除指定成员，再按 object_id 应用全部新增/替换条目；全量对照对最终成员重新排序并计算 root。

`expected_mode` 表示本参考缓存选择的路径，不是 Merkle 协议字段。REPLACE 为成员不变，APPEND 为排序后末尾新增，FULL_REBUILD 为本实现对删除和中间插入的保守回退。符合协议的其他实现可以优化更多情况，但 root 必须逐位相同。

## 验证与计量

```powershell
python -I -B -X utf8 docs/reference/test_l0_acceleration.py
```

其中 N=999/1000/1001 的三叶替换包括最后叶，覆盖奇数复制；每例增量 SHA-256 调用上限为 33。计数仅包括 Merkle 叶哈希、内部节点哈希和空树哈希，不包含输入配方里的合成文件哈希或 JCS 缓存寻址哈希。节点复用率以当前树的内部节点为分母；旧树已淘汰节点不计入分母。调用次数减少不等于端到端时间按同一比例下降。

测试还覆盖 36 种追加边界、混合替换/追加、删除至空树、错误父 root、重复/非法输入、120 步固定随机种子序列，以及 archive-v3 完整 Manifest 的 JCS 缓存拼接。字节/摘要等价由 Python 新增实现对照原全量实现；Rust 跨语言验证尚待执行。

合成三档规模的算法测量可另存到新文件（脚本拒绝覆盖已有结果）：

```powershell
python -I -B -X utf8 docs/reference/run_l0_benchmark.py --output docs/reviews/l0-benchmark-new-run.json
```

脚本分别保存缓存初始化、暖更新、全量重建的墙钟/CPU 时间；Python 分配峰值单独计量。实际 Commit p95、数据库、文件 I/O、缓存持久化与历史缓存复制没有在此驱动中实现，结果字段明确为空。相关决策与实验边界见 [研究决策记录](../../05-decision-log.md)（D-066—D-070）与 [研究设计](../../04-research-design-and-open-questions.md)。
