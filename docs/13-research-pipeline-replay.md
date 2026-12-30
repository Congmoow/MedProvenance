# 从固定实验输入复演一次三维影像裁剪

Stage 4 验证一个具体问题。在原服务已关闭、原输出不可用的情况下，研究者能否从已保存的材料重做同一裁剪，并判断结果是否一致？

本例使用 **一份合成 NIfTI**。输入版本包含两个对象，实验只登记其中一个。应用从服务端重新取回通过验证的输入，SimpleITK 按固定种子裁剪。验收程序将结果写入独立的 `WORK/roi`，保留输入对象的病例归属。第二次执行只用合成归档和外部固定的回执摘要，逐一比较字节、体素、空间位置和对象状态。研究演示使用 `LOCAL_SNAPSHOT`，没有链上发布，也不提供临床结论。

## 1. 版本和执行如何关联

| 顺序 | 记录 | 复核依据 |
|---|---|---|
| 1 | 数据管理员导入两个对象，提交输入版本 | 等待两份深度质检完成。用独立参考实现重算 Changeset、Manifest v4 和 Merkle v2 |
| 2 | 研究者登记实验输入 | 核对 `EVIDENCE_REPLAY`、版本摘要、病例、单对象子集、参数摘要及代码提交。每个对照使用单独的实验 |
| 3 | API 持久化 `PENDING` 运行并记录开始时间 | 所有者、输入、代码仓库、Git 提交、镜像标识、环境和参数固定。调度器只接收有权操作的 `RUNNING` 记录 |
| 4 | 独立的 `mvm-research-pipeline` 队列执行裁剪 | 任务使用 `research/{run_id}`。Worker 从本机获准的任务表解析身份，重新检查所有者和授权，再由 SDK 验证固定子集、病例证明、对象状态和文件字节 |
| 5 | 服务端接收派生对象并提交输出版本 | 先完成文件校验、提交、深度质检和授权读回。将实际文件登记为运行产物，再把输出 Commit、状态摘要、文件摘要和产物 ID 写入终态结果。原始主分支不动 |
| 6 | 保存合成归档，单独保管回执摘要 | 重建两份清单、父子关系和子集。重算输出文件与语义字段，沿用已登记的对象身份复核状态，不重新分配对象 ID |

版本清单不引用运行结果，运行结果可以引用已生成的版本。这个顺序避免相互依赖的摘要。业务写入都经过 ASP.NET Core API。加工容器没有用户令牌、数据库连接、对象存储凭据和签名权限。

[工作流](../services/imaging-worker/src/mvm_imaging_worker/research/workflow.py)只收运行编号，成功时返回摘要和长度。[活动](../services/imaging-worker/src/mvm_imaging_worker/research/worker.py)在取件、计算与交付之间发无载荷心跳，最多尝试 3 次。结果先在私有目录完整写入，再用同一卷的硬链接原子发布。已存在的结果必须逐字节相同。领取前再次检查权限和回执。配置错误、输入不符、裁剪越界等确定性错误直接失败。

这个[联调入口](../tests/MedProvenance.Integration.Tests/run_research.py)负责本次实验的调度、结果登记与故障注入。它绑定到单轮授权，没有部署常驻的多租户调度服务。已有的 `mvm-imaging-qc` 继续独立执行质检。

## 2. 准备和运行

按[研究环境部署与复演](./11-research-deployment-and-reproduction.md)准备干净检出、统一 Python 环境、Docker Desktop Linux 容器、PostgreSQL、MinIO、Temporal、Release 模式 API 和 C# Worker。使用 Python 3.12 和 PowerShell 7，在仓库根目录执行。临时目录需要支持硬链接。示例把依赖、临时栈和归档放在仓库外的 D 盘。镜像存储使用 Docker 自身的数据目录。

```powershell
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$python = (Resolve-Path .venv/Scripts/python.exe).Path
$work = 'D:/mvm-study/stage4'
$env:TMP = $env:TEMP = (New-Item -ItemType Directory -Force -Path $work).FullName
$archive = Join-Path $work ([guid]::NewGuid().ToString('N'))
$wheel = Join-Path $work 'simpleitk-2.6.0-cp311-abi3-manylinux_2_28_x86_64.whl'
$hash = '9cd4485eaabe39eee720ad2b189236fbd97ff5328013543ccdd0401704a42929'
if (-not (Test-Path -LiteralPath $wheel)) {
    & $python -I -B -X utf8 -m pip download --no-cache-dir --no-deps --only-binary=:all: --platform manylinux_2_28_x86_64 --python-version 3.12 --implementation cp --abi cp312 --dest $work SimpleITK==2.6.0
}
if ((Get-FileHash -LiteralPath $wheel -Algorithm SHA256).Hash -ne $hash) {
    throw '请核对 Linux wheel 的来源和版本'
}
& $python -I -B -X utf8 -m pytest -p no:cacheprovider -q services/imaging-worker/tests/test_research.py experiments/stage4/tests
& $python -I -B -X utf8 tests/MedProvenance.Integration.Tests/run_research.py --archive $archive --wheel $wheel
```

[构建程序](../experiments/stage4/materials.py)仅从 Git 取出 [Dockerfile](../services/imaging-worker/research-image/Dockerfile) 和[处理器](../services/imaging-worker/research-image/crop.py)，与经校验的 Linux wheel 组成构建上下文。首次使用时需要能取得 Dockerfile 指定的基础镜像。镜像构建步骤不访问网络。加工本身在禁网、只读、非特权的 Linux amd64 容器中运行，只使用内存盘暂存输入和结果，关闭容器日志。

正常结束后记录 `$archive` 和终端输出的 **回执 SHA-256**。请把摘要与归档分开保管。每次新建实验的身份、时间、状态和回执会变化，不要把本机另一次运行的回执作为这次的期望值。

## 3. 从独立检出复演

使用有对应 Git 历史的另一份干净检出。需要 Python、SDK 源码、参考实现、NumPy、nibabel 和 Linux 容器引擎。无需原 API、临时数据库、原对象存储、原输出文件或 Linux wheel。只载入由本人或受信操作者保存、已核对摘要的镜像。

```powershell
$python = (Resolve-Path .venv/Scripts/python.exe).Path
$archive = Read-Host '输入合成实验归档的目录'
$receipt = Read-Host '输入单独保管的回执 SHA-256'
& $python -I -B -X utf8 experiments/stage4/replay.py --archive $archive --receipt-sha256 $receipt --restore-image
if ($LASTEXITCODE) { throw '独立复演失败' }
```

[复演命令](../experiments/stage4/replay.py)先核对 `receipt.json`，再核对 `config.json`、`crop.py`、`Dockerfile`、`input.nii` 和 `image.tar`。它从指定 Git 提交取回处理器与构建说明，检查归档和代码一致。`--restore-image` 会[检查 OCI 索引、执行入口与各层内容](../experiments/stage4/image_archive.py)后导入无标签镜像。省略该选项时使用本机已有的固定镜像。两种路径都创建全新容器。

[复核实现](../experiments/stage4/evidence.py)从原始输入提取应裁剪的体素，用仿射矩阵乘以裁剪偏移得到应有的空间坐标。它另从重跑文件提取 NIfTI 语义，保留原对象 ID、病例、角色和路径，重算文件长度、文件摘要及对象状态摘要。校验全通过才打印 `LOCAL_SNAPSHOT REPLAY PASS` 和输出 SHA-256。

## 4. 合成验收记录

2026-12-30 使用提交 [`b464348`](https://github.com/Congmoow/MedProvenance/commit/b4643484ff89b5c2d6d5c5372b6e2bbc5e56ddcf) 完成独立验收。原服务和临时卷回收后，在另一份无本地对象共享的 Git 检出上分别载入归档和复用本机固定镜像。两次都使用新容器，输出长度、SHA-256 和体素均与初次运行一致。宿主为同一台 Windows x64 机器，Docker 引擎、物理磁盘和宿主 Python 依赖可复用。未在第二台主机、不同架构或不同 SimpleITK 版本上验证。

| 项目 | 观测 |
|---|---|
| 运行环境 | Linux amd64，Python 3.12.16，SimpleITK 2.6.0，单线程。宿主 Python 3.12.1、Temporal SDK 1.38.0 |
| 输入 | 有符号 16 位，48 × 40 × 24，92,512 字节。原点为 (−20, −31, 2) mm |
| 配置原文 | `{"operation":"simpleitk-roi-v1","seed":20261230,"size_xyz":[24,18,12]}`，UTF-8，无尾换行 |
| 选中位置 | 从零起算，索引按 x、y、z 为 (23, 6, 9)。体素间距为 (1.25, 1.5, 2.5) mm |
| 输出 | 24 × 18 × 12，10,720 字节，5,184 个体素完全相同。qform 和 sform 一致，原点为 (8.75, −22, 24.5) mm |
| 归档 | 六个文件共 98,742,869 字节，含 7 层无标签镜像，无输出影像、用户令牌或私钥 |

这次归档的核对值如下。只有这些合成实验摘要随代码发布。镜像、输入和完整回执由实验操作者另行保管。

| 内容 | SHA-256 |
|---|---|
| 输入文件 | `d01d8a32a4dfa4d140200bbee13217455dda0e2428ca995f5ac04ef1dabac4e5` |
| 输入对象状态 | `e5b0ae0cee6fb8ef933da28ccaa14abb34394d92b1b3a78c6cbc5ad1b94ba2c2` |
| 固定子集清单 | `921c55e93b7cb0905f25407082527074ed863298d77567e5eb10d56c72b93b7b` |
| 原始配置 | `ef764367c531659f54bfbf829d6988a2dfbc106c04d613efce4e76b505a6ca13` |
| 裁剪程序 | `f54653786a8aa59ecd01ebb3ac77e1c80ef5bbe069b3aa602e32054f899deb05` |
| OCI 镜像清单 | `badba5dec45456e714f42a6950a39088ea50665435c295493d92d7720bd5653e` |
| 镜像归档文件 | `c94778b503b2a3b50d6e10a412db2325084cf0841c4c620dee390575c059d937` |
| 输出文件 | `10c8cf8e73884bb50f4444d1cc1ee0e037d512e2036080521dc5dc7b6be08060` |
| 输出对象状态 | `28a75c1346f6f1fa071cb05f62e5cf244f06eb1222a910cbeaefc1adb6e637a7` |
| 本轮回执 | `0334f3eaf4d8456d2bd9c384de2b8959213adfeb8495f62d80451900f85514df` |

### 恢复与失败对照

| 场景 | 实测结果 |
|---|---|
| 投递成功但调度应答丢失 | 先投递两次再启动科研队列，两个句柄关联同一 Temporal 执行。完成后用相同运行编号再次查回原结果 |
| 首次写盘后故意丢失回执 | 第二次活动重新取件、计算并比对已有文件。重复上传、提交、登记和终态请求得到同一个产物与输出版本，主分支未动 |
| 缺少配置 | 运行以 `CONFIG_MISSING` 失败，没有产物 |
| 已固定的裁剪宽度为 49，源宽度为 48 | 容器拒绝执行，运行记录 `ROI_OUT_OF_BOUNDS`，没有产物 |
| 独立导入的第二对象 | 可核验文件和成员证明，但不在实验输入和产物中，无法据此证明导入前的处理过程 |
| 替换输入 Merkle 根、复演回执或撤销成员资格 | 不同的根和回执均被拒绝。撤权后实验不可见，已有的输入与输出读取器不能再次取件 |

[Worker 测试](../services/imaging-worker/tests/test_research.py)和[归档测试](../experiments/stage4/tests/test_replay.py)共 37 项通过，覆盖取消、状态与配置变动、队列隔离、结果冲突、镜像缺层、错误身份、空间偏差和体素错误。首次单元检查中 3 个队列负例发现校验顺序过晚，现于接触调度客户端前拒绝。首轮联调也曾把已完成的提交响应与最初受理的待处理响应逐字比较，断言失败。修正后的验收比较当前任务、候选版本、目标分支和三项最终摘要，随后两轮联调通过。

### 结论范围

该实验验证了在给定材料和信任依据下重现一次三维裁剪。独立复演使用已固定的变更摘要重建清单，服务器在登记时另行完成证据重放。回执需要在归档之外可信地保存。相同结果不能证明外部导入前的历史、数据脱敏充分性、操作者身份的外部公证或模型训练的可复现性。

处理器只接受本例支持的单文件小端 NIfTI-1，单个三维体、毫米空间、正轴向且两种空间变换相同、无扩展、无强度缩放的有符号 16 位数据，最多 16 MiB。原始临床影像、任意用户代码、批量训练和跨机构调度不在本次范围内。
