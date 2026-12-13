using System;
using System.IO;
using System.Linq;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows.Forms;
using System.Threading;
using System.Threading.Tasks;
using System.Diagnostics;
using System.Reflection;
using Microsoft.Win32;
using W = InstallSupport;

[assembly: AssemblyProduct("票笺")]
[assembly: AssemblyTitle("票笺安装程序")]
[assembly: AssemblyVersion("0.4.0.0")]
[assembly: AssemblyFileVersion("0.4.0.0")]

sealed class Setup : Form
{
    static readonly Color Ink = Color.FromArgb(22, 52, 54);
    static readonly Color Muted = Color.FromArgb(79, 105, 112);
    static readonly Color Green = Color.FromArgb(7, 123, 99);
    readonly TextBox path = new TextBox();
    readonly CheckBox desktop = new CheckBox();
    readonly Button install, browse, cancel, reset;
    readonly Label status, subtitle;
    readonly ProgressBar progress = new ProgressBar();
    bool working, done;
    string installed;

    Label Caption(string text, int x, int y, int w, int h, float size, Color color, bool bold = false)
    {
        var item = new Label { Text = text, Left = x, Top = y, Width = w, Height = h,
            ForeColor = color, BackColor = Color.Transparent, UseMnemonic = false,
            Font = new Font(Font.FontFamily, size, bold ? FontStyle.Bold : FontStyle.Regular),
            TextAlign = ContentAlignment.MiddleLeft };
        Controls.Add(item);
        return item;
    }
    Button ActionButton(string text, int x, int y, int width, bool primary)
    {
        var button = new Button { Text = text, Left = x, Top = y, Width = width, Height = 38,
            ForeColor = primary ? Color.White : Ink, BackColor = primary ? Green : Color.White,
            FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand, UseVisualStyleBackColor = false };
        button.FlatAppearance.BorderColor = primary ? Green : Color.FromArgb(213,225,225);
        button.FlatAppearance.MouseOverBackColor = primary ? Color.FromArgb(0,101,83) : Color.FromArgb(235,247,243);
        Controls.Add(button);
        return button;
    }
    protected override void OnPaintBackground(PaintEventArgs e)
    {
        base.OnPaintBackground(e);
        float scale = ClientSize.Width / 584f;
        var rect = new Rectangle(0, 0, ClientSize.Width, (int)(109 * scale));
        using (var brush = new LinearGradientBrush(rect, Ink, Color.FromArgb(18,91,80), 10f))
            e.Graphics.FillRectangle(brush, rect);
        e.Graphics.SmoothingMode = SmoothingMode.AntiAlias;
        using (var pen = new Pen(Color.FromArgb(40,127,239,207), 1.4f*scale))
            for (int i=0; i<4; i++) e.Graphics.DrawEllipse(pen,(435+i*15)*scale,(-90+i*8)*scale,215*scale,195*scale);
        e.Graphics.DrawIcon(Icon, new Rectangle((int)(29*scale),(int)(29*scale),(int)(51*scale),(int)(51*scale)));
        using (var pen = new Pen(Color.FromArgb(226,233,232)))
            e.Graphics.DrawLine(pen,0,366*scale,ClientSize.Width,366*scale);
    }
    public Setup()
    {
        Text = "安装票笺";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        BackColor = Color.White;
        Font = new Font("Microsoft YaHei UI", 10f);
        AutoScaleDimensions = new SizeF(96,96);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(584,440);
        StartPosition = FormStartPosition.CenterScreen;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        DoubleBuffered = true;
        Caption("票笺", 96, 19, 80, 41, 19f, Color.White, true);
        Caption("v" + Deployment.VersionText + "   /   Windows x64", 168, 26, 280, 34, 10f, Color.FromArgb(176,230,211));
        subtitle = Caption("本地发票助手    ·    内置中文识别模型", 98, 60, 416, 26, 10f, Color.FromArgb(222,244,237));
        Caption("安装位置", 27, 128, 125, 28, 11f, Ink, true);
        reset = ActionButton("恢复默认", 440, 126, 116, false);
        reset.FlatAppearance.BorderSize = 0;
        reset.Height = 29;
        reset.ForeColor = Green;
        reset.TextAlign = ContentAlignment.MiddleRight;
        reset.Click += (s,e) => path.Text = W.DefaultPath;
        var field = new Panel { Left=30, Top=164, Width=420, Height=38, BackColor=Color.FromArgb(244,248,248) };
        path.SetBounds(10, 8, 400, 24);
        path.AccessibleName = "安装位置";
        path.ForeColor = Ink;
        path.BorderStyle = BorderStyle.None;
        path.BackColor = field.BackColor;
        path.Text = W.Previous() ?? W.DefaultPath;
        field.Controls.Add(path);
        Controls.Add(field);
        browse = ActionButton("浏览…",460,164,94,false);
        browse.Click += Browse;
        Caption("仅为当前用户安装，自动添加开始菜单和系统卸载入口。",28,211,530,25,9.5f,Muted);
        desktop.SetBounds(30,244,510,31);
        desktop.Text = "  创建桌面快捷方式";
        desktop.ForeColor = Ink;
        using (var key = Registry.CurrentUser.OpenSubKey(W.Key))
            desktop.Checked = key == null || !Object.Equals(key.GetValue("DesktopShortcut", 1), 0);
        Controls.Add(desktop);
        status = Caption(Deployment.EdgePresent() ? "已检测到 WebView2，安装和识别均可离线完成。" : "缺少 WebView2，安装时将联网下载微软运行时。",28,278,527,65,9.5f,Muted);
        progress.SetBounds(30,345,524,6);
        progress.Visible = false;
        Controls.Add(progress);
        Caption("需要 300 MB 可用空间",28,383,275,35,9.5f,Muted);
        cancel = ActionButton("取消",318,383,94,false);
        cancel.Click += (s,e) => Close();
        install = ActionButton(W.Previous() == null ? "开始安装" : "更新安装",423,383,131,true);
        install.Click += Start;
        CancelButton = cancel;
        AcceptButton = install;
        Shown += (s,e) => install.Focus();
        FormClosing += (s,e) => { if (working) e.Cancel = true; };
        if (WindowsIntegrity.IsLow())
        {
            Failed("安装包处于低完整性目录。请从发行页重新下载到系统「下载」文件夹后运行。仅更改目标目录无法解除限制。");
            install.Enabled = browse.Enabled = reset.Enabled = desktop.Enabled = path.Enabled = false;
            cancel.Text = "关闭";
        }
    }
    void Browse(object sender, EventArgs e)
    {
        using (var picker = new FolderBrowserDialog { Description = "选择安装文件夹。已包含其他文件时，会建议使用其中的 Piaojian 子目录。", ShowNewFolderButton = true })
        {
            if (Directory.Exists(path.Text)) picker.SelectedPath = path.Text;
            if (picker.ShowDialog(this) != DialogResult.OK) return;
            try
            {
                string dir = picker.SelectedPath;
                if (Directory.GetParent(dir) == null || (!W.IsOwned(dir) && Directory.EnumerateFileSystemEntries(dir).Any()))
                    dir = Path.Combine(dir, "Piaojian");
                path.Text = dir;
                path.SelectionStart = path.Text.Length;
                path.ScrollToCaret();
                status.ForeColor = Muted;
                status.Text = "请确认上方的完整路径。旧版的本地票夹会保留。";
            }
            catch (Exception ex) { Failed(ex.Message); }
        }
    }
    void Failed(string reason)
    {
        status.ForeColor = Color.FromArgb(166,52,38);
        status.Text = reason;
        status.AccessibleDescription = reason;
        progress.Hide();
    }
    async void Start(object sender, EventArgs e)
    {
        if (working) return;
        if (done)
        {
            try
            {
                Process.Start(new ProcessStartInfo(Path.Combine(installed,W.Program)) { WorkingDirectory=installed, UseShellExecute=true });
                Close();
            }
            catch (Exception ex) { Failed("已安装，但启动失败。" + ex.Message); }
            return;
        }
        string target = path.Text;
        bool shortcut = desktop.Checked;
        working = true;
        install.Enabled = cancel.Enabled = browse.Enabled = reset.Enabled = desktop.Enabled = path.Enabled = false;
        status.ForeColor = Green;
        progress.Value = 0;
        progress.Visible = true;
        install.Text = "正在安装…";
        try
        {
            var updates = new Progress<Tuple<int,string>>(message => {
                if (!working) return;
                status.Text = message.Item2; progress.Value = message.Item1;
            });
            installed = await Task.Run(() => Deployment.Install(target,shortcut,
                (v,msg) => ((IProgress<Tuple<int,string>>)updates).Report(Tuple.Create(v,msg))));
            path.Text = installed;
            done = true;
            progress.Value = 100;
            subtitle.Text = "已安装到当前账户";
            status.Text = "安装完成。可从开始菜单打开票笺，或从 Windows「已安装的应用」中卸载。";
            install.Text = "打开票笺";
            cancel.Text = "完成";
        }
        catch (Exception ex)
        {
            Failed((ex is UnauthorizedAccessException ? "没有写入权限，请更改位置并检查快捷方式权限。" : "安装未完成。") + ex.Message);
            path.Enabled = browse.Enabled = reset.Enabled = desktop.Enabled = true;
            install.Text = "重试";
        }
        finally { working = false; install.Enabled = cancel.Enabled = true; }
    }
    [STAThread]
    static int Main(string[] args)
    {
        if (args.Length == 1 && args[0] == "--verify-only")
        {
            string dest = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "verify-" + Guid.NewGuid().ToString("N").Substring(0,8));
            if (Directory.Exists(dest)) return 1;
            try
            {
                Directory.CreateDirectory(dest);
                Deployment.Extract(dest, (v,s) => {});
                File.WriteAllText(Path.Combine(dest,"verified.txt"),"OK");
                return 0;
            }
            catch (Exception ex) { if (Directory.Exists(dest)) File.WriteAllText(Path.Combine(dest,"error.txt"),ex.ToString()); return 1; }
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        try
        {
            bool acquired;
            using (var mutex = new Mutex(true, W.LockName, out acquired))
            {
                if (!acquired) { MessageBox.Show("已有安装或卸载窗口，请先完成当前操作。", "票笺"); return 2; }
                using (var form = new Setup()) Application.Run(form);
                GC.KeepAlive(mutex);
            }
            return 0;
        }
        catch (Exception ex) { MessageBox.Show(ex.Message,"安装未完成",MessageBoxButtons.OK,MessageBoxIcon.Error); return 1; }
    }
}
