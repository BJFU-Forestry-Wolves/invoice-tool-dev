param([switch]$TestBuild,[switch]$SkipEngine)
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $root
$wv=Join-Path $root 'build\studio\webview2'
$dest=Join-Path $root 'dist\studio\Windows'
$exe='Piaojian.exe';$opts=@()
if($TestBuild){$dest=Join-Path $root 'build\studio\ui-check';$opts=@('/define:TEST',"$PSScriptRoot\tests\UiTest.cs")}
[IO.Directory]::CreateDirectory("$dest\ui") | Out-Null
foreach($file in 'index.html','theme.js','theme.css','review.js','bridge.js','ui.js','icons.js','style.css','tray.svg','logo.svg','Lucide-LICENSE.txt'){
 Copy-Item -LiteralPath "$PSScriptRoot\app\$file" -Destination "$dest\ui" -Force
}
$themes=foreach($id in 'classic','graphite'){
  $t=Get-Content -LiteralPath "$PSScriptRoot/app/themes/$id.json" -Raw -Encoding utf8 | ConvertFrom-Json
  if($t.id -ne $id -or $t.schemaVersion -ne 1){throw 'Invalid palette'}
  $t
}
$palette=ConvertTo-Json -InputObject $themes -Depth 5 -Compress
[IO.File]::WriteAllText("$dest/ui/palettes.js","window.piaojianPalettes=$palette;")
foreach($file in 'Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.WinForms.dll'){
 Copy-Item -LiteralPath "$wv\lib\net462\$file" -Destination $dest -Force
}
Copy-Item -LiteralPath "$wv\runtimes\win-x64\native\WebView2Loader.dll" -Destination $dest -Force
Copy-Item -LiteralPath "$wv\LICENSE.txt" -Destination "$dest\WebView2-LICENSE.txt" -Force
Copy-Item -LiteralPath "$wv\NOTICE.txt" -Destination "$dest\WebView2-NOTICE.txt" -Force
Copy-Item -LiteralPath "$root\LICENSE" -Destination "$dest\Invoice-Tool-LICENSE.txt" -Force
Copy-Item -LiteralPath "$PSScriptRoot\Notices.txt" -Destination $dest -Force
if(!$SkipEngine){Copy-Item -LiteralPath "$root\build\studio\frozen\InvoiceEngine" -Destination $dest -Recurse -Force}
Copy-Item -LiteralPath "$root\build\studio\engine\Lib\site-packages\openpyxl-3.1.5.dist-info\LICENCE.rst" -Destination "$dest\InvoiceEngine\licenses\openpyxl-LICENCE.rst" -Force
Copy-Item -LiteralPath "$root\build\studio\frozen\InvoiceEngine\licenses\flatbuffers\flatbuffers-25.9.23.dist-info\LICENSE" -Destination "$dest\InvoiceEngine\licenses\Apache-2.0.txt" -Force
$csc="$env:windir\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $csc /nologo /target:winexe /platform:x64 /optimize+ /utf8output /codepage:65001 "/win32icon:$PSScriptRoot\app\icon.ico" "/win32manifest:$PSScriptRoot\app.manifest" "/out:$dest\$exe" /r:System.dll /r:System.Core.dll /r:System.Web.Extensions.dll /r:System.Windows.Forms.dll /r:System.Drawing.dll "/r:$dest\Microsoft.Web.WebView2.Core.dll" "/r:$dest\Microsoft.Web.WebView2.WinForms.dll" "$PSScriptRoot\Desk.cs" "$PSScriptRoot\WindowsIntegrity.cs" @opts
if($LASTEXITCODE){throw 'Build failed'}
$all=Get-ChildItem -LiteralPath $dest -File -Recurse -Force
$bad=$all | Where-Object { $_.Extension -in '.pdf','.csv','.sqlite3','.xlsx','.png','.jpg','.jpeg','.log','.db','.part' -or $_.Name -like '*dzfp*' }
if($bad){$bad|ForEach-Object FullName;throw 'Unexpected private data in package'}
if(($all|Where-Object Extension -eq '.onnx').Count -ne 3){throw 'OCR models missing'}
Write-Output "Staged $($all.Count) files, $([math]::Round(($all|Measure-Object -Sum Length).Sum/1MB,1)) MiB in $dest"
