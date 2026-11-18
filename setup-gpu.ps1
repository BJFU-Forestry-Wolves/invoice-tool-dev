param([string]$Sample = "", [switch]$SkipInstall)
$ErrorActionPreference = "Stop"
$ProjectRoot = $PSScriptRoot
$GpuPython = Join-Path $ProjectRoot '.ocr-gpu-venv\Scripts\python.exe'
$CpuPython = Join-Path $ProjectRoot '.ocr-venv\Scripts\python.exe'
function Invoke-Checked([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed (exit $LASTEXITCODE): $Exe $Arguments" }
}
Push-Location $ProjectRoot
try {
    Invoke-Checked $CpuPython @('-c','import sys; assert sys.version_info[:2] == (3,11), "GPU setup requires Python 3.11"')
    if (-not $SkipInstall) {
        if (-not (Test-Path -LiteralPath $GpuPython)) {
            Invoke-Checked $CpuPython @('-m','venv',(Join-Path $ProjectRoot '.ocr-gpu-venv'))
        }
        Invoke-Checked $GpuPython @('-m','pip','install','--upgrade','pip')
        Invoke-Checked $GpuPython @('-m','pip','install','paddlepaddle-gpu==3.2.0','-i','https://www.paddlepaddle.org.cn/packages/stable/cu126/')
        Invoke-Checked $GpuPython @('-m','pip','install','-r',(Join-Path $ProjectRoot 'requirements-gpu.txt'))
        Invoke-Checked $GpuPython @('-m','pip','check')
    }
    $CheckArgs = @('-m','order_date.gpu_worker','--self-test')
    if ($Sample) { $CheckArgs += @('--sample',$Sample) }
    Invoke-Checked $GpuPython $CheckArgs
    Write-Host 'GPU environment and actual OCR self-test passed. Start the application with start.ps1.'
} finally { Pop-Location }
