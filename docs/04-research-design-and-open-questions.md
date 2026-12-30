# 研究设计与待讨论问题

## 0. 文档信息

- 文档版本：`0.27`
- 研究设计定于 2026-12-26，2026-12-29 同步协议名称与实测入口。
- 本文保留采集前的研究问题、实验矩阵及判据。实施结果见 [Stage 3 实测记录](./reviews/stage3/README.md)。字段与状态的规范依据见 03/06 号文档及现行决策 D-082—D-091。正式协议使用 `Manifest v4`、`CaseShard v1` 与 `Merkle v2`，保留 `archive-v3` 作扁平对照。

## 1. 研究定位

本项目的研究核心是“基于增量变更集与内容寻址的医学影像数据集可信版本管理机制”，而不是单独研究 Rust、Merkle Tree、Besu 或某一种前端/后端语言。目标架构还要验证 Python、C# 与 Rust 在冻结协议上的确定性协作，以及桌面端、Web 端、业务主干、影像服务和链上发布之间的边界。核心问题是：如何将 Workspace、Staging、Changeset、完整 Dataset Commit、确定性摘要、链上可信承诺和可靠 Release 流程组织成一个完整机制，使医学影像数据集能够被精确比较、恢复、验证，并与科研实验输入建立可复核关联。

论文主问题表述为：

> 在医学影像数据集持续演化的场景下，如何构建一种兼顾版本细粒度、摘要计算效率、链上可信存证和实验可复现性的链上链下协同管理机制？

## 2. 正式采用的研究方案

正式采用“可信版本闭环优先”方案：

```text
Workspace + Staging Index
  → Changeset 增量变更记录
  → SHA-256 内容寻址 File Object
  → 完整 Snapshot + JCS Manifest
  → Dataset Commit
  → CaseShard v1 + Manifest v4 + Merkle v2 验证
  → ReleaseCommitment + Besu QBFT
  → Derived Index 和科研实验追溯
```

系统范围如下：

- DICOM 完整支持；
- NIfTI 支持导入、摘要、版本管理和基础预览；
- 采用单父 Commit、唯一 main 与多个命名 WORK Ref；每条 Ref 内部追加并执行最终 CAS，分支之间不合并、不自动同步；
- 支持多个独立 Workspace 和按目标 Ref 隔离的 Dataset Ref；
- Changeset 只记录增量变化，Dataset Commit 同时保存完整 Manifest 快照；
- File Object 使用 SHA-256 内容寻址并支持跨病例、跨 Workspace、跨 Commit 复用；
- Derived Index 只作为可重建的查询加速层，对象/病例历史由同类型父索引和本次 Changeset 递归派生；
- 标注与影像统一进入 Manifest，通过 `role` 区分；
- 实验追溯采用轻量记录，不扩展成完整实验管理系统；
- 开发联调可使用单节点 Besu，论文实验使用四节点 Besu QBFT 网络；
- 研究规模设置为 1K、10K、100K 文件三级。

## 3. 三个相互关联的研究贡献

### 贡献一：医学影像数据集细粒度版本管理机制

建立病例、影像、标注与元数据之间的统一逻辑对象模型，通过 Workspace、Staging、Changeset、稳定的 `object_id`、不可变 Manifest 和单父 Commit 版本树实现；主线与用途分支共享摘要协议：

- 增量变化记录；
- 完整 Dataset Commit 快照；
- 文件和路径差异识别；
- 内容复用和对象历史追踪；
- 可验证一致性的历史索引增量派生，作为 E1a 的独立对照研究点；
- DICOM/NIfTI 语义差异解释；
- 历史 Commit 恢复；
- 恢复后生成新 Workspace 或新 Commit 而不修改历史状态。

### 贡献二：高性能指纹计算与 Merkle Tree 摘要构建机制

设计 Python、C# 与 Rust 协同的确定性摘要计算组件：Python `hashlib` 作为参考基线，C# / `.NET 10 (LTS)` 使用 `Pipelines`/`Span<T>` 进行托管流式处理，Rust 通过稳定 C ABI、流式 Merkle 句柄与 Rayon 复用池提供原生并行核。三种实现共同构建确定性 Manifest 和 Merkle Tree，并在单算法隔离冷读条件下比较不同哈希算法、运行时和 I/O/CPU 边界在医学影像文件场景下的效率。

### 贡献三：基于区块链的链上链下协同可信验证机制

结合 Besu 联盟链、ReleaseCommitment、Transactional Outbox 和 Temporal 工作流，实现：

- 版本摘要登记；
- 父版本、文件数量和算法规范等元数据承诺；
- 交易超时、Worker 重启和重复提交恢复；
- 文件、清单、数据库状态和链上承诺的多层核验；
- 不可变证据包获取、父摘要链与 Changeset 独立重放，区分证据缺失和内容不匹配；
- 科研实验与确切数据版本之间的可验证关联。

论文以细粒度版本管理、可恢复发布和独立核验为主线。Changeset、Dataset Commit 和按 Ref 的 CAS 解释版本如何变化，Release 和证据包解释外部验证者如何复核正式发布状态。内容寻址、摘要计算和存储对照提供本机制的成本证据。余量允许时，从医学影像加工追溯与文件读回抽样中选做一项。

### Commit 与 Release 的边界

| 对象 | 含义 | 是否依赖区块链 |
|---|---|---|
| Changeset | 相对于父 Commit 的增量变化 | 否 |
| Dataset Commit | 已生成完整 Manifest 的不可变快照 | 否 |
| Release Record | Commit 的链上正式发布记录 | 是 |

Commit 在进入 `COMMITTED` 前必须完成完整 Manifest、Manifest Digest 和 Merkle Root 的生成与冻结。Release 只重新读取文件、重算 SHA-256、重建候选 Manifest 和 Merkle Root，并与冻结值逐项比较；核验通过后才生成 ReleaseCommitment，不得回写 Commit 摘要。

Commit 创建成功后，即使 Besu 暂时不可用，数据集仍然拥有可读取、可验证和可恢复的内部快照。Release 失败只影响链上状态，不回滚 Commit。

## 4. Manifest 和差异研究设计

Manifest 定义一个数据集版本的标准化文件清单。每个文件条目至少包含：

- 稳定逻辑 `object_id`；
- `case_id`；
- `role`；
- `format`；
- 规范化路径；
- 文件大小；
- SHA-256；
- 完整元数据快照摘要；
- DICOM/NIfTI 语义元数据摘要。

Manifest 规范固定为：

1. 使用 RFC 8785 JSON Canonicalization Scheme（JCS）；
2. 所有字符串使用 UTF-8；
3. 文件列表按 `object_id` 规范字节序排序；
4. 文件大小使用十进制整数，不使用浮点数；
5. 摘要统一使用小写十六进制；
6. 明确字段缺失、空值和 `null` 规则；
7. 显式记录 Manifest、Merkle Tree 和哈希算法版本；
8. 正式 Manifest 只包含 SHA-256，BLAKE3 结果保存到独立性能实验记录。

文件路径不能作为文件唯一身份。路径变化时，如果 `object_id` 不变，应识别为 `MOVED`；路径和内容同时变化时识别为 `MOVED_AND_MODIFIED`，而不是删除加新增。`case_id`、格式、完整元数据摘要和语义摘要的字段来源与白名单统一遵循 [数据模型与版本规范第 6 节](./03-data-model-and-version-specification.md#6-manifest-规范)。

Merkle Tree 的具体叶子、排序、域分离、奇数节点和空树规则见 [Merkle Tree 技术规范](./06-merkle-tree-specification.md)。

## 5. 摘要职责边界

| 摘要 | 表达内容 | 用途 |
|---|---|---|
| 文件 SHA-256 | 单个文件的原始字节 | 文件级完整性 |
| Leaf Hash | 单个版本成员的规范化信息 | Merkle Tree 叶子 |
| Merkle Root | 整个版本成员集合 | 数据集级快速验证 |
| Manifest Digest | 完整规范化 Manifest | 清单和版本上下文完整性 |
| Commitment Digest | 完整 Release 发布承诺 | 链上链下对账 |
| Subset Manifest Digest | 实验实际使用的对象子集 | 实验输入可复核 |

Merkle Tree 主要针对规范化文件条目构建。Manifest Digest 包含数据集、版本、父版本和完整文件清单；Commitment Digest 还包含文件数量、算法和规范版本等发布元数据。

版本差异分类固定为：

| 变化 | 识别结果 |
|---|---|
| 内容变化 | `MODIFIED` |
| 仅路径变化且 `object_id` 不变 | `MOVED` |
| 路径和内容同时变化且 `object_id` 不变 | `MOVED_AND_MODIFIED` |
| 新增逻辑对象 | `ADDED` |
| 当前版本不再包含对象 | `DELETED` |
| 内容和路径均未变化 | `UNCHANGED` |

## 6. 字节级完整性与医学语义差异

两种比较必须分开：

### 6.1 字节级完整性

对原始文件字节计算 SHA-256，判断当前文件是否与发布时完全一致。文件内容的任意变化，包括 DICOM 非像素元数据变化，都会产生新的 SHA-256。

### 6.2 DICOM 语义差异

对 [数据模型与版本规范第 6.2 节](./03-data-model-and-version-specification.md#62-领域对象到-manifest-的确定映射) 冻结的非隐私 DICOM 白名单字段生成语义差异报告，字段为：

- 模态；
- 图像尺寸；
- 帧数；
- 像素间距；
- 层厚；
- 图像方向；
- 图像位置。

患者身份和隐私字段不进入链上承诺。

### 6.3 NIfTI 语义差异

按同一规范比较以下冻结字段：

- 影像维度；
- 数据类型；
- 体素尺寸；
- qform/sform 代码；
- 空间变换矩阵。

语义差异用于解释变化，不能替代文件字节级完整性证明。

## 7. 哈希和摘要计算研究设计

### 7.1 正式存证算法

正式存证固定使用 SHA-256，作用包括：

- 文件摘要；
- Manifest 摘要；
- Merkle Tree 叶子和节点；
- ReleaseCommitment 的组成字段。

BLAKE3 作为性能研究算法保存和测量，写入独立的哈希实验记录，不进入正式 Manifest、Merkle Root 或 ReleaseCommitment。以后如需将 BLAKE3 纳入正式存证，必须创建新的规范版本并重新生成所有摘要。

### 7.2 性能对比组

至少比较三组实现：

1. Python `hashlib` 参考基线；
2. C# / `.NET 10 (LTS)` `System.IO.Pipelines` + `Span<T>` 托管流式实现；
3. Rust C ABI + Rayon 原生并行实现（线程本地 64 KiB 缓冲 + 线程池复用）。

Python 基线使用 `hashlib`，不使用纯 Python 编写的 SHA-256，避免因实现层级不同造成不公平比较。同时，所有 E3 实验均显式记录三套实现的底层 SHA-256 硬件指令集状态（Python OpenSSL、.NET 10 Windows CNG/OpenSSL、Rust `sha2` SHA-NI/SIMD 特性），并严禁在同一次冷读调用中顺序跑多个算法导致后跑算法命中 OS 页缓存（Rust 侧统一调用单算法隔离接口 `benchmark_hash_files_single`）。

### 7.3 I/O 和 CPU 分离

每次测试分别记录：

- 文件读取耗时；
- 哈希计算耗时；
- 总耗时；
- CPU 时间；
- CPU 使用率；
- 内存峰值。

实验报告中需要区分 I/O 瓶颈与 CPU 计算瓶颈，避免将存储性能差异误判为 Rust 哈希性能收益。

## 8. ReleaseCommitment 和可靠发布机制

ReleaseCommitment 至少包括：

```text
dataset_id
dataset_commit_id
parent_commit_id
manifest_digest
merkle_root
file_count
hash_algorithm
manifest_schema_version
merkle_schema_version
canonicalization_scheme
publisher
```

首版采用机构级发布钱包：API 校验研究人员的发布权限，Worker 或签名服务使用平台配置的机构钱包提交交易，链上 `publisher` 记录机构地址，链下 `published_by_user_id` 记录实际操作人员。平台内部用户 UUID 不直接替代链上身份，API 也不接受任意个人钱包地址让 Worker 代签。

Commit 创建时不需要 publisher，也不生成 ReleaseCommitment。Release 复核全部通过后，使用固定字段对象和 RFC 8785 JCS 计算 `SHA256(JCS(release_commitment_object))` 并冻结承诺。UUID 的零扩展 `bytes32` 映射、根父版本 JCS `null` 与链上全零值、小写地址、算法标识及规范版本编码统一遵循 [数据模型与版本规范第 9 节](./03-data-model-and-version-specification.md#9-releasecommitment-和链上锚定模型)。提交交易时，合约以 `msg.sender` 作为链上发布者，并要求承诺中的 publisher 与 `msg.sender` 一致。链上保存必要字段和承诺摘要，完整 Manifest 和医学影像保存在链下。

可靠发布采用：

```text
Commit 阶段：生成并冻结 Manifest、Manifest Digest、Merkle Root
            ↓
数据库事务：创建 release_request、初始 release_record、Outbox 事件
            ↓
Temporal Workflow：读取已冻结 Commit
            ↓
重新读取文件并重算 SHA-256
            ↓
重建候选 Manifest、Merkle Root 并与冻结值比较
            ↓
全部一致后生成并冻结 ReleaseCommitment
            ↓
机构钱包提交 Besu 交易
            ↓
查询交易回执和合约事件
            ↓
对账后分别更新 Request、Record、Chain Anchor 状态
```

异常处理要求如下：

| 异常场景 | 处理机制 |
|---|---|
| RPC 超时 | 查询交易状态后决定是否重试 |
| Worker 重启 | Temporal 恢复工作流 |
| 重复提交 | 版本唯一业务键和合约幂等校验 |
| 数据库已提交、链上未确认 | 保持 `PENDING`，由后台任务继续对账 |
| 链上已确认、数据库未更新 | 重新查询事件并补写数据库 |
| 长时间未完成 | 后台对账、告警和人工复核 |

“交易已发送”不能等同于“版本已存证”。正式发布必须同时满足交易确认、合约事件解析和 ReleaseCommitment 对账成功。

## 9. 研究方法和变量控制

研究采用“规范定义—参考实现—受控实验—篡改验证—故障注入”的方法：

1. 先冻结清单、病例分片、两层 Merkle 树和 ReleaseCommitment 规范。Merkle v1 用于历史兼容和扁平对照。
2. 使用 Python 生成参考摘要和测试向量；
3. 使用 C# 和 Rust C ABI 读取同一组向量，并与 Python 参考结果逐项比较；
4. 在 1K、10K、100K 文件规模下重复测试；
5. 对版本变化、对象篡改和发布故障注入已知标签；
6. 记录原始输入、环境摘要、参数、日志和结果文件。

变量控制：

| 类别 | 控制变量 |
|---|---|
| 数据 | 文件数量、总字节数、平均文件大小、DICOM/NIfTI 比例 |
| 算法 | SHA-256、BLAKE3 |
| 实现 | Python `hashlib`、C# / `.NET 10` 托管流式、Rust C ABI + Rayon |
| 并发 | 哈希工作线程数、批量大小；独立设置提交 Workspace 并发度与重试策略 |
| 存储 | 同一对象存储、同一文件集、同一容器配置 |
| 链 | 同一 Besu 网络、同一合约版本、相同 Gas 配置 |
| 重复 | 每个场景至少 5 次独立运行，报告中位数、样本数与 p95；请求级 p95 使用至少 100 个请求样本，不将 5 个批次均值充当稳定尾延迟 |

性能实验分别测量冷读和热读场景，业务验证使用公开脱敏医学影像，100K 压力测试允许使用内容和大小可控的测试文件补充。

### 9.1 统一符号与规模口径

E1—E4 的规模默认指**被测当前版本成员数 N_t**，不再用 N 同时表示根规模与当前规模。根规模另写 N_0；每条原始结果都保存实际成员数，不能仅记录“100K”标签。

| 符号 | 唯一定义与单位 |
|---|---|
| `N_0`、`N_t`、`N̄` | 根成员数、第 t 版当前成员数、`Σ(t=0..H)N_t / (H+1)`；单位为逻辑对象，不是去重文件数 |
| `E_t` | 截至第 t 版曾出现、仍需保留历史的逻辑对象数，包含已删除对象；历史头映射不能只按当前 N_t 估空间 |
| `Δ_t`、`ΣΔ` | 第 t 次非根 Changeset 的净变化对象数；`Σ(t=1..H)Δ_t`。根初始化 N_0 项另计；同一对象在不同版本变化重复计数 |
| `H` | 根之后的提交次数，历史共有 H+1 个版本；不得把版本总数与深度混用 |
| `B_t`、`B`、`F_t` | 当前成员平均文件字节；受控固定大小时记 B；`F_t = N_t·B_t` 为逻辑文件总字节 |
| `U_H`（简称 U） | 截至 H 的全部保留版本中，按内容去重后的唯一医学/标注文件本体字节总量；不包含 Manifest、索引和数据库 |
| `e`、`s` | 平均每个完整快照成员条目的字节、平均每个 Changeset 项（含 before/after）的字节；实测记录分布，不能把 s 当作一个哈希大小 |
| `M_t`、`D_t` | 当前 Manifest、当前 Changeset 的实际规范字节；近似 `M_t = e·N_t + 顶层开销`、非根 `D_t = s·Δ_t + 顶层开销` |
| `q`、`W`、`K` | 请求子集成员比例、同数据集 Workspace 并发度、逻辑提交总数；沿用 E1b 的尝试/终止定义 |
| `A_t`、`L_t` | Commit 计时范围内实际新增/读回校验的文件字节、实际 Merkle SHA-256 调用数；已在上传阶段发生的工作另报，不重复计入 Commit |
| `c`、`k`、`R` | 固定文件读取缓冲字节、索引压实间隔（版本数）、一次查询必须返回的结果项数 |

变化比例统一写 `Δ_t / N_(t−1)`，空根单列，分母为零时 N/A。以 1K/10K/100K 为当前规模目标；稳态组用等量增删或替换保持规模，增长/缩小组明确记录 N_0、每个 N_t 和 N̄。追加对照从目标规模的父快照开始，并同时报告追加后的实际 N_t，不能四舍五入后混入稳态组。

### 9.2 带系数的时间模型与可证伪条件

下列是拟合假设，不是已测结果。系数按秒/字节、秒/条目或秒/哈希调用分别定义；e、s 是字节宽度，不兼作时间系数。未取得真实 API/数据库/文件系统数据前，不填写整条 Commit 或 Release 的性能结论。

```text
T_commit,t = a0 + a_u·A_t + a_c·D_t + a_m·M_t + a_db·N_t
             + a_h·L_t + T_sort,t + T_CAS(W) + ε_t
T_release_io,t  = r0 + r_f·F_read,t + r_m·M_t + r_d·D_t
T_release_cpu,t = h0 + h_f·F_read,t + h_j·M_t + h_d·D_t + h_n·N_t
T_apply_history = g0 + g_root·N_0 + g_delta·ΣΔ
T_verify_history = T_apply_history + v_b·Σ(M_t+D_t)
                   + v_n·ΣN_t + v_h·ΣL_full(N_t) + T_fetch + ε
T_index_inc,t = j0 + j_delta·Δ_t + j_bytes·payload_bytes_t + T_lookup + ε
T_subset_flat,t = p0 + p_read·M_t + p_scan·N_t + p_out·q·N_t·e + T_auth + ε
```

`F_read,t` 默认等于 `F_t = N_t·B_t`。若同一目标版本内多逻辑对象复用相同 READY 文件，只读每个物理对象一次也须明确记录实际 F_read 与映射校验，不能无声改变基线。Release 每次重新读回当前文件，不跨验证运行复用文件摘要。I/O、哈希 CPU、清单/元数据 CPU、链上等待分别记录；Rust 加速只能归因到对应计算阶段。并行管线有重叠时，墙钟时间不能直接用各线程 CPU 秒数与 I/O 时长相加，须另报阶段墙钟、进程 CPU 秒、实际读字节和整体墙钟。

`T_apply_history` 只描述已取得、已验证 Changeset 的增量状态应用核，不包含每版全量清单重建/校验。当前 Python 参考实现的 deepcopy 和全状态校验还会产生 `ΣN_t` 成本，不冒充该理想应用核。外部完整重放逐版核验 Manifest、元数据和 Merkle，必须使用 `T_verify_history`；`Ω(N_0+ΣΔ)` 是读取变化证据的必要工作，不能抵消 `ΣM_t` 等额外下界。普通 Release 按 D-066 不执行 T_verify_history，两者分别计时。

若输入已按 object_id 排序，则 T_sort 可为零；内存排序或外部排序另计，不能一边按 N log N 排序一边只拟合线性模型。T_lookup 是否含父链读取、磁盘查询或压实必须标注。冷扁平清单查询与已经验证的数据库/条目缓存查询分组，后者不能替代 T_subset_flat 的冷读证据。

拟合规则：先固定其余因素，以 1K、10K、100K 三点和各点至少 5 次重复做单因素 `y = β0 + β1·x`，报告单位、斜率、截距、R²、样本数、各点残差与重复波动。全量清单分别以实际字节 M_t 或成员数 N_t 为 x（不是二者的比值），文件复核以 F_read 为 x，增量哈希以实际 L_t 或 Δ_t·log2 N_t 为 x。不能在固定变化比例的三点上同时估计 N_t 与 Δ_t 两个共线系数；须通过独立改变 Δ、B、H、条目宽度 e 的组补足可识别性。三点拟合自由度很少，高 R² 不证明渐近复杂度；残差随 N 系统变化时应拒绝该模型、报告瓶颈转移，必要时补规模点，而不是只保留最好拟合。

尤其在 e 固定、`M_t ≈ e·N_t` 时，`a_m·M_t` 与 `a_db·N_t` 共线或高度共线，不能分别识别两个系数；`T_verify_history` 中 `v_b·Σ(M_t+D_t)` 与 `v_n·ΣN_t` 同样须检查设计矩阵可识别性。增加固定 N_t/Δ/B/H、改变合法条目宽度 e 的对照，记录实际 M_t、D_t、数据库读写字节和阶段耗时；e 固定时另做规模组。Manifest v3 条目字段数固定，metadata_snapshot 仅以固定宽度摘要进入条目，因此不向 Manifest 添加字段，也不把单纯增加元数据长度/字段数误记为 e 增长；可在规范允许范围内改变 relative_path、case_id 的 UTF-8 字节长度。元数据宽度另作为 ObjectState/Changeset 和数据库成本因素记录。若无法独立改变 e 或宽度变化同时影响多个阶段，则合并系数或按清单处理/数据库物化阶段单独拟合，不给出不可识别系数的单独收益归因。

### 9.3 持久空间、工作内存与时间—空间权衡

下式以保留根及 H 次提交、固定 B/e/s 的近似口径比较。正式计量用实际字节求和，数据库行/索引、TOAST、WAL、对象存储和压缩率分列；`c_snap` 表示完整清单、成员表及冗余快照的实测常数因子。

```text
S_copy          ≈ (H+1)·N̄·B + c_snap·(H+1)·N̄·e
S_content       ≈ U_H + c_snap·(H+1)·N̄·e
S_with_changes  ≈ S_content + s·(N_0+ΣΔ) + O(H) 个头记录
S_bundle_offline(target H) ≈ Σ(M_t+D_t) + O(H) 个引用
```

内容寻址将每版重复复制文件的 `ΣF_t` 改为历史唯一字节 U_H。**U_H 只在没有新唯一内容时恒定**；每次替换成新字节且保留历史时，U_H 仍随历史增长。应分别测试高复用和低复用负载。叠加 Changeset 会增加空间，其主要贡献是变化语义、审计和增量派生；只有 s·(N_0+ΣΔ) 相对文件本体很小时，两条空间曲线才会近乎重合，不能把重合预设为结果。

持久空间不等于峰值工作内存。输入已排序、文件按固定 c 字节分块读取、Manifest 流式散列、Merkle 使用 frontier 时，摘要流水线可做到 `O(c + e_max + 32·log N_t)` 字节工作内存；若一次读完整文件，则 c 换为最大文件大小 B_max，不能用平均 B 隐藏大文件。当前完整 ObjectState 参考实现和全层节点/条目缓存会额外占用 `O(N_t·s)` 或 `O(N_t·e + 32·N_t)`；外部排序、数据库缓冲与缓存持久占用另外计量，不声称本轮 Python 缓存实现已实现流式低内存。

| 机制 | 少存储/多计算的选择 | 多存储/少查询计算的选择 |
|---|---|---|
| 递归历史索引 | 共享事件约为 `N_0+ΣΔ`，另有 H+1 个版本描述；含根段，沿父链定位最坏访问 H+1 个段，返回 R 项仍需 Ω(R) | 每版物化“对象到历史头指针”约 `ΣE_t`，包含删除对象；仅当历史对象集合近似稳定时才简写 O(H·N)。已有哈希表时头定位可 O(1)，返回历史仍需 Ω(R)；逐版复制完整历史列表的事件数为 `(H+1)·N_0 + Σ(i=1..H)(H−i+1)·Δ_i`，上界 O((H+1)·(N_0+ΣΔ)) |
| 每 k 版压实 | 保留共享事件，根后头映射检查点增加 `Σ(检查点 t)E_t`，稳定历史对象集合时约 `(H/k)·E`，控制待查增量段数至 k | 压实的读取、哈希、写入与峰值内存单列，并固定 builder_version；不能只报压实后的查询速度 |
| Merkle proof | 不存中间节点时一次按需重建可需 O(N_t) 哈希；全量已排序输入可流式处理 | 缓存整树需 O(N_t) 节点，单条 proof 取得 O(log N_t)；逐成员独立保存 proof 需 O(N_t log N_t) 摘要，跨版本再求和 |
| 版本证据包 | 在线描述引用共享原始对象，目标描述为 O(H)，全链原始对象存储仅计一次 | 离线自包含包必须携带 Σ(M_t+D_t)；给每一版各导出一份会重复祖先，稳定规模时可出现关于 H 的二次总增长 |

### 9.4 结构性下界与常数优化

| 结构性工作/条件 | 可优化的常数或局部工作 |
|---|---|
| 完整 Manifest Digest 必须消费当前 M_t 字节；COMMITTED 仍写入 N_t 个成员的完整物化快照 | 缓存未变条目的规范字节，流式拼接/散列，批量写入；不消除清单字节扫描或最终物化 |
| Release 当前文件复核必须读取实际 F_read 字节 | I/O 批量、受控并发与 Rust 并行哈希，分别测读取与 CPU；不能靠复用上次文件验证结果降低校验强度 |
| 位置式 Merkle v1 按 object_id 排序；靠前/中间插入会移动后续叶子位置并改变配对，最坏重建 Ω(N_t) 个受影响节点 | 成员不变时只重算受影响路径；排序末尾追加更新边界；中间增删明确回退全量。并非每一次靠近尾端的增删都必然有同样代价 |
| 外部无缓存验证者需要完整规范清单及所声明范围的历史原文 | 在线共享、按需任务、流式核验减少搬运/内存常数；不能把成本从独立验证者的模型中删掉 |
| 同一目标 Ref 的成功 CAS 串行化 | 在最终事务外准备，复用已验证对象和候选局部计算；不宣称无锁提交或取消审计原子可见性 |

采用 L0，暂不采用 L1/L2。L1 将成员物化异步化需要另改 D-056/COMMITTED 语义，本轮保留完整物化；而且即使将来采纳 L1，冻结完整 Manifest 及 REF_MOVED 后新父快照仍可能需要 O(N_t) 字节扫描，不能自动推导重试变为 O(Δ)。L2 的按 key 树/新分块承诺不能保持位置式 Merkle v1 root 语义，仍由 E1c 达标后另提 v2，不直接实施。

## 10. 实验设计

### E1：全量快照与 Changeset 增量管理

对同一组已知变化比较三种策略：

1. 全量文件复制；
2. 内容寻址 File Object 复用；
3. Changeset 增量管理 + 内容寻址 + 完整 Manifest 快照。

变量：

- 变化对象数量和变化比例；
- 文件总大小和平均文件大小；
- 跨病例重复文件比例；
- Commit 次数和历史深度；
- 是否重建 Derived Index。

指标：

- 新增物理存储量；
- 存储复用率；
- Changeset 大小；
- Commit 生成耗时；
- Manifest 快照生成耗时；
- 从 Commit 恢复耗时；
- 从 Changeset 重放恢复耗时；
- Derived Index 重建耗时。

预期验证：内容寻址减少重复文件存储，Changeset 减少版本变化记录规模，完整 Manifest 保证恢复不依赖长链条重放。Commit 创建和 Release 存证分别计时，以验证链上失败不会破坏已形成的完整快照。

三组使用相同输入、硬件、缓存状态及文件和快照完整性校验强度。第二组也保存相同完整快照，才能隔离 Changeset 的记录与查询收益。去掉 Changeset 仅用于比较空间与查询开销。按 D-091 发布时必须保留 Changeset，在可发布方案中将其作为共同成本另列。全量文件复制是朴素基线，不能代表 Git。

以当前成员规模 N_t 为 1K、10K、100K 的目标档位，采用**交叉轴实验矩阵**控制 `N_t`、变化比例 `Δ_t/N_(t−1) = 0.1%/1%/10%` 与历史深度 `H = 1、10、100`：`N_t = 1K/10K` 执行完整 `(Δ_t/N_(t−1), H)` 组合（每组至少 5 次独立运行）；`N_t = 100K` 在 `H = 1/10` 下覆盖 `0.1%/1%/10%`（每组至少 5 次独立运行，完整支撑 1K/10K/100K 三档规模拟合、斜率、R²、残差诊断及 CPU/I/O 拆分），而 `100K × H = 100`（固定 `Δ_t/N_(t−1) = 1%`）作为单次或固定资源预算的边界压力测试，避免全笛卡尔积在 100K 规模下导致无意义的存储与时间爆炸；同时保留 N_0、N̄ 和实际逐版 N_t。分别报告新增文件字节、Changeset 字节、全量快照/数据库写入量、Commit p50/p95、Manifest 规范化时间、Diff/历史查询与索引重建时间；冷/热缓存分开。Release 当前快照复核与历史重放分开计时，不能通过降低校验强度制造性能差异。整体 Commit 不预设 O(Δ)。E1a—E1d 分别隔离索引派生、引用竞争、清单读取与 L0 局部重算。

E1 统一增加四类测量：① 按 §9.2 输出各阶段斜率、R²、残差和样本数；② 固定 N_t 改 Δ_t，检验完整清单成本是否仍主要由 N_t 决定，并测局部路径的 Δ 响应；③ 固定 Δ_t 改 N_t，检验增量索引是否引入全量扫描，以及 Merkle 是否符合 Δ·log N_t 而非宣称严格与 N 无关；④ 固定或明确记录 N̄/B/复用率，随 H 测文件本体、快照、Changeset、索引、proof 和证据包的实际空间增长。所有组分列 CPU、I/O、墙钟与峰值内存，并说明峰值是否含常驻缓存及初始化。

#### E1a：全量重建与递归增量派生

只比较 `OBJECT_HISTORY`、`CASE_HISTORY`，使用相同已验证版本链、构建器版本、事件排序和完整性要求。当前 N_t 的目标档位为 1K/10K/100K，每次变化比例为 `Δ_t/N_(t−1) = 0.1%/1%/10%`，历史深度采用交叉轴组合：`1K/10K × H = 1/10/100`（全矩阵，≥5 次重复）与 `100K × H = 1/10`（≥5 次重复，支撑三档规模拟合），`100K × H = 100`（`Δ = 1%`）作为预算受控的边界压力点单独报告；稳态组 N_0=N_t，增长组另外报告 N_0、全部 N_t 和 N̄。固定随机种子与新增/删除/移动/元数据/跨病例变更比例，不能只用修改文件而不含删除的负载代替历史索引实验。

| 路径 | 起点和计时边界 | 必须保留的成本 |
|---|---|---|
| 全量重建 | 不复用派生索引，从根 Changeset 到目标执行同一构建器 | 根数据、沿途 Changeset、校验、生成和写入全部索引载荷 |
| 增量派生（稳态） | 已有校验通过的直接父索引，只处理本次 Changeset | 父引用检查、本次事件/查询结构更新、摘要与写入；父索引初建成本另列 |
| 增量派生（冷恢复） | 删除全部或部分派生缓存，从最近可用祖先恢复到目标 | 查找、读取、父链校验、补建及最终查询全部计入；单列根初建成本 |

同输入的两条构建路径必须得到相同完整查询结果、`payload_digest` 和 `index_digest`，一致率目标 100%；覆盖无变化恢复、跨病例变化、父缓存缺失、构建器升级和载荷损坏。全量基线不能只扫描目标 Manifest，否则已删除对象的历史语义不等价。不得用“增量已预热、全量冷读”的混合结果计算加速比。

指标为构建 p50/p95、CPU 时间、峰值内存、读写字节、初建/补建成本、对象及病例历史查询 p50/p95、存储增长和链深度。稳态加速比为同缓存条件下 `T_full / T_incremental`；另报告从空缓存生成整条链的总成本。递推载荷若仍重序列化完整历史，或查询因父链变深而显著退化，应如实报告。该实验检验索引贡献，不代表整体 Commit、Manifest 或 Merkle 获得 O(Δ)。

#### E1b：多 Workspace 的 CAS 竞争与有效吞吐

在**同一数据集、固定目标 Ref** 下采用“主并发扫描 + 大规模边界验证”的两层矩阵，避免在 `N_t = 100K` 下做全笛卡尔积产生数亿级成员表行写入（例如 100K × 100 提交 × 两张成员表 × 多轮重复带来的 200M+ 行膨胀）：
- **主并发扫描（Primary Sweep）**：稳态 `N_t = 10K`、Workspace 并发度 `W = 1/2/4/8/16`，主实验变化比例 `Δ_t/N_(t−1)` 固定 1%（必要时补 0.1%/10%），每组固定 `K ≥ 100` 个逻辑提交并至少 5 次独立运行，获得稳定的 REF_MOVED 率、重试率、有效吞吐及请求级 p50/p95；
- **大规模边界点（Targeted 100K Boundary Points）**：稳态 `N_t = 100K` 选取关键并发档位 `W = 1/4/16`（主变化比例 1%），采用受控提交配额（如 `K = 20` 个逻辑提交/轮，显式记录实际 `K`、总写入行数、WAL 与锁等待时间），用于直接观测 100K 完整物化下的 CAS 锁竞争、写入放大与批量写入（`COPY` + 语句级触发器）行为；当单组请求样本数低于 100 时，按 §9 规则报告中位数、样本数、原始分布与经验 p95，不冒充渐近稳定尾延迟。

各组从相同历史深度和输入快照开始，哈希线程数、数据库连接池、硬件、缓存、索引调度保持一致，防止把哈希并行度当成 Workspace 并发度。另测跨数据集时须单独标注，不能用它回避同一 Ref 的竞争。

负载分为互不重叠对象的提交，以及预设 10% 对象重叠的提交；记录固定的对象选择、到达序列与随机种子。增加“同基准同时准备、同步进入最终 CAS”的竞争轮次，并与持续负载分开报告。无对象冲突的 REF_MOVED 可由实验驱动执行 refresh、重算和新幂等键提交；有对象/路径/标注冲突则记为待人工解决的终止结果，不自动改写变化。

主并发扫描（`N_t = 10K`）每组使用固定 `K ≥ 100` 个逻辑提交，大规模边界点（`N_t = 100K`）按预设受控配额 `K`（并在采数前固定记录）执行；所有组均采用最多 5 次追加尝试，退避为 `min(50 ms × 2^(r−1), 1000 ms)` 加 `[0, 50] ms` 固定种子抖动，r 从 1 计数。所有组使用同一规则，不在看到结果后调参。逻辑提交身份在 refresh/换幂等键后保持不变；同幂等键的网络重复轮询不算新尝试或新 Commit。运行到所有逻辑提交成功或终止，排空队列的时间计入总时长。

| 指标 | 计算口径 |
|---|---|
| REF_MOVED 率 | 最终 CAS 返回 REF_MOVED 次数 / 实际执行最终 CAS 次数；准备阶段拒绝另计 |
| 重试率 | 追加提交尝试数 / 全部提交尝试数；同时报告每逻辑提交平均追加次数 |
| 有效吞吐 | 成功且唯一的 Commit 数 / 从首个请求发出至全部逻辑提交终止的墙钟秒数 |
| 端到端延迟 | 从逻辑提交首次请求到成功或终止，含排队、候选生成、失败事务、refresh、退避和重算；成功与终止分别报 p50/p95 |
| 放大与失败 | 每成功 Commit 的候选计算/数据库写入量、CAS 等待/事务时间、OBJECT_CONFLICT 等终止率、重试耗尽率及饥饿情况 |

分母为零时记 N/A。成功、冲突终止、重试耗尽及其他失败数合计必须等于 K。Release 独立计时，索引异步资源消耗仍须记录。E2 继续检验原子性、幂等和零丢失；E1b 检验串行竞争点如何影响性能，不能从双工作区正确性测试推出多工作区高吞吐。

#### E1c：扁平清单与分块/层次化表示的立项判据

当前协议保持 Manifest v3。对照研究先将相同扁平 Manifest 表达为辅助分块/层次化查询原型，当前 `N_t = 1K/10K/100K`、请求子集比例 `q = 0.1%/1%/10%`、变化比例 `Δ_t/N_(t−1) = 0.1%/1%/10%`；分别测随机对象和病例集中选择，固定对象顺序、分块规则、块大小与缓存状态。原型构建成本计入冷路径，温热派生缓存查询单列。

| 指标 | 计时/计量范围 |
|---|---|
| 清单解析时间 | 元数据读取、解码/解析和规范字段校验分项计时 |
| 子集定位时间 | 给定已授权 object_id 集合到取得确切条目，不含医学文件下载；与授权耗时分开 |
| 读取放大 | 为 q 子集读取的元数据字节数 / 该子集条目字节数 |
| 增量更新成本 | 一次 Changeset 后表示重建/块更新的耗时、哈希字节和写入字节 |
| 完整性成本 | 全量重建 Manifest v3、摘要/成员一致性检查及完整证据获取的时间和字节，不能省略 |

辅助块自身的哈希和 `source_manifest_digest` 标签不能单独证明它是链上承诺的子集。冷启动独立验证者仍须取得完整规范 Manifest 并校验；只有已经验证的服务端/本地缓存才可用于后续定位。不能把暖缓存局部查询的耗时作为“新协议独立稀疏验证”的结果，也不能更改 Merkle v1 来取得更好的对照数据。

将以下值作为**实验前固定的研究立项阈值，而非已测结果或产品 SLA**：在 N_t=100K、q ≤ 1% 下，扁平清单解析和子集定位合计占导出元数据准备时间至少 30%，且请求 p95 至少 500 ms，才认定清单值得专门优化。原型还须同时满足：同条件定位中位耗时至少降低 50%，`Δ_t/N_(t−1) ≤ 1%` 时表示更新写入字节至少减少 50%，全量独立验证 p95 不恶化超过 20%，所有重建的 Manifest/子集结果 100% 一致。冷、热结果均披露，不能只选较好的一组。

各组至少 5 次独立运行，并按 §9 记录请求级样本。阈值若需因资源调整，必须在采数前记录新值与理由。达到瓶颈和收益阈值仅触发“另立协议提案及独立验证设计”，不自动批准 Manifest/Merkle 升级；未达到则继续采用扁平 v3，并把结论作为 future work 的取舍依据。

数据库成员表示依据 §15.1 的数据库容量、写入和查询实验单独决策。辅助分块按实际读取的目录字节和触达的所有块计量。即使变化对象很少，分散变化或随机子集仍可能触达大量块。

#### E1d：Merkle v1 与规范条目缓存的 L0 对照

仅改变实现，不改变排序、叶子字段、域分离、奇数复制、空树或 Manifest v3 字节。比较未修改的全量参考实现与 L0 缓存路径，按当前规模记录以下负载：

| 类别 | 输入与预期路径 | 应验证的边界 | B 类追加命中率 |
|---|---|---|---|
| A 成员不变 | 修改 Δ_t 个既有叶子，节点缓存命中后重算路径 | Merkle 哈希工作至多按 Δ_t·log N_t 增长；并行/缓存不免除完整 Manifest 扫描 | N/A |
| B 排序末尾纯追加 | 新 object_id 必须全部大于父快照最大 ID，一次批量追加 | 哈希工作按 Δ_t + log N_t 增长；“新上传文件”不自动等于排序末尾追加 | 末尾追加路径成功次数 / 真实纯新增提交次数；同时报告样本数和回退次数 |
| C 中间增删 | 靠前/中间插入、删除，包括让后续叶子位移的操作 | 回退全量重建；最坏线性退化是协议边界证据，不是失败 | 混合/删除不进入 B 分母，另报总体路径占比 |

B 的工作负载必须包括服务端 UUIDv7 单进程顺序生成、多进程同毫秒生成、时钟回拨、上传排队乱序提交，以及新旧对象混合导入。UUIDv7 只改善时间局部性，不能将命中率假设为 100%。暖父缓存不可用单列为缓存未命中；同时报告排序资格率（全部新 ID 大于父最大 ID 的纯新增提交占比）与最终 B 路径命中率。按实测 A/B/C/冷缓存权重报告混合负载总成本，不能将 B 的 O(Δ+log N) 外推为全部 Commit 或全部上传的复杂度。

正确性先覆盖 N=999/1000/1001（此处为更新前父规模，结果同时记录更新后 N_t），修改三个叶子 `[0, floor(N/2), N−1]`，包含末叶奇数复制；还覆盖空树、单叶、2 的幂边界、批量追加、混合变化、重复对象拒绝及父缓存身份不匹配。所有结果 root 逐字节一致率必须为 100%。补充向量见 [L0 向量](./fixtures/l0-v1/README.md)，Python 两种路径已经具备独立比较入口；C# 和 Rust 接入后都须读取同一向量，不以两段 Python 通过冒充跨语言通过。

性能阶段以 1K/10K/100K、各档变化比例和固定 Δ 两组测量：叶子/内部/空树 SHA-256 调用数、节点复用率、规范条目 JCS 次数、Manifest 扫描字节、CPU/墙钟、初始化与峰值内存。节点复用率定义为 `(目标树内部节点总数 − 本次重算内部节点数) / 目标树内部节点总数`，无内部节点时 N/A。缓存装载、校验、复制、序列化/持久化成本必须单列；不得把内存工作缓存的原位更新结果当成跨版本不可变缓存免费复制。

真实服务接入后另外测完整 Commit p95、数据库写入和 E1b 重试成本；当前只有算法核实验时该列必须记“未测”。冷构建、暖更新、无缓存全量重建分别报告。SHA 调用数降低约几十倍不等于相同比例的墙钟或 Commit 提速。条目缓存需验证拼接字节与原 JCS 完全一致，缓存键计算/读回成本不计入 Merkle 调用数，但必须计入总成本。

### E2：版本 Diff、Changeset 重放和恢复

构造具有已知标签的变化：

- 新增文件；
- 删除文件；
- 替换文件内容；
- 修改 DICOM 元数据；
- 修改 NIfTI 头信息；
- 修改标注与影像/标注成对更新；
- 字节不变的 metadata_snapshot、病例或角色修改；
- 暂存 A 后编辑 B、部分提交及剩余编辑；
- 两工作区并发、最终 CAS、无冲突 refresh、对象/路径冲突；
- 仅修改文件路径；
- 同时修改文件路径和内容；
- 从历史 Commit 创建新的 Workspace 或恢复草稿。

评价：

- `ADDED`、`DELETED`、`MODIFIED`、`MOVED`、`MOVED_AND_MODIFIED`、`UNCHANGED` 的 Precision、Recall 和 F1；
- 异常对象定位准确率；
- 恢复后文件 SHA-256 一致率；
- 恢复后 Manifest 文件条目一致率；
- 恢复后 Merkle Root 一致率；
- 新 Commit 是否根据新的 `commit_id` 和父版本关系重新计算 Manifest Digest，并可独立创建 Release Record。

增加完整 ObjectState 重放一致率、剩余编辑保留率、冲突零丢失率、幂等重复 Commit 数、恢复父节点正确率、失效标注拒绝率；固定 root/child/restore 例见 archive-v3。

恢复后的新旧 Manifest Digest 一致率**不作为指标**。由于 `commit_id` 和 `parent_commit_id` 参与 Manifest Digest，即使文件内容、文件条目和 Merkle Root 完全一致，新旧 Manifest Digest 也不要求相同。

### E3：Python、C# 与 Rust 摘要计算

场景：

- Python `hashlib` 参考基线（`PYTHON_HASHLIB`）；
- C# / `.NET 10` `Pipelines` + `Span<T>` 托管流式（`CSHARP_PIPELINES`）；
- Rust C ABI + Rayon 原生并行（`RUST_C_ABI_RAYON`，冷读使用单算法隔离入口 `benchmark_hash_files_single`）；
- SHA-256 正式算法（显式记录三语言 SHA-NI 硬件指令集状态）；
- BLAKE3 性能对比算法；
- 大文件和批量小文件；
- 冷读（按单算法独立执行并做显式缓存隔离/独立副本）和热读；
- 另对真实样片（`datasets/` 内 `remind`/`ct-org`/`brats`/`lidc`）与合成黄金样本校验 `.NET 10`（`fo-dicom`/NIfTI 头读取）与 Python（`pydicom`/`nibabel`）的 `semantic_metadata_digest` 逐字节一致性。

评价：

- 文件/秒；
- MB/s；
- I/O 耗时；
- 哈希耗时；
- 总耗时；
- CPU 使用率和 CPU 时间；
- 内存峰值；
- p50、p95 耗时。

### E4：区块链存证、故障恢复和篡改检测

Changeset 经 Manifest v4 的 `changeset_digest` 与 ReleaseCommitment 绑定。以链上或可信后代摘要为外部参照，完整验证包括原始证据获取、父链校验和重放。只比较同库副本不能提供外部参照。验证器使用离线证据包或授权下载，不读取业务数据库或派生索引来补全 ObjectState。操作者记录不可篡改与身份真实性分开评价，机构钱包不能证明个人签名。

普通 Release 按 D-066 仅复核当前文件、候选摘要及本次 Changeset，不执行根至目标重放；这里的完整历史验证是独立任务。Release 成功不能代替独立验证 PASS。两条路径分别计量，保留相同冻结值只比对不回写的 D-035 规则。

故障场景：

- 正常 Release；
- RPC 超时；
- Worker 重启；
- 重复提交同一 Commit；
- 数据库已记录但交易未确认；
- 交易已确认但回执处理失败。

证据可获取性场景：目标 Changeset 被删除/未同步、任一祖先 Changeset 或 Manifest 缺失、仅包描述对象存在、对象存储暂时不可达、历史证据无访问权限、离线包完整可用，以及从镜像恢复相同字节后重试。临时地址过期只刷新授权地址，不改变包摘要。缺失与不可访问的预期结果为 INCOMPLETE，而不是篡改命中或 PASS；在未取得对象时 actual 必须为空。

篡改场景：

- 文件内容；
- 文件大小；
- 文件路径；
- Manifest 条目；
- Changeset 条目及作者、说明、authored_at、恢复来源：分别测试单点篡改与重算全部链下副本；
- 数据库中的父 Commit 或文件数量；
- 链下摘要记录。
- 证据包描述对象、错误的父链节点、替换的祖先对象，以及“包摘要自洽但与链上 Manifest 不一致”的整包替换。

评价：

- 最终状态正确率；
- 重复存证数量；
- 故障恢复时间；
- Commit 到 Release 的发布延迟；
- `PENDING` 状态持续时间；
- 文件级检测率；
- Manifest 级检测率；
- Merkle 级检测率；
- ReleaseCommitment 检测率；
- 链上对账检测率；
- 误报率；
- 异常定位准确率。

另报证据完整可获取率（完整读取全部包依赖的次数 / 证据获取尝试数）、缺失/不可达/无权限识别率、独立重放成功率和证据修复后的复核恢复时间。独立重放成功率以可获取、未篡改的合法包为分母；篡改检测率以对应层已注入且实际可读取的篡改样本为分母，无法读取的样本单列覆盖率，不能作为检测成功。FULL 与 EVIDENCE_REPLAY 分开统计，并测试证据可重放但当前医学文件损坏时二者结论不同。

成本组采用交叉轴 `(N_t, H)` 矩阵控制存储与时间开销（避免 `N_t = 100K` 下单份约 40 MB 清单在 `H = 100` 形成约 4 GB 离线包后乘以多组重复产生存储爆炸）：固定 B、变化比例和缓存条件，**深度轴**在 `N_t = 1K/10K` 上完整覆盖 `H = 1/10/100`（每组 ≥5 次独立运行），**规模轴**在 `H = 1/10` 上完整覆盖 `N_t = 1K/10K/100K`（每组 ≥5 次独立运行，保持三档规模的斜率、R²、残差检验与 CPU/I/O 拆分）；`N_t = 100K × H = 100` 作为单次或固定预算的边界压力测试（记录确切耗时、包字节量、峰值内存与冷构建延迟，不做全笛卡尔重复）。记录全部 N_t 与 ΣΔ，并按 §9.2 拟合斜率/R²。分别测量：① Release 当前文件读字节与 I/O、哈希 CPU、清单/Changeset CPU、链上等待；② 从根状态应用核与逐版完整清单/元数据/Merkle 核验；③ 在线描述字节、引用原文的唯一字节、离线完整包字节；④ 包构建、下载、校验、重放及峰值内存；⑤ 首次实验登记因 lazy 未命中而等待的时间、失败率，以及已构建包的重新登记检查时间。包包含 H+1 份 Manifest，不能只对 O(H) 描述对象计时后称为完整证据成本。

增加区分场景：当前版本及本次 Changeset 完整但远祖证据缺失时，普通 Release 可完成，随后独立历史验证为 INCOMPLETE，实验输入登记不成功；当前 Changeset 原像缺失时普通 Release 也必须失败。两种结果检验职责划分，不互相覆盖或把缺失记成篡改命中。

## 11. 数据规模和环境基线

| 规模 | 目的 | 矩阵执行口径 |
|---|---|---|
| 1K 文件 | 功能和正确性验证 | 全矩阵（覆盖全量 `H = 1/10/100` 与 `Δ` 档位，每组 ≥5 次运行） |
| 10K 文件 | 主要性能对比和论文主实验 | 全矩阵（覆盖 E1b `W = 1..16, K ≥ 100` 主并发扫描与 E1/E4 `H = 1/10/100`，每组 ≥5 次运行） |
| 100K 文件 | 大规模压力测试与规模轴拟合 | 交叉轴设计：E1/E1a/E4 覆盖 `H = 1/10`（≥5 次运行，保障 1K/10K/100K R² 与残差拟合）+ `100K × H = 100` 单次/预算边界压力测试；E1b 选取 `W = 1/4/16` 受控配额边界点；E3/E1d 完整覆盖 100K 算法与 I/O 拆分 |

需要分别控制文件数量和总字节数：使用公开脱敏医学影像进行业务验证，使用可控大小的测试文件补充大规模性能测试。

QBFT 论文实验计划使用四个验证节点。在约定网络条件下记录一个节点停机后的出块和锚定，并明确节点所属管理域。四个节点运行在同一主机时，实验证据限于该部署的协议配置与节点故障处理。

## 12. 实验追溯边界

每次实验输入必须保存以下不可变快照：

- `dataset_id`；
- `dataset_commit_id`；
- `changeset_id`；
- `changeset_digest`；
- `dataset_manifest_digest`；
- `dataset_merkle_root`；
- `release_commitment_digest`（创建输入时尚未成功 Release 则为 NULL）；
- `evidence_bundle_object_id` 与 `evidence_bundle_digest`，按 03 §10 固定完整版本证据包；
- `evidence_verification_id`，按 03 §11 固定登记时已完成且通过完整重放的验证记录，保留 scope、trust_basis 和观测时间；
- 实际使用的病例清单；
- 实际使用的影像和标注对象清单；
- `subset_manifest_digest`（按 [数据模型与版本规范第 11.1 节](./03-data-model-and-version-specification.md#111-实验子集-manifest-v1) 计算，不得使用对象清单拼接）；
- 数据预处理配置摘要；
- 代码版本 Commit ID。

这些值在实验输入创建时复制并冻结，不随数据集后续升级、Ref 移动或新的 Release 自动变化。创建输入前检查完整证据依赖可获取，后续复核重新检查并保存观测时间。需要链上追溯的实验必须使用已成功 Release 的 Commit，并保存非空 `release_commitment_digest`。证据包引用不改变 Subset Manifest v1 的字段或摘要。

可选医学科研扩展优先验证一次可重跑的加工过程。选取固定参数的确定性影像转换，固定输入 Commit、对象及状态摘要，记录输出对象及状态摘要。使用现有实验输入、运行与产物契约记录执行身份、环境和适用的种子，并归档可按固定身份取回的配置原文、代码版本及容器镜像。记录与版本的关联应确定单向绑定顺序，避免处理记录与输出清单互相引用摘要（参见 [决策 D-082/D-083](./05-decision-log.md) 与 [数据模型](./03-data-model-and-version-specification.md)）。

验收由独立环境取回材料并重跑，比较输出摘要，另设配置缺失、执行失败和普通外部导入用例，分别报告失败原因和来源验证范围。需要跨工具交换时，可从关系记录导出 PROV-O 的 Entity、Activity、Agent 及其使用和生成关系。若选用同一实验、同一 Commit 的多个子集或预处理配置作为对照，应在详细设计中先明确实验输入身份及幂等语义。[W3C PROV-O](https://www.w3.org/TR/prov-o/) · [实验输入唯一约束](./contracts/greenfield-baseline.sql)

## 13. 威胁模型和研究边界

完整补充见[威胁模型、相关工作与论文证据矩阵](./08-threat-model-and-related-work.md)：数据库+发布私钥部分妥协、签名日志/TSA/透明日志对照、DVC/DataLad/git-annex/Quilt/XNAT文献以及三个贡献对应的E实验/图表/边界。本研究定位为多机构审计机制设计与原型验证，首版单机构仿真；单机构仅需时间证明时TSA是合理替代。

区块链能够帮助发现链下记录与可信发布承诺之间的不一致，但不能保证所有参与方都诚实，也不能防止所有验证节点及其密钥同时被控制。系统不证明最初导入数据本身没有错误，只证明发布后的对象与当前验证对象是否一致。

论文需要明确：

- 访问控制和密钥管理不等同于数据内容真实性；
- 四节点同机部署不代表真实跨机构容灾；
- 链上摘要不包含患者身份和医学影像内容；
- 对象存储、数据库和链节点的可用性仍需要独立运维保障。
- 链上摘要能检验取得的原文，不能保证证据永远可得；证据包不证明最初数据、作者身份或医学语义真实。

## 14. 测试计划

### 14.1 单元测试

- Manifest 字段校验和路径规范化；
- JCS 序列化和 Manifest Digest；
- Merkle v1 叶子、空树、单叶、奇数节点和重复对象拒绝；
- ReleaseCommitment 编码、UUID 零扩展、根父版本双表达、算法标识和 publisher 地址规范化，并与 `fixtures/archive-v3/commitment-v3-test-vectors.json` 逐字段一致；
- Manifest v3、Changeset v1 与子集 Manifest v1 的测试向量重建，含 `metadata_digest`、`semantic_metadata_digest`、`manifest_digest`、`merkle_root` 和 `subset_manifest_digest`；
- Manifest 字段来源、元数据快照摘要和 DICOM/NIfTI 白名单语义摘要；
- Workspace 变化折叠和 Staging 选择；
- 版本差异分类；
- Dataset Ref 乐观并发和 `REF_MOVED`。
- 递归索引的全量/增量结果与摘要一致，病例变更同时覆盖旧、新病例，根/非根父索引约束及构建器升级；
- 证据包确定性、按摘要取回、根到目标完整重放、丢失/篡改祖先及验证 scope，缺失时不得伪填 actual。
- 同一合法证据分别使用 EVIDENCE_REPLAY/FULL，两者都写入相同且非空的 manifest_digest_actual、changeset_digest_actual、merkle_root_actual；只损坏当前目标文件时，EVIDENCE_REPLAY 可通过、FULL 必须报告文件不匹配，共同证据 actual 仍保持相同。缺失或未完成计算的记录不得伪填 actual。
- 实验登记拒绝不存在/错误 Commit/错误包的验证引用，以及非 PASS、未重放、不可获取、未完成或信任依据不符的记录；完成记录和输入引用不可改写，重验追加新 ID。Release 局部复核不产生 FULL/EVIDENCE_REPLAY 记录。数据库复合外键/触发器接入后分别执行这些验收，当前文档检查不代表数据库约束已实测。

### 14.2 跨语言一致性测试

- Python 参考实现读取 `docs/fixtures/archive-v1/merkle-v1-test-vectors.json`；
- C# 实现读取同一 JSON 文件；
- Rust C ABI 实现读取同一 JSON 文件；
- L0 额外读取 [增量 Merkle v1 向量](./fixtures/l0-v1/README.md)，对 A/B/C 三类负载要求增量与全量 root 逐位一致率 100%；JCS 缓存拼接必须与全量 Manifest 字节及摘要相同。当前仅有 Python 的独立增量实现与原全量实现对照，Rust 读取同一组向量后才可声称跨语言通过；
- 比较叶子哈希、每层节点哈希和根哈希；
- 打乱输入顺序后验证根哈希不变；
- 对非法字段和重复 `object_id` 验证两种实现都失败。

当前仓库尚未实现 C# 摘要核和 Rust C ABI 绑定；已有 Python/JavaScript/Rust 协议核验记录不能替代三语言目标实现的共同向量验收。

### 14.3 集成测试

- ASP.NET Core 与 PostgreSQL/EF Core/Npgsql；
- ASP.NET Core 与 MinIO 对象存储；
- ASP.NET Core 与 Orthanc/DICOMweb；
- C# Temporal Worker 与 Rust C ABI；
- Python `pydicom`/`nibabel` Activity 与 C# Worker 的 Task Queue；
- C# Signer/Nethereum 与 Besu 合约；
- Avalonia 桌面端、Next.js Web 端与同一 OpenAPI 业务主干；
- Outbox 事件到发布工作流的完整链路。

下表列出数据库冻结规则的回归场景。基线已有执行记录，后续迁移按相同语义复验。

| 场景 | 数据库层预期 |
|---|---|
| 完成验证并提交，再在新事务中直接 SQL 替换 report_object_id、修改摘要/status，或清空 completed_at；分别测试已被输入引用与尚未被引用的记录 | 全部被终态触发器拒绝，原行值不变 |
| 在新事务中直接删除已完成的 PASS 或失败终态记录 | 被拒绝，不能借未引用或失败状态删除已完成证据 |
| 对已完成记录的 verification_items 新增、修改、删除，或修改 verification_id 将差异项移入/移出该记录 | 全部被拒绝，原差异集合不变 |
| 两个会话并发执行差异项写入与验证定稿，覆盖两种获得父行锁的顺序 | 写入若先完成则纳入定稿；定稿若先完成则后续写入被拒绝，不出现终态后的差异变更 |
| 新建未完成记录，写入差异后首次定稿；随后用新 ID 重验 | 首次定稿与追加重验成功，原终态和原实验输入引用保持不变 |
| 使用运行角色尝试 TRUNCATE 或禁用冻结触发器 | 因权限不足被拒绝 |

复验时保留直接 SQL、数据库错误、事务边界及提交后的行值与差异集合。42 表绿地基线的 SQL 拒绝用例、G4 与 Ref 真实双会话锁序已由纯绿地原生验证器统一覆盖。[绿地原生验证器](./contracts/validation/run_native_postgres.py) · [纯净绿地原生验收](./reviews/2026-12-26-greenfield-native-pg.json)

### 14.4 工作流和故障测试

- Activity 执行中 Worker 重启；
- RPC 超时和节点暂时不可用；
- 交易提交后回执查询失败；
- 数据库提交后 Outbox 发送延迟；
- 链上已确认但数据库更新失败；
- 同一个幂等键并发提交；
- Commit 已完成但 Besu 不可用时仍可读取和验证完整快照；
- 同一 Commit 的 Release 重试复用原 ReleaseCommitment；
- Release 复核失败进入 `FAILED` 后，以新的 `Idempotency-Key` 对同一 Commit 重新发起，生成新的请求与记录，旧 `FAILED` 行保留；已有非 `FAILED` 请求时再次发起返回 `409`；
- Release 重算文件、Manifest 或 Merkle 摘要不一致时不提交交易，也不改写 Commit；
- 恢复后文件 SHA-256、文件条目和 Merkle Root 一致，但新 Commit 的 Manifest Digest 按新版本身份重新计算；
- Dataset Ref 被其他 Workspace 推进时保留原 Workspace 和 Staging。
- 父派生缓存缺失/损坏时可重建，索引故障不影响已提交快照；
- Release 遇到当前必需原像缺失时阻止成功；远祖证据缺失阻止独立历史验证和实验输入登记，但不阻止普通 Release；恢复相同字节后分别重新核验。

### 14.5 端到端验收测试

```text
导入 DICOM/NIfTI
  → 创建逻辑对象和 File Object
  → 创建 Workspace
  → 生成并选择 Changeset
  → 创建 Dataset Commit
  → 创建 Release 并确认链上交易
  → 查询 Manifest、Merkle Root 和 Commitment
  → 桌面端离线核验或 Web 审阅同一 Commit
  → 通过 OHIF/NiiVue 进行研究级影像检视
  → 篡改文件或元数据
  → 执行验证并定位异常
  → 从历史 Commit 恢复新 Workspace
```

### 14.6 测试证据

每个实验或测试场景至少保留：

- 输入数据清单；
- 规范版本；
- 代码 Commit ID；
- Docker 镜像摘要；
- 配置和随机种子；
- 原始日志；
- 汇总结果；
- 失败原因和重试记录。
- 固定输入的证据包摘要及获取/重放记录；E1b 另保留逻辑提交与每次尝试的关联、CAS 分母、终止状态和计时，E1c 保留采数前阈值及冷/热口径。

## 15. 当前仍需讨论的事项

以下内容不再影响当前研究主线，但需要在详细设计或实验前冻结：

- NIfTI 语义差异是否进入首轮论文主实验；
- 是否保存全部 Merkle proof，还是按需重建；
- 四个 QBFT 节点是否分布到多台主机；
- 多机构发布审批、门限签名与联邦存储按各自的授权、密钥与可用性条件后续立项。
- 已分化分支的产物复用先考虑人工选择来源 Commit、检验对象或标注绑定并审核，再由目标 Workspace 形成单父提交。可用“病例已排除但新增标注”和“对象 ID 未变但影像重新配准”评估错误自动接纳率、应复核用例检出率及原始标注可取回率。双父合并另评估父摘要、重放和证据包的协议影响。

## 15.1 分支实验补充

P1 增加单 main、多用途分支分散写入、同用途分支集中写入三组。保持总逻辑请求量、对象规模、并发度、硬件、连接池和缓存口径一致，分别记录每个 Ref 的 REF_MOVED 率、p50/p95/p99、成功率、重试耗尽率与最老等待时间。只创建 Ref 的组单独统计 Ref、创建请求和审计元数据，不把共享祖先成员行重复计算。分支组之间不宣称把多个独立成果合并成同一快照。

容量组固定新增 Commit 总数和各版成员规模，比较单线与多分支分布。另设每分支提交数固定但分支数增加的组，衡量总工作量增长。共同祖先按 `commit_id` 去重。分别记录两张成员表行数、堆表/索引/TOAST 实占字节、规范清单与 Changeset 字节、唯一文件字节、WAL 和临时峰值。对照同时控制文件复用率、变化比例和历史深度。按 §9 采集尾延迟样本，样本不足时优先报告 p50/p95 和原始分布。

采数前分别固定容量、数据库写入及提交尾延迟预算。只有完整成员映射实测超预算且定位为瓶颈时，才拟定成员分桶共享或差量检查点原型。原型须重建任意历史 Commit，并复核路径唯一性、标注绑定、提交原子性及历史摘要一致性。规范 Manifest 物化的成本继续单列。若瓶颈出现在导出定位，按 E1c 的辅助分块判据处理（参见 [决策 D-083](./05-decision-log.md)）。

## 15.2 可选的文件读回抽样审计

从可信发布根对应的固定、有序成员总体中，使用发布后产生、事先不可预测且事后可复算的挑战等概率无放回抽取条目。审计方读回样本文件并重算 SHA-256，按 Merkle v1 校验规范叶和包含路径。已缓存摘要和路径只提供成员包含证据。报告记录目标 Commit、发布根、挑战来源、样本位置和每项读取结果。正式 Release、EVIDENCE_REPLAY、FULL 与实验输入登记沿用各自的现行证据要求，抽样形成独立研究报告。[Merkle v1 技术规范](./06-merkle-tree-specification.md) · [Merkle 包含证明定义](https://www.rfc-editor.org/rfc/rfc9162.html#section-2.1.3)

设固定总体为 `N`，抽样前已存在 `m` 个可识别的损坏对象，抽取 `k` 个时至少检出一个的概率为 `1 − C(N−m,k)/C(N,k)`。例如 `N = 1,000,000` 时，`m = 10,000` 需抽 688 个才能达到 99.9% 的检出概率，`m = 1` 则需抽 999,000 个。结果按条件检出概率表述，并呈现缺失、不可达和内容错误各自的观察结果。[超几何分布](https://stat.ethz.ch/R-manual/R-devel/library/stats/html/Hypergeometric.html)

使用同一可信快照作抽样读回与全量文件读回的对照，另列 FULL 的历史证据重放开销。控制成员数、文件总字节与大小分布、损坏比例、损坏分布、存储路径和冷热缓存，使用固定种子的故障集合及独立重复挑战，对照理论检出率与实测频率。分别报告样本实际读取字节、网络传输、路径生成与验证、冷建树及全程耗时。已有树时 `O(k log N)` 仅计路径校验计算。

## 16. 当前冻结的低层基础

1. 版本不可变，恢复通过创建新版本完成；
2. 文件内容和完整 Manifest 保存在链下；
3. 正式存证固定使用 SHA-256；
4. BLAKE3 只作为性能研究算法；
5. 对象使用稳定 `object_id`。Manifest v4 按病例引用分片，分片内的文件条目按 `object_id` 排序。扁平对照 v3 按全局 `object_id` 排序。
6. 字节级完整性和医学语义差异分开；
7. 链上保存 ReleaseCommitment 和必要摘要；
8. 发布采用 Transactional Outbox、Temporal 和幂等业务键；
9. Commit 阶段冻结 Manifest Digest 和 Merkle Root，Release 只复核并在通过后生成承诺；
10. 首版使用机构级发布钱包，链下记录实际操作者；
11. ReleaseCommitment 的 JCS 与链上编码转换规则固定；
12. 实验记录绑定确切版本、Changeset 及其摘要、版本/发布摘要、不可变证据包、病例范围和实验子集摘要；
13. 恢复一致性比较文件、文件条目和 Merkle Root，不要求新旧 Manifest Digest 相同。

## 17. Git 与 Scion 对照及本项目取舍

Git 使用内容寻址对象表达快照、复用未变化内容，引用更新可核对预期旧值。Scion 的公开说明采用服务端 Changeset，以父节点的同类值递归计算派生数据，可主动或按需构建，客户端不依赖其内部表示；创建 Changeset 不移动 ref，ref 更新是独立的单行 CAS。Anthropic 明确表示 Scion 不适合作为通用 Git 替代品，其设计面向极大规模 monorepo 和特殊工作负载。[Scion 官方说明](https://www.anthropic.com/research/redesigning-source-control)

| 机制 | 本项目采用 | 边界 |
|---|---|---|
| 不可变对象/快照 | SHA-256 文件复用、稳定逻辑身份、完整 Manifest | Git 快照不能等同全量文件复制 |
| 增量变化 | 完整前后 ObjectState、确定性重放 | 完整清单/规范化仍含 O(N) 工作 |
| 递归派生数据（借鉴） | 父历史索引 + 本次 Changeset → 新索引，绑定父/载荷摘要；主动异步或按需构建 | 仅对象/病例历史先采用；全量恢复与长链查询成本另测，不是可信状态源 |
| 创建准备与推进分离（借鉴阶段划分） | 候选计算在最终事务外，finish 执行 CAS | prepare 产物还不是已创建的可见 Commit；没有照搬 Scion 的独立创建语义 |
| 可见 Commit 与目标 Ref 同事务提交 | 使完整 Commit、接受请求、目标 Ref 推进和审计同时可见 | 同一 Ref 的推进存在串行竞争；E1b 对照同 Ref 集中写和跨 Ref 分散写 |
| 按需/稀疏获取与零信任缓存（D-090 扩展） | 固定 Commit、`views:resolve` 临床语义稀疏视图、冻结子集 Manifest v1、`ProofCarryingDataset` 边读边校验与三层零信任 CAS 缓存（本机 → LAN → MinIO） | 扁平 Manifest 冷解析仍全量；所有缓存命中须经授权短链 + 本地 SHA-256 复核；E1c/E1e 分别衡量冷清单与懒加载命中收益 |
| 病例级轻量抽检证明与病例分片树（D-090 + D-091） | 正式协议升级为病例分片双层 `Manifest v4 (4.0)` + `CaseShard v1` + `Merkle v2 (2.0)`（`0x03` 上层分片域分离），100K 顶层清单 ~25 KB、删除/插入结构共享 $O(\Delta_{\text{cases}} + \log C)$，`proofs/merkle` 导出单叶 ~544 B / 整病例 ~224 B 两级包含证明 | `archive-v3` 扁平 `Manifest v3` + `Merkle v1` 原样保留作为 E1c/E1d 同硬件对照基线，量化分片收益与全量验证差异 |
| 机器吞吐写入与语义审阅（借鉴 Scion/Antique，D-090） | `workspace_changes` 记录 `actor_kind`/`source_layer`/`provenance_meta`，`StagingPreview` 按病例/序列/异常桶折叠 100K 变更 | 协作元数据不进入冻结 Manifest/Changeset；最终 Commit 仍由人类或授权规则显式提交 |
| 医学领域防泄露与合规反演（D-090 原创扩展） | `splits:validate` 跨划分零病例/零物理像素重叠门禁（`409 SUBJECT_SPLIT_LEAKAGE`）；`blast-radius` 反向血缘图与 `redaction-workspace` 一键合规清理重训 | 伦理撤回通过新 Commit + 受控 `PURGED` GC 处理后续版本，不破坏既有链上历史审计锚点 |
| 医学关联 | 标注绑定确切影像内容和语义摘要 | 不证明临床语义正确 |
| 可信发布 | Changeset → Manifest → ReleaseCommitment | 不证明初始数据真实性 |

**D-090 新增补充评测口径（E1e / E4b）**：
- **E1e（临床语义稀疏挂载与零信任三层 CAS 缓存）**：在 `prostatex-subset`（100K）与 `ct-org`/`brats` 混合工作负载下，对比“全量下载解包”与“`views:resolve` + `ProofCarryingDataset` + `mvm-cache-daemon`（冷态 / 本机热缓存 / 局域网缓存）”的就绪首帧时间（TTFB）、传输字节、实时 SHA-256 校验 CPU 开销及单字节缓存投毒检出率（目标 100% 阻断并自动回源）。
- **E4b（病例级 544 B Merkle 抽检与伦理撤回爆炸半径）**：在 `N_t = 1K/10K/100K` 上对比单病例 `proofs/merkle` 离线验真（证明体积、网络传输字节、毫秒级校验耗时）与全量 `FULL` 验证开销；在 `H = 10/100` 历史深度与 20+ 关联实验上实测 `blast-radius` 反向检索延迟与 `redaction-workspace` 端到端合规重训闭环。

Scion 的变化规模成本来自以变更记录取代提交中的完整 tree 指针等设计，不能从相似命名推导本项目整体 O(Δ)。本项目同时保存 Changeset、完整快照和完整 Manifest：内容寻址去重的贡献是减少重复存储，Rust 并行哈希的贡献需由 E3 验证计算收益，递归索引的贡献由 E1a 单独检验。O(N) 清单处理是为可验证性和直接恢复付出的代价，不使用“借鉴 Scion 提升提交效率”作为未经测量的结论。

资料：[Git objects](https://git-scm.com/book/en/v2/Git-Internals-Git-Objects)、[Git snapshots](https://git-scm.com/book/en/v2/Getting-Started-What-is-Git%3F)、[git-update-ref](https://git-scm.com/docs/git-update-ref)、[Scion 官方说明](https://www.anthropic.com/research/redesigning-source-control)（2026-10-13 发布、10-15 更新，2026-11-09 查阅）。论文采用 research canonical URL；页面栏目为 Engineering，engineering 路径为别名，栏目名称不能用来改写引用路径。表中采用方案及实验阈值为本项目设计取舍，不是 Scion 的结论。

## 18. 当前验证范围

工程阶段的证据见[分阶段核验索引](./reviews/README.md)。下列日期对应开工前的协议与原型验收，系统级结果从[研究实验索引](./reviews/stage3/README.md)查阅。

- 2026-12-26（D-091 病例分片双层 `Manifest v4` + `CaseShard v1` + `Merkle v2` 协议升级）：经用户明确批准升级清单与 Merkle 协议（保留 `Changeset v1`/`ObjectState v1`/`Subset Manifest v1`、42 表总数与合约 12 参数 ABI 形状不变，保留 `archive-v1/v2/v3` 与 `l0-v1` 作扁平基线对照）；落地 `docs/reference/manifest_v4.py`（6/6 PASS）、`docs/fixtures/archive-v4/`（68/68 PASS）、Rust 原生核与 C ABI `mvm_merkle_v2_root_from_shards`/`mvm_verify_merkle_v2_proof`（`cargo test --locked` 12/12 PASS）、`AnchorRegistry.sol` 成对 `(0x0400,0x0200)|(0x0300,0x0100)` 校验（Foundry v1.11.0 + Solc 0.8.28 **15/15 PASS**）、42 表 `greenfield-baseline.sql` 分片列与成对约束（原生 PG 16.6 全量 + D-091 专项全 PASS），以及 OpenAPI **59 paths / 69 operations / 117 schemas / 35 error codes**（含 `/commits/{commit_id}/shards`）实跑校验与前端 TypeScript 类型检查全通过。
- 2026-12-26（D-090 Git+Scion 融合增强与全栈工具链/合约闭环）：在五段冻结协议与 42 表物理表总数零改动前提下，将临床语义稀疏虚拟挂载（`views:resolve`）、病例级 544 B Merkle 抽检（`MERKLE_TREE` 派生索引 + `proofs/merkle`）、人机双轨 WAL 与 Antique 风格语义异常折叠审阅（`workspace_changes.actor_kind`/`source_layer`/`provenance_meta` + `StagingPreview.semantic_triage`）、防病人/像素泄露门禁（`splits:validate` + `409 SUBJECT_SPLIT_LEAKAGE` + `StageRequest.source_layers`）、病例撤回爆炸半径反演与一键合规清理工作区（`blast-radius` + `redaction-workspace`）及零信任三层 CAS 缓存拓扑全部纳入契约与研究方案；OpenAPI 3.1 升级至 **58 paths / 68 operations / 115 schemas / 35 error codes** 并通过未打桩 `validate_contracts.py`（含 `openapi-spec-validator 0.9.0` 元模式校验）与 `apps/web` TypeScript 类型生成/检查；`greenfield-baseline.sql` 经隔离原生 PostgreSQL 16.6 验证全部 42 表结构及 D-090 新增列/索引/`MERKLE_TREE` 触发器分支；宿主机补齐 Python 3.12、Node、.NET 10 NuGet 缓存、嵌入式 PG 16.6 与 **Foundry v1.11.0 + Solc 0.8.28**（`preflight-check.ps1` `PASS=12, MISSING=0, FAIL=0`），修复测试文件 3 处既有问题后 `packages/contracts/` **14/14 Foundry 测试全部通过**（含 256 轮 fuzz 与 64×32 轮 invariant）；三语言协议核 163/163 PASS、`crates/hash-engine` 11/11 PASS、`oidc-mock` 6/6 PASS。
- 2026-12-26（D-089 100K 批量契约、质检隔离门禁、绿地 SQL 晚锁/GC 与跨语言细则收口）：清理 `prostatex-subset` 中残留的 256 个 `s5cmd` 临时碎片（精确保留 100,633 个 `.dcm`、0 字节文件为 0）；将 `ProstateX` 科学计数法 `IOP`（实测 `2.003351e-010`）、NIfTI `datatype` 整数码→规范小写映射表、`BraTS2021_00012` `sform/qform` 优先级仿射校验与 `ct-org` `scl_slope` 渲染补入跨语言与双端规范；OpenAPI 3.1 升级至 **53 paths / 63 operations / 93 schemas / 34 error codes**（新增 `objects:batch-register`、`changes:batch`、`staging:unstage-batch`、`StageRequest.stage_all`、`409 FILE_QUARANTINED`，并修复 `ChainTransaction.tx_hash` 可空性）；`greenfield-baseline.sql` 保持 42 表结构不变，新增语句级 `READY` 门禁、`PURGED` 受控 GC 终态、`evidence_build_jobs_one_active` 防重索引与 100K 晚锁 `dataset_refs` 提交序，并在隔离 PostgreSQL 16（`mvm_runtime`）实测 12 项正向/拒绝用例全部 PASS；Rust `crates/hash-engine/` 修复 Windows `\\?\` 词法相对段规整（`cargo test --locked` 11/11 PASS）；五段冻结协议与 `archive-v1/v2/v3` 向量零改动（注：OpenAPI 63/63 覆盖、34/34 错误码与 JSON Schema 断言已全部通过，`openapi_spec_validator` 元模式核验待补装依赖后复跑）。
- 2026-12-26（D-088 补充：`PROSTATEx` 100K 纯真实临床基线与 `SEG` 脱敏兼容）：在原有 6 个子集基础上引入 NCI IDC v26 `prostatex` 111 例完整患者（`prostatex-subset`，`100,633` 个 100% 唯一 SHA-256 真实 DICOM、`4.59 GiB`、均值约 `47.8 KiB/文件`、0 解析错误），使 `datasets/` 7 个主子集 + 1 个冒烟子集总计达到 **136 病例、104,835 个真实 DICOM/NIfTI 文件、6.66 GiB、12 个辅助文件（0 解析错误）**，在 `< 10 GiB` 本地约束内**直接以 100% 真实人类临床影像覆盖 `N_t = 1K / 10K / 100K` 规模轴与冷读实验**，并与 `~540 KiB` CT 切片子集形成真实临床跨 `B` 对照（§9 受控合成样本仅保留作可选极值对比）；同步在 `tcia-idc-ps315-v1` 中固化对上游 `dcmqi/QIICR` 衍生 `SEG` 缺失可选 `(0012,0062) PatientIdentityRemoved` 标签（实测 `PROSTATEx` 120 份 + `LIDC`/`HCC`/`Lung-PET-CT` 41 份）的合规放行细则。
- 2026-12-25（D-088 真实医学影像子集接入细则）：已完成 `datasets/` 首批 6 个公开医学影像子集 + 1 个冒烟子集（25 病例、4,202 个真实 DICOM/NIfTI 文件、2.07 GiB）的全量头解析与引用校验（0 解析错误），确立 `lidc-idri-smoke` vs `lidc-idri-subset`（77 文件 100% SHA-256 重合）跨数据集零泄露预检/物理去重验证，以及 C#/Python 语义提取真实黄金样片；`brats-subset` 遵循 `CC BY-NC-SA 4.0` 科研署名与非商业边界。
- 2026-12-25（D-087 五语协同终局优化与契约闭环）：全栈升级至 `.NET 10 (LTS)`，确立同步头解析（.NET 10 `fo-dicom`/NIfTI 头读取保 `201`）+ 异步深度质检（Python Worker `mvm-imaging-qc`/`mvm-research-pipeline`）两级流水线；OpenAPI 3.1 扩展并校验至 **50 paths / 60 operations / 86 schemas / 33 error codes**（新增数据集作用域 `POST /datasets/{dataset_id}/files/preflight`）；`crates/hash-engine/` 新增线程本地 64 KiB 缓冲、线程池复用、单算法隔离基准 `benchmark_hash_files_single`、流式 `MerkleV1Builder`、稳定 C ABI（`src/ffi.rs`）与 Windows 长路径回退；Docker Compose 收紧 Temporal 独立数据库/角色与 MinIO 受限应用 IAM 账号、补 `.dockerignore` 并更新 `preflight-check.ps1` 检测 `.NET 10 LTS`。五段冻结协议与 `archive-v1/v2/v3` 向量零改动。
- 2026-11-27（D-085 实施前收口与 Stage 0 就绪）：在隔离原生 PostgreSQL 16.6 验证 `mvm_001 → mvm_004` 升级（37 → 42 表）、45 项 `pre/%` 拒绝校验、全新 42 表 `greenfield-baseline.sql` 建库（0 条 `NOT VALID`）、批量 `COPY` 语句级转换表触发器与 ORM/Alembic 切片；历史 OpenAPI 3.1（49/59/82/33）与 `services/oidc-mock/` 6/6 测试通过；`packages/contracts/` 已实现含构造发布者白名单的 `AnchorRegistry.sol` 与 14 项 Foundry 测试（宿主机未安装 `forge`，待安装或通过 Docker Foundry 执行）。真实 HTTP 服务、Temporal 工作流、Besu 四节点 QBFT 链上发布及 1K/10K/100K 端到端系统实验仍待工程实施后实测。
- 2026-11-19 工程实施前修复了两个分支迁移错误及恢复驱动的字段偏差。35 项参考测试、110 项 v3 向量检查和 3 项恢复请求契约测试通过。原生 PostgreSQL 16.6 已在隔离库覆盖建库、双会话锁竞争及恢复契约验证（现行纯绿地基线见[纯净绿地原生验收](./reviews/2026-12-26-greenfield-native-pg.json)）。
- 2026-11-13 基线记录了原生 PostgreSQL 的 54 项 SQL 检查和 G4 验证定稿锁竞争；三语言协议核另有 163 项比对（相关结论已并入[核验基线索引](./reviews/README.md)与[研究决策记录](./05-decision-log.md)）。
- L0 已有合成 1K/10K/100K 算法核测量。递归历史索引构建、证据包服务、真实 Commit/Release 性能和 E1a—E1c/E4 补充仍待工程实现后实测（可执行测试与测量脚本见[L0 加速测试](./reference/test_l0_acceleration.py)与[L0 合成基准](./reference/run_l0_benchmark.py)）。
