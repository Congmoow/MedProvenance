# anchorVersion 分支与 Foundry 验收规格

接口、Anchor结构、VersionAnchored事件沿用02§9.2，冻结参数与编码向量为 [commitment-v3-test-vectors.json](../fixtures/archive-v3/commitment-v3-test-vectors.json)。此规格不声称已部署合约或已运行Foundry。选择“重复承诺无副作用成功返回”作为唯一行为，消除“返回或重复事件”的歧义。

校验顺序：⓪ `authorizedPublishers[msg.sender] == true`（否则回滚 `UnauthorizedPublisher(msg.sender)`，阻止未授权账户抢注 `commitmentByDatasetCommit` 或旁路后续校验）；① `commitmentPublisher == msg.sender`；②非零dataset/commit/commitment、算法/版本支持与基础编码约束；③重复承诺逐字段相等检查；④dataset+commit业务键冲突；⑤写存储并发唯一事件。合约不重建JCS或读取文件，无法证明调用者给定commitmentDigest确为字段原像摘要；独立验证者必须按冻结协议重算。合法签名仅说明获授权的声明地址提交了这些值。

| 分支 | 前置条件 | 返回 / revert | 存储与事件 |
|---|---|---|---|
| 非法构造配置 | 部署时 `initialPublishers.length == 0` 或任一项为 `address(0)` | `InvalidPublisherConfig()` | 合约部署回滚 |
| 未授权发送方 | `!authorizedPublishers[msg.sender]`（无论 `commitmentPublisher` 是否等于 `msg.sender`，也优先于重复承诺路径） | `UnauthorizedPublisher(address caller)` | 无存储变化、无事件；不得占用 `commitmentByDatasetCommit` |
| 首次锚定 | `authorizedPublishers[msg.sender]` 且 `sender == publisher`；commitment未存在；`keccak256(abi.encodePacked(datasetId,datasetCommitId))`未占用 | 正常返回 | 写两个mapping；anchoredAt=block.timestamp；恰好一个VersionAnchored，publisher=msg.sender |
| 重复承诺 | `authorizedPublishers[msg.sender]` 且相同commitmentDigest已存在，全部12个调用参数逐字段相同；sender相同 | 正常返回，查询得到原Anchor | 两个mapping、anchoredAt不变；不发新VersionAnchored |
| sender不匹配 | `authorizedPublishers[msg.sender]` 但 `commitmentPublisher != msg.sender`，包括重复承诺路径 | `PublisherMismatch(address caller,address declared)` | 无存储变化、无事件 |
| 同Commit二次承诺 | `authorizedPublishers[msg.sender]` 且 `sender == publisher`；同dataset+commit已有不同commitmentDigest | `CommitAlreadyAnchored(bytes32 datasetId,bytes32 commitId,bytes32 existing)` | 保留旧Anchor；新digest不能占用mapping；无事件 |

补充拒绝：同digest但任一参数不同用 `CommitmentPayloadMismatch(bytes32 digest)`；非法ID/摘要、算法或版本用 `InvalidAnchorParameters()`。只判断digest存在就返回会掩盖参数冲突，必须逐字段比较；使用结构存储的 `exists` 区分不存在，不用全零digest充当合法锚定。parentCommitId根允许零，子不允许等于自身，但不要求父已上链；历史绑定由Manifest父摘要链提供。UUID左补16字节零，datasetId/commitId不得零；parent若非零同样检查高16字节零。fileCount允许零且不超过2^53−1，与链下安全整数范围一致。支持值固定SHA-256、RFC8785-JCS、0x0300/0x0100。

构造固定发布者白名单：`AnchorRegistry` 新增 `mapping(address => bool) public authorizedPublishers;` 并在 `constructor(address[] memory initialPublishers)` 中初始化（拒绝空数组或 `address(0)`，抛出 `InvalidPublisherConfig()`）。首版**禁用可升级代理、不提供链上动态修改/撤销白名单方法**，`anchorVersion` 的 12 个参数 ABI、`getAnchor`、`Anchor` 结构、`anchorsByCommitment`、`commitmentByDatasetCommit` 与 `VersionAnchored` 事件完全不变。白名单集合须与部署导出的 `trust-root.json` 初始 `publishers` 对齐，防止链内未授权账户抢先占位 `(datasetId, datasetCommitId)`；发布者轮换与历史区块窗口吊销仍通过部署新合约地址与新版 `trust-root.json` 带外交付完成，见 `configuration-contract.md`。

## Foundry 用例清单与断言

| 测试名 | 驱动与必须断言 |
|---|---|
| testConstructorRejectsEmptyOrZeroPublisher | 传入空数组 `[]` 或含 `address(0)` 的数组部署合约，均必须回滚 `InvalidPublisherConfig()` |
| testUnauthorizedCallerCannotSquatCommit | 未在 `authorizedPublishers` 中的地址即使令 `commitmentPublisher == attacker` 调用 `anchorVersion` 也必须回滚 `UnauthorizedPublisher(attacker)`、无写入无事件，随后授权发布者仍可正常锚定同一 `(datasetId, datasetCommitId)`；未授权地址重放已锚定向量同样先触发 `UnauthorizedPublisher` |
| testAnchorRootVector | root向量每字段转换，vm.prank(publisher)，expectEmit完整事件；两个mapping与getAnchor逐字段等于向量；仅anchoredAt取本区块 |
| testAnchorChildWithoutAnchoredParent | 只提交child向量；父未上链也成功，parentCommitId保留 |
| testAnchorRestoreVector | restore向量Root回到历史值但manifest/commitment不同；新Commit锚定成功 |
| testDuplicateIsNoOp | 同参数两次；recordLogs第二次0事件，storage与anchoredAt不变 |
| testDuplicateWithDifferentFieldReverts | 对12参数中除digest外每项单独变异；确认payload mismatch或更早参数校验失败；无写入 |
| testPublisherMismatchBeforeDuplicate | 构造函数包含主发布者与第二授权发布者；先由主发布者成功锚定，再换第二授权发布者重放；必须 `PublisherMismatch`，不能被幂等路径旁路 |
| testSecondCommitmentForSameCommit | 同dataset/commit新digest，必须CommitAlreadyAnchored；原值保留 |
| testSameCommitUuidDifferentDataset | 不同dataset、相同commit UUID且新digest不冲突；两个业务键分离 |
| testReusedDigestDifferentDataset | 相同digest跨dataset不得覆盖，CommitmentPayloadMismatch |
| testInvalidParameters | 零dataset/commit/digest、非零UUID高位、父=self、错误算法/版本、fileCount>安全范围全部拒绝；空根count=0通过 |
| testFuzzSingleLogicalAnchor | fuzz合法不同字段，同一dataset/commit至多一个digest；重复交易不会增加Anchor计数 |
| invariantAnchorsNeverMutate | stateful handler混合首次、重复和冲突；每个已写Anchor字段与首次值相同 |

向量驱动必须读取仓库同一JSON，不能手工抄一组“看起来相同”的值。Solidity对SHA-256预像的测试应读取向量规范JCS字节，使用 `sha256(bytes)` 对照expected_commitment_digest，再核对链编码；`abi.encode`或`abi.encodePacked`都不是JCS承诺摘要替代物。`forge test -vv`通过并记录编译器/Foundry版本后才可标记合约测试通过。
