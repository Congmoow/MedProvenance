# MedProvenance 工程交付与运行指南

本指南对应 Stage 5 的 Windows x64 工程版本。桌面端用于扫描、预览和离线复核，门户连接真实的业务 API。演示环境使用独立的临时数据库、对象存储、身份服务和可选测试链。只用合成输入。临床部署、真实机构身份和密钥托管需要单独准备。

## 1. 选择运行方式

| 目的 | 入口 | 边界 |
|---|---|---|
| 只在本机检查影像 | 安装 MSI 或解开便携 ZIP，启动 `MedProvenance.Desktop.exe` | 自带 .NET 运行库。联网业务仍需要独立 API |
| 同时体验桌面、浏览器和测试链 | [启动脚本](../infra/scripts/start-demo.ps1) | 每次运行只使用本轮生成的临时身份、钱包和信任根 |
| 校验已下载的安装包 | 第 3 节的 PowerShell 命令 | 先确认 SHA-256 清单来自可信渠道 |
| 复核版本、权限和质量门禁 | [工程验收记录](./reviews/stage5/README.md)及[联调说明](../tests/MedProvenance.Integration.Tests/README.md) | 公开测试不需要任何临床样本。只读真实来源的检查单独启用 |

## 2. 启动隔离演示

在仓库根目录打开 PowerShell 7。准备 Git、Python 3.12、.NET 10 SDK、[Node.js 24 LTS](https://nodejs.org/en/download) 与 npm，以及使用 Linux 容器的 Docker Desktop。启用测试链还需要 Foundry 和 Solc 0.8.28。首次运行需要访问各软件包源和容器仓库。

```powershell
pwsh -NoProfile -File infra/scripts/start-demo.ps1 -Prepare -Chain -CheckOnly
pwsh -NoProfile -File infra/scripts/start-demo.ps1 -Desktop -Chain
```

第一条命令准备 Python 依赖、Web 锁文件依赖和本地 MinIO 镜像，核对服务和登录后退出。第二条会启动门户并打开桌面窗口。打开终端显示的回环网址，在工作台选择「连接服务」，两端应能定位同一个版本。窗口关闭后回收本轮服务。只启动浏览器环境时省略 `-Desktop`，浏览器地址仍由终端给出，按 Ctrl+C 结束。省略 `-Chain` 可体验本地快照而不创建测试锚点。

| 参数 | 行为 |
|---|---|
| `-Prepare` | 首次初始化或依赖变化时使用。复用已有的仓库虚拟环境，刷新 Web 的 `node_modules` |
| `-CheckOnly` | 完成就绪与身份检查后回收临时栈，不打开交互窗口 |
| `-WorkDirectory` | 指定测试临时目录。默认在仓库虚拟环境内的 `.demo-work`。不要指向样本目录 |
| `-NodeHome` | 只为此次启动选择包含 `node.exe` 和 `npm.cmd` 的受信本机目录 |

首次准备时，如果本机能找到 `uv`，启动器会先试算能否从已有缓存装齐 Python 依赖。无法离线安装时自动改用 `pip`，完成后执行 `pip check`。对已有的 `mvm-minio:dev` 镜像，启动器在断网、只读容器中读取 NOTICE。只有服务端与客户端提交号都符合[构建文件](../infra/docker/minio/Dockerfile)才复用，否则重新构建。提交号用于匹配版本，镜像本身仍须来自可信来源。

同一机器有多个 Node 版本时，启动器按显式参数、`MVM_NODE_HOME`、`apps/web/.node-home.local` 和现有 PATH 的顺序选择。该文件只有一行绝对目录，使用 UTF-8，已从 Git 与容器构建中排除。开工检查和原 Python 演示入口也支持本机目录。启动脚本结束后恢复先前环境。直接进入 Web 工程开发时，可在 PowerShell 会话中先执行以下命令。

```powershell
& ./infra/scripts/use-web-node.ps1
node --version
npm.cmd run lint --prefix apps/web
```

本次在 Node 24.24.0 与 npm 11.21.3 上通过严格依赖校验。兼容下限为 22.18 及以上的 22.x 或 24 及以上版本。ESLint 10 使用[原生扁平配置](../apps/web/eslint.config.mjs)，将警告视为未通过。参见 [ESLint 迁移说明](https://eslint.org/docs/latest/use/migrate-to-10.0.0)和 [Next.js 的插件配置](https://nextjs.org/docs/app/api-reference/config/eslint)。

### 演示结束前

如需断网核验，事先另存原文、固定版本的证据包、公开信任根与经独立确认的期望摘要。测试环境结束时不会自动把数据转移到下次运行。不要将真实研究数据、私人钱包、持久数据库或生产连接配置带入临时环境。

## 3. Windows 桌面交付物

| 文件 | 内容 |
|---|---|
| `MedProvenance-1.0.0-win-x64.msi` | 当前用户安装，提供开始菜单入口，可通过 Windows 已安装应用卸载 |
| `MedProvenance-1.0.0-win-x64.zip` | 与安装包的应用载荷逐文件一致，可解压到用户选择的磁盘 |
| `SHA256SUMS.txt` | 两个归档的 SHA-256，用于检查传输后的内容 |

在包含上述三个文件的文件夹中执行校验。只有清单中两个预期条目均出现一次且正确时才继续。

```powershell
$ErrorActionPreference = 'Stop'
$names = @('MedProvenance-1.0.0-win-x64.msi','MedProvenance-1.0.0-win-x64.zip')
$seen = @{}
foreach ($line in Get-Content -LiteralPath ./SHA256SUMS.txt -Encoding utf8) {
    if ($line -notmatch '^([0-9a-f]{64})  ([a-zA-Z0-9_.-]+)$') { throw '清单格式错误' }
    $name = $Matches[2]
    if ($name -notin $names -or $seen.ContainsKey($name)) { throw '清单条目无效' }
    if ((Get-FileHash -LiteralPath $name -Algorithm SHA256).Hash -ne $Matches[1]) {
        throw "摘要不符 $name"
    }
    $seen[$name] = $true
}
if ($seen.Count -ne $names.Count) { throw '清单缺项' }
Write-Host '两个归档的文件摘要均与清单一致'
```

安装包未进行代码签名，文件摘要不能证明发布者身份。保留 Windows 的正常安全检查。便携版要完整解压后启动，不能只拿出 EXE。安装目录内的 `DEPENDENCIES.txt` 记录构建提交和依赖。应用代码许可见 [Apache-2.0](../LICENSE)，数据访问与分发另按[各来源条款](../datasets/README.md)执行。

### 从干净检出重新打包

在已满足[开工基线](../README.md#81-开工前基线与实施顺序)的 Windows x64 机器上运行。输出目录需要是仓库外的新目录。使用本机信任的 [WiX 5.0.2](https://www.nuget.org/packages/wix/5.0.2)，无需全局安装。

```powershell
$tools = 'D:/mvm-build/wix'
$out = Join-Path 'D:/mvm-build' ([guid]::NewGuid().ToString('N'))
dotnet tool install wix --version 5.0.2 --tool-path $tools
pwsh -NoProfile -File infra/scripts/package-desktop.ps1 -Wix (Join-Path $tools 'wix.exe') -OutputDirectory $out
```

[打包脚本](../infra/scripts/package-desktop.ps1)发布自包含应用、编译原生库并创建 [WiX 安装组件](../infra/installer/MedProvenance.wxs)。脚本提取 MSI 里的文件，比对构建载荷，隐藏运行 `--check-install` 检查原生摘要、托管对照与 Avalonia 窗口初始化。成功后从核对过的文件创建便携版及清单。只分发 `release` 子目录。此检查没有对用户系统执行安装、升级或卸载。

## 4. 拉取请求与版本标记

Web 门户和 Avalonia 桌面端的前端改动统一使用长期分支 `feat/ui-polish`。每轮开始前先同步最新的 `main`，完成后从该分支向 `main` 提交 PR。合并后保留 `feat/ui-polish`，下一轮继续使用。

[GitHub Actions](../.github/workflows/ci.yml) 在 `feat/**` 和 `fix/**` 分支推送时运行快速检查。原开发分支 `feat/development-roadmap` 使用 PR 范围。目标为 `main` 的 PR 另行验证测试合并提交，保留唯一的 `CI gate` 汇总结果。推送到 `main` 时复检合并提交。定时运行采用合成数据，每周另测十万条目和四验证者。定时和手动入口随工作流进入默认分支后生效。

工作流使用只读仓库权限，在 Ubuntu 上检查协议、Rust、Python、Web、Compose、合约及真实服务联调，在 Windows 上使用原生库运行 .NET 和 Avalonia 检查。只上传各组的 JSON 摘要，保留七天。合成回归不能代替获授权的真实样本验证、Windows 安装验收或生产环境评估。

本地复跑见[检查入口与使用方法](../tests/MedProvenance.Integration.Tests/README.md#统一检查入口)。[方案与验收目标](./15-regression-and-ci-plan.md)列出了五个回归场景的触发条件。工作流不修改仓库规则，分支保护须由维护者单独配置。

以当前 PR 实际提交的所有检查成功为合并前提。合入后核对主分支的真实提交，再在该提交上建立 `v1.0.0`。安装包、真实样片、原始实验目录和私密测试身份不纳入源码历史。
