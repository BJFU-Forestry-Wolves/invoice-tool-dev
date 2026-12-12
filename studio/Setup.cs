using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Drawing;
using System.Windows.Forms;
using System.Threading;
using System.Threading.Tasks;
using System.Reflection;
using System.Diagnostics;
using System.Security.Cryptography;
using System.IO.Compression;
using Microsoft.Win32;
using System.Collections.Generic;
using System.Runtime.InteropServices;
[assembly: AssemblyProduct("票笺")]
[assembly: AssemblyTitle("票笺安装程序")]
[assembly: AssemblyVersion("0.3.1.0")]
[assembly: AssemblyFileVersion("0.3.1.0")]
// Per-user installer. Never requires an elevated process or a writable global TEMP.
sealed class Setup : Form
{
    const string Key = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Piaojian";
    const string EdgeKey = @"SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}";
    static readonly string Base = AppDomain.CurrentDomain.BaseDirectory;
    static readonly string IconFile = "Piaojian.exe";
    static string verification;
    static readonly Encoding Utf8 = new UTF8Encoding(false);
    readonly Label detail = new Label { Left = 28, Top = 91, Width = 420, Height = 38, ForeColor = Color.FromArgb(69, 98, 100), AutoEllipsis = true };
    readonly ProgressBar bar = new ProgressBar { Left = 30, Top = 135, Width = 412, Height = 10, Maximum = 100, Style = ProgressBarStyle.Continuous };
    static bool Active() { Mutex m; if (!Mutex.TryOpenExisting(@"Local\Piaojian-Desktop-3", out m)) return false; m.Dispose(); return true; }
    static bool EdgePresent()
    {
        foreach (var hive in new[] { RegistryHive.LocalMachine, RegistryHive.CurrentUser }) foreach (var view in new[] { RegistryView.Registry32, RegistryView.Registry64 })
            {
                using (var b = RegistryKey.OpenBaseKey(hive, view)) using (var k = b.OpenSubKey(EdgeKey)) { Version v; if (k != null && Version.TryParse(k.GetValue("pv") as string, out v) && v.Major >= 109) return true; }
            }
        return false;
    }
    static bool IsLink(string p) { return (Directory.Exists(p) || File.Exists(p)) && (File.GetAttributes(p) & FileAttributes.ReparsePoint) != 0; }
    static string Previous() { using (var k = Registry.CurrentUser.OpenSubKey(Key)) return k == null ? null : k.GetValue("InstallLocation") as string; }
    static bool Writable(string path)
    {
        try
        {
            if (IsLink(path)) return false; Directory.CreateDirectory(path); var test = Path.Combine(path, ".check-" + Guid.NewGuid().ToString("N"));
            using (var f = File.Open(test, FileMode.CreateNew, FileAccess.Write, FileShare.None)) { }
            File.Delete(test); return true;
        }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
    }
    static string Pick()
    {
        if (verification != null) { if (Directory.Exists(verification)) throw new IOException("验证目录必须为新目录"); Directory.CreateDirectory(verification); return verification; }
        string old = Previous(); var preferred = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "Piaojian");
        var alternate = Path.Combine(Base, "Piaojian-Desktop");
        foreach (string dir in new[] { old, preferred, alternate })
        {
            if (string.IsNullOrEmpty(dir) || !Path.IsPathRooted(dir) || IsLink(dir)) continue;
            if (Directory.Exists(dir) && Directory.EnumerateFileSystemEntries(dir).Any() && !File.Exists(Path.Combine(dir, "Piaojian.install"))) continue;
            if (Writable(dir)) return dir;
        }
        throw new IOException("无法写入安装目录，请将安装包放在可写的本地文件夹后重试。");
    }
    static Stream Payload(string key) { var s = Assembly.GetExecutingAssembly().GetManifestResourceStream(key); if (s == null) throw new IOException("缺少安装资源，请重新下载安装包。"); return s; }
    static void Link(string dir, string app)
    {
        if (string.IsNullOrEmpty(dir)) return;
        try { Directory.CreateDirectory(dir); dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell")); dynamic link = shell.CreateShortcut(Path.Combine(dir, "票笺.lnk")); link.TargetPath = app; link.WorkingDirectory = Path.GetDirectoryName(app); link.IconLocation = app + ",0"; link.Description = "票笺 · 本地发票助手"; link.Save(); } catch (COMException) { } catch (UnauthorizedAccessException) { } catch (IOException) { } catch (Microsoft.CSharp.RuntimeBinder.RuntimeBinderException) { }
    }
    static string Hash(string file) { using (var stream = File.OpenRead(file)) using (var h = SHA256.Create()) return BitConverter.ToString(h.ComputeHash(stream)).Replace("-", "").ToLowerInvariant(); }
    static bool Valid(string root, string path) { var p = Path.GetFullPath(path); if (!p.StartsWith(Path.GetFullPath(root).TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase)) return false; for (string c = p; c != null && !string.Equals(c, root, StringComparison.OrdinalIgnoreCase); c = Path.GetDirectoryName(c)) { if (IsLink(c)) return false; } return true; }
    static string Install(Action<int, string> report)
    {
        if (!Environment.Is64BitOperatingSystem || Environment.OSVersion.Version.Major < 10) throw new NotSupportedException("需要 Windows 10 或 Windows 11 的 64 位版本。");
        if (verification == null && Active()) throw new IOException("请先关闭正在运行的票笺，再重新安装。");
        string root = Pick(); string stage = Path.Combine(root, ".setup-" + Guid.NewGuid().ToString("N")); Directory.CreateDirectory(stage);
        var installed = new List<string>(); var moved = new List<string>(); var files = new List<string>(); string backup = Path.Combine(stage, ".previous");
        try
        {
            if (!EdgePresent())
            {
                if (verification != null) throw new IOException("需要 Microsoft Edge WebView2");
                report(2, "正在联网安装 Microsoft Edge WebView2 运行时…"); string setup = Path.Combine(stage, "MicrosoftEdgeWebview2Setup.exe");
                using (var f = File.Create(setup)) using (var s = Payload("webview")) s.CopyTo(f);
                if (Hash(setup) != SetupHashes.Microsoft) throw new InvalidDataException("WebView2 组件校验失败。");
                var si = new ProcessStartInfo(setup, "/silent /install") { UseShellExecute = false, CreateNoWindow = true }; si.EnvironmentVariables["TEMP"] = stage; si.EnvironmentVariables["TMP"] = stage;
                using (var p = Process.Start(si)) { p.WaitForExit(); if (!EdgePresent()) throw new IOException("缺少 WebView2。请连接网络安装微软 WebView2 运行时后重试。"); }
            }
            using (var stream = Payload("app")) using (var zip = new ZipArchive(stream, ZipArchiveMode.Read, false, Encoding.UTF8))
            {
                int i = 0;
                foreach (var entry in zip.Entries)
                {
                    string rel = entry.FullName.Replace('/', '\\'); string f = Path.Combine(stage, rel);
                    if (!Valid(stage, f) || !Valid(root, Path.Combine(root, rel)) || !SetupHashes.Files.ContainsKey(rel)) throw new InvalidDataException("安装目录中存在无效文件。");
                    Directory.CreateDirectory(Path.GetDirectoryName(f)); using (var output = File.Open(f, FileMode.CreateNew, FileAccess.Write, FileShare.None)) using (var src = entry.Open()) src.CopyTo(output);
                    if (Hash(f) != SetupHashes.Files[rel]) throw new InvalidDataException("安装文件校验失败，请重新下载安装包。"); files.Add(rel);
                    int pct = 5 + 85 * (++i) / zip.Entries.Count; report(pct, pct < 65 ? "正在安装识别引擎和内置模型…" : "正在校验应用文件…");
                }
            }
            if (files.Count != SetupHashes.Files.Count) throw new InvalidDataException("安装包不完整。");
            report(92, "正在准备本地票夹…");
            try
            {
                foreach (string rel in files) { string to = Path.Combine(root, rel); Directory.CreateDirectory(Path.GetDirectoryName(to)); if (File.Exists(to)) { string prev = Path.Combine(backup, rel); Directory.CreateDirectory(Path.GetDirectoryName(prev)); File.Move(to, prev); moved.Add(rel); } File.Move(Path.Combine(stage, rel), to); installed.Add(rel); }
            }
            catch
            {
                foreach (var rel in installed) File.Delete(Path.Combine(root, rel)); foreach (var rel in moved) File.Move(Path.Combine(backup, rel), Path.Combine(root, rel)); throw;
            }
            string app = Path.Combine(root, IconFile); var uninstall = Path.Combine(root, "Uninstall.exe");
            if (verification == null)
            {
                try
                {
                    using (var k = Registry.CurrentUser.CreateSubKey(Key))
                    {
                        k.SetValue("DisplayName", "票笺"); k.SetValue("DisplayVersion", "0.3.1"); k.SetValue("InstallLocation", root); k.SetValue("DisplayIcon", app); k.SetValue("UninstallString", "\"" + uninstall + "\""); k.SetValue("NoModify", 1); k.SetValue("NoRepair", 1); k.SetValue("EstimatedSize", 229000);
                    }
                }
                catch (UnauthorizedAccessException) { }
                catch (System.Security.SecurityException) { }
                Link(Environment.GetFolderPath(Environment.SpecialFolder.Programs), app); Link(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), app);
            }
            report(100, "安装完成"); return app;
        }
        finally { if (Directory.Exists(stage) && Valid(root, stage) && !IsLink(stage)) try { Directory.Delete(stage, true); } catch (IOException) { } catch (UnauthorizedAccessException) { } }
    }
    Setup()
    {
        Text = "安装票笺"; StartPosition = FormStartPosition.CenterScreen; ClientSize = new Size(474, 177); FormBorderStyle = FormBorderStyle.FixedDialog; MaximizeBox = false; MinimizeBox = false; ControlBox = false; BackColor = Color.White; Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); Font = new Font("Microsoft YaHei UI", 9.5f); AutoScaleMode = AutoScaleMode.Dpi;
        Controls.Add(new Label { Text = "票笺", Left = 24, Top = 20, Width = 180, Height = 42, Font = new Font(Font.FontFamily, 20f, FontStyle.Bold), ForeColor = Color.FromArgb(8, 127, 104) });
        Controls.Add(new Label { Text = "本地发票助手   /   0.3.1", Left = 28, Top = 65, Width = 380, Height = 21, ForeColor = Color.FromArgb(82, 112, 114) }); Controls.Add(detail); Controls.Add(bar); Shown += Start;
    }
    async void Start(object sender, EventArgs e)
    {
        try
        {
            var progress = new Progress<Tuple<int, string>>(p => { bar.Value = p.Item1; detail.Text = p.Item2; });
            string exe = await Task.Run(() => Install((v, msg) => ((IProgress<Tuple<int, string>>)progress).Report(Tuple.Create(v, msg))));
            Process.Start(new ProcessStartInfo(exe) { UseShellExecute = true, WorkingDirectory = Path.GetDirectoryName(exe) });
        }
        catch (Exception err) { Environment.ExitCode = 1; MessageBox.Show(err.Message, "票笺安装未完成", MessageBoxButtons.OK, MessageBoxIcon.Error); }
        finally { Close(); }
    }
    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length == 1 && args[0] == "--verify-only")
        {
            verification = Path.Combine(Base, "verify-" + Guid.NewGuid().ToString("N").Substring(0, 8));
            try { Install((v, s) => { }); File.WriteAllText(Path.Combine(verification, "verified.txt"), "OK"); return 0; } catch (Exception e) { if (Directory.Exists(verification)) File.WriteAllText(Path.Combine(verification, "error.txt"), e.ToString()); return 1; }
        }
        Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
        bool acquired; using (var mutex = new Mutex(true, @"Local\PiaojianSetup3", out acquired)) { if (!acquired) return 2; Application.Run(new Setup()); GC.KeepAlive(mutex); }
        return Environment.ExitCode;
    }
}
