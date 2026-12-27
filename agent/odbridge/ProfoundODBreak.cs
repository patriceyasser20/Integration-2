// Profound: Open Dental on a hidden desktop (option 6): breaking an appointment, "ui-break".
//
// Open Dental's own way, the one that asks before doing anything (ControlAppt.butBreak_Click): select the appointment with a
// click, press the toolbar's "Break", and in its "Broken Appt Options" window choose Missed or Cancelled, then
// "Send to Unscheduled List" or "Leave in Appt Module". Open Dental then breaks it (AppointmentL.BreakApptHelper: status,
// the D9986/D9987 procedure, history) and, for the first, sends it to the Unscheduled List.
// NOT the right-click "Break Appointment" submenu: it breaks at once, its items change with the settings, and it can hold
// "Delete Appointment".
// The toolbar is drawn, so its buttons are found in the picture by the thin line between each; Break is the 7th
// (ControlAppt.LayoutToolBar: Print, Lists, Pat Appts, Make Appt, Make Recall, Unsched, Break, Complete, Delete, ...).
// Only "Broken Appt Options" is worked in; any other window gets No/Cancel and the break stops. Future appointments only,
// and only when Open Dental refuses to complete future appointments, so a click that missed onto Complete does nothing.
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
        [DllImport("user32.dll")] static extern IntPtr SendMessageTimeout(IntPtr h, uint msg, IntPtr w, IntPtr l, uint flags, uint timeout, out IntPtr result);
        const uint BM_GETCHECK = 0x00F0;

        static bool breakProve;
        // Unsched, Break, Complete, Delete: "Break" is the shortest word, so its button is narrower than both next to it, while
        // Complete's is wider than both next to it. One place off, in either direction, can't look like this.
        public static bool BreakIsSeventh(List<int[]> b)
        {
            Func<int, double> w = delegate (int i) { return b[i][1] - b[i][0]; };
            return b.Count >= 9 && w(6) < w(5) * 0.9 && w(6) < w(7) * 0.9 && w(7) > w(8) * 1.05 && w(4) > w(5) * 1.1 && w(4) > w(3) * 1.1;
        }

        static bool breakMode, breakToUnsched;
        static string breakType;          // "Missed" or "Cancelled"
        static int procMax0, adjMax0;

        public static int BreakLook(string folder, string args, long aptNum, string type, bool toUnsched)
        {
            startArgs = args;
            reportName = "Profound Open Dental break";
            markMode = true;
            breakMode = true;
            moveApt = aptNum;
            breakType = type;
            breakToUnsched = toUnsched;
            Say("Profound: BREAK appointment " + aptNum + " (" + type + ", then " + (toUnsched ? "Send to Unscheduled List" : "Leave in Appt Module")
                + ") through Open Dental's own Break window");
            try { if (!BreakChecks()) { Save(); return 1; } }
            catch (Stop e) { Say("STOPPED: " + e.Message); Save(); return 1; }
            catch (Exception e) { Say("FAILED reading the database: " + e.GetType().Name + ": " + e.Message); Save(); return 1; }
            return Run(folder);
        }

        static string Pref(IDbConnection con, string name)
        {
            return Convert.ToString(OwnLogin.Scalar(con, "SELECT ValueString FROM preference WHERE PrefName='" + name + "'")) ?? "";
        }

        static bool BreakChecks()
        {
            using (IDbConnection con = OwnLogin.OpenDatabase())
            {
                List<object[]> a = OwnLogin.Rows(con, "SELECT PatNum, AptDateTime, Op, AptStatus, CHAR_LENGTH(Pattern) FROM appointment WHERE AptNum=" + moveApt);
                if (a.Count == 0) { Say("STOPPED: there's no appointment " + moveApt); return false; }
                if (!About(con, Convert.ToInt64(a[0][0]))) return false;
                if (Convert.ToInt32(a[0][3]) != 1) { Say("STOPPED: appointment " + moveApt + " isn't scheduled (status " + a[0][3] + ")"); return false; }
                moveFrom = Convert.ToDateTime(a[0][1]);
                moveFromChair = Convert.ToInt64(a[0][2]);
                moveMinutes = Math.Max(5, Convert.ToInt32(a[0][4]) * 5);
                if (moveFrom.Date < DateTime.Today.AddDays(-MaxBack) || (moveFrom.Date - DateTime.Today).Days > MaxDays)
                { Say("STOPPED: the appointment's day must be from " + MaxBack + " days ago up to " + MaxDays + " days ahead"); return false; }
                // Complete is the button next to Break. Open Dental refuses it for a future appointment (unless it's set to allow it);
                // for today's and past ones the buttons' sizes must prove which one is Break (BreakIsSeventh).
                breakProve = moveFrom.Date <= DateTime.Today || Pref(con, "ApptAllowFutureComplete") == "1";
                string procs = Pref(con, "BrokenApptProcedure");
                if (procs == "0" || procs == "") { Say("STOPPED: Open Dental's Break here only asks \"Break appointment?\" (BrokenApptProcedure is None); this test expects the Broken Appt Options window"); return false; }
                if ((breakType == "Missed" && procs == "2") || (breakType == "Cancelled" && procs == "1"))
                { Say("STOPPED: Open Dental is set to allow only " + (procs == "1" ? "Missed" : "Cancelled") + " (BrokenApptProcedure " + procs + ")"); return false; }
                if (Pref(con, "BrokenApptAdjustment") == "1")
                { Say("STOPPED: Open Dental is set to add a broken-appointment adjustment (its Adjustment window isn't handled by this test yet)"); return false; }
                if (Pref(con, "BrokenApptCommLog") == "1")
                { Say("STOPPED: Open Dental is set to add a broken-appointment commlog (its window isn't handled by this test yet)"); return false; }
                if (breakToUnsched)
                {
                    if (Pref(con, "UnscheduledListNoRecalls") == "1")
                    {
                        var typeList = new List<string>();
                        foreach (string t in Pref(con, "RecallTypesShowingInList").Split(',')) { long n; if (long.TryParse(t.Trim(), out n)) typeList.Add(n.ToString()); }
                        long recall = Convert.ToInt64(OwnLogin.Scalar(con, "SELECT COUNT(*) FROM recall r JOIN recalltrigger g ON g.RecallTypeNum=r.RecallTypeNum"
                            + " JOIN procedurelog p ON p.CodeNum=g.CodeNum AND p.AptNum=" + moveApt + " WHERE r.PatNum=" + bookPat + " AND r.IsDisabled=0"
                            + " AND DATE(r.DateScheduled)='" + moveFrom.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture) + "'"
                            + (typeList.Count > 0 ? " AND r.RecallTypeNum IN (" + string.Join(",", typeList.ToArray()) + ")" : "")));
                        if (recall > 0) { Say("STOPPED: it's a recall appointment and Open Dental keeps those off the Unscheduled List (it would offer to delete it)"); return false; }
                    }
                }
                procMax0 = Convert.ToInt32(OwnLogin.Scalar(con, "SELECT COALESCE(MAX(ProcNum),0) FROM procedurelog"));
                adjMax0 = Convert.ToInt32(OwnLogin.Scalar(con, "SELECT COALESCE(MAX(AdjNum),0) FROM adjustment"));
            }
            markDay = Day.Read(moveFrom.Date);
            Say("OK   0. Checked: appointment " + moveApt + " is " + bookName + "'s, scheduled " + moveFrom.ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture)
                + " in " + ChairName(moveFromChair) + (breakProve ? "; the Break button will be proven by its size" : " (in the future); Open Dental refuses to complete future appointments") + "; its Break asks with the Broken Appt Options window");
            return true;
        }

        // The Appointments toolbar: the drawn bar right above the schedule
        static IntPtr FindApptToolbar(IntPtr main, IntPtr sched)
        {
            RECT sr; GetWindowRect(sched, out sr);
            IntPtr best = IntPtr.Zero; int bestWidth = 0;
            foreach (IntPtr h in Children(main, false))
            {
                if (!IsWindowVisible(h) || ClassOf(h).IndexOf("Window.8", StringComparison.OrdinalIgnoreCase) < 0) continue;
                RECT r; GetWindowRect(h, out r);
                int height = r.Bottom - r.Top, width = r.Right - r.Left;
                if (height < 18 || height > 50 || width < 400) continue;
                if (r.Bottom > sr.Top + 3 || r.Bottom < sr.Top - 12) continue;       // ends right where the schedule starts
                if (Children(h, true).Count > 0) continue;                           // drawn: no parts of its own
                if (width > bestWidth) { bestWidth = width; best = h; }
            }
            return best;
        }

        // The thin one-pixel lines between the toolbar's buttons, in screen x
        static List<int> ToolbarEdges(IntPtr main, IntPtr bar)
        {
            RECT wr; GetWindowRect(main, out wr);
            RECT br; GetWindowRect(bar, out br);
            using (var bmp = new Bitmap(wr.Right - wr.Left, wr.Bottom - wr.Top))
            {
                Shoot(main, bmp);
                List<int> edges = EdgesIn(bmp, br.Left - wr.Left, br.Top - wr.Top, br.Right - wr.Left, br.Bottom - wr.Top);
                for (int i = 0; i < edges.Count; i++) edges[i] += wr.Left;
                return edges;
            }
        }

        // The same in a picture. A line between two buttons goes from the bar's top to its bottom. An upright line inside an icon
        // (the clipboard of Unsched, at 100% size) can look the same in the middle but stops short of both (Dec 23: it was taken
        // for a button's side, and today's appointments couldn't be cancelled).
        public static List<int> EdgesIn(Bitmap bmp, int left, int top, int right, int bottom)
        {
            var edges = new List<int>();
            int y0 = top + 3, y1 = bottom - 3, rows = y1 - y0 + 1;
            if (rows < 8) return edges;
            var count = new int[right - left];
            var tall = new int[right - left];           // its longest dark stretch over the bar's whole height
            for (int x = 0; x < count.Length; x++)
            {
                int run = 0;
                for (int y = top; y < bottom; y++)
                {
                    int px = left + x;
                    if (px < 0 || px >= bmp.Width || y < 0 || y >= bmp.Height) { run = 0; continue; }
                    Color c = bmp.GetPixel(px, y);
                    if ((c.R * 299 + c.G * 587 + c.B * 114) / 1000 >= 200) { run = 0; continue; }
                    if (++run > tall[x]) tall[x] = run;
                    if (y >= y0 && y <= y1) count[x]++;
                }
            }
            int whole = 0;
            for (int x = 1; x < count.Length - 1; x++)
                if (count[x] >= rows - 1 && count[x - 1] * 3 < rows && count[x + 1] * 3 < rows) { edges.Add(x); whole = Math.Max(whole, tall[x]); }
            edges.RemoveAll(delegate (int x) { return tall[x] < whole - 1; });
            for (int i = 0; i < edges.Count; i++) edges[i] += left;
            return edges;
        }

        // The buttons between those lines: [left, right] of each
        public static List<int[]> ButtonsBetween(List<int> edges, int from, int to)
        {
            var bounds = new List<int[]>();
            int left = from;
            foreach (int e in edges) { if (e - left > 25) bounds.Add(new[] { left, e }); left = e; }
            if (to - left > 25) bounds.Add(new[] { left, to });
            return bounds;
        }

        static bool IsChecked(IntPtr radio)
        {
            IntPtr r;
            if (SendMessageTimeout(radio, BM_GETCHECK, IntPtr.Zero, IntPtr.Zero, 2, 3000, out r) == IntPtr.Zero) return false;
            return r.ToInt32() == 1;
        }

        // Choose a round button: the screen-reader "select", else its press, else a click in its middle.
        static string ChooseRadio(IntPtr win, IntPtr radio, IntPtr other)
        {
            // First Windows' own "click" message (a WinForms round button chooses itself for it): no waiting for the
            // screen-reader service. The caller checks again, both ways, which one is chosen.
            Func<bool> chosen = delegate ()
            {
                if (RadioSelected(radio) == true) return true;
                int[] dots = RadioDots(win, radio, other);
                return dots != null && dots[0] >= dots[1] + 6;
            };
            PressButton(radio);
            if (Until(0.8, chosen)) return "pressed (Windows' own click)";
            string err;
            IntPtr r = radio;
            string done = Uia.Timed(delegate ()
            {
                var e = System.Windows.Automation.AutomationElement.FromHandle(r);
                object pat;
                if (e.TryGetCurrentPattern(System.Windows.Automation.SelectionItemPattern.Pattern, out pat))
                { ((System.Windows.Automation.SelectionItemPattern)pat).Select(); return "selected (screen-reader way)"; }
                if (Uia.Invoke(e)) return "pressed (screen-reader way)";
                return null;
            }, 8, out err);
            if (done != null && Until(0.8, delegate () { return RadioSelected(radio) == true; })) return done;
            RECT rr; GetWindowRect(radio, out rr);
            ClickAt(radio, rr.Left + 9, (rr.Top + rr.Bottom) / 2);
            Until(0.8, chosen);
            return (done ?? "screen-reader way not offered" + (err == null ? "" : " (" + err + ")")) + "; then clicked its circle";
        }

        static bool? RadioSelected(IntPtr radio)
        {
            string err;
            IntPtr r = radio;
            object v = Uia.Timed(delegate ()
            {
                var e = System.Windows.Automation.AutomationElement.FromHandle(r);
                object pat;
                if (e.TryGetCurrentPattern(System.Windows.Automation.SelectionItemPattern.Pattern, out pat))
                    return (object)((System.Windows.Automation.SelectionItemPattern)pat).Current.IsSelected;
                return null;
            }, 6, out err);
            return v == null ? (bool?)null : (bool)v;
        }

        // Dark pixels in the middle of each round button's circle (the left end of the button): a chosen one has a filled dot.
        static int[] RadioDots(IntPtr win, IntPtr mine, IntPtr other)
        {
            if (other == IntPtr.Zero) return null;
            RECT wr; GetWindowRect(win, out wr);
            using (var bmp = new Bitmap(wr.Right - wr.Left, wr.Bottom - wr.Top))
            {
                Shoot(win, bmp);
                var result = new int[2];
                IntPtr[] two = { mine, other };
                for (int i = 0; i < 2; i++)
                {
                    RECT r; GetWindowRect(two[i], out r);
                    int midY = (r.Top + r.Bottom) / 2 - wr.Top, x0 = r.Left - wr.Left;
                    // the circle sits in the first ~20 px; its dot is the middle of it
                    int best = 0;
                    for (int cx = x0 + 4; cx <= x0 + 14; cx++)
                    {
                        int n = 0;
                        for (int x = cx - 2; x <= cx + 2; x++)
                            for (int y = midY - 2; y <= midY + 2; y++)
                            {
                                if (x < 0 || y < 0 || x >= bmp.Width || y >= bmp.Height) continue;
                                Color c = bmp.GetPixel(x, y);
                                if ((c.R * 299 + c.G * 587 + c.B * 114) / 1000 < 100) n++;
                            }
                        if (n > best) best = n;
                    }
                    result[i] = best;
                }
                return result;
            }
        }

        static int BreakOnDesktop(IntPtr main)
        {
            var start = new List<IntPtr>(TopWindows(currentDesk, (uint)currentPid));
            var known = new List<IntPtr>(start);
            try
            {
                Say("");
                Say("== Select appointment " + moveApt + ", then the toolbar's Break");
                if (!GoToDay(main, moveFrom.Date)) return 1;
                IntPtr sched; View view;
                Grid g = Show(main, markDay, moveFrom, moveFromChair, moveMinutes, out sched, out view);
                if (g == null) return 1;
                int[] p = PointOf(main, sched, g, view, markDay, moveFrom, moveFromChair, moveMinutes);
                if (p == null) return 1;
                if (g.TimeAt(p[1]) != TimeSpan.FromMinutes(moveFrom.Hour * 60 + moveFrom.Minute)) { Say("STOPPED: the click point isn't on the appointment's start"); return 1; }

                IntPtr bar = FindApptToolbar(main, sched);
                if (bar == IntPtr.Zero) { Say("STOPPED: the Appointments toolbar wasn't found"); return 1; }
                RECT br; GetWindowRect(bar, out br);

                ClearSelection(sched, g, view, markDay);
                IntPtr at = Pos(p[0], p[1]);
                PostMessage(sched, WM_MOUSEMOVE, IntPtr.Zero, at);
                PostMessage(sched, WM_LBUTTONDOWN, new IntPtr(1), at);
                PostMessage(sched, WM_LBUTTONUP, IntPtr.Zero, at);
                Say("OK   1. Clicked the appointment at (" + p[0] + ", " + p[1] + ") to select it");
                Thread.Sleep(500);
                foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid))
                    if (!known.Contains(h)) { Say("STOPPED: a window opened after the click: \"" + WindowText(h) + "\""); return 1; }
                // selected? the Confirmation Status list turns on (as in ui-confirm)
                IntPtr cscroll;
                IntPtr clist = FindConfirmList(main, out cscroll);
                if (clist != IntPtr.Zero)
                {
                    RECT clr; GetWindowRect(clist, out clr);
                    int sbw = 0;
                    if (cscroll != IntPtr.Zero) { RECT s2; GetWindowRect(cscroll, out s2); sbw = s2.Right - s2.Left; }
                    if (!Until(6, delegate () { return HasInk(main, clr, sbw + 4); })) { Say("STOPPED: the appointment wasn't selected (Confirmation Status stayed greyed out)"); return 1; }
                    Say("OK   2. The appointment is selected (Confirmation Status turned on)");
                }

                List<int[]> bounds = ButtonsBetween(ToolbarEdges(main, bar), br.Left, br.Right);
                Say("     toolbar: " + bounds.Count + " button(s) found by their edges");
                if (bounds.Count < 9) { Say("STOPPED: the toolbar shows " + bounds.Count + " buttons; Open Dental's Appointments toolbar has at least 9"); return 1; }
                if (breakProve && !BreakIsSeventh(bounds)) { Say("STOPPED: the toolbar's buttons don't have the sizes that prove which one is Break; not clicking (sizes "
                    + string.Join(" ", bounds.ConvertAll(delegate (int[] b) { return (b[1] - b[0]).ToString(); }).ToArray()) + ")"); return 1; }
                int[] brk = bounds[6];
                int cx = (brk[0] + brk[1]) / 2, cy = (br.Top + br.Bottom) / 2;
                ClickAt(bar, cx, cy);
                Say("OK   3. Clicked the toolbar's 7th button (Break) at x " + (brk[0] - br.Left) + "-" + (brk[1] - br.Left));

                IntPtr win = WaitNew(known, 8);
                if (win == IntPtr.Zero) { Say("STOPPED: nothing opened after the click"); return 1; }
                if (WindowText(win) != "Broken Appt Options")
                {
                    Answer(win, "\u0001never\u0001", "OK");     // No / Cancel / OK, never anything else
                    Say("STOPPED: \"" + WindowText(win) + "\" opened, not \"Broken Appt Options\"; answered it safely");
                    return 1;
                }
                Say("OK   4. \"Broken Appt Options\" opened");
                IntPtr radio = ButtonCalled(win, breakType);
                if (radio == IntPtr.Zero) { Say("STOPPED: no \"" + breakType + "\" choice"); PostMessage(win, WM_CLOSE, IntPtr.Zero, IntPtr.Zero); return 1; }
                IntPtr otherRadio = ButtonCalled(win, breakType == "Missed" ? "Cancelled" : "Missed");
                string how = ChooseRadio(win, radio, otherRadio);
                Say("     choosing \"" + breakType + "\": " + how);
                // Is it chosen? (Open Dental draws these itself, so Windows' own "checked" may stay off.) Two independent ways:
                // the screen-reader "is selected", and the picture: a chosen round button has a filled dot.
                int[] dots = RadioDots(win, radio, otherRadio);
                bool? uiaMine = RadioSelected(radio), uiaOther = otherRadio == IntPtr.Zero ? (bool?)false : RadioSelected(otherRadio);
                bool pictureSays = dots != null && dots[0] >= dots[1] + 6;
                bool pictureAgainst = dots != null && dots[1] >= dots[0] + 6;
                Say("     check: screen reader says " + (uiaMine == null ? "?" : uiaMine.Value ? "chosen" : "not chosen") + " (other: "
                    + (uiaOther == null ? "?" : uiaOther.Value ? "chosen" : "not chosen") + "); picture: dot " + (dots == null ? "?" : dots[0] + " dark px vs " + dots[1]));
                bool positive = uiaMine == true || pictureSays;                        // at least one way says it's chosen
                bool against = uiaMine == false || uiaOther == true || pictureAgainst;  // and nothing says otherwise
                bool yes = positive && !against;
                if (!yes) { Say("STOPPED: couldn't confirm \"" + breakType + "\" is the one chosen; closing the window without breaking"); PostMessage(win, WM_CLOSE, IntPtr.Zero, IntPtr.Zero); return 1; }
                Say("OK   5. Chose \"" + breakType + "\" (confirmed)");
                string then = breakToUnsched ? "Send to Unscheduled List" : "Leave in Appt Module";
                IntPtr go = ButtonCalled(win, then);
                if (go == IntPtr.Zero) { Say("STOPPED: no \"" + then + "\" button"); PostMessage(win, WM_CLOSE, IntPtr.Zero, IntPtr.Zero); return 1; }
                PressButton(go);
                Say("OK   6. Pressed \"" + then + "\"");
                if (!Gone(win, 8))
                {
                    IntPtr q = WaitNew(known, 3);
                    if (q != IntPtr.Zero) Answer(q, "\u0001never\u0001", "OK");
                    Say("STOPPED: \"Broken Appt Options\" stayed open");
                    return 1;
                }
                // Open Dental then charts the broken procedure and shows it: "Broken Appointment Procedure" (FormProcBroken).
                // Its only button is Save; closing it any other way makes Open Dental DELETE the charge. A front desk presses Save.
                // Anything else (e.g. texting the ASAP list): No/Cancel, never send anything.
                bool savedCharge = false;
                for (int k = 0; k < 3; k++)
                {
                    // the charge window always follows; once it's saved, only what Open Dental still opens by itself
                    IntPtr extra = savedCharge ? AnythingMore(main, known, 8) : WaitNew(known, 8);
                    if (extra == IntPtr.Zero) break;
                    if (!known.Contains(extra)) known.Add(extra);
                    if (WindowText(extra) == "Broken Appointment Procedure" && !savedCharge)
                    {
                        IntPtr save = ButtonCalled(extra, "Save");
                        if (save == IntPtr.Zero) { Say("STOPPED: \"Broken Appointment Procedure\" has no Save button"); return 1; }
                        PressButton(save);
                        Say("OK   6b. \"Broken Appointment Procedure\" opened: pressed Save (keeps the " + (breakType == "Missed" ? "D9986" : "D9987") + " charge, as the front desk would)");
                        if (!Gone(extra, 8))
                        {
                            IntPtr q = WaitNew(known, 3);
                            if (q != IntPtr.Zero) Answer(q, "\u0001never\u0001", "OK");
                            Say("STOPPED: \"Broken Appointment Procedure\" stayed open after Save");
                            return 1;
                        }
                        savedCharge = true;
                        continue;
                    }
                    Answer(extra, "\u0001never\u0001", "OK");
                    Say("--   \"" + WindowText(extra) + "\" opened afterwards and was answered No/Cancel");
                }
                Until(8, delegate () { int s3; AptNow(out s3); return s3 == (breakToUnsched ? 3 : 5); });

                Say("");
                using (IDbConnection con = OwnLogin.OpenDatabase())
                {
                    List<object[]> r = OwnLogin.Rows(con, "SELECT PatNum, AptDateTime, Op, AptStatus FROM appointment WHERE AptNum=" + moveApt);
                    int st = r.Count == 0 ? -1 : Convert.ToInt32(r[0][3]);
                    int want = breakToUnsched ? 3 : 5;
                    Say((st == want ? "OK   7. BROKEN and read back: " : "FAILED 7. ") + "appointment " + moveApt + " status " + st + " (" + (want == 3 ? "3 = Unscheduled List" : "5 = broken") + " wanted)"
                        + (r.Count == 0 ? "" : ", " + Convert.ToDateTime(r[0][1]).ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture) + ", " + ChairName(Convert.ToInt64(r[0][2]))));
                    var added = new List<string>();
                    foreach (object[] q in OwnLogin.Rows(con, "SELECT p.ProcNum, p.PatNum, c.ProcCode, p.ProcStatus FROM procedurelog p JOIN procedurecode c ON c.CodeNum=p.CodeNum WHERE p.PatNum=" + bookPat + " AND p.ProcNum>" + procMax0))
                        added.Add("procedure " + q[0] + " (patient " + q[1] + ", " + q[2] + ", status " + q[3] + ")");
                    string code = breakType == "Missed" ? "D9986" : "D9987";
                    bool codeOk = added.Count == 1 && added[0].IndexOf(", " + code + ", status 2)") >= 0 && added[0].IndexOf("patient " + bookPat + ",") >= 0;
                    Say((codeOk ? "OK   8. " : "FAILED 8. ") + "Open Dental added: " + (added.Count == 0 ? "no procedure" : string.Join("; ", added.ToArray()))
                        + " (wanted: one " + code + " for patient " + bookPat + ", status 2 = complete; 6 would mean deleted)");
                    long adj = Convert.ToInt64(OwnLogin.Scalar(con, "SELECT COUNT(*) FROM adjustment WHERE AdjNum>" + adjMax0));
                    if (adj > 0) Say("     and " + adj + " adjustment(s) (Open Dental's broken-appointment adjustment setting)");
                    return st == want && codeOk ? 0 : 1;
                }
            }
            catch (Exception e) { Say("FAILED: " + e.GetType().Name + ": " + e.Message); return 1; }
            finally { CloseOurs(start, main); }
        }
    }
}
