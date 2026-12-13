using System;
using System.IO;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Threading;
using System.Runtime.InteropServices;
using Microsoft.Win32;

static class InstallSupport
{
    public const string Key = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\Piaojian";
    public const string LockName = @"Local\PiaojianSetup3";
    public const string AppLock = @"Local\Piaojian-Desktop-3";
    public const string Marker = "Piaojian.install";
    public const string Program = "Piaojian.exe";
    public const string Remover = "Uninstall.exe";
    public static readonly StringComparer Compare = StringComparer.OrdinalIgnoreCase;
    public static string DefaultPath { get { return Path.Combine(Special(Environment.SpecialFolder.LocalApplicationData), "Programs", "Piaojian"); } }
    public static string Special(Environment.SpecialFolder folder)
    {
        string path = Environment.GetFolderPath(folder, Environment.SpecialFolderOption.DoNotVerify);
        if (String.IsNullOrWhiteSpace(path) || !Path.IsPathRooted(path)) throw new IOException("Windows 无法定位 " + folder + "。请检查个人文件夹设置。");
        return path;
    }
    public static string Shortcut(bool desktop)
    {
        return Path.Combine(Special(desktop ? Environment.SpecialFolder.DesktopDirectory : Environment.SpecialFolder.Programs), "票笺.lnk");
    }
    public static string Previous()
    {
        using (var key = Registry.CurrentUser.OpenSubKey(Key))
            return key == null ? null : key.GetValue("InstallLocation") as string;
    }
    public static string Hash(string file)
    {
        using (var stream = File.OpenRead(file))
        using (var h = SHA256.Create()) return BitConverter.ToString(h.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }
    public static bool IsOwned(string root)
    {
        string marker = Child(root, Marker);
        if (!File.Exists(marker) || new FileInfo(marker).Length > 96) return false;
        string text = File.ReadAllText(marker).Trim();
        Version v;
        const string prefix = "Piaojian desktop ";
        return text.StartsWith(prefix, StringComparison.Ordinal) && Version.TryParse(text.Substring(prefix.Length), out v);
    }
    public static void CheckPath(string path)
    {
        for (string segment = Path.GetFullPath(path); segment != null; segment = Path.GetDirectoryName(segment))
        {
            try
            {
                if ((File.GetAttributes(segment) & FileAttributes.ReparsePoint) != 0)
                    throw new IOException("此位置包含链接或重定向目录，请选择普通本地目录。\n" + segment);
            }
            catch (FileNotFoundException) { }
            catch (DirectoryNotFoundException) { }
        }
    }
    public static string Child(string root, string relative)
    {
        string path = Path.GetFullPath(Path.Combine(root, relative));
        if (!path.StartsWith(Path.GetFullPath(root).TrimEnd('\\') + "\\", StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("路径超出程序目录。");
        CheckPath(path);
        return path;
    }
    public static void RemoveEmpty(string root, IEnumerable<string> files)
    {
        var dirs = new HashSet<string>(Compare);
        foreach (var file in files)
            for (string dir = Path.GetDirectoryName(file); dir != null && !Compare.Equals(dir, root); dir = Path.GetDirectoryName(dir))
            {
                if (!dir.StartsWith(root + "\\", StringComparison.OrdinalIgnoreCase)) throw new IOException("路径不在安装目录中。");
                dirs.Add(dir);
            }
        var ordered = new List<string>(dirs);
        ordered.Sort((a, b) => b.Length.CompareTo(a.Length));
        foreach (string dir in ordered) RemoveIfEmpty(dir);
    }
    public static void RemoveIfEmpty(string dir)
    {
        if (!Directory.Exists(dir)) return;
        CheckPath(dir);
        using (var files = Directory.EnumerateFileSystemEntries(dir).GetEnumerator()) if (files.MoveNext()) return;
        Directory.Delete(dir, false);
    }
    public static string LinkTarget(string path)
    {
        if (!File.Exists(path)) return null;
        if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0) throw new IOException("快捷方式是重定向文件，未修改。\n" + path);
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        return shell.CreateShortcut(path).TargetPath as string;
    }
    public static void SaveShortcut(string path, string app)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        dynamic shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic link = shell.CreateShortcut(path);
        link.TargetPath = app;
        link.Arguments = "";
        link.WorkingDirectory = Path.GetDirectoryName(app);
        link.IconLocation = app + ",0";
        link.Description = "票笺 · 本地发票助手";
        link.Save();
        if (!Compare.Equals(LinkTarget(path), app)) throw new IOException("快捷方式保存失败。\n" + path);
    }
}
