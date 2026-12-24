// The little message at the bottom right of the clinic's screen while an appointment goes into Open Dental (Dec 24):
// what is coming, for when and in which chair, and a countdown until it's there. No patient's name, phone or email.
// The clinic program runs as a Windows service, which can't show anything itself, so:
//   ProfoundNotice.exe send <id>     (the service) starts "show" for everybody signed in at this computer
//   ProfoundNotice.exe show <file>   the message; it reads its file again and again and closes by itself
//                                    10 seconds after the job ended, also after a failure (Patrice, Dec 24)
//   ProfoundNotice.exe demo          three made-up messages, to look at. Nothing else happens.
// The file, "now\<id>.txt" next to this program (agent/notice.py writes it): key=value lines
//   run      changes when the same job is tried again: the open message starts over
//   state    working | done | waiting | failed        title, line, note: the texts
//   link     after a failure: the clinic's Problems page, opened in that person's browser by "See more on Profound dashboard"
//   started  when the job began (seconds since 1970, UTC)         seconds: how long such a job usually takes
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("Profound")]
[assembly: AssemblyProduct("Profound")]

namespace Profound
{
    static class Notice
    {
        [DllImport("user32.dll")] static extern bool SetProcessDPIAware();

        static string Folder { get { return Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location); } }

        [STAThread]
        static int Main(string[] args)
        {
            try
            {
                if (args.Length == 2 && args[0] == "send" && Regex.IsMatch(args[1], "^[0-9a-f]{8,32}$"))
                    return Everybody.Show(Assembly.GetExecutingAssembly().Location, Path.Combine(Path.Combine(Folder, "now"), args[1] + ".txt"));
                if (args.Length == 2 && args[0] == "show") return Show(args[1]);
                if (args.Length == 1 && args[0] == "demo") return Demo();
            }
            catch (Exception) { return 1; }          // never a crash window at the clinic
            return 2;
        }

        static int Show(string file)
        {
            try { SetProcessDPIAware(); } catch (Exception) { }
            bool first;
            string name = "Local\\ProfoundNotice-" + Path.GetFileNameWithoutExtension(file);
            using (new Mutex(true, name, out first))
            {
                if (!first) return 0;                // it's open already and reads the new text by itself
                Application.EnableVisualStyles();
                Application.ThreadException += delegate { Environment.Exit(1); };
                Card card = new Card(file);
                Application.Run(card);
            }
            return 0;
        }

        static int Demo()
        {
            string dir = Path.Combine(Path.GetTempPath(), "ProfoundNoticeDemo");
            Directory.CreateDirectory(dir);
            string[,] all = {
                { "New appointment", "Thu Dec 24, 4:00 PM, Operatory 1", "Added to Open Dental", "done", "", "" },
                { "Appointment moving", "Thu Dec 24, 5:30 PM, Operatory 2", "Moved in Open Dental", "done", "", "" },
                { "Cancellation", "Thu Dec 24, 6:00 PM, Operatory 1", "Couldn't be cancelled in Open Dental", "failed",
                  "Open Dental showed something the program didn't expect, so it stopped before changing anything.", "https://profound-connector.onrender.com/dashboard" } };
            for (int i = 0; i < 3; i++)
            {
                string file = Path.Combine(dir, "demo" + i + ".txt");
                double now = Card.Now();
                Write(file, "1", "working", all[i, 0], all[i, 1], "", "", now, 8 + 2 * i);
                Process.Start(new ProcessStartInfo(Assembly.GetExecutingAssembly().Location, "show \"" + file + "\"") { UseShellExecute = false });
                Thread.Sleep(700);
            }
            for (int i = 0; i < 3; i++)
            {
                Thread.Sleep(i == 0 ? 6500 : 2500);
                Write(Path.Combine(dir, "demo" + i + ".txt"), "1", all[i, 3], all[i, 2], all[i, 1], all[i, 4], all[i, 5], 0, 1);
            }
            return 0;
        }

        static void Write(string file, string run, string state, string title, string line, string note, string link, double started, int seconds)
        {
            File.WriteAllText(file + ".new", "run=" + run + "\nstate=" + state + "\ntitle=" + title + "\nline=" + line + "\nnote=" + note + "\nlink=" + link
                + "\nstarted=" + started.ToString("0.000", CultureInfo.InvariantCulture) + "\nseconds=" + seconds + "\n", new UTF8Encoding(false));
            if (File.Exists(file)) File.Delete(file);
            File.Move(file + ".new", file);
        }
    }

    class Card : Form
    {
        const string WindowName = "Profound notice";
        static readonly Color Back = Color.FromArgb(22, 34, 43), Edge = Color.FromArgb(52, 70, 82), Text1 = Color.FromArgb(240, 246, 250),
            Text2 = Color.FromArgb(166, 187, 200), Blue = Color.FromArgb(116, 195, 236), Green = Color.FromArgb(79, 201, 140),
            Red = Color.FromArgb(255, 122, 112), Track = Color.FromArgb(44, 60, 71);

        readonly string file;
        readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
        readonly Image logo;
        Dictionary<string, string> said = new Dictionary<string, string>();
        DateTime closeAt = DateTime.MaxValue, giveUp;
        const int StaysFor = 10;        // seconds, once the job ended
        bool overClose, overLink;
        const string More = "See more on Profound dashboard";
        Rectangle linkBox;
        float k = 1;                    // the screen's size setting (1.25 at 125%)

        [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int w, int hh, uint flags);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr FindWindowEx(IntPtr parent, IntPtr after, string cls, string title);
        [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out RECT r);
        [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
        [DllImport("dwmapi.dll")] static extern int DwmSetWindowAttribute(IntPtr h, int what, ref int value, int size);
        [StructLayout(LayoutKind.Sequential)] struct RECT { public int Left, Top, Right, Bottom; }

        public Card(string file)
        {
            this.file = file;
            Text = WindowName;
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            StartPosition = FormStartPosition.Manual;
            DoubleBuffered = true;
            BackColor = Back;
            using (Graphics g = CreateGraphics()) k = Math.Max(1, g.DpiX / 96f);
            Size = new Size((int)(392 * k), (int)(112 * k));
            try { logo = Image.FromStream(Assembly.GetExecutingAssembly().GetManifestResourceStream("logo.png")); } catch (Exception) { }
            Read();
            giveUp = DateTime.UtcNow.AddMinutes(10);          // the program ended without a word: not on the screen for ever
            Place();
            timer.Interval = 100;
            timer.Tick += delegate { Tick(); };
            timer.Start();
        }

        // Shown without taking the keyboard from what somebody is typing, and not in Alt+Tab
        protected override bool ShowWithoutActivation { get { return true; } }
        protected override CreateParams CreateParams
        {
            get { CreateParams p = base.CreateParams; p.ExStyle |= 0x08000000 /* NOACTIVATE */ | 0x00000080 /* TOOLWINDOW */ | 0x00000008 /* TOPMOST */; return p; }
        }
        protected override void WndProc(ref Message m)
        {
            if (m.Msg == 0x0021 /* WM_MOUSEACTIVATE */) { m.Result = (IntPtr)3 /* MA_NOACTIVATE */; return; }
            base.WndProc(ref m);
        }

        protected override void OnShown(EventArgs e)
        {
            base.OnShown(e);
            try { int round = 2; DwmSetWindowAttribute(Handle, 33, ref round, 4); } catch (Exception) { }       // Windows 11's round corners
            try { SetWindowPos(Handle, (IntPtr)(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010); } catch (Exception) { }
        }

        // Bottom right, above the messages that are open already
        void Place()
        {
            Rectangle area = Screen.PrimaryScreen.WorkingArea;
            int gap = (int)(12 * k), x = area.Right - Width - gap, y = area.Bottom - Height - gap;
            var others = new List<Rectangle>();
            try
            {
                IntPtr h = IntPtr.Zero;
                while (others.Count < 20 && (h = FindWindowEx(IntPtr.Zero, h, null, WindowName)) != IntPtr.Zero)
                {
                    RECT r;
                    if (h != Handle && IsWindowVisible(h) && GetWindowRect(h, out r)) others.Add(Rectangle.FromLTRB(r.Left, r.Top, r.Right, r.Bottom));
                }
            }
            catch (Exception) { }
            for (int tries = 0; tries < 20 && y > area.Top; tries++)
            {
                int i = others.FindIndex(delegate (Rectangle o) { return o.IntersectsWith(new Rectangle(x, y, Width, Height)); });
                if (i < 0) break;
                y = others[i].Top - gap - Height;
            }
            Location = new Point(x, Math.Max(area.Top, y));
        }

        public static double Now() { return (DateTime.UtcNow - new DateTime(1970, 1, 1, 0, 0, 0, DateTimeKind.Utc)).TotalSeconds; }
        string Get(string key) { string v; return said.TryGetValue(key, out v) ? v : ""; }
        double Number(string key) { double d; return double.TryParse(Get(key), NumberStyles.Float, CultureInfo.InvariantCulture, out d) ? d : 0; }

        void Read()
        {
            try
            {
                var now = new Dictionary<string, string>();
                foreach (string l in File.ReadAllText(file, Encoding.UTF8).Replace("\r", "").Split('\n'))
                {
                    int i = l.IndexOf('=');
                    if (i > 0) now[l.Substring(0, i)] = l.Substring(i + 1);
                }
                if (!now.ContainsKey("state") || !now.ContainsKey("run")) return;
                string before = Get("run") + Get("state");
                said = now;
                if (before == Get("run") + Get("state")) return;
                string s = Get("state");
                closeAt = s == "working" ? DateTime.MaxValue : DateTime.UtcNow.AddSeconds(StaysFor);
                giveUp = DateTime.UtcNow.AddMinutes(10);
                Fit();
            }
            catch (IOException) { }                 // being written right now: read again in a moment
            catch (UnauthorizedAccessException) { }
        }

        Font Letters(string name, float points) { return new Font(name, points * 96 / 72 * k, GraphicsUnit.Pixel); }

        // A failure says why (up to 4 lines) and has a link: the card is as tall as that needs
        void Fit()
        {
            int tall = (int)(112 * k);
            linkBox = Rectangle.Empty;
            string link = Get("link");
            if (Get("state") == "failed")
            {
                float y = 84 * k;
                using (Graphics g = CreateGraphics())
                using (var small = Letters("Segoe UI", 9.5f)) using (var under = new Font(small, FontStyle.Underline))
                {
                    y += Math.Min(g.MeasureString(Get("note"), small, (int)(Width - 32 * k)).Height, small.GetHeight(g) * 4 + 6 * k) + 6 * k;
                    if (link.StartsWith("https://") || link.StartsWith("http://"))
                    {
                        SizeF s = g.MeasureString(More, under);
                        linkBox = new Rectangle((int)(15 * k), (int)y, (int)s.Width + 2, (int)s.Height + 1);
                        y = linkBox.Bottom;
                    }
                }
                tall = Math.Max(tall, (int)(y + 14 * k));
            }
            if (tall == Height) return;
            Height = tall;
            Place();
        }

        static DateTime Later(DateTime a, DateTime b) { return a > b ? a : b; }

        void Tick()
        {
            Read();
            string s = Get("state");
            // not under the mouse: somebody is reading it, or on the way to the link
            if (closeAt != DateTime.MaxValue && Bounds.Contains(Cursor.Position) && DateTime.UtcNow < giveUp) closeAt = Later(closeAt, DateTime.UtcNow.AddSeconds(2));
            if (DateTime.UtcNow >= closeAt || DateTime.UtcNow >= giveUp || s == "") { timer.Stop(); Close(); return; }
            Invalidate();
        }

        Rectangle CloseBox { get { return new Rectangle(Width - (int)(34 * k), (int)(6 * k), (int)(28 * k), (int)(28 * k)); } }
        protected override void OnMouseMove(MouseEventArgs e) { overClose = CloseBox.Contains(e.Location); overLink = linkBox.Contains(e.Location); Cursor = overClose || overLink ? Cursors.Hand : Cursors.Default; Invalidate(); }
        protected override void OnMouseLeave(EventArgs e) { overClose = overLink = false; Invalidate(); }
        protected override void OnMouseUp(MouseEventArgs e) 
        {
            if (e.Button != MouseButtons.Left) return;
            if (CloseBox.Contains(e.Location)) { Close(); return; }
            if (!linkBox.Contains(e.Location)) return;
            try { Process.Start(new ProcessStartInfo(Get("link")) { UseShellExecute = true }); Close(); }      // read: it has done its work
            catch (Exception) { }
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            Graphics g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = TextRenderingHint.ClearTypeGridFit;
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            string state = Get("state");
            double all = Math.Max(1, Number("seconds")), gone = Math.Max(0, Now() - Number("started")), left = all - gone;
            Color main = state == "failed" ? Red : state == "done" ? Green : Blue;
            using (var pen = new Pen(Edge)) g.DrawRectangle(pen, 0, 0, Width - 1, Height - 1);
            using (var small = new Font("Segoe UI", 9f * 96 / 72 * k, GraphicsUnit.Pixel))
            using (var title = new Font("Segoe UI Semibold", 11.5f * 96 / 72 * k, GraphicsUnit.Pixel))
            using (var line = new Font("Segoe UI", 10f * 96 / 72 * k, GraphicsUnit.Pixel))
            using (var big = new Font("Segoe UI Semibold", 24f * 96 / 72 * k, GraphicsUnit.Pixel))
            using (var b1 = new SolidBrush(Text1)) using (var b2 = new SolidBrush(Text2)) using (var bm = new SolidBrush(main))
            using (var cut = new StringFormat(StringFormatFlags.NoWrap) { Trimming = StringTrimming.EllipsisCharacter })
            using (var mid = new StringFormat { Alignment = StringAlignment.Center, LineAlignment = StringAlignment.Center })
            {
                float x = 16 * k, right = Width - 16 * k;
                if (logo != null) g.DrawImage(logo, x, 10 * k, 18 * k, 18 * k);
                g.DrawString("Profound", small, b2, x + 24 * k, 10.5f * k);
                if (overClose) using (var hover = new SolidBrush(Track)) g.FillRectangle(hover, CloseBox);
                using (var pen = new Pen(overClose ? Text1 : Text2, 1.3f * k))
                {
                    float cx = CloseBox.X + CloseBox.Width / 2f, cy = CloseBox.Y + CloseBox.Height / 2f, a = 4.5f * k;
                    g.DrawLine(pen, cx - a, cy - a, cx + a, cy + a); g.DrawLine(pen, cx - a, cy + a, cx + a, cy - a);
                }
                bool counting = state == "working";
                float textRight = counting ? right - 78 * k : right;
                g.DrawString(Get("title"), title, state == "failed" ? bm : b1, new RectangleF(x - 2 * k, 35 * k, textRight - x, 24 * k), cut);
                g.DrawString(Get("line"), line, b2, new RectangleF(x - 2 * k, 58 * k, textRight - x, 21 * k), cut);
                if (counting)
                {
                    var box = new RectangleF(right - 74 * k, 34 * k, 74 * k, 44 * k);
                    if (left > 0.05)
                    {
                        g.DrawString(Math.Ceiling(left).ToString("0", CultureInfo.InvariantCulture), big, bm, new RectangleF(box.X, 29 * k, box.Width, 36 * k), mid);
                        g.DrawString(left > 1 ? "seconds" : "second", small, b2, new RectangleF(box.X, 63 * k, box.Width, 18 * k), mid);
                    }
                    else g.DrawString("Almost\nthere", small, bm, box, mid);
                    // the bar never says "finished" before Open Dental has it
                    float w = right - x, part = (float)Math.Min(0.97, gone / all);
                    using (var t = new SolidBrush(Track)) g.FillRectangle(t, x, 91 * k, w, 4 * k);
                    g.FillRectangle(bm, x, 91 * k, w * part, 4 * k);
                }
                else if (state == "failed")
                {
                    using (var body = Letters("Segoe UI", 9.5f)) using (var under = new Font(body, FontStyle.Underline))
                    using (var why = new StringFormat { Trimming = StringTrimming.EllipsisWord })
                    using (var bl = new SolidBrush(overLink ? Text1 : Blue))
                    {
                        float bottom = linkBox.IsEmpty ? Height - 12 * k : linkBox.Top - 2 * k;
                        g.DrawString(Get("note"), body, b1, new RectangleF(x - 2 * k, 84 * k, right - x + 4 * k, bottom - 84 * k), why);
                        if (!linkBox.IsEmpty) g.DrawString(More, under, bl, linkBox.X, linkBox.Y);
                    }
                }
                else if (Get("note") != "") g.DrawString(Get("note"), small, b2, new RectangleF(x - 1 * k, 82 * k, right - x, 20 * k), cut);
                else g.FillRectangle(bm, x, 91 * k, right - x, 4 * k);
            }
        }
    }

    // From the service to the screens of the people signed in
    static class Everybody
    {
        [StructLayout(LayoutKind.Sequential)] struct WTS_SESSION_INFO { public int SessionId; public IntPtr Name; public int State; }
        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        struct STARTUPINFO
        {
            public int cb; public string lpReserved, lpDesktop, lpTitle;
            public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags;
            public short wShowWindow, cbReserved2; public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
        }
        [StructLayout(LayoutKind.Sequential)] struct PROCESS_INFORMATION { public IntPtr hProcess, hThread; public int dwProcessId, dwThreadId; }

        [DllImport("wtsapi32.dll", SetLastError = true)] static extern bool WTSEnumerateSessions(IntPtr server, int reserved, int version, out IntPtr list, out int count);
        [DllImport("wtsapi32.dll")] static extern void WTSFreeMemory(IntPtr p);
        [DllImport("wtsapi32.dll", SetLastError = true)] static extern bool WTSQueryUserToken(int session, out IntPtr token);
        [DllImport("userenv.dll", SetLastError = true)] static extern bool CreateEnvironmentBlock(out IntPtr env, IntPtr token, bool inherit);
        [DllImport("userenv.dll")] static extern bool DestroyEnvironmentBlock(IntPtr env);
        [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
        [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        static extern bool CreateProcessAsUser(IntPtr token, string app, StringBuilder cmd, IntPtr pa, IntPtr ta, bool inherit, uint flags,
                                               IntPtr env, string dir, ref STARTUPINFO si, out PROCESS_INFORMATION pi);

        // With the rights of the person it's shown to, never with the service's own. 0: shown to somebody (or nobody is signed in)
        public static int Show(string exe, string file)
        {
            IntPtr list; int count, wrong = 0;
            if (!WTSEnumerateSessions(IntPtr.Zero, 0, 1, out list, out count)) return 10;
            try
            {
                int size = Marshal.SizeOf(typeof(WTS_SESSION_INFO));
                for (int i = 0; i < count; i++)
                {
                    var s = (WTS_SESSION_INFO)Marshal.PtrToStructure(new IntPtr(list.ToInt64() + i * size), typeof(WTS_SESSION_INFO));
                    IntPtr token;
                    if (s.State != 0 /* active */ || s.SessionId == 0 || !WTSQueryUserToken(s.SessionId, out token)) continue;
                    IntPtr env = IntPtr.Zero;
                    try
                    {
                        if (!CreateEnvironmentBlock(out env, token, false)) env = IntPtr.Zero;
                        var si = new STARTUPINFO(); si.cb = Marshal.SizeOf(typeof(STARTUPINFO)); si.lpDesktop = @"winsta0\default";
                        PROCESS_INFORMATION pi;
                        if (CreateProcessAsUser(token, exe, new StringBuilder("\"" + exe + "\" show \"" + file + "\""), IntPtr.Zero, IntPtr.Zero, false,
                                                0x00000400 /* CREATE_UNICODE_ENVIRONMENT */, env, Path.GetDirectoryName(exe), ref si, out pi))
                        { CloseHandle(pi.hThread); CloseHandle(pi.hProcess); }
                        else wrong = 11;
                    }
                    finally { if (env != IntPtr.Zero) DestroyEnvironmentBlock(env); CloseHandle(token); }
                }
            }
            finally { WTSFreeMemory(list); }
            return wrong;
        }
    }
}
