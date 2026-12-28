# HTTP、业务码与异常类映射

外部错误固定 `{code,message,request_id,details?}`，字段见 OpenAPI。异常类名是实现必须采用的边界名称；下面是契约，不声称类已经实现。内部参考实现 `ContractError.code` 在HTTP适配层映射；不得直接返回堆栈或存储凭据。错误details仅列授权可见的对象。

| HTTP | 业务码 | 后端异常类 | 客户端处理 |
|---|---|---|---|
| 401 | UNAUTHENTICATED | AuthenticationRequiredError | 更新认证 |
| 403 | FORBIDDEN | DatasetPermissionError | 请求数据集授权；平台管理员不自动获数据权限 |
| 404 | NOT_FOUND | ResourceNotFoundError | 不存在或不可见；不泄露他人资源 |
| 409 | REF_MOVED | RefMovedError | 保留编辑和暂存。普通工作区可 refresh 后用新键提交，恢复工作区须在同一目标 Ref 的新头重建。 |
| 409 | WORKSPACE_MOVED | WorkspaceMovedError | 重新读取修订号，勿覆盖并发编辑 |
| 409 | WORKSPACE_BUSY | WorkspaceBusyError | 等待进行中Commit |
| 409 | OBJECT_CONFLICT | ObjectConflictError | 展示授权范围内base/local/remote并人工处理 |
| 409 | PATH_CONFLICT | PathConflictError | 显式处理最终路径重名 |
| 409 | VERSION_IMMUTABLE | VersionImmutableError | 创建新版本 |
| 409 | RESTORE_RESTART_REQUIRED | RestoreRestartRequiredError | 对恢复工作区调用 refresh 时，从目标 Ref 的新头重新生成恢复工作区。 |
| 409 | IDEMPOTENCY_KEY_REUSED | IdempotencyKeyReusedError | 修正调用；不同载荷用新键 |
| 409 | INVALID_STATE_TRANSITION | InvalidStateTransitionError | 读取现有请求；ABANDONED不允许再次发布 |
| 409 | MANIFEST_MISMATCH | ExpectedManifestMismatchError | 固定Commit与预期摘要不符，不自动换main |
| 409 | BRANCH_NAME_EXISTS | BranchNameExistsError | 使用新名称；已归档名称也不可重用 |
| 409 | SOURCE_REF_MOVED | SourceRefMovedError | 重新读取来源Ref并明确确认基点 |
| 409 | BRANCH_ARCHIVED | BranchArchivedError | 选择ACTIVE分支；不自动改投其他Ref |
| 409 | MAIN_ARCHIVE_FORBIDDEN | MainArchiveForbiddenError | main不可归档 |
| 409 | ABANDONMENT_UNSAFE | UnsafeAbandonmentError | 保留原请求并补齐可独立核验的不可生效证据 |
| 409 | FILE_QUARANTINED | FileQuarantinedError | 引用的物理文件已被深度质检或人工隔离（QUARANTINED）或存在未决高危 PHI 风险，禁止加入工作区、提交或上链 Release；须移除或替换为合规文件 |
| 409 | SUBJECT_SPLIT_LEAKAGE | SubjectSplitLeakageError | 同一病例（subject/case_id）或相同物理影像像素（sha256）跨越互斥训练/验证/测试划分，触发数据集防泄露门禁阻断；须调整划分或显式清理重复样本 |
| 422 | IDEMPOTENCY_KEY_REQUIRED | IdempotencyKeyRequiredError | 补齐写请求头 |
| 422 | ANNOTATION_TARGET_REQUIRED | AnnotationTargetRequiredError | 提供非空固定目标 |
| 422 | ANNOTATION_TARGET_MISSING | AnnotationTargetMissingError | 目标必须在候选快照、同病例且为image |
| 422 | ANNOTATION_TARGET_STALE | AnnotationTargetStaleError | 显式更新绑定或移除标注 |
| 422 | INVALID_TARGET_ORDER | InvalidTargetOrderError | 目标按object_id排序且不重复 |
| 422 | EMPTY_CHANGESET | EmptyChangesetError | 非根普通提交至少一个净变化 |
| 422 | BRANCH_NAME_INVALID | RequestValidationError | 提供非空且不为main的分支名称 |
| 422 | BASE_COMMIT_NOT_READY | BaseCommitNotReadyError | 使用同数据集已COMMITTED基点 |
| 422 | SOURCE_COMMIT_NOT_REACHABLE | SourceCommitNotReachableError | 基点必须位于来源Ref当前头部祖先链 |
| 422 | RESTORE_OUTSIDE_BRANCH_HISTORY | RestoreOutsideBranchHistoryError | 从本分支fork基点至当前头部范围内选择恢复来源 |
| 422 | FILE_NOT_IN_DATASET | FileNotInDatasetError | 所引用的文件摘要未绑定至当前数据集；须先通过本数据集上传接口写入并完成校验 |
| 422 | VALIDATION_ERROR | RequestValidationError / ProtocolValidationError | 修正字段/非法UUID/非法摘要/路径/浮点/重复ID/未知字段/过期或错用cursor |
| 500 | INTERNAL_ERROR | InternalServerError | 未知内部错误，使用 request_id 关联脱敏日志排查；不得暴露堆栈或凭据 |
| 503 | DEPENDENCY_UNAVAILABLE | DependencyUnavailableError | 按Retry-After退避，写请求复用原键 |
| 503 | EVIDENCE_UNAVAILABLE | EvidenceUnavailableError | 包原文/依赖暂不可读；重试不更换期望摘要 |

参考实现中的 `COMMIT_NOT_FOUND` 映射NOT_FOUND；`REQUEST_IN_PROGRESS` 映射WORKSPACE_BUSY；`BEFORE_STATE_MISMATCH` 在refresh为OBJECT_CONFLICT，在验证为CHANGESET_MISMATCH；所有 `INVALID_*`、`DUPLICATE_CHANGE`、`UNSAFE_INTEGER`、`INVALID_UNICODE` 等规范校验默认映射422 VALIDATION_ERROR，明确列出的标注码保留。未知内部异常返回500，使用脱敏日志关联request_id，OpenAPI已定义500 INTERNAL_ERROR响应。

**跨数据集文件摘要引用（`403 FORBIDDEN` vs `422 FILE_NOT_IN_DATASET`）与隔离门禁（`409 FILE_QUARANTINED`）。** 调用 `POST /workspaces/{workspace_id}/changes`（及 `:batch`）提交非空 `after_state` 或调用 `POST /datasets/{dataset_id}/objects:batch-register` 时，服务端先校验调用方对目标数据集/工作区的编辑权限（无权限一律返回 `403 FORBIDDEN`），再校验目标文件对象是否已通过 `dataset_file_objects` 绑定到当前数据集（或曾属于当前数据集的历史 Commit 成员），以及 `file_objects.content_status = 'READY'`。若摘要未绑定至当前数据集（即使物理字节已存在于全局 `file_objects`），统一返回 `422 FILE_NOT_IN_DATASET`（严禁借响应差异泄露他方数据集的文件存在性；策略严格隔离场景也可对越权探测直接返回 `403 FORBIDDEN`）；若文件已被异步 `mvm-imaging-qc` 深度质检或人工合规隔离为 `QUARANTINED`（或对含 `QUARANTINED` 文件的 Commit 发起 Release），统一返回 `409 FILE_QUARANTINED`。为既有 `object_id` 提交新文件内容前，必须先经 `POST /datasets/{dataset_id}/files` 上传并完成内容检测、语义提取、脱敏检查及 `dataset_file_objects` 绑定。

**链上调用合约拒绝说明（`UNAUTHORIZED_PUBLISHER`）。** `AnchorRegistry.anchorVersion` 对不在构造白名单 `authorizedPublishers` 中的发送方返回合约错误 `UnauthorizedPublisher(address caller)`。该拒绝发生在后台发布 Worker 调用链节点阶段而非用户直连 HTTP 接口；Worker 将其归类为 `PERMISSION_CONFIGURATION`（`DependencyConfigurationError`），在 `release_requests.error_code` 中记录 `UNAUTHORIZED_PUBLISHER`（Anchor 已创建时停在 `RETRYABLE` 并停止自动广播，待运维修复配置或部署新合约；不得作为临时网络故障无限重试）。

**验证结果不混同HTTP失败。** `GET /verification/{id}` 成功读取记录一律200；`INCOMPLETE`、`FILE_MISMATCH`、`MANIFEST_MISMATCH`、`CHANGESET_MISMATCH`、`EVIDENCE_MISMATCH`、`MERKLE_MISMATCH`、`CHAIN_MISMATCH`、`ERROR` 是已完成报告的status，不把INCOMPLETE映射成200 PASS或422。它们对应域内结果类型 `VerificationOutcome`，不必须抛HTTP异常。同名MANIFEST_MISMATCH：请求固定摘要不符为409；读到规范字节后验证失败为报告结果。异步发起返回202，处理中status=RUNNING，completed_at/report_object_id均为null，最终同时写入结果、完成时间和报告。

证据包尚未生成时返回202 EvidenceBuildJob；已知暂时不可达但任务无法受理返回503；已经受理的核验发现缺失以200报告INCOMPLETE并列可获取性原因。返回503必须携带 `Retry-After`（秒）；业务冲突不会自动退避成功。
