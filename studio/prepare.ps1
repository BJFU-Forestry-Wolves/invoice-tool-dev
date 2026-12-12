param([string]$Python='python')
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $root
$b=Join-Path $root 'build\studio';$temp=Join-Path $b 'tmp';[IO.Directory]::CreateDirectory($temp)|Out-Null
$oldTemp=$env:TEMP;$oldTmp=$env:TMP;$oldLocal=$env:LOCALAPPDATA
try{
 $env:TEMP=$temp;$env:TMP=$temp;$env:LOCALAPPDATA=$temp
 if(!(Test-Path -LiteralPath "$b\engine\Scripts\python.exe")) {& $Python -m venv "$b\engine"; if($LASTEXITCODE){throw 'Could not create venv'}}
 & "$b\engine\Scripts\python.exe" -m pip install --no-cache-dir --disable-pip-version-check --only-binary=:all: -r "$PSScriptRoot\requirements.txt"
 if($LASTEXITCODE){throw 'Could not install build dependencies'}
 $sdk="$b\webview2.nupkg"; $boot="$b\MicrosoftEdgeWebview2Setup.exe"
 if(!(Test-Path -LiteralPath $sdk)){Invoke-WebRequest 'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4370.26/microsoft.web.webview2.1.0.4370.26.nupkg' -OutFile $sdk}
 if((Get-FileHash -LiteralPath $sdk).Hash -ne '1C0DACAC84B70109B3FD42F90C53A0BA942ABC3A87590D7A4E0CCD86E4A06CF4'){throw 'Unexpected SDK download'}
 if(!(Test-Path -LiteralPath "$b\webview2")){[IO.Compression.ZipFile]::ExtractToDirectory($sdk,"$b\webview2")}
 if(!(Test-Path -LiteralPath $boot)){Invoke-WebRequest 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' -OutFile $boot}
 $sig=Get-AuthenticodeSignature -LiteralPath $boot
 if($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'Microsoft Corporation'){throw 'Invalid Microsoft WebView2 bootstrapper signature'}
 if((Get-FileHash -LiteralPath $boot).Hash -ne 'AA0D34BC63AE42C4F6164C2EE6ECFDF573004A2D073234EF23394A8D8ADA2577'){throw 'Microsoft updated the bootstrapper. Verify it and update the pinned SHA256 in prepare.ps1 and installer.ps1.'}
}finally{$env:TEMP=$oldTemp;$env:TMP=$oldTmp;$env:LOCALAPPDATA=$oldLocal}
