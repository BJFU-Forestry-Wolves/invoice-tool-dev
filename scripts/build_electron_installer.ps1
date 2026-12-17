param(
    [Parameter(Mandatory=$true)][string]$Archive,
    [Parameter(Mandatory=$true)][ValidatePattern('^[a-fA-F0-9]{64}$')][string]$ExpectedSha256,
    [switch]$TestBuild
)

$ErrorActionPreference = 'Stop'
$archiveFile = Get-Item -LiteralPath $Archive
if ($archiveFile.Name -notmatch '^InvoicePlatformSpike-(\d+\.\d+\.\d+)-(standard|offline)-windows-x64\.zip$') {
    throw 'The archive must be a Windows x64 standard or offline Electron distribution.'
}
$version = $Matches[1]
$stem = [IO.Path]::GetFileNameWithoutExtension($archiveFile.Name)
$sha256 = $ExpectedSha256.ToLowerInvariant()
if ((Get-FileHash -LiteralPath $archiveFile.FullName).Hash.ToLowerInvariant() -ne $sha256) {
    throw 'Archive SHA-256 mismatch.'
}

$compiler = Join-Path $env:windir 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$source = Join-Path $PSScriptRoot 'electron_setup.cs'
$compileDir = New-Item -ItemType Directory -Path (Join-Path ([IO.Path]::GetTempPath()) ('invoice-setup-build-' + [guid]::NewGuid().ToString('N')))
$metadata = Join-Path $compileDir.FullName 'Archive.g.cs'
$manifest = Join-Path $compileDir.FullName 'Setup.manifest'
try {
    @"
internal static class SetupArchive {

    public const string Sha256 = "$sha256";
    public const string Version = "$version";
}
"@ | Set-Content -LiteralPath $metadata -Encoding ascii

    @'
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <assemblyIdentity type="win32" name="InvoicePlatformWorkbench.Setup" version="1.0.0.0" />
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3">
    <security><requestedPrivileges><requestedExecutionLevel level="asInvoker" uiAccess="false" /></requestedPrivileges></security>
  </trustInfo>
  <application xmlns="urn:schemas-microsoft-com:asm.v3">
    <windowsSettings><longPathAware xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">true</longPathAware></windowsSettings>
  </application>
</assembly>
'@ | Set-Content -LiteralPath $manifest -Encoding ascii
    $arguments = @("/win32manifest:$manifest",'/nologo','/utf8output','/platform:x64','/optimize+','/codepage:65001',
        '/r:System.Windows.Forms.dll','/r:System.IO.Compression.dll','/r:Microsoft.CSharp.dll')
    # Compile a small uninstaller separately so the application never retains the payload.
    $helper = Join-Path $compileDir.FullName 'Uninstall.exe'
    & $compiler @arguments '/target:winexe' "/out:$helper" $source $metadata
    if ($LASTEXITCODE) { throw 'Failed to compile uninstaller.' }
    $arguments += @("/resource:$helper,Uninstall.exe", "/resource:$($archiveFile.FullName),Workbench.zip")
    $variants = @('Setup')
    if ($TestBuild) { $variants += 'SetupTest' }
    foreach ($variant in $variants) {
        $target = Join-Path $archiveFile.DirectoryName "$stem-$variant.exe"
        [string[]]$options = if ($variant -eq 'SetupTest') { @('/target:exe','/define:SETUP_TEST') } else { @('/target:winexe') }
        & $compiler @arguments @options "/out:$target" $source $metadata
        if ($LASTEXITCODE) { throw "Failed to compile $variant." }
        if ($variant -eq 'Setup') {
            $hash = (Get-FileHash -LiteralPath $target).Hash.ToLowerInvariant()
            "$hash  $([IO.Path]::GetFileName($target))" | Set-Content -LiteralPath "$target.sha256" -Encoding ascii
        }
        Write-Output $target
    }
} finally {
    Remove-Item -LiteralPath $metadata,$manifest,(Join-Path $compileDir.FullName "Uninstall.exe") -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $compileDir.FullName
}
