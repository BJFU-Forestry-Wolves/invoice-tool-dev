param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$AppArguments
)
$ErrorActionPreference = "Stop"
$ProjectRoot = $PSScriptRoot
$PythonExecutable = Join-Path $ProjectRoot ".ocr-venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $PythonExecutable -PathType Leaf)) {
    throw "Missing runtime environment. Recreate .ocr-venv and install requirements-runtime.txt."
}
Push-Location -LiteralPath $ProjectRoot
try {
    & $PythonExecutable (Join-Path $ProjectRoot "invoice_attachment_gui.py") @AppArguments
    $AppExitCode = $LASTEXITCODE
}
finally {
    Pop-Location
}
exit $AppExitCode
