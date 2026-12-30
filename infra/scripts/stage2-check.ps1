#Requires -Version 7.0
[CmdletBinding()]
param([string] $TargetDir)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$python = Join-Path $repo '.venv/Scripts/python.exe'
$previousEngine = $env:MVM_HASH_ENGINE
$previousLibrary = $env:MVM_HASH_LIBRARY
if (-not $TargetDir) { $TargetDir = Join-Path $repo 'crates/hash-engine/target' }
$TargetDir = [IO.Path]::GetFullPath($TargetDir)

function Invoke-MedProvenanceStage2Check {
    param([string] $File, [string[]] $Options)
    & $File @Options
    if ($LASTEXITCODE -ne 0) { throw "$File $($Options[0]) 检查失败，退出码 $LASTEXITCODE" }
}

Push-Location -LiteralPath $repo
try {
    $crate = @('--manifest-path', 'crates/hash-engine/Cargo.toml')
    $options = @('--locked', '--release', '--target-dir', $TargetDir) + $crate
    Invoke-MedProvenanceStage2Check cargo (@('fmt') + $crate + @('--', '--check'))
    Invoke-MedProvenanceStage2Check cargo (@('clippy') + $options + @('--all-targets', '--', '-D', 'warnings'))
    foreach ($job in 'test','build') { Invoke-MedProvenanceStage2Check cargo (@($job) + $options) }

    $name = if ($IsWindows) { 'mvm_hash_engine.dll' } elseif ($IsMacOS) { 'libmvm_hash_engine.dylib' } else { 'libmvm_hash_engine.so' }
    $env:MVM_HASH_LIBRARY = (Resolve-Path -LiteralPath (Join-Path $TargetDir "release/$name")).Path
    $env:MVM_HASH_ENGINE = 'native'
    Invoke-MedProvenanceStage2Check dotnet @('build', 'MedProvenance.sln', '-c', 'Release', '-v:q')
    Invoke-MedProvenanceStage2Check dotnet @('test', 'MedProvenance.sln', '-c', 'Release', '--no-build')
    $flags = @('-I', '-B', '-X', 'utf8')
    Invoke-MedProvenanceStage2Check $python ($flags + @('-m', 'pytest', '-p', 'no:cacheprovider', 'packages/sdk-python/tests'))
    foreach ($mode in 'managed','native') {
        $env:MVM_HASH_ENGINE = $mode
        Invoke-MedProvenanceStage2Check dotnet @('run', '--file', 'tests/scale/proof_sizes.cs', '-c', 'Release')
    }
    foreach ($job in 'c2','c3') {
        Invoke-MedProvenanceStage2Check $python ($flags + @("tests/MedProvenance.Integration.Tests/run_$job.py"))
    }
    Invoke-MedProvenanceStage2Check $python ($flags + @('tests/MedProvenance.Integration.Tests/run_c3.py','--managed'))
    Write-Host 'Stage 2 校验、分片复用和缓存验收通过。'
} finally {
    $env:MVM_HASH_ENGINE = $previousEngine
    $env:MVM_HASH_LIBRARY = $previousLibrary
    Pop-Location
}
