# MedProvenance 缺陷修复、CI 扩展与本地测试方案

**方案基线 · 2026-12-31 · [`4a56071`](https://github.com/Congmoow/MedProvenance/commit/4a56071048418ad0499241260907df5933f1eac0)**

> **2027-01-01 实施说明**　下文记录修复前的复现条件与设计目标。五项回归及统一调度已写入[场景清单](../infra/scripts/check_plan.py)，实际命令以[本地测试入口](../tests/MedProvenance.Integration.Tests/README.md#统一检查入口)为准。序号处置的单独授权仅限[本机测试链](./contracts/signing-service-contract.md#隔离测试链的未签名预留处置)，默认关闭。未改变生产钱包、存量数据和 GitHub 分支保护。

建议先把 [PR #1 审查](https://github.com/Congmoow/MedProvenance/pull/1#pullrequestreview-6561250791)暴露的五个问题固化为回归用例。每项先在旧版证明能检出缺陷，再修复并纳入合并检查。分支推送只增加快速反馈，真实服务、浏览器和测试链按风险分层运行。

**首批优先处理两项。** 一是预留序号后、签名前放弃发布，导致同一机构钱包无法继续发布。二是损坏的四维文件通过质检后仍能发布并登记实验。第二项建议由原审查的 P2 提至 P1。其余三项在下一轮交付前一并关闭。

[当前缺口](#1-当前缺口) · [五项修复](#2-五项修复与验收) · [CI 设计](#3-ci-怎样拦住回归) · [本地执行](#4-本地怎样复跑) · [落地顺序](#5-落地顺序与完成条件)

## 1. 当前缺口

[现有工作流](../.github/workflows/ci.yml)在目标为 `main` 的 PR 及推送到 `main`、`feat/development-roadmap` 时运行。最近四次成功运行从创建到结束约为 [105 秒](https://github.com/Congmoow/MedProvenance/actions/runs/52973390582)、[94 秒](https://github.com/Congmoow/MedProvenance/actions/runs/52973722213)、[112 秒](https://github.com/Congmoow/MedProvenance/actions/runs/52973944920)、[111 秒](https://github.com/Congmoow/MedProvenance/actions/runs/52974236017)。这四次只用于估计原有反馈速度。

| 现有检查 | 实际覆盖 | 缺口与首个动作 |
|---|---|---|
| Protocol, Rust and Python | 冻结向量、契约、跨语言校验、Rust、Python、Compose 配置 | [最近一次](https://github.com/Congmoow/MedProvenance/actions/runs/52974236017/job/164017401331)运行了 57 项包测试和 21 项 Stage 4/5 测试。补充合成文件解码用例，并筛选本地发现的 37 项 Stage 3 测试。另设作业启动 Compose 服务 |
| .NET and Avalonia | Windows Release 构建与三个测试程序集 | [最近一次](https://github.com/Congmoow/MedProvenance/actions/runs/52974236017/job/164017401433)通过 104 项、跳过 5 项原生测试。Windows 作业内构建 Rust 库并设置 `MVM_HASH_LIBRARY`，核对原生用例确实执行 |
| Web portal | 锁文件安装、类型检查、lint、生产构建 | 缺登录后的浏览器操作。增加真实 API 下的撤销暂存、掩码叠加及序列浏览 |
| Anchor contract | Foundry 合约与发布向量 | 另测签名器日志、业务库和 Besu 共同经历中断与重启后的结果 |

两个容易漏检的入口是[路由测试](../tests/MedProvenance.Integration.Tests/HostAndSchemaSmokeTests.cs)和[双端快照测试](../tests/MedProvenance.E2E.Tests/DesktopTests.cs)。未设置 `MVM_EXPECTED_ROUTES` 或 `MVM_PORTAL_CHECK` 时，对应用例会直接返回。前者应通过 [run_routes.py](../tests/MedProvenance.Integration.Tests/run_routes.py) 注入路由，后者应通过 [run_web.py](../tests/MedProvenance.Integration.Tests/run_web.py) 传入真实快照。验收要核对场景结果，不能只读测试进程退出码。

在基线提交上只读核查时，GitHub 返回 `main` 的 `protected=false`，适用分支规则列表为空。工作流中的汇总检查与仓库强制保护是两项独立设置。

## 2. 五项修复与验收

原审查共七条行内评论，交易序号和空间单位各有一条重复。以下“已复现”来自同一基线的本机隔离服务、合成文件与临时脚本。“应通过”是修复目标。仓库现有用例仍需扩充。

### 2.1 P1　未签名预留放弃后，同钱包继续发布

**已复现。** 按[原评论](https://github.com/Congmoow/MedProvenance/pull/1#discussion_r5098819438)构造三个版本。V1 正常发布。V2 在预留后、写入业务库前中断，恢复写入后以 `NEVER_SIGNED_FENCED` 放弃。签名器的 `next_nonce=2`，链上 `pending=1`。重启签名器和 Worker 后，V3 又重试两次，仍为 `RETRYABLE`，链上没有事件。

**先解决契约约束。** [签名器](../src/MedProvenance.Signer/SigningService.cs)预留时递增序号，[放弃处理](../src/MedProvenance.Infrastructure/Abandonment.cs)关闭原发布。[日志](./contracts/signer-sqlite-schema.sql)要求序号唯一，[签名契约](./contracts/signing-service-contract.md)只允许指定发布方法。禁止回拨计数器、删除旧尝试、把旧序号交给另一发布或开放任意代签。仅写 `FENCED_UNUSED` 也不会让链上序号前进。

1. 核对原预留、签名栅栏的关闭记录与代数、发布请求、发布记录和链上锚定三张表的放弃证据，以及链上交易的最终状态。证据不足、正在签名或回执未知时，冻结受影响的钱包并给出可诊断的恢复状态，保留原始证据。
2. 建议单独评审限定用途的序号处置流程。仅在确认原交易从未签名、原发布已永久关闭后，才允许经批准的独立维护操作消耗空缺序号。固定操作范围、审计身份和幂等键，禁止生成业务存证事件。等待链上最终确认并核对日志后再开放后续发布。
3. 此路径需要先批准签名契约及日志迁移。批准前只做检测、隔离和恢复演练。原钱包无法继续发布时，此项仍未关闭。对已有缺口先只读盘点，迁移仅在隔离副本演练。

**应通过。** 扩展 [run_abandon.py](../tests/MedProvenance.Integration.Tests/run_abandon.py) 和 [run_a7.py](../tests/MedProvenance.Integration.Tests/run_a7.py)。原放弃用例在签名器启动前模拟失败，新增用例必须先看到 `RESERVED`。复现上述 V1→V2→V3，确认同一钱包三次发布的事件数依次为 1、0、1。重复放弃、处置中重启、并发发布不得重复处置或发出第二条事件。已签名但回执未知时按原交易对账，不能进入未签名路径。

### 2.2 建议 P1　截断体素不能进入正式发布和实验

**已复现。** [四维压缩文件](https://github.com/Congmoow/MedProvenance/pull/1#discussion_r5098819409)声明 4 × 4 × 3 × 2 个单字节体素。去掉末尾 12 字节再压缩，完整解码报错。质检前发布被拦，质检返回 `PASS`、0 帧后，发布达到 `CONFIRMED`，实验登记成功。五维文件也在函数测试中误通过。

**修复方向。** [同步解析](../src/MedProvenance.Imaging/NiftiHeader.cs)保持[导入契约](./contracts/imaging-ingest-contract.md)规定的流式读头。由 [深检 Worker](../services/imaging-worker/src/mvm_imaging_worker/deep_qc.py) 按数据偏移、全部维度和位深校验应有载荷，分块读完受支持的数据，检查压缩流结束状态。限制解压字节、耗时和峰值内存，支持取消与心跳。无法验证的维度、截断、解码错误或超限均不得自动通过。帧数有明确定义后再展示，禁止以非零计数代替读取验证。

**应通过。** 在 [Worker 测试](../services/imaging-worker/tests/)覆盖 NIfTI-1/2、压缩与未压缩、三至五维完整及截断文件。对其余可被头解析接受的维度明确支持或转复核。扩展 [run_qc.py](../tests/MedProvenance.Integration.Tests/run_qc.py) 和 [run_b5.py](../tests/MedProvenance.Integration.Tests/run_b5.py)，验证有效文件能正常发布和登记，坏文件在上传时拒绝或深检转复核，发布事件与新增实验输入均为 0。分别在发布受理前和受理后、签名前制造复核状态，验证两个检查点都能拦截。

**历史数据也要处理。** [发布就绪查询](../src/MedProvenance.Infrastructure/Releases.cs)目前会接受历史上任意一次符合条件的 `PASS`。针对受影响对象，用数据集、固定文件、摘要和质检规则版本识别有效结果，旧通过不能覆盖后来的复核或隔离。先统计，再分批复检，未完成时暂停这些对象的新发布和[实验登记](../src/MedProvenance.Infrastructure/Experiments.cs)。保留历史 Commit、原存证、实验输入和原质检记录。

### 2.3 P2　空间单位必须参与掩码配准判断

**已复现。** [单位不同的掩码](https://github.com/Congmoow/MedProvenance/pull/1#discussion_r5098819415)与毫米影像使用相同维度和矩阵。米制、单位未知两组均得到 `PASS / MATCH`，浏览器实际叠加了米制掩码。平移 7 个单位的对照正确转为复核。

**修复方向。** [Python 几何比较](../services/imaging-worker/src/mvm_imaging_worker/deep_qc.py)与 [Viewer API](../src/MedProvenance.Api/ViewerApi.cs)分别核对固定文件头中的空间单位。首版沿用[桌面端](../src/MedProvenance.Imaging/AlignedMask.cs)对已知同单位的要求，并保留目标、摘要、维度、有效矩阵和帧数检查。未知或不一致时允许单独检视，禁止宣称匹配。单位未进入当前冻结语义字段，不能向旧快照补写字段或更改 D-091 向量。

**应通过。** 本机复查发现 [run_web.py](../tests/MedProvenance.Integration.Tests/run_web.py) 的影像和掩码正例单位都是 `unknown`。将新的合成正例显式设为毫米，并把原组合保留为反例。覆盖毫米与毫米、毫米与米、单侧未知、双侧未知、矩阵漂移、目标错配和切换快照。[浏览器](../apps/web/tests/portal.mjs)只有在正例显示核对成功并解码出掩码，反例一律无叠加层，旧图层也应消失。桌面使用同组输入复核。

### 2.4 P2　修订切片后仍能取到完整 DICOM 序列

**已复现。** 同一病例的两张切片和另一序列的对照同时提交。通过[文件修订接口](https://github.com/Congmoow/MedProvenance/pull/1#discussion_r5098819467)（`/datasets/{id}/files`）改变第一张的一个像素字节，V2 仍有三个成员，但从两张同序列切片进入 OHIF 的清单均只剩自身。V1 仍完整。

**修复方向。** [文件上传](../src/MedProvenance.Application/Imports.cs)时可能尚未绑定逻辑对象。建议在绑定时维护可重建的目录，并让[查看器查询](../src/MedProvenance.Api/ViewerApi.cs)在目录缺失或冲突时从已授权快照的固定文件头确认成员。按同一 Commit、病例、Study UID 和 Series UID 限定范围，核实每一项的文件身份。缓存按固定内容复用，不能把全局文件去重关系当作数据集授权。旧快照也应能回退读取。不能证明完整时显式提示，禁止把残缺序列当作完整结果。

**应通过。** 扩展 [run_viewer.py](../tests/MedProvenance.Integration.Tests/run_viewer.py)、[run_volume.py](../tests/MedProvenance.Integration.Tests/run_volume.py) 和 [volume.mjs](../apps/web/tests/volume.mjs)。V1、V2 各从两张切片进入，均应得到两张，逐张下载核对版本摘要。另一序列只得自身。再测同 SOP 跨版本、其他病例、目录重建、撤权、过期链接及现有 24 层浏览。新旧版本不可串片。

### 2.5 P2　Web 能看见并取消仅留在暂存区的修订

**已复现。** [新增 A、暂存、再撤销工作区新增](https://github.com/Congmoow/MedProvenance/pull/1#discussion_r5098819426)后，门户显示已暂存 1、明细 0。“取消暂存”不可用，确认提交却将 A 写进新快照。按净变更筛选全部取消仍剩 1，直接传 A 的对象 ID 可清空。

**修复方向。** 保留[净变更](../src/MedProvenance.Application/Workspaces.cs)与[冻结暂存](../src/MedProvenance.Application/Staging.cs)的独立语义。在[审阅页](../apps/web/src/app/staging.tsx)增加可展开的“仅在暂存区”明细，标明原路径与冻结修订。逐项操作使用 `object_ids`，筛选组只作用于净变更。若提供“清空全部暂存”，应明确范围并单独确认。未取消时仍允许有意提交冻结内容，确认框明确列出保留数量。

大工作区采用按需分页。优先在原 [`getStagingIndex`](../src/MedProvenance.Api/WorkspaceApi.cs) 上通过内容协商增加紧凑响应，游标绑定工作区修订、暂存摘要与过滤条件。保留旧 JSON 及操作 ID，避免每次整库下载或在前端跨页求差集。若扩展接口，先更新[生成源](./contracts/build_openapi.py)，再生成 OpenAPI、校验客户端和旧版响应。

**应通过。** 扩展 [run_a4.py](../tests/MedProvenance.Integration.Tests/run_a4.py)、[run_review.py](../tests/MedProvenance.Integration.Tests/run_review.py) 和 [staging.mjs](../apps/web/tests/staging.mjs)。只剩 A 时可取消且计数归零。另加 B 后取消 A，提交结果仅含 B。明确保留 A 时则包含冻结的 A。覆盖跨页、来源筛选、同对象再次编辑、两个标签页过期修订返回 `409 WORKSPACE_MOVED`、只读账号与撤权。

## 3. CI 怎样拦住回归

### 3.1 触发范围与时间预算

保留四个现有作业。下表描述五项修复全部完成后的目标，过渡期按第 5 节分批启用。时间是从提交到反馈的**试行目标**，上线前另测冷启动和热缓存，尚无新增作业的稳定耗时数据。

| 触发时机 | 必跑内容 | 反馈目标 |
|---|---|---|
| `feat/**`、`fix/**` 推送 | 只运行受影响模块的快速测试。已有同提交 PR 时可省去这轮重复快速检查，判定失败时照跑。`feat/development-roadmap` 保留原四项 | 5 分钟内 |
| 目标为 `main` 的 PR | 四项基线、运行时路由、五项最小复现和命中的专项。纯说明文字可按下述规则减免联调 | 常规 15 分钟内 |
| 合入 `main` | 对实际合并 SHA 重跑基线和五项最小复现，加跑十步验收与双端核心流程 | 30 分钟内 |
| 每夜与手动 | 全部合成回归、完整六视图、并发和故障恢复。周度增加四验证者及规模检查 | 先记录耗时，再按瓶颈拆分 |
| 候选发布 | 同一 SHA 的完整回归、Windows 实机验收、离线与分发包检查。研究复演按交付内容选择 | 所有必选证据齐全后放行 |

- 使用 [PR 事件](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)，同时记录 PR 头、目标分支基线和实际检出的测试合并 SHA。目标分支变化后重新验证。按工作流和 PR 编号[取消过时运行](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/control-workflow-concurrency)，主分支与候选版本保留每次结果。
- 只允许明确列入白名单的纯说明文件减免三组联调，仍跑四项基线和文档检查。`docs/contracts`、`docs/fixtures`、`docs/reference`、路线图、协议正文、脚本、依赖锁、工作流与测试本身都可能影响执行。变更范围未知、重命名无法判定或分类失败时全跑。改动前后的路径都要检查。
- 前端继续用 `feat/ui-polish`。新增快速检查不能代替目标为 `main` 的 PR 检查。[定时工作流](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)可能延迟，发布时仅采信与候选 SHA 相符的结果，缺失时手动补跑。

### 3.2 三组真实服务检查

把上一节五个场景作为固定清单，分别由以下三组作业负责。每组包含一个能成功的对照和一个必须阻断的反例。每个作业独立准备环境，避免跨作业传递数据库、用户会话或密钥。

| 作业与适用改动 | 每个业务 PR 必跑 | 命中该类改动时加跑 |
|---|---|---|
| 发布与签名 · Signer、链、发布 Worker、证据 | 2.1 的预留后中断、放弃、进程重启、同钱包再发布 | [对账](../tests/MedProvenance.Integration.Tests/run_reconcile.py)、[RPC 恢复](../tests/MedProvenance.Integration.Tests/run_rpc_recovery.py)、签名落盘后与广播后故障、双请求竞争 |
| 影像与数据 · 上传、质检、查看器、实验 | 2.2 的截断四维与正常对照、2.3 的单位正反例、2.4 的两片修订查询。检查发布和实验输入副作用 | OCR、同 UID 双版、Orthanc 重建、完整体积浏览、[实验登记](../tests/MedProvenance.Integration.Tests/run_b5.py)和 SDK 撤权 |
| 双端交互 · Web、桌面、工作区 | 2.5 的浏览器取消和实际提交、2.3 的浏览器叠加断言，核对桌面与门户读取同一版本 | [107 条跨页](../tests/MedProvenance.Integration.Tests/run_review.py)、[并发提交](../tests/MedProvenance.Integration.Tests/run_submission.py)、[异常报告](../tests/MedProvenance.Integration.Tests/run_report.py)、六视图与桌面导入 |

协议、权限、跨模块基础设施、数据库或契约改动同时触发三组扩展。Rust、缓存、SDK 还需 [Stage 2](../infra/scripts/stage2-check.ps1) 的原生与托管对照。合约改动同时运行测试链发布，避免仅用合约单测代替 Worker 验证。

### 3.3 执行环境与成本

1. **先跑通干净环境。** Windows 保留 .NET 10 和 Avalonia。Ubuntu 试跑 Linux 容器联调，安装 Python 3.12、.NET 10、Node 24、锁定的 Chromium 与所需系统库。沿用[隔离栈](../tests/MedProvenance.Integration.Tests/live_stack.py)，按场景启动 PostgreSQL、MinIO、模拟身份、Temporal、Worker 和可选服务。签名用例另需 Foundry、固定 `forge-std`、预置 Solc 0.8.28、Besu、临时信任根与 mTLS 身份。
2. **处理平台差异。** 现有 PowerShell 脚本依赖 `.venv/Scripts/python.exe`、`npm.cmd` 或 Windows 原生库名。Linux 用项目选定的 Python 直接调同一批驱动。核对 Chromium、中文字体、OCR 字体、无窗口绘制、Docker 挂载及 WebGL。先证明干净运行器能跑，再将相应作业设为必需。
3. **控制重复构建。** [MinIO 镜像](../infra/docker/minio/Dockerfile)会编译两个 Go 项目，`live_stack.py` 启动时使用 `--no-build`。各作业先确保本地镜像存在并校验来源。优先缓存锁定依赖与可信构建层，未命中可以从固定来源重建。缓存键含平台、工具版本和依赖摘要。工作流之间不复用可写数据卷、签名日志、浏览器配置或 `.next` 运行状态。
4. **限定公开输出。** 仅用合成影像和公开向量。PR 默认 `contents: read`，第三方 Action 固定到完整提交，避免用带权限的 `pull_request_target` 执行提交者代码。遵循 [Actions 安全使用建议](https://docs.github.com/en/actions/reference/security/secure-use)。只上传白名单内的脱敏结果，截图须确认仅含合成内容，禁止上传令牌、下载链接、原始请求、链目录、数据库和完整浏览器跟踪包。

### 3.4 合并与失败处理

**建议新增固定名称的汇总作业 `CI gate`。** 外层工作流始终响应目标 PR，分类在作业内完成。汇总作业以 `needs` 列出所有上游，使用 `if: always()` 核对计划和产出。[GitHub 对跳过检查的处理](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks)可能让依赖项跳过，或让整条工作流的检查一直等待，因此汇总作业必须主动判错。

| 输入结果 | 合并判定 |
|---|---|
| 必跑作业成功、场景清单齐全、各断言通过、提交匹配 | 通过 |
| 必跑作业失败、被取消、超时、未执行、零项、无报告或报告属于旧提交 | 阻止合并，列出缺项和最小复跑命令 |
| 纯文档减免或未命中额外专项 | 只有分类结果明确记录原因时允许，单列为不适用 |
| 依赖下载或运行器故障 | 单列环境失败，允许一次有记录的重试。业务断言失败保留首份证据，禁止重跑取绿 |

待汇总检查稳定后，由维护者授权启用 [`main` 分支保护](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)，要求经 PR、基线最新、指定来源的唯一 `CI gate` 成功，并确认管理员绕过策略。先在临时目标分支用同等规则验证断言失败、缺报告、纯文档减免和正常通过。切换到 `main` 后复查真实 PR 的合并状态。更名时先让新旧检查并行，切换必需项后再移除旧名。

合入后若失败，暂停候选发布，记录首个失败 SHA 和责任模块。先在同一提交复跑定位，修复或回退经独立 PR 处理。夜间失败保留触发版本并在下一次同类变更中补验，不以次日绿灯掩盖原失败。

## 4. 本地怎样复跑

### 4.1 现有命令

五个缺陷的复现已加入[定向检查](../tests/MedProvenance.Integration.Tests/README.md#五个缺陷的最小复跑)。下方同时列出原有的分项命令。Windows x64 从仓库根目录启动独立 PowerShell 7.4 或更高版本会话，按[首次检出](../README.md#81-开工前基线与实施顺序)、[联调准备](../tests/MedProvenance.Integration.Tests/README.md)和[研究环境](./11-research-deployment-and-reproduction.md)准备依赖。不要同时运行演示和会覆盖 `bin`、`node_modules`、`.next` 的任务。

**日常开发。** 先做最接近改动的检查。下面示例用已安装的依赖，在当前检出的同盘上生成独立输出目录。构建原生库并把路径传给 .NET 和 Python，避免原生测试被静默跳过。初次准备 Web 时先按锁文件安装，并在 `apps/web` 安装项目对应的 Chromium。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$python = (Resolve-Path .venv/Scripts/python.exe).Path
$tests = 'tests/MedProvenance.Integration.Tests'
$work = Join-Path ([IO.Path]::GetPathRoot($PWD.Path)) ('mvm-check-' + [guid]::NewGuid().ToString('N'))
$env:TEMP = $env:TMP = (New-Item -ItemType Directory -Path $work).FullName
& ./infra/scripts/use-web-node.ps1
cargo build --locked --release --manifest-path crates/hash-engine/Cargo.toml --target-dir "$work/cargo"
$env:MVM_HASH_LIBRARY = (Resolve-Path "$work/cargo/release/mvm_hash_engine.dll").Path
dotnet build MedProvenance.sln -c Release --nologo
dotnet test MedProvenance.sln -c Release --no-build --nologo
& $python -I -B -X utf8 "$tests/run_routes.py"
& $python -I -B -X utf8 docs/contracts/validate_contracts.py
& $python -I -B -X utf8 -m pytest -q -p no:cacheprovider
npm.cmd --prefix apps/web run typecheck
npm.cmd --prefix apps/web run lint
npm.cmd --prefix apps/web run build
```

**本机对照结果。** 在 `4a56071` 和已安装依赖的 Windows 环境复跑了上面的日常命令，临时输出改放同盘的隔离测试目录。本次用时 59.5 秒，.NET 109 项通过、0 跳过，包含 CI 跳过的 5 项原生测试。另行核对 69 个操作的运行时路由和契约，Python 57 项通过，Web 类型检查、lint 与生产构建通过。`pytest-asyncio` 提示尚未显式选择异步夹具的事件循环范围，后续应固定配置并复测。此计时不含首次安装及以下联调。

**定向联调。** 在同一会话按需选择。先准备 Linux 容器、[本地 MinIO 镜像](../infra/docker/minio/Dockerfile)、影像 Worker 和测试链依赖。浏览器使用正式构建。以下命令只使用合成数据。

```powershell
& $python -I -B -X utf8 "$tests/run_abandon.py"
& $python -I -B -X utf8 "$tests/run_a7.py"
& $python -I -B -X utf8 "$tests/run_qc.py"
& $python -I -B -X utf8 "$tests/run_b5.py"
& $python -I -B -X utf8 "$tests/run_viewer.py"
& $python -I -B -X utf8 "$tests/run_volume.py" --output "$work/volume"
& $python -I -B -X utf8 "$tests/run_a4.py"
& $python -I -B -X utf8 "$tests/run_review.py" --output "$work/staging"
& $python -I -B -X utf8 "$tests/run_web.py" --chain --output "$work/portal"
```

`run_volume.py` 和 `run_review.py` 只有传入 `--output` 才运行浏览器检查。`run_web.py --layout-only` 只选总览、核验和显示相关部分，不能覆盖暂存及掩码。仅运行 `dotnet test` 时还需区分有无真实 API、原生库和桌面样本。

**阶段验收。** 在干净检出中先完成日常开发段的环境和变量初始化，再依次执行。Stage 0 会刷新 Web 依赖，原生 PostgreSQL 校验需额外准备。Stage 2 构建原生库并运行 .NET 原生用例。Stage 3 使用仓库外的新目录和[研究环境手册](./11-research-deployment-and-reproduction.md)所列附加依赖。

```powershell
pwsh -NoProfile -File infra/scripts/stage0-check.ps1 -Strict -Full -NativePostgres
pwsh -NoProfile -File infra/scripts/stage1a-check.ps1
pwsh -NoProfile -File infra/scripts/stage1b-check.ps1 -Screenshots "$work/stage1b"
pwsh -NoProfile -File infra/scripts/stage2-check.ps1 -TargetDir "$work/cargo"
pwsh -NoProfile -File infra/scripts/stage3-check.ps1 -OutputDirectory "$work/stage3" -TargetDir "$work/cargo"
& $python -I -B -X utf8 -m pytest -q -p no:cacheprovider experiments/stage4/tests experiments/stage5/tests
```

### 4.2 覆盖清单

| 范围 | 基础入口与扩展项 | 收口证据 |
|---|---|---|
| 契约与数据库 | [Stage 0](../infra/scripts/stage0-check.ps1)、[路由检查](../tests/MedProvenance.Integration.Tests/run_routes.py)、生成物一致性、隔离 PostgreSQL 与 SQLite | D-091 冻结向量和兼容向量不变。当前 69 个操作的路径、方法、授权元数据匹配，另有越权拒绝用例 |
| 写入、发布与恢复 | [Stage 1A](../infra/scripts/stage1a-check.ps1) 的 A1–A8、桌面导入和[十步验收](../tests/MedProvenance.Integration.Tests/run_acceptance.py) | 幂等、过期 Ref、部分提交、故障后重试、唯一链上事件、离线 FULL 与 EVIDENCE_REPLAY 差异均有独立断言 |
| 双端协作 | [Stage 1B](../infra/scripts/stage1b-check.ps1)、第 2 节全部新增用例、[暂存分页](../apps/web/tests/staging.mjs)和[影像体积](../apps/web/tests/volume.mjs) | 四身份、即时撤权、跨库隔离、六视图及双端锁定同一快照。核对新版本内容、旧版本不变和异常恢复 |
| 原生与缓存 | Stage 2、[SDK 取件](../tests/MedProvenance.Integration.Tests/run_sdk.py)、[Stage 5 专项](./reviews/stage5/README.md)的 RPC、报告、并发、布局 | 托管与原生一致，缓存命中仍鉴权，依赖中断可恢复，历史告警可追溯 |
| 规模与研究复演 | [Stage 3](../infra/scripts/stage3-check.ps1) 的普通检查、按需 `-Pilot` 与 `-Defense`、[Stage 4 独立复演](./13-research-pipeline-replay.md) | 区分合成试跑与正式测量。覆盖千项边界、十万条目、四验证者、冻结输入、输出复算和故障对照。Stage 4 另需已核验的 Linux wheel 与独立归档 |
| Windows 分发 | [打包与离线检查](./14-engineering-and-release.md#3-windows-桌面交付物)及干净 Windows 实机 | MSI 提取、便携包和摘要逐项一致。另行记录实际安装、升级、卸载和无网络启动。提取自检不能代替安装验证 |

**实际操控是前端交付的一部分。** 每次相关修改后重启受影响的客户端。桌面验证五页、标题栏和任务栏、键盘焦点、字号保存、导入、暂存、切换快照、在线与离线核验。Web 对照[原型](../design-prototypes/web-portal/README.md)，核对六视图、桌面和窄屏、浅深主题及 12/14/16 px。复测空态、错误恢复和撤权。记录操作步骤、结果及合成截图，历史参考见[双端验收记录](../design-qa.md)。

**真实样本另列。** 默认不开启 `-LocalSamples`、`--lidc` 或真实来源路径。需要实样结论时，仅在已授权的隔离环境按[本地影像检查](../tests/MedProvenance.Integration.Tests/README.md#本地标注叠加)只读验证。未运行的实样、512 MiB 大文件、四节点或正式规模测试单列为未执行，不能从小样本外推。

### 4.3 统一入口

[跨平台调度脚本](../infra/scripts/check.py)与 CI 共用一份可机读的场景清单。保留原有命令作为独立入口。执行前可以用 `--list` 查看当前提交选中的场景。

| 参数 | 用途 |
|---|---|
| `--profile quick` | 无需启动容器，运行所改模块的单元、类型、契约和必要构建检查 |
| `--profile pr --base origin/main` | 预览本次变更影响，执行与 PR 一致的基线、五项最小复现及相关专项 |
| `--profile full` | 同一源码版本的全部合成回归，包含浏览器、故障注入、原生库及运行时路由 |
| `--profile release` | 汇总指定候选提交的完整回归、规模、四节点、Windows 包和实机记录。缺少必需的人工结果时保持待验收 |
| `--list`、`--case`、`--output` | 查看选择原因、单场景复跑和指定独立输出。列举或单场景成功不代表整组通过 |

清单逐项记录场景标识、关联风险、源码及测试路径、依赖、平台、命令、超时、预期断言、失败时最小复跑方法。由同一入口生成 CI 计划和本地计划。本地比较基线与当前分支共同祖先，同时纳入已暂存、未暂存及新增文件。明确只读取受版本管理的项目范围，忽略本地医学数据和秘密配置。先检查工具、端口、空间、镜像及容器就绪状态，避免跑到最后才发现缺依赖。

**结果必须能审计。** 每轮独立目录保存提交、是否有未提交变更、清单版本、平台、依赖版本、样本生成种子、耗时、预期与实际场景、重试和清理结果。输出便于阅读的摘要及机器可读结果，保留 JUnit、TRX 与经筛选的失败证据。区分通过、断言失败、环境阻塞、未执行、取消、不适用。必选项缺失一律非零退出。同一场景重跑保留原失败，不覆盖历史证据。

单独运行合成复现时，记录服务器返回值及实际产生的副作用。例如，拒绝发布还要核对新增事件数为 0，撤销暂存还要核对最终快照成员。CI 和本地各跑一次，比较相同场景的断言和清单，允许临时端口、随机 ID 与耗时不同。

测试进程退出时仅回收本轮创建的容器、网络、卷、进程和临时身份。中断后按运行标识核对遗留资源。不得清理他人环境或使用全局 Docker 清理命令。

## 5. 落地顺序与完成条件

| 批次 | 负责模块与依赖 | 可独立验收的结果 |
|---|---|---|
| 0　建立复现基线 | 测试与基础设施。以 `4a56071` 为固定对照 | 五条验收断言在旧版分别因预期缺陷失败，正常对照通过。保存脱敏记录，环境错误不算复现。补齐运行时路由与 Windows 原生测试 |
| 1　先处理发布风险 | 影像 Worker、API、实验登记负责 2.2。发布 Worker 与签名器负责 2.1，序号处置依赖契约决策 | 两条路径分别提交测试和修复。截断文件不能发布或登记，同一钱包可安全继续发布。任一项尚未关闭时暂停候选发布 |
| 2　恢复正确查看与审阅 | 影像、目录、Web 及桌面。2.3 与 2.2 共用样本，2.4 独立，2.5 先确认接口兼容 | 五项回归全部通过。原快照摘要、旧客户端、权限和现有正常用例仍通过。前端改动经 `feat/ui-polish`，附重启后的操作证据 |
| 3　启用合并检查 | CI 维护者。从第 0 批开始试跑，先接入已修复场景 | 同一提交本地与 CI 的预期清单一致。逐一验证五种回归、缺原生库、缺浏览器报告、错误 SHA、纯文档减免和取消重跑。先在临时目标分支确认失败会阻止合并，再切换主分支规则 |
| 4　形成发布基线 | 发布与测试维护者。依赖前四批 | 干净检出完成整套合成回归及候选项。归档结果、实机记录、已知限制和恢复演练。正式测量与授权实样单独出具结果 |

**从复现起步。** 将临时复现整理进现有测试目录，给五个场景分配稳定标识。先验证旧版失败原因，再把期望正确行为的测试与对应修复一起交付。未修复的场景保留在缺陷跟踪和隔离复现中，不能把已知错误写成成功条件。分支保护、扩大签名权限和变更存量数据需另行授权。

**完成判定。** 以下条件全部满足才能宣布本轮收口。

- [ ] 五项各有修复前失败、修复后通过和正常业务对照，能从 CI 报告定位到测试及责任模块。
- [ ] 每项对外操作都有成功和适用的拒绝场景映射。重点覆盖跨库、角色、撤权、幂等、过期修订、依赖中断与恢复。每项不适用条件写明理由。
- [ ] 自动检查能识别应跑未跑、错误版本、零测试、依赖缺失和报告缺失。当前 PR 必选项全部通过，合入后的真实 SHA 也通过。
- [ ] 按建议的 10 轮试跑核对时间预算，覆盖冷启动、热缓存和故障演练。逐轮记录排队、构建、业务运行、失败原因与重试，按实际耗时调整并行度。超过预算时先优化构建与分组，保留五项最小复现。
- [ ] 相同候选版本完成发布回归、桌面与 Web 实操、安装包及离线验证。无未解释的必选跳过、未清理的测试资源或未经授权的输出。
- [ ] 以后每项缺陷都附最小复现和防回归断言。新增接口或独立脚本须登记到清单并说明运行层级。定期核对 OpenAPI、测试发现结果、脚本清单及实际执行记录，发现遗漏即补测。
