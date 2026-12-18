using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using Microsoft.Win32;

namespace InvoicePlatformUpdater
{
    internal sealed class ManifestEntry
    {
        public string RelPath;
        public long Size;
        public string Sha256;
    }

    internal sealed class UpdatePlan
    {
        public string RootDir;
        public bool Installed;
        public string Version;
        public string Nonce;
        public List<ManifestEntry> Files;
        public List<ManifestEntry> OldFiles;
    }

    internal sealed class UpdaterException : Exception
    {
        public readonly string Code;

        public UpdaterException(string code)
            : base(code)
        {
            Code = code;
        }
    }

    internal static class NativeMethods
    {
        public const uint SEM_FAILCRITICALERRORS = 0x0001;
        public const uint SEM_NOGPFAULTERRORBOX = 0x0002;
        public const uint SEM_NOOPENFILEERRORBOX = 0x8000;

        public const int ERROR_INVALID_FUNCTION = 1;
        public const int ERROR_HANDLE_EOF = 38;
        public const int ERROR_NOT_SUPPORTED = 50;

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        public struct WIN32_FIND_STREAM_DATA
        {
            public long StreamSize;
            [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 296)]
            public string cStreamName;
        }

        [DllImport("kernel32.dll")]
        public static extern uint SetErrorMode(uint uMode);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern IntPtr FindFirstStreamW(
            string lpFileName,
            int InfoLevel,
            out WIN32_FIND_STREAM_DATA lpFindStreamData,
            uint dwFlags);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern bool FindNextStreamW(
            IntPtr hFindStream,
            out WIN32_FIND_STREAM_DATA lpFindStreamData);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool FindClose(IntPtr hFindStream);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        public static extern IntPtr CreateJobObjectW(IntPtr lpJobAttributes, string lpName);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool TerminateJobObject(IntPtr hJob, uint uExitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        public static extern bool CloseHandle(IntPtr hObject);
    }

    internal static class Program
    {
        private const string MainExeName = "InvoicePlatformSpike.exe";
        private const string TxDirPrefix = ".invoice-update-";
        private const string PlanFileName = "plan.json";
        private const string StateFileName = "state.json";
        private const string ReadyFileName = "ready.txt";
        private const string ResultFileName = "result.txt";
        private const string StageDirName = "stage";
        private const string BackupDirName = "backup";

        private const int ParentExitTimeoutMs = 30000;
        private const int ChildReadyTimeoutMs = 150000;
        private const int PollIntervalMs = 200;
        private const int MaxPlanBytes = 64 * 1024 * 1024;
        private const int MaxReadyBytes = 256;

        private static readonly Regex LowerHex64Regex = new Regex("^[0-9a-f]{64}$", RegexOptions.CultureInvariant);
        private static readonly Regex LowerHex32Regex = new Regex("^[0-9a-f]{32}$", RegexOptions.CultureInvariant);
        private static readonly Regex VersionRegex = new Regex("^[0-9]+\\.[0-9]+\\.[0-9]+(?:-[0-9A-Za-z.-]+)?$", RegexOptions.CultureInvariant);
        private static readonly Regex DriveRootRegex = new Regex("^[A-Za-z]:\\\\", RegexOptions.CultureInvariant);
        private static readonly HashSet<string> ReservedDeviceNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "CON", "PRN", "AUX", "NUL",
            "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
            "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"
        };

        private static int Main(string[] args)
        {
            NativeMethods.SetErrorMode(
                NativeMethods.SEM_FAILCRITICALERRORS |
                NativeMethods.SEM_NOGPFAULTERRORBOX |
                NativeMethods.SEM_NOOPENFILEERRORBOX);

            string txDir = null;
            bool stateAllowed = false;
            UpdatePlan plan = null;

            try
            {
                string exePath = Assembly.GetExecutingAssembly().Location;
                if (string.IsNullOrEmpty(exePath))
                {
                    return 1;
                }

                string rawTxDir = Path.GetDirectoryName(exePath);
                if (string.IsNullOrEmpty(rawTxDir))
                {
                    return 1;
                }

                txDir = Path.GetFullPath(rawTxDir).TrimEnd('\\');
                if (Directory.Exists(txDir))
                {
                    Environment.CurrentDirectory = txDir;
                }

                if (args == null || args.Length != 2)
                {
                    throw new UpdaterException("INVALID_ARGS");
                }

                bool recoverMode = false;
                int parentPid = 0;
                string expectedPlanHash;

                if (string.Equals(args[0], "--recover", StringComparison.Ordinal))
                {
                    recoverMode = true;
                    expectedPlanHash = args[1];
                }
                else
                {
                    if (!int.TryParse(args[0], NumberStyles.None, CultureInfo.InvariantCulture, out parentPid) || parentPid <= 0)
                    {
                        throw new UpdaterException("INVALID_PARENT_PID");
                    }

                    int currentPid = Process.GetCurrentProcess().Id;
                    if (parentPid == currentPid)
                    {
                        throw new UpdaterException("INVALID_PARENT_PID");
                    }

                    expectedPlanHash = args[1];
                }

                if (string.IsNullOrEmpty(expectedPlanHash) || !LowerHex64Regex.IsMatch(expectedPlanHash))
                {
                    throw new UpdaterException("INVALID_PLAN_HASH_ARG");
                }

                plan = LoadAndValidatePlan(txDir, expectedPlanHash);
                stateAllowed = true;

                string mutexName = "Local\\InvoicePlatformSpikeUpdater_" +
                    Sha256Hex(Encoding.UTF8.GetBytes(plan.RootDir.ToLowerInvariant())).Substring(0, 16);

                using (Mutex mutex = new Mutex(false, mutexName))
                {
                    bool acquired = false;
                    try
                    {
                        acquired = mutex.WaitOne(0, false);
                    }
                    catch (AbandonedMutexException)
                    {
                        acquired = true;
                    }

                    if (!acquired)
                    {
                        throw new UpdaterException("UPDATER_BUSY");
                    }

                    try
                    {
                        if (recoverMode)
                        {
                            return RunRecover(txDir, plan);
                        }

                        return RunUpdate(txDir, parentPid, plan);
                    }
                    finally
                    {
                        try
                        {
                            mutex.ReleaseMutex();
                        }
                        catch
                        {
                        }
                    }
                }
            }
            catch (UpdaterException ex)
            {
                if (!string.Equals(ex.Code, "UPDATER_BUSY", StringComparison.Ordinal) &&
                    !string.Equals(ex.Code, "TRANSACTION_ALREADY_STARTED", StringComparison.Ordinal))
                {
                    SafeWriteFailure(txDir, stateAllowed, plan, ex.Code);
                }
                return 1;
            }
            catch
            {
                SafeWriteFailure(txDir, stateAllowed, plan, "UNEXPECTED_FAILURE");
                return 1;
            }
        }

        private static int RunUpdate(string txDir, int parentPid, UpdatePlan plan)
        {
            string statePath = Path.Combine(txDir, StateFileName);
            if (File.Exists(statePath))
            {
                throw new UpdaterException("TRANSACTION_ALREADY_STARTED");
            }

            string stageDir = Path.Combine(txDir, StageDirName);
            string backupDir = Path.Combine(txDir, BackupDirName);
            string readyPath = Path.Combine(txDir, ReadyFileName);
            string rootDir = plan.RootDir;

            if (Directory.Exists(backupDir) || File.Exists(backupDir))
            {
                throw new UpdaterException("BACKUP_ALREADY_EXISTS");
            }

            if (File.Exists(readyPath) || Directory.Exists(readyPath))
            {
                throw new UpdaterException("STALE_READY_FILE");
            }

            VerifyDirectoryAgainstManifest(stageDir, plan.Files, false);
            VerifyDirectoryAgainstManifest(rootDir, plan.OldFiles, true);

            WaitForParentExit(parentPid, ParentExitTimeoutMs);

            WriteState(txDir, plan, "swapping_to_backup", "in_progress", null, false, false, 0);
            if (!TryMoveDirectoryWithRetry(rootDir, backupDir, 10, 500))
            {
                WriteState(txDir, plan, "failed_before_swap", "failed", "MOVE_ROOT_TO_BACKUP_FAILED", false, false, 0);
                throw new UpdaterException("MOVE_ROOT_TO_BACKUP_FAILED");
            }

            WriteState(txDir, plan, "swapping_stage_to_root", "in_progress", null, false, false, 0);
            if (!TryMoveDirectoryWithRetry(stageDir, rootDir, 10, 500))
            {
                bool restored = TryMoveDirectoryWithRetry(backupDir, rootDir, 20, 500);
                if (restored)
                {
                    TryStartOldApp(rootDir);
                    WriteState(txDir, plan, "rolled_back", "rolled_back", "MOVE_STAGE_TO_ROOT_FAILED", false, false, 0);
                    throw new UpdaterException("MOVE_STAGE_TO_ROOT_FAILED");
                }

                WriteState(txDir, plan, "rollback_failed", "failed", "ROLLBACK_MOVE_FAILED", false, false, 0);
                throw new UpdaterException("ROLLBACK_MOVE_FAILED");
            }

            WriteState(txDir, plan, "starting_new", "in_progress", null, false, false, 0);

            string newExePath = Path.Combine(rootDir, MainExeName);
            Process childProc = null;
            IntPtr jobHandle = IntPtr.Zero;

            try
            {
                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = newExePath;
                psi.Arguments = "--invoice-update-ready=" + plan.Nonce;
                psi.WorkingDirectory = rootDir;
                psi.UseShellExecute = false;

                try
                {
                    childProc = Process.Start(psi);
                }
                catch
                {
                    childProc = null;
                }

                if (childProc == null)
                {
                    RollbackAfterSwap(txDir, plan, rootDir, stageDir, backupDir, null, IntPtr.Zero, "SPAWN_NEW_FAILED", false);
                    throw new UpdaterException("SPAWN_NEW_FAILED");
                }

                jobHandle = TryAttachJobObject(childProc);
                WriteState(txDir, plan, "waiting_ready", "in_progress", null, false, false, childProc.Id);

                Stopwatch sw = Stopwatch.StartNew();
                while (true)
                {
                    if (IsReadyFileValid(readyPath, plan.Nonce))
                    {
                        CloseJobHandle(ref jobHandle);
                        bool regUpdated = UpdateRegistryIfInstalled(plan);
                        WriteState(txDir, plan, "completed", "ok", null, regUpdated, false, childProc.Id);
                        WriteResultFile(txDir, "ok");
                        return 0;
                    }

                    bool exited = false;
                    try
                    {
                        exited = childProc.HasExited;
                    }
                    catch
                    {
                        exited = true;
                    }

                    if (exited)
                    {
                        Thread.Sleep(100);
                        if (IsReadyFileValid(readyPath, plan.Nonce))
                        {
                            CloseJobHandle(ref jobHandle);
                            bool regUpdated = UpdateRegistryIfInstalled(plan);
                            WriteState(txDir, plan, "completed", "ok", null, regUpdated, false, childProc.Id);
                            WriteResultFile(txDir, "ok");
                            return 0;
                        }

                        RollbackAfterSwap(txDir, plan, rootDir, stageDir, backupDir, childProc, jobHandle, "NEW_PROCESS_EXITED_BEFORE_READY", false);
                        throw new UpdaterException("NEW_PROCESS_EXITED_BEFORE_READY");
                    }

                    if (sw.ElapsedMilliseconds >= ChildReadyTimeoutMs)
                    {
                        if (IsReadyFileValid(readyPath, plan.Nonce))
                        {
                            CloseJobHandle(ref jobHandle);
                            bool regUpdated = UpdateRegistryIfInstalled(plan);
                            WriteState(txDir, plan, "completed", "ok", null, regUpdated, false, childProc.Id);
                            WriteResultFile(txDir, "ok");
                            return 0;
                        }

                        RollbackAfterSwap(txDir, plan, rootDir, stageDir, backupDir, childProc, jobHandle, "READY_TIMEOUT", false);
                        throw new UpdaterException("READY_TIMEOUT");
                    }

                    Thread.Sleep(PollIntervalMs);
                }
            }
            finally
            {
                CloseJobHandle(ref jobHandle);
                if (childProc != null)
                {
                    childProc.Dispose();
                }
            }
        }

        private static int RunRecover(string txDir, UpdatePlan plan)
        {
            string rootDir = plan.RootDir;
            string stageDir = Path.Combine(txDir, StageDirName);
            string backupDir = Path.Combine(txDir, BackupDirName);
            string readyPath = Path.Combine(txDir, ReadyFileName);

            bool rootExists = Directory.Exists(rootDir);
            bool stageExists = Directory.Exists(stageDir);
            bool backupExists = Directory.Exists(backupDir);

            if (File.Exists(rootDir) || File.Exists(stageDir) || File.Exists(backupDir))
            {
                throw new UpdaterException("INVALID_DIRECTORY_TYPE");
            }

            if (rootExists) EnsureNotReparsePoint(rootDir);
            if (stageExists) EnsureNotReparsePoint(stageDir);
            if (backupExists) EnsureNotReparsePoint(backupDir);

            bool readyValid = IsReadyFileValid(readyPath, plan.Nonce);

            // Case 1: Swap never happened (root + stage, no backup)
            if (rootExists && stageExists && !backupExists)
            {
                VerifyDirectoryAgainstManifest(rootDir, plan.OldFiles, true);
                VerifyDirectoryAgainstManifest(stageDir, plan.Files, false);

                string prevError = ReadStateErrorCode(txDir);
                string code = string.IsNullOrEmpty(prevError) ? "RECOVERED_NO_SWAP" : prevError;
                WriteState(txDir, plan, "recovered_no_swap", "rolled_back", code, false, true, 0);
                WriteResultFile(txDir, "error:" + code);
                return 0;
            }

            // Case 2: Interrupted between root -> backup and stage -> root (no root, stage + backup)
            if (!rootExists && stageExists && backupExists)
            {
                VerifyDirectoryAgainstManifest(backupDir, plan.OldFiles, true);
                if (!TryMoveDirectoryWithRetry(backupDir, rootDir, 20, 500))
                {
                    WriteState(txDir, plan, "rollback_failed", "failed", "RECOVER_RESTORE_BACKUP_FAILED", false, true, 0);
                    throw new UpdaterException("RECOVER_RESTORE_BACKUP_FAILED");
                }

                WriteState(txDir, plan, "rolled_back", "rolled_back", "RECOVERED_ROLLED_BACK", false, true, 0);
                WriteResultFile(txDir, "error:RECOVERED_ROLLED_BACK");
                return 0;
            }

            // Case 3: Interrupted after stage -> root (root + backup, no stage)
            if (rootExists && !stageExists && backupExists)
            {
                if (readyValid)
                {
                    VerifyDirectoryAgainstManifest(rootDir, plan.Files, false);
                    bool regUpdated = UpdateRegistryIfInstalled(plan);
                    WriteState(txDir, plan, "completed", "ok", null, regUpdated, true, 0);
                    WriteResultFile(txDir, "ok");
                    return 0;
                }

                VerifyDirectoryAgainstManifest(backupDir, plan.OldFiles, true);

                if (!TryMoveDirectoryWithRetry(rootDir, stageDir, 20, 500))
                {
                    WriteState(txDir, plan, "rollback_failed", "failed", "RECOVER_MOVE_ROOT_TO_STAGE_FAILED", false, true, 0);
                    throw new UpdaterException("RECOVER_MOVE_ROOT_TO_STAGE_FAILED");
                }

                if (!TryMoveDirectoryWithRetry(backupDir, rootDir, 20, 500))
                {
                    WriteState(txDir, plan, "rollback_failed", "failed", "RECOVER_RESTORE_BACKUP_FAILED", false, true, 0);
                    throw new UpdaterException("RECOVER_RESTORE_BACKUP_FAILED");
                }

                WriteState(txDir, plan, "rolled_back", "rolled_back", "RECOVERED_ROLLED_BACK", false, true, 0);
                WriteResultFile(txDir, "error:RECOVERED_ROLLED_BACK");
                return 0;
            }

            // Case 4: Interrupted during rollback (no root, no stage, backup exists)
            if (!rootExists && !stageExists && backupExists)
            {
                VerifyDirectoryAgainstManifest(backupDir, plan.OldFiles, true);
                if (!TryMoveDirectoryWithRetry(backupDir, rootDir, 20, 500))
                {
                    WriteState(txDir, plan, "rollback_failed", "failed", "RECOVER_RESTORE_BACKUP_FAILED", false, true, 0);
                    throw new UpdaterException("RECOVER_RESTORE_BACKUP_FAILED");
                }

                WriteState(txDir, plan, "rolled_back", "rolled_back", "RECOVERED_ROLLED_BACK", false, true, 0);
                WriteResultFile(txDir, "error:RECOVERED_ROLLED_BACK");
                return 0;
            }

            // Case 5: Only root exists (e.g. completed and main already cleaned backup)
            if (rootExists && !stageExists && !backupExists)
            {
                if (readyValid)
                {
                    VerifyDirectoryAgainstManifest(rootDir, plan.Files, false);
                    bool regUpdated = UpdateRegistryIfInstalled(plan);
                    WriteState(txDir, plan, "completed", "ok", null, regUpdated, true, 0);
                    WriteResultFile(txDir, "ok");
                    return 0;
                }

                throw new UpdaterException("INCONSISTENT_STATE");
            }

            throw new UpdaterException("INCONSISTENT_STATE");
        }

        private static void RollbackAfterSwap(
            string txDir,
            UpdatePlan plan,
            string rootDir,
            string stageDir,
            string backupDir,
            Process childProc,
            IntPtr jobHandle,
            string errorCode,
            bool isRecover)
        {
            WriteState(txDir, plan, "rolling_back", "in_progress", errorCode, false, isRecover, childProc != null ? SafeGetPid(childProc) : 0);

            if (childProc != null)
            {
                StopSpawnedChildOnly(childProc, jobHandle);
            }

            if (!TryMoveDirectoryWithRetry(rootDir, stageDir, 20, 500))
            {
                WriteState(txDir, plan, "rollback_failed", "failed", "ROLLBACK_MOVE_FAILED", false, isRecover, 0);
                throw new UpdaterException("ROLLBACK_MOVE_FAILED");
            }

            if (!TryMoveDirectoryWithRetry(backupDir, rootDir, 20, 500))
            {
                WriteState(txDir, plan, "rollback_failed", "failed", "ROLLBACK_RESTORE_FAILED", false, isRecover, 0);
                throw new UpdaterException("ROLLBACK_RESTORE_FAILED");
            }

            TryStartOldApp(rootDir);
            WriteState(txDir, plan, "rolled_back", "rolled_back", errorCode, false, isRecover, 0);
        }

        private static int SafeGetPid(Process p)
        {
            try
            {
                return p.Id;
            }
            catch
            {
                return 0;
            }
        }

        private static void StopSpawnedChildOnly(Process childProc, IntPtr jobHandle)
        {
            try
            {
                if (!childProc.HasExited)
                {
                    try
                    {
                        childProc.CloseMainWindow();
                    }
                    catch
                    {
                    }

                    try
                    {
                        childProc.WaitForExit(2000);
                    }
                    catch
                    {
                    }
                }

                if (!childProc.HasExited)
                {
                    if (jobHandle != IntPtr.Zero)
                    {
                        NativeMethods.TerminateJobObject(jobHandle, 1);
                    }

                    try
                    {
                        if (!childProc.HasExited)
                        {
                            childProc.Kill();
                        }
                    }
                    catch
                    {
                    }

                    try
                    {
                        childProc.WaitForExit(5000);
                    }
                    catch
                    {
                    }
                }
            }
            catch
            {
            }
        }

        private static IntPtr TryAttachJobObject(Process proc)
        {
            IntPtr job = IntPtr.Zero;
            try
            {
                job = NativeMethods.CreateJobObjectW(IntPtr.Zero, null);
                if (job == IntPtr.Zero)
                {
                    return IntPtr.Zero;
                }

                if (!NativeMethods.AssignProcessToJobObject(job, proc.Handle))
                {
                    NativeMethods.CloseHandle(job);
                    return IntPtr.Zero;
                }

                return job;
            }
            catch
            {
                if (job != IntPtr.Zero)
                {
                    NativeMethods.CloseHandle(job);
                }
                return IntPtr.Zero;
            }
        }

        private static void CloseJobHandle(ref IntPtr jobHandle)
        {
            if (jobHandle != IntPtr.Zero)
            {
                NativeMethods.CloseHandle(jobHandle);
                jobHandle = IntPtr.Zero;
            }
        }

        private static void TryStartOldApp(string rootDir)
        {
            try
            {
                string oldExePath = Path.Combine(rootDir, MainExeName);
                if (!File.Exists(oldExePath))
                {
                    return;
                }

                if ((File.GetAttributes(oldExePath) & FileAttributes.ReparsePoint) != 0)
                {
                    return;
                }

                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = oldExePath;
                psi.WorkingDirectory = rootDir;
                psi.UseShellExecute = false;

                using (Process p = Process.Start(psi))
                {
                }
            }
            catch
            {
            }
        }

        private static void WaitForParentExit(int parentPid, int timeoutMs)
        {
            Process parentProc = null;
            try
            {
                try
                {
                    parentProc = Process.GetProcessById(parentPid);
                }
                catch (ArgumentException)
                {
                    return;
                }

                try
                {
                    if (parentProc.HasExited)
                    {
                        return;
                    }

                    if (!parentProc.WaitForExit(timeoutMs))
                    {
                        throw new UpdaterException("PARENT_EXIT_TIMEOUT");
                    }
                }
                catch (UpdaterException)
                {
                    throw;
                }
                catch
                {
                    throw new UpdaterException("PARENT_WAIT_FAILED");
                }
            }
            finally
            {
                if (parentProc != null)
                {
                    parentProc.Dispose();
                }
            }
        }

        private static bool TryMoveDirectoryWithRetry(string sourceDir, string destDir, int maxAttempts, int delayMs)
        {
            for (int attempt = 0; attempt < maxAttempts; attempt++)
            {
                try
                {
                    Directory.Move(sourceDir, destDir);
                    return true;
                }
                catch (IOException)
                {
                }
                catch (UnauthorizedAccessException)
                {
                }

                if (attempt + 1 < maxAttempts)
                {
                    Thread.Sleep(delayMs);
                }
            }

            return false;
        }

        private static UpdatePlan LoadAndValidatePlan(string txDir, string expectedPlanHash)
        {
            EnsureNotReparsePoint(txDir);
            EnsureNoUnexpectedAds(txDir, false);

            string planPath = Path.Combine(txDir, PlanFileName);
            if (!File.Exists(planPath))
            {
                throw new UpdaterException("PLAN_NOT_FOUND");
            }

            EnsureNotReparsePoint(planPath);
            EnsureNoUnexpectedAds(planPath, false);

            FileInfo planInfo = new FileInfo(planPath);
            if (planInfo.Length <= 0 || planInfo.Length > MaxPlanBytes)
            {
                throw new UpdaterException("PLAN_SIZE_INVALID");
            }

            byte[] rawBytes = File.ReadAllBytes(planPath);
            string actualHash = Sha256Hex(rawBytes);
            if (!string.Equals(actualHash, expectedPlanHash, StringComparison.Ordinal))
            {
                throw new UpdaterException("PLAN_HASH_MISMATCH");
            }

            string jsonText;
            try
            {
                UTF8Encoding strictUtf8 = new UTF8Encoding(false, true);
                jsonText = strictUtf8.GetString(rawBytes);
            }
            catch
            {
                throw new UpdaterException("PLAN_ENCODING_INVALID");
            }

            if (jsonText.Length > 0 && jsonText[0] == '\uFEFF')
            {
                jsonText = jsonText.Substring(1);
            }

            Dictionary<string, object> rootObj;
            try
            {
                JavaScriptSerializer serializer = new JavaScriptSerializer();
                serializer.MaxJsonLength = MaxPlanBytes;
                serializer.RecursionLimit = 32;
                rootObj = serializer.DeserializeObject(jsonText) as Dictionary<string, object>;
            }
            catch
            {
                throw new UpdaterException("PLAN_JSON_INVALID");
            }

            if (rootObj == null)
            {
                throw new UpdaterException("PLAN_JSON_INVALID");
            }

            string rootStr = GetRequiredString(rootObj, "root", "PLAN_SCHEMA_INVALID");
            bool installed = GetRequiredBool(rootObj, "installed", "PLAN_SCHEMA_INVALID");
            string version = GetRequiredString(rootObj, "version", "PLAN_SCHEMA_INVALID");
            string nonce = GetRequiredString(rootObj, "nonce", "PLAN_SCHEMA_INVALID");

            if (version.Length > 64 || !VersionRegex.IsMatch(version))
            {
                throw new UpdaterException("PLAN_VERSION_INVALID");
            }

            if (!LowerHex32Regex.IsMatch(nonce))
            {
                throw new UpdaterException("PLAN_NONCE_INVALID");
            }

            string expectedTxName = TxDirPrefix + nonce;
            string actualTxName = Path.GetFileName(txDir);
            if (!string.Equals(actualTxName, expectedTxName, StringComparison.Ordinal))
            {
                throw new UpdaterException("TX_DIR_NONCE_MISMATCH");
            }

            string normalizedRoot = ValidateAndNormalizeRootDir(rootStr);
            string rootParent = Path.GetDirectoryName(normalizedRoot);
            string txParent = Path.GetDirectoryName(txDir);

            if (string.IsNullOrEmpty(rootParent) || string.IsNullOrEmpty(txParent))
            {
                throw new UpdaterException("INVALID_ROOT_PARENT");
            }

            if (!string.Equals(rootParent, txParent, StringComparison.OrdinalIgnoreCase))
            {
                throw new UpdaterException("ROOT_NOT_SIBLING");
            }

            if (string.Equals(normalizedRoot, txDir, StringComparison.OrdinalIgnoreCase))
            {
                throw new UpdaterException("ROOT_OVERLAPS_TX_DIR");
            }

            string rootLeaf = Path.GetFileName(normalizedRoot);
            if (string.IsNullOrEmpty(rootLeaf) ||
                rootLeaf.StartsWith(TxDirPrefix, StringComparison.OrdinalIgnoreCase))
            {
                throw new UpdaterException("INVALID_ROOT_NAME");
            }

            List<ManifestEntry> files = ParseManifestList(rootObj, "files");
            List<ManifestEntry> oldFiles = ParseManifestList(rootObj, "oldFiles");

            if (!ContainsMainExe(files) || !ContainsMainExe(oldFiles))
            {
                throw new UpdaterException("MISSING_MAIN_EXE_IN_MANIFEST");
            }

            UpdatePlan plan = new UpdatePlan();
            plan.RootDir = normalizedRoot;
            plan.Installed = installed;
            plan.Version = version;
            plan.Nonce = nonce;
            plan.Files = files;
            plan.OldFiles = oldFiles;
            return plan;
        }

        private static bool ContainsMainExe(List<ManifestEntry> entries)
        {
            for (int i = 0; i < entries.Count; i++)
            {
                if (string.Equals(entries[i].RelPath, MainExeName, StringComparison.OrdinalIgnoreCase))
                {
                    return true;
                }
            }
            return false;
        }

        private static string ValidateAndNormalizeRootDir(string rawRoot)
        {
            if (string.IsNullOrEmpty(rawRoot) || rawRoot.Length > 240)
            {
                throw new UpdaterException("INVALID_ROOT_PATH");
            }

            for (int i = 0; i < rawRoot.Length; i++)
            {
                if (rawRoot[i] < 32)
                {
                    throw new UpdaterException("INVALID_ROOT_PATH");
                }
            }

            if (rawRoot.IndexOf('/') >= 0)
            {
                throw new UpdaterException("INVALID_ROOT_PATH");
            }

            if (rawRoot.StartsWith("\\\\", StringComparison.Ordinal) || !DriveRootRegex.IsMatch(rawRoot))
            {
                throw new UpdaterException("INVALID_ROOT_PATH");
            }

            string[] parts = rawRoot.Split('\\');
            for (int i = 1; i < parts.Length; i++)
            {
                string seg = parts[i];
                if (seg.Length == 0 && i == parts.Length - 1)
                {
                    continue;
                }
                if (seg.Length == 0 || seg == "." || seg == ".." || seg.IndexOf(':') >= 0)
                {
                    throw new UpdaterException("INVALID_ROOT_PATH");
                }
                if (seg.EndsWith(" ", StringComparison.Ordinal) || seg.EndsWith(".", StringComparison.Ordinal))
                {
                    throw new UpdaterException("INVALID_ROOT_PATH");
                }
            }

            string full;
            try
            {
                full = Path.GetFullPath(rawRoot).TrimEnd('\\');
            }
            catch
            {
                throw new UpdaterException("INVALID_ROOT_PATH");
            }

            if (full.Length <= 3 || !DriveRootRegex.IsMatch(full + "\\"))
            {
                throw new UpdaterException("INVALID_ROOT_PATH");
            }

            return full;
        }

        private static List<ManifestEntry> ParseManifestList(Dictionary<string, object> rootObj, string key)
        {
            object rawListObj;
            if (!rootObj.TryGetValue(key, out rawListObj))
            {
                throw new UpdaterException("PLAN_SCHEMA_INVALID");
            }

            IEnumerable items = rawListObj as IEnumerable;
            if (items == null || rawListObj is string || rawListObj is IDictionary)
            {
                throw new UpdaterException("PLAN_SCHEMA_INVALID");
            }

            List<ManifestEntry> result = new List<ManifestEntry>();
            HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            foreach (object itemObj in items)
            {
                Dictionary<string, object> item = itemObj as Dictionary<string, object>;
                if (item == null)
                {
                    throw new UpdaterException("PLAN_SCHEMA_INVALID");
                }

                string rawPath = GetRequiredString(item, "path", "PLAN_SCHEMA_INVALID");
                long size = GetRequiredNonNegativeInt64(item, "size", "PLAN_SCHEMA_INVALID");
                string sha256 = GetRequiredString(item, "sha256", "PLAN_SCHEMA_INVALID");

                if (!LowerHex64Regex.IsMatch(sha256))
                {
                    throw new UpdaterException("PLAN_HASH_INVALID");
                }

                string normalizedRel = ValidateAndNormalizeRelPath(rawPath);
                if (!seen.Add(normalizedRel))
                {
                    throw new UpdaterException("DUPLICATE_MANIFEST_PATH");
                }

                ManifestEntry entry = new ManifestEntry();
                entry.RelPath = normalizedRel;
                entry.Size = size;
                entry.Sha256 = sha256;
                result.Add(entry);
            }

            if (result.Count == 0)
            {
                throw new UpdaterException("EMPTY_MANIFEST");
            }

            return result;
        }

        private static string ValidateAndNormalizeRelPath(string rawPath)
        {
            if (string.IsNullOrEmpty(rawPath))
            {
                throw new UpdaterException("INVALID_MANIFEST_PATH");
            }

            if (rawPath.IndexOf(':') >= 0)
            {
                throw new UpdaterException("INVALID_MANIFEST_PATH");
            }

            if (rawPath.StartsWith("/", StringComparison.Ordinal) ||
                rawPath.StartsWith("\\", StringComparison.Ordinal) ||
                rawPath.EndsWith("/", StringComparison.Ordinal) ||
                rawPath.EndsWith("\\", StringComparison.Ordinal))
            {
                throw new UpdaterException("INVALID_MANIFEST_PATH");
            }

            if (Path.IsPathRooted(rawPath))
            {
                throw new UpdaterException("INVALID_MANIFEST_PATH");
            }

            char[] invalidChars = Path.GetInvalidFileNameChars();
            string[] segments = rawPath.Split(new char[] { '/', '\\' }, StringSplitOptions.None);
            for (int i = 0; i < segments.Length; i++)
            {
                string seg = segments[i];
                if (string.IsNullOrEmpty(seg) || seg == "." || seg == "..")
                {
                    throw new UpdaterException("INVALID_MANIFEST_PATH");
                }

                if (seg.EndsWith(" ", StringComparison.Ordinal) || seg.EndsWith(".", StringComparison.Ordinal))
                {
                    throw new UpdaterException("INVALID_MANIFEST_PATH");
                }

                for (int c = 0; c < seg.Length; c++)
                {
                    char ch = seg[c];
                    if (ch < 32 || Array.IndexOf(invalidChars, ch) >= 0)
                    {
                        throw new UpdaterException("INVALID_MANIFEST_PATH");
                    }
                }

                int dotIdx = seg.IndexOf('.');
                string baseName = dotIdx >= 0 ? seg.Substring(0, dotIdx) : seg;
                if (ReservedDeviceNames.Contains(baseName))
                {
                    throw new UpdaterException("INVALID_MANIFEST_PATH");
                }
            }

            string normalized = string.Join("\\", segments);
            string anchor = "C:\\anchor\\";
            string combined = Path.GetFullPath(Path.Combine(anchor, normalized));
            if (!combined.StartsWith(anchor, StringComparison.OrdinalIgnoreCase))
            {
                throw new UpdaterException("PATH_ESCAPE_DETECTED");
            }

            return normalized;
        }

        private static string GetRequiredString(Dictionary<string, object> dict, string key, string errCode)
        {
            object val;
            if (!dict.TryGetValue(key, out val))
            {
                throw new UpdaterException(errCode);
            }

            string str = val as string;
            if (string.IsNullOrEmpty(str))
            {
                throw new UpdaterException(errCode);
            }

            return str;
        }

        private static bool GetRequiredBool(Dictionary<string, object> dict, string key, string errCode)
        {
            object val;
            if (!dict.TryGetValue(key, out val) || !(val is bool))
            {
                throw new UpdaterException(errCode);
            }

            return (bool)val;
        }

        private static long GetRequiredNonNegativeInt64(Dictionary<string, object> dict, string key, string errCode)
        {
            object val;
            if (!dict.TryGetValue(key, out val) || val == null)
            {
                throw new UpdaterException(errCode);
            }

            long num;
            if (val is int)
            {
                num = (int)val;
            }
            else if (val is long)
            {
                num = (long)val;
            }
            else if (val is decimal)
            {
                decimal dec = (decimal)val;
                if (decimal.Truncate(dec) != dec || dec < 0 || dec > long.MaxValue)
                {
                    throw new UpdaterException(errCode);
                }
                num = (long)dec;
            }
            else
            {
                throw new UpdaterException(errCode);
            }

            if (num < 0)
            {
                throw new UpdaterException(errCode);
            }

            return num;
        }

        private static void VerifyDirectoryAgainstManifest(string baseDir, List<ManifestEntry> entries, bool allowZoneIdentifierAds)
        {
            if (!Directory.Exists(baseDir))
            {
                throw new UpdaterException("DIRECTORY_MISSING");
            }

            EnsureNotReparsePoint(baseDir);

            Dictionary<string, ManifestEntry> expectedFiles = new Dictionary<string, ManifestEntry>(entries.Count, StringComparer.OrdinalIgnoreCase);
            HashSet<string> expectedDirs = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

            for (int i = 0; i < entries.Count; i++)
            {
                ManifestEntry entry = entries[i];
                expectedFiles[entry.RelPath] = entry;

                int idx = entry.RelPath.IndexOf('\\');
                while (idx >= 0)
                {
                    expectedDirs.Add(entry.RelPath.Substring(0, idx));
                    idx = entry.RelPath.IndexOf('\\', idx + 1);
                }
            }

            HashSet<string> seenFiles = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            Stack<string> dirStack = new Stack<string>();
            dirStack.Push(string.Empty);

            while (dirStack.Count > 0)
            {
                string relDir = dirStack.Pop();
                string fullDir = relDir.Length == 0 ? baseDir : Path.Combine(baseDir, relDir);

                EnsureNotReparsePoint(fullDir);
                EnsureNoUnexpectedAds(fullDir, false);

                DirectoryInfo dirInfo = new DirectoryInfo(fullDir);
                FileSystemInfo[] children;
                try
                {
                    children = dirInfo.GetFileSystemInfos();
                }
                catch
                {
                    throw new UpdaterException("DIRECTORY_READ_FAILED");
                }

                for (int i = 0; i < children.Length; i++)
                {
                    FileSystemInfo child = children[i];
                    if ((child.Attributes & FileAttributes.ReparsePoint) != 0)
                    {
                        throw new UpdaterException("REPARSE_POINT_DETECTED");
                    }

                    string relPath = relDir.Length == 0 ? child.Name : relDir + "\\" + child.Name;

                    if ((child.Attributes & FileAttributes.Directory) != 0)
                    {
                        if (!expectedDirs.Contains(relPath))
                        {
                            throw new UpdaterException("EXTRA_DIRECTORY_DETECTED");
                        }

                        dirStack.Push(relPath);
                    }
                    else
                    {
                        ManifestEntry expected;
                        if (!expectedFiles.TryGetValue(relPath, out expected))
                        {
                            throw new UpdaterException("EXTRA_FILE_DETECTED");
                        }

                        EnsureNoUnexpectedAds(child.FullName, allowZoneIdentifierAds);

                        FileInfo fi = new FileInfo(child.FullName);
                        if (fi.Length != expected.Size)
                        {
                            throw new UpdaterException("FILE_SIZE_MISMATCH");
                        }

                        string actualSha = Sha256File(child.FullName);
                        if (!string.Equals(actualSha, expected.Sha256, StringComparison.Ordinal))
                        {
                            throw new UpdaterException("FILE_HASH_MISMATCH");
                        }

                        seenFiles.Add(relPath);
                    }
                }
            }

            if (seenFiles.Count != entries.Count)
            {
                throw new UpdaterException("MISSING_FILE_IN_DIRECTORY");
            }
        }

        private static void EnsureNotReparsePoint(string path)
        {
            FileAttributes attrs;
            try
            {
                attrs = File.GetAttributes(path);
            }
            catch
            {
                throw new UpdaterException("PATH_ACCESS_FAILED");
            }

            if ((attrs & FileAttributes.ReparsePoint) != 0)
            {
                throw new UpdaterException("REPARSE_POINT_DETECTED");
            }
        }

        private static void EnsureNoUnexpectedAds(string path, bool allowZoneIdentifier)
        {
            NativeMethods.WIN32_FIND_STREAM_DATA data;
            IntPtr handle = NativeMethods.FindFirstStreamW(path, 0, out data, 0);
            if (handle == new IntPtr(-1))
            {
                int err = Marshal.GetLastWin32Error();
                if (err == NativeMethods.ERROR_HANDLE_EOF ||
                    err == NativeMethods.ERROR_INVALID_FUNCTION ||
                    err == NativeMethods.ERROR_NOT_SUPPORTED)
                {
                    return;
                }
                throw new UpdaterException("ADS_CHECK_FAILED");
            }

            try
            {
                while (true)
                {
                    string streamName = data.cStreamName;
                    if (!string.IsNullOrEmpty(streamName) &&
                        !string.Equals(streamName, "::$DATA", StringComparison.OrdinalIgnoreCase))
                    {
                        if (!allowZoneIdentifier ||
                            !string.Equals(streamName, ":Zone.Identifier:$DATA", StringComparison.OrdinalIgnoreCase))
                        {
                            throw new UpdaterException("ADS_DETECTED");
                        }
                    }

                    if (!NativeMethods.FindNextStreamW(handle, out data))
                    {
                        int err = Marshal.GetLastWin32Error();
                        if (err == NativeMethods.ERROR_HANDLE_EOF)
                        {
                            break;
                        }
                        throw new UpdaterException("ADS_CHECK_FAILED");
                    }
                }
            }
            finally
            {
                NativeMethods.FindClose(handle);
            }
        }

        private static bool IsReadyFileValid(string readyPath, string expectedNonce)
        {
            if (!File.Exists(readyPath))
            {
                return false;
            }

            try
            {
                if ((File.GetAttributes(readyPath) & FileAttributes.ReparsePoint) != 0)
                {
                    return false;
                }

                EnsureNoUnexpectedAds(readyPath, false);

                using (FileStream fs = new FileStream(readyPath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                {
                    if (fs.Length == 0 || fs.Length > MaxReadyBytes)
                    {
                        return false;
                    }

                    byte[] buf = new byte[fs.Length];
                    int offset = 0;
                    while (offset < buf.Length)
                    {
                        int read = fs.Read(buf, offset, buf.Length - offset);
                        if (read <= 0)
                        {
                            break;
                        }
                        offset += read;
                    }

                    UTF8Encoding strictUtf8 = new UTF8Encoding(false, true);
                    string content = strictUtf8.GetString(buf, 0, offset);
                    if (content.Length > 0 && content[0] == '\uFEFF')
                    {
                        content = content.Substring(1);
                    }

                    return string.Equals(content.Trim(), expectedNonce, StringComparison.Ordinal);
                }
            }
            catch
            {
                return false;
            }
        }

        private static bool UpdateRegistryIfInstalled(UpdatePlan plan)
        {
            if (!plan.Installed)
            {
                return false;
            }

            bool anyUpdated = false;
            HashSet<string> visited = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            RegistryView[] views = Environment.Is64BitOperatingSystem
                ? new RegistryView[] { RegistryView.Registry64, RegistryView.Registry32 }
                : new RegistryView[] { RegistryView.Default };

            for (int v = 0; v < views.Length; v++)
            {
                try
                {
                    using (RegistryKey hkcu = RegistryKey.OpenBaseKey(RegistryHive.CurrentUser, views[v]))
                    using (RegistryKey uninstallRoot = hkcu.OpenSubKey("Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall", false))
                    {
                        if (uninstallRoot == null)
                        {
                            continue;
                        }

                        string[] subKeyNames = uninstallRoot.GetSubKeyNames();
                        for (int i = 0; i < subKeyNames.Length; i++)
                        {
                            string subName = subKeyNames[i];
                            if (!visited.Add(subName))
                            {
                                continue;
                            }

                            try
                            {
                                using (RegistryKey roKey = uninstallRoot.OpenSubKey(subName, false))
                                {
                                    if (roKey == null)
                                    {
                                        continue;
                                    }

                                    string installLocation = roKey.GetValue("InstallLocation") as string;
                                    string normalizedLoc = TryNormalizeInstallLocation(installLocation);
                                    if (normalizedLoc == null)
                                    {
                                        continue;
                                    }

                                    if (!string.Equals(normalizedLoc, plan.RootDir, StringComparison.OrdinalIgnoreCase))
                                    {
                                        continue;
                                    }
                                }

                                using (RegistryKey rwKey = uninstallRoot.OpenSubKey(subName, true))
                                {
                                    if (rwKey != null)
                                    {
                                        rwKey.SetValue("DisplayVersion", plan.Version, RegistryValueKind.String);
                                        anyUpdated = true;
                                    }
                                }
                            }
                            catch (SecurityException)
                            {
                            }
                            catch (UnauthorizedAccessException)
                            {
                            }
                            catch
                            {
                            }
                        }
                    }
                }
                catch
                {
                }
            }

            return anyUpdated;
        }

        private static string TryNormalizeInstallLocation(string rawLocation)
        {
            if (string.IsNullOrEmpty(rawLocation))
            {
                return null;
            }

            string trimmed = rawLocation.Trim();
            if (trimmed.Length >= 2 && trimmed[0] == '"' && trimmed[trimmed.Length - 1] == '"')
            {
                trimmed = trimmed.Substring(1, trimmed.Length - 2).Trim();
            }

            if (string.IsNullOrEmpty(trimmed) || trimmed.IndexOf('/') >= 0 || !DriveRootRegex.IsMatch(trimmed))
            {
                return null;
            }

            try
            {
                return Path.GetFullPath(trimmed).TrimEnd('\\');
            }
            catch
            {
                return null;
            }
        }

        private static string Sha256Hex(byte[] data)
        {
            using (SHA256 sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(data);
                return BytesToLowerHex(hash);
            }
        }

        private static string Sha256File(string filePath)
        {
            byte[] buffer = new byte[262144];
            using (SHA256 sha = SHA256.Create())
            using (FileStream fs = new FileStream(filePath, FileMode.Open, FileAccess.Read, FileShare.Read, buffer.Length, FileOptions.SequentialScan))
            {
                int bytesRead;
                while ((bytesRead = fs.Read(buffer, 0, buffer.Length)) > 0)
                {
                    sha.TransformBlock(buffer, 0, bytesRead, null, 0);
                }
                sha.TransformFinalBlock(new byte[0], 0, 0);
                return BytesToLowerHex(sha.Hash);
            }
        }

        private static string BytesToLowerHex(byte[] bytes)
        {
            char[] chars = new char[bytes.Length * 2];
            const string hex = "0123456789abcdef";
            for (int i = 0; i < bytes.Length; i++)
            {
                byte b = bytes[i];
                chars[i * 2] = hex[b >> 4];
                chars[i * 2 + 1] = hex[b & 0x0F];
            }
            return new string(chars);
        }

        private static string ReadStateErrorCode(string txDir)
        {
            try
            {
                string statePath = Path.Combine(txDir, StateFileName);
                if (!File.Exists(statePath))
                {
                    return null;
                }

                string text = File.ReadAllText(statePath, new UTF8Encoding(false, true));
                JavaScriptSerializer serializer = new JavaScriptSerializer();
                Dictionary<string, object> dict = serializer.DeserializeObject(text) as Dictionary<string, object>;
                if (dict == null)
                {
                    return null;
                }

                object val;
                if (dict.TryGetValue("errorCode", out val))
                {
                    return val as string;
                }
            }
            catch
            {
            }

            return null;
        }

        private static void WriteState(
            string txDir,
            UpdatePlan plan,
            string phase,
            string outcome,
            string errorCode,
            bool registryUpdated,
            bool recovered,
            int childPid)
        {
            if (string.IsNullOrEmpty(txDir) || plan == null)
            {
                return;
            }

            try
            {
                Dictionary<string, object> state = new Dictionary<string, object>();
                state["phase"] = phase;
                state["outcome"] = outcome;
                state["errorCode"] = errorCode;
                state["version"] = plan.Version;
                state["nonce"] = plan.Nonce;
                state["installed"] = plan.Installed;
                state["registryUpdated"] = registryUpdated;
                state["recovered"] = recovered;
                state["childPid"] = childPid;
                state["updatedUtc"] = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ", CultureInfo.InvariantCulture);

                JavaScriptSerializer serializer = new JavaScriptSerializer();
                string json = serializer.Serialize(state);
                AtomicWriteUtf8(Path.Combine(txDir, StateFileName), json);
            }
            catch
            {
            }
        }

        private static void WriteResultFile(string txDir, string content)
        {
            if (string.IsNullOrEmpty(txDir))
            {
                return;
            }

            try
            {
                AtomicWriteUtf8(Path.Combine(txDir, ResultFileName), content);
            }
            catch
            {
            }
        }

        private static void SafeWriteFailure(string txDir, bool stateAllowed, UpdatePlan plan, string errorCode)
        {
            if (stateAllowed && plan != null)
            {
                string existingOutcome = ReadStateErrorCode(txDir);
                if (string.IsNullOrEmpty(existingOutcome))
                {
                    WriteState(txDir, plan, "failed", "failed", errorCode, false, false, 0);
                }
            }

            WriteResultFile(txDir, "error:" + errorCode);
        }

        private static void AtomicWriteUtf8(string targetPath, string content)
        {
            string tmpPath = targetPath + ".tmp";
            byte[] bytes = new UTF8Encoding(false).GetBytes(content);

            using (FileStream fs = new FileStream(tmpPath, FileMode.Create, FileAccess.Write, FileShare.None))
            {
                fs.Write(bytes, 0, bytes.Length);
                fs.Flush(true);
            }

            if (File.Exists(targetPath))
            {
                try
                {
                    File.Replace(tmpPath, targetPath, null, true);
                    return;
                }
                catch
                {
                    File.Delete(targetPath);
                }
            }

            File.Move(tmpPath, targetPath);
        }
    }
}
