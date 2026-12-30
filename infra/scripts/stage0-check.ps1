<#
.SYNOPSIS
    运行仓库 Stage 0 开工检查。

.DESCRIPTION
    检查冻结协议、Rust 协议核、Web 包和 Docker Compose 语法。
    不启动服务、不写入 .env，也不修改受 Git 跟踪的源文件。
    默认会用 package-lock.json 执行 npm ci，刷新被 .gitignore 忽略的 node_modules。
    传入 -NativePostgres 时会明确运行隔离的数据库验收，并在依赖缺失时返回失败。

.PARAMETER Strict
    缺少所需工具链或检查项失败时返回非零状态。

.PARAMETER Full
    额外运行 .NET、Python、Foundry 和项目测试。外部服务仍不会自动启动。

.PARAMETER NativePostgres
    在 Full 模式下运行隔离的原生 PostgreSQL 契约验收。

.PARAMETER SkipPreflight
    跳过 preflight-check.ps1。

.PARAMETER SkipContracts
    跳过 Python 参考实现和契约检查。

.PARAMETER SkipRust
    跳过 hash-engine 的 cargo test --locked。

.PARAMETER SkipWeb
    跳过 apps/web 包安装和检查。

.PARAMETER SkipCompose
    跳过 Docker Compose 配置语法检查。

.PARAMETER SkipWebInstall
    不运行 npm ci，复用当前 apps/web/node_modules。
#>
[CmdletBinding()]
param(
    [switch]$Strict,
    [switch]$Full,
    [switch]$NativePostgres,
    [switch]$SkipPreflight,
    [switch]$SkipContracts,
    [switch]$SkipRust,
    [switch]$SkipWeb,
    [switch]$SkipCompose,
    [switch]$SkipWebInstall
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$RepoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$Failures = [System.Collections.Generic.List[string]]::new()
$Warnings = [System.Collections.Generic.List[string]]::new()
$script:StageChecksExecuted = 0

if ($NativePostgres -and -not $Full) {
    $Full = $true
    Write-Host '[INFO] -NativePostgres 自动启用 -Full，以确保结果不会被静默跳过。' -ForegroundColor Cyan
}
if ($SkipPreflight) { Write-Host '[SKIP] 环境预检（-SkipPreflight）' -ForegroundColor DarkGray }
if ($SkipContracts) { Write-Host '[SKIP] Python 参考实现和契约检查（-SkipContracts）' -ForegroundColor DarkGray }
if ($SkipRust) { Write-Host '[SKIP] Rust 协议核检查（-SkipRust）' -ForegroundColor DarkGray }
if ($SkipWeb) { Write-Host '[SKIP] Web 包检查（-SkipWeb）' -ForegroundColor DarkGray }
if ($SkipCompose) { Write-Host '[SKIP] Docker Compose 语法检查（-SkipCompose）' -ForegroundColor DarkGray }
if (-not $Full) { Write-Host '[SKIP] Full 测试组（使用 -Full 启用）' -ForegroundColor DarkGray }

function Add-StageWarning {
    param([Parameter(Mandatory)][string]$Message)
    $Warnings.Add($Message)
    Write-Host "[WARN] $Message" -ForegroundColor Yellow
}

function Invoke-StageCheck {
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][scriptblock]$Action
    )
    Write-Host ""
    Write-Host "== $Name ==" -ForegroundColor Cyan
    $script:StageChecksExecuted++
    try {
        & $Action
        if ($LASTEXITCODE -and $LASTEXITCODE -ne 0) {
            throw "exit code $LASTEXITCODE"
        }
        Write-Host "[PASS] $Name" -ForegroundColor Green
    } catch {
        $message = $Name + ': ' + $_.Exception.Message
        $Failures.Add($message)
        Write-Host "[FAIL] $message" -ForegroundColor Red
    }
}

function Get-PythonCommand {
    $venvPython = Join-Path $RepoRoot '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venvPython) {
        try {
            & $venvPython -B -I -X utf8 -c 'import sys; assert sys.version_info >= (3, 10)' 2>$null
            if ($LASTEXITCODE -eq 0) { return $venvPython }
        } catch { }
    }
    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($python) { return $python.Source }
    return $null
}

$originalPath = $env:PATH
Push-Location $RepoRoot
try {
    if (-not $SkipWeb) { & (Join-Path $PSScriptRoot 'use-web-node.ps1') }
    if (-not $SkipPreflight) {
        Invoke-StageCheck 'Stage 0 environment preflight' {
            $preflightArgs = @('-NoProfile', '-File', (Join-Path $RepoRoot 'infra/scripts/preflight-check.ps1'))
            if ($Strict) { $preflightArgs += '-Strict' }
            & pwsh @preflightArgs
            if ($LASTEXITCODE -ne 0) { throw "preflight exit code $LASTEXITCODE" }
        }
    }

    if (-not $SkipCompose) {
        $docker = Get-Command docker -ErrorAction SilentlyContinue
        if ($docker) {
            Invoke-StageCheck 'Development Compose syntax' {
                & docker compose -f infra/docker/docker-compose.dev.yml config --quiet
            }
            Invoke-StageCheck 'Research Compose syntax' {
                & docker compose -f infra/docker/docker-compose.dev.yml -f infra/docker/docker-compose.research.yml config --quiet
            }
        } elseif ($Strict) {
            $Failures.Add('Docker CLI is required for Compose syntax checks')
            Write-Host '[FAIL] Docker CLI is required for Compose syntax checks' -ForegroundColor Red
        } else {
            Add-StageWarning 'Docker CLI is unavailable, so Compose syntax was not checked.'
        }
    }

    if (-not $SkipContracts) {
        $python = Get-PythonCommand
        if (-not $python) {
            $message = 'Python 3.10+ is required for reference and contract checks.'
            if ($Strict) { $Failures.Add($message); Write-Host "[FAIL] $message" -ForegroundColor Red }
            else { Add-StageWarning $message }
        } else {
            $referenceChecks = @(
                'docs/reference/test_version_control.py',
                'docs/reference/test_manifest_v4.py',
                'docs/reference/test_l0_acceleration.py',
                'docs/fixtures/archive-v4/verify_vectors.py',
                'docs/fixtures/archive-v3/verify_vectors.py',
                'docs/fixtures/archive-v1/verify_vectors.py',
                'docs/reviews/verify_protocol_sections.py'
            )
            foreach ($check in $referenceChecks) {
                Invoke-StageCheck ("Python check " + $check) {
                    & $python -I -B -X utf8 $check
                }
            }
            Invoke-StageCheck 'OpenAPI and contract validation' {
                & $python -I -B -X utf8 docs/contracts/validate_contracts.py
            }
        }
    }

    if (-not $SkipRust) {
        $cargo = Get-Command cargo -ErrorAction SilentlyContinue
        if ($cargo) {
            Invoke-StageCheck 'Rust hash-engine tests' {
                & cargo test --locked --manifest-path crates/hash-engine/Cargo.toml
            }
        } elseif ($Strict) {
            $Failures.Add('Cargo is required for Rust protocol checks')
            Write-Host '[FAIL] Cargo is required for Rust protocol checks' -ForegroundColor Red
        } else {
            Add-StageWarning 'Cargo is unavailable, so Rust protocol checks were not run.'
        }
    }

    if (-not $SkipWeb) {
        $webRoot = Join-Path $RepoRoot 'apps/web'
        $npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
        if (-not $npm) { $npm = Get-Command npm -ErrorAction SilentlyContinue }
        if (-not $npm) {
            $message = 'npm is required for Web package checks.'
            if ($Strict) { $Failures.Add($message); Write-Host "[FAIL] $message" -ForegroundColor Red }
            else { Add-StageWarning $message }
        } elseif (-not (Test-Path -LiteralPath (Join-Path $webRoot 'package-lock.json'))) {
            $Failures.Add('apps/web/package-lock.json is missing; run npm install before Web checks.')
            Write-Host '[FAIL] apps/web/package-lock.json is missing' -ForegroundColor Red
        } else {
            Push-Location $webRoot
            try {
                if (-not $SkipWebInstall) {
                    Invoke-StageCheck 'Web dependency lock install' {
                        & $npm.Source ci --ignore-scripts --no-audit --no-fund
                    }
                }
                Invoke-StageCheck 'Web TypeScript check' { & $npm.Source run typecheck }
                Invoke-StageCheck 'Web ESLint check' { & $npm.Source run lint }
            } finally { Pop-Location }
        }
    }

    if ($Full) {
        $python = Get-PythonCommand
        if ($python) {
            # 基线每次全量执行，不依赖可能由其他 Windows 身份创建的本地 pytest 缓存。
            Invoke-StageCheck 'Python package tests' { & $python -I -B -X utf8 -m pytest -p no:cacheprovider }
        } elseif ($Strict) {
            $Failures.Add('Python 3.10+ is required for Full tests')
        } else {
            Add-StageWarning 'Python is unavailable, so Full Python tests were not run.'
        }

        $dotnet = Get-Command dotnet -ErrorAction SilentlyContinue
        if ($dotnet) {
            Invoke-StageCheck '.NET Release build' {
                & dotnet build MedProvenance.sln --configuration Release --nologo
            }
            Invoke-StageCheck '.NET Release solution tests' {
                & dotnet test MedProvenance.sln --configuration Release --no-build --nologo
            }
        } elseif ($Strict) {
            $Failures.Add('dotnet is required for Full .NET tests')
        } else {
            Add-StageWarning 'dotnet is unavailable, so Full .NET tests were not run.'
        }

        $forge = Get-Command forge -ErrorAction SilentlyContinue
        $forgeStd = Join-Path $RepoRoot 'packages/contracts/lib/forge-std'
        if ($forge -and (Test-Path -LiteralPath $forgeStd)) {
            Invoke-StageCheck 'Foundry contract tests' { & forge test --root (Join-Path $RepoRoot 'packages/contracts') }
        } elseif ($Strict) {
            $Failures.Add('Foundry and forge-std are required for Full contract tests')
        } else {
            Add-StageWarning 'Foundry or forge-std is unavailable, so Full contract tests were not run.'
        }

        if ($NativePostgres) {
            $nativeScript = Join-Path $RepoRoot 'docs/contracts/validation/run_native_postgres.py'
            $nativeModules = Join-Path $RepoRoot 'docs/contracts/.native-validation/node_modules'
            if ($python -and (Test-Path -LiteralPath $nativeModules)) {
                Invoke-StageCheck '隔离原生 PostgreSQL 契约验收' {
                    & $python -I -B -X utf8 $nativeScript --allow-isolated-cluster
                }
            } else {
                $Failures.Add('Native PostgreSQL validation dependencies are unavailable')
                Write-Host '[FAIL] Native PostgreSQL validation dependencies are unavailable' -ForegroundColor Red
            }
        }
        if (-not $SkipContracts -and $python) {
            if (-not $SkipRust) {
                Invoke-StageCheck '三语言跨语言协议检查' {
                    & $python -I -B -X utf8 docs/contracts/validation/run_cross_language.py
                }
            } else {
                Write-Host '[SKIP] 三语言跨语言协议检查（-SkipRust；其 Rust 引擎依赖已跳过）' -ForegroundColor DarkGray
            }
            Invoke-StageCheck '协议属性测试' {
                & $python -I -B -X utf8 docs/contracts/validation/test_protocol_properties.py
            }
            Invoke-StageCheck '恢复契约测试' {
                & $python -I -B -X utf8 docs/contracts/validation/test_e2e_restore_contract.py -v
            }
        } elseif (-not $SkipContracts -and -not $python) {
            Write-Host '[SKIP] 三语言、属性和恢复契约检查（Python 不可用）' -ForegroundColor DarkGray
        } else {
            Write-Host '[SKIP] 三语言、属性和恢复契约检查（-SkipContracts）' -ForegroundColor DarkGray
        }
    }
} finally {
    Pop-Location
    $env:PATH = $originalPath
}

Write-Host ""
Write-Host ("Stage 0 summary: EXECUTED=" + $script:StageChecksExecuted + ", FAIL=" + $Failures.Count + ", WARN=" + $Warnings.Count) -ForegroundColor Cyan
if ($script:StageChecksExecuted -eq 0) {
    Write-Host '[NOT RUN] 所有检查项均被跳过，不能将本次运行视为通过。' -ForegroundColor Yellow
    exit 2
}
if ($Failures.Count -gt 0) { exit 1 }
exit 0
