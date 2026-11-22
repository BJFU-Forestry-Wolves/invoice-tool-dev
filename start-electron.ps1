param([switch]$Build)
$ErrorActionPreference = 'Stop'
$MigrationRoot = $PSScriptRoot
Push-Location -LiteralPath $MigrationRoot
try {
    if ($Build -or -not (Test-Path -LiteralPath 'dist/web/index.html')) {
        & npm.cmd run build
        if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' }
    }
    & node desktop/launch.cjs
    if ($LASTEXITCODE -ne 0) { throw 'Electron exited with an error' }
}
finally { Pop-Location }
