param([string[]]$Sources = @())
$ErrorActionPreference='Stop'
$repo=Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
Set-Location -LiteralPath $repo
$setup=Get-Item -LiteralPath 'dist\studio\Piaojian-0.4.0-Windows-x64-Setup.exe'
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
$portable = Get-Item -LiteralPath 'dist\studio\Piaojian-0.4.0-Windows-x64-Portable.zip'
if ((Get-FileHash -LiteralPath $portable.FullName).Hash -ne ((Get-Content -LiteralPath ($portable.FullName+'.sha256')) -split ' ')[0]) { throw 'Portable hash mismatch' }
$archive = [IO.Compression.ZipFile]::OpenRead($portable.FullName)
try {
    $expected = @{}
    foreach ($file in $files) {
        $rel = $file.FullName.Substring($src.Length+1).Replace('\','/')
        if ($rel -in 'Uninstall.exe','Piaojian.install') { continue }
        $expected["Piaojian/$rel"] = (Get-FileHash -LiteralPath $file.FullName).Hash
    }
    $expected['Piaojian/使用说明.txt'] = (Get-FileHash -LiteralPath 'studio\Portable.txt').Hash
    $expected['Piaojian/Piaojian.portable'] = 'marker'
    foreach ($item in $archive.Entries) {
        $rel = $item.FullName
        if (!$expected.ContainsKey($rel)) { throw "Unexpected portable file $rel" }
        $stream = $item.Open()
        try {
            if ($expected[$rel] -eq 'marker') {
                $reader = [IO.StreamReader]::new($stream)
                try { if ($reader.ReadToEnd().Trim() -ne 'Piaojian portable 0.4.0') { throw 'Bad marker' } } finally { $reader.Dispose() }
            } elseif ((Get-FileHash -InputStream $stream).Hash -ne $expected[$rel]) { throw "Portable file mismatch $rel" }
        } finally { $stream.Dispose() }
        $expected.Remove($rel)
    }
    if ($expected.Count) { throw 'Incomplete portable payload' }
    Write-Output 'Portable archive verified, no extra files.'
} finally { $archive.Dispose() }
foreach($pdf in $Sources){& '.\build\studio\engine\Scripts\python.exe' -X utf8 '.\studio\tests\smoke.py' "$destination\InvoiceEngine\InvoiceEngine.exe" $pdf; if($LASTEXITCODE){throw 'Test failed'}}
