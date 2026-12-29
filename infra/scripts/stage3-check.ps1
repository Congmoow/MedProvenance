#Requires -Version 7.0
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string] $OutputDirectory,
    [string] $TargetDir,
    [string] $Python,
    [switch] $Pilot,
    [switch] $Defense,
    [switch] $Mirror,
    [switch] $LocalSamples,
    [string] $Datasets,
    [switch] $NoBuild
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
if (-not $Python) { $Python = Join-Path $repo '.venv/Scripts/python.exe' }
if (-not $TargetDir) { $TargetDir = Join-Path $repo 'crates/hash-engine/target' }
$Python = (Resolve-Path -LiteralPath $Python).Path
$target = [IO.Path]::GetFullPath($TargetDir)
$dest = [IO.Path]::GetFullPath($OutputDirectory)
if ($dest -eq $repo -or $dest -eq [IO.Path]::GetPathRoot($dest) -or
    $dest.StartsWith($repo + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw '请在仓库外提供独立的实验输出目录。'
}
$flags = @('-I','-B','-X','utf8')
$study = 'experiments/stage3'
$sampleOptions = @()
if ($Datasets) {
    if (-not ($Pilot -and $LocalSamples)) { throw '-Datasets 仅用于 -Pilot -LocalSamples。' }
    if (-not [IO.Path]::IsPathFullyQualified($Datasets)) { throw '请使用只读来源的绝对路径。' }
    $source = (Resolve-Path -LiteralPath $Datasets).Path
    if (-not (Test-Path -LiteralPath $source -PathType Container)) { throw '本地来源应为目录。' }
    $sampleOptions = @('--datasets', $source)
}
$original = @{}
foreach ($key in 'TEMP','TMP','MVM_HASH_ENGINE','MVM_HASH_LIBRARY') {
    $original[$key] = [Environment]::GetEnvironmentVariable($key,'Process')
}

function Invoke-MedProvenanceStudyCheck {
    param([string] $Program, [string[]] $Options)
    & $Program @Options
    if ($LASTEXITCODE) { throw "Stage 3 检查失败，程序 $Program，退出码 $LASTEXITCODE" }
}

function Invoke-MedProvenanceStudy {
    param([string] $Name, [string[]] $Options = @())
    Write-Host "正在检查 $Name"
    Invoke-MedProvenanceStudyCheck $Python ($flags + @("$study/$Name.py","--output",$dest) + $Options)
}

Push-Location -LiteralPath $repo
try {
    if ($Pilot -and $LocalSamples) {
        # 先检查实际路径，避免构建或试跑把文件写入原始样本目录。
        Invoke-MedProvenanceStudy 'common' $sampleOptions
    }
    [void](New-Item -ItemType Directory -Force -Path $dest)
    $env:TEMP = $env:TMP = $dest
    if (-not $NoBuild) {
        $crate = @('--manifest-path', 'crates/hash-engine/Cargo.toml','--target-dir',$target,'--locked','--release')
        foreach ($job in 'test','build') {
            Invoke-MedProvenanceStudyCheck cargo (@($job) + $crate)
        }
        foreach ($project in 'MedProvenance.sln',"$study/Measure","$study/Versions","$study/Competition") {
            Invoke-MedProvenanceStudyCheck dotnet @('build',$project,'--nologo','-c','Release','-v:q')
        }
    }
    $env:MVM_HASH_LIBRARY = (Resolve-Path -LiteralPath (Join-Path $target 'release/mvm_hash_engine.dll')).Path
    $env:MVM_HASH_ENGINE = 'native'
    Invoke-MedProvenanceStudyCheck dotnet @('test','MedProvenance.sln','--no-build','-c','Release')
    Invoke-MedProvenanceStudyCheck $Python ($flags + @('-m','ruff','format','--check',$study,
        'packages/sdk-python/src','packages/sdk-python/tests'))
    Invoke-MedProvenanceStudyCheck $Python ($flags + @('-m','ruff','check',$study,'packages/sdk-python'))
    Invoke-MedProvenanceStudyCheck $Python ($flags + @('-m','mypy','--ignore-missing-imports',
        '--cache-dir',(Join-Path $dest 'mypy'),'packages/sdk-python/src'))
    Invoke-MedProvenanceStudyCheck $Python ($flags + @('-m','pytest','-q','-p','no:cacheprovider',
        "$study/tests",'packages/sdk-python/tests'))
    Invoke-MedProvenanceStudyCheck node @('--check',"$study/monitor.mjs")
    Invoke-MedProvenanceStudyCheck node @('--check','apps/web/tests/volume.mjs')
    Invoke-MedProvenanceStudyCheck docker @('compose','-f','infra/docker/docker-compose.dev.yml',
        '-f','infra/docker/docker-compose.research.yml','--profile','monitoring','config','--quiet')
    if ($Pilot) {
        foreach ($job in 'versions','e1d','competition','widths','e1e','e4','e4b','online') {
            Invoke-MedProvenanceStudy $job @('--pilot')
        }
        if ($LocalSamples) {
            Invoke-MedProvenanceStudy 'e3' (@('--pilot') + $sampleOptions)
            Invoke-MedProvenanceStudy 'real_read' (@('--pilot') + $sampleOptions)
        }
    }
    if ($Defense) {
        foreach ($job in 'desktop','qc','viewer') {
            Invoke-MedProvenanceStudyCheck $Python ($flags + @("tests/MedProvenance.Integration.Tests/run_$job.py"))
        }
        Invoke-MedProvenanceStudyCheck $Python ($flags + @('tests/MedProvenance.Integration.Tests/run_review.py',
            '--output',(Join-Path $dest 'portal')))
        Invoke-MedProvenanceStudyCheck $Python ($flags + @('tests/MedProvenance.Integration.Tests/run_volume.py',
            '--output',(Join-Path $dest 'portal')))
        Invoke-MedProvenanceStudy 'defense'
        Invoke-MedProvenanceStudy 'evidence_controls'
        Invoke-MedProvenanceStudyCheck $Python ($flags + @('tests/MedProvenance.Integration.Tests/run_sdk.py'))
        Invoke-MedProvenanceStudyCheck $Python ($flags + @('tests/MedProvenance.Integration.Tests/run_web.py',
            '--chain','--output',(Join-Path $dest 'portal')))
        $mode = if ($Mirror) { 'mirror' } else { 'pinned' }
        Invoke-MedProvenanceStudy 'monitor' @('--mode',$mode)
    }
    Write-Host 'Stage 3 所选检查已通过。'
} finally {
    foreach ($key in $original.Keys) {
        [Environment]::SetEnvironmentVariable($key,$original[$key],'Process')
    }
    Pop-Location
}
