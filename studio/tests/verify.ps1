param([Parameter(Mandatory=$true)][string[]]$Sources)
$ErrorActionPreference='Stop'
$repo=Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
Set-Location -LiteralPath $repo
$setup=Get-Item -LiteralPath 'dist\studio\Piaojian-0.3.1-Windows-x64-Setup.exe'
if((Get-FileHash -LiteralPath $setup.FullName).Hash -ne ((Get-Content -LiteralPath ($setup.FullName+'.sha256')) -split ' ')[0]){throw 'Setup hash mismatch'}
$src=(Resolve-Path 'dist\studio\Windows').Path
$run=Join-Path $repo ('build\studio\tmp\verify-run-'+[Guid]::NewGuid().ToString('N').Substring(0,8))
New-Item -ItemType Directory -Path $run | Out-Null
Copy-Item -LiteralPath $setup.FullName -Destination $run
$proc=Start-Process -FilePath (Join-Path $run $setup.Name) -ArgumentList '--verify-only' -Wait -PassThru -WindowStyle Hidden -WorkingDirectory $run
$destination=(Get-ChildItem -LiteralPath $run -Directory -Filter 'verify-*' | Select-Object -First 1).FullName
Write-Output "Verify to $destination exited $($proc.ExitCode)"
if($proc.ExitCode -or !$destination -or !(Test-Path -LiteralPath "$destination\verified.txt")){if($destination -and (Test-Path -LiteralPath "$destination\error.txt")){Get-Content -LiteralPath "$destination\error.txt"};throw 'Setup did not pass'}
$files=Get-ChildItem -LiteralPath $src -Recurse -File -Force
foreach($f in $files){$target=Join-Path $destination $f.FullName.Substring($src.Length+1);if(!(Test-Path -LiteralPath $target) -or (Get-FileHash -LiteralPath $f.FullName).Hash -ne (Get-FileHash -LiteralPath $target).Hash){throw "Mismatch in extracted file $target"}}
Write-Output "All $($files.Count) installed files matched the staging hashes."
foreach($pdf in $Sources){& '.\build\studio\engine\Scripts\python.exe' -X utf8 '.\studio\tests\smoke.py' "$destination\InvoiceEngine\InvoiceEngine.exe" $pdf; if($LASTEXITCODE){throw 'Test failed'}}
