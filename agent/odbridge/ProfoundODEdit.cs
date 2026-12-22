// Edit Appointment: the provider, "New Patient" and the length, before Save.
//   Provider     Open Dental's own drop-down takes the mouse wheel (stops at the top) and the Down key: wheel up past the
//                top, then Down to the provider's place in Open Dental's order (visible providers by ItemOrder).
//   New Patient  a tick box of Open Dental's own drawing: looked at in the picture, clicked when it's different.
//   Length       the time bar at the left (ControlApptProvSlider): its slider is dragged, one row = one time increment,
//                then every row's provider time is switched on or off by a click. All read from the picture before and after.
// The provider goes first (the procedures are added with it), the length last (adding procedures changes it; dragging ticks
// Time Locked). The database read-back after Save has the last word on all of them.
using System;
using System.Collections.Generic;
using System.Data;
using System.Drawing;
using System.Globalization;
using System.Threading;
using System.Windows.Automation;

namespace Profound
{
    static partial class HiddenDesktop
    {
        static long wantProv;                 // 0 = as Open Dental picks it
        static bool? wantNew;                 // null = as Open Dental sets it
        static string wantPattern = "";       // one letter per 5 minutes, X = provider time, / = not; "" = as Open Dental sets it
        static List<string> wantItems = new List<string>();      // quick-add lines to click
        public static bool ShowEdit;          // --show: a picture of Edit Appointment before Save, in results (tests only)
        const uint WM_MOUSEWHEEL = 0x020A;

        // The length as whole rows of the time bar; a row is provider time when its first 5 minutes are.
        public static bool[] Rows(string pattern, int increment)
        {
            int per = Math.Max(1, increment / 5), n = (pattern.Length + per - 1) / per;
            var rows = new bool[n];
            for (int i = 0; i < n; i++) rows[i] = pattern[i * per] == 'X';
            return rows;
        }

        // The time bar in a picture: rows with provider time, or null when it doesn't look like one.
        // (left, top) = the bar's corner in the picture; s = Open Dental's scale.
        public static bool[] ReadBar(Bitmap bmp, int left, int top, int height, double s, out string why)
        {
            why = "";
            int row = (int)Math.Round(12 * s), margin = (int)Math.Round(4 * s), slider = row + margin;
            Func<int, int, int> lum = delegate (int x, int y)
            {
                if (left + x < 0 || top + y < 0 || left + x >= bmp.Width || top + y >= bmp.Height) return -1;
                Color c = bmp.GetPixel(left + x, top + y);
                return (c.R * 299 + c.G * 587 + c.B * 114) / 1000;
            };
            // The slider's dark left edge is the only thing drawn at the very left
            int from = -1, to = -1;
            for (int y = 0; y < height; y++)
            {
                int l = Math.Min(lum(0, y), lum(1, y));
                if (l < 0) break;
                if (l < 170) { if (from < 0) from = y; to = y; }
                else if (from >= 0 && y - to > 1) break;
            }
            if (from < 0) { why = "no slider"; return null; }
            int n = (int)Math.Round((from - 1.5) / row);
            if (n < 1 || Math.Abs(from - n * row) > 4 || Math.Abs((to - from) - slider) > 5) { why = "the slider isn't on a row (" + from + "-" + to + ", rows of " + row + ")"; return null; }
            var rows = new bool[n];
            for (int i = 0; i < n; i++)
            {
                int y = top + (int)((i + 0.5) * row), x = left + margin + row / 2;
                Color c = bmp.GetPixel(x, y);
                rows[i] = 255 - Math.Min(c.R, Math.Min(c.G, c.B)) > 6;        // white = not provider time
            }
            return rows;
        }

        static string Bar(bool[] rows) { var b = new System.Text.StringBuilder(); foreach (bool r in rows) b.Append(r ? 'X' : '/'); return b.ToString(); }

        static IntPtr PartWindow(IntPtr win, string id)
        {
            string err;
            return Uia.Timed(delegate () { var e = Uia.Find(AutomationElement.FromHandle(win), id); return e == null ? IntPtr.Zero : new IntPtr(e.Current.NativeWindowHandle); }, 10, out err);
        }

        static double EditScale(IntPtr h) { return Math.Max(96, (int)GetDpiForWindow(h)) / 96.0 * OwnZoom(); }

        static T Look<T>(IntPtr win, IntPtr part, Func<Bitmap, RECT, T> read)      // read a part in a fresh picture of its window
        {
            RECT wr, r; GetWindowRect(win, out wr); GetWindowRect(part, out r);
            using (var bmp = new Bitmap(wr.Right - wr.Left, wr.Bottom - wr.Top))
            {
                Shoot(win, bmp);
                r.Left -= wr.Left; r.Right -= wr.Left; r.Top -= wr.Top; r.Bottom -= wr.Top;
                return read(bmp, r);
            }
        }

        static bool[] BarNow(IntPtr win, IntPtr bar, double s)
        {
            string why = "";
            bool[] rows = Look(win, bar, delegate (Bitmap b, RECT r) { return ReadBar(b, r.Left, r.Top, r.Bottom - r.Top, s, out why); });
            if (rows == null) lastBar = why;
            return rows;
        }
        static string lastBar = "";

        // The time increment, visible providers in Open Dental's order
        static bool SetProvider(IntPtr win)
        {
            if (wantProv == 0) return true;
            var order = new List<long>(); var names = new List<string>();
            using (IDbConnection con = OwnLogin.OpenDatabase())
                foreach (object[] r in OwnLogin.Rows(con, "SELECT ProvNum, Abbr FROM provider WHERE IsHidden=0 ORDER BY ItemOrder"))
                { order.Add(Convert.ToInt64(r[0])); names.Add(Convert.ToString(r[1])); }
            int at = order.IndexOf(wantProv);
            if (at < 0) { Say("STOPPED: provider " + wantProv + " isn't one of Open Dental's visible providers"); return false; }
            IntPtr combo = PartWindow(win, "comboProv");
            if (combo == IntPtr.Zero) { Say("STOPPED: Edit Appointment's Provider list wasn't found"); return false; }
            RECT cr; GetWindowRect(combo, out cr);
            for (int i = 0; i <= order.Count; i++)
                PostMessage(combo, WM_MOUSEWHEEL, new IntPtr(120 << 16), new IntPtr(((cr.Top + 5) << 16) | ((cr.Left + 5) & 0xFFFF)));
            uint scan = MapVirtualKey(0x28, 0);
            for (int i = 0; i < at; i++)
            {
                PostMessage(combo, WM_KEYDOWN, new IntPtr(0x28), new IntPtr((int)(1 | (scan << 16) | (1 << 24))));
                PostMessage(combo, WM_KEYUP, new IntPtr(0x28), new IntPtr(unchecked((int)(0xC0000001u | (scan << 16) | (1 << 24)))));
            }
            Answers(win);
            Say("OK  E1. Provider: " + names[at] + " (" + (at + 1) + " of " + order.Count + " in the list)");
            return true;
        }

        static bool SetNewPatient(IntPtr win)
        {
            if (wantNew == null) return true;
            IntPtr box = PartWindow(win, "checkIsNewPatient");
            if (box == IntPtr.Zero) { Say("STOPPED: Edit Appointment's New Patient box wasn't found"); return false; }
            Func<bool?> now = delegate ()
            {
                return Look(win, box, delegate (Bitmap b, RECT r)
                {
                    int h = r.Bottom - r.Top, sq = (int)Math.Round(12 * EditScale(box));
                    return TickAt(b, r.Right - sq - 1, r.Top + (int)Math.Round(h / 2.0 - sq / 2.0), sq);
                });
            };
            bool? on = now();
            if (on == null) { Say("STOPPED: can't see whether New Patient is ticked"); return false; }
            if (on != wantNew)
            {
                RECT r; GetWindowRect(box, out r);
                IntPtr p = Pos(r.Right - r.Left - (int)Math.Round(7 * EditScale(box)), (r.Bottom - r.Top) / 2);
                PostMessage(box, WM_LBUTTONDOWN, new IntPtr(1), p);
                PostMessage(box, WM_LBUTTONUP, IntPtr.Zero, p);
                if (!Until(4, delegate () { return now() == wantNew; })) { Say("STOPPED: New Patient didn't change"); return false; }
            }
            Say("OK  E2. New Patient is " + (wantNew.Value ? "ticked" : "not ticked") + (on == wantNew ? " (it already was)" : ""));
            return true;
        }

        static bool SetLength(IntPtr win)
        {
            if (wantPattern == "") return true;
            bool[] want = Rows(wantPattern, markDay.MinutesPerIncrement);
            int inc = Math.Max(5, markDay.MinutesPerIncrement / 5 * 5);
            IntPtr bar = PartWindow(win, "contrApptProvSlider");
            if (bar == IntPtr.Zero) { Say("STOPPED: Edit Appointment's time bar wasn't found"); return false; }
            double s = EditScale(bar);
            RECT br; GetWindowRect(bar, out br);
            int row = (int)Math.Round(12 * s), margin = (int)Math.Round(4 * s), most = (br.Bottom - br.Top - row - 5) / row;
            if (want.Length > most) { Say("STOPPED: " + want.Length * inc + " minutes don't fit on Open Dental's time bar"); return false; }
            bool[] now = null;
            if (!Until(4, delegate () { now = BarNow(win, bar, s); return now != null; })) { Say("STOPPED: couldn't read the time bar (" + lastBar + ")"); return false; }
            string before = Bar(now);
            if (now.Length != want.Length)
            {
                int x = (br.Right - br.Left) / 2, y = now.Length * row + (row + margin) / 2;
                PostMessage(bar, WM_LBUTTONDOWN, new IntPtr(1), Pos(x, y));
                PostMessage(bar, WM_MOUSEMOVE, new IntPtr(1), Pos(x, y + (want.Length - now.Length) * row));
                PostMessage(bar, WM_LBUTTONUP, IntPtr.Zero, Pos(x, y + (want.Length - now.Length) * row));
                if (!Until(4, delegate () { now = BarNow(win, bar, s); return now != null && now.Length == want.Length; }))
                { Say("STOPPED: the length didn't change to " + want.Length * inc + " minutes" + (now == null ? " (" + lastBar + ")" : " (it shows " + now.Length * inc + ")")); return false; }
            }
            for (int i = 0; i < want.Length; i++)
            {
                if (now[i] == want[i]) continue;
                IntPtr p = Pos(margin + row / 2, (int)((i + 0.5) * row));
                PostMessage(bar, WM_LBUTTONDOWN, new IntPtr(1), p);
                PostMessage(bar, WM_LBUTTONUP, IntPtr.Zero, p);
                int at = i;
                if (!Until(3, delegate () { now = BarNow(win, bar, s); return now != null && now.Length == want.Length && now[at] == want[at]; }))
                { Say("STOPPED: row " + (i + 1) + " of the time bar didn't change (a provider with a white color?)"); return false; }
            }
            if (Bar(now) != Bar(want)) { Say("STOPPED: the time bar shows " + Bar(now) + ", not " + Bar(want)); return false; }
            Say("OK  E3. Length: " + want.Length * inc + " minutes, time bar " + before + " -> " + Bar(now) + " (one letter per " + inc + " minutes)");
            return true;
        }

        // The procedures and everything else asked for, before Save
        static bool FillAppointment(IntPtr win, bool procedures)
        {
            if (!SetProvider(win)) return false;
            if (procedures)
                foreach (string item in wantItems.Count > 0 ? wantItems : new List<string> { DefaultItem() })
                    if (!AddProcedure(win, item)) { Say("STOPPED: couldn't add a procedure, so not saving (Open Dental needs one)"); return false; }
            if (!SetNewPatient(win) || !SetLength(win)) return false;
            if (ShowEdit)
                Look(win, win, delegate (Bitmap b, RECT r)
                {
                    string dir = System.IO.Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "results");
                    System.IO.Directory.CreateDirectory(dir);
                    b.Save(System.IO.Path.Combine(dir, "edit appointment.png"), System.Drawing.Imaging.ImageFormat.Png);
                    return 0;
                });
            return true;
        }

        // ── Which quick-add lines ───────────────────────────────────────────────
        static List<string[]> QuickAdd(IDbConnection con)      // name, codes
        {
            var l = new List<string[]>();
            foreach (object[] r in OwnLogin.Rows(con, "SELECT ItemName, ItemValue FROM definition WHERE Category=3 AND IsHidden=0 ORDER BY ItemOrder"))
                l.Add(new[] { Convert.ToString(r[0]), Convert.ToString(r[1]) });
            return l;
        }

        // The clinic's own "Exam" line, else one with exam in its name, else the first (Patrice: "make it the default code for
        // example Exam, the clinic will change it later")
        public static string DefaultOf(List<string[]> lines)
        {
            foreach (string[] l in lines) if (string.Equals(l[0].Trim(), "Exam", StringComparison.OrdinalIgnoreCase)) return l[0];
            foreach (string[] l in lines) if (l[0].IndexOf("exam", StringComparison.OrdinalIgnoreCase) >= 0) return l[0];
            return lines.Count > 0 ? lines[0][0] : "";
        }
        static string DefaultItem() { using (IDbConnection con = OwnLogin.OpenDatabase()) return DefaultOf(QuickAdd(con)); }

        // Codes -> quick-add lines. A code alone on a line uses that line; the codes with no line of their own: the default, once.
        public static List<string> LinesFor(List<string> codes, List<string[]> lines, List<string> without)
        {
            var items = new List<string>();
            foreach (string code in codes)
            {
                string found = null;
                foreach (string[] l in lines) if (found == null && string.Equals(l[1].Trim(), code.Trim(), StringComparison.OrdinalIgnoreCase)) found = l[0];
                if (found == null) without.Add(code);
                else if (!items.Contains(found)) items.Add(found);
            }
            if (without.Count > 0 || items.Count == 0)
            {
                string d = DefaultOf(lines);
                if (d != "" && !items.Contains(d)) items.Add(d);
            }
            return items;
        }

        // What the job asks for besides patient, time and chair. Said and checked before Open Dental is touched.
        public static bool Wants(long prov, bool? isNew, string pattern, string codes)
        {
            wantProv = prov; wantNew = isNew; wantPattern = pattern;
            if (pattern != "") bookMinutes = pattern.Length * 5;
            if (codes == "") return true;
            using (IDbConnection con = OwnLogin.OpenDatabase())
            {
                var without = new List<string>();
                List<string[]> lines = QuickAdd(con);
                if (lines.Count == 0) { Say("STOPPED: this Open Dental has no quick-add procedures (Setup > Definitions > Appt Procs Quick Add)"); return false; }
                wantItems = LinesFor(new List<string>(codes.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries)), lines, without);
                Say("     procedures " + codes + ": quick-add " + string.Join(", ", wantItems.ToArray())
                    + (without.Count > 0 ? " (" + string.Join(", ", without.ToArray()) + " isn't on the clinic's quick-add list: \"" + DefaultOf(lines) + "\" instead)" : ""));
            }
            return true;
        }

        // After Save: what the database says about them. True when it's what was asked.
        static bool ExtrasRight(IDbConnection con, object apt)
        {
            List<object[]> r = OwnLogin.Rows(con, "SELECT ProvNum, IsNewPatient, Pattern FROM appointment WHERE AptNum=" + apt);
            string p = Convert.ToString(r[0][2]);
            int per = Math.Max(1, markDay.MinutesPerIncrement / 5);
            string want = "";
            if (wantPattern != "") foreach (bool x in Rows(wantPattern, markDay.MinutesPerIncrement)) want += new string(x ? 'X' : '/', per);
            bool prov = wantProv == 0 || Convert.ToInt64(r[0][0]) == wantProv, isNew = wantNew == null || Convert.ToBoolean(r[0][1]) == wantNew, len = want == "" || p == want;
            Say((prov && isNew && len ? "OK  17b. " : "FAILED 17b. Not what was asked: ") + "provider " + r[0][0] + (prov ? "" : " (wanted " + wantProv + ")") + ", New Patient "
                + (Convert.ToBoolean(r[0][1]) ? "yes" : "no") + (isNew ? "" : " (wanted the other)") + ", " + p.Length * 5 + " min " + p + (len ? "" : " (wanted " + want + ")"));
            return prov && isNew && len;
        }
    }
}
