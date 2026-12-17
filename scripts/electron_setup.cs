using System;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.6.2")]

internal static class ElectronSetup
{
    private const string Title = "Invoice Workbench";
    private const string ProductName = "InvoicePlatformWorkbench";
    private const string AppFile = "InvoicePlatformSpike.exe";
    private const string UninstallFile = "卸载工作台.exe";
    private const string Marker = ".invoice-electron-install";
    private const string ArchivePrefix = "InvoicePlatformSpike-win32-x64/";
    private const string RegistryPath = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\" + ProductName;
    private static readonly string ThisExe = Assembly.GetExecutingAssembly().Location;
    private static string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
    private static bool testMode = false;

    private static string InstallPath { get { return Path.Combine(local, "Programs", ProductName); } }
    private static string DataPath { get { return Path.Combine(local, "InvoiceAttachmentTool"); } }
    private static string Shortcut
    {
        get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), Title + ".lnk"); }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        try
        {
#if SETUP_TEST
            if (args.Length == 2 && args[0] == "--test")
            {
                local = Path.GetFullPath(args[1]);
                VerifyTestRoot();
                testMode = true;
                return Install();
            }
            if (args.Length == 3 && args[0] == "--test-remove")
            {
                local = Path.GetFullPath(args[1]);
                VerifyTestRoot();
                testMode = true;
                return Remove(args[2] == "clean");
            }
#endif
            if (args.Length == 2 && (args[0] == "--finish-clean" || args[0] == "--finish-keep"))
            {
                if (!IsBelow(Path.GetTempPath(), ThisExe) ||
                    !Path.GetFileName(ThisExe).StartsWith("invoice-remove-", StringComparison.Ordinal) ||
                    !WaitForUninstaller(args[1])) return 1;
                args = new[] { args[0] == "--finish-clean" ? "--remove-clean" : "--remove-keep" };
            }
            using (var gate = new Mutex(false, @"Local\InvoicePlatformWorkbenchSetup"))
            {
                bool entered;
                try { entered = gate.WaitOne(0); }
                catch (AbandonedMutexException) { entered = true; }
                if (!entered) throw new InvalidOperationException("已有安装或卸载操作在运行。");
                try { return RunInteractive(args); }
                finally { gate.ReleaseMutex(); }
            }
        }
        catch (Exception e)
        {
            if (testMode) Console.Error.WriteLine(e);
            else MessageBox.Show(e.Message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

#if SETUP_TEST
    private static void VerifyTestRoot()
    {
        if (!IsBelow(Path.GetTempPath(), local) ||
            !Path.GetFileName(local).StartsWith("invoice-setup-test-", StringComparison.Ordinal) ||
            !Directory.Exists(local))
            throw new InvalidOperationException("Invalid test directory.");
        RejectLink(local);
    }
#endif

    private static int RunInteractive(string[] args)
    {
        if (args.Length == 1 && (args[0] == "--remove-keep" || args[0] == "--remove-clean"))
        {
            // The installed helper runs this copy from Temporary Files so the program directory can be removed.
            if (!IsBelow(Path.GetTempPath(), ThisExe)) return 1;
            int result = Remove(args[0] == "--remove-clean");
            MessageBox.Show("工作台已卸载。", Title, MessageBoxButtons.OK, MessageBoxIcon.Information);
            return result;
        }
        if (SamePath(ThisExe, Path.Combine(InstallPath, UninstallFile)) && args.Length == 0)
        {
            if (MessageBox.Show("卸载工作台？", Title, MessageBoxButtons.OKCancel) != DialogResult.OK) return 0;
            long size = LegacyBytes();
            DialogResult cleanup = size == 0 ? DialogResult.No : MessageBox.Show(
                "是否清理旧版共享加速组件（" + (size / 1048576.0).ToString("F1") + " MiB）？仍使用旧版时请选「否」。票据和模型会保留。",
                Title, MessageBoxButtons.YesNoCancel, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2);
            if (cleanup == DialogResult.Cancel) return 0;
            string helper = Path.Combine(Path.GetTempPath(), "invoice-remove-" + Guid.NewGuid().ToString("N") + ".exe");
            File.Copy(ThisExe, helper);
            // The copy waits for this process and the setup mutex to be released.
            Process.Start(helper, (cleanup == DialogResult.Yes ? "--finish-clean " : "--finish-keep ") +
                Process.GetCurrentProcess().Id.ToString(System.Globalization.CultureInfo.InvariantCulture));
            return 0;
        }
        if (args.Length != 0 || Path.GetFileName(ThisExe).Equals(UninstallFile, StringComparison.OrdinalIgnoreCase)) return 1;
        if (MessageBox.Show("为当前 Windows 用户安装工作台？安装期间窗口可能需要等待片刻。",
            Title, MessageBoxButtons.OKCancel, MessageBoxIcon.Question) != DialogResult.OK) return 0;
        int installed = Install();
        if (MessageBox.Show("安装完成。现在打开工作台？", Title, MessageBoxButtons.YesNo) == DialogResult.Yes)
            Process.Start(new ProcessStartInfo(Path.Combine(InstallPath, AppFile)) { WorkingDirectory = InstallPath });
        return installed;
    }

    private static bool WaitForUninstaller(string id)
    {
        int processId;
        if (!int.TryParse(id, out processId)) return false;
        try
        {
            using (Process parent = Process.GetProcessById(processId))
                return SamePath(parent.MainModule.FileName, Path.Combine(InstallPath, UninstallFile)) &&
                    parent.WaitForExit(10000);
        }
        catch (ArgumentException) { return true; } // The parent has already exited.
        catch (InvalidOperationException) { return true; }
    }

    private static Stream Payload(string name)
    {
        Stream stream = Assembly.GetExecutingAssembly().GetManifestResourceStream(name);
        if (stream == null) throw new IOException("安装程序缺少内置资源，请重新下载。");
        return stream;
    }

    private static int Install()
    {
        string parent = Path.GetDirectoryName(InstallPath);
        RejectLink(local);
        Directory.CreateDirectory(parent);
        RejectLink(parent);
        if (Directory.Exists(InstallPath))
        {
            RequireManagedInstall();
            CheckRunning(false);
        }
        string stage = Path.Combine(parent, ProductName + ".staging-" + Guid.NewGuid().ToString("N"));
        string backup = Path.Combine(parent, ProductName + ".backup-" + Guid.NewGuid().ToString("N"));
        using (var stream = Payload("Workbench.zip"))
        {
            using (var sha = SHA256.Create())
            {
                string actual = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "");
                if (!actual.Equals(SetupArchive.Sha256, StringComparison.OrdinalIgnoreCase))
                    throw new IOException("安装包校验失败，请重新下载完整安装程序。");
            }
            stream.Position = 0;
            try
            {
                Extract(stream, stage);
                using (var helper = Payload("Uninstall.exe"))
                using (var output = new FileStream(Path.Combine(stage, UninstallFile), FileMode.CreateNew))
                    helper.CopyTo(output);
                File.WriteAllText(Path.Combine(stage, Marker), ProductName);
                if (Directory.Exists(InstallPath)) Directory.Move(InstallPath, backup);
                try { Directory.Move(stage, InstallPath); }
                catch
                {
                    if (Directory.Exists(backup)) Directory.Move(backup, InstallPath);
                    throw;
                }
            }
            finally { DeleteTree(stage, parent); }
        }
        DeleteTree(backup, parent);
        if (!testMode) Register();
        return 0;
    }

    private static void Extract(Stream source, string stage)
    {
        using (var archive = new ZipArchive(source, ZipArchiveMode.Read, true))
        {
            long bytes = 0;
            foreach (ZipArchiveEntry entry in archive.Entries) bytes = checked(bytes + entry.Length);
            var disk = new DriveInfo(Path.GetPathRoot(stage));
            if (disk.AvailableFreeSpace < bytes + 128L * 1024 * 1024)
                throw new IOException("安装盘可用空间不足。");
            Directory.CreateDirectory(stage);
            foreach (ZipArchiveEntry entry in archive.Entries)
            {
                string name = entry.FullName;
                if (!name.StartsWith(ArchivePrefix, StringComparison.Ordinal) || name.IndexOfAny(new[] {'\\', ':'}) >= 0)
                    throw new IOException("安装包目录结构无效。");
                string relative = name.Substring(ArchivePrefix.Length);
                if (relative.Length == 0) continue;
                foreach (string part in relative.TrimEnd('/').Split('/'))
                    if (part == "" || part == "." || part == "..") throw new IOException("安装包目录结构无效。");
                string target = Path.GetFullPath(Path.Combine(stage, relative.Replace('/', Path.DirectorySeparatorChar)));
                if (!IsBelow(stage, target)) throw new IOException("安装包目录结构无效。");
                if (relative.EndsWith("/", StringComparison.Ordinal))
                {
                    Directory.CreateDirectory(target);
                    continue;
                }
                Directory.CreateDirectory(Path.GetDirectoryName(target));
                using (Stream input = entry.Open())
                using (var output = new FileStream(target, FileMode.CreateNew))
                    input.CopyTo(output);
            }
        }
        if (!File.Exists(Path.Combine(stage, AppFile))) throw new IOException("缺少工作台可执行文件。");
    }

    private static void Register()
    {
        string exe = Path.Combine(InstallPath, AppFile);
        using (RegistryKey entry = Registry.CurrentUser.CreateSubKey(RegistryPath))
        {
            entry.SetValue("DisplayName", Title);
            entry.SetValue("DisplayVersion", SetupArchive.Version);
            entry.SetValue("DisplayIcon", exe);
            entry.SetValue("InstallLocation", InstallPath);
            entry.SetValue("UninstallString", "\"" + Path.Combine(InstallPath, UninstallFile) + "\"");
            entry.SetValue("NoModify", 1);
            entry.SetValue("NoRepair", 1);
        }
        object shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        try
        {
            dynamic link = ((dynamic)shell).CreateShortcut(Shortcut);
            try
            {
                link.TargetPath = exe;
                link.WorkingDirectory = InstallPath;
                link.Save();
            }
            finally { Marshal.ReleaseComObject(link); }
        }
        finally { Marshal.ReleaseComObject(shell); }
    }

    private static int Remove(bool cleanup)
    {
        RequireManagedInstall();
        if (!testMode) CheckRunning(cleanup);
        if (cleanup && Directory.Exists(DataPath))
        {
            RejectLink(local);
            RejectLink(DataPath);
            string runtimes = Path.Combine(DataPath, "runtimes");
            if (Directory.Exists(runtimes))
            {
                RejectLink(runtimes);
                DeleteTree(Path.Combine(runtimes, "gpu"), runtimes);
                DeleteTree(Path.Combine(runtimes, "downloads"), runtimes);
            }
            string hardware = Path.Combine(DataPath, "hardware");
            if (Directory.Exists(hardware))
            {
                RejectLink(hardware);
                File.Delete(Path.Combine(hardware, "validation.json"));
            }
        }
        DeleteTree(InstallPath, Path.GetDirectoryName(InstallPath));
        if (!testMode)
        {
            Registry.CurrentUser.DeleteSubKeyTree(RegistryPath, false);
            File.Delete(Shortcut);
        }
        return 0;
    }

    private static void RequireManagedInstall()
    {
        RejectLink(local);
        RejectLink(Path.GetDirectoryName(InstallPath));
        RejectLink(InstallPath);
        string marker = Path.Combine(InstallPath, Marker);
        RejectLink(marker);
        if (!File.Exists(marker) || File.ReadAllText(marker) != ProductName)
            throw new IOException("该目录没有可验证的工作台安装记录。");
    }

    private static void CheckRunning(bool allInstalledCopies)
    {
        foreach (Process process in Process.GetProcessesByName(Path.GetFileNameWithoutExtension(AppFile)))
        {
            using (process)
            {
                string exe = null;
                try { exe = process.MainModule.FileName; }
                catch (System.ComponentModel.Win32Exception) { }
                catch (InvalidOperationException) { }
                if (allInstalledCopies || exe != null && SamePath(exe, Path.Combine(InstallPath, AppFile)))
                    throw new IOException("请先退出正在运行的工作台，然后重试。");
            }
        }
    }

    private static long LegacyBytes()
    {
        string runtimes = Path.Combine(DataPath, "runtimes");
        if (!Directory.Exists(runtimes)) return 0;
        RejectLink(DataPath);
        RejectLink(runtimes);
        return TreeBytes(Path.Combine(runtimes, "gpu")) + TreeBytes(Path.Combine(runtimes, "downloads"));
    }

    private static long TreeBytes(string dir)
    {
        if (!Directory.Exists(dir)) return 0;
        RejectLink(dir);
        long total = 0;
        foreach (string file in Directory.EnumerateFiles(dir))
        {
            RejectLink(file);
            total += new FileInfo(file).Length;
        }
        foreach (string child in Directory.EnumerateDirectories(dir)) total += TreeBytes(child);
        return total;
    }

    private static void DeleteTree(string target, string parent)
    {
        if (!IsBelow(parent, target)) throw new IOException("目录超出应用管理范围。");
        if (!Directory.Exists(target)) return;
        RejectLink(parent);
        // Delete a junction/symlink entry by itself. Never enumerate its target.
        if ((File.GetAttributes(target) & FileAttributes.ReparsePoint) == 0)
        {
            foreach (string file in Directory.EnumerateFiles(target))
                File.Delete(file);
            foreach (string child in Directory.EnumerateDirectories(target))
                DeleteTree(child, target);
        }
        Directory.Delete(target);
    }

    private static void RejectLink(string path)
    {
        if ((Directory.Exists(path) || File.Exists(path)) && (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
            throw new IOException("应用管理目录包含重解析点。");
    }

    private static bool SamePath(string a, string b)
    {
        return Path.GetFullPath(a).Equals(Path.GetFullPath(b), StringComparison.OrdinalIgnoreCase);
    }

    private static bool IsBelow(string parent, string child)
    {
        string prefix = Path.GetFullPath(parent).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
        return Path.GetFullPath(child).StartsWith(prefix, StringComparison.OrdinalIgnoreCase);
    }
}
