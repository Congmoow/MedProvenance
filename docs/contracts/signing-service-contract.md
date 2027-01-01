# 机构钱包签名与广播

发布 Worker 持独立 mTLS 身份，调用签名器的内部接口。API、通用作业 Worker 和浏览器均无签名器客户端权限。私钥和可广播原文仅在签名器受保护存储内。签名器只使用配置允许的钱包、网络、目标合约和发布方法，按冻结承诺重新编码 calldata，并核对链 ID、发布地址、合约配置摘要、费用上限。禁止任意消息代签。

| 调用 | 持久化条件与返回 |
|---|---|
| Reserve(anchor_id, attempt_number, frozen_context_digest) | 读业务库核对 Anchor 及发布状态。在签名器事务中检查栅栏、按 (chain_id, publisher_address) 锁定 nonce 分配器，写预留后返回 attempt_ref、nonce。相同请求重复返回原记录，参数不一致拒绝。 |
| Sign(attempt_ref) | 复核业务库 PREPARED 行的 anchor、nonce、signer_attempt_ref 和冻结内容。先持久写 SIGNING，再签名，完整签名和 tx_hash 安全落盘后返回哈希。 |
| Broadcast(attempt_ref) | 核对业务库已保存同一 tx_hash，取得该 Anchor 的广播租约后发送已保存字节。重复发送使用同一笔交易。 |
| QueryAttemptStatus(anchor_id, attempt_number) | 可按逻辑键找回不透明引用、nonce、状态及 tx_hash，包含 Worker 尚未登记的预留。 |
| FenceAnchor(anchor_id) | 和所有签名、广播共享同一 Anchor 锁。持久关闭栅栏，等待在途操作退出或标为未知，返回栅栏代数及完整尝试清单。重复调用返回已有关闭记录。 |

签名器本地事务日志至少保存 wallet(chain_id, address, next_nonce)、anchor_fence(anchor_id, generation, closed_at)、attempt(anchor_id, number, ref, network, address, nonce, context_digest, unsigned_tx_digest, state, sealed_raw_tx, tx_hash)。以 (anchor_id, number)、ref 和 (chain_id, address, nonce) 为唯一键。钱包轮换通过真实地址区分。SQLite 使用持久卷、WAL 和同步提交；服务重启先恢复日志，再开放调用。单钱包仅允许一个有效写者，备份恢复后须先完成账链对账。

Worker 崩溃后按逻辑键查签名器，在 PostgreSQL 补登同一 PREPARED 行（写入非空 `prepared_at`，此时 `submitted_at` 为空）。签名响应丢失时取回已有哈希，先持久化哈希再广播；仅当交易离开 `PREPARED` 进入 `SUBMITTED`/`UNKNOWN`/`CONFIRMED`/`REVERTED` 时一次性写入并冻结 `submitted_at`。SIGNING 的签名结果未知时停用该 nonce，按签名器可验证记录恢复；只有完整日志能证明从未签名且栅栏已关闭，才能采用 NEVER_SIGNED_FENCED。低位预留未处理时暂缓该钱包后继广播，对账过程中禁止将原 nonce 分给另一 Anchor。已签名未知回执按原哈希查链，不能仅凭 RPC 超时重新分配。

放弃操作（`POST /release-requests/{release_request_id}/abandon`）仅接受调用方提交的 `{reason, expected_status, operator_notes?}`，不再要求客户端预上传证据对象。服务端先关闭签名器栅栏，再按业务锁序复读状态，收集签名器本地日志、PostgreSQL `chain_transactions` 与独立链查询的三方尝试全集（含尚未写回数据库的 `PREPARED` 预留），先补全缺行并逐笔核验不可执行条件（`REVERTED_FINAL`/`NONCE_CONSUMED_FINAL`/`NEVER_SIGNED_FENCED`）及链上无已确认锚定；全部通过后由**服务端自行组装并落盘不可变放弃证据对象**，在同一事务中将结构化证据写入三表 `abandon_evidence_json`、记录 `RELEASE_ABANDONED` 审计并原子推进三表为 `ABANDONED`。日志缺失、在途签名结果未知或独立链不可达时拒绝放弃（`409 ABANDONMENT_UNSAFE` 或 `503 DEPENDENCY_UNAVAILABLE`），保留 `RETRYABLE` 与关闭的栅栏。跨进程调用不得持有签名器还需要读取或更新的数据库行锁。

工程验收在预留后、签名落盘后、广播成功后及关闭栅栏后分别中断进程；并发提交两个 Anchor 及同 Anchor 放弃请求。查日志、nonce、原文哈希、链上事件和三表状态。`dev`/`test` 档位继续采用独立的轻量签名服务进程（`src/MedProvenance.Signer/` + [signer-sqlite-schema.sql](./signer-sqlite-schema.sql) SQLite WAL + 专用开发 keystore，与生产密钥严格隔离，开发态可使用本地自签 CA 维持 mTLS 接口边界），完整执行与研究/生产一致的五步接口、文件读回和签名检查；开发与研究部署均使用各自真实部署导出的信任根及带外 pin。

## 隔离测试链的未签名预留处置

`Signer__EnableTestNonceRecovery` 默认关闭。仅允许在 `Test` 环境、本机回环 RPC、链 ID `133701` 且测试信任根核对成功时显式启用。生产、研究和其他网络不启用。该例外不增加对外接口。原有发布请求与调用参数都不能指定维护交易的收款方、金额、数据或费用。

1. 新的有效发布在申请预留前，签名器持独占写锁核对前一次尝试。必须只有一次原预留、签名栅栏已关闭、从未进入签名或产生签名原文。业务库三表必须均为 `ABANDONED` 且证据相同。逐项核对原尝试、请求、上下文、栅栏代数及 `NEVER_SIGNED_FENCED`。缺证、处于 `SIGNING` 或未知状态时拒绝。
2. 节点与信任根、授权发布窗口、原 Anchor 不存在、钱包无代码、链上 latest 和 pending 都等于缺口序号时，允许从该测试钱包向自身发起零值、空数据、零 gas 价格的普通交易。gas 限额固定为 21000。原预留切换为 `FENCED_UNUSED`，不改写原业务交易哈希、不回拨钱包序号、不解除栅栏。
3. 本地 SQLite 通过幂等建表增加独立的 `nonce_recovery`。在同一事务保存原引用、栅栏代数、加密的维护交易及其哈希，再允许广播。中断后按原哈希查询，必要时只发同一份字节。核对交易内容、回执、区块、空事件及两种链上序号后登记确认。未确认前后继发布持续受阻。
4. 已放弃的对象不得产生存证事件，维护交易也不进入业务交易表。关闭开关时不创建维护交易，也不广播或重发。已发出的交易仍可按原哈希只读核对链上状态并在本地登记确认。升级前备份测试日志，恢复时保留已签交易与原栅栏，不用旧备份覆盖较新日志。

[故障验收](../../tests/MedProvenance.Integration.Tests/run_nonce_recovery.py)使用本轮新建的测试钱包、独立证书、业务库和节点。原有[未预留放弃](../../tests/MedProvenance.Integration.Tests/run_abandon.py)与[已广播对账](../../tests/MedProvenance.Integration.Tests/run_reconcile.py)继续独立执行。
