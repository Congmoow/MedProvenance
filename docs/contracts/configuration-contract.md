# 配置取值与验证者信任根契约 v1

本文件规定唯一取值来源，实际部署实例尚未产生；不得编造合约地址、创世块哈希或钱包公钥。实例必须通过严格的 [信任根 schema](./trust-root.schema.json) 才可启动发布/链上验证。未部署时这些功能拒绝启动，不能以零地址/示例密钥代替。

## 1. 固定取值和来源

| 配置 | 首版取值/生成方式 | 唯一权威来源 | 消费与升级 |
|---|---|---|---|
| manifest_schema_version | 正式 `4.0` / 链上 1024，扁平对照 `3.0` / 768 | 03 冻结协议 | 从冻结清单读取，未知版本拒绝 |
| merkle_schema_version | 正式 `2.0` / 链上 512，扁平对照 `1.0` / 256 | 06 冻结协议 | 只允许 `4.0/2.0` 与 `3.0/1.0` 成对使用 |
| changeset/object_state/subset schema | `1.0` | 03冻结协议 | 历史原文和向量保留 |
| builder_version | `mvm-index/1.0.0` | [contract-profile.json](./contract-profile.json) | 载荷字节、排序或算法变更必须升版本；旧缓存不改写，父子使用同版本 |
| index_schema_version | `1.0` | contract-profile.json，03§4.16.1 | 描述对象格式变更升版本；仅重构且同字节无需升 |
| evidence_bundle_schema_version | `1.0` | contract-profile.json，03§10.1 | 新版本新描述摘要，旧包及旧验证继续可读 |
| context_schema_version | `1.0` | contract-profile.json | Activity载体版本；历史Workflow由兼容Worker接续 |
| network_id / chain_id | 创世配置 chainId 的十进制字符串；固定 network_id=chain_id | 部署导出的 trust-root.json | RPC的eth_chainId/net_version必须匹配；数据库只保存此值的副本，不自行决定环境 |
| genesis_block_hash | 已初始化链的0号块哈希；不等于genesis.json文件SHA-256 | trust-root.json | 验证者从带外固定的描述摘要验证，拒绝同ID另一条链 |
| contract_address / code_sha256 | 部署回执地址及该地址运行时代码字节SHA-256 | trust-root.json | 禁用可升级代理；构造时通过 `initialPublishers` 固定只读 `authorizedPublishers` 白名单并与 `trust-root.json` 初始 `publishers` 对齐；升级或变更白名单须部署新地址、新信任根，历史记录保留旧根 |
| deployment_block / checkpoint | 部署块与交付时确认的区块号/哈希 | trust-root.json | 固定初始信任上下文，不将RPC自报视作证明 |
| publisher / signer_key_id | 地址及版本化签名服务句柄 | trust-root.json的publishers；私有句柄由签名服务配置映射 | 冻结到Request/Context；地址必须位于合约构造白名单 `authorizedPublishers` 中；不得重试时切换钱包 |
| storage_versioning | `true` | contract-profile.json | 启动检查bucket能力；能力不符拒绝实验档位 |
| object_lock_mode | `DISABLED`（首版可复现实验基线） | contract-profile.json | 内容寻址键+应用禁止覆盖+引用保留；不宣称管理员无法篡改 |
| release_verification | `FULL_CURRENT_BYTES` | contract-profile.json + D-066 | 每次Release仍全量读回当前文件；即使另开Object Lock也不降级 |

优先级不是“任意环境变量覆盖”：冻结协议最高；静态contract-profile固定实现版本；部署trust-root唯一提供链实例字段；环境变量只指向这两个文件及私密凭据句柄。启动时发现重复来源值不一致必须失败。保存两个文件的原始字节SHA-256到发布上下文/审计；同次重试固定相同摘要。profile升级通过新文件/新摘要交付，禁止原地覆盖在途请求配置。

MVP 部署基线精简约束：`dev`/`test` 档位采用仓库内轻量 OIDC Mock（`infra/oidc-mock/`，强校验 `MVM_ENV=dev|test`，生产环境禁止启用）替代重型外部 IdP 依赖；首版 MVP 移除未使用的 Redis 与前端 Viem 依赖，Prometheus/Grafana 归入 `research` 档位的可选 `monitoring` profile，避免引入无消费方的常驻组件。

对象存储尚无WORM不能降低Release校验强度；WORM只能作为独立对照档位，不能以“已启用”跳过文件读回。若未来提出降级必须另立决策，说明保留到期、管理员绕过、存储版本绑定及性能对照条件。

## 2. 交付验证者

交付物为独立的 `trust-root.json`、其 SHA-256（带外固定）、ReleaseCommitment 原文、目标 dataset/commit 与证据包。信任根不塞入冻结ReleaseCommitment或证据包描述对象；导出包可附 `verification-context.json` 引用根摘要，但根摘要本身必须经机构线下交接、预置配置或另一个已可信渠道取得。

验证者先以预置SHA-256检查trust-root原始UTF-8字节，再验证schema；核对chainId、创世块、地址代码、部署/检查点。运行自己的验证节点或取得可信区块头/共识验证结果，不以一个不受信RPC自述当作最终性证明。RPC URLs仅定位提示，不是信任根，允许切换但不能改变上述身份。

发行端用可信部署导出填写schema所需字段；真实地址尚不存在时没有“激活的trust-root”。`check_configuration.py trust-root.json --expected-sha256 <带外摘要>` 是离线交付检查，不连接RPC，也不冒充已验证链共识。

## 3. 钱包保管与轮换

首版使用单独签名进程，私钥为加密keystore，解锁凭据仅从进程私密输入/密钥管理设施取得，不进入API、Temporal历史、环境快照、日志、对象包或仓库。仅发布 Worker 通过专用身份提交固定字段的签名请求；签名器核对network、contract、publisher、请求状态与nonce租约，已放弃请求禁止签名/广播。实验可以使用专用测试钱包，但必须与真实机构密钥分离。

轮换生成新key ID和地址。由于首版 `AnchorRegistry` 通过 `constructor(address[] memory initialPublishers)` 固定只读 `authorizedPublishers` 白名单且无链上修改方法，若新发布地址不在当前合约构造白名单中，须部署新地址的 `AnchorRegistry`（携带新版 `initialPublishers`），并在新 `trust-root.json` 中记录新合约地址及各发布地址的生效/截止区块窗口，带外发布新根摘要。历史验证按锚定区块和历史 `trust-root.json` 选择当时允许地址，不能拿当前地址追溯否定合法旧记录。计划轮换先排空旧key在途请求再切换；无法排空时旧key维持受限服务，仅处理已冻结请求，或按ABANDONED条件消耗nonce并终结。已冻结承诺的publisher绝不修改。

泄露时立即停签、停止新发布，记录泄露估计时间、可确认最后可信区块与吊销决策；已知签名交易逐笔处置。构造固定的 `authorizedPublishers` 白名单阻止了任何未授权链上账户抢注 `(datasetId, datasetCommitId)` 槽位，但首版合约不提供链上动态撤销名单，因此仍不能宣称已写入构造白名单的旧私钥在旧合约实例内被链上撤销。验证者由新版信任根的区块窗口拒绝不受信发布，并切换到部署了新白名单的新合约地址；泄露窗口内已锚定的新内容需业务复核，不能靠密码学判定真实意图。若需单合约内的链上动态治理/吊销，必须另立合约接口升级决策。

## 4. 升级与回收

格式版本和实现版本分别管理。任何变化必须先运行冻结向量及新旧兼容测试；未知schema明确失败，不猜测解析。构建器升级形成新的索引查找身份，不在旧READY行上换载荷。保留旧Manifest/Changeset/验证报告和仍被实验引用的包；缓存可回收，但包原文依赖不能随缓存删除。新版本发布前应验证历史Workflow replay与旧验证报告展示；本文不把尚未实现的这些集成检查标为完成。
