param([Parameter(Mandatory=$true)][string[]]$Sources)
$ErrorActionPreference='Stop'; $repo=Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$base=Join-Path $repo 'build\studio\tmp'; $env:PIAOJIAN_TEST_ROOT=Join-Path $base ('test-'+[Guid]::NewGuid().ToString('N').Substring(0,8))
$dir=$env:PIAOJIAN_TEST_ROOT; [IO.Directory]::CreateDirectory("$dir\inputs")|Out-Null; $i=0
foreach($p in $Sources){$i++;Copy-Item -LiteralPath $p -Destination "$dir\inputs\示例 $i.pdf"}
Write-Output "TEST=$dir"; foreach($i in 1,2){
 $proc=Start-Process -FilePath (Join-Path $repo 'build\studio\ui-check\Piaojian.exe') -PassThru -WindowStyle Hidden
 if(!$proc.WaitForExit(65000)){throw "Test not returning. PID $($proc.Id)"}
 if(Test-Path -LiteralPath "$dir\error.txt"){ Get-Content -LiteralPath "$dir\error.txt";throw 'WebView initialization failed' }
 if(Test-Path -LiteralPath "$dir\test.log"){Get-Content -LiteralPath "$dir\test.log" -Tail 6}
 if($proc.ExitCode -ne 0){ throw "UI test exited $($proc.ExitCode)" }
 Start-Sleep -Milliseconds 800
}
if(!(Test-Path -LiteralPath "$dir\first-pass")){throw 'Startup did not run the test'}
