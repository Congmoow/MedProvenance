#Requires -Version 7.0
<#
从干净检出构建当前用户范围的 Windows x64 桌面包。
输出目录必须是仓库外的新位置。脚本只解包校验，不执行安装。
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$OutputDirectory,
    [Parameter(Mandatory)][string]$Wix,
    [ValidatePattern('^\d+\.\d+\.\d+$')][string]$Version = '1.0.0'
)
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
if (!$IsWindows -or ![Environment]::Is64BitOperatingSystem) { throw '安装包需在 Windows x64 上制作。' }
$root = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$rootInfo = Get-Item -LiteralPath $root -Force
if ($rootInfo.LinkType) { $root = $rootInfo.ResolveLinkTarget($true).FullName }
$tool = (Resolve-Path -LiteralPath $Wix).Path
if ((& $tool --version) -notmatch '^5\.0\.2(\+|$)') { throw '请使用本轮核对的 WiX 5.0.2。' }
$base = [IO.Path]::GetFullPath($OutputDirectory)
if ($base -eq $root -or $base.StartsWith($root+'\',[StringComparison]::OrdinalIgnoreCase) -or
    (Test-Path -LiteralPath $base)) { throw '请使用仓库外的全新输出目录。' }
$parent = [IO.DirectoryInfo]::new($base).Parent
while ($parent) {
    if ($parent.Exists -and $parent.Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
        throw '输出位置不能经过其他联接。'
    }
    $parent = $parent.Parent
}
if (git -C $root status --porcelain) { throw '请先核对工作区差异，从干净检出制作安装包。' }
$revision = git -C $root rev-parse HEAD
$work = Join-Path $base 'build'
$payload = Join-Path $work 'payload'
$release = Join-Path $base 'release'
$check = Join-Path $work 'extracted'
foreach ($directory in @($payload,$release,$check)) { [void][IO.Directory]::CreateDirectory($directory) }
$utf8 = [Text.UTF8Encoding]::new($false)
$stem = "MedProvenance-$Version-win-x64"
$msi = Join-Path $release "$stem.msi"
$archive = Join-Path $release "$stem.zip"
$oldTemp = $env:TEMP
$oldTmp = $env:TMP
Push-Location -LiteralPath $root
try {
    $env:TEMP = $env:TMP = $work
    dotnet publish apps/desktop/MedProvenance.Desktop/MedProvenance.Desktop.csproj -c Release `
        -r win-x64 --self-contained true --output $payload --nologo -m:2 `
        -p:DebugType=none -p:DebugSymbols=false "-p:Version=$Version"
    $cargo = if ($env:CARGO_TARGET_DIR) { [IO.Path]::GetFullPath($env:CARGO_TARGET_DIR) } else { Join-Path $work 'target' }
    cargo build --release --locked --manifest-path crates/hash-engine/Cargo.toml --target-dir $cargo
    Copy-Item -LiteralPath (Join-Path $cargo 'release/mvm_hash_engine.dll') -Destination $payload
    Copy-Item -LiteralPath (Join-Path $root 'LICENSE') -Destination (Join-Path $payload 'LICENSE.txt')
    $index = Get-Content -Raw -Encoding utf8 -LiteralPath (Join-Path $payload 'MedProvenance.Desktop.deps.json') |
        ConvertFrom-Json -AsHashtable
    $packages = if ($env:NUGET_PACKAGES) { $env:NUGET_PACKAGES } else { Join-Path $HOME '.nuget/packages' }
    $runtime = ($index.libraries.Keys | Where-Object { $_ -like 'runtimepack.Microsoft.NETCore.App.Runtime.win-x64/*' })
    $runtimeFolder = Join-Path $packages $runtime.Substring('runtimepack.'.Length).ToLowerInvariant()
    foreach ($name in @('LICENSE.TXT','THIRD-PARTY-NOTICES.TXT')) {
        Copy-Item -LiteralPath (Join-Path $runtimeFolder $name) -Destination (Join-Path $payload "dotnet-$name")
    }
    $notices = @("MedProvenance $Version", "Git $revision", 'NuGet 运行依赖')
    foreach ($identity in ($index.libraries.Keys | Sort-Object)) {
        if ($index.libraries[$identity].type -ne 'package') { continue }
        $notices += "https://www.nuget.org/packages/$identity"
    }
    $notices += 'Rust 运行依赖'
    $notices += @(cargo tree --manifest-path crates/hash-engine/Cargo.toml --locked --prefix none `
        --edges normal --format '{p}  {l}' | Where-Object { $_ -notmatch '^mvm-hash-engine ' } | Sort-Object -Unique)
    [IO.File]::WriteAllLines((Join-Path $payload 'DEPENDENCIES.txt'),[string[]]$notices,$utf8)

    # 每个文件有独立稳定的组件标识和当前用户注册表键，解包后按同一映射核实全部文件。
    $items = @(Get-ChildItem -LiteralPath $payload -Force | Sort-Object Name)
    $ns = 'http://wixtoolset.org/schemas/v4/wxs'
    $componentList = Join-Path $work 'Files.wxs'
    $xml = [Xml.XmlWriter]::Create($componentList,[Xml.XmlWriterSettings]@{ Encoding=$utf8; Indent=$true })
    $bindings = @{}
    try {
        $xml.WriteStartElement('Wix',$ns)
        $xml.WriteStartElement('Fragment',$ns)
        $xml.WriteStartElement('ComponentGroup',$ns)
        $xml.WriteAttributeString('Id','Payload')
        $xml.WriteAttributeString('Directory','INSTALLFOLDER')
        foreach ($item in $items) {
            if ($item.PSIsContainer -or $item.LinkType -or $item.Extension -notin '.dll','.exe','.json','.txt') {
                throw '检测到不属于预期运行包的项目。'
            }
            $key = 'MedProvenance/Desktop/win-x64/' + $item.Name.ToLowerInvariant()
            $id = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($utf8.GetBytes($key))).Substring(0,32)
            $bindings.Add("f$id",$item)
            $xml.WriteStartElement('Component',$ns)
            $xml.WriteAttributeString('Id',"c$id")
            $xml.WriteAttributeString('Guid',[Guid]::ParseExact($id,'N').ToString('D'))
            $xml.WriteStartElement('File',$ns)
            $xml.WriteAttributeString('Id',"f$id")
            $xml.WriteAttributeString('Source',$item.FullName)
            $xml.WriteEndElement()
            $xml.WriteStartElement('RegistryValue',$ns)
            $xml.WriteAttributeString('Root','HKCU')
            $xml.WriteAttributeString('Key','Software\MedProvenance\Desktop\Files')
            $xml.WriteAttributeString('Name',$id)
            $xml.WriteAttributeString('Type','integer')
            $xml.WriteAttributeString('Value','1')
            $xml.WriteAttributeString('KeyPath','yes')
            $xml.WriteEndElement()
            $xml.WriteEndElement()
        }
        $xml.WriteEndElement()
        $xml.WriteEndElement()
        $xml.WriteEndElement()
    } finally { $xml.Dispose() }
    & $tool build -arch x64 -d "ProductVersion=$Version" -intermediatefolder $work `
        -pdbtype none -out $msi infra/installer/MedProvenance.wxs $componentList
    $expanded = Join-Path $work 'wix-export'
    & $tool msi decompile $msi -x $expanded -out (Join-Path $work 'check.wxs')
    $files = @(Get-ChildItem -LiteralPath $expanded -File -Recurse -Force)
    if ($files.Count -ne $bindings.Count) { throw '安装包的解包数量不同。' }
    foreach ($file in $files) {
        $source = $bindings[$file.Name]
        if (!$source -or (Get-FileHash -LiteralPath $source.FullName).Hash -ne
            (Get-FileHash -LiteralPath $file.FullName).Hash) { throw '安装包文件比对失败。' }
        Copy-Item -LiteralPath $file.FullName -Destination (Join-Path $check $source.Name)
        $bindings.Remove($file.Name)
    }
    if ($bindings.Count -ne 0) { throw '解包存在缺失文件。' }
    $probe = Start-Process -FilePath (Join-Path $check 'MedProvenance.Desktop.exe') -ArgumentList '--check-install' `
        -PassThru -WorkingDirectory $check -WindowStyle Hidden
    if (!$probe.WaitForExit(60000) -or $probe.ExitCode -ne 0) { throw "解包启动检查失败 $($probe.ExitCode)" }
    [IO.Compression.ZipFile]::CreateFromDirectory($check,$archive)
    $sums = foreach ($artifact in @($msi,$archive)) {
        (Get-FileHash -LiteralPath $artifact).Hash.ToLowerInvariant() + '  ' + [IO.Path]::GetFileName($artifact)
    }
    [IO.File]::WriteAllLines((Join-Path $release 'SHA256SUMS.txt'),[string[]]$sums,$utf8)
    Write-Host "安装包和便携版已完成，解包文件核对 $($files.Count) 项，启动自检通过。"
    Write-Host $release
} finally {
    Pop-Location
    $env:TEMP = $oldTemp
    $env:TMP = $oldTmp
}
