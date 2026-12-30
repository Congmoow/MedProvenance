# 研究环境部署与复演

本手册面向 Windows x64 和 PowerShell 7。先用合成影像复演，再按实际数据授权选择是否测量本地来源。全部命令从项目根目录运行。单机部署可以观察接口、工作流和节点行为，不能证明跨机构容灾能力，也不构成临床验证。

## 1. 首次准备

1. 按[开工基线](../README.md#81-开工前基线与实施顺序)准备 Python 3.12、Node.js 与 npm、.NET 10、Rust、C++ 链接工具、Foundry、Solc 0.8.28、固定版 forge-std 和原生 PostgreSQL 16.6 平台包。启动 Docker Desktop 的 Linux 容器引擎。
2. 使用仓库外的独立实验目录。指定的磁盘需容纳构建缓存、PostgreSQL 临时库、MinIO、ZIP 导出及按组清理的副本。原始样本、临时副本和正式统计使用不同目录。不要把开发密钥、已登录的浏览器目录或现有服务的数据卷复制进来。
3. 安装链、质检、统计与浏览器依赖。以下路径为示例。激活环境或使用显式解释器均可。

```powershell
$work = 'D:/mvm-study'
$target = Join-Path $work 'cargo-target'
$python = (Resolve-Path .venv/Scripts/python.exe).Path
$env:TEMP = $env:TMP = (New-Item -ItemType Directory -Force -Path $work).FullName
$env:CARGO_TARGET_DIR = $target
$env:DOTNET_CLI_TELEMETRY_OPTOUT = '1'
$env:NEXT_TELEMETRY_DISABLED = '1'
& $python -X utf8 -m pip install -r tests/MedProvenance.Integration.Tests/requirements-chain.txt
& $python -X utf8 -m pip install -e services/imaging-worker
& $python -X utf8 -m pip install -r experiments/stage3/requirements.txt ruff==0.17.8 mypy==2.5.0
pwsh -NoProfile -File infra/scripts/stage0-check.ps1 -Strict -Full -NativePostgres
Push-Location apps/web
try {
    npx playwright install chromium
    npm run build
} finally { Pop-Location }
```

Stage 0 会刷新依赖。若已有服务占用默认端口，使用[根目录说明](../README.md#81-开工前基线与实施顺序)中的宿主端口覆盖。后续联调用随机回环端口，隔离实例和用户正在运行的同名服务互不复用。

## 2. 服务依赖与日常检查

临时环境由[联调入口](../tests/MedProvenance.Integration.Tests/live_stack.py)管理，使用随机项目名、口令和专用数据卷。应用使用受限数据库与存储账号。测试身份提供方只用于本地 PKCE 流程。生产部署需单独配置真实身份、信任根、机构签名和访问授权。[服务说明](../tests/MedProvenance.Integration.Tests/README.md)列出了各业务流程的独立命令。

```powershell
docker compose -f infra/docker/docker-compose.dev.yml build minio
docker pull postgres:16.6-alpine
docker pull temporalio/auto-setup:1.25.2
docker pull hyperledger/besu:24.12.2
docker pull orthancteam/orthanc:24.12.0
docker pull ohif/app:v3.12.0@sha256:4ab1c7275788c941c9a5ee78d5d1bdccf053e67517cd511d83fe9b79b06c8a95
pwsh -NoProfile -File infra/scripts/stage3-check.ps1 -OutputDirectory $work -TargetDir $target
```

最后一条命令构建 Release 版主程序、实验项目和 Rust 动态库，运行 Rust、.NET、SDK 与实验测试、代码检查及 Compose 校验。相同源码已经构建时可使用 `-NoBuild`。常规检查不启动长时间的正式测量。脚本用 `finally` 恢复之前的环境变量。

## 3. 四验证者、门户与监控

[四验证者启动器](../experiments/stage3/qbft.py)读入[研究链配置](../infra/docker/besu/research-qbft-config.json)，使用项目固定的 [Besu 24.12.2](https://github.com/besu-eth/besu/releases/tag/24.12.2)。每轮初始化独立创世配置、签名材料和合约，核对区块哈希、四个验证者、本轮部署地址和事件。验证者 RPC 仅映射到宿主回环地址，指标端口保留在该轮容器网络。不要把临时密钥用于其他网络。

[监控复演](../experiments/stage3/monitor.py)从[研究配置](../infra/docker/docker-compose.research.yml)选择三个监控服务，使用临时端口和本轮私有网络。它使用已经准备好的镜像，不会在运行过程中改动其他镜像标签。直接拉取时执行下面三条命令。

```powershell
docker pull python:3.12-alpine
docker pull prom/prometheus:v3.2.0
docker pull grafana/grafana:11.5.2
```

本轮 Docker Hub 直连出现 TLS 问题。复演使用 [Google 的 Docker Hub 缓存](https://cloud.google.com/artifact-registry/docs/pull-cached-dockerhub-images)中的对应版本。选择这一路径时运行以下三条拉取命令，并在复演时加 `-Mirror`。该开关只影响监控容器。正式统计记录保留实际镜像标识。

```powershell
docker pull mirror.gcr.io/library/python:3.12-alpine
docker pull mirror.gcr.io/prom/prometheus:v3.2.0
docker pull mirror.gcr.io/grafana/grafana:11.5.2
pwsh -NoProfile -File infra/scripts/stage3-check.ps1 -OutputDirectory $work -TargetDir $target -NoBuild -Defense -Mirror
```

直接使用 Docker Hub 时省略 `-Mirror`。按下列顺序核对。

| 步骤 | 观察内容 | 失败判据 |
|---|---|---|
| 桌面与深度质检 | 1,001 份合成文件的批次边界，RGB 烧录文字隔离与 NIfTI 语义对照 | 误把半成品当输入、重复字节产生重复物理文件、隔离文件可进入发布 |
| [大工作区审阅](../tests/MedProvenance.Integration.Tests/run_review.py) | 107 条净变更分三页，整组选择与单页选择分开，默认折叠不预取全部明细 | 切换筛选误用旧游标、作用于其他组、候选样本与冻结修订不符 |
| [多平面与三维重建](../tests/MedProvenance.Integration.Tests/run_volume.py) | 同一合成病例、两条序列。24 张有序 CT 切片逐份核对，审核员在 OHIF 切换三平面与三维四窗 | 混入另一序列、空画布、质检轮询重置布局或撤权后仍能取件 |
| 业务和证据 | 十步验收、RPC 超时、Worker 重启、祖先证据缺失、桌面导出 | 产生重复锚点，错误版本仍可通过，证据缺失被解释为内容损坏 |
| [发布与历史独立检查](../experiments/stage3/evidence_controls.py) | 缺当前变更集时保持未签发，远祖变更集缺失时阻止登记。分别将合约代码与锚点的 RPC 结果置空，检查 503 与恢复后同键重试。独立检查 ZIP | 等待期间写入实验占位行、未取得的清单出现实测值、空响应导致 500 或下载内容无法从根连到目标 |
| 断开全部临时服务 | FULL 正常通过，影像改动后 FILE_MISMATCH，单独历史仍可重放，移除祖先清单为 INCOMPLETE | 离线核验依赖在线数据库、派生索引或网络 |
| SDK | 固定实验子集、授权缓存、撤权和错误根 | 分支推进导致成员漂移，撤权后缓存仍可读 |
| 门户 | Chromium 六个视图、四种角色、键盘、主题、三档字号、窄屏、OHIF 双版与 NiiVue | 切换版本后展示旧像素，跨角色继续持有取件能力 |
| 监控 | 四个验证节点和一个业务采集目标均可抓取。调用、耗时、分位、失败、节点和拒绝记录六个面板均有样本 | 非法指标被接受、发布缺少分项观测、节点数不符、故意发出的错误请求未引起失败计数 |

门户的界面依据为[前端原型](../design-prototypes/web-portal/README.md)。页面由 `apps/web` 的生产构建提供。验收截图来自合成数据。门户演示用独立开发链，发布故障实验与监控复演使用四验证者链，两者不共享交易或凭据。

## 4. 指标的范围

[埋点](../src/MedProvenance.Diagnostics/PlatformTrace.cs)对 API、Worker、Signer 和缓存进程中的限定操作计时。设置相同的 `MVM_OTEL_DIRECTORY` 指向独立目录，进程分别追加事件。[只读聚合器](../experiments/stage3/metrics.py)按允许的服务与操作生成计数、耗时直方图和拒绝数。文件、对象、请求、凭据及病例身份不作为指标标签。自定义研究环境须自行限制目录的访问权限和保留周期。

监控复演通过 Grafana 数据源执行 [Prometheus 即时查询](https://prometheus.io/docs/prometheus/latest/querying/api/)，并在独立浏览器会话检查节点状态。展示用的滚动 p95 依赖直方图区间与采集频率，论文中的 p95 从原始计时按最近秩求得。一次发布嵌套了多个操作，不能直接把所有分项的耗时求和当作用户等待时间。

## 5. 正式测量

本轮所有正式组顺序运行。读取本地来源前，先核对[数据集清单与边界](../datasets/README.md)。不具备所需来源时仍可完整复演合成数据和公开记录，真实采集不能用模拟数据顶替。以下命令把源文件留在原目录，运行材料写入 `$work`。真实影像只在本机回环环境处理，不对其发起上链申请。

### 5.1 准备原生服务

本轮并发实验使用独立的 PostgreSQL 16.6 原生实例和受限应用角色。两组稀疏读取另使用本机原生 MinIO、mc 和 Temporal，以便将不同文件及成员规模的指标放在同一服务配置下比较。准备 Go 工具链和 MinGW GCC。构建脚本从项目 Dockerfile 和脚本中的提交号读取版本，核对模块来源后生成可执行文件。工具目录应单独创建，已有文件不会被覆盖。

```powershell
$tools = Join-Path $work 'tools'
pwsh -NoProfile -File infra/scripts/prepare-native-study.ps1 -Directory $tools -Workers 2
$env:MVM_HASH_LIBRARY = (Resolve-Path (Join-Path $target 'release/mvm_hash_engine.dll')).Path
$env:MVM_HASH_ENGINE = 'managed'
$flags = @('-I','-B','-X','utf8')
```

原生适配器启动 [Temporal CLI](https://docs.temporal.io/cli/setup-cli) 的[本地开发服务](https://docs.temporal.io/cli/server)。本轮使用的 CLI 构建对应服务版本 1.33.0 和 SQLite，Docker 验收使用 `temporalio/auto-setup:1.25.2` 和 PostgreSQL。分开解释两种工作流配置，不将耗时混合拟合。应用使用的业务数据库均为 PostgreSQL。

无法运行容器时，原生故障试跑还可配合 Java 21 和 `prepare_besu.py --tools $tools`。该入口只提取已校验 OCI 层里的 JAR。向 `e4.py`、`e4b.py` 或 `defense.py` 同时传入 `--tools $tools --besu $tools/besu-24.12.2 --java-home $env:JAVA_HOME`。该模式不提供容器版 OHIF、Orthanc 和 Grafana。

### 5.2 试跑与记录

从相同提交构建全部组件。为避免多个实验争抢磁盘，上一条命令成功退出后再执行下一条。记录文件按计划摘要、选集和已完成组续跑。如果要更换方案或服务配置，请新建测量目录，勿覆盖旧结果。

系统盘空间紧张时，在容量足够的盘上独立检出源码，并将虚拟环境、编译缓存、临时目录和实验目录都放到该盘。把下面的 `./datasets` 换成原始样本所在的绝对路径。脚本会在建立实验目录前检查输入和输出，拒绝将两者嵌套。E3 为隔离每次读盘而创建的临时副本只写入本轮实验目录，原始样本留在原位置。

```powershell
function Invoke-MedProvenanceStudyRun {
    param([string] $Name, [string[]] $Options = @(), [string] $Directory = $work)
    & $python @flags "experiments/stage3/$Name.py" --output $Directory @Options
    if ($LASTEXITCODE) { throw "$Name 未通过，请保留本轮日志和结果。" }
}
$source = (Resolve-Path -LiteralPath './datasets').Path
$sourceArgs = @('--datasets', $source)
$compose = Join-Path $work 'compose-trial'
foreach ($name in 'versions','e1d','competition','widths') {
    Invoke-MedProvenanceStudyRun $name @('--pilot')
}
Invoke-MedProvenanceStudyRun e3 (@('--pilot') + $sourceArgs)
Invoke-MedProvenanceStudyRun e1e @('--pilot','--tools',$tools)
Invoke-MedProvenanceStudyRun real_read (@('--pilot','--tools',$tools) + $sourceArgs)
foreach ($name in 'e4','e4b','online') {
    Invoke-MedProvenanceStudyRun $name @('--pilot') $compose
}
```

单独跑合成试验可按需要省略 `e3`、`real_read` 和下一段对应命令。使用 Docker 而非原生服务进行独立复现时，应保持试跑与正式组一致，并在 `e1e` 和 `real_read` 中同时省略 `--tools`。使用纯 Docker 复演业务服务时仍需 Windows 的 PostgreSQL 平台包来做 E1b。

```powershell
Invoke-MedProvenanceStudyRun e3 $sourceArgs
Invoke-MedProvenanceStudyRun real_read (@('--group','sensitivity') + $sourceArgs)
Invoke-MedProvenanceStudyRun versions @('--group','1000')
Invoke-MedProvenanceStudyRun e1e @('--tools',$tools)
Invoke-MedProvenanceStudyRun real_read (@('--tools',$tools) + $sourceArgs)
Invoke-MedProvenanceStudyRun id_order
Invoke-MedProvenanceStudyRun e2 @() $compose
Invoke-MedProvenanceStudyRun versions @('--group','10000')
Invoke-MedProvenanceStudyRun versions @('--group','100000')
Invoke-MedProvenanceStudyRun e1d
Invoke-MedProvenanceStudyRun e4 @() $compose
Invoke-MedProvenanceStudyRun e4b @() $compose
Invoke-MedProvenanceStudyRun competition
Invoke-MedProvenanceStudyRun widths
Invoke-MedProvenanceStudyRun checksum_cpu $sourceArgs
Invoke-MedProvenanceStudyRun online @() $compose
```

[完整计划](../experiments/stage3/plan.json)、[病例抽检参数](../experiments/stage3/e4b-plan.json)和[补充读取参数](../experiments/stage3/real-read-plan.json)在各自采数前固定比较条件。此处 Python SDK 保留默认 hashlib 校验，联调 Worker 和缓存显式选择原生引擎。独立[合批计时](../experiments/stage3/checksum-plan.json)只量化 Python 客户端的内存复查开销。

[在线历史补测](../experiments/stage3/online.py)也可按 `--group 1000`、`--group 10000`、`--group 100000` 分批运行。每条历史开始前核对输出盘可用空间。十万成员、深度 100 的边界组要求超过 40 GiB，十万成员且只推进到深度 10 的常规组要求超过 20 GiB，其余组要求超过 12 GiB。另行检查 Docker 数据卷的可用容量。恢复深历史时仍按整条前缀计算。每条历史使用独立的四节点环境。深度点从同一前缀推进，检查点在下载和核对 ZIP 完成后落盘。中途失败时保留失败记录，使用同一指令恢复，已记入的点不重复入表。

若仅想检查准备工作，可在第 2 节的命令上加 `-Pilot`。此开关默认选择容器版业务环境和合成样本。再加 `-LocalSamples -Datasets $source` 才会读取指定位置的真实子集。额外试跑需使用独立目录，不可与其他配置混用。合批复查会比对该目录中真实取件的整组选集摘要。

### 5.3 复算已发表的结果

从 Git 中已经审核的统计记录复算时，不要求访问影像、网络、数据库和私钥。图表使用本机中文字体，支持微软雅黑、思源黑体和 Noto Sans CJK SC。

```powershell
& $python @flags experiments/stage3/records.py
& $python @flags experiments/stage3/tables.py
& $python @flags experiments/stage3/figures.py
```

验证全新采集时，先完成第 3 节的 `-Defense`、第 5.2 节的正式测量和第 6 节的门户复演。对同一个工作目录执行 `& $python @flags experiments/stage3/records.py --source $work`。脚本检查组合与重复次数、摘要一致性、提交行数、预期失败、证据缺失、监控面板和门户审阅。门户记录独立保存，按整组选集摘要与 MR 取件记录核对，不计入 E1e 延迟。只有准备单独归档时才传 `--copy-checked`，与已有归档内容不同时会拒绝覆盖。人工复核后才能纳入版本控制。完整日志、原始来源清单、医学文件、临时库、构建缓存和测试网络生成物始终留在仓库外。

## 6. 只读来源的大规模审阅复演

[浏览器检查](../experiments/stage3/large_review.mjs)仅在本机打开门户。它禁止下载和外部页面请求，不生成真实影像截图、DOM 快照或追踪文件。[驱动程序](../experiments/stage3/large_review.py)先核对原测量的整组选集摘要，再通过隔离 API 登记对象。临时库和对象存储位于实验目录，结束时随本轮服务释放。源数据始终留在原位置。复演不发起发布。

在已完成真实取件的条件下，指定 `$source` 为原始 datasets 绝对路径，`$work` 为先前的实验目录，`$tools` 为原生工具目录。确认 `apps/web` 的生产构建、Rust 库和全部服务项目均准备就绪。

```powershell
$demo = Join-Path $work 'standalone'
$argsReview = @('--datasets',$source,'--tools',$tools,'--measurements',$work)
Invoke-MedProvenanceStudyRun large_review ($argsReview + @('--pilot')) $demo
Invoke-MedProvenanceStudyRun large_review $argsReview $demo
Invoke-MedProvenanceStudyRun review_plan @() $demo
```

试跑使用 1K 真实 MR，正式复演使用同样的 100K MR。折叠时必须不取变更页或整个暂存索引。展开与翻页只请求各自的 50 条审阅数据。页面汇总必须与候选快照一致，不能把尚未完成深度检查的影像计为自动通过。

最后一条命令是独立的[质检查询诊断](../experiments/stage3/review_plan.py)。它在另外的临时 PostgreSQL 中生成新数据，在受限角色的只读事务中执行查询，比较 3,000 个合成文件的结果和执行计划，并检查十万级的当前查询。只保留计数、用时和审计索引使用标记，未使用真实影像或本轮门户的数据库。单次诊断不参与正式拟合。

单病例检查按固定输入顺序选择首个含 513 至 1,024 个成员的完整病例，以固定下层树高。将两份同病例影像交给两组划分，要求返回 409 SUBJECT_SPLIT_LEAKAGE。随后只读取所选病例，核对全部成员的实际字节、独立 SHA-256 和部分证明。这里使用本地快照作为信任依据。四验证者链的独立事件与错误证明核对另用合成数据执行，避免用未完成质控的原始影像作发布演示。
