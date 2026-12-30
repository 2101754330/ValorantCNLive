using System;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

static class Program
{
    [DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    [STAThread]
    static void Main(string[] args)
    {
        try { SetProcessDPIAware(); } catch { }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);

        string url = "";
        string data = "";
        int w = 998;
        int h = 628;
        int ppid = 0;
        for (int i = 0; i < args.Length - 1; i++)
        {
            if (args[i] == "--url") url = args[i + 1];
            else if (args[i] == "--data") data = args[i + 1];
            else if (args[i] == "--width") { int.TryParse(args[i + 1], out w); }
            else if (args[i] == "--height") { int.TryParse(args[i + 1], out h); }
            else if (args[i] == "--ppid") { int.TryParse(args[i + 1], out ppid); }
        }
        if (url == "" || data == "") return;
        try { Directory.CreateDirectory(data); } catch { }
        Application.Run(new ShellForm(url, data, w, h, ppid));
    }
}

/// <summary>
/// 顶层透明“外框”窗口：主窗口用 1bit Region 裁剪圆角（Win10 没有 DWM 圆角），
/// 这里用分层窗口（UpdateLayeredWindow 逐像素 alpha）在主窗口边缘叠一圈抗锯齿描边 +
/// 外扩柔和投影，把 Region 的锯齿台阶完全盖住，得到平滑圆角与阴影。
/// </summary>
class RingForm : Form
{
    [StructLayout(LayoutKind.Sequential)] struct POINT { public int X; public int Y; }
    [StructLayout(LayoutKind.Sequential)] struct SIZE { public int cx; public int cy; }
    [StructLayout(LayoutKind.Sequential, Pack = 1)] struct BLENDFUNCTION { public byte BlendOp; public byte BlendFlags; public byte SourceConstantAlpha; public byte AlphaFormat; }
    [StructLayout(LayoutKind.Sequential)] struct BITMAPINFOHEADER
    {
        public uint biSize; public int biWidth; public int biHeight; public ushort biPlanes; public ushort biBitCount;
        public uint biCompression; public uint biSizeImage; public int biXPelsPerMeter; public int biYPelsPerMeter;
        public uint biClrUsed; public uint biClrImportant;
    }
    [StructLayout(LayoutKind.Sequential)] struct BITMAPINFO { public BITMAPINFOHEADER bmiHeader; public uint bmiColors; }

    [DllImport("user32.dll", SetLastError = true)]
    static extern bool UpdateLayeredWindow(IntPtr hwnd, IntPtr hdcDst, ref POINT pptDst, ref SIZE psize, IntPtr hdcSrc, ref POINT pptSrc, int crKey, ref BLENDFUNCTION pblend, int dwFlags);
    [DllImport("gdi32.dll")] static extern IntPtr CreateCompatibleDC(IntPtr hDC);
    [DllImport("gdi32.dll")] static extern bool DeleteDC(IntPtr hdc);
    [DllImport("gdi32.dll")] static extern IntPtr SelectObject(IntPtr hdc, IntPtr h);
    [DllImport("gdi32.dll")] static extern bool DeleteObject(IntPtr h);
    [DllImport("gdi32.dll")] static extern IntPtr CreateDIBSection(IntPtr hdc, ref BITMAPINFO pbmi, uint usage, out IntPtr ppvBits, IntPtr hSection, uint offset);

    readonly int outset;
    readonly int radius;
    readonly int cw, ch, ow, oh;
    IntPtr memDc = IntPtr.Zero;
    IntPtr hBmp = IntPtr.Zero;
    IntPtr oldObj = IntPtr.Zero;

    public RingForm(ShellForm owner, int contentW, int contentH, int cornerRadius, int shadowOutset)
    {
        cw = contentW; ch = contentH;
        radius = cornerRadius;
        outset = shadowOutset;
        ow = cw + 2 * outset; oh = ch + 2 * outset;
        FormBorderStyle = FormBorderStyle.None;
        ShowInTaskbar = false;
        StartPosition = FormStartPosition.Manual;
        Size = new Size(ow, oh);
        Owner = owner;
        TabStop = false;
        SetStyle(ControlStyles.Opaque | ControlStyles.UserPaint | ControlStyles.AllPaintingInWmPaint, true);
    }

    protected override bool ShowWithoutActivation { get { return true; } }

    protected override CreateParams CreateParams
    {
        get
        {
            CreateParams cp = base.CreateParams;
            // WS_EX_LAYERED | WS_EX_TRANSPARENT(点击穿透) | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW(不进任务栏/Alt-Tab)
            cp.ExStyle |= 0x00080000 | 0x00000020 | 0x08000000 | 0x00000080;
            return cp;
        }
    }

    protected override void OnPaintBackground(PaintEventArgs e) { }
    protected override void OnPaint(PaintEventArgs e) { }

    /// <summary>把 0~255 的浮点值安全钳到字节（Math.Round(255.5) 会得 256，强转 byte 会回绕成 0）。</summary>
    static byte B8(double v)
    {
        int i = (int)Math.Round(v);
        if (i < 0) i = 0;
        if (i > 255) i = 255;
        return (byte)i;
    }

    /// <summary>按像素解析距离场生成描边+投影的 32bpp 预乘位图（只做一次）。</summary>
    public void Build()
    {
        BITMAPINFO bmi = new BITMAPINFO();
        bmi.bmiHeader.biSize = (uint)Marshal.SizeOf(typeof(BITMAPINFOHEADER));
        bmi.bmiHeader.biWidth = ow;
        bmi.bmiHeader.biHeight = -oh;
        bmi.bmiHeader.biPlanes = 1;
        bmi.bmiHeader.biBitCount = 32;
        bmi.bmiHeader.biCompression = 0;
        IntPtr bits;
        memDc = CreateCompatibleDC(IntPtr.Zero);
        hBmp = CreateDIBSection(memDc, ref bmi, 0, out bits, IntPtr.Zero, 0);
        oldObj = SelectObject(memDc, hBmp);

        byte[] buf = new byte[ow * oh * 4];
        double cx = ow / 2.0, cy = oh / 2.0;
        double hw = cw / 2.0, hh = ch / 2.0;
        double sh = Math.Max(12.0, outset - 3.0);
        double r = radius;
        for (int y = 0; y < oh; y++)
        {
            double py = y + 0.5;
            double tc = (py - outset) / ch;
            if (tc < 0) tc = 0;
            if (tc > 1) tc = 1;
            // 描边颜色：顶部近白 → 底部浅灰（与界面顶栏/底色衔接）
            double cr = 243 + (212 - 243) * tc;
            double cg = 245 + (217 - 245) * tc;
            double cb = 248 + (225 - 248) * tc;
            for (int x = 0; x < ow; x++)
            {
                double px = x + 0.5;
                double qx = Math.Abs(px - cx) - (hw - r);
                double qy = Math.Abs(py - cy) - (hh - r);
                double ax = qx > 0 ? qx : 0;
                double ay = qy > 0 ? qy : 0;
                double d = Math.Sqrt(ax * ax + ay * ay) + Math.Min(Math.Max(qx, qy), 0) - r; // <0 在窗内
                double aS = 0;
                if (d > 0 && d < sh) { double t = 1 - d / sh; aS = 0.30 * t * t * Math.Sqrt(t); }
                double outer = (1.6 - d) / 0.8; if (outer > 1) outer = 1; else if (outer < 0) outer = 0;
                double inner = (d + 1.9) / 1.0; if (inner > 1) inner = 1; else if (inner < 0) inner = 0;
                double aR = outer * inner;
                double outA = aR + aS * (1 - aR);
                int idx = (y * ow + x) * 4;
                buf[idx] = B8(cb * aR);
                buf[idx + 1] = B8(cg * aR);
                buf[idx + 2] = B8(cr * aR);
                buf[idx + 3] = B8(outA * 255);
            }
        }
        Marshal.Copy(buf, 0, bits, buf.Length);
    }

    /// <summary>把外框窗口贴到主窗口左上角（屏幕坐标）。只移动分层表面，不重算位图。</summary>
    public void MoveTo(int screenX, int screenY)
    {
        if (memDc == IntPtr.Zero) return;
        POINT dst; dst.X = screenX - outset; dst.Y = screenY - outset;
        SIZE sz; sz.cx = ow; sz.cy = oh;
        POINT src; src.X = 0; src.Y = 0;
        BLENDFUNCTION bf; bf.BlendOp = 0; bf.BlendFlags = 0; bf.SourceConstantAlpha = 255; bf.AlphaFormat = 1;
        UpdateLayeredWindow(this.Handle, IntPtr.Zero, ref dst, ref sz, memDc, ref src, 0, ref bf, 2);
    }

    protected override void Dispose(bool disposing)
    {
        if (oldObj != IntPtr.Zero) { SelectObject(memDc, oldObj); oldObj = IntPtr.Zero; }
        if (hBmp != IntPtr.Zero) { DeleteObject(hBmp); hBmp = IntPtr.Zero; }
        if (memDc != IntPtr.Zero) { DeleteDC(memDc); memDc = IntPtr.Zero; }
        base.Dispose(disposing);
    }
}

class ShellForm : Form
{
    [DllImport("user32.dll")]
    static extern bool ReleaseCapture();
    [DllImport("user32.dll")]
    static extern IntPtr SendMessage(IntPtr hWnd, uint Msg, IntPtr wParam, IntPtr lParam);
    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int val, int size);

    WebView2 web;
    RingForm ring;
    bool nativeRound = false;
    string baseUrl;
    string dataDir;
    Uri baseUri;
    int parentPid = 0;
    int cornerRadius = 14;
    int shadowOutset = 18;
    System.Windows.Forms.Timer ping;
    int fails = 0;
    bool closingSilently = false;

    static double GetDpiScale()
    {
        try
        {
            using (Graphics g = Graphics.FromHwnd(IntPtr.Zero))
            {
                double s = g.DpiX / 96.0;
                if (s < 1.0) s = 1.0;
                if (s > 2.5) s = 2.5;
                return s;
            }
        }
        catch { return 1.0; }
    }

    public ShellForm(string url, string data, int w, int h, int ppid)
    {
        baseUrl = url;
        dataDir = data;
        parentPid = ppid;
        try { baseUri = new Uri(url); } catch { baseUri = null; }

        double scale = GetDpiScale();
        cornerRadius = (int)Math.Round(14 * scale);
        shadowOutset = (int)Math.Round(18 * scale);

        Text = "同局全员战绩";
        FormBorderStyle = FormBorderStyle.None;
        StartPosition = FormStartPosition.Manual;
        ShowInTaskbar = true;
        BackColor = Color.FromArgb(241, 242, 245);
        DoubleBuffered = true;
        try
        {
            var asm = System.Reflection.Assembly.GetExecutingAssembly();
            using (var s = asm.GetManifestResourceStream("app.ico"))
            {
                if (s != null) Icon = new Icon(s);
            }
        }
        catch { }

        Rectangle wa = Screen.PrimaryScreen.WorkingArea;
        int sw = (int)Math.Round(w * scale);
        int sh = (int)Math.Round(h * scale);
        int maxW = Math.Max(640, wa.Width - 24);
        int maxH = Math.Max(480, wa.Height - 24);
        if (sw > maxW) sw = maxW;
        if (sh > maxH) sh = maxH;
        Size = new Size(sw, sh);
        Location = new Point(wa.Left + (wa.Width - sw) / 2, wa.Top + (wa.Height - sh) / 2);

        try
        {
            web = new WebView2();
            web.Dock = DockStyle.Fill;
            web.DefaultBackgroundColor = Color.FromArgb(241, 242, 245);
            Controls.Add(web);
        }
        catch { }

        ping = new System.Windows.Forms.Timer();
        ping.Interval = 1500;
        ping.Tick += OnPing;
    }

    protected override async void OnShown(EventArgs e)
    {
        base.OnShown(e);
        ApplyRound();
        if (!nativeRound)
        {
            // Win10：再叠一层逐像素 alpha 的抗锯齿外框 + 投影，盖住 Region 的锯齿边
            try
            {
                ring = new RingForm(this, this.Width, this.Height, cornerRadius, shadowOutset);
                ring.Build();
                ring.Show();
                ring.MoveTo(this.Left, this.Top);
            }
            catch { ring = null; }
        }
        ping.Start();
        if (web == null) { Close(); return; }
        try
        {
            CoreWebView2Environment env = await CoreWebView2Environment.CreateAsync(null, dataDir);
            await web.EnsureCoreWebView2Async(env);
            CoreWebView2Settings st = web.CoreWebView2.Settings;
            st.AreDevToolsEnabled = false;
            st.AreDefaultContextMenusEnabled = false;
            st.IsStatusBarEnabled = false;
            st.IsZoomControlEnabled = false;
            st.AreBrowserAcceleratorKeysEnabled = false;
            st.IsPasswordAutosaveEnabled = false;
            st.IsGeneralAutofillEnabled = false;
            web.CoreWebView2.WebMessageReceived += OnWebMessage;
            try { File.WriteAllText(Path.Combine(dataDir, "shell_ok.txt"), "ok"); } catch { }
            web.CoreWebView2.Navigate(baseUrl);
        }
        catch (Exception ex)
        {
            try { File.WriteAllText(Path.Combine(dataDir, "shell_err.txt"), ex.ToString()); } catch { }
            closingSilently = true;
            Close();
        }
    }

    protected override void OnLocationChanged(EventArgs e)
    {
        base.OnLocationChanged(e);
        if (ring != null && this.WindowState != FormWindowState.Minimized)
        {
            ring.MoveTo(this.Left, this.Top);
        }
    }

    protected override void OnResize(EventArgs e)
    {
        base.OnResize(e);
        if (ring == null) return;
        if (this.WindowState == FormWindowState.Minimized)
        {
            if (ring.Visible) ring.Hide();
        }
        else
        {
            if (!ring.Visible) ring.Show();
            ring.MoveTo(this.Left, this.Top);
        }
    }

    void OnWebMessage(object sender, CoreWebView2WebMessageReceivedEventArgs e)
    {
        string m = null;
        try { m = e.TryGetWebMessageAsString(); } catch { }
        if (m == null) return;
        if (m == "drag")
        {
            ReleaseCapture();
            SendMessage(this.Handle, 0xA1, (IntPtr)2, IntPtr.Zero);
        }
        else if (m == "min")
        {
            this.WindowState = FormWindowState.Minimized;
        }
        else if (m == "close" || m == "quit")
        {
            this.Close();
        }
    }

    void ApplyRound()
    {
        // Win11：让 DWM 做原生圆角（自带抗锯齿与投影）
        try
        {
            int pref = 2; // DWMWCP_ROUND
            int hr = DwmSetWindowAttribute(this.Handle, 33, ref pref, 4);
            if (hr == 0) { nativeRound = true; return; }
        }
        catch { }
        // Win10：用圆角矩形 Region 裁切，再由 RingForm 外框做抗锯齿
        try
        {
            int d = cornerRadius * 2;
            using (GraphicsPath path = new GraphicsPath())
            {
                path.AddArc(0, 0, d, d, 180, 90);
                path.AddArc(this.Width - d, 0, d, d, 270, 90);
                path.AddArc(this.Width - d, this.Height - d, d, d, 0, 90);
                path.AddArc(0, this.Height - d, d, d, 90, 90);
                path.CloseFigure();
                this.Region = new Region(path);
            }
        }
        catch { }
    }

    void OnPing(object sender, EventArgs e)
    {
        // 优先直接检测父进程存活（零 socket/线程开销），仅无 --ppid 时回退 TCP 探测
        if (parentPid > 0)
        {
            bool alive = false;
            try
            {
                using (Process p = Process.GetProcessById(parentPid))
                {
                    alive = !p.HasExited;
                }
            }
            catch { alive = false; }
            if (!alive)
            {
                ping.Stop();
                closingSilently = true;
                this.Close();
            }
            return;
        }
        if (baseUri == null) return;
        bool ok = false;
        try
        {
            using (TcpClient c = new TcpClient())
            {
                IAsyncResult ar = c.BeginConnect(baseUri.Host, baseUri.Port, null, null);
                if (ar.AsyncWaitHandle.WaitOne(400))
                {
                    c.EndConnect(ar);
                    ok = true;
                }
            }
        }
        catch { ok = false; }
        if (ok) { fails = 0; return; }
        fails++;
        if (fails >= 3)
        {
            ping.Stop();
            closingSilently = true;
            this.Close();
        }
    }

    static void QuickPost(string u)
    {
        try
        {
            HttpWebRequest req = (HttpWebRequest)WebRequest.Create(u);
            req.Method = "POST";
            req.ContentLength = 0;
            req.Timeout = 500;
            req.ReadWriteTimeout = 500;
            using (req.GetResponse()) { }
        }
        catch { }
    }

    protected override void OnFormClosing(FormClosingEventArgs e)
    {
        base.OnFormClosing(e);
        ping.Stop();
        if (ring != null)
        {
            try { ring.Close(); ring.Dispose(); } catch { }
            ring = null;
        }
        if (!closingSilently && baseUri != null)
        {
            // 同步通知后台 /api/quit（短超时），确保宿主进程退出前请求已送达
            string quit = new Uri(baseUri, "api/quit").ToString();
            QuickPost(quit);
        }
    }
}
