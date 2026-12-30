#Requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string] $Directory,
    [ValidateRange(1,16)][int] $Workers=2
)

$ErrorActionPreference = 'Stop'
$destination = [IO.Path]::GetFullPath($Directory)
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
if (-not $IsWindows -or -not [Environment]::Is64BitOperatingSystem) { throw '此入口面向 Windows x64。' }
if ($destination -eq [IO.Path]::GetPathRoot($destination) -or $destination -eq $repo -or
    $destination.StartsWith($repo + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw '请在仓库外指定专用工具目录。'
}
[void](New-Item -ItemType Directory -Force -Path $destination)
if ((Get-Item -LiteralPath $destination).Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
    throw '工具目录不能是重解析点。'
}
$dockerfile = Get-Content -Encoding utf8 -Raw -LiteralPath (Join-Path $repo 'infra/docker/minio/Dockerfile')
$version = [ordered]@{
    mc = [regex]::Match($dockerfile,'ARG MC_COMMIT=([0-9a-f]{40})').Groups[1].Value
    minio = [regex]::Match($dockerfile,'ARG MINIO_COMMIT=([0-9a-f]{40})').Groups[1].Value
    temporal = '956fa894aeadb1b4697efa33d41fe0eaa71878c1'
}

function Get-MedProvenanceGoSource {
    param([string]$Module,[string]$Revision)
    if ($Revision -notmatch '^[0-9a-f]{40}$') { throw '必须固定完整源码提交。' }
    $source = & go mod download -json "$Module@$Revision" | ConvertFrom-Json
    if ($LASTEXITCODE -or $source.Origin.Hash -ne $Revision -or -not $source.Sum -or
        -not (Test-Path -LiteralPath $source.Dir -PathType Container)) {
        throw "$Module 源码身份或模块校验失败。"
    }
    return $source.Dir
}

$previous = @{}
foreach ($key in 'GOMAXPROCS','CGO_ENABLED','GOTOOLCHAIN','GOTMPDIR','TEMP','TMP') {
    $previous[$key] = [Environment]::GetEnvironmentVariable($key,'Process')
}
Push-Location -LiteralPath $destination
try {
    $env:GOMAXPROCS = "$Workers"
    $env:GOTOOLCHAIN = 'local'
    $env:GOTMPDIR = $env:TEMP = $env:TMP = $destination
    foreach ($name in $version.Keys) {
        $file = Join-Path $destination "$name.exe"
        if (Test-Path -LiteralPath $file) { throw "$name 已存在，请使用新目录以免覆盖。" }
        if ($name -eq 'temporal') {
            $env:CGO_ENABLED='1'
            $cli=Get-MedProvenanceGoSource 'github.com/temporalio/cli' $version[$name]
            $ext=Get-MedProvenanceGoSource 'github.com/temporalio/cli/cliext' $version[$name]
            $location=Join-Path $destination 'temporal-cli-src'
            if (Test-Path -LiteralPath $location) { throw '源码位置已存在。' }
            Copy-Item -LiteralPath $cli -Destination $location -Recurse
            Copy-Item -LiteralPath $ext -Destination (Join-Path $location 'cliext') -Recurse
            $target='./cmd/temporal'
        } else {
            $env:CGO_ENABLED='0'
            $location=Get-MedProvenanceGoSource "github.com/minio/$name" $version[$name]
            $target='.'
        }
        Push-Location -LiteralPath $location
        try {
            & go build -mod=readonly -trimpath -tags netgo -ldflags '-s -w' -o $file $target
            if ($LASTEXITCODE) { throw "$name 编译失败。" }
            Write-Host "$name SHA-256 $((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash)"
        } finally {
            Pop-Location
        }
    }
} finally {
    foreach ($key in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($key,$previous[$key],'Process')
    }
    Pop-Location
}
