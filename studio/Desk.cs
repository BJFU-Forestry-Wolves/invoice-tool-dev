using System;
using System.IO;
using System.Web.Script.Serialization;
using System.Diagnostics;
using System.Text;
using System.Linq;
using System.Collections.Generic;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;
using System.Drawing;
using System.Runtime.InteropServices;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;
using System.Reflection;
[assembly: AssemblyTitle("票笺")]
[assembly: AssemblyDescription("本地发票识别与报销整理")]
[assembly: AssemblyProduct("票笺")]
[assembly: AssemblyVersion("0.5.0.0")]
[assembly: AssemblyFileVersion("0.5.0.0")]

sealed partial class Desk : Form
{
    const string LocalPage = "https://ui.piaojian.invalid/index.html";
    static readonly string Install = AppDomain.CurrentDomain.BaseDirectory;
    readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 32000000, RecursionLimit = 64 };
    readonly WebView2 view = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = Color.FromArgb(245, 247, 249) };
    readonly SemaphoreSlim gate = new SemaphoreSlim(1, 1);
    readonly Dictionary<string, string> tickets = new Dictionary<string, string>();
    readonly string root, downloads;
    int requestSeq;
    bool legacyLibrary, closeApproved, checkingClose;
    [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr hwnd, int key, ref int value, int size);
    void Appearance(bool dark)
    {
        BackColor = view.DefaultBackgroundColor = dark ? Color.FromArgb(24,27,32) : Color.FromArgb(245,247,249);
        int flag = dark ? 1 : 0;
        if (IsHandleCreated) DwmSetWindowAttribute(Handle,20,ref flag,4);
    }
    void InitialTheme()
    {
        legacyLibrary = !File.Exists(Path.Combine(root,"appearance.txt")) && File.Exists(Path.Combine(root,"library","library.sqlite3"));
        try {
            string file = Path.Combine(root,"appearance.txt");
            string choice = File.Exists(file) ? File.ReadAllText(file) : legacyLibrary ? "classic" : "system";
            bool dark = choice == "graphite" || (choice == "system" &&
                Convert.ToInt32(Microsoft.Win32.Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize","AppsUseLightTheme",1)) == 0);
            Appearance(dark);
        } catch { Appearance(false); }
    }
    string exportDir; Process engine; StreamWriter pipe; bool busy, closing;
    [DllImport("shell32.dll")] static extern int SHGetKnownFolderPath([MarshalAs(UnmanagedType.LPStruct)] Guid id, uint f, IntPtr tok, out IntPtr path);
    static string GetDownloads() { IntPtr p; if (SHGetKnownFolderPath(new Guid("374DE290-123F-4565-9164-39C4925E467B"), 0, IntPtr.Zero, out p) != 0) return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "Downloads"); try { return Marshal.PtrToStringUni(p); } finally { Marshal.FreeCoTaskMem(p); } }
    static readonly bool Portable = File.Exists(Path.Combine(Install, "Piaojian.portable"));
    static string Storage()
    {
        var basePath = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        var preferred = Path.Combine(basePath, "Piaojian", "Data");
        var alternate = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "PiaojianData");
        string local = Path.Combine(Install, "PiaojianData");
        if (Portable)
        {
            Directory.CreateDirectory(local);
            string probe = Path.Combine(local, ".write-" + Guid.NewGuid().ToString("N"));
            using (File.Open(probe, FileMode.CreateNew, FileAccess.Write, FileShare.None)) { }
            File.Delete(probe);
            return local;
        }
        string[] candidates = new[] { preferred, alternate, local };
        foreach (string p in candidates) if (File.Exists(Path.Combine(p, "library", "library.sqlite3"))) return p;
        foreach (string p in candidates) try { Directory.CreateDirectory(p); var check = Path.Combine(p, ".write-" + Guid.NewGuid().ToString("N")); using (File.Open(check, FileMode.CreateNew, FileAccess.Write, FileShare.None)) { } File.Delete(check); return p; } catch (IOException) { } catch (UnauthorizedAccessException) { }
        throw new IOException("无法写入本地票夹，请检查当前用户的数据目录权限。");
    }
    [STAThread]
    public static void Main()
    {
        Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
        try
        {
            bool created; using (var mutex = new Mutex(true, "Local\\Piaojian-Desktop-3" + TestSuffix(), out created))
            {
                if (!created) { ShowExisting(); return; }
                Application.Run(new Desk()); GC.KeepAlive(mutex);
            }
        }
        catch (Exception e) { Fatal(e); }
    }
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int cmd);
    static void ShowExisting() { foreach (var p in Process.GetProcessesByName(Process.GetCurrentProcess().ProcessName)) if (p.Id != Process.GetCurrentProcess().Id && p.MainWindowHandle != IntPtr.Zero) { ShowWindow(p.MainWindowHandle, 9); SetForegroundWindow(p.MainWindowHandle); break; } }
    static string TestSuffix()
    {
#if TEST
        return "-Test";
#else
        return "";
#endif
    }
    static void Fatal(Exception e)
    {
#if TEST
        File.WriteAllText(Path.Combine(TestRoot,"error.txt"),e.ToString());Environment.ExitCode=1;
#else
        Environment.ExitCode = 1;
        try { File.WriteAllText(Path.Combine(Install, "startup-error.log"), e.GetType().Name + " " + e.Message); } catch { }
        MessageBox.Show("启动未完成。请检查本地文件夹权限和 Microsoft Edge WebView2 运行时。\n\n" + e.Message, "票笺", MessageBoxButtons.OK, MessageBoxIcon.Error);
#endif
    }
    Desk()
    {
#if TEST
        root=TestRoot;
#else
        root = Storage();
#endif
        Directory.CreateDirectory(root);
        string temp = Path.Combine(root, "runtime"); Directory.CreateDirectory(temp);
        Environment.SetEnvironmentVariable("TEMP", temp); Environment.SetEnvironmentVariable("TMP", temp);
#if TEST
        downloads=Path.Combine(root,"downloads");Directory.CreateDirectory(downloads);
#else
        downloads = GetDownloads();
#endif
        exportDir = downloads;
        Text = Portable ? "票笺 · 便携版" : "票笺"; Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); StartPosition = FormStartPosition.CenterScreen;
        var screen = Screen.FromPoint(Cursor.Position).WorkingArea;
        var scale = 1f; using (var graphics = CreateGraphics()) { scale = graphics.DpiX / 96f; }
        MinimumSize = new Size(Math.Min(screen.Width, (int)(900 * scale)), Math.Min(screen.Height, (int)(630 * scale)));
        Size = new Size(Math.Min(screen.Width - 30, (int)(1260 * scale)), Math.Min(screen.Height - 32, (int)(822 * scale)));
        InitialTheme();
        Controls.Add(view); Shown += Init;
        FormClosing += (s, e) => { if (busy) { e.Cancel = true; if (!closing) { closing = true; view.CoreWebView2.ExecuteScriptAsync("studio.stop();message('当前文件处理结束后将自动关闭。')"); } } };
        FormClosing += async (s, e) => {
            if (e.Cancel || closeApproved || view.CoreWebView2 == null) return;
            e.Cancel = true;
            if (checkingClose) return;
            checkingClose = true;
            try {
                string started = await view.CoreWebView2.ExecuteScriptAsync("typeof flushBeforeExit==='function' && flushBeforeExit()");
                if (started != "true") { closeApproved = true; BeginInvoke((Action)Close); }
            } catch { closeApproved = true; BeginInvoke((Action)Close); }
            finally { checkingClose = false; }
        };
        FormClosed += (s, e) => { if (engine != null) try { pipe.Close(); if (!engine.WaitForExit(1600)) engine.Kill(); engine.Dispose(); } catch { }; view.Dispose(); };
    }
    async void Init(object sender, EventArgs args)
    {
        try
        {
            view.AllowExternalDrop = true;
            var options = new CoreWebView2EnvironmentOptions("--disable-background-networking --disable-sync --disable-features=msEdgeSidebarV2");
            var env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(root, "web"), options);
            await view.EnsureCoreWebView2Async(env);
            var w = view.CoreWebView2; w.Settings.AreDevToolsEnabled = false; w.Settings.AreDefaultContextMenusEnabled = false; w.Settings.AreBrowserAcceleratorKeysEnabled = false; w.Settings.IsZoomControlEnabled = false; w.Settings.IsStatusBarEnabled = false; w.Settings.AreHostObjectsAllowed = false;
            w.SetVirtualHostNameToFolderMapping("ui.piaojian.invalid", Path.Combine(Install, "ui"), CoreWebView2HostResourceAccessKind.DenyCors);
            w.NewWindowRequested += (s, e) => e.Handled = true;
            w.NavigationStarting += (s, e) => { if (e.Uri != LocalPage) e.Cancel = true; };
            w.PermissionRequested += (s, e) => e.State = CoreWebView2PermissionState.Deny;
            w.DownloadStarting += (s, e) => e.Cancel = true;
            w.WebMessageReceived += Message;
#if TEST
        w.NavigationCompleted+=TestReady;
#endif
            await w.AddScriptToExecuteOnDocumentCreatedAsync("window.legacyLibrary=" + (legacyLibrary ? "true;" : "false;"));
            w.Navigate(LocalPage);
        }
        catch (Exception e) { Fatal(e); Close(); }
    }
    void Reply(object o) { if (!IsDisposed && !view.IsDisposed) view.CoreWebView2.PostWebMessageAsJson(json.Serialize(o)); }
    async Task<object> Receive()
    {
        var line = await engine.StandardOutput.ReadLineAsync(); if (line == null) throw new IOException("识别引擎已退出，请重试或检查安装是否完整");
        return json.DeserializeObject(line);
    }
    async Task<object> ReceiveWithin(int seconds, string timeoutMessage)
    {
        var task = Receive();
        using (var timer = new CancellationTokenSource())
        {
            if (await Task.WhenAny(task, Task.Delay(TimeSpan.FromSeconds(seconds), timer.Token)) == task)
            {
                timer.Cancel(); return await task;
            }
        }
        try { if (!engine.HasExited) engine.Kill(); } catch (InvalidOperationException) { }
        engine.Dispose(); engine = null; pipe = null;
        // Observe the pending read if the worker closed the pipe with an error.
        ObserveRead(task);
        throw new IOException(timeoutMessage);
    }
    static async void ObserveRead(Task<object> read) { try { await read; } catch (Exception) { } }
    async Task<object> Engine(string method, object payload)
    {
        await gate.WaitAsync(); try
        {
            if (engine == null || engine.HasExited)
            {
                if (engine != null) engine.Dispose();
                string folder = Path.Combine(Install, "InvoiceEngine"), temp = Path.Combine(root, "runtime"); Directory.CreateDirectory(temp);
                var si = new ProcessStartInfo(Path.Combine(folder, "InvoiceEngine.exe"), "\"" + Path.Combine(root, "library") + "\"") { UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = folder, RedirectStandardOutput = true, RedirectStandardInput = true, RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8 };
                foreach (var k in new[] { "TEMP", "TMP", "LOCALAPPDATA" }) si.EnvironmentVariables[k] = temp;
                si.EnvironmentVariables["PYTHONUTF8"] = "1"; si.EnvironmentVariables["OMP_NUM_THREADS"] = "2"; si.EnvironmentVariables["OPENBLAS_NUM_THREADS"] = "1";
                engine = Process.Start(si); engine.ErrorDataReceived += (s, e) => { }; engine.BeginErrorReadLine();
                pipe = new StreamWriter(engine.StandardInput.BaseStream, new UTF8Encoding(false)) { AutoFlush = true };
                await ReceiveWithin(45, "本地引擎启动超时，请重试。");
            }
            int seq = ++requestSeq;
            string task = Guid.NewGuid().ToString("N");
            await pipe.WriteLineAsync(json.Serialize(new { v = 1, task_id = task, method = method, seq = seq, payload = payload }));
            int wait = method == "default_destination" ? 8 : method == "export" ? 45 : 360;
            string timeout = method == "export" ? "导出长时间没有响应。请先检查目标目录，再更改位置重试。" : "处理超时，请稍后重试。";
            while (true)
            {
                var msg = (Dictionary<string, object>)await ReceiveWithin(wait, timeout);
                if ((int)msg["seq"] != seq || (string)msg["task_id"] != task || (int)msg["v"] != 1)
                    throw new IOException("本地引擎响应不匹配，请重新启动");
                if (msg.ContainsKey("progress")) { Reply(new { progress = msg["progress"] }); continue; }
                if (msg.ContainsKey("error")) throw new ArgumentException((string)msg["error"]);
                return msg["result"];
            }
        }
        finally { gate.Release(); }
    }
    string PickDirectory(string title, string start)
    {
#if TEST
        return title=="导出位置"?Path.Combine(root,"exports"):Path.Combine(root,"inputs");
#else
        using (var d = new FolderBrowserDialog { Description = title, SelectedPath = start, ShowNewFolderButton = true }) return d.ShowDialog(this) == DialogResult.OK ? d.SelectedPath : null;
#endif
    }
    string[] PickFiles()
    {
#if TEST
        return Directory.GetFiles(Path.Combine(root,"inputs"));
#else
        using (var d = new OpenFileDialog { Multiselect = true, Title = "选择发票", Filter = "发票文件|*.pdf;*.jpg;*.jpeg;*.png;*.webp;*.bmp;*.tiff;*.tif", CheckFileExists = true, RestoreDirectory = true }) return d.ShowDialog(this) == DialogResult.OK ? d.FileNames : null;
#endif
    }
    static readonly HashSet<string> Formats = new HashSet<string>(new[] { ".pdf", ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".tif" }, StringComparer.OrdinalIgnoreCase);
    object Expand(string[] paths)
    {
        if (paths == null) return null; var files = new List<object>(); var errors = new List<string>(); tickets.Clear();
        var todo = new Queue<string>(paths); while (todo.Count > 0)
        {
            string p = todo.Dequeue();
            if (files.Count >= 1000) throw new ArgumentException("每次最多选择 1000 张，请分批导入。");
            try
            {
                if ((File.GetAttributes(p) & FileAttributes.ReparsePoint) != 0) continue;
                if (Directory.Exists(p))
                {
                    if (string.Equals(Path.GetFullPath(p), Path.GetFullPath(root), StringComparison.OrdinalIgnoreCase)) continue;
                    foreach (var f in Directory.EnumerateFileSystemEntries(p)) if (Directory.Exists(f) || Formats.Contains(Path.GetExtension(f))) todo.Enqueue(f);
                }
                else if (Formats.Contains(Path.GetExtension(p))) { var token = Guid.NewGuid().ToString("N"); tickets[token] = p; files.Add(new { ticket = token, name = Path.GetFileName(p) }); }
                else errors.Add(Path.GetFileName(p) + " 格式不支持");
            }
            catch (IOException) { errors.Add(Path.GetFileName(p) + " 无法读取"); }
            catch (UnauthorizedAccessException) { errors.Add(Path.GetFileName(p) + " 无法访问"); }
        }
        return new { files = files, errors = errors };
    }
    async void Message(object sender, CoreWebView2WebMessageReceivedEventArgs evt)
    {
        if (evt.Source != LocalPage) return; int id = 0; try
        {
            var msg = (Dictionary<string, object>)json.DeserializeObject(evt.WebMessageAsJson); id = (int)msg["id"]; var op = (string)msg["method"]; var p = (Dictionary<string, object>)msg["payload"]; object result = null;
            // Return to the WinForms message loop before opening a native modal picker.
            if (op == "choose" || op == "destination" || op == "reveal") await Task.Yield();
            switch (op)
            {
                case "busy": busy = (bool)p["value"]; if (!busy && closing) BeginInvoke((Action)Close); break;
                case "readyToClose": closeApproved=true; BeginInvoke((Action)Close); break;
                case "appearance":
                    Appearance((string)p["effective"]=="graphite");
                    if ((bool)p["save"]) File.WriteAllText(Path.Combine(root,"appearance.txt"),
                        new[]{"classic","graphite","system"}.Contains((string)p["choice"]) ? (string)p["choice"] : "classic");
                    break;
                case "info": result = new { version = "0.5.0", portable = Portable, limited = WindowsIntegrity.IsLow(), storage = Path.Combine(root, "library"), downloadDir = downloads, exportDir = exportDir }; break;
                case "minimize": WindowState = FormWindowState.Minimized; break;
                case "maximize": WindowState = WindowState == FormWindowState.Maximized ? FormWindowState.Normal : FormWindowState.Maximized; break;
                case "close": BeginInvoke((Action)Close); break;
                case "destination":
                    if ((bool)p["reset"])
                    {
                        try { result = await Engine("default_destination", new { downloads = downloads }); }
                        catch (IOException) { result = new Dictionary<string, object> { { "path", Path.Combine(root, "票笺导出") }, { "fallback", true } }; }
                        exportDir = (string)((Dictionary<string, object>)result)["path"];
                    }
                    else
                    {
                        string chosen = PickDirectory("导出位置", Directory.Exists(exportDir) ? exportDir : root);
                        if (chosen != null) { exportDir = chosen; result = new { path = chosen, fallback = false }; }
                    }
                    break;
                case "choose": string[] paths; if ((bool)p["folder"]) { string folder = PickDirectory("选择包含发票的文件夹", downloads); paths = folder == null ? null : new[] { folder }; } else paths = PickFiles(); result = await Task.Run(() => Expand(paths)); break;
                case "drop": var dropped = evt.AdditionalObjects.OfType<CoreWebView2File>().Select(o => o.Path).Where(o => !string.IsNullOrEmpty(o)).ToArray(); result = await Task.Run(() => Expand(dropped)); break;
                case "add": var key = (string)p["ticket"]; if (!tickets.ContainsKey(key)) throw new ArgumentException("请重新选择文件"); var file = tickets[key]; tickets.Remove(key); result = await Engine("add", new { path = file }); break;
                case "reveal": var history = (object[])await Engine("history", new { }); var record = history.Cast<Dictionary<string, object>>().First(r => r["id"].Equals(p["id"])); string batch = (string)record["path"]; if (!Directory.Exists(batch)) throw new IOException("导出文件夹已被移动或删除"); if ((bool)p["book"]) { batch = Path.Combine(batch, "报销顺序表.xlsx"); if (!File.Exists(batch)) throw new IOException("找不到报销顺序表"); } Process.Start(new ProcessStartInfo(batch) { UseShellExecute = true }); break;
                case "export": p["destination"] = exportDir; result = await Engine(op, p); break;
                case "recognition.run": case "recognition.capabilities": case "review.detail": case "review.save":
                case "review.draft.save": case "review.draft.discard": case "review.history": case "review.queue":
                case "list": case "history": case "read": case "detail": case "preview": case "save": case "archive": result = await Engine(op, p); break;
                default: throw new ArgumentException("无效操作");
            }
            Reply(new { id = id, result = result });
        }
        catch (Exception e) { Reply(new { id = id, error = e.Message }); }
    }
}
