# 研究决策记录

## 决策记录说明

- 文档版本：`0.25`
- 更新时间：2026-12-26
- 记录目的：保存已经采纳的研究范围和设计基线，避免后续文档之间出现漂移

## 已采纳决策

| 编号 | 决策 | 当前结论 | 影响范围 |
|---|---|---|---|
| D-001 | 研究路线 | 采用“可信版本闭环优先”方案 | 论文结构、系统范围、开发顺序 |
| D-002 | 研究核心 | 研究医学影像数据集可信版本管理机制 | 研究问题和三个论文贡献 |
| D-003 | 首期数据类型 | DICOM 完整支持，NIfTI 基础支持 | 影像服务、Viewer、实验范围 |
| D-004 | 版本关系 | 原决策采用单父、单 main 和最终 CAS。D-082 已将单线拓扑替换为单父分叉和按目标 Ref 推进；普通工作区遇 REF_MOVED 后可 refresh 并重算 | 数据库关系、差异和恢复 |
| D-005 | 逻辑对象 | 使用跨版本稳定的 `object_id` | Manifest、MOVED 识别、实验子集 |
| D-006 | Manifest | 使用 JCS 确定性序列化，按 `object_id` 排序 | Manifest 摘要、Merkle Root、跨语言一致性 |
| D-007 | 正式存证算法 | SHA-256 固定用于文件、Manifest、Merkle 和承诺摘要 | 链上验证、实验可比性 |
| D-008 | 性能算法 | BLAKE3 仅作为性能对比算法 | 性能实验，不改变存证规范 |
| D-009 | Python 基线 | 使用 `hashlib` 串行和多线程实现 | 哈希公平对比实验 |
| D-010 | Rust 集成 | 历史方案为 Rust + PyO3 + Maturin + Rayon；D-086 将目标边界修订为稳定 Rust C ABI，由 .NET P/Invoke 和 Python `ctypes`/`cffi` 共同接入 | 高性能计算、跨语言部署和协议确定性 |
| D-011 | 链上对象 | 使用 ReleaseCommitment，不只保存 Merkle Root | 元数据篡改检测、合约接口 |
| D-012 | 可靠发布 | 使用 Transactional Outbox + Temporal + 幂等业务键 | 失败恢复、重复提交、状态对账 |
| D-013 | QBFT 实验 | 论文实验采用四节点 Besu QBFT，开发联调可先单节点 | 共识、节点故障和部署实验 |
| D-014 | 测试规模 | 1K、10K、100K 文件三级 | 功能、主要性能、压力测试 |
| D-015 | 标注归属 | 标注和影像统一进入 Manifest，以 `role` 区分 | 版本成员、差异、实验追溯 |
| D-016 | 实验追溯 | 轻量记录病例范围、对象清单、子集 Manifest 和代码版本 | 论文复现边界、数据模型 |
| D-017 | 语义差异 | 字节级完整性与 DICOM/NIfTI 语义差异分开 | 医学影像解释、差异实验 |
| D-018 | 威胁模型 | 不宣称区块链能证明初始数据真实或抵抗所有节点同时失陷 | 论文边界和安全表述 |
| D-019 | 对象粒度 | DICOM 按 SOP Instance、NIfTI 按文件、标注按独立文件或标注集合建立 `object_id` | Manifest 排序、差异识别、版本模型 |
| D-020 | BLAKE3 归属 | BLAKE3 不进入正式 Manifest、Merkle Root 或 ReleaseCommitment，只写入独立性能实验记录 | 正式摘要稳定性、性能实验 |
| D-021 | Merkle 规范 | 冻结叶子字段、`object_id` 排序、JCS、域分离、空树、单叶和奇数节点规则，并使用跨语言测试向量 | Python/Rust 一致性 |
| D-022 | 链上发布者 | 首版采用机构级发布钱包；Worker 或签名服务使用机构私钥，合约以 `msg.sender` 为权威并校验承诺地址一致；实际操作者以 `published_by_user_id` 链下保存 | 身份一致性、发布 API、智能合约接口 |
| D-023 | 摘要职责 | 文件 SHA-256、Leaf Hash、Merkle Root、Manifest Digest 和 Commitment Digest 分层表达不同对象 | 文件定位、版本验证、元数据核验 |
| D-024 | Manifest v1 | 正式 Manifest 只包含 SHA-256，字段全部出现，文件条目按 `object_id` 排序，使用 RFC 8785 JCS | 数据库、API、Merkle、链上承诺 |
| D-025 | 内容寻址和对象存储 | File Object 以 SHA-256 全局唯一，多个逻辑对象可复用；对象写入不可变对象键，禁止原地覆盖 | S3、版本恢复、完整性验证 |
| D-026 | API | REST API 基础路径为 `/api/v1`，发布和验证使用异步 `202`，写操作需要 `Idempotency-Key`；目标由 ASP.NET Core 10（.NET 10 LTS）提供，Stage 0 Python FastAPI 只作过渡参考 | 前端、.NET API、Temporal |
| D-027 | 合约幂等 | `commitmentDigest` 作为锚定幂等键，同一 Dataset Commit 只能关联一个成功承诺 | Solidity、链上对账 |
| D-028 | 工作流 | 使用 `ReleaseCommitWorkflow`，文件读取、哈希、RPC 和数据库访问全部放在 Activity | Temporal、Worker、故障恢复 |
| D-029 | 工程结构 | 采用 Avalonia 桌面端、Next.js Web、.NET 主干、Temporal Worker、Rust C ABI、Python Activity、Contracts、Infra、Tests、Docs 的 Monorepo；旧 Python 服务目录作为迁移参考保留 | 开发环境和实施顺序 |
| D-030 | 开发前状态 | 研究基线、Manifest v1、Merkle v1、Changeset/Commit/Release 数据契约、API 契约和验收测试已达到开发前冻结条件 | 进入详细实现 |
| D-031 | Commit 与 Release | Dataset Commit 先独立形成完整快照；Release Record 单独进行链上存证，Release 失败不回滚 Commit | 状态机、工作流、恢复 |
| D-032（分支部分由 D-082 修订） | Workspace 并发 | 首版单一主 Dataset Ref、多个 Workspace、乐观并发；Ref 移动返回 `409 REF_MOVED` | 并发控制、API、验收 |
| D-033 | Changeset 折叠 | 同一 Workspace 中同一对象的多次操作先折叠为相对基准 Commit 的最终变化；同时路径和内容变化使用 `MOVED_AND_MODIFIED` | Changeset、Diff、审计 |
| D-034 | Release Record 重试 | 同一 Dataset Commit 最多一个逻辑 Release Record（D-052 修订为：至多一条非 `FAILED` 记录）；交易重试复用同一承诺并追加 `chain_transactions` | Release、幂等、审计 |
| D-035 | 摘要计算两阶段 | Commit 阶段完成完整物化、重放一致性检查并冻结摘要；Release 重新读取当前文件、本次 Changeset 原像，核对直接父绑定、重算候选摘要并与冻结值比较，不回写 Commit。按 D-066 明确不把根至目标重放/整包构建放入普通 Release；`file_count` 仍取 `manifests.entry_count` | 工作流、Activity、数据库、接口 |
| D-036 | 编码契约 | UUID 使用零扩展 `bytes32`（不是散列）；根父版本链下 JCS 用 `null`、链上用全零 `bytes32`；地址统一小写；算法标识固定 `keccak256("SHA-256")` 和 `keccak256("RFC8785-JCS")`；规范版本 `1.0` 编码为 `uint16 0x0100`；`commitment_digest` 不进入自身 JCS 输入 | Manifest、承诺、Solidity、跨语言实现 |
| D-037 | Manifest 字段映射 | Manifest 仅由 `manifests` 和 `manifest_entries` 重建；`case_id` 来自 `subjects.subject_code` 快照，`format` 由内容检测器判定，`metadata_digest = SHA256(JCS(metadata_snapshot))`，语义摘要使用固定白名单，DICOM/NIfTI 必须计算（全 `null` 也算），其他格式为 `null`；无实际文件的 CASE 不进入 Manifest | 数据库、Manifest、跨服务一致性 |
| D-038 | 实验输入快照 | `experiment_inputs` 保存 `changeset_id`、`dataset_manifest_digest`、`dataset_merkle_root`、`release_commitment_digest`、病例和对象清单、`subset_manifest_digest`；子集摘要由固定的子集 Manifest v1 对象计算，条目逐字段复制自 `manifest_entries` | 实验追溯、论文复现、数据表 |
| D-039 | 恢复一致性 | 恢复只比较文件 SHA-256、Manifest 文件条目和 Merkle Root；新 Commit 的 Manifest Digest 按新 `commit_id` 和父版本关系重算，不要求与历史版本相同 | 恢复 API、验收指标、论文实验 |
| D-040 | 状态机与变化类型 | 统一 Dataset Commit、Release Request、Release Record、Chain Anchor 四组状态；`MOVED_AND_MODIFIED` 纳入所有 Diff 分类；根 Commit 的 Changeset `parent_commit_id` 允许 NULL | 01、02、03、04 |
| D-041 | Merkle v1 不变 | Changeset 架构调整不改动 Merkle v1 的域分离、奇数节点和空树规则；`OBJ001` 等短标识向量只作为算法级输入，另设规范 UUID 向量和完整 Manifest 向量 | 06、跨语言测试 |
| D-042 | 发布接口契约 | Release 只接受 `release_note`，publisher 由服务端按网络配置选择，响应返回三类摘要与 `published_by_user_id`，并提供 `GET /release-requests/{id}` 轮询端点 | API、前端、Worker |
| D-043 | 数据库关联与空值契约 | `release_requests.release_note` 持久化为链下说明，不进入承诺；`manifests.id` 为主键、`commit_id` NOT NULL UNIQUE、`manifest_entries.manifest_id` 外键；`release_records.release_request_id` NOT NULL UNIQUE，`commit_id` 与请求一致；`release_records.chain_anchor_id` 可空，在承诺冻结事务中创建 `PENDING` 锚定行后回填；不设反向 `chain_anchors.release_record_id` | 03 数据模型、02 工作流、数据库迁移 |
| D-044 | 测试向量核验 | `docs/fixtures/` 提供 Merkle v1、Manifest v1、Subset Manifest v1、ReleaseCommitment v1 四类向量及 `verify_vectors.py`；2026-11-03 运行 46 项断言全部通过，篡改负向验证按预期失败 | 03、06、README、CI |
| D-045 | 追溯职责分离 | NFR-02 拆为 Commit 与 Release 两条：Commit 负责父版本、Changeset、Manifest、Merkle Root 与文件摘要；Release 负责 publisher、Commitment Digest、交易哈希、区块号与发布时间 | 01、02、03 |
| D-046 | Manifest 自包含 | `manifests` 增加 `dataset_id`、`parent_commit_id` 冻结副本，使 Manifest v1 顶层字段全部可在 `manifests` 中取得，“仅由 `manifests` + `manifest_entries` 重建”成立；副本与 `dataset_commits` 的相等性由触发器（`IS NOT DISTINCT FROM`）加复合外键保证；`dataset_commits` 的摘要改为冗余副本，不再是重建来源 | 03 §4.14、§6.2、§9.5 |
| D-047 | 关联基数与跨表一致性 | ER 基数改为 Commit 1:0..1 Request、Request 1:1 Record、Commit 1:0..1 Record；`release_records.chain_anchor_id` 加 UNIQUE，并以五列复合外键强制“同一 Commit、同一承诺、同一机构钱包”；Request/Record 以身份复合外键强制 dataset、commit、publisher、实际操作者一致 | 03 §3、§4.17、§9.2、§9.5 |
| D-048 | Commit 归属约束 | `dataset_commits.changeset_id` 为 NOT NULL + UNIQUE 外键；Changeset 与父版本均通过 `(dataset_id, ...)` 复合外键约束在同一数据集内，`CHECK` 禁止父版本自引用 | 03 §4.7、§9.5 |
| D-049 | 版本号与测试证据 | 冻结状态表不再硬编码文档版本；新增 `fixtures/archive-v1/verification-report.md`，记录运行环境、复跑命令、46 项断言输出、负向验证与各文件 SHA-256，供独立复跑 | 05、README、fixtures |
| D-050 | ER 图改为实体关系总表 | 取消全部 mermaid ER 图（含四张子图），改为一张覆盖 35 张表的关系总表，逐行给出主键、外键、基数、字段定义位置；删除两条没有对应列的边（`DATA_OBJECT→FILE_OBJECT`、`IMAGE_INSTANCE→FILE_OBJECT`），对象到文件的绑定统一经 `commit_items`；补齐影像三表、验证条目、实验运行/产物、基准结果的主键与唯一约束 | 03 §3、§4.4、§4.5、§4.6、§9.5 |
| D-051 | ER 图改为固定坐标 SVG | 恢复完整 ER 图，但不再使用任何自动布局引擎：实体坐标、端口位置与折线走线由 `docs/assets/gen_er.py` 固定生成，生成时校验无斜线、不穿框、不出画布；输出 SVG（矢量）、HTML（缩放平移）、PNG（2 倍位图）三种形态；35 行关系总表降为 §3.4 文字索引，图为主、表为辅 | 03 §3、assets/、README |
| D-052 | Release 失败后重新发布 | 原决策 D-034、D-047 规定同一 Commit 至多一条 Release Request / Record（`commit_id` UNIQUE），与 NFR-01“Release 失败时可以对同一 Commit 重新发起存证”冲突：一次 `FAILED` 会让该 Commit 永久无法上链。新决策：两表 `commit_id` 改为部分唯一索引 `WHERE status <> 'FAILED'`，同一 Commit 同一时刻至多一次进行中或已完成的发布；`FAILED` 只允许在 Chain Anchor 创建之前进入（CHECK 保证失败记录不持有承诺与锚定），之后的故障走 `RETRYABLE` 或 `RECONCILE_FAILED`；重新发起使用新的 `Idempotency-Key` 并创建新请求与记录，旧失败行保留。合约接口、承诺编码与测试向量不变，无需重算 | 01 NFR-01、验收 8；02 §4.3、§6；03 §3、§4.17、§5、§9.4、§9.5；04 §14.4；ER 图 |
| D-053 | 父摘要链 | 采纳已存在的 Manifest v2 父摘要链，保留 v1/v2 历史向量 | 03、fixtures |
| D-054 | 完整变化承诺 | ObjectState v1、Changeset v1；Manifest v3 新增 changeset_digest，覆盖作者、时间、说明、恢复来源；Merkle/子集 v1 及 ReleaseCommitment 字段集合不变 | 03 §12、archive-v3 |
| D-055 | 固定暂存 | 暂存选中内容版本，后续编辑不自动进入 Commit；部分提交保留剩余变化 | 01、02、03、参考实现 |
| D-056（目标 Ref 由 D-082 修订） | 原子提交/幂等 | commit_requests；准备与最终事务分离；最终 CAS 同时核对目标和版本；完整物化 Commit、main、工作区与结果原子生效；本轮明确不采纳将成员物化后移的 L1 | 02、03、36 表 ER |
| D-057 | 冲突/恢复 | 普通工作区保守 refresh；恢复以当前 main 为父、历史版本为来源，过期重建 | 03、E2 |
| D-058 | 标注版本绑定 | metadata_snapshot.annotation_targets 固定影像身份、文件和语义摘要 | 03、E2 |
| D-059 | 性能边界 | 全量快照仍含 O(N)；批量写入、验证对象复用、按需读取、异步索引；共享树待实测 | 02、03、E1 |
| D-060 | 本次交付 | 规范、36 表 ER、Python 参考实现、v3 向量；业务系统尚未开工，数据库/API/链上集成只能作为后续目标 | README、实施记录 |
| D-061 | 递归派生索引 | 细化 D-059：对象/病例历史采用父索引 + Changeset 递推，新增父索引与载荷摘要链；全量重建使用同构建器且结果/摘要一致。索引可重建，不进入正式摘要协议；E1a 区分稳态与冷恢复 | 03 §4.16、02 §5.2.1、04 E1a |
| D-062 | 引用推进取舍与竞争指标 | 保留 D-056 的 Commit/main/审计原子可见性，明确其与 Scion 独立创建 Changeset/独立移动 ref 不同；E1b 测量单数据集 10K/100K、1/2/4/8/16 Workspace 的 REF_MOVED 率、重试率与有效吞吐 | 03 §12.4、04 E1b/§17 |
| D-063 | 版本证据可获取性 | 扩展 D-038/D-054：以不可变证据包提供根至目标的 Manifest/Changeset 原像及父摘要链；验证记录加入 Changeset expected/actual、证据可获取性、scope 与重放结果，实验输入固定包对象和摘要；缺失与篡改分开报告 | 01 FR-08/10、02、03 §10/11、04 E4 |
| D-064 | 稀疏清单研究判据 | 保留扁平 Manifest v3，E1c 量化解析、定位、读放大、更新和完整验证成本；采数前固定瓶颈/收益阈值，达标只触发新协议提案，不自动改协议 | 03 §12.5、04 E1c |
| D-065 | Scion 归因与本轮范围 | 初次修订曾使用 Engineering 别名；D-070 更正为 research canonical URL。注明非通用 Git 替代品；存储、计算、索引收益分别归因，完整清单 O(N) 是可验证性代价 | 04 §17/18、README、实施记录 |
| D-066 | Release 与完整历史验证分离 | 收口 D-035/D-063：普通 Release 复核当前物化快照及本次 Changeset，不执行根至目标重放；完整历史验证和实验登记仍需完整证据。远祖缺失不阻止普通 Release，但阻止独立验证/实验登记通过；保留 D-056 完整物化语义 | 02 §5.2.3/5.3/6.1、03 §10/11、04 E4 |
| D-067 | 成本与规模统一 | N_t 表示当前成员，N_0 表示根，H 表示根后提交数；采用系数/斜率/R²及持久空间与峰值内存模型，明确 U_H 可增长、完整历史核验还有 ΣN_t 成本、缓存并非零内存 | 04 §9.1—9.4、E1/E4 |
| D-068 | 采用 L0，延期 L1/L2 | 无协议改动的节点路径重算、规范条目缓存/流式拼接、不可变派生缓存；必须增量等于全量。L1 不实施，L2 仅保留 E1c 门槛；E1d 分 A/B/C 负载验证回退边界，算法核结果不冒充 Commit p95 | 03 §12.6、04 E1d、L0 参考模块/补充向量 |
| D-069 | 协议哈希可复算证据 | 为前轮 5 段哈希补 archive 路径及 SHA-256、ZIP member、原始字节摘要、UTF-8/LF 规范化与起止分段口径，并提供只读复算脚本；不重新生成期望值 | reviews/2026-11-09-validation-results.json、协议复算脚本 |
| D-070 | Scion canonical 引用纠正 | 论文引用 research/redesigning-source-control；Engineering 是页面团队标签，engineering 路径是别名，不能据标签推断 canonical 路径 | 04 §17、审查记录 |
| D-071 | 登记核验依据可追溯 | experiment_inputs 增加非空 evidence_verification_id；复合外键绑定目标/Manifest/包对象及实际摘要，创建触发器检查完成、PASS、重放、scope、可获取性与信任依据；完成核验及登记引用不可改写，重验追加新 ID | 01 FR-10、02 §5.2.3、03 §9.5/10/11、ER |
| D-072 | Release 局部复核记录归属 | 普通 Release/VerifyFrozenDigestsActivity 不产生 verification_records，结果归属 Release Request/Record 状态和 Activity 日志；不能伪装 FULL 或用于实验登记验证引用 | 02 §5.3/6.1、03 §10、04 验收 |
| D-073 | 条目宽度与拟合可识别性 | 独立改变 Δ/B/H/e，检验 M_t 与 N_t、历史字节与成员数的共线性；固定协议字段，仅改变合法字符串宽度；元数据长度另计；不能解耦时合并系数或分阶段拟合 | 04 §9.2 |
| D-074 | 验证 scope 的共同 actual | EVIDENCE_REPLAY/FULL 均在共同证据阶段填写目标 Manifest、Changeset 摘要及重放所得 Merkle Root actual，PASS 时非空；FULL 仅额外检查当前文件字节，不覆盖证据 actual | 02 §5.4、03 §10/10.2、04 §14.1 |
| D-075 | 完成验证的数据库冻结 | 依据 OLD.completed_at 的行级触发器拒绝已完成记录 UPDATE/DELETE；差异项触发器锁定父行并拒绝终态后的增改删/迁移；定稿与差异写入串行化，运行角色不得绕过；单列事后直接 SQL 拒绝用例 | 03 §9.5/10/11、04 §14.3 |

## 当前冻结状态

2026-11-11实施前补充决策（不改变五段冻结协议）：

| ID | 决策 | 约束与证据 |
|---|---|---|
| D-076 | 报告回填与处理中状态 | report_object_id为UUID/NULL；RUNNING时报告/完成时间为空，定稿同时非空并由D-075冻结 |
| D-077 | 原线性主链与 UUIDv7 生成 | 单后继约束已由 D-082 替代。新 object_id 仍须使用 UUIDv7，历史解码规则继续适用，E1d 实测 B 类资格率和命中率 |
| D-078 | 永久放弃发布 | Anchor创建后只有证明全部签名尝试不可再落链、签名器已隔离且无成功锚定，才三表ABANDONED；保留非FAILED唯一占位，同Commit不重发；D-052前锚定FAILED重发不变 |
| D-079 | 可执行契约层 | contracts目录固化36表DDL、ObjectState映射、OpenAPI、错误码、Activity唯一JSON载体与合约分支；同承诺重复调用无新事件，首版不新增合约治理接口 |
| D-080 | 论文贡献与威胁边界 | 多机构审计机制设计、单机构仿真；明确DB+发布私钥妥协、TSA/日志替代和同域相关工作；见08 |
| D-081 | 配置唯一来源 | 静态contract-profile、带外摘要固定的部署trust-root；机构钱包版本化句柄；Object Lock首版关闭，Versioning开启，Release不降级全量读回 |

SQL新增的非协议字段及API投影以[映射说明](./contracts/object-state-mapping.md)为准。尚未运行的原生数据库并发、Foundry、Worker/Besu和HTTP集成继续作为实现验收门禁；“契约已提供”和“系统已通过验收”不能互换。

| 维度 | 状态 | 依据 |
|---|---|---|
| 研究方向 | 已确定 | 可信版本闭环优先，三个贡献递进 |
| 总体架构 | 已确定 | Workspace → Staging → Changeset → File Object → Manifest → Commit → Merkle → Release → 实验追溯 |
| 数据模型 | 已冻结 | 03 号文档的字段、约束和状态机（版本号以 README 索引为准） |
| 摘要规范 | v3 当前基线 | Manifest v3、Changeset v1、ObjectState v1、Merkle/子集 v1；ReleaseCommitment 字段集合不变 |
| API 与工作流 | 可执行契约已补齐 | 02 + contracts/openapi.yaml、workflow-contract.md及唯一JSON载体；服务待实施 |
| 研究实验 | 主体已定 | 04 号文档的 E1—E4 设计与指标口径 |
| 架构主线 | 保留并细化 | D-053—D-089；完整物化、独立核验、登记冻结、永久放弃、42 表契约、五语协同双端终局优化（.NET 10 LTS + 两级影像流水线 + 数据集作用域预检 + 流式 C ABI）、真实医学影像子集接入细则与 100K 批量/质检隔离门禁/晚锁 GC 契约已写入设计；业务系统、真实服务与系统实验尚未开工 |

冻结状态表不再记录各文档版本号，避免文档升级后出现版本残留；权威版本只在 [README](./README.md) 的文档索引中维护一次。

## 待后续冻结的非阻塞细节

这些事项不改变当前研究主线，也不阻塞基础工程实现，但需要在对应扩展功能开始前确定：

- DICOM 白名单已由 03 §6.2 冻结，后续实现导入检测器校验；
- NIfTI 语义差异是否进入论文主实验；
- Merkle proof 是否全部持久化；
- 四个 QBFT 节点是否分布到多台主机；
- 是否设置双人发布审核；
- 是否记录模型权重、容器镜像和随机种子；
- D-082 已采纳命名分支，跨分支成果复用与多父合并保留为后续独立议题。

## 历史跨文档一致性审查（0.12 及以前）

以下保留当时审查记录，不代表 v3 或生产服务已经通过。现行证据见本次实施记录及 archive-v3/verification-report.md。

| 检查项 | 结果 | 对应文档 |
|---|---|---|
| 正式 Manifest 只使用 SHA-256 | 通过 | 01、03、04、06 |
| BLAKE3 不影响正式摘要 | 通过 | 02、03、04、05、06 |
| `object_id` 与 `file_object_id` 分工明确 | 通过 | 02、03、04 |
| File Object SHA-256 全局唯一并支持多逻辑对象复用 | 通过 | 01、02、03 |
| JCS、字段、排序和版本号一致 | 通过 | 03、04、06 |
| Merkle v1 的域分离、空树和奇数规则一致 | 通过 | 03、06 |
| Merkle 向量定位：短标识只作算法输入，另有 UUID 与完整 Manifest 向量 | 通过 | 03、06、fixtures |
| Commit 冻结摘要、Release 只复核，两阶段不产生两套权威摘要 | 通过 | 01、02、03、04 |
| Release 重算不一致时不写链且不回滚 Commit | 通过 | 01、02、03、04 |
| ReleaseCommitment 字段和摘要职责一致 | 通过 | 02、03、04、06 |
| 链下 JCS 与链上 `bytes32` 编码契约一致（UUID、根父版本、地址、算法标识、版本号） | 通过 | 02、03、04 |
| publisher 使用机构 EVM 地址，事件使用 `msg.sender`，实际操作者链下保存 | 通过 | 01、02、03、04、05 |
| 发布请求只接受 `release_note`，并可通过 `GET /release-requests/{id}` 轮询 | 通过 | 01、02 |
| API 发布响应字段包含三类正式摘要 | 通过 | 01、02、03 |
| Manifest 字段与 `manifest_entries` 的映射确定，DICOM/NIfTI 语义摘要规则唯一 | 通过 | 03、04、06 |
| 实验输入快照字段与子集 Manifest 定义一致 | 通过 | 01、03、04 |
| 恢复一致性只比较文件、条目和 Merkle Root，不要求 Manifest Digest 相同 | 通过 | 01、03、04 |
| 四组状态机与 `RETRYABLE`/`FAILED`/`RECONCILE_FAILED` 语义一致 | 通过 | 01、02、03 |
| Release `FAILED` 后可对同一 Commit 重新发起，唯一约束与 NFR-01 一致 | 通过 | D-052，01、02、03、04 |
| `MOVED_AND_MODIFIED` 出现在全部 Diff 分类说明中 | 通过 | 01、03、04 |
| 根 Commit 的 Changeset `parent_commit_id` 允许 NULL | 通过 | 01、03 |
| `release_note` 有持久化字段且不进入任何摘要或链上字段 | 通过 | 02、03、05 |
| `manifests` 主键、`commit_id` 唯一约束与 `manifest_entries` 外键明确 | 通过 | 03 |
| Release Request / Record / Chain Anchor 的关联键与可空时机明确，无循环外键 | 通过 | 02、03 |
| NFR-02 将 Commit 与 Release 的追溯职责分开 | 通过 | 01、03 |
| 四类测试向量文件齐全，校验脚本全部通过并具备负向验证 | 通过 | 03、06、README、fixtures |
| Manifest 顶层字段自包含，`manifests` + `manifest_entries` 可独立重建 | 通过 | 03 §4.14、§6.2 |
| 关系基数与唯一约束一致（Request 0..1、Record 1:1、Anchor 0..1），且与总表逐行对应 | 通过 | 03 §3、§9.5 |
| Chain Anchor 与 Release Record 的 Commit、摘要、地址跨表一致 | 通过 | 03 §4.17、§9.2、§9.5 |
| Release Request / Record 的 dataset、commit、publisher、操作者身份一致 | 通过 | 03 §4.17、§9.4、§9.5 |
| Commit 的 Changeset 非空唯一，父版本禁止跨数据集与自引用 | 通过 | 03 §4.7、§9.5 |
| 决策记录与 README 的文档版本号无冲突 | 通过 | 05、README |
| 测试证据可独立复跑（报告含环境、输出与文件摘要） | 通过 | fixtures/archive-v1/verification-report.md |
| Outbox、Temporal、交易回执、Commit 状态和 Release 状态一致 | 通过 | 01、02、03、04 |
| 1K、10K、100K 和三组哈希基线一致 | 通过 | 01、04、05 |
| 反篡改、故障恢复和版本恢复验收条件一致 | 通过 | 01、04、05 |
| E1 覆盖全量复制、内容寻址复用和 Changeset 增量管理 | 通过 | 01、04、05 |

## 历史审查结论（0.9）

0.9 版工程基线的最终审查结果：

| 审查维度 | 结论 | 依据 |
|---|---|---|
| 总体架构 | 通过，不再调整 | 02 §2、§3 与 03 §3 |
| Commit / Release 两阶段机制 | 通过 | D-031、D-035，02 §5.2、§5.3 |
| 五项核心问题修订 | 通过 | D-035—D-039 |
| Manifest / Merkle / Commitment 规范 | 已冻结，重建路径闭合 | 03 §4.14、§6、§9，06，fixtures |
| API / Temporal 工作流 | 主体一致 | 02 §4、§5、§6 |
| 数据库关联与空值约束 | 已补齐 | D-043、D-046—D-048，03 §3、§4.7、§4.14、§4.17、§9.2、§9.5 |
| 研究实验方案 | 通过 | 04 §10—§12 |
| 文档版本一致性 | 已核对，无残留版本号 | D-049，README 索引 |
| 测试向量与证据 | 四类齐全，46 项断言通过，可独立复跑 | `fixtures/archive-v1/`、`verify_vectors.py`、`verification-report.md` |

当时结论为架构通过、契约冻结。2026-11-08 按用户要求执行 D-053—D-060：保留技术栈及 Commit/Release 分离，修订操作规则与 Manifest 协议；旧结论不能作为现行实现已完成的证据。

仍未闭环的事项只有两类，且都不属于契约缺陷：一是 Python/Rust/Solidity 三套实现的跨语言一致性测试尚未执行（04 §14.2）；二是尚未开始数据库迁移与参考实现。

## D-082：采纳命名分支与按 Ref 并发边界（2026-11-19）

采纳 `docs/plans/2026-11-16-dataset-branching-improvement-proposal.md` 的 P0/P1 目标模型。一个数据集保留唯一 `main`，允许多个稳定 ID 的 WORK Ref。Commit 继续单父、不可变和完整快照，父节点允许多个后继；分支之间不提供 merge、rebase、自动同步或强制移动引用。

分支创建必须同时固定 `source_ref_id` 与明确 `base_commit_id`，校验基点属于来源 Ref 当前头部的同数据集祖先链，并持久化创建幂等键。Workspace 与 Commit Request 必须保存不可替换的 `target_ref_id`，最终提交按目标 Ref 的头部和 `lock_version` 做 CAS。分支归档只允许 WORK Ref 从 ACTIVE 到 ARCHIVED，main 不可归档，归档不删除快照、发布或实验依赖。

Manifest v3、Changeset v1、Merkle v1、ReleaseCommitment 和 archive-v1/v2/v3 测试向量不变。发布、导出和实验输入继续固定具体 `commit_id` 与摘要，不能在执行中解析可变分支名。首轮实现证据以参考实现行为测试、OpenAPI 生成校验和 `branching-migration.sql` 为限，真实 ORM、Temporal、HTTP、Besu、Foundry 和部署信任根仍未完成。

受影响入口：03 数据模型、`docs/contracts/branching-migration.sql`、`build_openapi.py`/`openapi.yaml`、`errors.md`、`docs/reference/version_control.py` 及其行为测试。性能收益不预设百分比，需按方案第 12.2 节实验固定总请求量、对象规模和资源口径后再评估。

## D-083 工程实施前的交付顺序与研究范围（2026-11-19）

在 D-082 的单父命名分支和 D-035/D-066 的两阶段摘要基础上，先验证分支迁移、持久化和恢复契约，再用真实服务贯通发布与独立核验，随后测量完整物化和稀疏读取的成本。设计评审发现的两条迁移失败路径及恢复请求字段偏差已在工程实施前修复。数据库回归、请求格式与参考模型已有证据；进入工程阶段后验收实际 ORM、HTTP 和跨服务行为。[总体设计 §12](./02-system-overall-design.md#12-分阶段交付)

| 方向 | 本次采纳的安排 | 重新立项的依据 |
|---|---|---|
| 成员存储与清单 | 保留 COMMITTED 完整物化。实测数据库容量和写放大；另用辅助索引完成 E1c 稀疏导出对照。 | 容量超出采数前登记的预算，再提物理结构共享。E1c 的瓶颈和收益门槛同时达到，再提交权威清单协议提案。 |
| 分支与标注 | 共建一份结果使用同 Ref 的多 Workspace。已分化的成果在 P3 可试验选择来源对象、校验目标影像、人工复核后提交到目标分支。 | 若需独立证明双亲历史，另定双亲绑定、Changeset 重放和证据包规则。 |
| 科研来源 | 首选扩展示范为一次确定性加工，复用现有实验记录，保存可取回的运行材料和对象级输入输出。 | 以干净环境重跑和输出校验评价可复做程度，再决定是否扩至多步血统。 |
| 核验与隐私 | FULL 和 EVIDENCE_REPLAY 按既有职责验收。文件读回抽样仅作可选巡检实验；去标识采用具名配置与可复查的检查范围。 | 若研究零知识证明，须明确其可验证谓词、与输入数据的绑定，以及仍需人工检查的内容。 |
| 发布治理与联邦存储 | 首版按单机构发布、独立固定信任根设计，分别验证交易准入、密钥轮换和一次锚定。 | 有明确的跨机构授权或副本需求后，分别定义签发角色、阈值，以及副本位置、访问权限和对账规则。 |

本决定更新需求、总体设计、数据模型说明和研究计划。已有协议向量继续用于复算；此前的算法结果及原生数据库基线沿用其原始测量条件。新迁移、服务故障恢复和多机构部署均须用各自的运行证据评价。[研究设计](./04-research-design-and-open-questions.md) · [数据模型与分支规范](./03-data-model-and-version-specification.md)

## D-084 实施前服务契约补充（2026-11-26）

基线 36 表加 D-082 分支请求表共 37 表。本次以第三段迁移补充回执及请求约束。独立签名器管理机构私钥和跨 Anchor 的钱包 nonce，Temporal 承载后台任务，服务端计算影像语义并代理版本浏览。去标识结论复用不可变导入审计。优先验收真实 ORM 往返和 HTTP，保留原始协议向量。[实施顺序](./02-system-overall-design.md#122-实施顺序) · [契约及验收入口](./contracts/README.md)

## D-085：实施前契约收口与 Stage 0 环境就绪（2026-11-27）

在不改变五段冻结协议（Manifest v3 / Changeset v1 / ObjectState v1 / Merkle v1 / Subset Manifest v1 / ReleaseCommitment v3）及 `archive-v1/v2/v3` 测试向量的前提下，完成进入 Stage 1 编码前的 P0/P1/P2 契约收口、绿地基线与工程脚手架落地：

1. **认证、角色边界与数据集级内容隔离**：`users` 增加 `platform_role`（`RESEARCHER`/`DATA_STEWARD`/`REVIEWER`/`SYS_ADMIN`）及成对局部唯一 `oidc_issuer`/`oidc_subject`；明确 `SYS_ADMIN` 运维权限与数据集数据访问正交隔离。新增 `dataset_subjects` 替代扫描 `audit_events` JSONB，新增 `dataset_file_objects` 阻断跨数据集 SHA-256 内容探测与劫持（拒绝返回 `422 FILE_NOT_IN_DATASET` 或 `403 FORBIDDEN`）；`data_objects.object_type` 扩展包含 `OTHER`。
2. **通用 HTTP 幂等与异步任务持久化**：新增只追加冻结的 `idempotency_records`（`POST`/`PATCH`/`DELETE` 全量强制 `Idempotency-Key`）、`export_jobs` 与 `evidence_build_jobs`；`release_requests.idempotency_key` 由全局唯一收窄为 `UNIQUE(dataset_id, requested_by_user_id, idempotency_key)`。全库经 `mvm_004`（`pre-impl-readiness-migration.sql`）增至 **42 表**，同时交付无历史过渡包袱（0 条 `NOT VALID`、无 `request_digest_version=1`）的 42 表全新绿地基线 `greenfield-baseline.sql`。
3. **OpenAPI 完整闭环与放弃流程修正**：`build_openapi.py` / `openapi.yaml` 扩展至 **49 paths / 59 operations / 82 schemas / 33 error codes**，补齐数据集更新/归档、独立物理文件上传（`POST /datasets/{id}/files`）、工作区变更/暂存/关闭、Commit Changeset 与验证历史及实验列表共 8 个端点；`AbandonRelease` 改为调用方仅提交原因与预期状态，由服务端关闭签名栅栏并自行组装持久化不可变放弃证据；补齐 `CommitRequest`（`target_ref_id` 及三摘要）、`UserProfile.platform_role`、`DatasetRef`、`ChainTransaction`（不可变 `prepared_at` 与可空 `submitted_at`）及 `ReleaseRequest`/`ReleaseRecord` 的 `anchor_status`。
4. **`RECONCILE_FAILED` 原子传播与 DICOM 按文件投影**：`release_requests.status` 与 `release_records.status` 均允许 `RECONCILE_FAILED`，`protect_release()` 与延迟触发器 `check_release_end()` 强制三张发布表在未确认态及已确认态异常时原子同步迁入终态 `RECONCILE_FAILED`（保留冻结字段并继续占槽）；`studies`/`series`/`image_instances` 取消全局 DICOM UID 唯一约束并增加 `image_instances.file_object_id UNIQUE`，支持同 `SOPInstanceUID` 多合法版本共存。
5. **链上合约发布者白名单防抢注**：`AnchorRegistry` 构造函数固定只读 `authorizedPublishers` 白名单（空/零地址回滚 `InvalidPublisherConfig()`），在 `PublisherMismatch` 与业务键检查前执行检查 0 `UnauthorizedPublisher(msg.sender)`，阻止未授权账户抢注 `commitmentByDatasetCommit`；不修改 `anchorVersion` 12 参数 ABI 与链上承诺编码，Foundry 用例扩至 14 项（源码落于 `packages/contracts/`，宿主机待安装 `forge` 后执行）。
6. **100K 写入优化与交叉轴实验矩阵**：将 `changeset_items`/`commit_items`/`manifest_entries` 的逐行插入触发器替换为 PostgreSQL 16 `AFTER INSERT ... REFERENCING NEW TABLE AS new_rows FOR EACH STATEMENT` 语句级转换表触发器（兼容批量 `COPY`，200K 次父校验降至每语句 1 次）；`04` 文档细化 100K 交叉轴实验矩阵（E1b 以 `N_t=10K, K≥100` 为主并发扫描 + `100K` 定点边界点；E4 以 `1K/10K × H=1/10/100` + `100K × H=1/10` 保障三档 R²/残差拟合与 CPU/I/O 拆分，`100K × H=100` 为单次/预算边界压力测试）。
7. **MVP 技术栈精简与 Stage 0 脚手架**：移除未使用的前端 Viem、MVP 暂缓 Redis，将 Prometheus/Grafana 归入 `research` 可选 `monitoring` profile；落地 `crates/hash-engine/`（Rust 流式 SHA-256/BLAKE3 + RFC 8785 JCS + Merkle v1，`cargo test` 7/7 通过）、`infra/docker/`（`dev`/`research` Compose 与 Linux `Dockerfile.python`）、`infra/scripts/preflight-check.ps1`、受 `MVM_ENV=dev|test` 保护的 `services/oidc-mock/`（6/6 测试通过）及 `services/{api,worker,signer}/`、`packages/protocol/`、`apps/web/` 骨架。

受影响入口：`docs/01`–`05`、`07`、`README.md`、`docs/README.md`、`docs/contracts/`（`pre-impl-readiness-migration.sql`、`greenfield-baseline.sql`、`build_openapi.py`/`openapi.yaml`、`errors.md`、`contract-branches.md`、服务契约与验证驱动）、`packages/contracts/`、`crates/hash-engine/`、`services/`、`packages/protocol/`、`apps/web/`、`infra/`。五段冻结协议哈希零改动。

## D-086：五语协同、双端互补目标架构（2026-12-22）

本决定把工程启动后的终局形态固定为“桌面科研工作台 + Web 审阅与专业影像门户”，并将 C# / .NET 8 设为唯一业务事实源。该决定是目标设计，不表示业务系统已经开工或目标组件已经实现。

1. **双端边界**：Avalonia 11 + .NET 8 桌面端负责本地大批量扫描、去重、Workspace/Staging、结构化 Diff、2D 核对和证据包离线核验；Next.js Web 端负责审核、发布状态、验证报告、血缘视图和 OHIF/NiiVue 研究级影像入口。两端通过 REST/OpenAPI 和 DICOMweb 接入，不直接拥有数据库、对象存储或链上写权限。
2. **唯一业务事实源**：ASP.NET Core 8、EF Core/Npgsql、OIDC/RBAC、审计、幂等、版本状态机和对外 API 归 .NET 主干所有。现有 Python FastAPI/Worker/Signer 目录只作为 Stage 0 契约参考和迁移垫脚石，不能与 .NET 形成并列业务主干。
3. **语言职责**：Python 退回 `pydicom`/`nibabel` 专业质检 Activity、科研 SDK 和 PyTorch/MONAI 实验脚本；Rust 以稳定 C ABI 提供流式 SHA-256/BLAKE3、受限 JCS 和 Merkle v1 纯计算；TypeScript/Next.js 只负责 Web 体验；Solidity 只负责链上轻量承诺。语言数量本身不构成论文贡献。
4. **可靠编排与签名隔离**：C# Temporal Worker 负责发布、验证、证据包、Outbox、状态协调和回执对账；Python Activity 负责医学影像专业解析；C# Signer/Nethereum 隔离机构私钥并串行管理 nonce；Besu 继续只保存轻量承诺和事件。
5. **迁移顺序**：先以纯 C# 协议核、.NET 最小业务主干、Avalonia 工作台、C# Signer、单节点 Besu 和离线核验完成垂直闭环，再补齐 OpenAPI 59/59、Next.js/OHIF/NiiVue、Temporal/影像链路，随后接入 Rust C ABI 加速并开展观测和论文实验。保留 Manifest v3、Changeset v1、ObjectState v1、Merkle v1、Subset Manifest v1、ReleaseCommitment v3、42 表表结构、OpenAPI 数字和 `archive-v1/v2/v3` 向量；性能实验记录的 `implementation` 非协议枚举为 `PYTHON_HASHLIB`、`CSHARP_PIPELINES` 和 `RUST_C_ABI_RAYON`。每个目标模块通过契约回归后再降低旧 Python 入口的优先级。

详细边界、目录、阶段退出证据和演示场景见[目标架构与转型迁移方案](./09-target-architecture-and-transition-plan.md)。

## D-087：五语协同终局优化、.NET 10 升级与契约闭环（2026-12-25）

在不改动五段冻结协议（Manifest v3 / Changeset v1 / ObjectState v1 / Merkle v1 / Subset Manifest v1 / ReleaseCommitment v3）、`archive-v1/v2/v3` 向量、42 表核心结构与 `AnchorRegistry` 12 参数 ABI 的前提下，面向最终成品质量修缮 D-086 引入的架构摩擦与基建隐患，坚持“五语协同、双端互补”不减配，同时让每门语言和每个客户端都位于最不可替代的边界上：

1. **影像处理拆分为两级流水线，消除同步 `201` 与 Python Temporal Worker 契约矛盾**：
   - 第一级（同步热路径，`.NET 10` 内置）：`POST /datasets/{id}/objects` 与 `/files` 保持冻结 OpenAPI 同步 `201` 语义，由 .NET 主干内置 `fo-dicom` 与轻量确定性 NIfTI-1/2 头解析器流式提取 `03 §6.2` 冻结白名单、计算 `semantic_metadata_digest`、执行基础 DICOM Tag 脱敏拦截并落盘 `IMPORT_CHECK` 审计；
   - 第二级（异步深度质检与科研流水线，独立 `Temporal Python Worker`）：通过独立队列 `mvm-imaging-qc` 与 `mvm-research-pipeline` 承担 C# 生态难以替代的能力——`pydicom` 像素级烧录文字/PHI 风险扫描与复杂压缩传输语法校验、`nibabel`/`SimpleITK` 3D 体素与标注 Mask 空间几何一致性核查、`MONAI`/`SimpleITK` 确定性影像加工流水线，以及 `medprovenance-sdk` 训练端接入；
   - 跨语言语义一致性：建立合成 DICOM/NIfTI 黄金样本测试，校验 .NET 同步解析与 Python `pydicom`/`nibabel` 产出的 `semantic_metadata_digest` 100% 逐字节一致。
2. **新增数据集作用域秒传预检契约（OpenAPI 50 paths / 60 ops / 86 schemas / 33 errors）**：新增 `POST /api/v1/datasets/{dataset_id}/files/preflight`，接受批量 `{sha256, size_bytes}`（上限 1000 项，须具上传权限并携带 `Idempotency-Key`），仅查询当前数据集授权域（`dataset_file_objects` ∪ 本数据集历史 Commit 成员）中的 `READY` 文件，严禁探测全局 `file_objects`；使 Avalonia 桌面端“本地扫描 + 同数据集秒传去重”在零跨库侧信道前提下形成闭环。
3. **双端体验精细分工**：Avalonia 11（`.NET 10`）聚焦“本地大体积 + 上传前 + 断网离线”——本地流式扫描、预检秒传、本地 2D DICOM/NIfTI 切片快检（窗宽窗位、切片滑动、标注叠加、上传前初检）、类 Git 工作区/Diff/检出与离线证据核验，并一键联动 Web 固定 Commit；Next.js Web 聚焦“零安装协作 + 研究级 3D/MPR + 审阅审计”——OHIF MPR/3D、NiiVue、双 Commit 并排影像/语义对比、发布监控、验证报告与血缘视图。
4. **平台主干升级 `.NET 10 (LTS)` 与 SQL-First 双轨持久层**：鉴于 `.NET 8` 已于 2026-11 到达支持终点且宿主机已部署 `.NET 10.0.116` SDK，全栈 .NET 目标升级为 **`.NET 10 (LTS)` / `ASP.NET Core 10`**；持久化明确以 `greenfield-baseline.sql` + 原生 SQL 迁移为唯一 DDL 真源（禁止 EF Core Code-First 接管 PG `DOMAIN`/延迟约束/触发器），常规查询使用无追踪 EF Core 10 或 Dapper，100K 成员快照写入、Ref CAS、Release 三表同步与验证定稿统一走 Npgsql 原生事务 + `NpgsqlBinaryImporter`（`COPY`）。
5. **Rust C ABI 流式句柄化与 E3 基准隔离**：`crates/hash-engine/` 新增稳定 C ABI（`src/ffi.rs`）与不透明流式构建器 `MerkleV1Builder` / `mvm_merkle_builder_*`（支持逐条或 L0 预计算 32 字节叶哈希喂入，消除 100K 条目跨 FFI 传大 JSON 字符串的序列化开销），并引入线程本地 64 KiB 缓冲与线程池缓存；新增单算法隔离基准接口 `benchmark_hash_files_single`，规定 E3 冷读实验严禁同次调用顺序遍历多算法，并显式记录 Python/C#/Rust 三方的 SHA-NI 硬件指令集状态。
6. **最小权限基建、预检与文档收口**：`docker-compose.dev.yml` 与 `init-roles.sh` 将 Temporal 隔离至专用非超级用户角色与独立 `temporal`/`temporal_visibility` 数据库，将 MinIO 拆分为 root 凭据与无 `mvm-datasets` 删除权的受限应用 IAM 账号；新增根目录 `.dockerignore`；更新 `infra/scripts/preflight-check.ps1` 检查 `.NET 10 LTS` 并将 `maturin` 归为可选遗留项；清理 `02 §4.4` 残留的 `Pydantic` 表述并在 `02`/`09` 显式索引 `configuration-contract.md §3` 构造白名单密钥轮换流程。

受影响入口：`docs/01`、`02`、`04`、`05`、`07`、`09`、`README.md`、`docs/README.md`、`docs/contracts/`（`build_openapi.py`、`openapi.yaml`、`validate_contracts.py`、`imaging-ingest-contract.md`、`background-jobs-contract.md`、`README.md`）、`crates/hash-engine/`、`.dockerignore`、`.env.example`、`infra/docker/docker-compose.dev.yml`、`infra/docker/postgres/init-roles.sh`、`infra/scripts/preflight-check.ps1`。五段冻结协议哈希零改动。

## D-088：基于真实医学影像子集的接入、语义规范化与渲染适配细则（2026-12-25）

针对已拉取的 7 个公开医学影像子集 + 1 个冒烟子集（`datasets/` 内 7 个主子集共 136 病例、104,835 个影像/标注文件、6.66 GiB 及 12 个辅助文件，其中 `prostatex-subset` 单集提供 111 例完整患者、100,633 个 100% 唯一真实 DICOM / 4.59 GiB，使 `1K/10K/100K` 规模轴均可在 `< 10 GiB` 内全真实落地）的实测字节分析，在不改变五段冻结协议、`archive-v1/v2/v3` 向量、42 表 DDL 或 OpenAPI 操作数量的前提下，固化以下 6 项实施细则（权威细则见 [imaging-ingest-contract.md §6](./contracts/imaging-ingest-contract.md#6-基于真实医学影像子集的接入与跨语言提取细则d-088)）：

1. **DICOM 提取层级、模态→`role` 映射与三级标注目标解析**：`03 §6.2` 8 键语义对象严格按顶层 Tag 直接读取（不递归展开多帧 `Shared/PerFrameFunctionalGroupsSequence`，嵌套参数放 `metadata_snapshot.technical`）；`CT`/`MR`/`PT`/`CR`/`DX`/`US`（含 Secondary Capture）映射为 `image`，`SEG` 与 NIfTI 掩码映射为 `annotation`，**`SR`（结构化报告，无像素且常同时引用 `CT` 与 `SEG`）映射为 `metadata`**，规避跨角色 `annotation_targets` 冲突；导入器支持“显式 SOP 引用自动展开 / 同病例 `FrameOfReferenceUID` 辅助匹配确认（覆盖 ReMIND 零 SOP 引用 SEG）/ 目录与多模态配对（覆盖 CT-ORG `1→1` 与 BraTS `1→4`）”三级解析。
2. **跨语言数值规范化算法**：固化 DICOM `DS` 精确十进制规范化（补前导零如 `.999 → 0.999`、`-0 → 0`、去小数尾零、禁用科学计数法）与 NIfTI 矩阵规范化（与 `nibabel` 同公式的 `float64` `qform` 四元数矩阵、6 位小数 half-to-even 量化、去尾零、IEEE-754 `-0.0 → 0`、16 元素一维行优先数组），以 `remind`/`ct-org`/`brats`/`lidc` 真实样片作 C# vs Python 语义一致性回归基线。
3. **具名去标识 Profile 与像素 OCR 分流**：预置 `tcia-idc-ps315-v1` 放行 `PatientIdentityRemoved=YES` 的合规伪标识（含 `ProstateX-*`），并对上游 `dcmqi/QIICR` 衍生 `SEG` 缺失可选 `(0012,0062)` 标签的实测场景（161 份 `SEG`）在无高危 PHI 且 ID 合规前提下放行并留痕，避免一刀切误杀公开脱敏数据；异步 Python Worker（`mvm-imaging-qc`）自动将 `Secondary Capture`、`RGB`（如 `Lung-PET-CT-Dx` 468 张融合彩图）或缺失 `BurnedInAnnotation=NO` 的对象送入高优先级像素烧录文字 OCR 队列。
4. **双端渲染能力矩阵**：Avalonia 桌面端本地 2D 快检覆盖 16-bit `MONOCHROME2`、8-bit `RGB`（SC）、1-bit `MONOCHROME2`（SEG 叠加）、8-bit Multi-frame（ReMIND US 55–140 帧）与无像素 `SR` 树视图；Web 端 OHIF/Orthanc 按 `SOPClassUID` 区分 3D MPR 序列与 2D SC/RGB 截图。
5. **大文件流式上限、预检分片与 Windows 长路径**：ASP.NET Core 10 单文件流式上传上限 ≥ 512 MiB（覆盖 60.51 MiB `ct-org` NIfTI）；桌面端按 1000 项自动分片调 `preflight`（覆盖 `lung-pet-ct-dx` 2,143+ 文件）；桌面端启用 `longPathAware=true`，Rust `crates/hash-engine/` 新增 Windows `\\?\` 长路径打开回退与 >260 字符路径单测。
6. **辅助文件与非标准 JSON/全库 ZIP 边界**：`.xlsx`/`.xls`/`.txt`/`.xml`/`.zip` 归类为 `format="OTHER"`；含非法 `NaN` 的外部 `SOURCE_MANIFEST.json` 不得直接写入 `metadata_snapshot`；全库 XML 压缩包默认整包归档为 `role="metadata", format="OTHER"`，仅在按当前数据集病例过滤后才展开为 `role="annotation"`。

受影响入口：`docs/contracts/imaging-ingest-contract.md`、`docs/contracts/build_openapi.py`/`openapi.yaml`、`docs/02`、`04`、`05`、`09`、`docs/README.md`、`README.md`、`datasets/README.md`、`crates/hash-engine/`。五段冻结协议哈希零改动。

## D-089：100K 批量版本控制契约、质检隔离门禁、绿地 SQL 晚锁/GC 与跨语言细则补全（2026-12-26）

在保持五段冻结协议（Manifest v3 / Changeset v1 / ObjectState v1 / Merkle v1 / Subset Manifest v1 / ReleaseCommitment v3）、`archive-v1/v2/v3` 向量与 42 表物理表总数零改动的前提下，面向已就位的 `prostatex-subset`（100,633 真实 DICOM）落地 100K 写入契约闭环、两级质检时间差门禁与 4 项细节修缮：

1. **消除 100K 串行工作区瓶颈与秒传新对象断链（OpenAPI 53 paths / 63 ops / 93 schemas / 34 errors）**：
   - 新增 `POST /datasets/{dataset_id}/objects:batch-register`（上限 1000 项，允许引用 `preflight` 命中的本数据集既有 `READY` `file_object_id` 免传字节批量注册新 UUIDv7 对象，服务端复核归属、摘要与权威语义）；
   - 新增 `POST /workspaces/{workspace_id}/changes:batch`（单批 1–1000 项，单事务校验并推进一次 `workspace_lock_version`，将 `prostatex-subset` 100K 变更从 100,633 次串行请求降至 101 次批量调用）；
   - `StageRequest` 增加 `stage_all=true` 全量暂存选项，新增 `POST /workspaces/{workspace_id}/staging:unstage-batch`（支持指定批量或 `unstage_all=true`）；
   - 修复 `ChainTransaction.tx_hash` 为 `nullable(TX)`，与 `greenfield-baseline.sql` / `signing-service-contract.md` 的 `PREPARED` 态契约严格对齐。
2. **闭合同步 `201` 放行与异步 `mvm-imaging-qc` 深度质检的时间差门禁**：
   - 新增 `409 FILE_QUARANTINED`（`FileQuarantinedError`，错误码增至 34 项）；工作区变更、批量对象注册与链上 Release 受理/执行（`LoadFrozenCommitActivity`）强制复核引用文件 `content_status='READY'`，阻断已被深度质检/人工隔离为 `QUARANTINED` 的对象继续进入新快照或上链；
   - `greenfield-baseline.sql` 在 `new_changeset_item`/`new_commit_item`/`new_manifest_entry` 语句级转换表触发器内零逐行开销地一次性校验新引用 `file_objects.content_status='READY'`（允许新版本删除或替换已被隔离的历史对象）；事后检出高危 PHI 时置 `QUARANTINED` 并追加不可变 `VERSION_ADVISORY_RECORDED` 审计，区分技术完整与合规可用。
3. **42 表绿地基线 100K 晚锁顺序、受控 GC 状态与证据防重索引**：
   - 确立 100K 最终提交事务的**晚锁 `dataset_refs` 顺序**（无锁预检过期 Ref → 写入头行并 `COPY` 200K 成员行 → 最后单行锁并 CAS 更新 `dataset_refs` + 工作区/请求/审计），将目标 Ref 锁持有窗口压缩到单行更新与延迟校验；
   - `file_objects.content_status` 增补终态 `PURGED`，由 `freeze_file_identity()` 强制仅从未被任何正式版本/验证/实验/活跃任务/READY 索引引用的临时或已淘汰对象可迁入，在严守不可变资产禁删红线下打通失败候选与缓存回收；
   - `evidence_build_jobs` 新增部分唯一索引 `evidence_build_jobs_one_active(commit_id, expected_manifest_digest) WHERE status IN ('PENDING','RUNNING')`，消除并发重复构建同一大证据包。
4. **跨语言语义细则、双端渲染与数据/Rust 细节收口**：
   - 清理 `datasets/prostatex-subset/` 残留的 256 个 `s5cmd` 下载临时文件（精确保留 100,633 个 `.dcm`），并将忽略 `*.dcm[0-9]+`/`*.part`/`*.tmp` 与拦截 0 字节文件写入桌面扫描器规范；
   - 将 `ProstateX` 科学计数法 `IOP`（如 `2.003351e-010`，.NET 侧须用原始串 + `NumberStyles.Float` 解析 `decimal`）纳入跨语言黄金样片，补全 NIfTI `datatype` 整数码→小写字符串映射表（`2→uint8`、`4→int16`、`512→uint16` 等）、`mvm-imaging-qc` NIfTI `sform/qform` 优先级有效仿射校验（覆盖 `BraTS2021_00012_seg`）及 Avalonia `ct-org` `scl_slope`/`scl_inter` 线性 HU 还原；
   - 修复 `crates/hash-engine/src/hashing.rs` 中 Windows `\\?\` 长路径回退对 `.` / `..` 相对段的词法规整，新增深路径含相对段单测（`cargo test --locked` 11/11 PASS）。

受影响入口：`docs/contracts/`（`build_openapi.py`、`openapi.yaml`、`errors.md`、`validate_contracts.py`、`greenfield-baseline.sql`、`object-state-mapping.md`、`workflow-contract.md`、`background-jobs-contract.md`、`imaging-ingest-contract.md`、`README.md`）、`docs/02`、`03`（非冻结节）、`04`、`05`、`09`、`docs/README.md`、`README.md`、`datasets/README.md`、`crates/hash-engine/`。五段冻结协议哈希与 `archive-v1/v2/v3` 向量零改动。

## D-090：Git + Scion 融合增强与六项医学影像领域版本控制扩展（2026-12-26）

在不修改五段冻结协议（Manifest v3 / Changeset v1 / ObjectState v1 / Merkle v1 / Subset Manifest v1 / ReleaseCommitment v3）、不改变 `AnchorRegistry.sol` 12 参数 ABI、保持 42 表物理表总数零新增的前提下，系统化吸收 Git 的密码学可验证不可变快照模型与 Anthropic Scion（2026-10）的服务端中心化 WAL/Changeset、可重建 Derived Data、稀疏按需虚拟化、高吞吐语义审阅（Antique 思路）及多级内容缓存思想，一次性将六项面向医学影像与 AI 训练场景的版本控制扩展正式纳入契约、架构与论文实验方案：

1. **带实时完整性校验的临床语义稀疏虚拟挂载（Proof-Carrying Clinical-Sparse Mount）**：
   - OpenAPI 新增 `POST /datasets/{dataset_id}/commits/{commit_id}/views:resolve`（强制绑定 `expected_manifest_digest`、支持按 `case_ids`/`roles`/`formats`/`modalities`/`split_tag` 过滤并默认排除 `QUARANTINED`，返回按冻结 **Subset Manifest v1** 计算的 `subset_manifest_digest` 与分页成员及可选短期授权下载链接）；
   - `medprovenance-sdk` 提供 `ProofCarryingDataset`（PyTorch/MONAI `DataLoader` 适配器）并与 `mvm-cache-daemon`（可选 Windows ProjFS/WinFsp 或 Linux FUSE 只读虚拟目录）联动，在首次读取文件时按需拉取并由 Rust `mvm_hash_engine` 流式核验 `sha256 == entry.sha256`（失配 fail-closed 阻断），无需全量下载整个 100GB 数据集即可安全训练。
2. **病例级轻量 Merkle 包含证明（544 B 审稿人抽检协议）**：
   - `greenfield-baseline.sql` 扩展 `derived_indexes.index_type` 支持 `'MERKLE_TREE'`（`check_index()` 同时支持单版本 `FULL_SNAPSHOT` 构建与沿父 `MERKLE_TREE` 的 L0 `INCREMENTAL` 递归构建，可丢弃重建，不改变 `Merkle v1` 冻结协议）；
   - OpenAPI 新增 `GET /datasets/{dataset_id}/commits/{commit_id}/proofs/merkle`（按 `object_id` 或 `case_id` 分页导出冻结 `Merkle v1` 包含路径；100K 规模单叶仅需 `17 × 32 B = 544 B`），允许外部验证者在不下载完整数据集的情况下离线对照链上 `merkleRoot` 与 `trust-root.json` 毫秒级验真单个争议病例；Stage 2 在 `crates/hash-engine` 增补 `verify_merkle_inclusion_proof_v1` C ABI。
3. **人机双轨 WAL Staging 与 Antique 风格语义异常折叠审阅**：
   - `greenfield-baseline.sql` 的 `workspace_changes` 增补非协议协作列 `actor_kind`（`HUMAN`/`QC_WORKER`/`AI_AGENT`，默认 `HUMAN`）、`source_layer`（默认 `'default'`）与 `provenance_meta`（JSONB 对象，记录 Worker/模型/规则版本与置信度，不进入冻结 Manifest v3/Changeset v1）及联合索引 `workspace_changes_triage`；
   - `StagingPreview` 扩展 `semantic_triage`（按病例/序列/来源角色/叠加层与 6 类异常桶折叠 100K 变更，区分 `BLOCKING` 与 `WARNING`，自动折叠全绿项、仅高亮异常切片供人工裁决），使机器吞吐写入与人类聚焦审阅形成闭环。
4. **领域感知防泄露门禁（Subject-Split Guard / 跨病例重复像素检测）与分层叠加工作区**：
   - 新增错误码 `409 SUBJECT_SPLIT_LEAKAGE`（`SubjectSplitLeakageError`，OpenAPI 错误码增至 35 项）与接口 `POST /datasets/{dataset_id}/splits:validate`，在固定 Commit 上同时检验跨划分零病例重叠（`case_id`/`subject_id` 互斥）及零物理影像像素重合（`sha256` 互斥，直接拦截类似 `lidc-idri` 跨病例重复像素污染），通过时输出各划分冻结 `Subset Manifest v1` 摘要；
   - `StagingPreview` 同步返回 `domain_guard_checks`；`StageRequest` 增加 `source_layers` 选项，支持按逻辑叠加层（如 `raw-imaging`/`annotations`/`curation`）独立暂存，提交冻结时扁平化为标准 Manifest v3。
5. **病例撤回 / 脏数据“爆炸半径反演”与一键合规重训工作区（Blast Radius & Compliance Unlearning）**：
   - `greenfield-baseline.sql` 增补 `commit_items_case_lookup`、`commit_items_file_lookup` 与 `experiment_inputs_commit_lookup` 索引支撑毫秒级反向血缘检索；
   - OpenAPI 新增 `GET /datasets/{dataset_id}/subjects/{subject_id}/blast-radius`（沿 `CASE_HISTORY` 与实验输入/运行血缘反查受影响的 Commit、Ref 头部、链上 Release 与 ExperimentRun）与 `POST /datasets/{dataset_id}/subjects/{subject_id}/redaction-workspace`（在目标 Ref 当前头原子创建清理工作区，预填该病例全部对象的 `DELETED` 变更与 `SUBJECT_REDACTION_INITIATED` 审计，提交后产生干净新 Commit 供重训/Machine Unlearning，并对接 D-089 `PURGED` 受控 GC 审批流；历史链上锚点保留不可抵赖审计留痕）。
6. **零信任三层内容寻址缓存拓扑（`mvm-cache-daemon → 实验室 LAN Cache → 中心 MinIO`）**：
   - 借鉴 Scion 三级缓存架构（`daemon → regional cache → authoritative server`），在目标架构与部署中引入本机 CAS 守护进程 `mvm-cache-daemon` 与实验室局域网只读穿透缓存代理（按授权短链 + 不可变 `sha256` 键缓存）；所有一/二级缓存命中均由本地 Rust `mvm_hash_engine` 实时校验 `sha256`，失配自动回源并告警，做到**缓存无需被完全信任、权限绝不被缓存绕过**。

受影响入口：`docs/contracts/`（`build_openapi.py`、`openapi.yaml` 扩至 **58 paths / 68 ops / 115 schemas / 35 errors**、`errors.md`、`validate_contracts.py`、`greenfield-baseline.sql` 仍为 **42 表**、`README.md`）、`docs/01`、`02`、`04`、`05`、`07`、`09`、`docs/README.md`、`README.md`。五段冻结协议哈希与 `archive-v1/v2/v3`、`l0-v1` 向量零改动；`packages/contracts/` 14 项 Foundry 测试已在宿主机实跑全绿。

## D-091：经用户批准的协议升级——病例分片双层 Manifest v4 + CaseShard v1 + Merkle v2（2026-12-26）

1. **原决策**：`D-053`–`D-090` 冻结扁平 `Manifest v3 (3.0)` 与位置式 `Merkle v1 (1.0)`；每版 100K 清单约 40 MB、删除/中间插入必退化为全库 $O(N)$ 重算、`H=100` 离线证据包约 4 GB。
2. **修改原因**：在保留 `Changeset v1`、`ObjectState v1`、`Subset Manifest v1` 与链上 12 参数 `AnchorRegistry` ABI 形状的前提下，经用户明确批准升级清单与 Merkle 协议，利用医学影像天然的 `Dataset → Case → Object` 层级彻底解决 100K 扁平清单与位置式 Merkle 树的结构瓶颈，同时将 `v3/v1` 保留为论文 E1c/E1d 的扁平基线对照。
3. **新决策**：
   - **病例分片 `CaseShard v1 (1.0)`**：按 `case_id` 生成不含版本/父提交身份的不可变内容寻址分片（`case_manifest_digest = SHA256(JCS(case_shard_object))`，复用既有 9 字段条目与 `0x00`/`0x01` 下层二叉树得到 `case_merkle_root`），未变更病例在跨版本编辑、删除与历史恢复时 100% 逐字节结构共享；
   - **顶层 `Manifest v4 (4.0)`**：11 个固定顶层字段（含 `total_entry_count` 与按 `case_id` 排序的 `case_shards[]` 四字段承诺引用）；100K `prostatex-subset`（111 例）顶层清单体积由 ~40 MB 降至 ~25 KB（约 1,600×），100 步离线证据包共享不可变分片降至 $O(H \cdot C + N_0 + \Sigma \Delta_{\text{case\_entries}})$；
   - **双层 `Merkle v2 (2.0)`**：新增 `0x03` 病例分片域分离字节（`SHA256(0x03 || JCS(case_shard_ref))`）与空树标签 `MVM-MERKLE-V2-EMPTY`，任意删除/中间插入不再退化为全库 $O(N)$，保持“恢复版本 `merkle_root` 一致、`manifest_digest` 重算”不变量，并原生支持下层 `case_siblings` + 上层 `dataset_siblings` 两级轻量包含证明（100K 单叶 ~544 B，整病例抽检 ~224 B 上层兄弟节点）；
   - **全栈可执行契约与双协议兼容**：
     - `AnchorRegistry.sol` 12 参数 ABI 不变，新增 `MANIFEST_SCHEMA_V4 (0x0400 = 1024)` 与 `MERKLE_SCHEMA_V2 (0x0200 = 512)`，严格成对放行 `(V4, M2)` 与 `(V3, M1)`，拒绝混配；Foundry 用例扩至 **15/15 PASS**；
     - `crates/hash-engine/` 落地 `merkle_tree_summary_v2`、`verify_merkle_v2_inclusion_proof` 及 C ABI `mvm_merkle_v2_root_from_shards`/`mvm_verify_merkle_v2_proof`（`cargo test --locked` **12/12 PASS**）；
     - `docs/reference/manifest_v4.py`（6/6 PASS）与只读冻结向量 `docs/fixtures/archive-v4/`（68/68 PASS）建立跨 Python/Rust/Solidity 三方一致基线，`archive-v1/v2/v3` 与 `l0-v1` 原样保留；
     - `greenfield-baseline.sql` 保持 **42 表**，在 `manifests` 新增 `case_shard_count`/`case_shards_json` 并在 `manifests`/`chain_anchors` 强制 `(4.0, 2.0) | (3.0, 1.0)` 成对约束；
     - OpenAPI 3.1 升级至 **59 paths / 69 operations / 117 schemas / 35 error codes**（新增 `GET /datasets/{dataset_id}/commits/{commit_id}/shards` 与 `CaseShardRef`/`CaseShardPage`、两级 `MerkleInclusionProof`）。
4. **受影响文档与资产**：`docs/03`、`06`、`02`、`04`、`05`、`07`、`09`、`docs/README.md`、`README.md`、`docs/fixtures/README.md`、`docs/fixtures/archive-v4/`、`docs/reference/manifest_v4.py` & `test_manifest_v4.py`、`crates/hash-engine/`、`packages/contracts/`、`docs/contracts/`（`greenfield-baseline.sql`、`build_openapi.py`/`openapi.yaml`、`validate_contracts.py`、`README.md`）。
5. **已有实验与历史证据处理**：历史 `archive-v1/v2/v3` 向量与既有 Stage 0 基线测量均不删改，保留作为论文 E1c/E1d 的扁平 `v3/v1` 对照组；Stage 2/3 正式实验将直接开展 `Manifest v3/Merkle v1（扁平）` vs `Manifest v4/Merkle v2（病例分片）` 的同硬件同数据集实证对比。

## 变更规则

如果后续需要修改已采纳决策，应新增一条决策记录，说明：

1. 原决策；
2. 修改原因；
3. 新决策；
4. 受影响的文档、数据表、合约接口和实验；
5. 是否需要重新计算或重新执行已有实验。

## 变更历史

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-11-01 | `0.1` | 建立研究范围、版本语义、哈希策略和初始 ER 模型 |
| 2026-11-01 | `0.2` | 采用可信版本闭环优先方案，冻结 1K/10K/100K 实验基线和四节点 QBFT 方案 |
| 2026-11-01 | `0.3` | 完善 Manifest、ReleaseCommitment、权限、API、Temporal、部署和验收设计 |
| 2026-11-01 | `0.4` | 将 BLAKE3 移出正式 Manifest，冻结 Merkle v1 和跨语言测试向量，统一 EVM publisher |
| 2026-11-02 | `0.5` | 补齐数据库字段、API 契约、合约存储、工作流 Activity、部署档位、实施顺序和测试计划 |
| 2026-11-03 | `0.6` | 采用 Changeset/Workspace/Dataset Commit/Release Record 架构，明确内容寻址复用、Commit 与 Release 分离及乐观并发规则 |
| 2026-11-03 | `0.7` | 最终工程契约审查：冻结两阶段摘要职责、机构发布钱包、JCS/链上编码契约、Manifest 字段映射、实验输入快照与子集 Manifest、恢复一致性定义、四组状态机与 Merkle 向量定位；新增 fixtures 测试向量，01—06 与 README 完成交叉一致性审查 |
| 2026-11-03 | `0.8` | 最终冻结前补齐数据库契约：`release_note` 持久化、`manifests` 主键与条目外键、Release Request/Record/Anchor 关联键与 `chain_anchor_id` 可空时机、NFR-02 追溯职责拆分；补齐四类测试向量与校验脚本，形成最终审查结论 |
| 2026-11-03 | `0.9` | 收尾数据库关联完整性：`manifests` 自包含顶层字段（D-046）、ER 基数修正与 Chain Anchor / Request / Record 复合外键（D-047）、Changeset 与父版本同数据集约束（D-048）、版本号去重与测试证据报告（D-049） |
| 2026-11-04 | `0.10` | 取消 ER 图，改为覆盖 35 张表的实体关系总表（D-050）；删除两条无对应列的关系边，统一对象到文件的绑定路径；补齐影像、验证、实验、基准表的主键与唯一约束 |
| 2026-11-04 | `0.11` | 恢复完整 ER 图并改为固定坐标 SVG 生成（D-051），附 HTML 缩放查看器与 2 倍 PNG；35 行关系总表降为 §3.4 文字索引 |
| 2026-11-06 | `0.12` | Release 失败后可对同一 Commit 重新发起（D-052）：两表 `commit_id` 改为排除 `FAILED` 的部分唯一索引，`FAILED` 限定在 Chain Anchor 创建之前；测试向量链接与运行命令改指 `fixtures/archive-v1/`；修复冻结状态表断行与变更历史排序 |
| 2026-11-08 | `0.13` | 执行 D-053—D-060：完整重放、固定暂存、幂等/CAS/恢复、标注绑定、Manifest v3、性能边界、36 表 ER 和参考验证；保留 v1/v2 历史证据 |
| 2026-11-09 | `0.14` | 采纳 D-061—D-065：递归历史索引、证据包/可获取性、并发与稀疏清单实验、Scion 对照与归因；Manifest v3、Changeset v1、Merkle v1、子集 v1、ReleaseCommitment 及原向量不变。新增设计尚未实现，E1a—E1c/E4 补充实验待执行 |
| 2026-11-09 | `0.15` | D-066—D-070：选择 N_t 当前规模和保留完整物化；从普通 Release 移出历史重放，明确首次实验登记阻塞；补时间/空间模型、E1d、L0 参考验证与哈希复算来源；更正 Scion canonical URL |
| 2026-11-10 | `0.16` | D-071—D-073：固定实验登记所依据的验证记录、复合外键与终态保护，明确 Release 局部复核归属，补 e 的可识别性对照；不改冻结协议或既有算法结论 |
| 2026-11-10 | `0.17` | D-074—D-075：明确两种验证 scope 的三项 actual 来源，FULL 只增加当前文件字节检查；完成记录与差异项由数据库冻结触发器保护，增加事务提交后的直接 SQL 拒绝验收 |
| 2026-11-11 | `0.18` | D-076—D-081：报告回填、线性主链、UUIDv7、永久放弃、可执行契约、论文论证及信任根；实际验证范围见本轮报告 |
| 2026-11-19 | `0.19` | D-082 采纳命名分支与按目标 Ref 并发，保留参考行为、OpenAPI 及增量迁移规格。 |
| 2026-11-19 | `0.20` | D-083 确定工程启动后的交付顺序、首个科研扩展与按实测立项的条件，记录工程实施前完成的分支迁移和恢复驱动修复及验收。 |
| 2026-11-26 | `0.21-draft (D-084)` | D-084 实施前服务契约补充与第三段集成迁移（`integration-migration.sql`）：新定稿回执强制区块绑定、分支请求终态冻结、独立签名器/后台任务/影像接入服务契约与原生 PostgreSQL 复验。 |
| 2026-11-27 | `0.21 (D-085)` | D-085 实施前契约收口与 Stage 0 环境就绪：42 表 `mvm_004` 与绿地基线（RBAC+OIDC、`dataset_subjects`/`dataset_file_objects`、通用幂等与异步任务表、`RECONCILE_FAILED` 三表原子传播、DICOM 按文件投影、语句级 `COPY` 触发器）、OpenAPI 49 paths/59 ops/82 schemas/33 errors、`AnchorRegistry` 构造发布者白名单、100K 交叉轴实验矩阵、精简 MVP 技术栈与 Monorepo/Rust/Solidity/Docker 脚手架。 |
| 2026-12-22 | `0.22 (D-086)` | 固定五语协同、双端互补目标架构：Avalonia/.NET 桌面工作台、Next.js Web 审阅门户、ASP.NET Core 唯一业务事实源、C# Temporal Worker、Python 影像质检 Activity、Rust C ABI、C# Signer/Nethereum、Orthanc/DICOMweb/OHIF/NiiVue 与 Besu；明确业务系统尚未开工，Stage 0 Python 与契约资产只作参考和迁移承接。 |
| 2026-12-25 | `0.23 (D-087)` | 面向终局质量修缮五语协同方案：全栈升级 `.NET 10 (LTS)`；拆分为 .NET 同步头解析（保 `201`）+ Python 独立队列深度像素/3D 质检与 MONAI 流水线；新增数据集作用域秒传预检（OpenAPI 50/60/86/33）；确立 SQL-First + Npgsql `COPY` 双轨持久层；落地 Rust C ABI 流式 Merkle 句柄与单算法隔离基准；收紧 Temporal/MinIO 最小权限、补 `.dockerignore` 并更新预检脚本。 |
| 2026-12-25 | `0.24 (D-088)` | 基于 `datasets/` 实测 7 个主子集（136 例、104,835 个真实医学影像文件、6.66 GiB 与 12 个辅助文件；2026-12-26 补充 `prostatex-subset` 100,633 文件达成 `< 10 GiB` 全真实 100K 基线）固化接入细则：DICOM 顶层 8 键口径与 `SR→metadata` 角色映射、三级标注目标展开（覆盖 ReMIND 零 SOP 引用 SEG 与 BraTS 1 对 4 绑定）、跨语言 DICOM `DS` 与 NIfTI `-0.0`/`qform` 数值规范化、`tcia-idc-ps315-v1` 脱敏 Profile（含 `QIICR` 衍生 SEG 缺失 `(0012,0062)` 兼容）与 RGB SC 像素 OCR 分流、双端 5 类渲染矩阵、≥512 MiB 流式上传/1000 项预检分片与 Rust Windows 长路径回退。 |
| 2026-12-26 | `0.25 (D-089)` | 100K 批量契约、质检隔离门禁、绿地 SQL 晚锁/GC 与跨语言细则收口：OpenAPI 扩展至 53 paths/63 ops/93 schemas/34 errors（新增 `objects:batch-register`、`changes:batch`、`staging:unstage-batch`、`stage_all`、`409 FILE_QUARANTINED` 与可空 `ChainTransaction.tx_hash`）；42 表绿地基线补齐语句级 `READY` 门禁、`PURGED` 受控 GC 终态、`evidence_build_jobs_one_active` 与 100K 晚锁 `dataset_refs` 顺序；清理 `prostatex-subset` 256 个 `s5cmd` 临时残留，补齐 `ProstateX` 科学计数法黄金样本、NIfTI `datatype` 映射、`BraTS` 仿射优先级、`ct-org` `scl_slope` 渲染及 Rust Windows `\\?\` 词法相对段规整（`cargo test` 11/11）。 |
| 2026-12-26 | `0.26 (D-090)` | Git + Scion 融合增强与六项医学影像版本控制扩展（五段冻结协议与 42 表总数零改动）：OpenAPI 扩展至 **58 paths / 68 ops / 115 schemas / 35 errors**（新增 `views:resolve`、`proofs/merkle`、`splits:validate`、`blast-radius`、`redaction-workspace`、`StagingPreview` 语义异常折叠与防泄露门禁、`StageRequest.source_layers`、`IndexItem.MERKLE_TREE` 及 `409 SUBJECT_SPLIT_LEAKAGE`）；42 表绿地基线增补 `workspace_changes` 人机来源/分层叠加字段、`derived_indexes.MERKLE_TREE` 及反向血缘/像素重合查询索引；纳入 Proof-Carrying 虚拟挂载、544 B 病例级 Merkle 抽检、Antique 语义审阅、撤回爆炸半径/合规重训与零信任三层 CAS 缓存拓扑至总体设计、需求、研究实验与阶段路线；宿主机补齐 Foundry v1.11.0 与全栈开发依赖并通过 14/14 合约测试。 |
| 2026-12-26 | `0.27 (D-091)` | 经用户批准升级版本清单与 Merkle 协议为**病例分片双层 `Manifest v4 (4.0)` + `CaseShard v1 (1.0)` + `Merkle v2 (2.0)`**（保留 `archive-v3` 扁平基线对照、`Changeset v1`/`ObjectState v1`/`Subset Manifest v1` 及 42 表总数与合约 12 参数 ABI 形状不变）：新增 `0x03` 病例分片域分离与两级包含证明；100K `prostatex-subset` 顶层清单由 ~40 MB 压至 ~25 KB，删除/中间插入实现真正结构共享；落地 `docs/reference/manifest_v4.py`、`docs/fixtures/archive-v4/`（68/68）、Rust C ABI `mvm_merkle_v2_*`（12/12）、`AnchorRegistry.sol` 成对 `(0x0400,0x0200)|(0x0300,0x0100)` 校验（Foundry 15/15）、42 表 `greenfield-baseline.sql` 分片列与成对约束，以及 OpenAPI **59 paths / 69 ops / 117 schemas / 35 errors**（新增 `/commits/{commit_id}/shards`）。 |

