# Release Activity 可执行契约

本文件补全 02 §6.1，载体代码见 [workflow_types.py](./workflow_types.py)。它是 I/O 规格及可运行的序列化边界，尚未接入 Temporal Worker。Workflow 输入严格为 `ReleaseWorkflowInput(release_request_id, dataset_commit_id)`，Workflow ID 为 `release/{release_request_id}`。从 Load 起每一步仅接收并返回同一个 `FrozenCommitContext` 类型；不得传 ORM、数据库连接、SDK响应、私钥、签名URL或完整成员数组。Activity 外部副作用以数据库冻结行和内容寻址对象为依据，不能只信任 Workflow 传来的 stage。

成员快照通过不可变 BlobRef 传递，每项包含 ObjectState 及其 READY File Object / 存储版本定位，先验证快照对象摘要；存储定位不进入规范 ObjectState。上下文采用 JSON，不采用 pickle。`context_schema_version=1.0` 为工作流载体版本；正在运行的历史必须由保留的旧 Worker 代码接续，禁止把新版本默认字段回灌旧历史。字段与状态验证、JSON往返和额外字段拒绝可直接执行。

新建上下文从冻结清单显式读取 `manifest_schema_version` 与 `merkle_schema_version`，仅允许 D-091 的 `4.0/2.0` 或扁平对照 `3.0/1.0`。历史 JSON 同时缺少两字段时按原先的 `3.0/1.0` 解读，缺一项、混配或未知组合一律拒绝。

## Activity I/O、超时和幂等

下表超时分别为 StartToClose / ScheduleToClose / Heartbeat；时间为初版配置契约，可按部署profile统一调整但必须记录，不能对单次重试临时换口径。计算/文件阶段心跳含最后已完成块编号与固定输入摘要，仅用于恢复，不能代替文件验证。所有 Activity 都必须在副作用前检查 ABANDONED 与调度租约；数据库事务不跨 RPC。

| Activity | 输入 → 输出stage；新增结果字段 | 幂等键和副作用 | 超时 |
|---|---|---|---|
| LoadFrozenCommitActivity | ReleaseWorkflowInput → LOADED；全部冻结身份、三对象引用、网络及签名key版本 | request ID；验证请求Commit一致且COMMITTED，核验该 Commit 全部引用物理文件 `file_objects.content_status='READY'`（未被异步深度质检/人工隔离为 `QUARANTINED`）且按数据集策略无未决高危 PHI 质检风险，读取绑定的配置profile与钱包；重复读取必须匹配已保存上下文摘要 | 30s / 10min / 无 |
| ComputeSha256Activity | LOADED → FILES_VERIFIED；file_check_report | request ID + manifest_digest + `file-check`；逐文件读回全部字节，报告写不可变对象，重试可复用本次已完成报告但不得复用其他发布的观测；同次崩溃的部分缓存须绑定存储版本 | 30min / 24h / 30s |
| BuildManifestActivity | FILES_VERIFIED → MANIFEST_BUILT；candidate_manifest | manifest_digest + member_snapshot.sha256 + builder_version；只从冻结上下文重建规范JCS，保存候选对象；不改Commit | 10min / 1h / 30s |
| BuildMerkleRootActivity | MANIFEST_BUILT → MERKLE_BUILT，candidate_merkle_root | 候选 Manifest 摘要与冻结版本对。v4 按病例构建 Merkle v2 两层树，v3 按 Merkle v1 构建扁平树 | 10min / 1h / 30s |
| VerifyFrozenDigestsActivity | MERKLE_BUILT → DIGESTS_VERIFIED；无新字段 | request ID + 冻结摘要三元组；读本次Changeset原文，校验直接父绑定及候选Manifest/Root，保留本次复核日志；不产生verification_records | 10min / 1h / 30s |
| BuildReleaseCommitmentActivity | DIGESTS_VERIFIED → COMMITMENT_BUILT；commitment、commitment_digest | request ID + publisher_address；生成11字段承诺原文，不含当前时间/随机值；保存不可变对象 | 30s / 10min / 无 |
| PersistReleaseCommitmentActivity | COMMITMENT_BUILT → PERSISTED；chain_anchor_id | release_record_id，事务锁定记录；已有承诺须逐字段完全相同，否则不可重试冲突；创建PENDING Anchor、回填ID和READY_TO_ANCHOR原子提交 | 30s / 10min / 无 |
| SubmitAnchorActivity | PERSISTED → SUBMITTED；transaction_id、tx_hash | chain_anchor_id + attempt_number；先事务预留nonce/attempt并保存签名交易的不可变原文，再广播；重复发送相同原文得到相同hash。RPC返回前崩溃按预存hash查询/重播，不能重新分配nonce | 60s / 1h / 15s |
| WaitForReceiptActivity | SUBMITTED → RECEIPT_FOUND；receipt | tx_hash；只查询回执、规范链区块和历史Anchor；未知保持原交易不重复发新nonce。QBFT最终确认要求所属区块仍可查询且回执成功 | 10min / 24h / 30s |
| ReconcileAnchorActivity | RECEIPT_FOUND → RECONCILED；无新字段 | anchor ID + block_hash；对比全部Anchor字段、sender、publisher和摘要；重复幂等交易无新事件时读已有Anchor并定位其原始事件 | 60s / 1h / 15s |
| FinalizeReleaseActivity | RECONCILED → FINALIZED；无新字段 | request ID + anchor ID；单事务将Anchor=CONFIRMED、Record=RELEASED、Request=CONFIRMED及审计；已同样定稿返回原结果 | 30s / 10min / 无 |

通用瞬时失败退避：initial=1s、coefficient=2、maximum=60s、maximumAttempts=0（仍受 ScheduleToClose 上限）。单次ScheduleToClose耗尽不丢失发布意图：Request/Record保持RETRYABLE，运维恢复同一逻辑请求，继续使用持久化承诺、交易尝试和查链结果。不能把未知回执转为 FAILED 或 ABANDONED。

## 失败分类与恢复

| 分类 | 例子 / 异常类 | 可重试 | 持久化结果 |
|---|---|---|---|
| TEMPORARY | RPC断连、S3 5xx、数据库连接失败 / DependencyUnavailableError | 是 | Request/Record=RETRYABLE，保留阶段和尝试 |
| INVALID_INPUT | 非法规范字段、重复object_id / ProtocolValidationError | 否 | Anchor尚未创建时两表FAILED |
| INTEGRITY | 文件/Changeset/候选摘要不符、引用文件已被隔离为 `QUARANTINED` 或未通过高危 PHI 质检门禁 / FrozenDigestMismatchError / FileQuarantinedError | 否 | Anchor尚未创建时两表FAILED；不可写链 |
| PERMISSION_CONFIGURATION | 对象确实无权限、固定key配置失效、合约 `UnauthorizedPublisher` 拒绝 / DependencyConfigurationError | 否（需修复） | 未创建Anchor为FAILED；已经创建则RETRYABLE并停自动广播、人工修复（记录 `error_code`，如 `UNAUTHORIZED_PUBLISHER`） |
| UNKNOWN_RECEIPT | 发送后超时 / ReceiptUnknownError | 查询可重试 | 保留交易hash与nonce，不创建新承诺 |
| REVERTED_TRANSACTION | 已确认revert / AnchorTransactionRevertedError | 同签名重播无效 | 保留交易REVERTED；经分类可复用同承诺新attempt，仍受一个Commit一个锚定约束 |
| RECONCILIATION | 成功回执/历史Anchor与冻结承诺不一致 / AnchorReconciliationError | 否 | 单事务原子将 `chain_anchors`、`release_records`、`release_requests` 三表同步置为终态 `RECONCILE_FAILED`（保留冻结承诺与已确认交易历史，继续占用 `status <> FAILED` 唯一槽）；停止自动重试并转人工审计处置，外部 API 在 `ReleaseRequest`/`ReleaseRecord` 中同时暴露 `status=RECONCILE_FAILED` 与 `anchor_status=RECONCILE_FAILED` |
| ABANDONMENT | 人工确认所有已签名/广播交易永久不能生效 / ReleaseAbandonedError | 否 | 三表ABANDONED、工作流停止；详情见下段 |

`ReleaseRequest` 与 `ReleaseRecord` 的外部响应统一携带可空 `anchor_status` 字段（创建 Anchor 前为 `null`，创建后实时反映 `chain_anchors.status`：`PENDING`/`SUBMITTED`/`CONFIRMED`/`RECONCILE_FAILED`/`ABANDONED`），避免对账失败或锚定阶段状态对客户端不可见。当 `chain_anchors` 已为 `CONFIRMED` 后复核发现对账异常时，数据库触发器仅允许在单事务内原子将 `chain_anchors`、`release_records`（从 `RELEASED`）及 `release_requests`（从 `CONFIRMED`）三表同步迁移至 `RECONCILE_FAILED`，严禁只改单表或回退已确认交易记录。

放弃操作由授权运维/审核者提交 `{reason, expected_status, operator_notes?}`；服务端锁定发布记录、撤销广播租约并调用签名器 `FenceAnchor`，汇总签名器本地、数据库与链上全部已预留/签名/广播尝试；每笔须有同一钱包相同nonce已被最终确认的其他交易消耗，或已确认revert等不可再执行证据。未广播的签名交易也必须被nonce消耗或证明从未签名；“mempool没找到”、RPC超时和低gas均不够。服务端自行核验证据与链，并自行组装、落盘不可变放弃证据对象（不信任客户端预提交结论）。确认没有既有Anchor后，写 `RELEASE_ABANDONED` 审计并原子推进三表为 `ABANDONED`。无可靠链查询就维持 `RETRYABLE`。`ABANDONED` 与 `RECONCILE_FAILED` 均占用 `status <> FAILED` 唯一槽；同Commit不可再发布，需新的Commit。前锚定 `FAILED` 仍按03既有规则允许新的请求/记录。

工作流发生配置轮换时不得更换已冻结publisher、contract或network。旧签名key必须可用于原承诺完成/取消；不能通过生成新承诺“恢复”。生产nonce协调必须由同一钱包的签名服务串行租约负责，不能让每个Worker独立读取pending nonce。

放弃证据的 `attempts` 必须覆盖数据库中每个尝试：`REVERTED_FINAL` 表示最终确认 revert，`NONCE_CONSUMED_FINAL` 表示 nonce 已由其他最终交易消耗；仅预留而从未签名的尝试使用 `NEVER_SIGNED_FENCED`，要求数据库仍为 PREPARED 且 tx_hash 为空，并已通过签名服务日志核验及栅栏停止后续签名。SQL 检查结构、覆盖和本地状态，链最终性与日志真实性由服务核验。已签名但尚未广播的尝试不能使用 NEVER_SIGNED_FENCED。

签名器四步调用、日志恢复和签名栅栏按[签名服务契约](./signing-service-contract.md)执行。其余五类任务按[后台任务契约](./background-jobs-contract.md)恢复。

## 门禁

载体通过 JSON 往返、严格字段/阶段检查才可接 Temporal。Worker实现还必须覆盖“保存签名后广播前崩溃”“广播成功但响应丢失”“定稿提交后Activity响应丢失”“ABANDONED与重试竞争”，检查无第二逻辑锚定、无修改Commit、无伪FULL记录。本文件验证通过只说明契约可用，不说明上述外部集成已通过。
