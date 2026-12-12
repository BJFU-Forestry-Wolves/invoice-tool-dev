$ErrorActionPreference='Stop'
$repo=Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $repo
$stage=(Resolve-Path 'dist\studio\Windows').Path
$tmp=(Resolve-Path 'build\studio').Path
$setup=Join-Path $repo 'dist\studio\Piaojian-0.3.1-Windows-x64-Setup.exe'
$webview=Join-Path $tmp 'MicrosoftEdgeWebview2Setup.exe'
$hashWeb=(Get-FileHash -LiteralPath $webview).Hash.ToLowerInvariant()
if($hashWeb -ne 'aa0d34bc63ae42c4f6164c2ee6ecfdf573004a2d073234ef23394a8d8ada2577'){throw 'Unverified WebView2 bootstrapper'}
$all=Get-ChildItem -LiteralPath $stage -File -Recurse -Force
if(($all|Where-Object Extension -eq '.onnx').Count -ne 3){throw 'Models not ready'}
if($all|Where-Object { $_.Extension -in '.pdf','.csv','.sqlite3','.xlsx','.png','.jpg','.jpeg','.log','.db','.part' -or $_.Name -like '*dzfp*' -or $_.FullName -match 'PiaojianData|\\(library|web|runtime)\\' }){throw 'Unexpected data in installer'}
'Piaojian desktop 0.3.1' | Set-Content -LiteralPath "$stage\Piaojian.install" -Encoding ascii
function Write-FileHashes([bool]$withUninstaller){
 $out=@('using System.Collections.Generic;', 'static class SetupHashes {',('public const string Microsoft="'+$hashWeb+'";'),'public static readonly Dictionary<string,string> Files=new Dictionary<string,string>{')
 foreach($f in (Get-ChildItem -LiteralPath $stage -File -Recurse -Force | Sort-Object FullName)){
   if(!$withUninstaller -and $f.Name -eq 'Uninstall.exe'){continue}
   $rel=$f.FullName.Substring($stage.Length+1); $hash=(Get-FileHash -LiteralPath $f.FullName).Hash.ToLowerInvariant()
   $out+='{@"'+$rel+'","'+$hash+'"},'
 }
 $out+='};}'; $out | Set-Content -LiteralPath "$tmp\Hashes.g.cs" -Encoding utf8BOM
}
$compiler="$env:windir\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
$common=@('/nologo','/target:winexe','/platform:x64','/optimize+','/utf8output','/codepage:65001',"/win32icon:$PSScriptRoot\app\icon.ico","/win32manifest:$PSScriptRoot\app.manifest",'/r:System.dll','/r:System.Core.dll','/r:System.Windows.Forms.dll','/r:System.Drawing.dll','/r:Microsoft.CSharp.dll')
Write-FileHashes $false
& $compiler @common "/out:$stage\Uninstall.exe" "$PSScriptRoot\Uninstall.cs" "$tmp\Hashes.g.cs"
if($LASTEXITCODE){throw 'Failed building uninstaller'}
Write-FileHashes $true
$zip=Join-Path $tmp ('assets-'+[Guid]::NewGuid().ToString('N').Substring(0,8)+'.zip')
[IO.Compression.ZipFile]::CreateFromDirectory($stage,$zip,[IO.Compression.CompressionLevel]::Optimal,$false,[Text.Encoding]::UTF8)
& $compiler @common /r:System.IO.Compression.dll "/out:$setup" "/resource:$zip,app" "/resource:$webview,webview" "$PSScriptRoot\Setup.cs" "$tmp\Hashes.g.cs"
if($LASTEXITCODE){throw 'Failed building installer'}
$hash=(Get-FileHash -LiteralPath $setup).Hash.ToLowerInvariant()
($hash+'  '+[IO.Path]::GetFileName($setup)) | Set-Content -LiteralPath ($setup+'.sha256') -Encoding ascii
Write-Output "$((Get-Item -LiteralPath $setup).Length) bytes, $hash"
