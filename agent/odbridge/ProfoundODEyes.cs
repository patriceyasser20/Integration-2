// How Profound looks at Open Dental's windows.
//   Shoot(window, picture)   a picture of a window nobody sees. Windows offers two ways: the newer one needs the desktop's
//                            screen effects (DWM), which don't run in the hidden session of Windows' services: there it
//                            gives a black picture (first start-up test, Dec 22). The older one has the window paint
//                            itself. The first way that gives a picture is used, and remembered for the job.
//   ListLines.Find(...)      where the lines of Open Dental's own list control are (OpenDental/UI/ListBox.cs OnPaint:
//                            line i starts at 2 + i * height, height = the font's height + 1, whole pixels). Checked
//                            against the picture: text in every line, none on the borders between them, none after the
//                            last. Finding lines by the gaps between texts merged them when the screen isn't zoomed.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Runtime.InteropServices;

namespace Profound
{
    public static class ListLines
    {
        // ink[y]: pixel row y of the list has dark text. n = how many lines the list holds (some may be below the edge).
        // Returns the fully visible lines as { top, bottom }, or an empty list when the picture doesn't fit the rule.
        public static List<int[]> Find(bool[] ink, int n, int expected)
        {
            // one pixel either way for the font's rounding, never more: another height can fit a wrong number of lines
            foreach (int h in new[] { expected, expected + 1, expected - 1 })
            {
                int lines = Math.Min(n, (ink.Length - 3) / h);
                if (lines < 1) continue;
                bool fits = true;
                for (int i = 0; i < lines && fits; i++)
                {
                    int top = 2 + i * h;
                    if (ink[top]) fits = false;                                  // text on the border between two lines
                    bool text = false;
                    for (int y = top; y < top + h; y++) if (ink[y]) text = true;
                    if (!text) fits = false;
                }
                if (fits && lines == n)
                    for (int y = 2 + n * h; y < ink.Length - 2; y++) if (ink[y]) fits = false;
                if (!fits) continue;
                var found = new List<int[]>();
                for (int i = 0; i < lines; i++) found.Add(new[] { 2 + i * h, 2 + (i + 1) * h - 1 });
                return found;
            }
            return new List<int[]>();
        }

        // Open Dental's line height at a zoom of 1, 1.25, ... (Microsoft Sans Serif 8.25)
        public static int Expected(double scale) { return (int)Math.Ceiling(12.46 * scale) + 1; }
    }

    public static partial class HiddenDesktop
    {
        public static bool Plain;            // --plain: take pictures only the older way (as in the services' session)
        // As a service only the 4th way works: tried first there, instead of three black pictures at the start of every job
        // (the others still follow when it doesn't)
        static int shotWay = Place.Machine ? 3 : -1;

        [DllImport("user32.dll")] static extern IntPtr GetWindowDC(IntPtr h);
        [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr h, IntPtr dc);
        [DllImport("gdi32.dll")] static extern bool BitBlt(IntPtr to, int x, int y, int w, int h, IntPtr from, int fx, int fy, uint rop);

        static bool Blank(Bitmap bmp)
        {
            int low = 255, high = 0;
            for (int y = 2; y < bmp.Height; y += Math.Max(1, bmp.Height / 60))
                for (int x = 2; x < bmp.Width; x += Math.Max(1, bmp.Width / 80))
                {
                    Color c = bmp.GetPixel(x, y);
                    int l = (c.R * 299 + c.G * 587 + c.B * 114) / 1000;
                    if (l < low) low = l;
                    if (l > high) high = l;
                }
            return high - low < 30;
        }

        [DllImport("user32.dll", SetLastError = true)] static extern bool SwitchDesktop(IntPtr desk);
        [DllImport("user32.dll")] static extern bool RedrawWindow(IntPtr h, IntPtr rect, IntPtr region, uint flags);
        [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr h, int index);
        [DllImport("user32.dll")] static extern int SetWindowLong(IntPtr h, int index, int value);
        [DllImport("user32.dll")] static extern bool SetLayeredWindowAttributes(IntPtr h, uint key, byte alpha, uint flags);
        const int GWL_EXSTYLE = -20, WS_EX_LAYERED = 0x80000;

        // Every way to take the picture. "own" = from a thread of ours that sits on the hidden desktop itself.
        // "layer" = Open Dental's (never seen) window is marked as a layered one, so Windows keeps its picture in memory.
        // "front" = the hidden desktop is brought to the front of its session: ONLY in the services' session 0, which has
        // no screen anybody sees. On a person's session that would show them the hidden Open Dental.
        static readonly string[] Ways = { "effects", "paint", "copy", "own paint", "own copy", "layer paint", "layer copy", "own layer paint", "own layer copy",
                                          "front paint", "front copy", "own front paint", "own front copy", "own front screen" };

        static bool Allowed(string way)
        {
            if (way.IndexOf("front") >= 0) return Place.Machine && System.Diagnostics.Process.GetCurrentProcess().SessionId == 0;
            return !(Plain && way == "effects");
        }

        static bool fronted;
        static void ShootWay(string way, IntPtr win, Bitmap bmp)
        {
            if (way.IndexOf("layer") >= 0)
            {
                int ex = GetWindowLong(win, GWL_EXSTYLE);
                if ((ex & WS_EX_LAYERED) == 0)
                {
                    SetWindowLong(win, GWL_EXSTYLE, ex | WS_EX_LAYERED);
                    SetLayeredWindowAttributes(win, 0, 255, 2 /* LWA_ALPHA */);
                    RedrawWindow(win, IntPtr.Zero, IntPtr.Zero, 0x0001 | 0x0004 | 0x0080 | 0x0100 | 0x0400);      // all of it, now
                    System.Threading.Thread.Sleep(400);
                    Answers(win);
                }
            }
            if (way.IndexOf("front") >= 0 && !fronted)
            {
                fronted = SwitchDesktop(currentDesk);
                RedrawWindow(win, IntPtr.Zero, IntPtr.Zero, 0x0001 | 0x0004 | 0x0080 | 0x0100 | 0x0400);
                System.Threading.Thread.Sleep(700);
                Answers(win);
            }
            if (!way.StartsWith("own ")) { Take(way, win, bmp); return; }
            var t = new System.Threading.Thread(delegate () { if (SetThreadDesktop(currentDesk)) Take(way, win, bmp); });
            t.IsBackground = true;
            t.Start();
            t.Join(15000);
        }

        static void Take(string way, IntPtr win, Bitmap bmp)
        {
            using (Graphics g = Graphics.FromImage(bmp))
            {
                g.Clear(Color.Black);
                IntPtr hdc = g.GetHdc();
                try
                {
                    if (way == "effects") PrintWindow(win, hdc, PW_RENDERFULLCONTENT);
                    else if (way.EndsWith("paint")) PrintWindow(win, hdc, 0);
                    else
                    {
                        bool screen = way.EndsWith("screen");
                        RECT r; GetWindowRect(win, out r);
                        IntPtr of = screen ? IntPtr.Zero : win, from = GetWindowDC(of);
                        BitBlt(hdc, 0, 0, bmp.Width, bmp.Height, from, screen ? r.Left : 0, screen ? r.Top : 0, 0x00CC0020 /* SRCCOPY */);
                        ReleaseDC(of, from);
                    }
                }
                finally { g.ReleaseHdc(hdc); }
            }
        }

        static void Shoot(IntPtr win, Bitmap bmp)
        {
            var order = new List<int>();
            if (shotWay >= 0) order.Add(shotWay);
            for (int i = 0; i < Ways.Length; i++) if (!order.Contains(i)) order.Add(i);
            foreach (int i in order)
            {
                if (!Allowed(Ways[i])) continue;
                ShootWay(Ways[i], win, bmp);
                if (Blank(bmp)) continue;
                if (shotWay != i) { shotWay = i; if (i != 0) Say("     pictures: taken the \"" + Ways[i] + "\" way"); }
                return;
            }
        }

        // ui-eyes --attach: the main window by every way; each picture saved, and what it shows in numbers
        static bool eyesMode;
        public static int EyesLook(string folder, string args)
        {
            startArgs = args; markMode = true; eyesMode = true;
            reportName = "Profound Open Dental eyes";
            Say("Profound: every way to take a picture of the hidden Open Dental (looks only)");
            return Run(folder);
        }

        static int EyesOnDesktop(IntPtr main)
        {
            RECT r; GetWindowRect(main, out r);
            string dir = System.IO.Path.Combine(Place.Machine ? Place.Reports : System.IO.Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "results"), "eyes");
            System.IO.Directory.CreateDirectory(dir);
            Say("     window " + (r.Right - r.Left) + " x " + (r.Bottom - r.Top) + ", session " + System.Diagnostics.Process.GetCurrentProcess().SessionId);
            int good = 0;
            foreach (string way in Ways)
            {
                if (!Allowed(way)) { Say("     " + way + ": not here"); continue; }
                using (var bmp = new Bitmap(r.Right - r.Left, r.Bottom - r.Top))
                {
                    string err = "";
                    try { ShootWay(way, main, bmp); } catch (Exception e) { err = " (" + e.GetType().Name + ": " + e.Message + ")"; }
                    int black = 0, all = 0;
                    for (int y = 0; y < bmp.Height; y += 7) for (int x = 0; x < bmp.Width; x += 7) { all++; Color c = bmp.GetPixel(x, y); if (c.R + c.G + c.B == 0) black++; }
                    bool ok = !Blank(bmp);
                    if (ok) good++;
                    Say((ok ? "OK   " : "--   ") + way + ": " + (ok ? "a picture" : "nothing") + ", " + (100 * black / Math.Max(1, all)) + "% pure black" + err);
                    bmp.Save(System.IO.Path.Combine(dir, way + ".png"), System.Drawing.Imaging.ImageFormat.Png);
                }
            }
            int ex = GetWindowLong(main, GWL_EXSTYLE);
            if ((ex & WS_EX_LAYERED) != 0) SetWindowLong(main, GWL_EXSTYLE, ex & ~WS_EX_LAYERED);
            return good > 0 ? 0 : 1;
        }

        // For each pixel row of a part of a window: is there dark (= enabled) text? (left and right edges left out)
        static bool[] Ink(IntPtr top, RECT area, int rightMargin)
        {
            RECT wr; GetWindowRect(top, out wr);
            var ink = new bool[Math.Max(0, area.Bottom - area.Top)];
            using (var bmp = new Bitmap(wr.Right - wr.Left, wr.Bottom - wr.Top))
            {
                Shoot(top, bmp);
                for (int i = 2; i < ink.Length - 2; i++)
                {
                    int y = area.Top - wr.Top + i;
                    if (y < 0 || y >= bmp.Height) continue;
                    for (int x = Math.Max(0, area.Left - wr.Left + 3); x < Math.Min(bmp.Width, area.Right - wr.Left - rightMargin) && !ink[i]; x++)
                    {
                        Color c = bmp.GetPixel(x, y);
                        if ((c.R * 299 + c.G * 587 + c.B * 114) / 1000 < 110) ink[i] = true;
                    }
                }
            }
            return ink;
        }

        static bool HasInk(IntPtr top, RECT area, int rightMargin)
        {
            int rows = 0;
            foreach (bool b in Ink(top, area, rightMargin)) if (b) rows++;
            return rows >= 3;
        }

        // Open Dental's own zoom on this computer (File > Zoom): 0 or 100 = none
        static double ownZoom = 0;
        static double OwnZoom()
        {
            if (ownZoom == 0)
            {
                ownZoom = 1;
                try
                {
                    using (System.Data.IDbConnection con = OwnLogin.OpenDatabase())
                    {
                        object z = OwnLogin.Scalar(con, "SELECT Zoom FROM computerpref WHERE ComputerName='" + Environment.MachineName.Replace("'", "''") + "' LIMIT 1");
                        if (z != null && z != DBNull.Value && Convert.ToInt32(z) >= 50) ownZoom = Convert.ToInt32(z) / 100.0;
                    }
                }
                catch (Exception e) { Say("--   Couldn't read Open Dental's own zoom (" + e.GetType().Name + "); taking 100%"); }
            }
            return ownZoom;
        }

        // The fully visible lines of an Open Dental list holding n lines, on the screen
        static List<int[]> LinesOf(IntPtr top, IntPtr list, int n, int rightMargin)
        {
            RECT r; GetWindowRect(list, out r);
            List<int[]> lines = ListLines.Find(Ink(top, r, rightMargin), n, ListLines.Expected(Math.Max(1.0, GetDpiForWindow(list) / 96.0) * OwnZoom()));
            foreach (int[] l in lines) { l[0] += r.Top; l[1] += r.Top; }
            return lines;
        }
    }
}
