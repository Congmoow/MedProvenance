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
