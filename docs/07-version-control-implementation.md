# 版本控制改进实施记录

- 日期：2026-12-28
- 本次基线（D-091 现行）：**Manifest v4 + CaseShard v1 + Merkle v2**、Changeset v1、ObjectState v1、Subset Manifest v1（扁平 Manifest v3 / Merkle v1 原样保留作论文对照基线）
- 字段与行为唯一契约：[03 数据模型与版本规范](./03-data-model-and-version-specification.md)
- 当前目标架构：D-086—D-091 五语协同、双端互补（`.NET 10 LTS`）+ Git+Scion 六项扩展 + 病例分片双层 Manifest v4/Merkle v2；业务系统尚未开工

本记录保留历史实施过程，并以 D-091 作为当前基线。现有仓库仍处于 Stage 0 契约、参考资产和工程脚手架阶段，真实数据库业务写入、HTTP API、Temporal、影像导入、Signer 和链上发布尚未形成完整业务闭环。

## 2026-12-28 开工前基线与第一步

### 已具备

- D-091 正式协议及 `archive-v4`、`archive-v3` 对照向量。
- 42 表 `greenfield-baseline.sql`、Signer SQLite WAL DDL、OpenAPI 3.1、Activity/影像接入契约。
- Python 参考实现、Rust C ABI、Foundry 合约测试、隔离 PostgreSQL 验收和环境预检入口。
- 真实脱敏医学影像子集及其来源、容量和空间边界说明，见 [`datasets/README.md`](../datasets/README.md)。

### 第一项实施交付

先在 `src/MedProvenance.Api` 建立 `.NET 10` 最小可运行主干，接入认证边界、健康检查和 SQL-First 数据访问。随后按契约顺序接入对象注册、Workspace/Commit、验证任务和 Outbox，再连接 C# Worker、Python 影像质检 Worker、Signer、对象存储和 Besu。

### 开工前复核

```powershell
pwsh -NoProfile -File infra/scripts/stage0-check.ps1 -Strict -Full -NativePostgres
```

隔离 PostgreSQL 16.6 复核和完整 E2E 运行需要按 [`docs/contracts/README.md`](./contracts/README.md) 配置测试依赖。未部署的 API、Temporal、Signer、Besu 和真实数据导入不能标记为已通过，只能记录为待实施或未验证。

## 改动与验证对应

| 改进 | 已落地内容 | 证据位置 |
|---|---|---|
| 完整重放 | ObjectState 含完整元数据、病例、角色、格式；Changeset 保存完整前后状态；纯元数据修改纳入差异 | 03 §4.12、§12.1；apply_changes、build_commit |
| 固定暂存 | 暂存 A 后编辑 B 时提交 A；部分提交和撤销编辑后保留剩余状态 | 03 §4.9、§12.3；Workspace/Repository 行为测试 |
| 并发与恢复 | 请求幂等、候选准备/最终 CAS；V3 恢复 V1 得到以 V3 为父的 V4；恢复工作区过期重建 | 02 §5.2；03 §4.21、§12.4；双线程及恢复测试 |
| 可信变化记录 | Changeset 摘要进入 Manifest v3；作者、时间、说明和恢复来源受绑定 | archive-v3；作者篡改及重算链下副本后仍对外部锚定失败测试 |
| 性能边界 | 明确完整快照含 O(N) 工作；批量写入、验证对象复用、按需读取、异步索引 | 02 §5.2.1；03 §12.5；04 E1 控制变量和指标 |
| 影像标注关联 | annotation_targets 固定影像身份、文件摘要与语义摘要；同快照校验 | 03 §12.2；内容变化、语义变化、缺失/重复目标测试 |
| 文档与实验 | 同步 01—06、README、fixtures 索引、决策记录；更新 36 表 ER；新增 Scion 对照 | D-053—D-060；04 §17；assets/er-model.stats.json |

## 可运行内容

仅依赖 Python 3.10+ 标准库，在项目根目录运行：

```powershell
python -I -B -X utf8 docs/reference/test_version_control.py
python -I -B -X utf8 docs/reference/test_manifest_v4.py
python -I -B -X utf8 docs/fixtures/archive-v4/verify_vectors.py
python -I -B -X utf8 docs/fixtures/archive-v3/verify_vectors.py
python -I -B -X utf8 docs/fixtures/archive-v1/verify_vectors.py
```

[version_control.py](./reference/version_control.py) 提供纯函数规范化、状态差异、重放、Manifest/Merkle 构建、承诺链输入校验，以及单进程 Workspace/Repository 原子更新模型。Commit 在仓库内保存为不可变字节，返回值是副本。参考仓库只管理一个数据集；传入摘要视为来自已验证 File Object 注册表。它不解析真实 DICOM/NIfTI、不校验实际文件字节、不承担身份认证。

Repository 的 prepare/finish 分阶段模拟候选准备和最终 CAS；线程锁只保证本进程测试原子性，不替代 PostgreSQL 的事务、唯一约束和崩溃恢复。暂存版本由值快照隔离；文档中的修订号、来源外键、请求任务持久化需要数据库适配层实现。API 的 202/轮询接口属于已确定设计，本次未创建 HTTP 端点。

JCS 实现限定于本项目允许的 JSON 类型：整数绝对值不超过 2^53−1，禁止浮点数与孤立代理项，对象键按 UTF-16 排序。路径要求 NFC，普通字符串不做隐式 Unicode 归一化。已有 v1/v2 校验器仅覆盖旧 ASCII 键样例，原样保留作历史证据，不能作为任意 JCS 输入的通用实现。

## 协议兼容

v2 已有 parent_manifest_digest；v3 新增 changeset_digest。ReleaseCommitment 的字段集合及 Solidity 接口形状不变，Manifest 版本编码改为 0x0300（768）；Merkle 仍为 0x0100（256）。子集仍为六字段 v1。新标注目标进入 metadata_snapshot，改变相应内容摘要是预期结果。

archive-v1 与 archive-v2 的原始文件不修改。新 v3 向量包含 root、child、restore；restore 的文件条目和 Merkle Root 与 root 相同，父节点为 child，Manifest Digest 不同。校验器不重建期望值；候选生成器只能写入尚无向量文件的新目录。

## 后续工程接入

工程启动后先依据 03 与 `greenfield-baseline.sql`（SQL-First 原生 SQL 迁移）建立数据库与约束，在 ASP.NET Core 10 / Npgsql（`NpgsqlBinaryImporter` 批量 `COPY`）+ 无追踪 EF Core 10 主干中实现 Commit 请求持久化、冻结输入、任务恢复及最终原子事务；随后接入认证、READY 文件注册表、数据集作用域秒传预检、MinIO、同步快速头解析与 Release 复核。新增临时上传与失败候选对象的回收必须只处理没有活跃请求/历史版本引用的对象，不能删除成功版本引用的物理内容。

上线验收仍需：PostgreSQL 多进程竞争与故障回滚、C# Temporal Worker 中断恢复、真实文件读回与权限、Rust C ABI/Python/C# 一致性、C# Signer/Solidity/Besu 发布和 1K/10K/100K 性能实验。共享树/分块 Manifest 后置，不在本次参考实现中宣称获得增量复杂度收益。

现行协议分段哈希与绿地原生验收基线见 [核验基线索引](./reviews/README.md)。

## 2026-12-22 / 2026-12-25 D-086 & D-087 目标架构迁移与终局修缮说明

本节只描述工程启动后的迁移目标及 Stage 0 契约/算力核/基建修缮，不把现有脚手架写成目标业务系统已完成：

- **业务主干（`.NET 10 LTS` + SQL-First 双轨持久层）**：业务规则、权限、事务、状态机、幂等、审计以及同步快速影像头提取（`fo-dicom` + 轻量 C# NIfTI 头解析，保 `201` 契约）由 ASP.NET Core 10 主干在纯净绿地 `src/` 中直接实施；`greenfield-baseline.sql` 为唯一 DDL 真源，100K 成员写入与 Ref CAS 走 Npgsql `NpgsqlBinaryImporter`（`COPY`）。
- **跨语言工作流（双队列分工）**：C# Temporal Worker（`mvm-default`）负责发布、独立验证、证据包、导出、派生索引、Outbox、Signer 调用和 Besu 回执对账；独立 Python Temporal Worker（`mvm-imaging-qc` / `mvm-research-pipeline`）承担 `pydicom` 像素级烧录文字/PHI 扫描、复杂传输语法校验、`nibabel`/`SimpleITK` 3D 空间对齐检查及 `MONAI` 确定性加工，并与 `.NET 10` 同步解析通过黄金样本校验 `semantic_metadata_digest` 100% 一致。
- **数据集作用域秒传预检**：OpenAPI 3.1 升级至 **50 paths / 60 ops / 86 schemas / 33 errors**，新增 `POST /datasets/{dataset_id}/files/preflight`（仅查当前数据集授权域，绝不探测全局 `file_objects`）。
- **原生算力（稳定 C ABI + 流式 Merkle 句柄）**：`crates/hash-engine/` 已在 `src/ffi.rs` 与 `src/protocol.rs` 落地稳定 C ABI（定长 32 字节调用方缓冲、`mvm_free_buffer`、`mvm_merkle_builder_*` 流式句柄）、线程本地 64 KiB 缓冲与线程池复用，以及单算法隔离基准 `benchmark_hash_files_single`（`cargo test --locked` 10/10 通过）；Stage 2 由 `MedProvenance.HashInterop`（.NET 10 P/Invoke + `SafeHandle`）和 Python `ctypes`/`cffi` 接入。
- **签名、影像与最小权限基建**：独立签名器由 C# / Nethereum mTLS（`MedProvenance.Signer` + `docs/contracts/signer-sqlite-schema.sql`）实现；Docker 开发栈已完成 Temporal 独立 DB/非超级用户角色与 MinIO 受限应用 IAM 账号隔离，并新增 `.dockerignore` 与支持 `.NET 10 LTS` 的 `preflight-check.ps1`（旧 Stage 0 Python 占位服务已随绿地收口清理）。
- **双端入口**：Avalonia 11（`.NET 10`）桌面工作台负责本地流式扫描、预检秒传、本地 2D DICOM/NIfTI 切片快检、暂存、Diff、检出和离线证据核验；Next.js Web 端负责零安装审核、报告、血缘与 OHIF（MPR/3D）/NiiVue 双版研究级影像浏览。

迁移路线、阶段退出证据和演示边界见[目标架构与转型迁移方案](./09-target-architecture-and-transition-plan.md)。在 `.NET 10` 主干、双端和真实 Temporal 闭环完成契约回归前，不删除或改写现有 Python 参考路径。

## 2026-11-09 设计审查补充

本节记录后续设计修订，与上文 2026-11-08 的可执行参考实现范围分开。D-061—D-065 已写入现行规范：

- `derived_indexes` 增加父索引/载荷摘要链，对象和病例历史按父索引与 Changeset 递归派生；全量与增量使用同构建器，冷恢复成本单列。
- 增加不可变版本证据包、Changeset expected/actual、可获取性与重放记录；实验输入冻结证据包对象和摘要。证据包沿既有 Manifest v3 父摘要链验证，不增加链上承诺字段。
- E1a、E1b、E1c 分别测量索引派生、单 main CAS 竞争和清单表示，E4 增加外部独立复核与证据缺失场景。
- Scion 对照明确准备/推进阶段分离与可见性原子耦合的不同取舍；完整清单 O(N) 成本和存储/计算/索引收益分别表述。

本轮未修改 `docs/reference/`、冻结向量或 Merkle 技术规范，未实现新增索引构建器、证据服务、数据库迁移或实验驱动。上述新能力仍须按 03/04 的验收口径实现并测试，不能由原参考测试通过推定其已完成。修订决策见 [研究决策记录](./05-decision-log.md)（D-061—D-065）。

## 2026-11-09 成本与 L0 复核补充

本节记录后一轮 A—D 反馈的落实，当前文档基线为 `0.16-cost-model-l0`。D-066—D-070 采用当前成员数 N_t，并保留 COMMITTED 的完整物化语义；普通 Release 移出历史完整重放，实验登记与独立验证仍要求完整证据。03 §4.16 明确父索引身份等式；04 §9 补齐时间、空间、工作内存及三处时间—空间权衡，E1d 增加 A/B/C 负载和一致率 100% 要求，E4 计量历史深度、证据包构建与首次登记等待。

可执行内容增加 [L0 算法模块](./reference/l0_acceleration.py)、[10 项测试](./reference/test_l0_acceleration.py)、[12 组补充向量](./fixtures/l0-v1/README.md) 和 [合成测量驱动](./reference/run_l0_benchmark.py)。实现范围为独占内存缓存中的位置式 Merkle 路径重算，以及规范化条目缓存/流式 Manifest 拼接；原 `version_control.py` 不变，尚未接入 Repository 或业务 Commit。按 source_manifest_digest 等参数寻址的派生服务缓存仍是规范设计，数据库与对象存储实现待接入。

本轮运行原 27 项测试、新 10 项测试及 v3/v2/v1 向量核验。1K/10K/100K 合成元数据的三类负载各重复 5 次，45 次 root 比对全部相同；中间插入回退到全量 SHA-256 调用数。初始化、暖更新、全量路径和 Python 分配峰值分列，不能将暖缓存算法测量表述为整个 Commit 的速度提升。Rust、真实文件 I/O、数据库竞争及发布工作流尚未实测。

五段冻结规范的 before 来源补为 `version_control_revision_2026-11-08.zip!docs/03-data-model-and-version-specification.md`，新增只读复算脚本和完整分段/换行口径。Scion 引用纠正为 research canonical URL。具体决策与核验脚本见 [研究决策记录](./05-decision-log.md)（D-066—D-070）与 [协议分段核验脚本](./reviews/verify_protocol_sections.py)。

## 2026-11-10 登记证据与拟合口径补充

本次仅收口三项非阻塞契约缺口，基线更新为 `0.17-evidence-registration`，新增 D-071—D-073：

- experiment_inputs 增加非空 `evidence_verification_id`，用复合外键固定验证身份、目标 Manifest 和包对象/实际摘要，用事务内创建触发器检查完成、PASS、重放、scope、可获取性及信任依据。完成核验记录及输入引用不可改写；重验追加记录，保留原登记依据。
- 普通 Release 局部复核不写 verification_records，只由 Release Request/Record 状态与 Activity 日志体现，避免将局部检查误记为 FULL。
- 拟合增加独立改变合法条目宽度 e 的组；固定九字段 Manifest 不增加字段，元数据长度不冒充清单宽度。不能识别的系数合并或按阶段拟合。

同步更新需求、架构、数据模型、研究设计、决策和 README；ER 图保留 36 张表，新增 verification_records → experiment_inputs，关系数为 63。算法源码、冻结向量与前轮测量保持原样，本次不重做算法基准。数据库迁移/触发器尚未实现，验收场景列入 04，规范核验不代表数据库执行结果。对应决策见 [研究决策记录](./05-decision-log.md)（D-071—D-073）。

## 2026-11-10 验证 actual 与数据库冻结补充

D-074 明确 EVIDENCE_REPLAY 与 FULL 共同证据阶段都写入目标 manifest_digest_actual、changeset_digest_actual 和重放所得 merkle_root_actual，PASS 时三项非空；FULL 只增加当前文件字节读回，文件差异不覆盖共同证据 actual。D-075 将完成记录及差异项不可改写落实为数据库终态冻结触发器和运行角色权限要求，登记行锁仅保护当前事务。04 §14.3 单列事务提交后直接 SQL 改写/删除、差异项迁移和定稿并发的拒绝验收。

当前基线为 `0.18-verification-freeze`。本次仅修订规范与验收设计，没有实现数据库迁移或重跑算法基准；冻结协议、现有源码、向量、ER 资产和前轮结果原样保留。对应决策见 [研究决策记录](./05-decision-log.md)（D-074—D-075）。

## 2026-11-11—2026-11-26 可执行契约、命名分支与服务契约补齐（D-076—D-084）

- **2026-11-11—2026-11-13（D-076—D-081）**：建立 `docs/contracts/` 可执行契约层，固化数据库 DDL、OpenAPI 3.1 唯一生成源（`build_openapi.py` / `openapi.yaml`）、`errors.md`、Activity 载体（`workflow_types.py`）、合约分支规格、配置与信任根契约以及威胁模型文档 `08`。完成三语言协议核（Python/JavaScript/Rust 共 163 项规范字节/摘要/根比对）及隔离原生 PostgreSQL 的 SQL 拒绝检查与 G4 验证定稿双会话锁竞争验证（对应决策见 [研究决策记录](./05-decision-log.md) D-076—D-081，现行纯绿地原生验收见 [纯净绿地原生验收](./reviews/2026-12-26-greenfield-native-pg.json)）。
- **2026-11-19（D-082—D-083）**：采纳单父命名 WORK 分支与按目标 Ref CAS 并发语义，更新 `version_control.py` 参考模型及 OpenAPI 分支端点，并在隔离原生 PostgreSQL 16.6 验证分支与 Ref 锁竞争（对应决策见 [研究决策记录](./05-decision-log.md) D-082—D-083，现行纯绿地原生验收见 [纯净绿地原生验收](./reviews/2026-12-26-greenfield-native-pg.json)）。
- **2026-11-26（D-084）**：补充回执区块绑定、`branch_requests` 终态冻结与 `dataset_commit_number_seq`、`signing-service-contract.md`、`background-jobs-contract.md`、`imaging-ingest-contract.md`（现行纯绿地原生验收见 [纯净绿地原生验收](./reviews/2026-12-26-greenfield-native-pg.json)与[核验基线索引](./reviews/README.md)）。上述历史阶段均已整合进 42 表 `greenfield-baseline.sql`。

## 2026-11-27 实施前契约收口与 Stage 0 脚手架就绪（D-085）

本轮基线升级至 `0.21`（沿用五段冻结协议与 `archive-v1/v2/v3` 向量零改动），完成实施前全部契约闭环与 Stage 0 工程骨架：

- **数据库契约与绿地基线（37 → 42 表）**：新增第四段迁移 `docs/contracts/pre-impl-readiness-migration.sql`（`mvm_004`）与无历史包袱全新基线 `docs/contracts/greenfield-baseline.sql`（42 表，0 条 `NOT VALID` 约束），落地 `users.platform_role`/OIDC 绑定、`dataset_subjects`、`dataset_file_objects`、`idempotency_records`、`export_jobs`、`evidence_build_jobs`、`release_requests` 范围化幂等键、`data_objects.object_type` 含 `OTHER`、`chain_transactions.prepared_at`/可空 `submitted_at`、`RECONCILE_FAILED` 三表原子传播、DICOM 按 `file_object_id` 投影以及三张成员表语句级 `COPY` 转换表触发器。已在隔离原生 PostgreSQL 16.6 通过 `mvm_001 → mvm_004` 升级、45 项 `pre/%` 拒绝校验、绿地建库与 `mvm_runtime` 最小权限审计及 `test_orm_slice.py` 批量 `COPY` 往返验收。
- **OpenAPI 3.1 与服务契约**：`build_openapi.py` 重新生成 `openapi.yaml` 至 **49 paths / 59 operations / 82 schemas / 33 error codes**，补齐 8 个前端/业务必需端点并统一 `POST`/`PATCH`/`DELETE` 强制 `Idempotency-Key`；重构 `AbandonRelease` 为服务端关闭栅栏并自行组装证据；同步 5 份服务契约与 `errors.md`、`validate_contracts.py`（59/59 覆盖 PASS）、`test_e2e_restore_contract.py`（3/3 PASS）、`test_protocol_properties.py`（7/7 PASS）。
- **合约与 Rust 协议/哈希核**：`packages/contracts/` 落地含构造固定 `authorizedPublishers` 白名单的 `AnchorRegistry.sol` 及 14 项直读冻结向量的 Foundry 测试（本机因未安装 `forge`/`solc` 暂阻塞编译运行，待安装 Foundry 后复跑）；`crates/hash-engine/` 落地流式 64 KiB 缓冲 Rayon 并行 SHA-256/BLAKE3 与 RFC 8785 JCS / Merkle v1 核，`cargo test --offline` 7/7 PASS 且 `cargo check --features extension-module` PASS（本机无 MSVC/`maturin`，Linux Docker 构建路径由 `infra/docker/Dockerfile.python` 承接）。
- **Stage 0 Monorepo、精简部署栈与预检**：落地精简 `infra/docker/docker-compose.dev.yml`（移除未使用 Redis/Prometheus，加入 `oidc-mock` 与 `signer`）与 `docker-compose.research.yml`（四节点 QBFT + 可选 `monitoring` profile）、只读环境预检 `infra/scripts/preflight-check.ps1`、受 `MVM_ENV=dev|test` 保护的 `services/oidc-mock/`（6/6 测试通过），以及 `services/{api,worker,signer}/`、`packages/protocol/`、`apps/web/`（移除未使用 `viem`）首日骨架。真实 HTTP 业务服务、Temporal 工作流执行与 1K/10K/100K 交叉轴系统实验进入 Stage 1—3 验收。

## 2026-12-26 D-089 & D-090：100K 批量契约、Git+Scion 六项扩展与全栈验证收口

本轮基线升级至 `0.26`（沿用五段冻结协议与 `archive-v1/v2/v3`、`l0-v1` 向量零改动，42 表物理表总数零新增）：

- **100K 批量契约与绿地基线增强（D-089）**：新增 `objects:batch-register`、`changes:batch`、`staging:unstage-batch`、`StageRequest.stage_all` 与 `409 FILE_QUARANTINED`；42 表 `greenfield-baseline.sql` 补齐语句级 `READY` 门禁、`PURGED` 受控 GC 终态、`evidence_build_jobs_one_active` 与 100K 晚锁 `dataset_refs` 提交顺序。
- **Git + Scion 六项医学影像领域版本控制扩展（D-090）**：
  1. **Proof-Carrying Clinical-Sparse Mount**：新增 `POST /datasets/{dataset_id}/commits/{commit_id}/views:resolve` 解析固定 Commit 临床语义稀疏视图并输出冻结 Subset Manifest v1 摘要，由 `medprovenance-sdk`（`ProofCarryingDataset`）与 `mvm-cache-daemon` 边按需读取边由 Rust 流式校验 `sha256`；
  2. **544 B 病例级 Merkle 包含证明**：`derived_indexes` 新增可重建 `MERKLE_TREE` 类型（支持 `FULL_SNAPSHOT` 与 L0 `INCREMENTAL` 递归构建），新增 `GET /datasets/{dataset_id}/commits/{commit_id}/proofs/merkle` 导出单对象/病例级冻结 `Merkle v1` 包含路径；
  3. **人机双轨 WAL Staging 与 Antique 风格语义审阅**：`workspace_changes` 增补非协议协作列 `actor_kind`/`source_layer`/`provenance_meta`，`StagingPreview` 新增 `semantic_triage` 按病例/序列/异常桶折叠 100K 变更；
  4. **领域防泄露门禁与分层叠加暂存**：新增 `POST /datasets/{dataset_id}/splits:validate` 与 `409 SUBJECT_SPLIT_LEAKAGE`，拦截跨划分病例重叠与跨病例重复像素；`StageRequest` 支持按 `source_layers` 分层暂存；
  5. **伦理撤回/脏病例爆炸半径反演与一键合规清理**：新增 `GET /datasets/{dataset_id}/subjects/{subject_id}/blast-radius` 与 `POST /datasets/{dataset_id}/subjects/{subject_id}/redaction-workspace`，配合 `commit_items_case_lookup`/`experiment_inputs_commit_lookup` 索引与 D-089 `PURGED` GC 流程形成可审计重训/Unlearning 闭环；
  6. **零信任三层内容寻址缓存拓扑**：引入 `mvm-cache-daemon → 实验室 LAN Cache → MinIO` 三层架构，权限由 API 短期签名控制，任何缓存命中均由本地 Rust 核验 `sha256` 自证完整。
- **全栈工具链与 Stage 0 实跑收口**：OpenAPI 3.1 升级至 **59 paths / 69 operations / 117 schemas / 35 error codes**（含 D-091 新增 `/commits/{commit_id}/shards`）并通过未打桩 `validate_contracts.py`（含 `openapi-spec-validator 0.9.0`）；宿主机补齐 Python 3.12、Node、.NET 10 NuGet、嵌入式 PG 16.6 与 Foundry v1.11.0 + Solc 0.8.28（`preflight-check.ps1` `PASS=12, MISSING=0, FAIL=0`）。
- **经用户批准的病例分片双层协议升级（D-091）**：新增 [manifest_v4.py](./reference/manifest_v4.py)（6/6 PASS）与 [archive-v4](./fixtures/archive-v4/README.md) 冻结向量（68/68 PASS），在 `crates/hash-engine/` 落地 `merkle_tree_summary_v2` 与 C ABI `mvm_merkle_v2_root_from_shards` / `mvm_verify_merkle_v2_proof`（`cargo test --locked` 12/12 PASS），在 `AnchorRegistry.sol` 落地 `(0x0400,0x0200)|(0x0300,0x0100)` 双协议成对校验（Foundry **15/15 PASS**，含 256 轮 fuzz 与 64×32 轮 invariant），并在 42 表 `greenfield-baseline.sql` 补齐 `case_shard_count`/`case_shards_json` 与成对约束。`archive-v1/v2/v3` 与 `l0-v1` 原样保留作论文扁平基线对照。
