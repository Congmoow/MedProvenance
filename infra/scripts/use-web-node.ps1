#Requires -Version 7.0
# 仅调整调用进程的 PATH。未设置项目工具目录时沿用当前环境。
[CmdletBinding()]
param([string]$NodeHome = $env:MVM_NODE_HOME)

$ErrorActionPreference = 'Stop'
$local = Join-Path $PSScriptRoot '../../apps/web/.node-home.local'
if (!$NodeHome -and (Test-Path -LiteralPath $local -PathType Leaf)) {
    $NodeHome = (Get-Content -LiteralPath $local -Raw -Encoding utf8).Trim()
}
if (!$NodeHome) { return }
if (![IO.Path]::IsPathFullyQualified($NodeHome) -or $NodeHome.Contains([IO.Path]::PathSeparator)) {
    throw 'Node 工具目录应为单个绝对路径。'
}
$directory = (Resolve-Path -LiteralPath $NodeHome).Path
$node = Join-Path $directory $(if ($IsWindows) { 'node.exe' } else { 'node' })
$npm = Join-Path $directory $(if ($IsWindows) { 'npm.cmd' } else { 'npm' })
if (!(Test-Path -LiteralPath $node -PathType Leaf) -or !(Test-Path -LiteralPath $npm -PathType Leaf)) {
    throw '指定的项目工具目录缺少 node 或 npm。'
}
$version = & $node --version
if ($LASTEXITCODE -ne 0 -or $version -notmatch '^v(\d+)\.(\d+)\.') { throw '无法核实 Node 版本。' }
$major = [int]$Matches[1]
$minor = [int]$Matches[2]
if ($major -lt 24 -and !($major -eq 22 -and $minor -ge 18)) { throw '项目需要 Node 24 LTS 或 22.18 以上的 22.x。' }
$env:PATH = $directory + [IO.Path]::PathSeparator + $env:PATH
Write-Host "本次运行选用项目 Node $version"
