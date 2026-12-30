#Requires -Version 7.0
[CmdletBinding()]
param(
    [switch] $LocalSamples,
    [switch] $LargeUpload
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$testRoot = Join-Path $repo 'tests/MedProvenance.Integration.Tests'
$python = Join-Path $repo '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw '请先按 README 准备 .venv。' }

function Invoke-MedProvenanceLiveCheck {
    param([string] $Script, [string[]] $Options = @())
    Write-Host "运行 $Script"
    & $python -I -B -X utf8 $Script @Options
    if ($LASTEXITCODE -ne 0) { throw "$Script 验收失败，退出码 $LASTEXITCODE" }
}

Push-Location -LiteralPath $repo
try {
    & dotnet build MedProvenance.sln --configuration Release --nologo
    if ($LASTEXITCODE -ne 0) { throw 'Release 构建失败。' }
    & dotnet test MedProvenance.sln --configuration Release --no-build --nologo
    if ($LASTEXITCODE -ne 0) { throw '工程测试失败。' }

    $extra = @()
    if ($LocalSamples) { $extra += '--lidc' }
    if ($LargeUpload) { $extra += '--large' }
    foreach ($step in 'a1','a2','a3','a4','a5','a6','a7','a8','desktop','acceptance') {
        $file = Join-Path $testRoot "run_$step.py"
        if ($step -eq 'a3') {
            Invoke-MedProvenanceLiveCheck -Script $file -Options $extra
        } else {
            Invoke-MedProvenanceLiveCheck -Script $file
        }
    }
    if ($LocalSamples) {
        Invoke-MedProvenanceLiveCheck -Script (Join-Path $repo 'tests/imaging/run_samples.py')
    }
    Write-Host "1A 验收通过。真实样本 $($LocalSamples.IsPresent)，512 MiB 上传 $($LargeUpload.IsPresent)。"
} finally {
    Pop-Location
}
