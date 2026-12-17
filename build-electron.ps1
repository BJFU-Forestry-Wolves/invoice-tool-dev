$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    & npm.cmd run build
    if ($LASTEXITCODE -ne 0) { throw 'Frontend build failed' }
    & .\build/directml-029/venv\Scripts\python.exe -m PyInstaller --noconfirm platform_backend.spec
    if ($LASTEXITCODE -ne 0) { throw 'Backend package failed' }
    & node desktop/package.mjs
    if ($LASTEXITCODE -ne 0) { throw 'Electron package failed' }
}
finally { Pop-Location }
