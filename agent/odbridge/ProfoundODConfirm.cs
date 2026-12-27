// Profound: Open Dental on a hidden desktop (option 6): an appointment's confirmation, "ui-confirm".
//
// Open Dental's own way (ControlAppt.ListConfirmed_MouseDown): select the appointment on the schedule with a click, then
// click a line in the Confirmation Status list on the right; Open Dental sets it at once (Appointments.SetConfirmed) and
// logs it (ApptConfirmStatusEdit). A click sent from outside only selects: dragging and resizing need the real mouse
// button (ControlApptPanel.OnMouseUp returns when it isn't down). The list's lines are Open Dental's "Appt Confirmed"
// definitions (category 2) in their order; the list is greyed out until an appointment is selected, which is checked.
//
// C# 5, .NET 4.x, x86: built by build.cmd with Windows' own compiler, together with the other ProfoundOD*.cs files.
using System;
using System.Collections.Generic;
using System.Data;
using System.Drawing;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace Profound
{
    public static partial class HiddenDesktop
    {
        static bool confirmMode;
        static string confirmWanted;
        static long confirmDef, confirmBefore, confirmById;      // confirmById: the exact status (0 = by its name)
        static int confirmIndex;
        static List<string> confirmNames = new List<string>();

        public static int ConfirmLook(string folder, string args, long aptNum, string status)
        {
            startArgs = args;
            reportName = "Profound Open Dental confirm";
            markMode = true;
            confirmMode = true;
            moveApt = aptNum;
            confirmWanted = status;
            Say("Profound: set appointment " + aptNum + "'s confirmation to \"" + status + "\" through Open Dental's own Confirmation Status list");
            try { if (!ConfirmChecks()) { Save(); return 1; } }
            catch (Stop e) { Say("STOPPED: " + e.Message); Save(); return 1; }
            catch (Exception e) { Say("FAILED reading the database: " + e.GetType().Name + ": " + e.Message); Save(); return 1; }
            return Run(folder);
        }

        static string DefName(long def)
        {
            using (IDbConnection con = OwnLogin.OpenDatabase())
                return Convert.ToString(OwnLogin.Scalar(con, "SELECT ItemName FROM definition WHERE DefNum=" + def)) ?? ("number " + def);
        }

        static bool ConfirmChecks()
        {
            var nums = new List<long>();
            confirmNames.Clear(); confirmDef = 0; confirmIndex = 0;
            using (IDbConnection con = OwnLogin.OpenDatabase())
            {
                List<object[]> a = OwnLogin.Rows(con, "SELECT PatNum, AptDateTime, Op, AptStatus, CHAR_LENGTH(Pattern), Confirmed FROM appointment WHERE AptNum=" + moveApt);
                if (a.Count == 0) { Say("STOPPED: there's no appointment " + moveApt); return false; }
                if (!About(con, Convert.ToInt64(a[0][0]))) return false;
                if (Convert.ToInt32(a[0][3]) != 1) { Say("STOPPED: appointment " + moveApt + " isn't scheduled (status " + a[0][3] + ")"); return false; }
                moveFrom = Convert.ToDateTime(a[0][1]);
                moveFromChair = Convert.ToInt64(a[0][2]);
                moveMinutes = Math.Max(5, Convert.ToInt32(a[0][4]) * 5);
                confirmBefore = Convert.ToInt64(a[0][5]);
                // The list's lines: Open Dental's "Appt Confirmed" definitions that aren't hidden, in their order (Defs.GetDefsForCategory(..., true))
                foreach (object[] r in OwnLogin.Rows(con, "SELECT DefNum, ItemName, ItemValue FROM definition WHERE Category=2 AND IsHidden=0 ORDER BY ItemOrder"))
                {
                    nums.Add(Convert.ToInt64(r[0]));
                    confirmNames.Add(Convert.ToString(r[1]) + (Convert.ToString(r[2]) != "" && Convert.ToString(r[2]) != Convert.ToString(r[1]) ? " (" + r[2] + ")" : ""));
                    if (confirmIndex == 0 && confirmDef == 0
                        && (confirmById != 0 ? Convert.ToInt64(r[0]) == confirmById : string.Equals(Convert.ToString(r[1]), confirmWanted, StringComparison.OrdinalIgnoreCase)
                            || string.Equals(Convert.ToString(r[2]), confirmWanted, StringComparison.OrdinalIgnoreCase)))
                    { confirmDef = Convert.ToInt64(r[0]); confirmIndex = nums.Count - 1; }
                }
            }
            if (confirmDef == 0) { Say("STOPPED: Open Dental has no confirmation status \"" + confirmWanted + "\" (it has: " + string.Join(", ", confirmNames.ToArray()) + ")"); return false; }
            if (confirmDef == confirmBefore) { Say("STOPPED: appointment " + moveApt + " is already \"" + confirmWanted + "\""); return false; }
            if (moveFrom.Date < DateTime.Today.AddDays(-MaxBack) || (moveFrom.Date - DateTime.Today).Days > MaxDays) { Say("STOPPED: the appointment's day must be from " + MaxBack + " days ago up to " + MaxDays + " days ahead"); return false; }
            markDay = Day.Read(moveFrom.Date);
            Say("OK   0. Checked: appointment " + moveApt + " is " + bookName + "'s, scheduled " + moveFrom.ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture)
                + " in " + ChairName(moveFromChair) + ", now \"" + DefName(confirmBefore) + "\"; \"" + confirmWanted + "\" is line " + (confirmIndex + 1)
                + " of " + confirmNames.Count + " in Open Dental's list (" + string.Join(", ", confirmNames.ToArray()) + ")");
            return true;
        }

        // The Confirmation Status list: the part right of the "Confirmation Status" label, on its line.
        static IntPtr FindConfirmList(IntPtr main, out IntPtr scroll)
        {
            scroll = IntPtr.Zero;
            IntPtr label = IntPtr.Zero;
            foreach (IntPtr h in Children(main, false))
                if (ClassOf(h).IndexOf("STATIC", StringComparison.OrdinalIgnoreCase) >= 0 && IsWindowVisible(h)
                    && ScreenText(h).Replace(" ", "").Replace("\r", "").Replace("\n", "") == "ConfirmationStatus") label = h;
            if (label == IntPtr.Zero) return IntPtr.Zero;
            RECT lr; GetWindowRect(label, out lr);
            IntPtr best = IntPtr.Zero; int bestGap = int.MaxValue;
            foreach (IntPtr h in Children(GetParent(label), true))
            {
                if (h == label || !IsWindowVisible(h) || ClassOf(h).IndexOf("Window.8", StringComparison.OrdinalIgnoreCase) < 0) continue;
                RECT r; GetWindowRect(h, out r);
                int gap = r.Left - lr.Right;
                if (gap >= -5 && gap < 40 && Math.Abs(r.Top - lr.Top) <= 12 && r.Bottom - r.Top > 60 && gap < bestGap) { bestGap = gap; best = h; }
            }
            if (best != IntPtr.Zero)
                foreach (IntPtr c in Children(best, true))
                    if (ClassOf(c).IndexOf("SCROLLBAR", StringComparison.OrdinalIgnoreCase) >= 0) scroll = c;
            return best;
        }

        // The list's lines once the click has selected an appointment: dark, and the same twice in a row (fully drawn)
        static List<int[]> SelectedLines(IntPtr main, IntPtr list, int rightMargin)
        {
            var lines = new List<int[]>();
            int last = -1;
            Until(6, delegate ()
            {
                Thread.Sleep(150);
                lines = LinesOf(main, list, confirmNames.Count, rightMargin);
                bool same = lines.Count > 0 && lines.Count == last;
                last = lines.Count;
                return same;
            });
            return lines;
        }

        static int ConfirmOnDesktop(IntPtr main)
        {
            var start = new List<IntPtr>(TopWindows(currentDesk, (uint)currentPid));
            try
            {
                Say("");
                Say("== Select appointment " + moveApt + ", then \"" + confirmWanted + "\" in Confirmation Status");
                if (!GoToDay(main, moveFrom.Date)) return 1;
                IntPtr sched; View view;
                Grid g = Show(main, markDay, moveFrom, moveFromChair, moveMinutes, out sched, out view);
                if (g == null) return 1;
                int[] p = PointOf(main, sched, g, view, markDay, moveFrom, moveFromChair, moveMinutes);
                if (p == null) return 1;
                if (g.TimeAt(p[1]) != TimeSpan.FromMinutes(moveFrom.Hour * 60 + moveFrom.Minute)) { Say("STOPPED: the click point isn't on the appointment's start"); return 1; }

                IntPtr scroll;
                IntPtr list = FindConfirmList(main, out scroll);
                if (list == IntPtr.Zero) { Say("STOPPED: the Confirmation Status list wasn't found"); return 1; }
                RECT lr; GetWindowRect(list, out lr);
                int sbw = 0;
                if (scroll != IntPtr.Zero) { RECT sr; GetWindowRect(scroll, out sr); sbw = sr.Right - sr.Left; }
                ClearSelection(sched, g, view, markDay);
                bool onBefore = true;
                Until(3, delegate () { onBefore = HasInk(main, lr, sbw + 4); return !onBefore; });     // greyed out: nothing selected

                IntPtr at = Pos(p[0], p[1]);
                PostMessage(sched, WM_MOUSEMOVE, IntPtr.Zero, at);
                PostMessage(sched, WM_LBUTTONDOWN, new IntPtr(1), at);
                PostMessage(sched, WM_LBUTTONUP, IntPtr.Zero, at);
                Say("OK   1. Clicked the appointment at (" + p[0] + ", " + p[1] + ") to select it");
                List<int[]> lines = SelectedLines(main, list, sbw + 4);
                foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid))
                    if (!start.Contains(h)) { Say("STOPPED: a window opened after the click: \"" + WindowText(h) + "\""); return 1; }

                if (lines.Count == 0) { Say("STOPPED: the Confirmation Status list is " + (HasInk(main, lr, sbw + 4) ? "on, but its lines don't fit its picture" : "still greyed out: the appointment wasn't selected")); return 1; }
                Say("OK   2. The Confirmation Status list is on (" + lines.Count + " line(s) shown; " + (onBefore ? "on" : "greyed out") + " before the click): the appointment is selected");
                if (scroll != IntPtr.Zero)
                {
                    var si = new SCROLLINFO(); si.cbSize = Marshal.SizeOf(typeof(SCROLLINFO)); si.fMask = SIF_ALL;
                    if (GetScrollInfo(scroll, SB_CTL, ref si) && si.nPos != 0) { Say("STOPPED: the list is scrolled (" + si.nPos + "), so its lines can't be matched"); return 1; }
                }
                int shownTotal = Math.Min(lines.Count, confirmNames.Count);
                if (lines.Count > confirmNames.Count) { Say("STOPPED: the list shows " + lines.Count + " lines but Open Dental has " + confirmNames.Count); return 1; }
                if (scroll == IntPtr.Zero && lines.Count != confirmNames.Count) { Say("STOPPED: the list shows " + lines.Count + " lines but Open Dental has " + confirmNames.Count); return 1; }
                if (confirmIndex >= shownTotal) { Say("STOPPED: \"" + confirmWanted + "\" is line " + (confirmIndex + 1) + ", below what the list shows (" + shownTotal + ")"); return 1; }
                // the last line shown may be cut off at the bottom: never click a line that isn't fully there
                if (confirmIndex == lines.Count - 1 && lines[confirmIndex][1] >= lr.Bottom - 3) { Say("STOPPED: that line is cut off at the list's bottom"); return 1; }

                int cy = (lines[confirmIndex][0] + lines[confirmIndex][1]) / 2, cx = lr.Left + 20;
                ClickAt(list, cx, cy);
                Say("OK   3. Clicked \"" + confirmWanted + "\" (line " + (confirmIndex + 1) + ")");
                Until(8, delegate () { using (IDbConnection c2 = OwnLogin.OpenDatabase()) return Convert.ToInt64(OwnLogin.Scalar(c2, "SELECT Confirmed FROM appointment WHERE AptNum=" + moveApt)) == confirmDef; });
                AnythingMore(main, start, 5);
                foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid))
                    if (!start.Contains(h)) Say("--   a window opened: \"" + WindowText(h) + "\" (it will be closed)");

                using (IDbConnection con = OwnLogin.OpenDatabase())
                {
                    List<object[]> r = OwnLogin.Rows(con, "SELECT PatNum, AptDateTime, Op, AptStatus, Confirmed FROM appointment WHERE AptNum=" + moveApt);
                    long now = Convert.ToInt64(r[0][4]);
                    bool same = Convert.ToDateTime(r[0][1]) == moveFrom && Convert.ToInt64(r[0][2]) == moveFromChair && Convert.ToInt32(r[0][3]) == 1;
                    Say((now == confirmDef ? "OK   4. CONFIRMATION SET and read back: " : "FAILED 4. ") + "appointment " + moveApt + " is now \"" + DefName(now)
                        + "\" (was \"" + DefName(confirmBefore) + "\")");
                    Say((same ? "OK   " : "FAILED ") + "Its time, chair and status: " + Convert.ToDateTime(r[0][1]).ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture)
                        + ", " + ChairName(Convert.ToInt64(r[0][2])) + ", status " + r[0][3] + (same ? " (unchanged)" : " (CHANGED)"));
                    return now == confirmDef && same ? 0 : 1;
                }
            }
            catch (Exception e) { Say("FAILED: " + e.GetType().Name + ": " + e.Message); return 1; }
            finally { CloseOurs(start, main); }
        }
    }
}
