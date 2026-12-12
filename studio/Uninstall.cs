using System;
using System.IO;
using System.Linq;
using System.Windows.Forms;
using System.Collections.Generic;
using System.Diagnostics;
using System.Reflection;
using System.Threading;
using System.Runtime.InteropServices;
using Microsoft.Win32;
[assembly: AssemblyTitle("卸载票笺")]
[assembly: AssemblyVersion("0.3.1.0")]
class RemoveStudio
{
    const string Key = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Piaojian";
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool MoveFileEx(string existing, string destination, int flags);
    static bool Safe(string root, string p) { if (!Path.GetFullPath(p).StartsWith(root + "\\", StringComparison.OrdinalIgnoreCase)) return false; for (string x = p; x != null && x != root; x = Path.GetDirectoryName(x)) if ((File.Exists(x) || Directory.Exists(x)) && (File.GetAttributes(x) & FileAttributes.ReparsePoint) != 0) return false; return true; }
    [STAThread]
    static void Main()
    {
        Application.EnableVisualStyles(); string root = Path.GetDirectoryName(Application.ExecutablePath);
        if (!File.Exists(Path.Combine(root, "Piaojian.install"))) return;
        if (MessageBox.Show("卸载票笺及快捷方式？本地票夹、发票副本和已导出文件会保留。", "卸载票笺", MessageBoxButtons.YesNo, MessageBoxIcon.Question, MessageBoxDefaultButton.Button2) != DialogResult.Yes) return;
        Mutex m; if (Mutex.TryOpenExisting(@"Local\Piaojian-Desktop-3", out m)) { m.Dispose(); MessageBox.Show("请先退出正在运行的票笺。", "卸载票笺"); return; }
        try
        {
            var dirs = new HashSet<string>();
            foreach (string rel in SetupHashes.Files.Keys) { var p = Path.Combine(root, rel); if (!Safe(root, p)) continue; if (File.Exists(p)) File.Delete(p); for (var d = Path.GetDirectoryName(p); d != root && d != null; d = Path.GetDirectoryName(d)) dirs.Add(d); }
            foreach (var d in dirs.OrderByDescending(v => v.Length)) if (Directory.Exists(d) && !Directory.EnumerateFileSystemEntries(d).Any()) Directory.Delete(d);
            bool registered; using (var key = Registry.CurrentUser.OpenSubKey(Key)) registered = key != null && string.Equals(key.GetValue("InstallLocation") as string, root, StringComparison.OrdinalIgnoreCase);
            if (registered) Registry.CurrentUser.DeleteSubKeyTree(Key, false);
            foreach (var id in new[] { Environment.SpecialFolder.Programs, Environment.SpecialFolder.DesktopDirectory })
            {
                string folder = Environment.GetFolderPath(id); if (string.IsNullOrEmpty(folder)) continue; var lnk = Path.Combine(folder, "票笺.lnk"); if (!File.Exists(lnk)) continue;
                try { dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell")); dynamic link = shell.CreateShortcut(lnk); if (string.Equals((string)link.TargetPath, Path.Combine(root, "Piaojian.exe"), StringComparison.OrdinalIgnoreCase)) File.Delete(lnk); } catch (COMException) { } catch (UnauthorizedAccessException) { }
            }
            MessageBox.Show("已移除票笺应用，票夹数据已保留。可手动移除安装目录中剩余的卸载程序。", "票笺");
        }
        catch (Exception e) { MessageBox.Show("部分文件未能移除。" + e.Message, "票笺"); }
    }
}
