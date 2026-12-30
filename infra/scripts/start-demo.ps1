#Requires -Version 7.0
<#
从仓库启动独立的合成演示。首次运行可指定 -Prepare 准备依赖和容器。
默认仅启动门户。-Desktop 同时打开桌面工作台。-CheckOnly 验证后退出。
#>
[CmdletBinding()]
param(
    [switch]$Prepare,
    [switch]$Desktop,
    [switch]$Chain,
    [switch]$CheckOnly,
    [string]$NodeHome = $env:MVM_NODE_HOME,
    [string]$WorkDirectory
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
$project = Get-Item -LiteralPath (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path -Force
$root = if ($project.LinkType) { $project.ResolveLinkTarget($true).FullName } else { $project.FullName }
if (!$WorkDirectory) { $WorkDirectory = Join-Path $root '.venv/.demo-work' }
$work = [IO.Path]::GetFullPath($WorkDirectory)
$previous = @{}
foreach ($key in 'PATH','MVM_NODE_HOME','TEMP','TMP','TMPDIR','NPM_CONFIG_CACHE','PIP_CACHE_DIR','DOTNET_CLI_HOME','PYTHONUTF8') {
    $previous[$key] = [Environment]::GetEnvironmentVariable($key,'Process')
}

function Install-MedDemoDependencies([string]$Interpreter) {
    $packages = @('-r','docs/contracts/validation/requirements.txt',
        '-r','tests/MedProvenance.Integration.Tests/requirements-chain.txt','-e','services/imaging-worker')
    $uv = Get-Command uv -CommandType Application -ErrorAction SilentlyContinue
    if ($uv) {
        # 只使用本机已有的依赖，缓存不足时按常规 pip 路径安装。
        $PSNativeCommandUseErrorActionPreference = $false
        $options = @('pip','install','--python',$Interpreter,'--offline','--link-mode','copy')
        $null = & $uv.Source @options --dry-run @packages 2>&1
        if ($LASTEXITCODE -eq 0) {
            & $uv.Source @options @packages
            if ($LASTEXITCODE -eq 0) { return }
        }
        $PSNativeCommandUseErrorActionPreference = $true
    }
    & $Interpreter -m pip install @packages
}

function Test-MedDemoStorage {
    $image = docker image ls --quiet --no-trunc mvm-minio:dev | Select-Object -First 1
    if (!$image) { return $false }
    $recipe = Get-Content -LiteralPath 'infra/docker/minio/Dockerfile' -Encoding utf8 -Raw
    $server = [regex]::Match($recipe,'ARG MINIO_COMMIT=([a-f0-9]{40})').Groups[1].Value
    $client = [regex]::Match($recipe,'ARG MC_COMMIT=([a-f0-9]{40})').Groups[1].Value
    if (!$server -or !$client) { return $false }
    $PSNativeCommandUseErrorActionPreference = $false
    $notice = @(docker run --pull=never --rm --network=none --read-only --cap-drop=ALL `
        --user 65534:65534 --security-opt=no-new-privileges --entrypoint /bin/cat $image `
        /usr/share/licenses/minio/NOTICE 2>$null)
    return $LASTEXITCODE -eq 0 -and $notice -contains "Server commit: $server" -and
        $notice -contains "Client commit: $client"
}

Push-Location -LiteralPath $root
try {
    [void][IO.Directory]::CreateDirectory($work)
    $env:TEMP = $env:TMP = $env:TMPDIR = $work
    if (!$env:NPM_CONFIG_CACHE) { $env:NPM_CONFIG_CACHE = Join-Path $work 'npm' }
    $env:PIP_CACHE_DIR = Join-Path $work 'pip'
    if (!$env:DOTNET_CLI_HOME) { $env:DOTNET_CLI_HOME = Join-Path $work 'dotnet' }
    $env:PYTHONUTF8 = '1'
    & (Join-Path $PSScriptRoot 'use-web-node.ps1') -NodeHome $NodeHome
    if ($NodeHome) { $env:MVM_NODE_HOME = $NodeHome }
    foreach ($tool in 'dotnet','docker','node','npm') {
        if (!(Get-Command $tool -ErrorAction SilentlyContinue)) { throw "缺少命令 $tool" }
    }
    if ($Chain -and !(Get-Command forge -ErrorAction SilentlyContinue)) { throw '测试链需要 Foundry。' }
    docker info --format '{{.ServerVersion}}'
    $python = Join-Path $root $(if ($IsWindows) { '.venv/Scripts/python.exe' } else { '.venv/bin/python' })
    if ($Prepare) {
        if (!(Test-Path -LiteralPath $python)) {
            if ($IsWindows) { py -3.12 -m venv .venv } else { python3.12 -m venv .venv }
        }
        Install-MedDemoDependencies $python
        & $python -m pip check
        if ($Chain) {
            $std = Join-Path $root 'packages/contracts/lib/forge-std'
            if (!(Test-Path -LiteralPath $std)) {
                git clone --depth 1 --branch v1.18.0 --single-branch https://github.com/foundry-rs/forge-std.git $std
            }
            if (Test-Path -LiteralPath (Join-Path $std '.git')) {
                if ((git -C $std rev-parse HEAD) -ne '429be6ed31a005436cf769b5919680a53d3cefac') {
                    throw '本地 forge-std 需与固定的 v1.18.0 源码一致。'
                }
            } else {
                Write-Warning '正在复用已有的非 Git 依赖目录，无法通过提交号校验 forge-std。'
            }
            forge build --root packages/contracts
        }
        $npm = if ($IsWindows) { 'npm.cmd' } else { 'npm' }
        & $npm ci --prefix apps/web --ignore-scripts --no-audit --no-fund --engine-strict --strict-peer-deps
        if (Test-MedDemoStorage) {
            Write-Host '已确认本机 MinIO 与客户端的构建版本，复用本地镜像。'
        } else {
            docker compose -f infra/docker/docker-compose.dev.yml build minio
        }
    }
    if (!(Test-Path -LiteralPath $python)) { throw '首次运行请传入 -Prepare。' }
    $options = @('-I','-B','-X','utf8','infra/scripts/demo.py','--web')
    if ($Desktop) { $options += '--desktop' }
    if ($Chain) { $options += '--chain' }
    if ($CheckOnly) { $options += '--check' }
    & $python @options
} finally {
    Pop-Location
    foreach ($key in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($key,$previous[$key],'Process')
    }
}
