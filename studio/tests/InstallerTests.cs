using System;
using System.IO;
using System.Diagnostics;
using System.Reflection;
using System.Drawing;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using System.Windows.Forms;
using System.Threading;
using Microsoft.Win32;
using W = InstallSupport;

// Compiled into a separate test binary. Never part of either customer package.
// Run from a new, normal user temp folder with no existing application registration.
static class InstallerTests
{
    static readonly string Sandbox = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
    static readonly string LogFile = Path.Combine(Sandbox, "qa.log");
    static void Log(string msg) { File.AppendAllText(LogFile, msg + Environment.NewLine); }
    static void Assert(bool value, string msg)
    {
        if (!value) throw new InvalidOperationException(msg);
        Log("PASS " + msg);
    }
    static void Install(string target, bool desktop)
    {
        Deployment.Install(target, desktop, (i, text) => { });
    }
    static void ExpectRejection(string target, string phrase)
    {
        try { Install(target, true); }
        catch (Exception ex)
        {
            if (ex.Message.Contains(phrase)) { Log("PASS blocked " + phrase); return; }
            throw;
        }
        throw new InvalidOperationException("Expected rejection: " + phrase);
    }
    static void Remove(string root)
    {
        if (!W.Compare.Equals(Path.GetDirectoryName(root), Sandbox)) throw new InvalidOperationException();
        string file = W.Child(root, W.Remover);
        if (W.Hash(file) != SetupHashes.Files[W.Remover]) throw new InvalidDataException();
        var assembly = Assembly.Load(File.ReadAllBytes(file));
        int retained = (int)assembly.GetType("RemoveStudio").GetMethod("Remove").Invoke(null, new object[] { root });
        Assert(retained == 0, "uninstaller verified program files");
        File.Delete(file);
        W.RemoveIfEmpty(root);
    }
    static void CheckRegistered(string root, bool desktop)
    {
        string app = W.Child(root, W.Program);
        Assert(W.Compare.Equals(W.LinkTarget(W.Shortcut(false)),app), "Start menu target");
        Assert(desktop ? W.Compare.Equals(W.LinkTarget(W.Shortcut(true)),app) : !File.Exists(W.Shortcut(true)), "desktop option " + desktop);
        using (var key = Registry.CurrentUser.OpenSubKey(W.Key))
        {
            Assert(W.Compare.Equals(W.Previous(),root) && (string)key.GetValue("DisplayVersion") == Deployment.VersionText &&
                (string)key.GetValue("UninstallString") == "\"" + W.Child(root,W.Remover) + "\"", "Apps registration and uninstall path");
        }
        WindowsIntegrity.CheckFile(app);
        WindowsIntegrity.CheckFile(W.Child(root,@"InvoiceEngine\InvoiceEngine.exe"));
        Assert(SetupHashes.Files.All(pair => W.Hash(W.Child(root,pair.Key)) == pair.Value), "all installed hashes");
    }
    static void TestForm(string root)
    {
        using (var dialog = new Setup())
        {
            dialog.ShowInTaskbar = false;
            dialog.StartPosition = FormStartPosition.Manual;
            dialog.Location = new Point(-10000,-10000);
            dialog.Show();
            Application.DoEvents();
            var entry = dialog.Controls.OfType<Panel>().Single().Controls.OfType<TextBox>().Single();
            var install = dialog.Controls.OfType<Button>().Single(b => b.Text == "开始安装");
            entry.Text = root;
            dialog.Controls.OfType<Button>().Single(b => b.Text == "恢复默认").PerformClick();
            Assert(entry.Text == W.DefaultPath, "restore default button");
            entry.Text = root;
            install.PerformClick();
            var timer = Stopwatch.StartNew();
            while (!install.Enabled && timer.ElapsedMilliseconds < 60000) { Application.DoEvents(); Thread.Sleep(30); }
            if (install.Text != "打开票笺") throw new IOException(String.Join(" ", dialog.Controls.OfType<Label>().Select(l => l.Text)));
            Log("PASS setup UI installed into custom directory");
            dialog.Controls.OfType<Button>().Single(b => b.Text == "完成").PerformClick();
            Application.DoEvents();
        }
    }
    static void Capture()
    {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (var dialog = new Setup())
        {
            var entry = dialog.Controls.OfType<Panel>().Single().Controls.OfType<TextBox>().Single();
            Assert(entry.Text == W.DefaultPath, "default per-user path");
            entry.Text = @"D:\Apps\Piaojian";
            dialog.ShowInTaskbar = false;
            dialog.StartPosition = FormStartPosition.Manual;
            dialog.Location = new Point(-10000,-10000);
            dialog.Show();
            Application.DoEvents();
            dialog.PerformLayout();
            using (var image = new Bitmap(dialog.Width, dialog.Height))
            {
                dialog.DrawToBitmap(image, new Rectangle(0,0,image.Width,image.Height));
                image.Save(Path.Combine(Sandbox,"setup.png"), System.Drawing.Imaging.ImageFormat.Png);
            }
        }
    }
    [STAThread]
    static int Main(string[] args)
    {
        string root = Path.Combine(Sandbox,"票笺 自定义");
        try
        {
            if (!Path.GetFileName(Sandbox).StartsWith("Piaojian-QA-",StringComparison.Ordinal)) return 3;
            if (WindowsIntegrity.IsLow()) { ExpectRejection(root,"低完整性"); return 0; }
            if (args.Length == 1 && args[0] == "--capture") { Capture(); return 0; }
            bool acquired;
            using (var gate = new Mutex(true, W.LockName, out acquired))
            {
                if (!acquired) throw new IOException("Another installation is in progress");
                using (var existing = Registry.CurrentUser.OpenSubKey(W.Key))
                    if (existing != null || File.Exists(W.Shortcut(true)) || File.Exists(W.Shortcut(false)))
                        throw new IOException("An existing installation must not be touched by these tests");
                if (!Deployment.EdgePresent()) throw new IOException("WebView2 required for tests");
                Capture();
                ExpectRejection(Sandbox,"其他内容");
                if (args.Length == 1) ExpectRejection(args[0],"限制");
                string data = Path.Combine(root,"PiaojianData","keep.txt");
                try
                {
                    TestForm(root);
                    CheckRegistered(root,true);
                    Directory.CreateDirectory(Path.GetDirectoryName(data));
                    File.WriteAllText(data,"DEMO");
                    ExpectRejection(Path.Combine(Sandbox,"other"),"原目录");
                    File.WriteAllText(W.Child(root, W.Marker),"Piaojian desktop 0.3.1");
                    Install(root,false);
                    CheckRegistered(root,false);
                    Assert(File.ReadAllText(data)=="DEMO","upgrade preserves data");
                    // Force a conflict on the last step. Existing program and shortcut must survive.
                    string previous = W.Child(root,"Notices.txt");
                    File.WriteAllText(previous,"DEMO-ROLLBACK");
                    string conflict = Path.Combine(Sandbox,"other.exe");
                    W.SaveShortcut(W.Shortcut(true),conflict);
                    try
                    {
                        ExpectRejection(root,"其他程序");
                        Assert(File.ReadAllText(previous)=="DEMO-ROLLBACK" && W.LinkTarget(W.Shortcut(true))==conflict,"rollback protects original files and unrelated shortcut");
                        using (var key=Registry.CurrentUser.OpenSubKey(W.Key)) Assert((int)key.GetValue("DesktopShortcut")==0,"registry rolled back");
                    }
                    finally { if (W.LinkTarget(W.Shortcut(true))==conflict) File.Delete(W.Shortcut(true)); }
                    Install(root,true);
                    CheckRegistered(root,true);
                    Remove(root);
                    Assert(W.Previous()==null && !File.Exists(W.Shortcut(true)) && !File.Exists(W.Shortcut(false)),"uninstalled Windows entries");
                    Assert(!File.Exists(W.Child(root,W.Program)) && File.ReadAllText(data)=="DEMO","uninstall preserves data");
                }
                finally
                {
                    if (W.Compare.Equals(W.Previous(),root) && W.IsOwned(root)) Remove(root);
                }
            }
            Log("PASS all");
            return 0;
        }
        catch(Exception ex) { Log(ex.ToString());return 1; }
    }
}
