# 使用独立环境验证业务 API

在仓库根目录按[环境准备](../../README.md#81-开工前基线与实施顺序)安装依赖并启动 Docker Desktop。首次运行准备 MinIO 镜像，再构建 API 和执行验收。

```powershell
docker compose -f infra/docker/docker-compose.dev.yml build minio
dotnet build src/MedProvenance.Api -c Release
.venv/Scripts/python.exe -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_a1.py
```

## 统一检查入口

在仓库根目录使用项目 Python 3.12 运行 [check.py](../../infra/scripts/check.py)。它与 [GitHub Actions](../../.github/workflows/ci.yml) 共用[场景清单](../../infra/scripts/check_plan.py)。在前述开发环境基础上按[研究环境手册](../../docs/11-research-deployment-and-reproduction.md)准备合成检查的 Python 包、Rust、.NET 10、Node 24、Playwright Chromium、Docker、Foundry、Solc 0.8.28 和本地镜像。首次准备 Web 依赖后再运行。Windows 原生 PostgreSQL 的临时目录须为纯英文路径，使用本机独立开发盘。不要同时运行会替换同一构建产物的命令。

```powershell
$python = (Resolve-Path .venv/Scripts/python.exe).Path
& ./infra/scripts/use-web-node.ps1
& $python -I -B -X utf8 infra/scripts/check.py --profile pr --base origin/main --list
& $python -I -B -X utf8 infra/scripts/check.py --profile quick
& $python -I -B -X utf8 infra/scripts/check.py --profile pr --base origin/main
& $python -I -B -X utf8 infra/scripts/check.py --profile full
```

| 选择 | 范围 |
|---|---|
| `quick` | 受影响的协议与单元测试、原生库、.NET、Web、合约，免启动容器 |
| `pr` | 基线加以下五项强制回归，并按照改动追加专项。只有列入清单的纯说明文字可以减免服务检查。差异不可用时扩大范围 |
| `main` | 合入提交额外保证双端联合场景与十步验收 |
| `nightly` | 每日合成联调，包括回执恢复、角色边界、SDK 和原生与托管缓存 |
| `full` | 每周及手动运行。包含每日范围、十万条目双引擎对照、四验证者十步复演和离线检查 |
| `release` | 在干净检出核对同一提交的额外验收文件后运行完整测试。不会上传安装包或修改版本标签 |

### 五个缺陷的最小复跑

```powershell
& $python -I -B -X utf8 infra/scripts/check.py --case nonce_recovery --case payload --case units --case series --case retained
```

| 场景 | 必须观察到的结果 |
|---|---|
| [nonce_recovery](./run_nonce_recovery.py) | 新建零费链。默认拒绝，未决签名、未关闭栅栏及代数冲突均拒绝。合法放弃后仅一次测试处置，重启恢复，三版事件数为 1、0、1 |
| [payload](./run_nifti.py) | 截断四维压缩影像不能发布或登记，正常对照能完成。复检前旧通过无效，合格重检后允许新登记 |
| [units](./run_nifti.py) | Worker 与查看器各自验证空间单位。浏览器切换到米制、未知或漂移的掩码后移除旧图层 |
| [series](./run_volume.py) | 修订后分别从同序列两张切片进入，旧版本及目录缺失场景都得到正确的实例与文件摘要。另用 `--case volume` 跑 24 层 OHIF |
| [retained](./run_retained.py) | 53 条仅暂存修订可分页，旧游标与跨用户操作拒绝。窄屏逐项取消后只提交预期对象，无净变更时也能取消最后一项 |

用 `--group` 限定一个已选分组，`--case` 支持多次指定。只列举不计通过。默认创建独立的临时输出目录，也可通过 `--output` 指向新的专用目录。不要选择数据源或已有报告目录。调度器按组输出 `reports/*.json`，将 TRX、JUnit 和合成截图放在 `details/`。只将前者发送到 CI 汇总检查。失败、超时、未执行、缺少结果、测试数为零或版本不符都会返回非零退出码。复跑使用新目录，并保留首次失败供排查。

候选交付使用 `--profile release --evidence` 并给出仓库外 JSON 索引文件。顶层 `sha` 为完整提交，`reviewer` 记录复核人。`cases` 对象包括 `windows-ui`、`windows-package`、`offline`、`scale`、`four-validators` 五项，各项含 `status`、`file`、`sha256`。仅接受 `PASS` 且非空的同目录或子目录文件，逐个核对原文摘要。索引只保证文件和提交相符，人工复核仍须实际操作。实样检查、正式测量及 [Stage 4 独立镜像归档](../../docs/13-research-pipeline-replay.md)另行执行。

## Stage 5 工程回归

按[工程验收记录](../../docs/reviews/stage5/README.md)选择受影响的检查。[节点异常](run_rpc_recovery.py)使用本次测试网络，[差异定位](run_report.py)只修改 Worker 的合成读回副本，[批量提交](run_submission.py)在独立 WORK 分支比较同批请求。可对 `run_web.py` 传入 `--layout-only`，只验证导航、核验和窄屏。正式数据不用于截图。

## Stage 4 固定输入影像裁剪

按[合成裁剪与独立复演](../../docs/13-research-pipeline-replay.md)准备经过校验的 Linux wheel、干净检出及仓库外的归档目录。[run_research.py](./run_research.py)使用隔离服务检查固定子集、重复投递、落盘后丢失回执、单一产物、错误参数及撤权。回收临时栈后，用[独立命令](../../experiments/stage4/replay.py)核对回执并重跑。

## Stage 3 大工作区与证据复演

按[研究环境部署与复演](../../docs/11-research-deployment-and-reproduction.md)完成依赖准备和 Release 构建。运行 [run_review.py](./run_review.py) 可以在专用的临时数据库中创建 107 条合成变更，对照旧客户端和新门户的返回值。只有指定 `--output` 才需要先构建门户并安装 Chromium，此时会同时执行[浏览器验收](../../apps/web/tests/staging.mjs)。

```powershell
.venv/Scripts/python.exe -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_review.py --output "$env:TEMP/mvm-staging-review"
```

默认折叠时不请求工作区明细或整个暂存索引。样本列表只投影候选快照中的对象身份、病例和路径。逐项选择横跨多页，切换条件后清空选择。跨页整组写入只发出一次带工作区锁版本的请求。旧客户端以同一幂等键重取完整索引时不得再次推进修订。

## Stage 2 原生校验与缓存

完成前面的依赖安装，准备 Rust 工具链。在项目根目录执行下列命令。可以传入 `-TargetDir` 指定外部构建目录，脚本只在当前进程临时选择动态库，结束时恢复原有设置。

```powershell
pwsh -NoProfile -File infra/scripts/stage2-check.ps1
```

- Rust 在 Release 配置运行测试、格式和 Clippy。C#、Python 和 Rust 分别核验 archive-v1、archive-v3、archive-v4、l0-v1、长路径与错误输入。单跑 Stage 0 不要求原生库，未提供动态库时会显式跳过相关集成项。
- [十万条目程序](../scale/proof_sizes.cs)只用合成元数据。在同样条件下切换引擎，对照独立全量重建。分开记录兄弟哈希、完整证明、病例原文和读取的文件字节。
- [C2 联调](./run_c2.py)在同一版本链切换引擎，使用故障 Worker 的读回副本确认损坏会被检出，观察存储接口确认未变分片没有发出写入请求。独立查询本轮部署地址和区块回执，在固定根上复核证明。
- [C3 联调](./run_c3.py)分别使用原生与托管引擎测试本机、实验室只读服务和 MinIO。会主动停启本轮的 MinIO 与 API，预期出现缓存告警和依赖失败记录。端点和凭据配置见[缓存说明](../../src/MedProvenance.CacheDaemon/README.md)。

## Stage 1B 双端联合回归

先完成 1A 的环境准备，再从仓库根目录安装影像 Worker 依赖和锁定的浏览器版本。测试复用开发工具，使用临时服务和模拟身份。浏览器可选输出目录只接收合成影像截图，请勿提交浏览器配置、登录缓存和短链。

```powershell
.venv/Scripts/python.exe -X utf8 -m pip install -e services/imaging-worker
npm --prefix apps/web ci --ignore-scripts --no-audit
Push-Location apps/web
try { npx playwright install chromium } finally { Pop-Location }
pwsh -NoProfile -File infra/scripts/stage1b-check.ps1 -LocalSamples -Screenshots "$env:TEMP/mvm-portal-review"
```

缺少 LIDC-IDRI 主子集时省略 `-LocalSamples`。此选项将同一个本地 CT 登记为两个临时测试病例，检查跨划分拒绝，不执行训练，不上传源清单。未启用时仍覆盖合成病例。准备好生产构建后，可单独使用 `.venv/Scripts/python.exe -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_web.py --chain`。

| 用例 | 主要断言 |
|---|---|
| [运行时路由](./run_routes.py) | 路线图与 OpenAPI 操作集合相同，ASP.NET Core 实际注册的路径、方法与授权元数据符合要求 |
| [协作](./run_b1.py) | 成员变更、即时撤权、平台角色与数据范围、审计、关闭工作区 |
| [导出及索引](./run_b2.py)和[放弃发布](./run_abandon.py) | 子集与报告授权、五类索引、丢失父索引重建、签名栅栏和未签名请求的安全放弃 |
| [回执与补账](./run_reconcile.py) | 链上出块后使本地确认事务回滚，重启 Worker 后核对同一哈希与事件。不一致回执使用代理副本模拟，真实链保持原状 |
| [质检](./run_qc.py)和[影像代理](./run_viewer.py) | 深度质检隔离、仿射漂移、同 UID 双版本、Orthanc 投影及依赖恢复 |
| [语义审阅](./run_b4.py) | 纯 C# 两级证明由 Python 复核，游标固定快照，检测划分重叠，剔除隔离成员 |
| [实验登记](./run_b5.py) | 202 不占位、同键同载荷重试、原子冻结本次完整重放、运行终态与产物权限 |
| [病例撤回](./run_b6.py) | 真实测试链发布、空子集与未引用病例排除、影响关系、拒绝过期头、清理提交与旧锚点保留 |
| [联合门户](./run_web.py) | 桌面与 Chromium 读取相同的版本与摘要。浏览器操作正式 Next.js，覆盖六视图、四身份、缩放、配准、三档字号、主题、窄屏、服务错误、撤权和退出 |

[启动双端演示](../../apps/web/README.md)可选 `--web --desktop --chain`。Web 端的改动直接写到本轮独立 API。不要同时执行其他会重新生成程序集、替换 node_modules 或覆盖 .next 的命令。

[测试环境](./live_stack.py)创建独有的 Compose 项目和空卷，使用随机本地端口与测试凭据。建库账号应用 [42 表基线](../../docs/contracts/greenfield-baseline.sql)，写入四个开发身份。Kestrel 使用受限运行角色和 MinIO 应用凭据。身份映射由本地用户表决定，JWT 中的角色不参与授权。每次运行在结束时清理自己的进程和临时卷，保留用户已有环境。

[首轮验收](./run_a1.py)覆盖授权码与 PKCE、令牌拒绝、本地账号停用、数据集创建与隔离、并发重试、审计写入失败时的回滚、分页、重启与真实依赖中断。脚本会触发一次预期的 PostgreSQL `P0001` 错误和两次就绪告警。以最后一行 `A1 PASS` 及进程退出码 0 判断是否通过。

手动运行 API 时使用 ASP.NET Core 的分层配置环境变量。请从进程外注入密钥，勿将真实配置写入仓库。

| 设置 | 用途 |
|---|---|
| `Database__ConnectionString` | Npgsql 连接串，登录账号须继承 `mvm_runtime`，且无建表或清空业务表权限 |
| `Storage__Endpoint`、`Storage__DatasetsBucket`、`Storage__StagingBucket` | S3 兼容地址、已开启版本控制的正式桶、独立暂存桶 |
| `Storage__AccessKey`、`Storage__SecretKey` | 受限应用账号，正式桶额外需要只读 `s3:GetBucketVersioning`。已有开发栈可重跑 `minio-init` 更新策略 |
| `Oidc__Issuer`、`Oidc__ClientId`、`Oidc__Audience` | 签发方、公共客户端和受众。仅在 Development 或 Test 环境允许回环 HTTP 认证。用户表须预先绑定签发方与主体 |

`/healthz` 检查进程，`/readyz` 检查数据库权限与表、正式桶版本控制、暂存桶访问。认证配置在 `GET /api/v1/auth/configuration` 公开。其余业务操作要求访问令牌。创建数据集需提供 `Idempotency-Key`。客户端遇到超时应保留原请求和键。

## 协议和影像

在同一工作区运行以下检查。A2 将 10 个冻结 ObjectState 经过 PostgreSQL 的 JSONB 读回，交给 C# 比较规范字节和摘要。A3 默认使用合成 DICOM 与 NIfTI。

```powershell
.venv/Scripts/python.exe -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_a2.py
.venv/Scripts/python.exe -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_a3.py
```

有本地授权子集时可以追加以下验收。`--large` 临时生成 512 MiB 数据流，需要额外的临时文件和 Docker 卷空间。`--lidc` 将两份本地清单中的 77 个相同文件分别上传到两个独立数据集，预期产生 154 个授权绑定和 77 个物理对象。6 份 QIICR SR 缺失去标识声明，仅对本次测试显式列入摘要清单的 SR 放行。不得将此测试配置沿用到其他环境。

```powershell
.venv/Scripts/python.exe -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_a3.py --lidc --large
.venv/Scripts/python.exe -I -B -X utf8 tests/imaging/run_samples.py
.venv/Scripts/python.exe -I -B -X utf8 tests/imaging/run_masks.py
```

跨语言检查从[本地子集](../../datasets/README.md)选择 DICOM 和 NIfTI，用 Python 计算独立语义摘要并与共享的 C# 影像库对照，检查二维像素输出、多帧与强度缩放。同步头检查仅覆盖规定字段，`READY` 表示内容已登记，不能作为像素质检通过的依据。

最后一条命令按[本地分割检查](../imaging/run_masks.py)逐份选择一个来源候选。可用 `--datasets` 指定独立的只读来源。没有直接来源或存在重复来源时检查拒绝行为。若允许叠加，则用 pydicom 独立解码该帧，并与 C# 的显示掩码逐像素核对。只输出各集合的数量。

### 本地标注叠加

桌面选择「确认标注目标」只绑定目标集合。选择顺序不决定 SEG 帧次序。[DICOM 分割功能组](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_A.51.5.html)允许同一参考坐标系中的分割具有不同采样网格。[本地快检](../../src/MedProvenance.Imaging/AlignedMask.cs)只处理无需重采样的情况。

- 多个分割段对应同一来源时，在桌面工作台明确选择段号。需要核对反向或转置网格时，勾选「核对网格后重排」。只有物理坐标匹配且索引一一对应才能继续。切换绑定或关闭叠加后清除设置。[逐帧参考检查](../imaging/run_grid.py)另外支持 `--all-frames`。
- 二值 SEG 先按[来源引用和功能组](https://dicom.nema.org/medical/dicom/current/output/chtml/part03/sect_C.7.6.16.2.html)定位唯一帧，再比对参考坐标系、行列、位置、方向与像素间距。目标为多帧时还需明确的来源帧号。按[原生像素数据规则](https://dicom.nema.org/medical/dicom/current/output/chtml/part05/chapter_8.html)读取跨字节边界的连续 1 位帧。
- NIfTI 仅在三维尺寸、已知空间单位、有效空间编码和所选网格变换一致时叠加整数掩码。优先使用 sform，缺少时使用 qform。空间单位按 [NIfTI-1](https://github.com/NIFTI-Imaging/nifti_clib/blob/master/niftilib/nifti1.h) 和 [NIfTI-2](https://github.com/NIFTI-Imaging/nifti_clib/blob/master/nifti2/nifti2.h) 头字段读取，只影响本地预览，不加入协议语义摘要。
- 无法唯一对应时保留原图并提示复核。合成测试覆盖帧乱序、重复来源、坐标偏移、无单位和不一致的网格，见[标注预览测试](../MedProvenance.E2E.Tests/MaskPreviewTests.cs)。本地显示不能替代深度质检或人工审阅。

## 桌面、工作区与异步提交

```powershell
dotnet build MedProvenance.sln -c Release
docker compose -f infra/docker/docker-compose.dev.yml pull temporal
.venv/Scripts/python.exe -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_desktop.py
.venv/Scripts/python.exe -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_a4.py
.venv/Scripts/python.exe -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_a5.py
.venv/Scripts/python.exe -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_a6.py
```

桌面验收通过真实客户端登记 1,001 个同内容文件，在无窗口模式验证部分提交、比较、恢复和布局。A4 验证批量回滚、游标、暂存后继续编辑、撤销、隔离和重启。A5 测试请求先落库、API 重启后继续提交、跨语言摘要、Ref 竞争与历史分页。A6 核对 main 和 WORK 并行推进、过期拒绝、恢复和归档。桌面、A5 和 A6 验收会启动隔离的 Temporal 及 C# Worker，无需链节点即可提交。

手动启动 Worker 时使用与 API 相同的数据库和存储设置，另以 `Temporal__TargetHost` 指定 Temporal 地址。Compose 主机端口由 `MVM_TEMPORAL_HOST_PORT` 控制，默认 7233。PostgreSQL 在首次建库时创建独立的 Temporal 数据库，运行账号无建库权限。

## 单节点发布与签名

先完成前述 Release 构建和 Docker 镜像准备。测试使用临时合约、钱包、数据库与证书，不接入外部链。需要本机已有锁定的 Foundry 依赖和 Solc 0.8.28。

```powershell
.venv/Scripts/python.exe -X utf8 -m pip install -r tests/MedProvenance.Integration.Tests/requirements-chain.txt
docker pull hyperledger/besu:24.12.2
.venv/Scripts/python.exe -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_a7.py
```

[部署驱动](./test_chain.py)创建单验证者 QBFT 网络并部署合约，从真实区块和合约代码生成信任根。发布测试核对未配置时拒绝受理、无客户端证书时拒绝连接、链上机构地址与链下操作者、同键重试、唯一事件、签名器及 Worker 重启。仅适用于本地零手续费科研链。日志中的预期故障应与最终断言一起核对。

手动联调时通过 `Chain__RpcUrl`、`Chain__TrustRootPath`、`Chain__TrustRootSha256`、`Chain__ProfilePath`、`Chain__KeyId` 固定同一部署。信任根摘要须带外获取。仅发布 Worker 获得签名器客户端证书、口令与服务端证书指纹。仅 Signer 进程获得加密钱包、解锁口令、日志加密密钥和只读发布查询账号。测试环境的分进程设置见部署驱动与[签名服务契约](../../docs/contracts/signing-service-contract.md)。

## 证据、离线核验与故障恢复

```powershell
.venv/Scripts/python.exe -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_a8.py
.venv/Scripts/python.exe -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_acceptance.py
```

[十步验收](./run_acceptance.py)直接调用仓库[端到端驱动](../../docs/contracts/validation/e2e_acceptance.py)。专用 [FaultWorker](../MedProvenance.FaultWorker/Program.cs) 仅在 Test 环境对指定摘要的读取副本注入单字节差异或模拟缺失。RPC 测试代理仅代理本轮 Worker 的本机请求，等待真实超时并核对持久任务状态后才重启 Worker。原始影像、正式 Worker 和共享服务不受修改。

桌面端在连接时先核对固定的部署信任根、承诺和回执，导出 `evidence.zip` 及独立的 `anchor.json`。单独保管锚定文件的 SHA-256 和信任根摘要。离线模式按所选范围验证历史证据和本地影像，不能证明断网后的最新链状态或后续撤回情况。

手动运行桌面端时通过 `MVM_API_URL` 连接 API，开发模式的回环身份服务默认使用数据管理员。机构账号需通过外部受信流程取得短期访问令牌并经 `MVM_DESKTOP_ACCESS_TOKEN` 注入桌面进程。在线导出还需要 `MVM_TRUST_ROOT_PATH`、`MVM_TRUST_ROOT_SHA256`、`MVM_BESU_RPC_URL`、`MVM_SIGNER_KEY_ID` 和 `MVM_CONTRACT_PROFILE_PATH`，桌面端不持有签名私钥。

## 一次运行 Stage 1A

依赖准备好后，可从根目录运行[完整业务检查](../../infra/scripts/stage1a-check.ps1)。没有真实子集时省略 `-LocalSamples`，磁盘或内存紧张时省略 `-LargeUpload`。省略项不计入已测范围。

```powershell
pwsh -NoProfile -File infra/scripts/stage1a-check.ps1 -LocalSamples -LargeUpload
```
