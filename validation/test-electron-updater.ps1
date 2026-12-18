[CmdletBinding()]
param(
    [switch]$KeepTemp
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-CscCompilerPath {
    $candidates = @(
        (Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'),
        (Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe')
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return $candidate
        }
    }
    throw 'System .NET Framework 4.x csc.exe not found.'
}

function Get-Sha256Hex {
    param(
        [Parameter(Mandatory = $true)]
        [string]$FilePath
    )
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $stream = [System.IO.File]::OpenRead($FilePath)
        try {
            $hash = $sha.ComputeHash($stream)
        }
        finally {
            $stream.Dispose()
        }
        return ([System.BitConverter]::ToString($hash)).Replace('-', '').ToLowerInvariant()
    }
    finally {
        $sha.Dispose()
    }
}

function Write-Utf8NoBom {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path,
        [Parameter(Mandatory = $true)]
        [string]$Content
    )
    $parent = Split-Path -Path $Path -Parent
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        $null = New-Item -ItemType Directory -Path $parent -Force
    }
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($Path, $Content, $enc)
}

function Read-Utf8Text {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path
    )
    $enc = New-Object System.Text.UTF8Encoding($false, $true)
    return [System.IO.File]::ReadAllText($Path, $enc)
}

function Invoke-CscCompile {
    param(
        [Parameter(Mandatory = $true)]
        [string]$CscPath,
        [Parameter(Mandatory = $true)]
        [string]$OutputExe,
        [Parameter(Mandatory = $true)]
        [string]$SourcePath,
        [string[]]$Defines = @(),
        [string[]]$References = @(),
        [Parameter(Mandatory = $true)]
        [string]$LogDir,
        [int]$TimeoutMs = 30000
    )
    $outDir = Split-Path -Path $OutputExe -Parent
    if (-not (Test-Path -LiteralPath $outDir)) {
        $null = New-Item -ItemType Directory -Path $outDir -Force
    }
    if (-not (Test-Path -LiteralPath $LogDir)) {
        $null = New-Item -ItemType Directory -Path $LogDir -Force
    }

    $argList = New-Object System.Collections.Generic.List[string]
    $argList.Add('/nologo')
    $argList.Add('/target:winexe')
    $argList.Add('/optimize+')
    foreach ($ref in $References) {
        $argList.Add("/reference:$ref")
    }
    foreach ($def in $Defines) {
        $argList.Add("/define:$def")
    }
    $argList.Add("/out:`"$OutputExe`"")
    $argList.Add("`"$SourcePath`"")

    $leaf = [System.IO.Path]::GetFileNameWithoutExtension($OutputExe)
    $defTag = if ($Defines.Count -gt 0) { '_' + ($Defines -join '_') } else { '' }
    $stdoutPath = Join-Path $LogDir ($leaf + $defTag + '.stdout.log')
    $stderrPath = Join-Path $LogDir ($leaf + $defTag + '.stderr.log')

    $proc = Start-Process -FilePath $CscPath `
        -ArgumentList ($argList -join ' ') `
        -WorkingDirectory $outDir `
        -RedirectStandardOutput $stdoutPath `
        -RedirectStandardError $stderrPath `
        -WindowStyle Hidden `
        -PassThru

    $null = $proc.Handle
    try {
        if (-not $proc.WaitForExit($TimeoutMs)) {
            try { $proc.Kill() } catch {}
            throw "csc.exe timed out after ${TimeoutMs}ms compiling $SourcePath"
        }
        if ($proc.ExitCode -ne 0) {
            $stdoutText = if (Test-Path -LiteralPath $stdoutPath) { Get-Content -LiteralPath $stdoutPath -Raw } else { '' }
            $stderrText = if (Test-Path -LiteralPath $stderrPath) { Get-Content -LiteralPath $stderrPath -Raw } else { '' }
            throw "csc.exe failed (exit $($proc.ExitCode)) for ${SourcePath}:`n$stdoutText`n$stderrText"
        }
    }
    finally {
        $proc.Dispose()
    }

    if (-not (Test-Path -LiteralPath $OutputExe -PathType Leaf)) {
        throw "Compiled executable not found: $OutputExe"
    }
}

$script:TrackedProcesses = New-Object System.Collections.Generic.List[System.Diagnostics.Process]

function Start-BoundedHiddenProcess {
    param(
        [Parameter(Mandatory = $true)]
        [string]$FilePath,
        [string]$Arguments = '',
        [Parameter(Mandatory = $true)]
        [string]$WorkingDirectory,
        [hashtable]$EnvVars = @{}
    )
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $FilePath
    $psi.Arguments = $Arguments
    $psi.WorkingDirectory = $WorkingDirectory
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.WindowStyle = [System.Diagnostics.ProcessWindowStyle]::Hidden
    foreach ($key in $EnvVars.Keys) {
        $psi.EnvironmentVariables[$key] = [string]$EnvVars[$key]
    }
    $proc = [System.Diagnostics.Process]::Start($psi)
    if ($null -eq $proc) {
        throw "Failed to start process: $FilePath"
    }
    $script:TrackedProcesses.Add($proc)
    return $proc
}

function Wait-BoundedProcess {
    param(
        [Parameter(Mandatory = $true)]
        [System.Diagnostics.Process]$Process,
        [int]$TimeoutMs = 30000,
        [string]$Label = 'process'
    )
    if (-not $Process.WaitForExit($TimeoutMs)) {
        try { $Process.Kill() } catch {}
        throw "$Label timed out after ${TimeoutMs}ms (PID $($Process.Id))"
    }
    return $Process.ExitCode
}

function Build-ManifestEntries {
    param(
        [Parameter(Mandatory = $true)]
        [string]$BaseDir
    )
    $baseFull = ([System.IO.Path]::GetFullPath($BaseDir)).TrimEnd('\')
    $prefixLen = $baseFull.Length + 1
    $files = Get-ChildItem -LiteralPath $baseFull -Recurse -File | Sort-Object FullName
    $entries = New-Object System.Collections.Generic.List[object]
    foreach ($f in $files) {
        $rel = $f.FullName.Substring($prefixLen)
        $entries.Add([ordered]@{
            path = $rel
            size = [int64]$f.Length
            sha256 = (Get-Sha256Hex -FilePath $f.FullName)
        })
    }
    return ,([object[]]$entries.ToArray())
}

function New-UpdaterCaseFixture {
    param(
        [Parameter(Mandatory = $true)]
        [string]$CasesRoot,
        [Parameter(Mandatory = $true)]
        [string]$CaseId,
        [Parameter(Mandatory = $true)]
        [string]$UpdaterSourceExe,
        [Parameter(Mandatory = $true)]
        [string]$OldMockExe,
        [Parameter(Mandatory = $true)]
        [string]$NewMockExe,
        [bool]$Installed = $false,
        [string]$Version = '0.2.4',
        [string]$OldContent = 'old-resource-content-v023',
        [string]$NewContent = 'new-resource-content-v024'
    )
    $caseDir = Join-Path $CasesRoot $CaseId
    $rootDir = Join-Path $caseDir 'app'
    $nonce = ([Guid]::NewGuid().ToString('N')).ToLowerInvariant()
    $txDir = Join-Path $caseDir (".invoice-update-$nonce")
    $stageDir = Join-Path $txDir 'stage'
    $backupDir = Join-Path $txDir 'backup'

    $null = New-Item -ItemType Directory -Path (Join-Path $rootDir 'resources') -Force
    $null = New-Item -ItemType Directory -Path (Join-Path $stageDir 'resources') -Force

    $rootExe = Join-Path $rootDir 'InvoicePlatformSpike.exe'
    $stageExe = Join-Path $stageDir 'InvoicePlatformSpike.exe'
    Copy-Item -LiteralPath $OldMockExe -Destination $rootExe -Force
    Copy-Item -LiteralPath $NewMockExe -Destination $stageExe -Force

    Write-Utf8NoBom -Path (Join-Path $rootDir 'resources\app.txt') -Content $OldContent
    Write-Utf8NoBom -Path (Join-Path $stageDir 'resources\app.txt') -Content $NewContent

    $updaterExe = Join-Path $txDir 'electron_updater.exe'
    Copy-Item -LiteralPath $UpdaterSourceExe -Destination $updaterExe -Force

    $oldManifest = Build-ManifestEntries -BaseDir $rootDir
    $newManifest = Build-ManifestEntries -BaseDir $stageDir

    $planObj = [ordered]@{
        root = $rootDir
        installed = $Installed
        version = $Version
        nonce = $nonce
        files = $newManifest
        oldFiles = $oldManifest
    }
    $planJson = $planObj | ConvertTo-Json -Depth 6
    $planPath = Join-Path $txDir 'plan.json'
    Write-Utf8NoBom -Path $planPath -Content $planJson
    $planHash = Get-Sha256Hex -FilePath $planPath

    return [pscustomobject]@{
        CaseDir = $caseDir
        RootDir = $rootDir
        TxDir = $txDir
        StageDir = $stageDir
        BackupDir = $backupDir
        UpdaterExe = $updaterExe
        PlanPath = $planPath
        PlanHash = $planHash
        Nonce = $nonce
        Version = $Version
        Installed = $Installed
        StatePath = (Join-Path $txDir 'state.json')
        ResultPath = (Join-Path $txDir 'result.txt')
        ReadyPath = (Join-Path $txDir 'ready.txt')
        TracePath = (Join-Path $caseDir 'trace.log')
        OldExeHash = (Get-Sha256Hex -FilePath $OldMockExe)
        NewExeHash = (Get-Sha256Hex -FilePath $NewMockExe)
        OldResourceHash = (Get-Sha256Hex -FilePath (Join-Path $rootDir 'resources\app.txt'))
        NewResourceHash = (Get-Sha256Hex -FilePath (Join-Path $stageDir 'resources\app.txt'))
    }
}

function Assert-True {
    param(
        [Parameter(Mandatory = $true)]
        [bool]$Condition,
        [Parameter(Mandatory = $true)]
        [string]$Message
    )
    if (-not $Condition) {
        throw "Assertion failed: $Message"
    }
}

function Assert-Equal {
    param(
        $Expected,
        $Actual,
        [Parameter(Mandatory = $true)]
        [string]$Label
    )
    if ($null -eq $Expected -and $null -eq $Actual) {
        return
    }
    if ($null -eq $Expected -or $null -eq $Actual) {
        throw "Assertion failed [$Label]: expected '$Expected', got '$Actual'"
    }
    if (($Expected -is [string]) -and ($Actual -is [string])) {
        if ($Expected -cne $Actual) {
            throw "Assertion failed [$Label]: expected '$Expected', got '$Actual'"
        }
        return
    }
    if ($Expected -ne $Actual) {
        throw "Assertion failed [$Label]: expected '$Expected', got '$Actual'"
    }
}

function Read-StateJson {
    param(
        [Parameter(Mandatory = $true)]
        [string]$StatePath
    )
    Assert-True (Test-Path -LiteralPath $StatePath -PathType Leaf) "state.json missing at $StatePath"
    return (Read-Utf8Text -Path $StatePath) | ConvertFrom-Json
}

function Read-ResultTxt {
    param(
        [Parameter(Mandatory = $true)]
        [string]$ResultPath
    )
    Assert-True (Test-Path -LiteralPath $ResultPath -PathType Leaf) "result.txt missing at $ResultPath"
    return (Read-Utf8Text -Path $ResultPath).Trim()
}

function Wait-ForTracePattern {
    param(
        [Parameter(Mandatory = $true)]
        [string]$TracePath,
        [Parameter(Mandatory = $true)]
        [string]$Pattern,
        [int]$TimeoutMs = 3000
    )
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    while ($sw.ElapsedMilliseconds -lt $TimeoutMs) {
        if (Test-Path -LiteralPath $TracePath -PathType Leaf) {
            $text = Read-Utf8Text -Path $TracePath
            if ($text -match $Pattern) {
                return $text
            }
        }
        Start-Sleep -Milliseconds 50
    }
    $finalText = if (Test-Path -LiteralPath $TracePath -PathType Leaf) { Read-Utf8Text -Path $TracePath } else { '<missing>' }
    throw "Timed out waiting for trace pattern '$Pattern' in $TracePath. Content: $finalText"
}

$repoRoot = Split-Path -Path $PSScriptRoot -Parent
$updaterCsPath = Join-Path $repoRoot 'scripts\electron_updater.cs'
if (-not (Test-Path -LiteralPath $updaterCsPath -PathType Leaf)) {
    throw "Required source file not found: $updaterCsPath"
}

$cscPath = Get-CscCompilerPath

$testBaseDir = Join-Path ([System.IO.Path]::GetTempPath()) 'Test'
if (-not (Test-Path -LiteralPath $testBaseDir)) {
    $null = New-Item -ItemType Directory -Path $testBaseDir -Force
}
$runId = 'electron-updater-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + ([Guid]::NewGuid().ToString('N').Substring(0, 8))
$testRoot = Join-Path $testBaseDir $runId
$binDir = Join-Path $testRoot 'bin'
$srcDir = Join-Path $testRoot 'src'
$logDir = Join-Path $testRoot 'logs'
$casesRoot = Join-Path $testRoot 'cases'

$null = New-Item -ItemType Directory -Path $binDir, $srcDir, $logDir, $casesRoot -Force

$mockAppCs = @'
using System;
using System.IO;
using System.Reflection;
using System.Text;

internal static class MockInvoiceApp
{
    private static int Main(string[] args)
    {
        string traceFile = Environment.GetEnvironmentVariable("INVOICE_TEST_TRACE_FILE");
#if MOCK_OLD
        string count = args != null ? args.Length.ToString() : "0";
        WriteTrace(traceFile, "OLD_APP_STARTED|" + count + "|" + Environment.CurrentDirectory);
        return 0;
#elif MOCK_NEW_CRASH
        string firstArg = (args != null && args.Length > 0) ? args[0] : "";
        WriteTrace(traceFile, "NEW_APP_CRASH|" + firstArg);
        return 42;
#elif MOCK_NEW_READY
        if (args == null || args.Length != 1 || !args[0].StartsWith("--invoice-update-ready=", StringComparison.Ordinal))
        {
            WriteTrace(traceFile, "NEW_APP_BAD_ARGS");
            return 2;
        }

        string nonce = args[0].Substring("--invoice-update-ready=".Length);
        string exeDir = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
        string parentDir = Path.GetDirectoryName(exeDir);
        string txDir = Path.Combine(parentDir, ".invoice-update-" + nonce);
        string readyPath = Path.Combine(txDir, "ready.txt");
        string tmpPath = readyPath + ".tmp";

        byte[] bytes = new UTF8Encoding(false).GetBytes(nonce);
        using (FileStream fs = new FileStream(tmpPath, FileMode.Create, FileAccess.Write, FileShare.None))
        {
            fs.Write(bytes, 0, bytes.Length);
            fs.Flush(true);
        }
        if (File.Exists(readyPath))
        {
            File.Delete(readyPath);
        }
        File.Move(tmpPath, readyPath);

        WriteTrace(traceFile, "NEW_APP_READY|" + nonce);
        return 0;
#else
        return 99;
#endif
    }

    private static void WriteTrace(string traceFile, string line)
    {
        if (string.IsNullOrEmpty(traceFile))
        {
            return;
        }
        try
        {
            File.AppendAllText(traceFile, line + Environment.NewLine, new UTF8Encoding(false));
        }
        catch
        {
        }
    }
}
'@

$mockParentCs = @'
using System;
using System.Threading;

internal static class MockParent
{
    private static int Main(string[] args)
    {
        int ms = 150;
        if (args != null && args.Length == 1)
        {
            int parsed;
            if (int.TryParse(args[0], out parsed) && parsed >= 0 && parsed <= 5000)
            {
                ms = parsed;
            }
        }
        Thread.Sleep(ms);
        return 0;
    }
}
'@

$mockAppCsPath = Join-Path $srcDir 'MockInvoiceApp.cs'
$mockParentCsPath = Join-Path $srcDir 'MockParent.cs'
Write-Utf8NoBom -Path $mockAppCsPath -Content $mockAppCs
Write-Utf8NoBom -Path $mockParentCsPath -Content $mockParentCs

$compiledUpdaterExe = Join-Path $binDir 'electron_updater.exe'
$compiledMockParentExe = Join-Path $binDir 'MockParent.exe'
$compiledOldExe = Join-Path $binDir 'old\InvoicePlatformSpike.exe'
$compiledNewReadyExe = Join-Path $binDir 'ready\InvoicePlatformSpike.exe'
$compiledNewCrashExe = Join-Path $binDir 'crash\InvoicePlatformSpike.exe'

$results = New-Object System.Collections.Generic.List[object]

function Run-TestCase {
    param(
        [Parameter(Mandatory = $true)]
        [string]$Name,
        [Parameter(Mandatory = $true)]
        [scriptblock]$Body
    )
    try {
        & $Body
        Write-Host "[PASS] $Name"
        $results.Add([pscustomobject]@{ Name = $Name; Passed = $true; Error = $null })
    }
    catch {
        $msg = $_.Exception.Message
        Write-Host "[FAIL] $Name - $msg"
        $results.Add([pscustomobject]@{ Name = $Name; Passed = $false; Error = $msg })
    }
}

try {
    Write-Host "Temp Test Root: $testRoot"
    Write-Host "Compiler: $cscPath"

    Invoke-CscCompile -CscPath $cscPath -OutputExe $compiledUpdaterExe -SourcePath $updaterCsPath -References @('System.Web.Extensions.dll') -LogDir $logDir
    Invoke-CscCompile -CscPath $cscPath -OutputExe $compiledMockParentExe -SourcePath $mockParentCsPath -LogDir $logDir
    Invoke-CscCompile -CscPath $cscPath -OutputExe $compiledOldExe -SourcePath $mockAppCsPath -Defines @('MOCK_OLD') -LogDir $logDir
    Invoke-CscCompile -CscPath $cscPath -OutputExe $compiledNewReadyExe -SourcePath $mockAppCsPath -Defines @('MOCK_NEW_READY') -LogDir $logDir
    Invoke-CscCompile -CscPath $cscPath -OutputExe $compiledNewCrashExe -SourcePath $mockAppCsPath -Defines @('MOCK_NEW_CRASH') -LogDir $logDir

    # 1. Normal ready (portable: installed = false)
    Run-TestCase -Name 'normal_ready_portable' -Body {
        $fx = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c01-ready' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewReadyExe `
            -Installed $false -Version '0.2.4'

        $parentProc = Start-BoundedHiddenProcess -FilePath $compiledMockParentExe -Arguments '150' -WorkingDirectory $binDir
        $updaterProc = Start-BoundedHiddenProcess -FilePath $fx.UpdaterExe -Arguments "$($parentProc.Id) $($fx.PlanHash)" `
            -WorkingDirectory $fx.TxDir -EnvVars @{ INVOICE_TEST_TRACE_FILE = $fx.TracePath }

        $null = Wait-BoundedProcess -Process $parentProc -TimeoutMs 5000 -Label 'MockParent'
        $exitCode = Wait-BoundedProcess -Process $updaterProc -TimeoutMs 30000 -Label 'Updater'

        Assert-Equal 0 $exitCode 'updater exit code'
        Assert-Equal 'ok' (Read-ResultTxt $fx.ResultPath) 'result.txt'
        Assert-True (Test-Path -LiteralPath $fx.ReadyPath -PathType Leaf) 'ready.txt exists'
        Assert-Equal $fx.Nonce (Read-Utf8Text $fx.ReadyPath).Trim() 'ready.txt nonce'

        $state = Read-StateJson $fx.StatePath
        Assert-Equal 'completed' $state.phase 'state.phase'
        Assert-Equal 'ok' $state.outcome 'state.outcome'
        Assert-Equal $null $state.errorCode 'state.errorCode'
        Assert-Equal $false ([bool]$state.installed) 'state.installed'
        Assert-Equal $false ([bool]$state.registryUpdated) 'state.registryUpdated'
        Assert-Equal $false ([bool]$state.recovered) 'state.recovered'
        Assert-Equal '0.2.4' $state.version 'state.version'
        Assert-Equal $fx.Nonce $state.nonce 'state.nonce'
        Assert-True ([int]$state.childPid -gt 0) 'state.childPid > 0'

        Assert-Equal $fx.NewExeHash (Get-Sha256Hex (Join-Path $fx.RootDir 'InvoicePlatformSpike.exe')) 'new exe deployed'
        Assert-Equal $fx.NewResourceHash (Get-Sha256Hex (Join-Path $fx.RootDir 'resources\app.txt')) 'new resource deployed'
        Assert-True (-not (Test-Path -LiteralPath $fx.StageDir)) 'stage dir moved away'
        Assert-True (Test-Path -LiteralPath $fx.BackupDir -PathType Container) 'backup dir exists'
        Assert-Equal $fx.OldExeHash (Get-Sha256Hex (Join-Path $fx.BackupDir 'InvoicePlatformSpike.exe')) 'backup holds old exe'
        $null = Wait-ForTracePattern -TracePath $fx.TracePath -Pattern ("NEW_APP_READY\|" + [regex]::Escape($fx.Nonce))
    }

    # 2. Normal ready (simulated installed flag: installed = true, no real registry write)
    Run-TestCase -Name 'normal_ready_installed_flag' -Body {
        $fx = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c02-installed' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewReadyExe `
            -Installed $true -Version '0.2.5'

        $parentProc = Start-BoundedHiddenProcess -FilePath $compiledMockParentExe -Arguments '100' -WorkingDirectory $binDir
        $updaterProc = Start-BoundedHiddenProcess -FilePath $fx.UpdaterExe -Arguments "$($parentProc.Id) $($fx.PlanHash)" `
            -WorkingDirectory $fx.TxDir -EnvVars @{ INVOICE_TEST_TRACE_FILE = $fx.TracePath }

        $null = Wait-BoundedProcess -Process $parentProc -TimeoutMs 5000 -Label 'MockParent'
        $exitCode = Wait-BoundedProcess -Process $updaterProc -TimeoutMs 30000 -Label 'Updater'

        Assert-Equal 0 $exitCode 'updater exit code'
        Assert-Equal 'ok' (Read-ResultTxt $fx.ResultPath) 'result.txt'

        $state = Read-StateJson $fx.StatePath
        Assert-Equal 'completed' $state.phase 'state.phase'
        Assert-Equal 'ok' $state.outcome 'state.outcome'
        Assert-Equal $true ([bool]$state.installed) 'state.installed'
        Assert-Equal $false ([bool]$state.registryUpdated) 'state.registryUpdated'
        Assert-Equal $false ([bool]$state.recovered) 'state.recovered'
        Assert-Equal '0.2.5' $state.version 'state.version'
        Assert-Equal $fx.NewExeHash (Get-Sha256Hex (Join-Path $fx.RootDir 'InvoicePlatformSpike.exe')) 'new exe deployed'
    }

    # 3. Crash before ready -> automatic rollback + relaunch old app
    Run-TestCase -Name 'crash_rollback' -Body {
        $fx = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c03-crash' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewCrashExe `
            -Installed $false -Version '0.2.4'

        $parentProc = Start-BoundedHiddenProcess -FilePath $compiledMockParentExe -Arguments '100' -WorkingDirectory $binDir
        $updaterProc = Start-BoundedHiddenProcess -FilePath $fx.UpdaterExe -Arguments "$($parentProc.Id) $($fx.PlanHash)" `
            -WorkingDirectory $fx.TxDir -EnvVars @{ INVOICE_TEST_TRACE_FILE = $fx.TracePath }

        $null = Wait-BoundedProcess -Process $parentProc -TimeoutMs 5000 -Label 'MockParent'
        $exitCode = Wait-BoundedProcess -Process $updaterProc -TimeoutMs 30000 -Label 'Updater'

        Assert-Equal 1 $exitCode 'updater exit code'
        Assert-Equal 'error:NEW_PROCESS_EXITED_BEFORE_READY' (Read-ResultTxt $fx.ResultPath) 'result.txt'

        $state = Read-StateJson $fx.StatePath
        Assert-Equal 'rolled_back' $state.phase 'state.phase'
        Assert-Equal 'rolled_back' $state.outcome 'state.outcome'
        Assert-Equal 'NEW_PROCESS_EXITED_BEFORE_READY' $state.errorCode 'state.errorCode'
        Assert-Equal $false ([bool]$state.recovered) 'state.recovered'

        Assert-Equal $fx.OldExeHash (Get-Sha256Hex (Join-Path $fx.RootDir 'InvoicePlatformSpike.exe')) 'old exe restored'
        Assert-Equal $fx.OldResourceHash (Get-Sha256Hex (Join-Path $fx.RootDir 'resources\app.txt')) 'old resource restored'
        Assert-True (Test-Path -LiteralPath $fx.StageDir -PathType Container) 'stage dir restored'
        Assert-Equal $fx.NewExeHash (Get-Sha256Hex (Join-Path $fx.StageDir 'InvoicePlatformSpike.exe')) 'failed new exe back in stage'
        Assert-True (-not (Test-Path -LiteralPath $fx.BackupDir)) 'backup dir removed after rollback'

        $traceText = Wait-ForTracePattern -TracePath $fx.TracePath -Pattern 'OLD_APP_STARTED\|0\|'
        Assert-True ($traceText -match 'NEW_APP_CRASH\|--invoice-update-ready=') 'crash trace recorded'
    }

    # 4. --recover simulated power loss: interrupted after root->backup (no root, stage + backup)
    Run-TestCase -Name 'recover_powerloss_before_stage_swap' -Body {
        $fx = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c04-rec-pre' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewReadyExe

        [System.IO.Directory]::Move($fx.RootDir, $fx.BackupDir)
        Write-Utf8NoBom -Path $fx.StatePath -Content (@{ phase = 'swapping_to_backup'; outcome = 'in_progress' } | ConvertTo-Json)

        $updaterProc = Start-BoundedHiddenProcess -FilePath $fx.UpdaterExe -Arguments "--recover $($fx.PlanHash)" -WorkingDirectory $fx.TxDir
        $exitCode = Wait-BoundedProcess -Process $updaterProc -TimeoutMs 30000 -Label 'Updater recover'

        Assert-Equal 0 $exitCode 'recover exit code'
        Assert-Equal 'error:RECOVERED_ROLLED_BACK' (Read-ResultTxt $fx.ResultPath) 'result.txt'

        $state = Read-StateJson $fx.StatePath
        Assert-Equal 'rolled_back' $state.phase 'state.phase'
        Assert-Equal 'rolled_back' $state.outcome 'state.outcome'
        Assert-Equal 'RECOVERED_ROLLED_BACK' $state.errorCode 'state.errorCode'
        Assert-Equal $true ([bool]$state.recovered) 'state.recovered'

        Assert-Equal $fx.OldExeHash (Get-Sha256Hex (Join-Path $fx.RootDir 'InvoicePlatformSpike.exe')) 'old exe restored'
        Assert-True (Test-Path -LiteralPath $fx.StageDir -PathType Container) 'stage dir preserved'
        Assert-True (-not (Test-Path -LiteralPath $fx.BackupDir)) 'backup dir restored'
    }

    # 5. --recover simulated power loss: interrupted after stage->root without ready.txt (root + backup, no stage)
    Run-TestCase -Name 'recover_powerloss_after_stage_swap_not_ready' -Body {
        $fx = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c05-rec-mid' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewReadyExe

        [System.IO.Directory]::Move($fx.RootDir, $fx.BackupDir)
        [System.IO.Directory]::Move($fx.StageDir, $fx.RootDir)
        Write-Utf8NoBom -Path $fx.StatePath -Content (@{ phase = 'waiting_ready'; outcome = 'in_progress' } | ConvertTo-Json)

        $updaterProc = Start-BoundedHiddenProcess -FilePath $fx.UpdaterExe -Arguments "--recover $($fx.PlanHash)" -WorkingDirectory $fx.TxDir
        $exitCode = Wait-BoundedProcess -Process $updaterProc -TimeoutMs 30000 -Label 'Updater recover'

        Assert-Equal 0 $exitCode 'recover exit code'
        Assert-Equal 'error:RECOVERED_ROLLED_BACK' (Read-ResultTxt $fx.ResultPath) 'result.txt'

        $state = Read-StateJson $fx.StatePath
        Assert-Equal 'rolled_back' $state.phase 'state.phase'
        Assert-Equal 'rolled_back' $state.outcome 'state.outcome'
        Assert-Equal 'RECOVERED_ROLLED_BACK' $state.errorCode 'state.errorCode'
        Assert-Equal $true ([bool]$state.recovered) 'state.recovered'

        Assert-Equal $fx.OldExeHash (Get-Sha256Hex (Join-Path $fx.RootDir 'InvoicePlatformSpike.exe')) 'old exe restored'
        Assert-Equal $fx.NewExeHash (Get-Sha256Hex (Join-Path $fx.StageDir 'InvoicePlatformSpike.exe')) 'new exe moved back to stage'
        Assert-True (-not (Test-Path -LiteralPath $fx.BackupDir)) 'backup dir restored'
    }

    # 6. --recover simulated power loss: interrupted after ready.txt written (root + backup + valid ready.txt)
    Run-TestCase -Name 'recover_powerloss_after_ready' -Body {
        $fx = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c06-rec-ready' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewReadyExe

        [System.IO.Directory]::Move($fx.RootDir, $fx.BackupDir)
        [System.IO.Directory]::Move($fx.StageDir, $fx.RootDir)
        Write-Utf8NoBom -Path $fx.ReadyPath -Content $fx.Nonce

        $updaterProc = Start-BoundedHiddenProcess -FilePath $fx.UpdaterExe -Arguments "--recover $($fx.PlanHash)" -WorkingDirectory $fx.TxDir
        $exitCode = Wait-BoundedProcess -Process $updaterProc -TimeoutMs 30000 -Label 'Updater recover'

        Assert-Equal 0 $exitCode 'recover exit code'
        Assert-Equal 'ok' (Read-ResultTxt $fx.ResultPath) 'result.txt'

        $state = Read-StateJson $fx.StatePath
        Assert-Equal 'completed' $state.phase 'state.phase'
        Assert-Equal 'ok' $state.outcome 'state.outcome'
        Assert-Equal $null $state.errorCode 'state.errorCode'
        Assert-Equal $true ([bool]$state.recovered) 'state.recovered'
        Assert-Equal $fx.NewExeHash (Get-Sha256Hex (Join-Path $fx.RootDir 'InvoicePlatformSpike.exe')) 'new exe kept'
    }

    # 7. --recover simulated power loss: interrupted mid-rollback (backup only)
    Run-TestCase -Name 'recover_powerloss_mid_rollback' -Body {
        $fx = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c07-rec-rb' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewReadyExe

        [System.IO.Directory]::Move($fx.RootDir, $fx.BackupDir)
        if (!(Resolve-Path -LiteralPath $fx.StageDir).Path.StartsWith((Resolve-Path -LiteralPath $testRoot).Path + '\',[StringComparison]::OrdinalIgnoreCase)) { throw 'Invalid stage' }
        Remove-Item -LiteralPath $fx.StageDir -Recurse -Force

        $updaterProc = Start-BoundedHiddenProcess -FilePath $fx.UpdaterExe -Arguments "--recover $($fx.PlanHash)" -WorkingDirectory $fx.TxDir
        $exitCode = Wait-BoundedProcess -Process $updaterProc -TimeoutMs 30000 -Label 'Updater recover'

        Assert-Equal 0 $exitCode 'recover exit code'
        Assert-Equal 'error:RECOVERED_ROLLED_BACK' (Read-ResultTxt $fx.ResultPath) 'result.txt'

        $state = Read-StateJson $fx.StatePath
        Assert-Equal 'rolled_back' $state.phase 'state.phase'
        Assert-Equal 'rolled_back' $state.outcome 'state.outcome'
        Assert-Equal 'RECOVERED_ROLLED_BACK' $state.errorCode 'state.errorCode'
        Assert-Equal $true ([bool]$state.recovered) 'state.recovered'
        Assert-Equal $fx.OldExeHash (Get-Sha256Hex (Join-Path $fx.RootDir 'InvoicePlatformSpike.exe')) 'old exe restored'
        Assert-True (-not (Test-Path -LiteralPath $fx.BackupDir)) 'backup dir restored'
    }

    # 8. Unexpected extra files (stage and root)
    Run-TestCase -Name 'unexpected_file_stage_and_root' -Body {
        $fxStage = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c08a-extra-stage' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewReadyExe
        Write-Utf8NoBom -Path (Join-Path $fxStage.StageDir 'unexpected.txt') -Content 'intruder'

        $parentA = Start-BoundedHiddenProcess -FilePath $compiledMockParentExe -Arguments '50' -WorkingDirectory $binDir
        $procA = Start-BoundedHiddenProcess -FilePath $fxStage.UpdaterExe -Arguments "$($parentA.Id) $($fxStage.PlanHash)" -WorkingDirectory $fxStage.TxDir
        $null = Wait-BoundedProcess -Process $parentA -TimeoutMs 5000 -Label 'MockParent'
        $exitA = Wait-BoundedProcess -Process $procA -TimeoutMs 30000 -Label 'Updater'

        Assert-Equal 1 $exitA 'stage extra file exit code'
        Assert-Equal 'error:EXTRA_FILE_DETECTED' (Read-ResultTxt $fxStage.ResultPath) 'stage extra file result.txt'
        $stateA = Read-StateJson $fxStage.StatePath
        Assert-Equal 'failed' $stateA.outcome 'stage extra state.outcome'
        Assert-Equal 'EXTRA_FILE_DETECTED' $stateA.errorCode 'stage extra state.errorCode'
        Assert-Equal $fxStage.OldExeHash (Get-Sha256Hex (Join-Path $fxStage.RootDir 'InvoicePlatformSpike.exe')) 'root untouched'

        $fxRoot = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c08b-extra-root' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewReadyExe
        Write-Utf8NoBom -Path (Join-Path $fxRoot.RootDir 'unexpected-root.txt') -Content 'stray'

        $parentB = Start-BoundedHiddenProcess -FilePath $compiledMockParentExe -Arguments '50' -WorkingDirectory $binDir
        $procB = Start-BoundedHiddenProcess -FilePath $fxRoot.UpdaterExe -Arguments "$($parentB.Id) $($fxRoot.PlanHash)" -WorkingDirectory $fxRoot.TxDir
        $null = Wait-BoundedProcess -Process $parentB -TimeoutMs 5000 -Label 'MockParent'
        $exitB = Wait-BoundedProcess -Process $procB -TimeoutMs 30000 -Label 'Updater'

        Assert-Equal 1 $exitB 'root extra file exit code'
        Assert-Equal 'error:EXTRA_FILE_DETECTED' (Read-ResultTxt $fxRoot.ResultPath) 'root extra file result.txt'
        $stateB = Read-StateJson $fxRoot.StatePath
        Assert-Equal 'failed' $stateB.outcome 'root extra state.outcome'
        Assert-Equal 'EXTRA_FILE_DETECTED' $stateB.errorCode 'root extra state.errorCode'
        Assert-Equal $fxRoot.OldExeHash (Get-Sha256Hex (Join-Path $fxRoot.RootDir 'InvoicePlatformSpike.exe')) 'root untouched'
    }

    # 9. Hash tampering (plan.json tamper + same-length stage file tamper)
    Run-TestCase -Name 'hash_tampering_plan_and_stage' -Body {
        $fxPlan = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c09a-tamper-plan' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewReadyExe
        $rawPlan = Read-Utf8Text $fxPlan.PlanPath
        Write-Utf8NoBom -Path $fxPlan.PlanPath -Content ($rawPlan.Replace('0.2.4', '9.9.9'))

        $parentA = Start-BoundedHiddenProcess -FilePath $compiledMockParentExe -Arguments '50' -WorkingDirectory $binDir
        $procA = Start-BoundedHiddenProcess -FilePath $fxPlan.UpdaterExe -Arguments "$($parentA.Id) $($fxPlan.PlanHash)" -WorkingDirectory $fxPlan.TxDir
        $null = Wait-BoundedProcess -Process $parentA -TimeoutMs 5000 -Label 'MockParent'
        $exitA = Wait-BoundedProcess -Process $procA -TimeoutMs 30000 -Label 'Updater'

        Assert-Equal 1 $exitA 'plan tamper exit code'
        Assert-Equal 'error:PLAN_HASH_MISMATCH' (Read-ResultTxt $fxPlan.ResultPath) 'plan tamper result.txt'
        Assert-True (-not (Test-Path -LiteralPath $fxPlan.StatePath)) 'state.json not written before plan verification'
        Assert-Equal $fxPlan.OldExeHash (Get-Sha256Hex (Join-Path $fxPlan.RootDir 'InvoicePlatformSpike.exe')) 'root untouched'

        $fxFile = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c09b-tamper-file' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewReadyExe `
            -NewContent 'new-resource-content-v024'
        Write-Utf8NoBom -Path (Join-Path $fxFile.StageDir 'resources\app.txt') -Content 'new-resource-content-X024'

        $parentB = Start-BoundedHiddenProcess -FilePath $compiledMockParentExe -Arguments '50' -WorkingDirectory $binDir
        $procB = Start-BoundedHiddenProcess -FilePath $fxFile.UpdaterExe -Arguments "$($parentB.Id) $($fxFile.PlanHash)" -WorkingDirectory $fxFile.TxDir
        $null = Wait-BoundedProcess -Process $parentB -TimeoutMs 5000 -Label 'MockParent'
        $exitB = Wait-BoundedProcess -Process $procB -TimeoutMs 30000 -Label 'Updater'

        Assert-Equal 1 $exitB 'stage hash tamper exit code'
        Assert-Equal 'error:FILE_HASH_MISMATCH' (Read-ResultTxt $fxFile.ResultPath) 'stage hash tamper result.txt'
        $stateB = Read-StateJson $fxFile.StatePath
        Assert-Equal 'failed' $stateB.outcome 'stage hash tamper state.outcome'
        Assert-Equal 'FILE_HASH_MISMATCH' $stateB.errorCode 'stage hash tamper state.errorCode'
        Assert-Equal $fxFile.OldExeHash (Get-Sha256Hex (Join-Path $fxFile.RootDir 'InvoicePlatformSpike.exe')) 'root untouched'
    }

    # 10. Path escape (manifest '..' traversal, rooted manifest path, root traversal, non-sibling root)
    Run-TestCase -Name 'path_escape_rejection' -Body {
        # 10a: manifest '..' traversal
        $fxRel = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c10a-escape-rel' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewReadyExe
        $planRel = (Read-Utf8Text $fxRel.PlanPath) | ConvertFrom-Json
        $fakeHash = 'a' * 64
        $filesList = New-Object System.Collections.Generic.List[object]
        foreach ($item in $planRel.files) { $filesList.Add($item) }
        $filesList.Add([ordered]@{ path = '..\escaped.txt'; size = [int64]4; sha256 = $fakeHash })
        $planRel.files = [object[]]$filesList.ToArray()
        Write-Utf8NoBom -Path $fxRel.PlanPath -Content ($planRel | ConvertTo-Json -Depth 6)
        $hashRel = Get-Sha256Hex $fxRel.PlanPath

        $parentA = Start-BoundedHiddenProcess -FilePath $compiledMockParentExe -Arguments '50' -WorkingDirectory $binDir
        $procA = Start-BoundedHiddenProcess -FilePath $fxRel.UpdaterExe -Arguments "$($parentA.Id) $hashRel" -WorkingDirectory $fxRel.TxDir
        $null = Wait-BoundedProcess -Process $parentA -TimeoutMs 5000 -Label 'MockParent'
        $exitA = Wait-BoundedProcess -Process $procA -TimeoutMs 30000 -Label 'Updater'

        Assert-Equal 1 $exitA 'manifest traversal exit code'
        Assert-Equal 'error:INVALID_MANIFEST_PATH' (Read-ResultTxt $fxRel.ResultPath) 'manifest traversal result.txt'
        Assert-True (-not (Test-Path -LiteralPath $fxRel.StatePath)) 'no state.json on rejected plan'

        # 10b: manifest rooted path
        $fxAbs = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c10b-escape-abs' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewReadyExe
        $planAbs = (Read-Utf8Text $fxAbs.PlanPath) | ConvertFrom-Json
        $filesListAbs = New-Object System.Collections.Generic.List[object]
        foreach ($item in $planAbs.files) { $filesListAbs.Add($item) }
        $filesListAbs.Add([ordered]@{ path = 'C:\Windows\Temp\escape.txt'; size = [int64]4; sha256 = $fakeHash })
        $planAbs.files = [object[]]$filesListAbs.ToArray()
        Write-Utf8NoBom -Path $fxAbs.PlanPath -Content ($planAbs | ConvertTo-Json -Depth 6)
        $hashAbs = Get-Sha256Hex $fxAbs.PlanPath

        $parentB = Start-BoundedHiddenProcess -FilePath $compiledMockParentExe -Arguments '50' -WorkingDirectory $binDir
        $procB = Start-BoundedHiddenProcess -FilePath $fxAbs.UpdaterExe -Arguments "$($parentB.Id) $hashAbs" -WorkingDirectory $fxAbs.TxDir
        $null = Wait-BoundedProcess -Process $parentB -TimeoutMs 5000 -Label 'MockParent'
        $exitB = Wait-BoundedProcess -Process $procB -TimeoutMs 30000 -Label 'Updater'

        Assert-Equal 1 $exitB 'rooted manifest path exit code'
        Assert-Equal 'error:INVALID_MANIFEST_PATH' (Read-ResultTxt $fxAbs.ResultPath) 'rooted manifest path result.txt'

        # 10c: root path traversal ('..')
        $fxRootDot = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c10c-escape-root' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewReadyExe
        $planRootDot = (Read-Utf8Text $fxRootDot.PlanPath) | ConvertFrom-Json
        $planRootDot.root = "$($fxRootDot.CaseDir)\..\escaped-app"
        Write-Utf8NoBom -Path $fxRootDot.PlanPath -Content ($planRootDot | ConvertTo-Json -Depth 6)
        $hashRootDot = Get-Sha256Hex $fxRootDot.PlanPath

        $parentC = Start-BoundedHiddenProcess -FilePath $compiledMockParentExe -Arguments '50' -WorkingDirectory $binDir
        $procC = Start-BoundedHiddenProcess -FilePath $fxRootDot.UpdaterExe -Arguments "$($parentC.Id) $hashRootDot" -WorkingDirectory $fxRootDot.TxDir
        $null = Wait-BoundedProcess -Process $parentC -TimeoutMs 5000 -Label 'MockParent'
        $exitC = Wait-BoundedProcess -Process $procC -TimeoutMs 30000 -Label 'Updater'

        Assert-Equal 1 $exitC 'root traversal exit code'
        Assert-Equal 'error:INVALID_ROOT_PATH' (Read-ResultTxt $fxRootDot.ResultPath) 'root traversal result.txt'

        # 10d: non-sibling root directory
        $fxSibling = New-UpdaterCaseFixture -CasesRoot $casesRoot -CaseId 'c10d-non-sibling' `
            -UpdaterSourceExe $compiledUpdaterExe -OldMockExe $compiledOldExe -NewMockExe $compiledNewReadyExe
        $planSib = (Read-Utf8Text $fxSibling.PlanPath) | ConvertFrom-Json
        $planSib.root = Join-Path $fxSibling.CaseDir 'nested\app'
        Write-Utf8NoBom -Path $fxSibling.PlanPath -Content ($planSib | ConvertTo-Json -Depth 6)
        $hashSib = Get-Sha256Hex $fxSibling.PlanPath

        $parentD = Start-BoundedHiddenProcess -FilePath $compiledMockParentExe -Arguments '50' -WorkingDirectory $binDir
        $procD = Start-BoundedHiddenProcess -FilePath $fxSibling.UpdaterExe -Arguments "$($parentD.Id) $hashSib" -WorkingDirectory $fxSibling.TxDir
        $null = Wait-BoundedProcess -Process $parentD -TimeoutMs 5000 -Label 'MockParent'
        $exitD = Wait-BoundedProcess -Process $procD -TimeoutMs 30000 -Label 'Updater'

        Assert-Equal 1 $exitD 'non-sibling root exit code'
        Assert-Equal 'error:ROOT_NOT_SIBLING' (Read-ResultTxt $fxSibling.ResultPath) 'non-sibling root result.txt'
    }

    $passedCount = @($results | Where-Object { $_.Passed }).Count
    $failedCount = @($results | Where-Object { -not $_.Passed }).Count
    Write-Host ''
    Write-Host "Summary: $passedCount passed, $failedCount failed (total $($results.Count))"

    if ($failedCount -gt 0) {
        exit 1
    }
    exit 0
}
finally {
    foreach ($p in $script:TrackedProcesses) {
        try {
            if ($null -ne $p -and -not $p.HasExited) {
                $p.Kill()
            }
        }
        catch {}
        try {
            if ($null -ne $p) {
                $p.Dispose()
            }
        }
        catch {}
    }

    if (-not $KeepTemp -and (Test-Path -LiteralPath $testRoot)) {
        try {
            if ((Resolve-Path -LiteralPath $testRoot).Path -ne (Join-Path (Resolve-Path -LiteralPath $testBaseDir).Path $runId)) { throw 'Invalid test root' }
            Remove-Item -LiteralPath $testRoot -Recurse -Force -ErrorAction SilentlyContinue
        }
        catch {}
    }
}
