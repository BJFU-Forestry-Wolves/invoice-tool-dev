using System;
using System.IO;
using System.Collections.Generic;
using System.Diagnostics;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;
using W = InstallSupport;

[assembly: AssemblyTitle("卸载票笺")]
[assembly: AssemblyVersion("0.5.0.0")]
[assembly: AssemblyFileVersion("0.5.0.0")]

static class RemoveStudio
{
    // Leave modified files, unrelated shortcuts and all user data intact.
    public static int Remove(string root)
    {
        W.CheckPath(root);
        if (!W.IsOwned(root)) throw new IOException("无法核实安装标记，请先修复安装。");
        string app = W.Child(root, W.Program);
        bool registered = W.Compare.Equals(W.Previous(), root);
        var paths = new List<string>();
        int retained = 0;
        foreach (var item in SetupHashes.Files)
        {
            if (item.Key == W.Marker) continue;
            string path = W.Child(root, item.Key);
            if (!File.Exists(path)) continue;
            if (W.Hash(path) == item.Value) paths.Add(path);
            else retained++;
        }
        foreach (string path in paths) File.Delete(path);
        W.RemoveEmpty(root, paths);
        foreach (bool desktop in new[] { false, true })
        {
            string shortcut = W.Shortcut(desktop);
            if (W.Compare.Equals(W.LinkTarget(shortcut), app)) File.Delete(shortcut);
        }
        if (registered && W.Compare.Equals(W.Previous(), root)) Registry.CurrentUser.DeleteSubKey(W.Key, false);
        File.Delete(W.Child(root, W.Marker));
        return retained;
    }
    // Only the running uninstaller is locked. A verified copy waits for it to
    // exit, then removes that one file and, if empty, the application directory.
    static void ScheduleCleanup(string root)
    {
        string helper = Path.Combine(Path.GetTempPath(), "Piaojian-cleanup-" + Guid.NewGuid().ToString("N") + ".exe");
        File.Copy(Application.ExecutablePath, helper, false);
        if (W.Hash(helper) != W.Hash(Application.ExecutablePath)) throw new IOException("无法验证卸载清理程序。");
        var si = new ProcessStartInfo(helper, "--finish " + Process.GetCurrentProcess().Id + " \"" + root + "\"") {
            UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Path.GetTempPath()
        };
        using (var child = Process.Start(si)) { }
    }
    static int Finish(string[] args)
    {
        int pid;
        if (args.Length != 3 || !int.TryParse(args[1], out pid)) return 2;
        string root = Path.GetFullPath(args[2]);
        string file = W.Child(root, W.Remover);
        if (!W.Compare.Equals(Path.GetDirectoryName(Application.ExecutablePath), Path.GetTempPath().TrimEnd('\\')) ||
            !Path.GetFileName(Application.ExecutablePath).StartsWith("Piaojian-cleanup-", StringComparison.Ordinal)) return 2;
        try
        {
            using (var parent = Process.GetProcessById(pid))
            {
                if (!W.Compare.Equals(parent.MainModule.FileName, file)) return 2;
                if (!parent.WaitForExit(120000)) return 2;
            }
        }
        catch (ArgumentException) { /* Parent has already exited. */ }
        if (W.IsOwned(root) || W.Compare.Equals(W.Previous(),root) || W.Hash(file) != W.Hash(Application.ExecutablePath)) return 2;
        File.Delete(file);
        W.RemoveIfEmpty(root);
        return 0;
    }
    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length != 0)
        {
            try { return args[0] == "--finish" ? Finish(args) : 2; } catch { return 1; }
        }
        Application.EnableVisualStyles();
        string root = Path.GetDirectoryName(Application.ExecutablePath);
        try
        {
            bool setupFree, appFree;
            using (var setupLock = new Mutex(true, W.LockName, out setupFree))
            using (var appLock = new Mutex(true, W.AppLock, out appFree))
            {
                if (!setupFree || !appFree) throw new IOException("请先退出票笺和安装程序，然后重试。");
                if (!W.IsOwned(root)) throw new IOException("无法核实安装目录。");
                if (MessageBox.Show("卸载此处的票笺及快捷方式？\n\n" + root + "\n\n本地票夹、发票副本和已导出的文件会保留。", "卸载票笺",
                    MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.Yes) return 0;
                int retained = Remove(root);
                try { ScheduleCleanup(root); }
                catch (Exception e) { MessageBox.Show("已卸载票笺。请在关闭窗口后手动删除剩余的 Uninstall.exe。\n" + e.Message,"票笺"); return 1; }
                MessageBox.Show("已卸载票笺，票夹数据和导出文件已保留。" + (retained == 0 ? "" : "\n另有 " + retained + " 个已修改文件留在原目录。"), "票笺");
            }
            return 0;
        }
        catch (Exception ex) { MessageBox.Show(ex.Message,"卸载未完成",MessageBoxButtons.OK,MessageBoxIcon.Error); return 1; }
    }
}
