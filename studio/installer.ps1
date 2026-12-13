param([switch]$TestBuild)
$ErrorActionPreference = 'Stop'
$repo = Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $repo
$stage = (Resolve-Path 'dist\studio\Windows').Path
$tmp = (Resolve-Path 'build\studio').Path
$version = (Get-Item -LiteralPath "$stage\Piaojian.exe").VersionInfo.FileVersion -replace '\.0$',''
if ($version -ne '0.5.0') { throw 'Run stage.ps1 first' }
$prefix = Join-Path $repo "dist\studio\Piaojian-$version-Windows-x64"
$setup = "$prefix-Setup.exe"
$portable = "$prefix-Portable.zip"
$webview = Join-Path $tmp 'MicrosoftEdgeWebview2Setup.exe'
$hashWeb = (Get-FileHash -LiteralPath $webview).Hash.ToLowerInvariant()
if ($hashWeb -ne 'aa0d34bc63ae42c4f6164c2ee6ecfdf573004a2d073234ef23394a8d8ada2577') { throw 'Unverified bootstrapper' }
$all = Get-ChildItem -LiteralPath $stage -File -Recurse -Force
if (($all | Where-Object Extension -eq '.onnx').Count -ne 3) { throw 'Models not ready' }
if ($all | Where-Object { $_.Extension -in '.pdf','.csv','.sqlite3','.xlsx','.png','.jpg','.jpeg','.log','.db','.part','.webp','.bmp','.tif','.tiff','.sqlite3-wal','.sqlite3-shm','.portable' -or $_.Name -like '*dzfp*' -or $_.FullName -match 'PiaojianData|\\(library|web|runtime)\\' }) { throw 'Unexpected data in package' }
if (Get-ChildItem -LiteralPath $stage -Force -Recurse -Attributes ReparsePoint) { throw 'Linked file in package' }
"Piaojian desktop $version" | Set-Content -LiteralPath "$stage\Piaojian.install" -Encoding ascii
function Write-FileHashes([bool]$withUninstaller) {
    $out = @('using System.Collections.Generic;', 'static class SetupHashes {',('public const string Microsoft="'+$hashWeb+'";'),'public static readonly Dictionary<string,string> Files=new Dictionary<string,string>{')
    foreach ($file in (Get-ChildItem -LiteralPath $stage -File -Recurse -Force | Sort-Object FullName)) {
        if (!$withUninstaller -and $file.Name -eq 'Uninstall.exe') { continue }
        $rel = $file.FullName.Substring($stage.Length+1)
        $hash = (Get-FileHash -LiteralPath $file.FullName).Hash.ToLowerInvariant()
        $out += '{@"'+$rel+'","'+$hash+'"},'
    }
    $out += '};}'
    $out | Set-Content -LiteralPath "$tmp\Hashes.g.cs" -Encoding utf8BOM
}
function Write-Checksum([string]$file) {
    $hash = (Get-FileHash -LiteralPath $file).Hash.ToLowerInvariant()
    ($hash+'  '+[IO.Path]::GetFileName($file)) | Set-Content -LiteralPath ($file+'.sha256') -Encoding ascii
    Write-Output "$(Split-Path $file -Leaf) $((Get-Item -LiteralPath $file).Length) bytes, $hash"
}
$compiler = "$env:windir\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$common = @('/nologo','/target:winexe','/platform:x64','/optimize+','/utf8output','/codepage:65001',"/win32icon:$PSScriptRoot\app\icon.ico","/win32manifest:$PSScriptRoot\app.manifest",'/r:System.dll','/r:System.Core.dll','/r:System.Windows.Forms.dll','/r:System.Drawing.dll','/r:Microsoft.CSharp.dll',"$PSScriptRoot\InstallSupport.cs","$tmp\Hashes.g.cs")
Write-FileHashes $false
& $compiler "/out:$stage\Uninstall.exe" @common "$PSScriptRoot\Uninstall.cs"
if ($LASTEXITCODE) { throw 'Failed building uninstaller' }
Write-FileHashes $true
$zip = Join-Path $tmp ('assets-'+[Guid]::NewGuid().ToString('N').Substring(0,8)+'.zip')
[IO.Compression.ZipFile]::CreateFromDirectory($stage,$zip,[IO.Compression.CompressionLevel]::Optimal,$false,[Text.Encoding]::UTF8)
$installSources = @('/r:System.IO.Compression.dll',"/resource:$zip,app","/resource:$webview,webview","$PSScriptRoot\WindowsIntegrity.cs","$PSScriptRoot\Deployment.cs","$PSScriptRoot\Setup.cs")
& $compiler "/out:$setup" @common @installSources
if ($LASTEXITCODE) { throw 'Failed building installer' }
Write-Checksum $setup
if ($TestBuild) {
    & $compiler /main:InstallerTests "/out:$tmp\InstallerTests.exe" @common @installSources "$PSScriptRoot\tests\InstallerTests.cs"
    if ($LASTEXITCODE) { throw 'Failed building installer tests' }
}
# Only package the program files from the verified application payload.
$partial = $portable + '.' + [Guid]::NewGuid().ToString('N') + '.part'
$bundle = [IO.Compression.ZipFile]::Open($partial, [IO.Compression.ZipArchiveMode]::Create, [Text.Encoding]::UTF8)
try {
    foreach ($file in (Get-ChildItem -LiteralPath $stage -File -Recurse -Force | Sort-Object FullName)) {
        $rel = $file.FullName.Substring($stage.Length+1).Replace('\','/')
        if ($rel -in 'Piaojian.install','Uninstall.exe') { continue }
        [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($bundle,$file.FullName,"Piaojian/$rel",[IO.Compression.CompressionLevel]::Optimal)
    }
    $marker = $bundle.CreateEntry('Piaojian/Piaojian.portable')
    $writer = [IO.StreamWriter]::new($marker.Open())
    try { $writer.WriteLine("Piaojian portable $version") } finally { $writer.Dispose() }
    [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($bundle,"$PSScriptRoot\Portable.txt",'Piaojian/使用说明.txt')
} finally { $bundle.Dispose() }
[IO.File]::Move($partial,$portable,$true)
Write-Checksum $portable
