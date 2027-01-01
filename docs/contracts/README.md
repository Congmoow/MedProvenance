# 实施前可执行契约

更新：2026-12-26（纯绿地基线收口；D-091 经用户批准升级为病例分片双层 `Manifest v4` + `CaseShard v1` + `Merkle v2`，`archive-v3` 原样保留作扁平性能基线对照）。此目录提供工程实施前的全部可执行契约，协议原文见 03/06。数据库契约以 42 表无历史包袱全新基线 [greenfield-baseline.sql](./greenfield-baseline.sql) 为唯一 DDL 真源（含 D-089 晚锁/`READY` 门禁/`PURGED` GC、D-090 人机来源/分层叠加/`MERKLE_TREE`/反向血缘索引及 D-091 `manifests`/`chain_anchors` 分片列与 `(4.0,2.0)|(3.0,1.0)` 成对约束）；OpenAPI 3.1 扩展至 **59 paths / 69 operations / 117 schemas / 35 error codes** 并与总体设计 69/69 对齐；`packages/contracts/` 15 项 Foundry 合约测试已在宿主机 Foundry v1.11.0 + Solc 0.8.28 全量通过。真实业务服务的 HTTP、Temporal 与 Besu 端到端闭环在 Stage 1—2 实施验收。[实施顺序](../02-system-overall-design.md#122-实施顺序) · [绿地原生验收](../reviews/2026-12-26-greenfield-native-pg.json) · [核验索引](../reviews/README.md)

本目录的 42 表绿地 DDL（SQL-First 唯一真源）、Signer SQLite WAL 架构、OpenAPI 3.1 与服务契约直接作为 `.NET 10 (LTS)` 业务主干、C# Signer 与 Python 深度质检 Worker 的权威输入。

| 产出 | 使用入口 | 验证范围 |
|---|---|---|
| 42 表全新绿地 DDL 基线 | [greenfield-baseline.sql](./greenfield-baseline.sql) | 一次性 42 表建库、0 条 `NOT VALID`、语句级 `COPY` 转换表触发器、`READY` 门禁、`PURGED` 受控 GC、D-090 人机 WAL/`MERKLE_TREE`、D-091 双协议成对约束与 `mvm_runtime` 最小权限 |
| 签名器本地事务日志 DDL | [signer-sqlite-schema.sql](./signer-sqlite-schema.sql) | SQLite 3 WAL + `synchronous=FULL`，包含 `wallet`、`anchor_fence`、`attempt` 及测试链专用的 `nonce_recovery` |
| 绿地原生 PostgreSQL 16.6 验收驱动 | [run_native_postgres.py](./validation/run_native_postgres.py) | 隔离原生 PG 16.6 一次性建库、23 项拒绝用例、G4 与 Ref 真实双会话锁竞争、`mvm_runtime` 权限审计及 Signer SQLite WAL 校验 |
| 服务间协议 | [签名服务](./signing-service-contract.md)、[后台任务](./background-jobs-contract.md)、[影像导入和浏览](./imaging-ingest-contract.md) | 调用、持久化（`idempotency_records`/`export_jobs`/`evidence_build_jobs`）、`dataset_subjects`/`dataset_file_objects` 授权及故障验收 |
| ObjectState 九字段与 42 表映射 | [object-state-mapping.md](./object-state-mapping.md) | 明确 JSONB 与规范原像、标注 targets、角色大小写、42 表非协议表及语句级触发器 |
| OpenAPI 3.1 | [openapi.yaml](./openapi.yaml) | **59 路径 / 69 操作 / 117 类型 / 35 错误码**，`POST`/`PATCH`/`DELETE` 全量强制 `Idempotency-Key`（含 D-089 批量端点、D-090 临床视图/Merkle 抽检/防泄露/爆炸半径/合规清理与 D-091 `/commits/{commit_id}/shards`）；可生成 mock 与 TypeScript 类型 |
| API 唯一生成源 | [build_openapi.py](./build_openapi.py) | 编辑生成源后重建 yaml 并校验，禁止两处独立修改 |
| Activity I/O 与载体 | [workflow-contract.md](./workflow-contract.md)、[workflow_types.py](./workflow_types.py) | 序列化/阶段校验、`QUARANTINED` 发布阻断与 `RECONCILE_FAILED` 原子传播规范；Temporal 副作用待实现 |
| 错误码 | [errors.md](./errors.md) | 35 项 HTTP 错误与验证报告结果分开（含 `422 FILE_NOT_IN_DATASET`、`409 FILE_QUARANTINED`、`409 SUBJECT_SPLIT_LEAKAGE` 与链上 `UNAUTHORIZED_PUBLISHER` 说明），`RUNNING` 不是验证结论 |
| 合约分支与 Foundry 用例 | [contract-branches.md](./contract-branches.md)、[packages/contracts/](../../packages/contracts/README.md) | `AnchorRegistry` 构造白名单、`(0x0400,0x0200)\|(0x0300,0x0100)` 双协议成对校验与 **15 项** Foundry 用例（含 v3/v4 向量、256 轮 fuzz 与 64×32 轮 invariant，已在 Foundry v1.11.0 + Solc 0.8.28 全量通过） |
| 配置与信任根 | [configuration-contract.md](./configuration-contract.md) | 静态版本唯一来源、部署根 schema/摘要校验与 `authorizedPublishers` 对齐；`dev`/`test` 轻量 OIDC mock；真实地址待部署产生 |
| 三语言、影像、E2E 与环境预检 | [validation/README.md](./validation/README.md)、[preflight-check.ps1](../../infra/scripts/preflight-check.ps1) | 协议/影像/E2E 驱动说明与 Windows 只读环境就绪检查（.NET 10/Python/Node/Rust/Foundry/Docker/PG/端口/非 ASCII 路径） |

## 绿地 DDL 与原生 PostgreSQL 16.6 验证

迁移由所有者账号执行；运行账号只加入 `mvm_runtime`，不授表所有权、`TRUNCATE` 或 DDL 权。全新工程部署直接一次性应用 42 表 [greenfield-baseline.sql](./greenfield-baseline.sql)：

```powershell
# 全新工程绿地建库（42 表，0 条 NOT VALID）
psql $env:MVM_GREENFIELD_DSN -v ON_ERROR_STOP=1 -f docs/contracts/greenfield-baseline.sql
```

本机 Windows 的隔离原生验收可用固定平台包一键复现，不依赖 Docker 或已有数据库服务（一次性验证 42 表绿地建库、23 项正向/拒绝用例、G4 与 Ref 真实双会话锁竞争、权限审计以及 Signer SQLite WAL 架构）：

```powershell
pwsh -NoProfile -File infra/scripts/preflight-check.ps1
npm ci --prefix docs/contracts/.native-validation
.venv/Scripts/python.exe -m pip install "psycopg[binary]==3.2.9"
.venv/Scripts/python.exe -I -B -X utf8 docs/contracts/validation/run_native_postgres.py --allow-isolated-cluster
```

平台包锁定 `@embedded-postgres/windows-x64@16.6.0-beta.15`，实际服务器为 PostgreSQL 16.6。驱动复制二进制到 ASCII 临时目录，新建专用 cluster，只监听本机随机端口，不注册服务；finally 停止自启实例并保留日志。此环境仅用于本地合成数据契约验收。

## API 与 Activity 契约

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r docs/contracts/validation/requirements.txt
.venv/Scripts/python.exe -I -B -X utf8 docs/contracts/validate_contracts.py
```

`validate_contracts.py` 会在临时目录生成 OpenAPI 结果并与仓库产物比较，适合日常只读复核。只有修改 OpenAPI 生成源时才运行 `build_openapi.py`，并在同一变更中检查生成产物和契约测试。

前端 mock 与 TypeScript 类型以 OpenAPI 为唯一输入。异步资源必须显式覆盖 PENDING/RUNNING/RETRYABLE/终态，不让 mock 一律立即成功；游标绑定固定 Commit 及过滤条件，变动工作区查询不冒充固定快照。真正的对象内容检测、权限、JCS、事务、链回执和签名服务由后端实现。

参数 JSON 与 metadata 的十进制小数使用规范字符串。API 中 run 一次只绑定一个已登记 `experiment_input_id`，与 42 表 DDL 一致；多输入联合实验需要另行设计关联表，不能将数组静默丢成首项。

代码尚未实现的条件门禁：真实 `.NET 10` HTTP 端到端、Temporal 历史重放与故障恢复、实际部署 `trust-root.json` 与四节点 Besu 链视图核验。原生 PostgreSQL 16.6 绿地 42 表建库、语句级 `COPY` 触发器、双会话锁序与 15/15 Foundry 合约测试均已通过；它们不替代完整业务服务或跨系统并发验收。

## 工作区审阅的内容协商

原有 `application/json` 仍为默认格式。旧客户端请求的变更页、暂存索引、变更写入回执和暂存预览不增加字段。以下格式在 `Accept` 中单独指定，服务按同一身份和工作区权限执行，与原来的幂等键和锁版本规则兼容。

| 请求 | 可选媒体类型 | 内容 |
|---|---|---|
| GET 工作区 changes | `application/vnd.medprovenance.workspace-review+json` | 当前页的病例、文件、变更类别、来源、逻辑层、当前和暂存修订，附带筛选总数与页游标 |
| GET 工作区 staging/preview | `application/vnd.medprovenance.workspace-review+json` | 原始预览及候选快照中的异常样本身份、病例和文件路径，不返回整份暂存明细 |
| POST 工作区 staging 或 staging:unstage-batch | `application/vnd.medprovenance.staging-receipt+json` | 工作区身份、修订、暂存摘要和已选总数 |

变更页可组合 `actor_kind`、`source_layer` 和 `object_id`。工作区修订过期时，显式给定的 `expected_workspace_lock_version` 会得到 409 WORKSPACE_MOVED。游标绑定请求用户、工作区、修订、响应格式及筛选条件。更换条件应从第一页开始。

两种批量暂存写入均可单独设置 `change_filter`，按当前净变更的来源与逻辑层取交集。例如 `{"expected_workspace_lock_version":7,"change_filter":{"actor_kind":"QC_WORKER","source_layer":"curation"}}`。仅用 `{"all_changes":true}` 作为筛选对象时匹配全部净变更。旧选择器与新筛选不能混用。详见[跨页与旧客户端回归](../../tests/MedProvenance.Integration.Tests/run_review.py)。
