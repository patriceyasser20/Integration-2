// ui-procedures: change an appointment's procedures through Open Dental's own Edit Appointment, like the server does
// when the procedures chosen in GHL change (handlers.py: add the new ones first, so the appointment never has none,
// then delete the treatment-planned ones no longer chosen; DELETE /procedurelogs).
//   double-click the appointment on the schedule -> Edit Appointment (title checked)
//   add: a click on the quick-add line (as ui-book does; Open Dental inserts the procedure at once)
//   remove: in "Procedures on this Appointment" each row is double-clicked in turn until "Procedure Info" opens for the
//   procedure code to remove (its code box is read; any other row's window is closed as Cancel, which changes nothing:
//   the row's click and double-click each flip its attachment, so they cancel out) -> Delete -> "Delete Procedure?" OK
//   -> Save. Read back: the new procedure on the appointment, the removed one gone (ProcStatus 6), the rest unchanged.
// Any number to add (quick-add lines) and to remove; the tests only touch test lewis's or "Profoundtest" patients' appointments.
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
        static bool procsMode;
        static List<string> procsAdd = new List<string>();                    // quick-add lines to click
        static List<KeyValuePair<long, string>> procsRemove = new List<KeyValuePair<long, string>>();     // procedure number, code
        static List<long> procsBefore = new List<long>();

        // The tests: one quick-add line to add, one code to remove
        public static int ProcsLook(string folder, string args, long apt, string add, string remove)
        {
            return ProcsStart(folder, args, apt, delegate (IDbConnection con, List<object[]> on)
            {
                object codes = OwnLogin.Scalar(con, "SELECT ItemValue FROM definition WHERE Category=3 AND IsHidden=0 AND ItemName=" + Quote(add));
                if (codes == null) return "Open Dental's quick-add list has no \"" + add + "\"";
                if (("," + Convert.ToString(codes) + ",").IndexOf("," + remove + ",", StringComparison.OrdinalIgnoreCase) >= 0) return "\"" + add + "\" adds " + remove + " itself";
                procsAdd.Add(add);
                return ToRemove(on, new List<string> { remove }, true);
            });
        }

        // A job: the whole list of codes the appointment should have
        static int ProcsWanted(string folder, string args, long apt, string codes)
        {
            return ProcsStart(folder, args, apt, delegate (IDbConnection con, List<object[]> on)
            {
                var have = new List<string>();
                foreach (object[] r in on) have.Add(Convert.ToString(r[1]));
                List<string> remove;
                List<string[]> lines = QuickAdd(con);
                procsAdd = ProcsPlan(new List<string>(codes.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries)), have, lines, out remove);
                if (procsAdd == null) return "this Open Dental has no quick-add procedures";
                return ToRemove(on, remove, false);
            });
        }

        // What to add (quick-add lines) and what to take off (codes), so the appointment gets the wanted codes. A wanted code
        // without a quick-add line of its own is there as the default ("Exam"), so the default's code then stays.
        public static List<string> ProcsPlan(List<string> wanted, List<string> have, List<string[]> lines, out List<string> remove)
        {
            Func<List<string>, string, bool> has = delegate (List<string> l, string c) { return l.Exists(delegate (string x) { return string.Equals(x.Trim(), c.Trim(), StringComparison.OrdinalIgnoreCase); }); };
            var missing = new List<string>();
            foreach (string c in wanted) if (!has(have, c)) missing.Add(c);
            var without = new List<string>();
            var add = missing.Count == 0 ? new List<string>() : LinesFor(missing, lines, without);
            remove = new List<string>();
            var stays = new List<string>(wanted);
            if (without.Count > 0)
            {
                string d = DefaultOf(lines);
                foreach (string[] l in lines) if (l[0] == d)
                {
                    bool all = true;
                    foreach (string c in l[1].Split(',')) { stays.Add(c); if (!has(have, c)) all = false; }
                    if (all) add.Remove(d);                    // it's on the appointment already
                    break;
                }
            }
            if (missing.Count > 0 && lines.Count == 0) return null;
            foreach (string c in have) if (!has(stays, c) && !has(remove, c)) remove.Add(c);
            return add;
        }

        // The procedure behind each code to take off: only treatment-planned ones, as the server does
        static string ToRemove(List<object[]> on, List<string> codes, bool must)
        {
            foreach (string c in codes)
            {
                var found = new List<long>(); int all = 0;
                foreach (object[] r in on)
                    if (string.Equals(Convert.ToString(r[1]), c, StringComparison.OrdinalIgnoreCase)) { all++; if (Convert.ToInt32(r[2]) == 1) found.Add(Convert.ToInt64(r[0])); }
                if (found.Count == 0 && !must) { Say("     " + c + " isn't treatment-planned: it stays"); continue; }
                if (found.Count != 1) return "the appointment has " + found.Count + " treatment-planned " + c + " (needs exactly one)";
                procsRemove.Add(new KeyValuePair<long, string>(found[0], c));
            }
            return null;
        }

        static int ProcsStart(string folder, string args, long apt, Func<IDbConnection, List<object[]>, string> plan)
        {
            startArgs = args;
            reportName = "Profound Open Dental procedures";
            markMode = true;
            procsMode = true;
            moveApt = apt;
            Say("Profound: appointment " + apt + "'s procedures through Open Dental's own Edit Appointment");
            try
            {
                using (IDbConnection con = OwnLogin.OpenDatabase())
                {
                    List<object[]> a = OwnLogin.Rows(con, "SELECT PatNum, AptDateTime, Op, AptStatus, CHAR_LENGTH(Pattern) FROM appointment WHERE AptNum=" + apt);
                    if (a.Count == 0) { Say("STOPPED: there's no appointment " + apt); Save(); return 1; }
                    if (!About(con, Convert.ToInt64(a[0][0]))) { Save(); return 1; }
                    if (Convert.ToInt32(a[0][3]) != 1) { Say("STOPPED: appointment " + apt + " isn't scheduled (status " + a[0][3] + ")"); Save(); return 1; }
                    moveFrom = Convert.ToDateTime(a[0][1]);
                    moveFromChair = Convert.ToInt64(a[0][2]);
                    moveMinutes = Math.Max(5, Convert.ToInt32(a[0][4]) * 5);
                    int days = (moveFrom.Date - DateTime.Today).Days;
                    if (days < 0 || days > MaxDays) { Say("STOPPED: appointment " + apt + " isn't between today and " + MaxDays + " days ahead"); Save(); return 1; }
                    List<object[]> on = OwnLogin.Rows(con, "SELECT p.ProcNum, c.ProcCode, p.ProcStatus FROM procedurelog p JOIN procedurecode c ON c.CodeNum=p.CodeNum WHERE p.AptNum=" + apt + " AND p.ProcStatus<>6");
                    foreach (object[] r in on) procsBefore.Add(Convert.ToInt64(r[0]));
                    string no = plan(con, on);
                    if (no != null) { Say("STOPPED: " + no); Save(); return 1; }
                    if (procsAdd.Count == 0 && procsRemove.Count >= on.Count && on.Count > 0) { Say("STOPPED: that would leave the appointment without a procedure"); Save(); return 1; }
                }
                markDay = Day.Read(moveFrom.Date);
            }
            catch (Stop e) { Say("STOPPED: " + e.Message); Save(); return 1; }
            catch (Exception e) { Say("FAILED reading the database: " + e.GetType().Name + ": " + e.Message); Save(); return 1; }
            var rem = procsRemove.ConvertAll(delegate (KeyValuePair<long, string> k) { return k.Value + " (procedure " + k.Key + ")"; });
            Say("OK   0. Checked: appointment " + apt + " is " + bookName + "'s, " + moveFrom.ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture) + " in " + ChairName(moveFromChair)
                + ", scheduled; " + procsBefore.Count + " procedure(s) on it; to add: " + (procsAdd.Count == 0 ? "none" : string.Join(", ", procsAdd.ToArray())) + "; to remove: " + (rem.Count == 0 ? "none" : string.Join(", ", rem.ToArray())));
            if (procsAdd.Count == 0 && procsRemove.Count == 0) { Say("OK   NOTHING TO CHANGE"); Save(); return 0; }
            return Run(folder);
        }

        // Is this row marked (= attached to this appointment)? Open Dental fills a marked row with a pale color, others are white.
        // `y0`, `y1` = the row's text, screen; the background between the letters decides.
        public static bool RowMarked(Bitmap bmp, int left, int right, int y0, int y1)
        {
            int white = 0, tinted = 0;
            for (int y = Math.Max(0, y0); y <= Math.Min(bmp.Height - 1, y1); y++)
                for (int x = Math.Max(0, left); x < Math.Min(bmp.Width, right); x += 2)
                {
                    Color c = bmp.GetPixel(x, y);
                    int low = Math.Min(c.R, Math.Min(c.G, c.B));
                    if (low >= 250) white++; else if (low >= 150) tinted++;
                }
            return tinted > white * 2;
        }

        // Open Dental writes dates in its titles in the computer's short-date format (12/22/2026, 01/04/2027, ...)
        static bool HasDate(string title, DateTime d)
        {
            foreach (string f in new[] { "M/d/yyyy", "MM/dd/yyyy" })
                if (title.IndexOf(d.ToString(f, CultureInfo.InvariantCulture)) >= 0) return true;
            return title.IndexOf(d.ToString(CultureInfo.CurrentCulture.DateTimeFormat.ShortDatePattern, CultureInfo.CurrentCulture)) >= 0;
        }

        static bool HasTime(string title, DateTime t)
        {
            foreach (string f in new[] { "h:mm:ss tt", "hh:mm:ss tt" })
                if (title.IndexOf(t.ToString(f, CultureInfo.InvariantCulture)) >= 0) return true;
            return title.IndexOf(t.ToString(CultureInfo.CurrentCulture.DateTimeFormat.LongTimePattern, CultureInfo.CurrentCulture)) >= 0;
        }

        static string Quote(string s) { return "'" + s.Replace("\\", "\\\\").Replace("'", "''") + "'"; }

        // Lines of dark text inside part of a window's picture (screen rectangle), top to bottom
        static List<int[]> TextBands(IntPtr win, int left, int top, int width, int height)
        {
            RECT wr; GetWindowRect(win, out wr);
            var bands = new List<int[]>();
            int join = GetDpiForWindow(win) >= 115 ? 4 : 1;      // not zoomed, rows are only a few pixels apart
            using (var bmp = new Bitmap(wr.Right - wr.Left, wr.Bottom - wr.Top))
            {
                Shoot(win, bmp);
                int x0 = left - wr.Left + 3, x1 = left - wr.Left + width - 22, y0 = top - wr.Top + 2, y1 = top - wr.Top + height - 2;
                int start = -1;
                for (int y = y0; y <= y1; y++)
                {
                    bool ink = false;
                    for (int x = x0; x < x1 && !ink; x++)
                    {
                        if (x < 0 || y < 0 || x >= bmp.Width || y >= bmp.Height) continue;
                        Color c = bmp.GetPixel(x, y);
                        if ((c.R * 299 + c.G * 587 + c.B * 114) / 1000 < 110) ink = true;
                    }
                    if (ink && start < 0) start = y;
                    if (!ink && start >= 0)
                    {
                        if (bands.Count > 0 && start - bands[bands.Count - 1][1] <= join) bands[bands.Count - 1][1] = y - 1;
                        else bands.Add(new[] { start, y - 1 });
                        start = -1;
                    }
                }
            }
            for (int i = 0; i < bands.Count; i++) { bands[i][0] += wr.Top; bands[i][1] += wr.Top; }   // back to screen
            return bands;
        }

        static int ProcsOnDesktop(IntPtr main)
        {
            var start = new List<IntPtr>(TopWindows(currentDesk, (uint)currentPid));
            var known = new List<IntPtr>(start);
            bool saved = false, deleted = false, added = false;
            long procMax0;
            using (IDbConnection con = OwnLogin.OpenDatabase())
                procMax0 = Convert.ToInt64(OwnLogin.Scalar(con, "SELECT COALESCE(MAX(ProcNum),0) FROM procedurelog"));
            try
            {
                Say("");
                Say("== Open appointment " + moveApt + " (double-click), change its procedures, Save");
                if (!GoToDay(main, moveFrom.Date)) return 1;
                IntPtr sched; View view;
                Grid g = Show(main, markDay, moveFrom, moveFromChair, moveMinutes, out sched, out view);
                if (g == null) return 1;
                int[] pt = PointFor(g, view, moveFrom, moveFromChair, moveMinutes);
                if (pt == null) return 1;
                string err;
                Func<string, IntPtr> open = delegate (string step)
                {
                    IntPtr at = Pos(pt[0], pt[1]);
                    PostMessage(sched, WM_MOUSEMOVE, IntPtr.Zero, at);
                    PostMessage(sched, WM_LBUTTONDOWN, new IntPtr(1), at);
                    PostMessage(sched, WM_LBUTTONUP, IntPtr.Zero, at);
                    PostMessage(sched, WM_LBUTTONDBLCLK, new IntPtr(1), at);
                    PostMessage(sched, WM_LBUTTONUP, IntPtr.Zero, at);
                    Say("OK   " + step + ". Double-clicked the appointment at (" + pt[0] + ", " + pt[1] + ")");
                    IntPtr w = WaitNew(known, 15);
                    if (w == IntPtr.Zero) { Say("STOPPED: nothing opened"); return IntPtr.Zero; }
                    string title = WindowText(w);
                    string d1 = moveFrom.ToString("M/d/yyyy", CultureInfo.InvariantCulture);
                    if (!IsEditFor(title) || !HasDate(title, moveFrom))
                    { Say("STOPPED: \"" + title + "\" opened, not Edit Appointment for " + bookName + " on " + d1); return IntPtr.Zero; }
                    Say("OK   " + step + "b. \"" + title + "\" opened");
                    return w;
                };
                Func<IntPtr, string, bool> saveEdit = delegate (IntPtr w, string step)
                {
                    IntPtr sv = IntPtr.Zero;
                    foreach (IntPtr h in Children(w, false))
                        if (ClassOf(h).IndexOf("BUTTON", StringComparison.OrdinalIgnoreCase) >= 0 && ScreenText(h).Replace("&", "") == "Save") sv = h;
                    if (sv == IntPtr.Zero) { Say("STOPPED: no Save button in Edit Appointment"); return false; }
                    string e2;
                    bool inv2 = Uia.Timed(delegate () { return Uia.Invoke(AutomationElement.FromHandle(sv)); }, 10, out e2);
                    if (!inv2) PostMessage(sv, BM_CLICK, IntPtr.Zero, IntPtr.Zero);
                    Say("OK   " + step + ". Pressed Save");
                    if (!Gone(w, 12))
                    {
                        foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid))
                            if (!known.Contains(h) && ClassOf(h) == "#32770") { known.Add(h); Answer(h, "\u0001never\u0001", "Cancel"); }
                        Say("STOPPED: Edit Appointment is still open after Save");
                        return false;
                    }
                    Say("OK   Edit Appointment closed after Save");
                    IntPtr extra = AnythingMore(main, known, 8);
                    if (extra != IntPtr.Zero) { known.Add(extra); Say("STOPPED: \"" + WindowText(extra) + "\" opened after Save"); return false; }
                    return true;
                };

                // 1. add, then Save: Open Dental attaches it to the appointment in the database only on Save, and it
                // refuses to delete "the last procedure from an appointment"
                IntPtr edit = IntPtr.Zero;
                if (procsAdd.Count > 0)
                {
                    edit = open("1");
                    if (edit == IntPtr.Zero) return 1;
                    foreach (string item in procsAdd)
                        if (!AddProcedure(edit, item)) { Say("STOPPED: couldn't add \"" + item + "\" (closed as Cancel)"); return 1; }
                    if (!saveEdit(edit, "2")) return 1;
                    Func<long> onIt = delegate () { using (IDbConnection c2 = OwnLogin.OpenDatabase()) return Convert.ToInt64(OwnLogin.Scalar(c2, "SELECT COUNT(*) FROM procedurelog WHERE AptNum=" + moveApt + " AND ProcNum>" + procMax0)); };
                    Until(8, delegate () { return onIt() >= procsAdd.Count; });
                    if (onIt() < procsAdd.Count) { Say("STOPPED: after Save, not everything added is on the appointment"); return 1; }
                    added = true;
                    Say("OK   2c. Added and on the appointment (database): " + string.Join(", ", procsAdd.ToArray()));
                }
                if (procsRemove.Count == 0) saved = true;        // read back below
                else
                {

                // 2. open it again and delete the ones no longer chosen
                edit = open("3");
                if (edit == IntPtr.Zero) return 1;
                foreach (KeyValuePair<long, string> gone in procsRemove)
                {
                string removeCode = gone.Value;
                int[] gi = Uia.Timed(delegate ()
                {
                    var e = Uia.Find(AutomationElement.FromHandle(edit), "gridProc");
                    if (e == null) return null;
                    var r = e.Current.BoundingRectangle;
                    return new[] { e.Current.NativeWindowHandle, (int)r.X, (int)r.Y, (int)r.Width, (int)r.Height };
                }, 10, out err);
                if (gi == null || gi[0] == 0) { Say("STOPPED: \"Procedures on this Appointment\" wasn't found"); return 1; }
                IntPtr grid = new IntPtr(gi[0]);
                double scale = Math.Max(1.0, GetDpiForWindow(grid) / 96.0);
                int rowsTop = gi[2] + (int)Math.Round(scale * (18 + 15));       // below GridOD's title and column headers
                var rows = new List<int[]>();
                foreach (int[] b in TextBands(edit, gi[1], gi[2], gi[3], gi[4])) if ((b[0] + b[1]) / 2 > rowsTop) rows.Add(b);
                // Rows of the patient's other appointments are listed too, not marked: only this appointment's are tried
                Look(edit, edit, delegate (Bitmap pic, RECT er)
                {
                    RECT wr; GetWindowRect(edit, out wr);
                    rows.RemoveAll(delegate (int[] b) { return !RowMarked(pic, gi[1] - wr.Left + gi[3] / 4, gi[1] - wr.Left + gi[3] * 9 / 10, b[0] - wr.Top, b[1] - wr.Top); });
                    return 0;
                });
                Say("OK   3. \"Procedures on this Appointment\": " + rows.Count + " row(s) of this appointment");
                IntPtr info = IntPtr.Zero;
                for (int i = 0; i < rows.Count && info == IntPtr.Zero; i++)
                {
                    var o = new POINT(); ClientToScreen(grid, ref o);
                    IntPtr p = Pos(gi[3] / 3, (rows[i][0] + rows[i][1]) / 2 - o.Y);
                    PostMessage(grid, WM_MOUSEMOVE, IntPtr.Zero, p);
                    PostMessage(grid, WM_LBUTTONDOWN, new IntPtr(1), p);
                    PostMessage(grid, WM_LBUTTONUP, IntPtr.Zero, p);
                    PostMessage(grid, WM_LBUTTONDBLCLK, new IntPtr(1), p);
                    PostMessage(grid, WM_LBUTTONUP, IntPtr.Zero, p);
                    IntPtr w = WaitNew(known, 10);
                    if (w == IntPtr.Zero) { Say("--   row " + (i + 1) + ": nothing opened"); continue; }
                    string code = null;
                    if (WindowText(w).StartsWith("Procedure Info"))
                        code = Uia.Timed(delegate () { var c = Uia.Find(AutomationElement.FromHandle(w), "textProc"); return c == null ? null : Uia.GetText(c); }, 10, out err);
                    if (code != null && string.Equals(code.Trim(), removeCode, StringComparison.OrdinalIgnoreCase)) { info = w; Say("OK   4. Row " + (i + 1) + " opened \"Procedure Info\" for " + code.Trim()); break; }
                    Say("     row " + (i + 1) + ": \"" + WindowText(w) + "\"" + (code == null ? "" : " for " + code.Trim()) + ", not " + removeCode + "; closed as Cancel");
                    PostMessage(w, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
                    if (!Gone(w, 8)) { Say("STOPPED: it didn't close"); return 1; }
                    Thread.Sleep(400);
                }
                if (info == IntPtr.Zero) { Say("STOPPED: no row opened " + removeCode + " (Edit Appointment closed as Cancel)"); return 1; }
                IntPtr del = ButtonCalled(info, "Delete");
                if (del == IntPtr.Zero) { Say("STOPPED: \"Procedure Info\" has no Delete button"); return 1; }
                PostMessage(del, BM_CLICK, IntPtr.Zero, IntPtr.Zero);
                IntPtr ask = WaitNew(known, 8);
                if (ask == IntPtr.Zero || ClassOf(ask) != "#32770") { Say("STOPPED: Open Dental didn't ask \"Delete Procedure?\""); return 1; }
                if (!Answer(ask, "Delete Procedure?", "OK")) return 1;
                if (!Gone(info, 10))
                {
                    foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid))
                        if (!known.Contains(h) && ClassOf(h) == "#32770") { known.Add(h); Answer(h, "\u0001never\u0001", "OK"); }
                    Say("STOPPED: Open Dental didn't delete it (its message is above)");
                    return 1;
                }
                deleted = true;
                Say("OK   5. Deleted " + removeCode + " (Open Dental's Delete, answered OK)");
                Settle(edit);
                }

                if (!saveEdit(edit, "6")) return 1;
                saved = true;
                }
            }
            finally
            {
                CloseOurs(start, main);
                Thread.Sleep(500);
                procsOk = ProcsReadBack(procMax0, added, deleted, saved);
            }
            return procsOk ? 0 : 1;
        }
        static bool procsOk;

        static bool ProcsReadBack(long procMax0, bool added, bool deleted, bool saved)
        {
            bool ok = true;
            using (IDbConnection con = OwnLogin.OpenDatabase())
            {
                var now = new List<string>();
                var nums = new List<long>();
                foreach (object[] r in OwnLogin.Rows(con, "SELECT p.ProcNum, c.ProcCode, p.ProcStatus FROM procedurelog p JOIN procedurecode c ON c.CodeNum=p.CodeNum WHERE p.AptNum=" + moveApt))
                { nums.Add(Convert.ToInt64(r[0])); now.Add(r[1] + " (procedure " + r[0] + ", status " + r[2] + ")"); }
                Say("     now on appointment " + moveApt + ": " + (now.Count == 0 ? "none" : string.Join("; ", now.ToArray())));
                bool gone = true;
                foreach (KeyValuePair<long, string> k in procsRemove)
                {
                    object st = OwnLogin.Scalar(con, "SELECT ProcStatus FROM procedurelog WHERE ProcNum=" + k.Key);
                    bool g = st == null || Convert.ToInt32(st) == 6;
                    if (saved || !g) Say((g ? "OK   8. " : saved ? "FAILED 8. " : "OK   ") + k.Value + " (procedure " + k.Key + ") " + (g ? "deleted (status 6)" : "is still there, status " + st));
                    if (!g) gone = false;
                }
                int fresh = 0;
                foreach (long n in nums) if (n > procMax0) fresh++;
                bool newOn = procsAdd.Count == 0 || fresh >= procsAdd.Count;
                bool restSame = true;
                foreach (long n in procsBefore) if (!procsRemove.Exists(delegate (KeyValuePair<long, string> k) { return k.Key == n; }) && !nums.Contains(n)) restSame = false;
                if (saved)
                {
                    Say((newOn ? "OK   7. " : "FAILED 7. ") + (procsAdd.Count == 0 ? "nothing to add" : string.Join(", ", procsAdd.ToArray()) + (newOn ? " on the appointment" : " NOT on the appointment")));
                    Say((restSame ? "OK   9. " : "FAILED 9. ") + "The other procedures " + (restSame ? "are still on it" : "CHANGED"));
                    ok = newOn && gone && restSame;
                }
                else
                {
                    ok = false;
                    if (deleted) Say("ATTENTION: a procedure was deleted but the appointment wasn't saved (Open Dental keeps the delete)");
                    // a quick-add procedure from a cancelled Edit Appointment stays in the chart, not on the appointment
                    foreach (object[] r in OwnLogin.Rows(con, "SELECT p.ProcNum, c.ProcCode, p.AptNum, p.ProcStatus FROM procedurelog p JOIN procedurecode c ON c.CodeNum=p.CodeNum WHERE p.ProcNum>" + procMax0 + " AND p.PatNum=" + bookPat))
                        Say("--   left from the add: procedure " + r[0] + " " + r[1] + ", appointment " + r[2] + ", status " + r[3]);
                }
            }
            return ok;
        }
    }
}
