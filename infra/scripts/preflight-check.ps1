<#
.SYNOPSIS
    Read-only Stage 0 environment readiness preflight check for Windows (pwsh).

.DESCRIPTION
    Inspects local toolchains, non-ASCII path constraints, Docker daemon health,
    PostgreSQL availability (system psql and isolated embedded-postgres), and
    dev-stack TCP port availability without mutating system state.

.PARAMETER Strict
    Exit with status code 1 if any check reports MISSING or FAIL.
#>
[CmdletBinding()]
param(
    [switch]$Strict
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

try {
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
} catch {
    # Non-interactive host without console handle
}

$RepoRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$Results = [System.Collections.Generic.List[object]]::new()

function Add-Check {
    param(
        [Parameter(Mandatory)][string]$Category,
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][ValidateSet('PASS', 'WARN', 'MISSING', 'FAIL')][string]$Status,
        [Parameter(Mandatory)][string]$Detail,
        [string]$Action = ''
    )
    $Results.Add([PSCustomObject]@{
        Category = $Category
        Name     = $Name
        Status   = $Status
        Detail   = $Detail
        Action   = $Action
    })
}

function Invoke-SafeVersion {
    param(
        [Parameter(Mandatory)][string]$FilePath,
        [string[]]$Arguments = @('--version')
    )
    try {
        $psi = [System.Diagnostics.ProcessStartInfo]::new()
        $psi.FileName = $FilePath
        foreach ($arg in $Arguments) {
            [void]$psi.ArgumentList.Add($arg)
        }
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $proc = [System.Diagnostics.Process]::Start($psi)
        if (-not $proc.WaitForExit(5000)) {
            try { $proc.Kill() } catch {}
            return @{ Ok = $false; Output = 'timed out after 5s' }
        }
        $stdout = $proc.StandardOutput.ReadToEnd().Trim()
        $stderr = $proc.StandardError.ReadToEnd().Trim()
        $combined = @($stdout, $stderr) | Where-Object { $_ } | Select-Object -First 1
        return @{
            Ok       = ($proc.ExitCode -eq 0)
            ExitCode = $proc.ExitCode
            Output   = if ($combined) { ($combined -split "`r?`n")[0] } else { '' }
            FullOut  = $stdout
            FullErr  = $stderr
        }
    } catch {
        return @{ Ok = $false; Output = $_.Exception.Message }
    }
}

# 1. Workspace path check (non-ASCII path detection)
$HasNonAscii = $RepoRoot -match '[^\x00-\x7F]'
if ($HasNonAscii) {
    $SuggestedTarget = Join-Path $env:TEMP 'mvm-rust-target'
    Add-Check -Category 'Workspace' -Name 'Path ASCII check' -Status 'WARN' `
        -Detail "Workspace path contains non-ASCII characters: $RepoRoot" `
        -Action "For Rust/MinGW builds set `$env:CARGO_TARGET_DIR = '$SuggestedTarget' or build Python+Rust inside Linux Docker (infra/docker/Dockerfile.python)."
} else {
    Add-Check -Category 'Workspace' -Name 'Path ASCII check' -Status 'PASS' `
        -Detail "ASCII-clean path: $RepoRoot"
}

# 1.5 .NET 10 (LTS) SDK & Runtime detection (D-087 target backbone / Avalonia / C# Worker & Signer)
$DotnetCmd = Get-Command dotnet -ErrorAction SilentlyContinue
if ($DotnetCmd) {
    $sdksRes = Invoke-SafeVersion -FilePath $DotnetCmd.Source -Arguments @('--list-sdks')
    $runtimesRes = Invoke-SafeVersion -FilePath $DotnetCmd.Source -Arguments @('--list-runtimes')
    $sdks = if ($sdksRes.FullOut) { ($sdksRes.FullOut -split "`r?`n" | Where-Object { $_.Trim() }) } else { @() }
    $runtimes = if ($runtimesRes.FullOut) { ($runtimesRes.FullOut -split "`r?`n" | Where-Object { $_.Trim() }) } else { @() }
    $hasNet10Sdk = [bool]($sdks | Where-Object { $_ -match '^10\.' })
    $hasAspNet10 = [bool]($runtimes | Where-Object { $_ -match '^Microsoft\.AspNetCore\.App\s+10\.' })
    $sdkSummary = ($sdks -join '; ')
    if ($hasNet10Sdk -and $hasAspNet10) {
        Add-Check -Category '.NET' -Name '.NET 10 LTS SDK & ASP.NET Core' -Status 'PASS' `
            -Detail "$sdkSummary ($($DotnetCmd.Source))"
    } elseif ($sdks.Count -gt 0) {
        Add-Check -Category '.NET' -Name '.NET 10 LTS SDK & ASP.NET Core' -Status 'WARN' `
            -Detail "Found .NET SDK(s) [$sdkSummary], but .NET 10 LTS SDK/ASP.NET Core 10 runtime not detected." `
            -Action 'Install .NET 10 LTS SDK (target framework per D-087).'
    } else {
        Add-Check -Category '.NET' -Name '.NET 10 LTS SDK & ASP.NET Core' -Status 'MISSING' `
            -Detail "dotnet CLI found ($($DotnetCmd.Source)) but no SDKs installed." `
            -Action 'Install .NET 10 LTS SDK.'
    }
} else {
    Add-Check -Category '.NET' -Name '.NET 10 LTS SDK & ASP.NET Core' -Status 'MISSING' `
        -Detail 'dotnet not found in PATH' `
        -Action 'Install .NET 10 LTS SDK for MedProvenance API, Avalonia Desktop, C# Worker, and C# Signer.'
}

# 2. Python 3.10+ detection (skip WindowsApps Store stub & LibreOffice bundled python)
$VenvPython = Join-Path $RepoRoot '.venv\Scripts\python.exe'
$PythonCandidates = [System.Collections.Generic.List[string]]::new()
if (Test-Path -LiteralPath $VenvPython) {
    $PythonCandidates.Add($VenvPython)
}
foreach ($cmd in (Get-Command -All python, python3 -ErrorAction SilentlyContinue)) {
    $src = $cmd.Source
    if ($src -and ($src -notlike '*\WindowsApps\*') -and ($src -notlike '*\LibreOffice\*')) {
        if (-not $PythonCandidates.Contains($src)) {
            $PythonCandidates.Add($src)
        }
    }
}
$LocalPythonDir = Join-Path $env:LOCALAPPDATA 'Programs\Python'
if (Test-Path -LiteralPath $LocalPythonDir) {
    Get-ChildItem -LiteralPath $LocalPythonDir -Directory -Filter 'Python3*' -ErrorAction SilentlyContinue |
        Sort-Object Name -Descending | ForEach-Object {
            $exe = Join-Path $_.FullName 'python.exe'
            if ((Test-Path -LiteralPath $exe) -and (-not $PythonCandidates.Contains($exe))) {
                $PythonCandidates.Add($exe)
            }
        }
}

$FoundPython = $null
$FoundPythonVersion = $null
foreach ($candidate in $PythonCandidates) {
    $ver = Invoke-SafeVersion -FilePath $candidate -Arguments @('--version')
    if ($ver.Ok -and $ver.Output -match 'Python\s+(\d+)\.(\d+)\.(\d+)') {
        $major = [int]$Matches[1]
        $minor = [int]$Matches[2]
        if ($major -gt 3 -or ($major -eq 3 -and $minor -ge 10)) {
            $FoundPython = $candidate
            $FoundPythonVersion = $ver.Output
            break
        }
    }
}

$FirstPathPython = Get-Command python -ErrorAction SilentlyContinue
if ($FoundPython) {
    $StoreAliasNote = ''
    if ($FirstPathPython -and $FirstPathPython.Source -like '*\WindowsApps\*') {
        $StoreAliasNote = "Note: PATH 'python' resolves to WindowsApps stub; prefer '$FoundPython' or put Python312 ahead of WindowsApps in PATH."
    }
    $pyStatus = if ($StoreAliasNote) { 'WARN' } else { 'PASS' }
    Add-Check -Category 'Python' -Name 'Python >= 3.10' -Status $pyStatus `
        -Detail "$FoundPythonVersion ($FoundPython)" -Action $StoreAliasNote
} else {
    Add-Check -Category 'Python' -Name 'Python >= 3.10' -Status 'MISSING' `
        -Detail 'No working Python 3.10+ interpreter found.' `
        -Action 'Install Python 3.12+ and ensure it appears before WindowsApps in PATH.'
}

if (Test-Path -LiteralPath $VenvPython) {
    $pkgCheck = Invoke-SafeVersion -FilePath $VenvPython -Arguments @(
        '-c', 'import psycopg, pydantic, yaml, jsonschema, openapi_spec_validator, pydicom, nibabel; print("core-packages-ok")'
    )
    if ($pkgCheck.Ok) {
        Add-Check -Category 'Python' -Name 'Workspace venv packages' -Status 'PASS' `
            -Detail 'psycopg, pydantic, PyYAML, jsonschema, openapi-spec-validator, pydicom, nibabel importable in .venv'
    } else {
        Add-Check -Category 'Python' -Name 'Workspace venv packages' -Status 'WARN' `
            -Detail "Workspace .venv present but core imports incomplete: $($pkgCheck.Output)" `
            -Action '如果根目录虚拟环境无法启动，请运行 `uv venv --python 3.12 .venv`，再运行 `uv pip install --python .venv/Scripts/python.exe -r docs/contracts/validation/requirements.txt`。'
    }
} else {
    Add-Check -Category 'Python' -Name 'Workspace venv packages' -Status 'WARN' `
        -Detail 'Root .venv not found' `
        -Action 'Create a Python 3.12 .venv at repository root and install workspace dependencies.'
}

# 3. Node.js and npm
$NodeCmd = Get-Command node -ErrorAction SilentlyContinue
$NpmCmd = Get-Command npm.cmd -ErrorAction SilentlyContinue
if (-not $NpmCmd) {
    $NpmCmd = Get-Command npm -ErrorAction SilentlyContinue
}
if ($NodeCmd) {
    $nodeVer = Invoke-SafeVersion -FilePath $NodeCmd.Source -Arguments @('--version')
    if ($nodeVer.Ok -and $nodeVer.Output -match '^v(\d+)\.(\d+)\.') {
        $nodeMajor = [int]$Matches[1]
        $nodeMinor = [int]$Matches[2]
        $nodeSupported = ($nodeMajor -eq 22 -and $nodeMinor -ge 18) -or $nodeMajor -ge 24
        $nodeStatus = if ($nodeSupported) { 'PASS' } else { 'WARN' }
        $nodeAction = if ($nodeSupported) { '' } else { '请使用 Node.js 24 LTS，或 22.18 及以上的 22.x 版本。' }
        Add-Check -Category 'Node' -Name 'Node.js' -Status $nodeStatus `
            -Detail "$($nodeVer.Output) ($($NodeCmd.Source))" -Action $nodeAction
    } else {
        Add-Check -Category 'Node' -Name 'Node.js' -Status 'WARN' -Detail "Unable to parse version: $($nodeVer.Output)"
    }
} else {
    Add-Check -Category 'Node' -Name 'Node.js' -Status 'MISSING' `
        -Detail 'node not found in PATH' -Action '请安装 Node.js 24 LTS。'
}

if ($NpmCmd) {
    if ($NpmCmd.Source -like '*.cmd' -or $NpmCmd.Source -like '*.bat') {
        $npmVer = Invoke-SafeVersion -FilePath 'cmd.exe' -Arguments @('/c', $NpmCmd.Source, '--version')
    } else {
        $npmVer = Invoke-SafeVersion -FilePath $NpmCmd.Source -Arguments @('--version')
    }
    if ($npmVer.Ok -and $npmVer.Output) {
        Add-Check -Category 'Node' -Name 'npm' -Status 'PASS' `
            -Detail "v$($npmVer.Output) ($($NpmCmd.Source))"
    } else {
        Add-Check -Category 'Node' -Name 'npm' -Status 'WARN' `
            -Detail "Failed to query npm version: $($npmVer.Output) ($($NpmCmd.Source))"
    }
} else {
    Add-Check -Category 'Node' -Name 'npm' -Status 'MISSING' `
        -Detail 'npm not found in PATH' -Action '请安装包含 npm 的 Node.js 24 LTS。'
}

# 4. Rust / Cargo / Toolchain + MSVC vs GNU detection
$CargoCmd = Get-Command cargo -ErrorAction SilentlyContinue
$RustupCmd = Get-Command rustup -ErrorAction SilentlyContinue
if ($CargoCmd) {
    $cargoVer = Invoke-SafeVersion -FilePath $CargoCmd.Source -Arguments @('--version')
    Add-Check -Category 'Rust' -Name 'Cargo' -Status $(if ($cargoVer.Ok) { 'PASS' } else { 'WARN' }) `
        -Detail "$($cargoVer.Output) ($($CargoCmd.Source))"
} else {
    Add-Check -Category 'Rust' -Name 'Cargo' -Status 'MISSING' `
        -Detail 'cargo not found in PATH' -Action 'Install Rust via rustup (https://rustup.rs/).'
}

$HasMsvcCl = $null -ne (Get-Command cl.exe -ErrorAction SilentlyContinue)
$VsWherePath = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
$HasVsCpp = $false
if (-not $HasMsvcCl -and (Test-Path -LiteralPath $VsWherePath)) {
    $vsRes = Invoke-SafeVersion -FilePath $VsWherePath -Arguments @('-latest', '-products', '*', '-requires', 'Microsoft.VisualStudio.Component.VC.Tools.x86.x64', '-property', 'installationPath')
    if ($vsRes.Ok -and $vsRes.Output) {
        $HasVsCpp = $true
    }
}
$GccCmd = Get-Command gcc.exe -ErrorAction SilentlyContinue
$HasGnuGcc = $null -ne $GccCmd

if ($RustupCmd) {
    $tcRes = Invoke-SafeVersion -FilePath $RustupCmd.Source -Arguments @('toolchain', 'list')
    $toolchains = if ($tcRes.FullOut) { ($tcRes.FullOut -split "`r?`n" | Where-Object { $_.Trim() }) } else { @() }
    $hasGnuTc = [bool]($toolchains | Where-Object { $_ -like '*pc-windows-gnu*' })
    $defaultMsvc = [bool]($toolchains | Where-Object { $_ -like '*pc-windows-msvc*default*' })
    $tcSummary = ($toolchains -join '; ')

    if ($HasMsvcCl -or $HasVsCpp) {
        Add-Check -Category 'Rust' -Name 'ABI / Linker (MSVC vs GNU)' -Status 'PASS' `
            -Detail "MSVC C++ toolchain available; rustup: $tcSummary"
    } elseif ($hasGnuTc -and $HasGnuGcc) {
        $abiDetail = "MSVC C++ Build Tools absent; GNU toolchain + gcc ($($GccCmd.Source)) available. rustup: $tcSummary"
        $abiAction = if ($defaultMsvc) {
            "Default toolchain is MSVC without linker. For pure Rust builds/tests run: `$env:RUSTUP_TOOLCHAIN='stable-x86_64-pc-windows-gnu'; `$env:CARGO_TARGET_DIR='$(Join-Path $env:TEMP 'mvm-rust-target')'. For Python PyO3/Maturin wheels use Linux Docker (infra/docker/Dockerfile.python) or install Visual Studio C++ Build Tools."
        } else {
            "GNU toolchain active; for Python PyO3/Maturin CPython ABI compatibility on Windows, prefer Linux Docker (infra/docker/Dockerfile.python) or install MSVC C++ Build Tools."
        }
        Add-Check -Category 'Rust' -Name 'ABI / Linker (MSVC vs GNU)' -Status 'WARN' `
            -Detail $abiDetail -Action $abiAction
    } else {
        Add-Check -Category 'Rust' -Name 'ABI / Linker (MSVC vs GNU)' -Status 'MISSING' `
            -Detail "Neither MSVC C++ Build Tools nor GNU gcc linker detected. rustup: $tcSummary" `
            -Action 'Install Visual Studio C++ Build Tools or MinGW-w64 + stable-x86_64-pc-windows-gnu, or build in infra/docker/Dockerfile.python.'
    }
} else {
    Add-Check -Category 'Rust' -Name 'ABI / Linker (MSVC vs GNU)' -Status 'MISSING' `
        -Detail 'rustup not found in PATH' -Action 'Install rustup to manage Rust toolchains.'
}

# 5. Maturin (optional legacy Stage 0 PyO3 wheel builder; D-086/D-087 targets Rust C ABI cdylib)
$MaturinCmd = Get-Command maturin -ErrorAction SilentlyContinue
$MaturinCandidates = @(
    (Join-Path $RepoRoot '.venv\Scripts\maturin.exe'),
    (Join-Path $RepoRoot 'docs\contracts\validation\.venv\Scripts\maturin.exe')
)
$MaturinPath = if ($MaturinCmd) { $MaturinCmd.Source } else {
    $MaturinCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
}
if ($MaturinPath) {
    $matVer = Invoke-SafeVersion -FilePath $MaturinPath -Arguments @('--version')
    Add-Check -Category 'Rust' -Name 'Maturin (optional PyO3)' -Status $(if ($matVer.Ok) { 'PASS' } else { 'WARN' }) `
        -Detail "$($matVer.Output) ($MaturinPath)"
} else {
    Add-Check -Category 'Rust' -Name 'Maturin (optional PyO3)' -Status 'WARN' `
        -Detail 'maturin not installed (non-blocking: D-086/D-087 uses Rust C ABI cdylib + P/Invoke & ctypes)' `
        -Action 'Optional: only needed if building legacy PyO3 wheels; primary target uses `cargo build --release` cdylib.'
}

# 6. Foundry (forge)
$ForgeCmd = Get-Command forge -ErrorAction SilentlyContinue
if ($ForgeCmd) {
    $forgeVer = Invoke-SafeVersion -FilePath $ForgeCmd.Source -Arguments @('--version')
    Add-Check -Category 'Solidity' -Name 'Foundry (forge)' -Status $(if ($forgeVer.Ok) { 'PASS' } else { 'WARN' }) `
        -Detail "$($forgeVer.Output) ($($ForgeCmd.Source))"
} else {
    Add-Check -Category 'Solidity' -Name 'Foundry (forge)' -Status 'MISSING' `
        -Detail 'forge not found in PATH' `
        -Action 'Install Foundry (https://book.getfoundry.sh/getting-started/installation) or run Foundry via Docker (ghcr.io/foundry-rs/foundry) for packages/contracts/.'
}

# 7. Docker CLI & Daemon
$DockerCmd = Get-Command docker -ErrorAction SilentlyContinue
if ($DockerCmd) {
    $dockerCli = Invoke-SafeVersion -FilePath $DockerCmd.Source -Arguments @('--version')
    Add-Check -Category 'Docker' -Name 'Docker CLI' -Status $(if ($dockerCli.Ok) { 'PASS' } else { 'WARN' }) `
        -Detail "$($dockerCli.Output) ($($DockerCmd.Source))"

    $dockerInfo = Invoke-SafeVersion -FilePath $DockerCmd.Source -Arguments @('info', '--format', '{{.ServerVersion}}')
    if ($dockerInfo.Ok -and $dockerInfo.Output) {
        Add-Check -Category 'Docker' -Name 'Docker daemon' -Status 'PASS' `
            -Detail "Docker Engine $($dockerInfo.Output) reachable"
    } else {
        Add-Check -Category 'Docker' -Name 'Docker daemon' -Status 'WARN' `
            -Detail "Docker daemon not reachable: $($dockerInfo.Output)" `
            -Action 'Start Docker Desktop (or ensure current shell has access to the Docker engine pipe) before running docker compose.'
    }
} else {
    Add-Check -Category 'Docker' -Name 'Docker CLI & daemon' -Status 'MISSING' `
        -Detail 'docker not found in PATH' `
        -Action 'Install Docker Desktop to run infra/docker/docker-compose.dev.yml and Dockerfile.python.'
}

# 8. PostgreSQL (system psql or isolated @embedded-postgres)
$PsqlCmd = Get-Command psql -ErrorAction SilentlyContinue
$EmbeddedPgDir = Join-Path $RepoRoot 'docs\contracts\.native-validation\node_modules\@embedded-postgres'
if ($PsqlCmd) {
    $psqlVer = Invoke-SafeVersion -FilePath $PsqlCmd.Source -Arguments @('--version')
    Add-Check -Category 'Database' -Name 'PostgreSQL CLI (psql)' -Status $(if ($psqlVer.Ok) { 'PASS' } else { 'WARN' }) `
        -Detail "$($psqlVer.Output) ($($PsqlCmd.Source))"
} elseif (Test-Path -LiteralPath $EmbeddedPgDir) {
    Add-Check -Category 'Database' -Name 'PostgreSQL (psql / embedded)' -Status 'PASS' `
        -Detail "System psql absent, but isolated @embedded-postgres is present at docs/contracts/.native-validation" `
        -Action 'Use Docker postgres:16.6-alpine for dev runtime, or run_native_postgres.py for isolated contract checks.'
} else {
    Add-Check -Category 'Database' -Name 'PostgreSQL (psql / embedded)' -Status 'MISSING' `
        -Detail 'Neither system psql nor @embedded-postgres found' `
        -Action 'Use Docker Compose postgres:16.6-alpine or install PostgreSQL 16 client tools.'
}

# 9. Dev-stack TCP port availability (read-only inspection via IPGlobalProperties, with loopback probe fallback)
function Resolve-HostPort {
    param(
        [Parameter(Mandatory)][string]$VariableName,
        [Parameter(Mandatory)][int]$DefaultPort
    )
    $rawValue = [Environment]::GetEnvironmentVariable($VariableName)
    if ([string]::IsNullOrWhiteSpace($rawValue)) { return $DefaultPort }
    $parsedPort = 0
    if ([int]::TryParse($rawValue, [ref]$parsedPort) -and $parsedPort -ge 1 -and $parsedPort -le 65535) {
        return $parsedPort
    }
    Add-Check -Category 'Network' -Name $VariableName -Status 'WARN' `
        -Detail "Invalid $VariableName '$rawValue'; using default $DefaultPort." `
        -Action "Set $VariableName to an integer from 1 through 65535."
    return $DefaultPort
}

$PostgresHostPort = Resolve-HostPort -VariableName 'MVM_POSTGRES_HOST_PORT' -DefaultPort 5432
$MinioApiHostPort = Resolve-HostPort -VariableName 'MVM_MINIO_API_HOST_PORT' -DefaultPort 9000
$MinioConsoleHostPort = Resolve-HostPort -VariableName 'MVM_MINIO_CONSOLE_HOST_PORT' -DefaultPort 9001

$RequiredPorts = @(
    @{ Port = $PostgresHostPort; Service = 'PostgreSQL' }
    @{ Port = $MinioApiHostPort; Service = 'MinIO S3 API' }
    @{ Port = $MinioConsoleHostPort; Service = 'MinIO Console' }
    @{ Port = 8042; Service = 'Orthanc DICOMweb' }
    @{ Port = 7233; Service = 'Temporal gRPC' }
    @{ Port = 8233; Service = 'Temporal UI' }
    @{ Port = 8545; Service = 'Besu JSON-RPC' }
    @{ Port = 8090; Service = 'OIDC Mock' }
    @{ Port = 8443; Service = 'Signer Service' }
    @{ Port = 8000; Service = 'API Service' }
    @{ Port = 3000; Service = 'Web App' }
)

$BusyPorts = @()
$PortProbeMethod = 'IPGlobalProperties'
$PortProbeError = $null
try {
    $ActivePorts = [System.Collections.Generic.HashSet[int]]::new()
    $Listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
    foreach ($ep in $Listeners) {
        [void]$ActivePorts.Add($ep.Port)
    }
    foreach ($entry in $RequiredPorts) {
        if ($ActivePorts.Contains($entry.Port)) {
            $BusyPorts += "$($entry.Port) ($($entry.Service))"
        }
    }
} catch {
    # Fallback when OS/sandbox restricts global TCP table enumeration: probe loopback bind briefly
    $PortProbeMethod = 'loopback-probe'
    try {
        foreach ($entry in $RequiredPorts) {
            $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $entry.Port)
            try {
                $listener.Start()
                $listener.Stop()
            } catch [System.Net.Sockets.SocketException] {
                $BusyPorts += "$($entry.Port) ($($entry.Service))"
            }
        }
    } catch {
        $PortProbeError = $_.Exception.Message
    }
}

if ($PortProbeError) {
    Add-Check -Category 'Network' -Name 'Dev stack ports' -Status 'WARN' `
        -Detail "Could not inspect local TCP ports: $PortProbeError"
} elseif ($BusyPorts.Count -eq 0) {
    Add-Check -Category 'Network' -Name 'Dev stack ports (11 checked)' -Status 'PASS' `
        -Detail "All 11 dev-stack loopback TCP ports are free (via $PortProbeMethod); configured PostgreSQL=$PostgresHostPort, MinIO API=$MinioApiHostPort, MinIO Console=$MinioConsoleHostPort."
} else {
    Add-Check -Category 'Network' -Name 'Dev stack ports (11 checked)' -Status 'WARN' `
        -Detail "Configured PostgreSQL=$PostgresHostPort, MinIO API=$MinioApiHostPort, MinIO Console=$MinioConsoleHostPort. Ports already in use (via $PortProbeMethod): $($BusyPorts -join ', ')" `
        -Action 'Confirm whether an existing stack instance is running or remap conflicting host ports before compose up.'
}

# Output formatted report
Write-Host ''
Write-Host '=== MVM Platform Stage 0 Preflight Readiness Check ===' -ForegroundColor Cyan
Write-Host "Repo Root : $RepoRoot"
Write-Host "Timestamp : $(Get-Date -Format 'yyyy-MM-ddTHH:mm:ssK')"
Write-Host ''

$Results | Format-Table -Property Status, Category, Name, Detail -AutoSize -Wrap

$Actionable = $Results | Where-Object { $_.Action }
if ($Actionable) {
    Write-Host '--- Actionable Guidance ---' -ForegroundColor Yellow
    foreach ($item in $Actionable) {
        Write-Host "[$($item.Status)] $($item.Name): $($item.Action)"
    }
    Write-Host ''
}

$PassCount    = @($Results | Where-Object { $_.Status -eq 'PASS' }).Count
$WarnCount    = @($Results | Where-Object { $_.Status -eq 'WARN' }).Count
$MissingCount = @($Results | Where-Object { $_.Status -eq 'MISSING' }).Count
$FailCount    = @($Results | Where-Object { $_.Status -eq 'FAIL' }).Count

Write-Host "Summary: PASS=$PassCount, WARN=$WarnCount, MISSING=$MissingCount, FAIL=$FailCount" -ForegroundColor Cyan

if ($Strict -and ($MissingCount -gt 0 -or $FailCount -gt 0)) {
    Write-Host 'Strict mode enabled: exiting with code 1 due to missing/failed prerequisites.' -ForegroundColor Red
    exit 1
}

exit 0
