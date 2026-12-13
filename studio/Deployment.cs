using System;
using System.IO;
using System.IO.Compression;
using System.Text;
using System.Linq;
using System.Reflection;
using System.Diagnostics;
using System.Collections.Generic;
using System.Threading;
using Microsoft.Win32;
using W = InstallSupport;

// The installer and the verification build share the exact same extraction code.
static class Deployment
{
    const string EdgeKey = @"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
    public static string VersionText { get { return Assembly.GetExecutingAssembly().GetName().Version.ToString(3); } }
    public static bool EdgePresent()
    {
        foreach (var hive in new[] { RegistryHive.LocalMachine, RegistryHive.CurrentUser })
            foreach (var view in new[] { RegistryView.Registry32, RegistryView.Registry64 })
                using (var b = RegistryKey.OpenBaseKey(hive, view))
                using (var k = b.OpenSubKey(EdgeKey))
                {
                    Version v;
                    if (k != null && Version.TryParse(k.GetValue("pv") as string, out v) && v.Major >= 109) return true;
                }
        return false;
    }

    static Stream Payload(string name)
    {
        return Assembly.GetExecutingAssembly().GetManifestResourceStream(name) ?? Missing();
    }
    static Stream Missing() { throw new InvalidDataException("安装包缺少组件，请重新下载。"); }
    static void InstallEdge(string stage)
    {
        string path = W.Child(stage, "MicrosoftEdgeWebview2Setup.exe");
        using (var src = Payload("webview"))
        using (var dest = File.Open(path, FileMode.CreateNew, FileAccess.Write)) src.CopyTo(dest);
        if (W.Hash(path) != SetupHashes.Microsoft) throw new InvalidDataException("WebView2 组件校验失败。");
        var si = new ProcessStartInfo(path, "/silent /install") { UseShellExecute = false, CreateNoWindow = true };
        si.EnvironmentVariables["TEMP"] = stage;
        si.EnvironmentVariables["TMP"] = stage;
        using (var process = Process.Start(si))
            if (!process.WaitForExit(240000) || !EdgePresent()) throw new IOException("无法安装 WebView2，请联网安装微软 WebView2 运行时后重试。");
        File.Delete(path);
    }
    public static void Extract(string stage, Action<int,string> report)
    {
        var seen = new HashSet<string>(W.Compare);
        using (var stream = Payload("app"))
        using (var archive = new ZipArchive(stream, ZipArchiveMode.Read, false, Encoding.UTF8))
        {
            foreach (var entry in archive.Entries)
            {
                string rel = entry.FullName.Replace('/', '\\');
                string hash;
                if (!SetupHashes.Files.TryGetValue(rel, out hash) || !seen.Add(rel))
                    throw new InvalidDataException("安装清单异常，请重新下载。");
                string file = W.Child(stage, rel);
                Directory.CreateDirectory(Path.GetDirectoryName(file));
                using (var src = entry.Open())
                using (var dest = File.Open(file, FileMode.CreateNew, FileAccess.Write, FileShare.None)) src.CopyTo(dest);
                if (W.Hash(file) != hash) throw new InvalidDataException("文件校验失败，请重新下载。\n" + rel);
                int pct = 8 + 72 * seen.Count / archive.Entries.Count;
                report(pct, pct < 62 ? "正在安装识别引擎和内置模型…" : "正在校验程序文件…");
            }
        }
        if (seen.Count != SetupHashes.Files.Count) throw new InvalidDataException("安装包不完整，请重新下载。");
    }

    public static string Validate(string input)
    {
        if (!Environment.Is64BitOperatingSystem || Environment.OSVersion.Version.Major < 10)
            throw new NotSupportedException("需要 Windows 10 或 Windows 11 的 64 位版本。");
        if (WindowsIntegrity.IsLow()) throw new IOException("安装包处于低完整性目录。请从发行页重新下载到系统「下载」文件夹后运行。仅更改安装目标无法解除此限制。");
        string raw = Environment.ExpandEnvironmentVariables(input.Trim().Trim('"')).Replace('/', '\\');
        if (raw.Length < 4 || !Char.IsLetter(raw[0]) || raw[1] != ':' || raw[2] != '\\' || raw.IndexOf(':', 2) >= 0)
            throw new IOException("请指定本地磁盘上的完整安装路径，例如 D:\\Apps\\Piaojian。");
        string root = Path.GetFullPath(raw).TrimEnd('\\');
        if (root.Length < 4 || root.Length + SetupHashes.Files.Keys.Max(n => n.Length) + 32 >= 260)
            throw new IOException("请选择盘符下的独立子文件夹，并缩短路径。");
        var disk = new DriveInfo(Path.GetPathRoot(root));
        if (!disk.IsReady || disk.DriveType != DriveType.Fixed) throw new IOException("请选择本地固定磁盘。移动设备建议使用便携版。");
        W.CheckPath(root);
        string previous = W.Previous();
        if (!String.IsNullOrEmpty(previous) && !W.Compare.Equals(previous, root) && File.Exists(Path.Combine(previous, W.Program)))
            throw new IOException("检测到已安装的票笺。请在原目录升级，或先卸载旧版本再更换位置。票夹会保留。\n" + previous);
        if (File.Exists(root)) throw new IOException("此位置已有同名文件，请更换目录。");
        if (Directory.Exists(root) && Directory.EnumerateFileSystemEntries(root).Any())
        {
            if (!W.IsOwned(root) || File.Exists(Path.Combine(root, "Piaojian.portable")))
                throw new IOException("此目录已有其他内容，请为票笺选择单独的空目录。");
            Version installed = new Version(File.ReadAllText(W.Child(root, W.Marker)).Trim().Substring("Piaojian desktop ".Length));
            if (installed > new Version(VersionText)) throw new IOException("当前目录中有更新版本，已停止覆盖。");
        }
        if (disk.AvailableFreeSpace < 300L * 1024 * 1024) throw new IOException("安装盘至少需要 300 MB 可用空间。");
        return root;
    }

    static void ChangeLink(string file, string app, bool requested, Stack<Action> undo)
    {
        string target = W.LinkTarget(file);
        if (target != null && !W.Compare.Equals(target, app))
        {
            if (requested) throw new IOException("已存在指向其他程序的同名快捷方式。请先移走该快捷方式。\n" + file);
            return;
        }
        if (!requested && target == null) return;
        byte[] saved = target == null ? null : File.ReadAllBytes(file);
        undo.Push(() => { if (saved == null) File.Delete(file); else File.WriteAllBytes(file, saved); });
        if (requested) W.SaveShortcut(file, app);
        else File.Delete(file);
    }
    static void Register(string root, bool desktop, Stack<Action> undo)
    {
        string app = W.Child(root, W.Program);
        string uninstall = W.Child(root, W.Remover);
        var values = new Dictionary<string, object> {
            {"DisplayName", "票笺"}, {"DisplayVersion", VersionText}, {"InstallLocation", root},
            {"DisplayIcon", app}, {"UninstallString", "\"" + uninstall + "\""}, {"NoModify", 1}, {"NoRepair", 1},
            {"EstimatedSize", (int)(SetupHashes.Files.Keys.Sum(rel => new FileInfo(Path.Combine(root,rel)).Length) / 1024)},
            {"InstallDate", DateTime.Now.ToString("yyyyMMdd")}, {"DesktopShortcut", desktop ? 1 : 0},
            {"URLInfoAbout", "https://github.com/BJFU-Forestry-Wolves/invoice-tool-dev"}
        };
        using (var prior = Registry.CurrentUser.OpenSubKey(W.Key))
        {
            if (prior == null) undo.Push(() => Registry.CurrentUser.DeleteSubKey(W.Key, false));
            else
            {
                if ((string)prior.GetValue("DisplayName") != "票笺") throw new IOException("卸载登记已被其他程序占用。");
                foreach (string name in values.Keys)
                {
                    var old = prior.GetValue(name, null, RegistryValueOptions.DoNotExpandEnvironmentNames);
                    var kind = old == null ? RegistryValueKind.None : prior.GetValueKind(name);
                    undo.Push(() => {
                        using (var key = Registry.CurrentUser.CreateSubKey(W.Key))
                        {
                            if (old == null) key.DeleteValue(name, false);
                            else key.SetValue(name, old, kind);
                        }
                    });
                }
            }
        }
        using (var key = Registry.CurrentUser.CreateSubKey(W.Key))
            foreach (var pair in values) key.SetValue(pair.Key, pair.Value);
        using (var key = Registry.CurrentUser.OpenSubKey(W.Key))
            foreach (var pair in values)
                if (key == null || !Object.Equals(key.GetValue(pair.Key), pair.Value)) throw new IOException("无法验证系统卸载入口。");
        ChangeLink(W.Shortcut(false), app, true, undo);
        ChangeLink(W.Shortcut(true), app, desktop, undo);
    }
    public static string Install(string input, bool desktop, Action<int,string> report)
    {
        bool acquired;
        using (var appLock = new Mutex(true, W.AppLock, out acquired))
        {
            if (!acquired) throw new IOException("请先关闭正在运行的票笺。");
            report(1, "正在检查安装权限…");
            string root = Validate(input);
            bool existed = Directory.Exists(root);
            string stage = Path.Combine(root, ".pj-" + Guid.NewGuid().ToString("N").Substring(0,12));
            var undo = new Stack<Action>();
            var affected = new List<string>();
            bool keepBackup = false;
            bool createdStage = false;
            try
            {
                Directory.CreateDirectory(root);
                W.CheckPath(root);
                WindowsIntegrity.CheckFile(root);
                if (Directory.Exists(stage)) throw new IOException("临时目录已存在，请重试。");
                Directory.CreateDirectory(stage);
                createdStage = true;
                var probe = W.Child(stage, "permission-check");
                using (File.Open(probe, FileMode.CreateNew, FileAccess.Write, FileShare.None)) { }
                WindowsIntegrity.CheckFile(probe);
                File.Delete(probe);
                if (!EdgePresent()) { report(4, "正在联网安装微软 WebView2…"); InstallEdge(stage); }
                Extract(stage, report);
                WindowsIntegrity.CheckFile(W.Child(stage, W.Program));
                WindowsIntegrity.CheckFile(W.Child(stage, @"InvoiceEngine\InvoiceEngine.exe"));
                report(83, "正在更新程序文件…");
                foreach (string rel in SetupHashes.Files.Keys)
                {
                    string target = W.Child(root, rel);
                    string backup = W.Child(stage, Path.Combine("old", rel));
                    affected.Add(target);
                    Directory.CreateDirectory(Path.GetDirectoryName(target));
                    if (File.Exists(target))
                    {
                        Directory.CreateDirectory(Path.GetDirectoryName(backup));
                        File.Move(target, backup);
                        undo.Push(() => File.Move(backup, target));
                    }
                    File.Move(W.Child(stage, rel), target);
                    undo.Push(() => File.Delete(target));
                }
                report(95, "正在登记卸载入口和快捷方式…");
                Register(root, desktop, undo);
                report(100, "已验证开始菜单和系统卸载入口。");
                return root;
            }
            catch (Exception ex)
            {
                while (undo.Count > 0)
                {
                    try { undo.Pop()(); } catch { keepBackup = true; }
                }
                if (keepBackup) throw new IOException("安装失败，部分文件无法还原。请保留备份目录。\n" + stage + "\n" + ex.Message, ex);
                throw;
            }
            finally
            {
                if (createdStage && !keepBackup && Directory.Exists(stage))
                {
                    W.CheckPath(stage);
                    Directory.Delete(stage, true);
                }
                if (!keepBackup && undo.Count == 0 && Directory.Exists(root))
                {
                    W.RemoveEmpty(root, affected);
                    if (!existed) W.RemoveIfEmpty(root);
                }
                GC.KeepAlive(appLock);
            }
        }
    }
}
