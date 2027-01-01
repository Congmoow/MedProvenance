#Requires -Version 7.0
[CmdletBinding()]
param(
    [switch] $LocalSamples,
    [string] $Screenshots
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$testRoot = Join-Path $repo 'tests/MedProvenance.Integration.Tests'
$python = Join-Path $repo '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw '请先准备项目虚拟环境。' }
$npm = (Get-Command npm.cmd -ErrorAction Stop).Source
$target = if ($Screenshots) { [IO.Path]::GetFullPath($Screenshots) }

function Invoke-MedProvenanceStage1B {
    param([string] $Name, [string[]] $Options = @())
    Write-Host "运行 $Name"
    & $python -I -B -X utf8 (Join-Path $testRoot "run_$Name.py") @Options
    if ($LASTEXITCODE -ne 0) { throw "$Name 验收失败，退出码 $LASTEXITCODE" }
}

Push-Location -LiteralPath $repo
try {
    & dotnet build MedProvenance.sln -c Release --nologo
    if ($LASTEXITCODE) { throw 'Release 构建失败。' }
    Invoke-MedProvenanceStage1B -Name routes
    Push-Location -LiteralPath 'apps/web'
    try {
        foreach ($task in 'typecheck','lint','build') {
            & $npm run $task
            if ($LASTEXITCODE) { throw "Web $task 失败。" }
        }
    } finally {
        Pop-Location
    }
    foreach ($task in 'b1','b2','abandon','nonce_recovery','reconcile','qc','nifti','viewer','volume','retained','b4','b5','b6','web') {
        $params = @()
        if ($task -eq 'b4' -and $LocalSamples) { $params += '--lidc' }
        if ($task -eq 'nifti') { $params += '--chain' }
        if ($task -eq 'volume' -and !$target) { $params += '--pair' }
        if ($target -and $task -in 'nifti','volume','retained') {
            $params += '--output', (Join-Path $target $task)
        }
        if ($task -eq 'web') {
            $params += '--chain'
            if ($target) { $params += '--output', $target }
        }
        Invoke-MedProvenanceStage1B -Name $task -Options $params
    }
    Write-Host "1B 验收通过。本地重复文件检查 $($LocalSamples.IsPresent)。"
} finally {
    Pop-Location
}
