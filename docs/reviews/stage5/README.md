# Stage 5 工程验收

这份记录只覆盖本轮变动与直接相关的故障路径。[阶段 3 实验](../stage3/README.md)的原始记录、图表、参数和历史结论保留。下面的定向补测没有并入原实验样本。构建与运行方法见[工程交付指南](../../14-engineering-and-release.md)。[本轮汇总数据](./observations.json)不含逐文件的临床记录。

## 1. 发布核验与实验登记

原始记录中有两次无法从现存证据唯一归因的中断。[四节点第五轮](../stage3/e4-publication.md)恢复文件后的 FULL 曾返回 `INCOMPLETE`，当时的进程日志没有组件与原因。[十版历史](../stage3/e4b-proof-and-withdrawal.md)的一次输入登记返回 HTTP 500，记录了 `NullReferenceException` 类型，没有足够栈帧。后续重跑成功，仍保留两次原始失败记录。

在隔离网络把验证者列表的响应改为 null，修复前可稳定触发登记 500。此次栈帧落在 `Besu.CheckAsync`，异常为 `InvalidOperationException`，与原登记故障的异常类型不同。修复后的[响应校验](../../../src/MedProvenance.Chain/RpcResponse.cs)检查请求标识、必需字段、数量和字节格式。诊断只使用固定操作名和类别。

| [节点专项](../../../tests/MedProvenance.Integration.Tests/run_rpc_recovery.py) | 结果 |
|---|---|
| 9 种空结果、8 种不完整响应 | 已受理核验报告 `INCOMPLETE`，组件为 `CHAIN`，原因是 `UNREACHABLE`。空结果期间实验登记返回 503，没有创建实验输入 |
| 传输中断 | 只读操作在原时间预算内补发一次。连续丢失两次时停止，正常返回但内容矛盾时不重试 |
| 已确认回执出现不同区块身份 | 报告 `CHAIN_MISMATCH`。恢复后 FULL 通过，同键登记只有一个输入，原事件只有一条 |
| [回环传输测试](../../../tests/MedProvenance.Integration.Tests/RpcTransportTests.cs) | 四项通过，包括交易广播和未列出的操作均不自动补发 |

首轮修正后的空结果检查通过，随后两次对照分别在另一处响应检查及注入目标之前中断。增加定位信息后观察到，原本要核对 `eth_call` 的一轮，较早的 `eth_getTransactionByHash` 已出现传输或响应异常。收紧重试条件并独立验证后，整组通过。此观察也不能反推最早那次 FULL 中断的原因。

在提交 `b28ec2b` 另外执行[四验证者对照](../../../experiments/stage3/evidence_controls.py)。当前变更集缺失时请求可重试，尚未签发交易。只有远祖证据缺失时，当前发布可确认，重放不完整，冻结输入被阻止。补回原文后只冻结一次。拒绝访问、原文截短、包变化和网络不可达均按各自原因报告，最终 FULL 通过，发布事件数为 1。另行复测 [SDK 取件与撤权](../../../tests/MedProvenance.Integration.Tests/run_sdk.py)通过。

## 2. 正式门户与设计原型

对照[前端设计原型](../../../design-prototypes/web-portal/README.md)与[评审说明](../../../design-prototypes/web-portal/design-qa.md)，使用 Chromium 和隔离服务核对正式应用。验收图全部来自合成病例。原型中的场景开关、模拟交易、固定病例与模拟字节偏移没有进入正式端。

| 视图 | 核对内容 |
|---|---|
| 数据集总览 | 浅色导航栏、数据集卡片、版本血缘与快照详情。浏览器前进、后退和刷新都固定到相应版本。没有首个提交的库保持空态 |
| 暂存审阅 | 来源与逻辑层组合筛选，跨页选择保持全局计数，旧修订不能覆盖当前修订 |
| 影像对比 | 深色双视口，实际读取不同版本的像素，调整窗宽窗位与缩放，错误标注目标不叠加，OHIF 与 NiiVue 均绘制成功 |
| 发布存证 | 先查看已经确认的 V2，再切换至未发布 V3，后者不沿用前一版本的回执 |
| 完整性核验 | 核对报告身份、冻结摘要和文件实测值。跨病例定位后保持相同版本并重算包含证明。拒绝读取时不填造实际摘要 |
| 合规与实验 | 从撤回范围定位冻结输入，阻止病例泄漏，清理工作区经确认后产生新提交，旧版本仍可定位 |

[浏览器验收](../../../apps/web/tests/portal.mjs)覆盖四种身份、浅深主题、14/16/18 像素字号、键盘退出、双标签页偏好同步、失败恢复与即时撤权。每个标签页保留自己的快照。窄屏基准为 390 × 844。对比两个候选界面时，发现选中节点、分支名与核验历史列可能移出视口。修正后，当前节点与两个分支名可同时看到，基准与目标版本同排，历史条目完整显示四个字段。

[文件异常场景](../../../tests/MedProvenance.Integration.Tests/run_report.py)向两个合成病例分别注入读回字节变化和访问拒绝。系统保留原文件，只改本次测试 Worker 的读取结果。独立计算实测摘要和预期摘要，与报告逐项相符。历史重放通过时仍提示最近一次 FULL 的告警，恢复后新核验通过，原报告可以查回。撤权后旧下载链接被拒绝。首轮撤权定位器误选表格行，另一次页面导航误匹配同名业务按钮，修正测试定位后复测通过。

![合成文件的摘要差异及对应抽检对象](difference.png)

[窄屏版本血缘](overview-narrow.png) · [窄屏核验历史](verification-narrow.png)

## 3. 暂存和并发提交

### 相同输入的两次暂存

[对照程序](../../../experiments/stage5/stage_review.py)直接复用已核对的 [MR 选集](../stage3/portal-review.md)。每个规模仅导入一次。先在 `3981db7` 构建的 API 中暂存和预览，调用正常撤销接口，再在 `a01d707` 的 API 中重复。两端都重新启动服务进程，读取完整暂存响应，计时不包含导入、启动和浏览器检查。两个版本的工作区修订号依次前进，暂存摘要、候选成员与其他预览字段一致。未发起发布。

| 规模与版本 | 暂存及响应（秒） | 预览（秒） | 合计（秒） | API 峰值工作集（MiB） |
|---|---:|---:|---:|---:|
| 1K 试跑，原版 | 0.755 | 0.243 | 0.998 | 153.1 |
| 1K 试跑，新版 | 0.804 | 0.292 | 1.095 | 149.9 |
| 100K 对照，原版 | 29.746 | 9.673 | 39.418 | 1962.2 |
| 100K 对照，新版 | 21.517 | 7.161 | 28.678 | 1411.6 |

同一事务内按变更身份和修订从数据库复制原始状态，减少 JSON 传输。读取时按列解析，逐项重算规范摘要，保留与原始数组的等价性测试。授权查询仍要求文件在本库直接登记或已由本库提交引用。[暂存实现](../../../src/MedProvenance.Application/Staging.cs) · [摘要回归](../../../tests/MedProvenance.Integration.Tests/StagingDigestTests.cs)

100K 的本次总时间下降 27.25%，API 峰值工作集下降 28.06%。两版均未发生传输重试，门户折叠时没有取明细，也没有取完整暂存索引，展开和翻页各取 50 条。1K 试跑新版慢约 0.10 秒。以上各测一次，顺序固定，存在缓存和同时运行的其他负载影响。不能据此推断稳定加速比，也不把早先修正审计查询前的 213.23 秒当成这次的直接对照。

### 并发提交的完成率与耗时

[接口对照](../../../tests/MedProvenance.Integration.Tests/run_submission.py)从同一合成根派生两条 WORK 分支。每组 16 个已暂存工作区，分别移动不同对象。独立组同时发起 16 个调用，有序组在一次 [SDK 调用](../../../packages/sdk-python/README.md)内按同一目标分支排队。两组都允许在无冲突时最多刷新 5 次。每轮额外用同对象竞争检查冲突。

| 版本 | 模式 | 完成 / 16 | 刷新预算耗尽 | 实际提交请求 | 刷新次数 | 整组耗时（秒） |
|---|---|---:|---:|---:|---:|---:|
| `9ddf22a` | 独立 | 6 | 10 | 81 | 65 | 21.781 |
| `9ddf22a` | 有序 | 16 | 0 | 16 | 15 | 19.282 |
| `b85f863` | 独立 | 7 | 9 | 79 | 63 | 9.890 |
| `b85f863` | 有序 | 16 | 0 | 16 | 15 | 15.812 |

第二轮在修正预览超时后仍发写请求、刷新后误返回旧失败任务编号的问题后执行。有序组两次均完成全部请求，第二轮用时超过独立组。独立组中有请求提前终止，不能单看整组耗时。两轮均确认父链完整，发生重叠编辑时返回 `OBJECT_CONFLICT` 并保留暂存，错配摘要和无权访问均不提交。

该协调仅覆盖一次 SDK 调用，服务端仍执行最终 Ref 条件更新。没有跨进程全局排队或自动覆盖。此处的 16 个对象与真实 HTTP 路径不同于[原 E1b 持续负载](../stage3/e1b-contention.md)，原有请求和终态数不变。

## 4. 分割配对

[原桌面检查](../stage3/defense.md)对 166 份 SEG 各检查一个候选，78 份可直接叠加。另 88 份中存在重复来源、行方向相反、原点精度差异和缺少直接引用等情况。本次沿用同一候选选择顺序，另加逐帧检查。

桌面默认仅接受唯一来源。多段对应同一切片时，需要显式选择已声明的分割段。勾选「核对网格后重排」后，[本地检查器](../../../src/MedProvenance.Imaging/PixelOrder.cs)按图像位置、方向与像素间距比较两套物理网格。只允许可逆的一一对应，包括行列互换和反向。方向与间距差异上限为 `1e-5`，四角物理误差上限取 0.0001 mm 与最小间距的千分之一中较小者。这些阈值只用于工程预览，未进行临床验证。遇到重采样、缺少明确参考或越界时不显示叠加。只重排预览像素，不改写原图、标注或协议。

参考 [DICOM 分割功能组](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_A.51.5.html)、[分割段标识](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_C.8.20.3.html)和[影像平面](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_C.7.6.2.html)。[独立复核](../../../tests/imaging/run_grid.py)用 NumPy 最小二乘投影索引，用 pydicom 解码选中帧，逐像素前景摘要与 [C# 输出](../../../tests/imaging/verify_grid.cs)对比。

| 口径 | 数量 | 同向网格 | 索引重排 | 明确选段 | 缺少本地直接来源 | 位置误差 | 非一一对应 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 每文件一个候选 | 166 | 85 | 64 | 8 | 5 | 3 | 1 |
| 分割帧 | 4,332 | 986 | 1,101 | 998 | 881 | 347 | 19 |

同向网格包含通过可选物理误差检查的候选。多段情况优先归入「明确选段」。固定候选可核对 157 份，剩余 9 份包括 ReMIND 缺少直接来源 5 份、HCC 位置误差 2 份、PROSTATEx 位置误差和非一一对应各 1 份。逐帧检查时，3,451 帧能对照本地来源，3,085 帧通过像素核对，366 帧拒绝叠加。两种口径的独立检查均未发现错误接受、错误拒绝或像素摘要不符。没有直接来源的 881 帧未计入像素比对。

[24 项掩码测试](../../../tests/MedProvenance.E2E.Tests/MaskPreviewTests.cs)覆盖非方形网格的八种离散变换、位置漂移、段号绑定与清空选择、跨字节帧、NIfTI 空间单位等。桌面选段和重排选项只影响本地查看，Web 不自动猜测多帧对应。

## 5. MR 深度检查

在原计划的 111 个病例中核对了 100,000 份独立 MR 文件，共 4,867,961,998 字节。[本轮统计](./observations.json)的 `mr_inspection` 保留汇总和执行提交。三种本地检查状态互斥。

| 检查项目 | 数量 |
|---|---:|
| 已读取并检查的文件 | 100,000 |
| 解码帧 | 100,000 |
| 自动检查通过（PASS） | 94,553 |
| 其他待复核（REVIEW） | 0 |
| 需要隔离复核（QUARANTINED） | 5,447 |
| 未检查 | 0 |
| C# 同步头摘要与 Python 深度检查语义摘要不一致 | 0 |

没有文件将 `BurnedInAnnotation` 设为 `YES`。像素文字检测仍在 5,447 份文件中标出 5,584 个候选区域。风险标记本身无法确认文字是否包含可识别身份的信息。这些文件仍须人工核查，不能依据语义摘要一致就解除隔离。

### 复核方法

[本机驱动](../../../experiments/stage5/mr_qc.py)只读[真实取件计划](../../../experiments/stage3/real-read-plan.json)中的 MR 组，要求来源数量、病例数、总字节、设计摘要和选集摘要都与既有实测相符。每份原文先核对字节数与 SHA-256，再将同一份已验证的字节交给[正式影像 Worker 的检查函数](../../../services/imaging-worker/src/mvm_imaging_worker/deep_qc.py)执行解码、语义提取和按检测策略触发的文字检查。只在本机按位置保存进度、汇总计数和摘要，不保留识别文字。

第一次准备时误读了总计划中的键，在像素扫描前停止。修正后从固定提交 `3981db7` 执行，完成首批 128 份后主动退出，再从已完成 128 份继续。执行身份包括处理代码、依赖版本与 OCR 模型身份。批次中断时只有已提交到本机记录的整批结果可以复用。人工检查与模型风险标记分开处理。

[跨实现核对](../../../experiments/stage5/mr_compare.py)只读进度库，同时读取同一选集在 API 入库时产生的同步头摘要。默认检查拒绝未完成的批次。使用 `--progress` 可以观察已处理部分，不能用它出具全量结果。该流程不在历史测量数据库补写 `QC_COMPLETED` 事件，也不触发平台放行、发布或删除。检测出文字风险需要人工复核，未报风险也不构成完全去标识证明。

## 6. 复核入口

使用[部署手册](../../11-research-deployment-and-reproduction.md)中的独立工作目录。常规合成回归按变动选择执行。进行浏览器验收前先构建正式门户并安装项目锁定的 Chromium。四节点对照使用本轮独立网络。Windows 版打包见[工程交付指南](../../14-engineering-and-release.md)。

```powershell
$python = (Resolve-Path .venv/Scripts/python.exe).Path
$work = Join-Path 'D:/mvm-study' ([guid]::NewGuid().ToString('N'))
$env:TEMP = $env:TMP = (New-Item -ItemType Directory -Path $work -Force).FullName
& ./infra/scripts/use-web-node.ps1
dotnet build MedProvenance.sln -c Release --nologo
dotnet test MedProvenance.sln -c Release --no-build --nologo
& $python -I -B -X utf8 -m pytest -p no:cacheprovider -q packages/sdk-python/tests experiments/stage5/tests
& $python -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_rpc_recovery.py
& $python -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_report.py --output "$work/report"
& $python -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_submission.py --output "$work/submission.json"
& $python -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_web.py --layout-only --output "$work/layout"
```

以下命令只适用于已有读取授权的独立环境。先按[原生工具准备](../../../infra/scripts/prepare-native-study.ps1)准备临时栈，指定已核对的 `3981db7` 对照构建。每个规模独立创建输出目录。不要把本地文件、个人配置、临时库或逐位置摘要提交到 Git。

```powershell
$source = (Resolve-Path ./datasets).Path
$tools = Read-Host '输入经核对的原生工具目录'
$control = Read-Host '输入对照版 API 发布目录'
$controlHash = Read-Host '输入已独立保存的 MedProvenance.Application.dll SHA-256'
& $python -I -B -X utf8 tests/imaging/run_grid.py --datasets $source --output "$work/grid-files.json"
& $python -I -B -X utf8 tests/imaging/run_grid.py --datasets $source --all-frames --output "$work/grid-frames.json"
& $python -I -B -X utf8 experiments/stage5/stage_review.py --datasets $source --tools $tools --control $control --control-sha256 $controlHash --output "$work/review"
& $python -I -B -X utf8 experiments/stage5/mr_qc.py --datasets $source --output "$work/inspection" --workers 3
& $python -I -B -X utf8 experiments/stage5/mr_compare.py --inspection "$work/inspection" --review "$work/review"
```

在仅核对现有结果时直接执行最后一条，指向原有两份材料即可。不要重启已完成的导入与检查。1K 试跑给 `stage_review.py` 加 `--pilot` 并使用独立输出位置。完整对照要求先核对实际输入，不能用试跑值代替。

## 7. 本地工程检查与交付

| 检查 | 实测结果 |
|---|---|
| [开工基线](../../../infra/scripts/stage0-check.ps1) | 在独立检出 `167aebc` 执行 `-Strict -Full -NativePostgres`，23 项通过，汇总失败 0、警告 0。包括 Python 包测试 57 项、.NET Release 测试 81 项（协议 32、端到端测试程序集 30、集成测试程序集 19）和合约测试 15 项 |
| 本地复核 CI 步骤 | actionlint 通过。Ruff 检查及 13 个文件的格式检查通过，mypy 检查 9 个源文件无错误。单独的 Python 3.12 环境中包测试 57 项、Stage 4 与 Stage 5 测试 21 项通过。包测试与上行有重叠 |
| [演示启动](../../../infra/scripts/start-demo.ps1) | 首次用 pip 在线获取构建依赖时代理连接失败，未能安装 setuptools。加入离线缓存路径后，在独立检出 `d6a572b` 执行 `-Prepare -Chain -CheckOnly`，安装 73 个 Python 包及 258 个 Web 包，复用经版本核对的 MinIO 镜像，通过服务与身份检查并回收本轮容器、卷和网络 |
| 项目级 Node 选择 | 另一轮在已有环境运行 `-Chain -CheckOnly`。启动前为 22.15.0，运行时为 24.24.0，结束后恢复为 22.15.0 |
| [Windows x64 打包](../../../infra/scripts/package-desktop.ps1) | 从 `9570319` 构建。MSI 解包核对 259 份文件，启动自检通过，ZIP 与解包载荷一致。已核对两个归档的 SHA-256。未作代码签名，未在用户系统安装、升级或卸载 |

合约构建仍显示三处测试函数可改为纯函数的提示，以及关于事件、循环内回退和整数类型转换的静态检查提示。基线表内的警告数只反映该脚本汇总。上表描述本地执行结果，远端检查以对应 PR 和合入提交的 GitHub Actions 记录为准。
