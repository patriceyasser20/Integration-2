// ui-details: fill in a patient's MISSING birthdate, mobile phone and/or email through Open Dental's own Edit Patient
// Information (ui-birthdate = only the birthdate). Only empty fields are filled; nothing the clinic typed is ever replaced.
// Open Dental ticks "Same for entire family" by itself when the whole family's phones and email are the same, also when
// they are all empty: Save would then copy the new phone and email to every relative. So with relatives the tick is taken
// off first and seen to be off in the picture, and afterwards the relatives are read back too.
// Open Dental is started on the patient in the Family module (start-up options "PatNum=N" "Module=family",
// FormOpenDental dictionaryModuleTypes). A double-click on the first row of "Patient Information" (gridPat; its first
// rows are name rows with no Tag, ControlFamily.gridPat_CellDoubleClick) opens FormPatientEdit for that patient. The
// window's title and patient number are checked before anything is typed; the birthdate goes into the date picker's
// text box (odDatePickerBirthDate > textDate), then Save. Read back: what was filled, and nothing else changed.
// Only the made-up patients (last name Profoundtest) are touched.
using System;
using System.Collections.Generic;
using System.Data;
using System.Globalization;
using System.Threading;
using System.Windows.Automation;

namespace Profound
{
    static partial class HiddenDesktop
    {
        static bool birthMode;
        static long birthPat;
        static object[] birthBefore;        // LName, FName, PatStatus, WirelessPhone, Email, Birthdate, HmPhone, WkPhone
        const string DetailColumns = "LName, FName, PatStatus, WirelessPhone, Email, Birthdate, HmPhone, WkPhone";
        static string relativesBefore = "";
        static int relatives;

        class Detail
        {
            public string Name, Box, Want; public int Column; public DateTime Date;
            public bool Is(object v)                       // the database shows what was asked
            {
                if (Column == 5) return Convert.ToDateTime(v).Date == Date.Date;
                return Column == 3 ? Digits(Convert.ToString(v)) == Digits(Want) : Convert.ToString(v) == Want;
            }
            public bool Empty(object v) { return Column == 5 ? Convert.ToDateTime(v).Year < 1880 : Convert.ToString(v).Trim() == ""; }
            public string Shown(object v) { return Empty(v) ? "(empty)" : Column == 5 ? Convert.ToDateTime(v).ToString("yyyy-MM-dd", CultureInfo.InvariantCulture) : Convert.ToString(v); }
        }
        static List<Detail> fill = new List<Detail>();

        // Everybody else in the family (same guarantor): how many, and their contact details as one text to compare
        static string Relatives(IDbConnection con, long pat, out int count)
        {
            List<object[]> rows = OwnLogin.Rows(con, "SELECT p.PatNum, p.HmPhone, p.WkPhone, p.WirelessPhone, p.Email, p.Birthdate, p.LName, p.FName, p.PatStatus FROM patient p "
                + "JOIN patient me ON me.Guarantor=p.Guarantor WHERE me.PatNum=" + pat + " AND p.PatNum<>" + pat + " AND p.PatStatus<>4 ORDER BY p.PatNum");
            count = rows.Count;
            var b = new System.Text.StringBuilder();
            foreach (object[] r in rows) { foreach (object v in r) b.Append(Convert.ToString(v, CultureInfo.InvariantCulture)).Append('\u0001'); b.Append('\n'); }
            return b.ToString();
        }

        [System.Runtime.InteropServices.DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr hwnd);

        // A tick box of Open Dental's own drawing: 12 px square (scaled like its 17 px height) at its left, the tick in
        // gray 90. True = ticked, false = empty, null = can't tell.
        public static bool? TickIn(System.Drawing.Bitmap bmp, int left, int top, int height)
        {
            int sq = (int)Math.Round(12 * (height / 17.0));
            return TickAt(bmp, left, top + (int)Math.Round(height / 2.0 - sq / 2.0), sq);
        }

        // The square itself: its corner in the picture and its size
        public static bool? TickAt(System.Drawing.Bitmap bmp, int left, int y0, int sq)
        {
            int dark = 0, light = 0, edge = 0;
            for (int y = 2; y <= sq - 2; y++)
                for (int x = 2; x <= sq - 2; x++)
                {
                    if (left + x >= bmp.Width || y0 + y >= bmp.Height || left < 0 || y0 < 0) return null;
                    System.Drawing.Color c = bmp.GetPixel(left + x, y0 + y);
                    int l = (c.R * 299 + c.G * 587 + c.B * 114) / 1000;
                    if (l < 170) dark++; else if (l > 215) light++;
                }
            // the square's own dark top and bottom lines must be there (else this isn't the box)
            for (int x = 3; x <= sq - 3; x++)
                foreach (int yy in new[] { 0, sq })
                    for (int d = -1; d <= 1; d++)
                    {
                        if (y0 + yy + d < 0 || y0 + yy + d >= bmp.Height) continue;
                        System.Drawing.Color c = bmp.GetPixel(left + x, y0 + yy + d);
                        if ((c.R * 299 + c.G * 587 + c.B * 114) / 1000 < 140) { edge++; break; }
                    }
            if (edge < 2 * (sq - 5) * 8 / 10) return null;
            if (dark == 0 && light > 0) return false;
            return dark >= sq * 2 / 3 && light > dark ? true : (bool?)null;
        }

        static bool? Ticked(IntPtr top, IntPtr box)
        {
            RECT wr, r; GetWindowRect(top, out wr); GetWindowRect(box, out r);
            using (var bmp = new System.Drawing.Bitmap(wr.Right - wr.Left, wr.Bottom - wr.Top))
            {
                Shoot(top, bmp);
                return TickIn(bmp, r.Left - wr.Left, r.Top - wr.Top, r.Bottom - r.Top);
            }
        }

        // "Same for entire family" under Email and Phone: off, or stop
        static bool FamilyTickOff(IntPtr edit, AutomationElementRef box)
        {
            string err;
            IntPtr h = box == null || box.E == null ? IntPtr.Zero : Uia.Timed(delegate () { return new IntPtr(box.E.Current.NativeWindowHandle); }, 10, out err);
            if (h == IntPtr.Zero) { Say("STOPPED: \"Same for entire family\" wasn't found, and this patient has relatives (closed as Cancel)"); return false; }
            bool? on = Ticked(edit, h);
            if (on == null) { Say("STOPPED: can't see whether \"Same for entire family\" is ticked (closed as Cancel)"); return false; }
            Say("     \"Same for entire family\" (Email and Phone) is " + (on.Value ? "ticked" : "not ticked"));
            if (on.Value)
            {
                RECT r; GetWindowRect(h, out r);
                IntPtr p = Pos((r.Bottom - r.Top) * 6 / 17, (r.Bottom - r.Top) / 2);
                PostMessage(h, WM_LBUTTONDOWN, new IntPtr(1), p);
                PostMessage(h, WM_LBUTTONUP, IntPtr.Zero, p);
                Until(4, delegate () { return Ticked(edit, h) == false; });
                if (Ticked(edit, h) != false) { Say("STOPPED: couldn't take the tick off (closed as Cancel)"); return false; }
            }
            Say("OK   3b. \"Same for entire family\" is off: the " + relatives + " relative(s) are left alone");
            return true;
        }

        public static int BirthLook(string folder, string args, long pat, DateTime birth, string phone, string email)
        {
            startArgs = args;
            reportName = "Profound Open Dental birthdate";
            markMode = true;
            birthMode = true;
            birthPat = pat;
            var asked = new List<Detail>();
            if (birth.Year > 1880) asked.Add(new Detail { Name = "Birthdate", Box = "textDate", Column = 5, Date = birth, Want = birth.ToString(CultureInfo.CurrentCulture.DateTimeFormat.ShortDatePattern, CultureInfo.CurrentCulture) });
            if (phone != "") asked.Add(new Detail { Name = "Wireless Phone", Box = "textWirelessPhone", Column = 3, Want = phone });
            if (email != "") asked.Add(new Detail { Name = "E-mail", Box = "textEmail", Column = 4, Want = email });
            Say("Profound: fill in patient " + pat + "'s missing " + string.Join(", ", asked.ConvertAll(delegate (Detail d) { return d.Name; }).ToArray()) + " through Open Dental's own Edit Patient Information (only empty fields)");
            try
            {
                using (IDbConnection con = OwnLogin.OpenDatabase())
                {
                    List<object[]> r = OwnLogin.Rows(con, "SELECT " + DetailColumns + " FROM patient WHERE PatNum=" + pat);
                    if (r.Count == 0) { Say("STOPPED: there's no patient " + pat); Save(); return 1; }
                    if (!MayTouch(pat, Convert.ToString(r[0][0]))) { Save(); return 1; }
                    int st = Convert.ToInt32(r[0][2]);
                    if (st != 0 && st != 6) { Say("STOPPED: patient " + pat + " isn't an active patient (status " + st + ")"); Save(); return 1; }
                    birthBefore = r[0];
                    foreach (Detail d in asked)
                    {
                        if (!d.Empty(r[0][d.Column])) Say("     " + d.Name + " is already there: left as the clinic has it");
                        else if (d.Column == 3 && (Digits(Convert.ToString(r[0][6])) == Digits(d.Want) || Digits(Convert.ToString(r[0][7])) == Digits(d.Want)))
                            Say("     " + d.Name + ": the same number is already there as the home or work phone; left as it is");
                        else fill.Add(d);
                    }
                    if (fill.Count == 0) { Say("OK   NOTHING TO FILL: nothing was opened or changed"); Save(); return 0; }
                    relativesBefore = Relatives(con, pat, out relatives);
                    bookName = r[0][1] + " " + r[0][0];
                }
            }
            catch (Stop e) { Say("STOPPED: " + e.Message); Save(); return 1; }
            catch (Exception e) { Say("FAILED reading the database: " + e.GetType().Name + ": " + e.Message); Save(); return 1; }
            Say("OK   0. Checked: patient " + pat + " is " + bookName + ", active; empty: " + string.Join(", ", fill.ConvertAll(delegate (Detail d) { return d.Name; }).ToArray()) + "; relatives in the family: " + relatives);
            return Run(folder);
        }

        static int BirthOnDesktop(IntPtr main)
        {
            var start = new List<IntPtr>(TopWindows(currentDesk, (uint)currentPid));
            var known = new List<IntPtr>(start);
            IntPtr edit = IntPtr.Zero;
            bool saved = false;
            try
            {
                Say("");
                Say("== Family module: double-click the first row of Patient Information");
                string err;
                if (WindowText(main).IndexOf(" - " + birthPat + " - ") < 0)
                { Say("STOPPED: Open Dental's title doesn't show patient " + birthPat + " (\"" + WindowText(main) + "\")"); return 1; }
                var root = Uia.Timed(delegate () { return new AutomationElementRef(AutomationElement.FromHandle(main)); }, 10, out err);
                var grid = root == null ? null : Uia.Timed(delegate () { return new AutomationElementRef(Uia.Find(root.E, "gridPat")); }, 20, out err);
                if (grid == null || grid.E == null) { Say("STOPPED: the Family module's Patient Information wasn't found (is the Family module showing?) " + (err ?? "")); return 1; }
                IntPtr gh = Uia.Timed(delegate () { return new IntPtr(grid.E.Current.NativeWindowHandle); }, 10, out err);
                RECT gr; GetWindowRect(gh, out gr);
                double scale = Math.Max(1.0, GetDpiForWindow(gh) / 96.0);
                // GridOD: title 18, column headers 15 (both scaled); the first row starts below them
                int x = (gr.Right - gr.Left) * 2 / 5, y = (int)Math.Round(scale * (18 + 15 + 7));
                Say("OK   1. Patient Information found: " + (gr.Right - gr.Left) + " x " + (gr.Bottom - gr.Top) + ", scale " + scale.ToString("0.##", CultureInfo.InvariantCulture)
                    + "; double-clicking its first row at (" + x + ", " + y + ")");
                IntPtr p = Pos(x, y);
                PostMessage(gh, WM_MOUSEMOVE, IntPtr.Zero, p);
                PostMessage(gh, WM_LBUTTONDOWN, new IntPtr(1), p);
                PostMessage(gh, WM_LBUTTONUP, IntPtr.Zero, p);
                PostMessage(gh, WM_LBUTTONDBLCLK, new IntPtr(1), p);
                PostMessage(gh, WM_LBUTTONUP, IntPtr.Zero, p);
                edit = WaitNew(known, 15);
                if (edit == IntPtr.Zero) { Say("STOPPED: nothing opened after the double-click"); return 1; }
                if (!WindowText(edit).StartsWith("Edit Patient Information")) { Say("STOPPED: \"" + WindowText(edit) + "\" opened, not Edit Patient Information (closed as Cancel)"); return 1; }
                Say("OK   2. \"Edit Patient Information\" opened");

                var er = Uia.Timed(delegate () { return new AutomationElementRef(AutomationElement.FromHandle(edit)); }, 10, out err);
                Func<AutomationElementRef, string, AutomationElementRef> part = delegate (AutomationElementRef within, string id)
                { string e; return within == null || within.E == null ? null : Uia.Timed(delegate () { return new AutomationElementRef(Uia.Find(within.E, id)); }, 10, out e); };
                Func<AutomationElementRef, string> text = delegate (AutomationElementRef b)
                { string e; return b == null || b.E == null ? null : Uia.Timed(delegate () { return Uia.GetText(b.E); }, 10, out e); };
                string num = text(part(er, "textPatNum")), last = text(part(er, "textLName")), first = text(part(er, "textFName"));
                if (num != birthPat.ToString() || last != Convert.ToString(birthBefore[0]) || first != Convert.ToString(birthBefore[1]))
                { Say("STOPPED: it shows patient \"" + num + "\" \"" + first + " " + last + "\", not " + birthPat + " " + bookName + " (closed as Cancel)"); return 1; }
                Say("OK   3. It shows patient " + num + ", " + first + " " + last);
                bool contact = fill.Exists(delegate (Detail d) { return d.Column != 5; });
                if (contact && relatives > 0 && !FamilyTickOff(edit, part(er, "checkEmailPhoneSame"))) return 1;
                foreach (Detail d in fill.ToArray())
                {
                    var box = part(d.Column == 5 ? part(er, "odDatePickerBirthDate") : er, d.Box);
                    if (box == null || box.E == null) { Say("STOPPED: the " + d.Name + " box wasn't found" + (d.Column == 5 ? " (Open Dental may hide birthdates from this user)" : "")); return 1; }
                    string now = text(box);
                    if (now == null) { Say("STOPPED: couldn't read the " + d.Name + " box (closed as Cancel)"); return 1; }
                    if (now.Trim() != "") { Say("     " + d.Name + " was filled in by someone meanwhile: left as it is"); fill.Remove(d); continue; }
                    string want = d.Want;
                    Uia.Timed(delegate () { return Uia.SetText(box.E, want); }, 10, out err);
                    now = text(box) ?? "";
                    if (d.Column == 3 ? Digits(now) != Digits(want) : now != want) { Say("STOPPED: couldn't put " + want + " in " + d.Name + " (it shows \"" + now + "\")"); return 1; }
                    Say("OK   4. " + d.Name + " = " + now);
                }
                if (fill.Count == 0) { Say("OK   NOTHING TO FILL any more (closed as Cancel)"); birthOk = true; return 0; }
                var save = part(er, "butSave");
                if (save == null || save.E == null) { Say("STOPPED: no Save button"); return 1; }
                bool inv = Uia.Timed(delegate () { return Uia.Invoke(save.E); }, 10, out err);
                if (!inv) PostMessage(Uia.Timed(delegate () { return new IntPtr(save.E.Current.NativeWindowHandle); }, 10, out err), BM_CLICK, IntPtr.Zero, IntPtr.Zero);
                saved = true;
                Say("OK   5. Pressed Save");
                known.Add(edit);
                var watch = System.Diagnostics.Stopwatch.StartNew();
                while (watch.Elapsed.TotalSeconds < 15 && TopWindows(currentDesk, (uint)currentPid).Contains(edit))
                {
                    IntPtr q = IntPtr.Zero;
                    foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid)) if (!known.Contains(h)) q = h;
                    if (q != IntPtr.Zero)
                    {
                        Thread.Sleep(800);
                        known.Add(q);
                        if (ClassOf(q) == "#32770" && Answer(q, "Texting settings have changed", "No")) continue;
                        if (ClassOf(q) != "#32770") Say("STOPPED: \"" + WindowText(q) + "\" opened after Save");
                        return 1;
                    }
                    Thread.Sleep(300);
                }
                if (TopWindows(currentDesk, (uint)currentPid).Contains(edit)) { Say("STOPPED: Edit Patient Information is still open after Save"); return 1; }
                Say("OK   Edit Patient Information closed after Save");
            }
            finally
            {
                CloseOurs(start, main);       // anything left open = Cancel (Open Dental keeps nothing from a cancelled edit)
                Thread.Sleep(500);
                if (saved) Until(8, delegate () { using (IDbConnection c2 = OwnLogin.OpenDatabase()) return fill[0].Is(OwnLogin.Rows(c2, "SELECT " + DetailColumns + " FROM patient WHERE PatNum=" + birthPat)[0][fill[0].Column]); });
                using (IDbConnection con = OwnLogin.OpenDatabase())
                {
                    List<object[]> r = OwnLogin.Rows(con, "SELECT " + DetailColumns + " FROM patient WHERE PatNum=" + birthPat);
                    int count;
                    bool same = true, right = true, family = Relatives(con, birthPat, out count) == relativesBefore;
                    var said = new List<string>();
                    for (int i = 0; i < birthBefore.Length; i++)
                    {
                        Detail d = saved ? fill.Find(delegate (Detail f) { return f.Column == i; }) : null;
                        if (d == null) { if (Convert.ToString(r[0][i]) != Convert.ToString(birthBefore[i])) same = false; }
                        else { said.Add(d.Name + " " + d.Shown(r[0][i])); if (!d.Is(r[0][i])) right = false; }
                    }
                    string rest = (same ? "; everything else unchanged" : "; SOMETHING ELSE CHANGED (name, status, a phone, email or birthdate)")
                        + (relatives == 0 && family ? "" : family ? "; the " + relatives + " relative(s) unchanged" : "; A RELATIVE'S DETAILS CHANGED");
                    if (saved)
                    {
                        birthOk = right && same && family;
                        Say((birthOk ? "OK   6. FILLED IN and read back: " : "FAILED 6. ") + "patient " + birthPat + ": " + string.Join(", ", said.ToArray()) + rest);
                    }
                    else
                    {
                        Say((same && family ? "OK   " : "FAILED ") + "Nothing was saved" + rest);
                        birthOk = birthOk && same && family;
                    }
                }
            }
            return birthOk ? 0 : 1;
        }
        static bool birthOk;
    }
}
