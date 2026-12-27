// Profound: Open Dental on a hidden desktop (option 6): moving an appointment, "ui-move".
//
// Dragging can't work from outside (Open Dental checks the real mouse button and keyboard focus while dragging), so this
// uses Open Dental's own two-step move, the one its code logs as "Appointment Move":
//   1. right-click the appointment > "Send to Unscheduled List" > OK   (it keeps its number, procedures and notes)
//   2. double-click the new spot > Select Patient > Create New Appt > "use an existing unscheduled appointment?" Yes > Save
//      (Open Dental puts that same appointment on the double-clicked time and chair: FormApptsOther.MakeAppointment)
// Before anything is touched it checks, in the database: test lewis only, scheduled, Open Dental's settings won't force a
// broken-appointment charge or a delete, the patient has no other unscheduled appointment, and the new spot is free.
// Every Open Dental question is answered by its exact words; anything else gets No/Cancel and the move stops.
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
using System.Windows.Automation;

namespace Profound
{
    public static partial class HiddenDesktop
    {
        static bool moveMode;
        static long moveApt, moveFromChair, moveToChair;
        static DateTime moveFrom, moveTo;
        static int moveMinutes;
        static long moveConfirmed;           // its confirmation before the move
        static long moveKeep;                // finishing a stopped move: the confirmation it had before the first try (0 = unknown)
        static bool moveResume;              // it's on the Unscheduled List already: only step 2
        static bool moveSame;                // the same time and chair: only its length changes
        static int moveMinutesNow;           // its length on the schedule now (moveMinutes: the length it gets)
        static List<string> moveProcs = new List<string>();
        const uint WM_RBUTTONDOWN = 0x0204, WM_RBUTTONUP = 0x0205;

        public static int MoveLook(string folder, string args, long aptNum, DateTime to, string toChairName, string pattern, long keep)
        {
            wantPattern = pattern;
            moveKeep = keep;
            startArgs = args;
            reportName = "Profound Open Dental move";
            markMode = true;
            moveMode = true;
            moveApt = aptNum;
            moveTo = to;
            Say("Profound: MOVE appointment " + aptNum + " to " + to.ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture)
                + " through Open Dental's own windows (Unscheduled List, then back on the new spot)");
            try { if (!MoveChecks(toChairName)) { Save(); return 1; } }
            catch (Stop e) { Say("STOPPED: " + e.Message); Save(); return 1; }
            catch (Exception e) { Say("FAILED reading the database: " + e.GetType().Name + ": " + e.Message); Save(); return 1; }
            if (moveSame && wantPattern == "") { Say("OK   NOTHING TO MOVE: it's already there"); Save(); return 0; }
            return Run(folder);
        }

        static string ChairName(long op) { return markDay != null && markDay.ChairName.ContainsKey(op) ? markDay.ChairName[op] : "chair " + op; }

        // Everything is checked before Open Dental is even started.
        static bool MoveChecks(string toChairName)
        {
            using (IDbConnection con = OwnLogin.OpenDatabase())
            {
                List<object[]> a = OwnLogin.Rows(con, "SELECT PatNum, AptDateTime, Op, AptStatus, CHAR_LENGTH(Pattern), Confirmed FROM appointment WHERE AptNum=" + moveApt);
                if (a.Count == 0) { Say("STOPPED: there's no appointment " + moveApt); return false; }
                if (!About(con, Convert.ToInt64(a[0][0]))) return false;
                moveResume = Convert.ToInt32(a[0][3]) == 3;
                if (!moveResume && Convert.ToInt32(a[0][3]) != 1) { Say("STOPPED: appointment " + moveApt + " isn't scheduled (status " + a[0][3] + ")"); return false; }
                moveFrom = Convert.ToDateTime(a[0][1]);
                moveFromChair = Convert.ToInt64(a[0][2]);
                moveConfirmed = moveResume && moveKeep > 0 ? moveKeep : Convert.ToInt64(a[0][5]);
                moveMinutesNow = moveMinutes = Math.Max(5, Convert.ToInt32(a[0][4]) * 5);
                foreach (object[] q in OwnLogin.Rows(con, "SELECT c.ProcCode FROM procedurelog p JOIN procedurecode c ON c.CodeNum=p.CodeNum WHERE p.AptNum=" + moveApt + " ORDER BY p.ProcNum"))
                    moveProcs.Add(Convert.ToString(q[0]));
                if (Convert.ToString(OwnLogin.Scalar(con, "SELECT ValueString FROM preference WHERE PrefName='BrokenApptRequiredOnMove'")) == "1")
                { Say("STOPPED: Open Dental is set to charge a broken appointment on every move (BrokenApptRequiredOnMove)"); return false; }
                if (!moveResume && Convert.ToString(OwnLogin.Scalar(con, "SELECT ValueString FROM preference WHERE PrefName='UnscheduledListNoRecalls'")) == "1")
                {
                    // Open Dental then offers to DELETE a recall appointment instead. Its rule (Appointments.IsRecallAppointment):
                    // a recall appointment = the patient has an enabled recall scheduled that same day, of a type in
                    // RecallTypesShowingInList (when set), and the appointment holds one of that recall type's trigger procedures.
                    string types = Convert.ToString(OwnLogin.Scalar(con, "SELECT ValueString FROM preference WHERE PrefName='RecallTypesShowingInList'")) ?? "";
                    var typeList = new List<string>();
                    foreach (string t in types.Split(',')) { long n; if (long.TryParse(t.Trim(), out n)) typeList.Add(n.ToString()); }
                    string sql = "SELECT COUNT(*) FROM recall r JOIN recalltrigger g ON g.RecallTypeNum=r.RecallTypeNum"
                                 + " JOIN procedurelog p ON p.CodeNum=g.CodeNum AND p.AptNum=" + moveApt
                                 + " WHERE r.PatNum=" + bookPat + " AND r.IsDisabled=0 AND DATE(r.DateScheduled)='"
                                 + moveFrom.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture) + "'"
                                 + (typeList.Count > 0 ? " AND r.RecallTypeNum IN (" + string.Join(",", typeList.ToArray()) + ")" : "");
                    long recall = Convert.ToInt64(OwnLogin.Scalar(con, sql));
                    if (recall > 0) { Say("STOPPED: appointment " + moveApt + " is a recall appointment, and Open Dental is set to keep those off the Unscheduled List (it would offer to delete it)"); return false; }
                    Say("     Open Dental keeps recall appointments off the Unscheduled List; appointment " + moveApt + " isn't one (by Open Dental's own rule), so it can go");
                }
                long others = Convert.ToInt64(OwnLogin.Scalar(con, "SELECT COUNT(*) FROM appointment WHERE PatNum=" + bookPat + " AND AptStatus=3 AND AptNum<>" + moveApt));
                if (others > 0) { Say("STOPPED: " + bookName + " already has " + others + " appointment(s) on the Unscheduled List; Open Dental would ask which one"); return false; }
            }
            if (!moveResume && moveFrom.Date < DateTime.Today.AddDays(-MaxBack)) { Say("STOPPED: appointment " + moveApt + " is more than " + MaxBack + " days in the past (" + moveFrom.ToString("MMM d", CultureInfo.InvariantCulture) + ")"); return false; }
            if ((moveFrom.Date - DateTime.Today).Days > MaxDays || !DayInReach(moveTo, DateTime.Today))
            { Say("STOPPED: both days must be from " + MaxBack + " days ago up to " + MaxDays + " days ahead"); return false; }

            Day to = Day.Read(moveTo.Date);
            markDay = to;
            if (to.MinutesPerIncrement <= 0 || (moveTo.Hour * 60 + moveTo.Minute) % to.MinutesPerIncrement != 0)
            { Say("STOPPED: the new time must be on Open Dental's " + to.MinutesPerIncrement + "-minute steps"); return false; }
            if (moveResume && toChairName == null) { Say("STOPPED: appointment " + moveApt + " is on the Unscheduled List: say which chair it goes to"); return false; }
            if (wantPattern != "") moveMinutes = Rows(wantPattern, to.MinutesPerIncrement).Length * to.MinutesPerIncrement;
            moveToChair = moveFromChair;
            if (toChairName != null)
            {
                moveToChair = ChairFrom(to, toChairName);
                if (moveToChair < 0) { Say("STOPPED: there's no chair called \"" + toChairName + "\""); return false; }
            }
            moveSame = !moveResume && moveTo == moveFrom && moveToChair == moveFromChair;
            if (!moveResume && !to.ChairName.ContainsKey(moveFromChair)) { Say("STOPPED: the appointment's chair isn't shown in Open Dental"); return false; }
            int s = moveTo.Hour * 60 + moveTo.Minute;
            foreach (int[] b in (bookDouble ? to.BlockedByChair : to.BusyByChair)[moveToChair])
            {
                bool itself = !moveResume && moveTo.Date == moveFrom.Date && moveToChair == moveFromChair && b[0] == moveFrom.Hour * 60 + moveFrom.Minute;
                if (!itself && b[0] < s + moveMinutes && s < b[1])
                { Say("STOPPED: " + moveTo.ToString("h:mm tt", CultureInfo.InvariantCulture) + " in " + ChairName(moveToChair) + " isn't free for " + moveMinutes + " minutes"); return false; }
            }
            Say("OK   0. Checked: appointment " + moveApt + " is " + bookName + "'s, " + (moveResume ? "on the Unscheduled List" : "scheduled " + moveFrom.ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture)
                + " in " + ChairName(moveFromChair)) + ", " + moveMinutes + " min, procedures " + (moveProcs.Count == 0 ? "none" : string.Join(", ", moveProcs.ToArray()))
                + "; Open Dental's settings allow a plain move; no other unscheduled appointment; the new spot ("
                + moveTo.ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture) + ", " + ChairName(moveToChair) + ") is free");
            return true;
        }

        // ── Pieces ──────────────────────────────────────────────────────────────
        static IntPtr ButtonCalled(IntPtr parent, string text)
        {
            foreach (IntPtr h in Children(parent, false))
                if (ClassOf(h).IndexOf("BUTTON", StringComparison.OrdinalIgnoreCase) >= 0 && IsWindowVisible(h) && ScreenText(h).Replace("&", "") == text) return h;
            return IntPtr.Zero;
        }

        // The schedule's layout for the day shown, and which view it is (the same checks as the booking).
        // Open Dental may still be drawing: looked at again until it fits, for up to 15 seconds (nothing is clicked meanwhile)
        static Grid LayoutNow(IntPtr main, Day day, out IntPtr sched, out View shown)
        {
            var w = System.Diagnostics.Stopwatch.StartNew();
            while (true)
            {
                string why;
                Grid g = LayoutOnce(main, day, out sched, out shown, out why);
                if (g != null)
                {
                    if (w.Elapsed.TotalSeconds > 1) Say("     (it fit after " + w.Elapsed.TotalSeconds.ToString("0.0", CultureInfo.InvariantCulture) + " s)");
                    Say("OK   The schedule shows view \"" + shown.Name + "\" (lines checked)");
                    return g;
                }
                if (w.Elapsed.TotalSeconds >= layoutWait) { Say(layoutNote + why); return null; }
                if (w.Elapsed.TotalSeconds < 0.5) { Say("     not fitting yet: " + why + layoutSeen); KeepForTests(main, "layout"); }
                Thread.Sleep(500);
            }
        }
        static double layoutWait = 15;
        static string layoutSeen = "";

        // Tests only (never for a real patient's job): the picture behind a problem, in results
        static void KeepForTests(IntPtr win, string name)
        {
            if (RealPatients) return;
            try
            {
                Look(win, win, delegate (Bitmap b, RECT r)
                {
                    string dir = System.IO.Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "results");
                    System.IO.Directory.CreateDirectory(dir);
                    b.Save(System.IO.Path.Combine(dir, "problem " + name + ".png"), System.Drawing.Imaging.ImageFormat.Png);
                    return 0;
                });
            }
            catch (Exception e) { Say("     (its picture couldn't be kept: " + e.GetType().Name + ")"); }
        }

        static Grid LayoutOnce(IntPtr main, Day day, out IntPtr sched, out View shown, out string why)
        {
            shown = null; layoutSeen = ""; why = "";
            IntPtr vbar, hbar;
            sched = FindSchedule(main, out vbar, out hbar);
            if (sched == IntPtr.Zero) { why = "couldn't find the schedule"; return null; }
            var vi = new SCROLLINFO(); vi.cbSize = Marshal.SizeOf(typeof(SCROLLINFO)); vi.fMask = SIF_ALL;
            var hi = new SCROLLINFO(); hi.cbSize = vi.cbSize; hi.fMask = SIF_ALL;
            if (!GetScrollInfo(vbar, SB_CTL, ref vi)) { why = "couldn't read the schedule's scroll bar"; return null; }
            bool hOn = IsWindowEnabled(hbar);
            if (hOn && !GetScrollInfo(hbar, SB_CTL, ref hi)) { why = "couldn't read the sideways scroll bar"; return null; }
            var o = new POINT(); ClientToScreen(sched, ref o);
            RECT vr, hr, wr; GetWindowRect(vbar, out vr); GetWindowRect(hbar, out hr); GetWindowRect(main, out wr);
            int w = wr.Right - wr.Left, ht = wr.Bottom - wr.Top, dx = o.X - wr.Left, dy = o.Y - wr.Top;
            layoutSeen = " [window " + w + " x " + ht + ", schedule at " + dx + "," + dy + ", header " + (vr.Top - o.Y) + ", hour " + vi.nPage + ", scroll " + vi.nPos + ", bars " + (vr.Bottom - vr.Top) + "/" + (hr.Right - hr.Left) + ", way " + shotWay + "]";
            var matching = new List<View>(); var grids = new List<Grid>(); var keys = new List<string>();
            using (var bmp = new Bitmap(w, ht))
            {
                Shoot(main, bmp);
                Func<int, int, int> lum = delegate (int x, int y)
                {
                    int px = x + dx, py = y + dy;
                    if (px < 0 || py < 0 || px >= w || py >= ht) return 255;
                    Color c = bmp.GetPixel(px, py);
                    return (c.R * 299 + c.G * 587 + c.B * 114) / 1000;
                };
                foreach (View v in day.Views)
                {
                    var g = new Grid();
                    g.Header = vr.Top - o.Y; g.PixelsPerHour = vi.nPage; g.VScroll = vi.nPos; g.VisibleHeight = vr.Bottom - vr.Top;
                    g.Left = hr.Left - o.X - 1; g.VisibleWidth = hr.Right - hr.Left; g.SidewaysScroll = hOn; g.HScroll = hOn ? hi.nPos : 0;
                    g.WidthOpMinimum = v.WidthOpMinimum; g.Chairs = v.Chairs.Count; g.MinutesPerIncrement = day.MinutesPerIncrement;
                    g.RowsPerIncrement = v.RowsPerIncrement; g.PictureRight = wr.Right - o.X; g.Now = DateTime.Now.TimeOfDay;
                    if (g.Problem() != null) continue;
                    string detail;
                    int[] lines = g.CheckLines(lum, out detail);
                    layoutSeen += " " + v.Name + " " + string.Join(",", Array.ConvertAll(lines, delegate (int n) { return n.ToString(); }));
                    if (lines[1] >= 2 && lines[0] == lines[1] && lines[2] == lines[3] && lines[4] == 0 && (lines[3] >= 1 || v.Chairs.Count == 1))
                    { matching.Add(v); grids.Add(g); if (!keys.Contains(v.Key)) keys.Add(v.Key); }
                }
            }
            if (keys.Count != 1) { why = keys.Count == 0 ? "no view lines up with the schedule" : "more than one view fits the schedule"; return null; }
            shown = matching[0];
            return grids[0];
        }

        // Where a time and chair are on the schedule (the middle of its first row), or null if not fully in view.
        static int[] PointFor(Grid g, View v, DateTime t, long chair, int minutes)
        {
            int i = v.Chairs.IndexOf(chair);
            if (i < 0) { Say("STOPPED: " + ChairName(chair) + " isn't in the view shown"); return null; }
            TimeSpan ts = t.TimeOfDay;
            float top = g.Y(ts), bottom = g.Y(ts.Add(TimeSpan.FromMinutes(Math.Min(minutes, 30))));
            float left = g.ChairLeft(i), right = g.ChairLeft(i + 1);
            if (top < g.Header || bottom > g.Header + g.VisibleHeight || left < g.Left || right > Math.Min(g.Left + g.VisibleWidth + 1, g.PictureRight))
            { Say("STOPPED: " + t.ToString("h:mm tt", CultureInfo.InvariantCulture) + " in " + ChairName(chair) + " isn't fully on screen"); return null; }
            int x = (int)Math.Round(left + g.ColumnWidth / 2), y = (int)Math.Round(top + g.RowHeight / 2);
            if (g.TimeAt(y) != TimeSpan.FromMinutes((int)ts.TotalMinutes / g.MinutesPerIncrement * g.MinutesPerIncrement) || g.ChairAt(x) != i)
            { Say("STOPPED: the spot didn't read back as " + t.ToString("h:mm tt", CultureInfo.InvariantCulture) + " in " + ChairName(chair)); return null; }
            return new[] { x, y };
        }

        // Where to click the appointment itself (moveApt). Alone in its time: the middle of its chair. When others share it, Open
        // Dental draws them side by side, and the middle can be somebody else's: each place it can be is clicked (which only
        // selects) until Open Dental's own title names this patient. Not found, or it can't be told apart: stop, nothing changed.
        static int[] PointOf(IntPtr main, IntPtr sched, Grid g, View v, Day day, DateTime start, long chair, int minutes)
        {
            int[] p = PointFor(g, v, start, chair, minutes);
            if (p == null) return null;
            int others = 0;
            using (IDbConnection con = OwnLogin.OpenDatabase())
            {
                object[] me = OwnLogin.Rows(con, "SELECT LName, FName FROM patient WHERE PatNum=" + bookPat)[0];
                foreach (object[] r in OwnLogin.Rows(con, "SELECT a.PatNum, p.LName, p.FName, a.AptDateTime, CHAR_LENGTH(a.Pattern) FROM appointment a JOIN patient p ON p.PatNum=a.PatNum WHERE a.AptDateTime>='"
                                                          + start.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture) + "' AND a.AptDateTime<'" + start.Date.AddDays(1).ToString("yyyy-MM-dd", CultureInfo.InvariantCulture)
                                                          + "' AND a.Op=" + chair + " AND a.AptNum<>" + moveApt + " AND a.AptStatus IN (1,2,4,5,7,8)"))
                {
                    DateTime s = Convert.ToDateTime(r[3]), e = s.AddMinutes(Math.Max(5, Convert.ToInt32(r[4]) * 5));
                    if (s >= start.AddMinutes(minutes) || start >= e) continue;
                    others++;
                    if (Convert.ToInt64(r[0]) == bookPat || (Convert.ToString(r[1]) == Convert.ToString(me[0]) && Convert.ToString(r[2]) == Convert.ToString(me[1])))
                    { Say("STOPPED: two appointments of the same patient (or of the same name) share that time and chair; they can't be told apart"); return null; }
                }
            }
            if (others == 0) return p;
            Say("     " + others + " other appointment(s) share its time in " + ChairName(chair) + ": Open Dental draws them side by side");
            IntPtr scroll, list = FindConfirmList(main, out scroll);
            if (list == IntPtr.Zero) { Say("STOPPED: the Confirmation Status list wasn't found"); return null; }
            RECT lr; GetWindowRect(list, out lr);
            int bar = 0;
            if (scroll != IntPtr.Zero) { RECT sr; GetWindowRect(scroll, out sr); bar = sr.Right - sr.Left; }
            foreach (int x in g.SharedX(v.Chairs.IndexOf(chair), others))
            {
                ClearSelection(sched, g, v, day);
                if (!Until(3, delegate () { return !HasInk(main, lr, bar + 4); })) continue;      // greyed out: nothing selected
                IntPtr at = Pos(x, p[1]);
                PostMessage(sched, WM_MOUSEMOVE, IntPtr.Zero, at);
                PostMessage(sched, WM_LBUTTONDOWN, new IntPtr(1), at);
                PostMessage(sched, WM_LBUTTONUP, IntPtr.Zero, at);
                if (!Until(3, delegate () { return HasInk(main, lr, bar + 4); })) continue;       // an empty spot
                if (!Until(1.5, delegate () { return NamesPatient(FullTitle(main), bookLF); })) continue;      // somebody else's
                Say("OK   It's the one at (" + x + ", " + p[1] + "): Open Dental's title names the patient");
                return new[] { x, p[1] };
            }
            Say("STOPPED: the appointment wasn't found among the ones that share its time");
            return null;
        }

        // "Open Dental {Admin} - raul, yasmani - 89 - ...": the patient of the selected appointment
        public static bool NamesPatient(string title, string nameLF)
        {
            return nameLF.Trim() != "" && (title + " - ").IndexOf(" - " + nameLF.Trim() + " - ", StringComparison.Ordinal) >= 0;
        }

        // Clears the selection with one click on an empty spot (selects nothing, changes nothing). Open Dental turns its
        // buttons on only when a DIFFERENT appointment gets selected (contrApptPanel_SelectedApptChanged: AptNumNew !=
        // AptNumOld); on the kept copy the job before may have left this same appointment selected.
        static void ClearSelection(IntPtr sched, Grid g, View v, Day day)
        {
            int chair, start, step = Math.Max(5, g.MinutesPerIncrement);
            int from = (int)Math.Ceiling(g.VScroll * 60.0 / g.PixelsPerHour / step) * step;      // the first time on screen
            if (!g.FindFree(day.Busy(v), step, from, step, out chair, out start))
            { Say("--   No empty spot on screen to clear the selection first"); return; }
            int[] e = PointFor(g, v, day.Date.AddMinutes(start), v.Chairs[chair], step);
            if (e == null) return;
            IntPtr at = Pos(e[0], e[1]);
            PostMessage(sched, WM_MOUSEMOVE, IntPtr.Zero, at);
            PostMessage(sched, WM_LBUTTONDOWN, new IntPtr(1), at);
            PostMessage(sched, WM_LBUTTONUP, IntPtr.Zero, at);
            Thread.Sleep(400);
            Say("     cleared the selection first (one click on the empty " + day.Date.AddMinutes(start).ToString("h:mm tt", CultureInfo.InvariantCulture) + " in " + ChairName(v.Chairs[chair]) + ")");
        }

        static IntPtr WaitNew(List<IntPtr> known, int seconds)
        {
            var watch = System.Diagnostics.Stopwatch.StartNew();
            while (watch.Elapsed.TotalSeconds < seconds)
            {
                Thread.Sleep(100);
                foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid)) if (!known.Contains(h)) { Settle(h); known.Add(h); return h; }
            }
            return IntPtr.Zero;
        }

        static bool Gone(IntPtr h, int seconds)
        {
            var watch = System.Diagnostics.Stopwatch.StartNew();
            while (watch.Elapsed.TotalSeconds < seconds) { if (!TopWindows(currentDesk, (uint)currentPid).Contains(h)) return true; Thread.Sleep(100); }
            return false;
        }

        // An Open Dental question (a standard message box): its words must contain `expect`, then `answer` is pressed.
        // Anything else: No or Cancel is pressed, and false comes back.
        static bool Answer(IntPtr box, string expect, string answer)
        {
            var words = new StringBuilder();
            foreach (IntPtr h in Children(box, false)) if (ClassOf(h).IndexOf("STATIC", StringComparison.OrdinalIgnoreCase) >= 0) words.Append(ScreenText(h) + " ");
            string text = words.ToString().Trim();
            if (text.IndexOf(expect, StringComparison.OrdinalIgnoreCase) >= 0)
            {
                IntPtr b = ButtonCalled(box, answer);
                if (b == IntPtr.Zero) { Say("STOPPED: Open Dental asked \"" + text + "\" but there's no " + answer + " button"); return false; }
                PostMessage(b, BM_CLICK, IntPtr.Zero, IntPtr.Zero);
                Say("OK   Open Dental asked \"" + text + "\": " + answer);
                return Gone(box, 8);
            }
            IntPtr safe = ButtonCalled(box, "No");
            if (safe == IntPtr.Zero) safe = ButtonCalled(box, "Cancel");
            if (safe == IntPtr.Zero) safe = ButtonCalled(box, "OK");
            if (safe != IntPtr.Zero) PostMessage(safe, BM_CLICK, IntPtr.Zero, IntPtr.Zero); else PostMessage(box, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
            Say("STOPPED: Open Dental asked something unexpected: \"" + text + "\" (answered " + (safe == IntPtr.Zero ? "by closing it" : ScreenText(safe)) + ")");
            return false;
        }

        static string AptNow(out int status)
        {
            status = -1;
            using (IDbConnection con = OwnLogin.OpenDatabase())
            {
                List<object[]> r = OwnLogin.Rows(con, "SELECT AptDateTime, Op, AptStatus FROM appointment WHERE AptNum=" + moveApt);
                if (r.Count == 0) return "gone";
                status = Convert.ToInt32(r[0][2]);
                return Convert.ToDateTime(r[0][0]).ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture) + ", " + ChairName(Convert.ToInt64(r[0][1])) + ", status " + status;
            }
        }

        static void CloseOurs(List<IntPtr> start, IntPtr main)
        {
            foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid))
                if (h != main && !start.Contains(h)) { PostMessage(h, WM_CLOSE, IntPtr.Zero, IntPtr.Zero); Gone(h, 3); }
        }

        // Open Dental sets an appointment that comes off the Unscheduled List back to the first confirmation status
        // (FormApptEdit). A move isn't a new appointment: the status it had is set again, as ui-confirm does.
        static int KeepConfirmation(IntPtr main)
        {
            long now;
            using (IDbConnection con = OwnLogin.OpenDatabase())
                now = Convert.ToInt64(OwnLogin.Scalar(con, "SELECT Confirmed FROM appointment WHERE AptNum=" + moveApt));
            if (now == moveConfirmed) { Say("OK   4. Its confirmation is still \"" + DefName(now) + "\""); return 0; }
            Say("");
            Say("== Step 3: Open Dental set its confirmation back to \"" + DefName(now) + "\"; setting \"" + DefName(moveConfirmed) + "\" again");
            confirmWanted = DefName(moveConfirmed);
            confirmById = moveConfirmed;
            bool ok = ConfirmChecks() && ConfirmOnDesktop(main) == 0;
            if (!ok) Say("ATTENTION: appointment " + moveApt + " was moved, but its confirmation shows \"" + DefName(now) + "\" instead of \"" + confirmWanted + "\"");
            return ok ? 0 : 1;
        }

        // Only the length: Edit Appointment opened from the schedule, the time bar, Save
        static int ResizeOnDesktop(IntPtr main, List<IntPtr> start, List<IntPtr> known)
        {
            Say("");
            Say("== The same time and chair: only its length changes, " + moveMinutesNow + " to " + moveMinutes + " minutes");
            if (!GoToDay(main, moveFrom.Date)) return 1;
            markDay = Day.Read(moveFrom.Date);
            IntPtr sched; View view;
            Grid g = Show(main, markDay, moveFrom, moveFromChair, moveMinutesNow, out sched, out view);
            if (g == null) return 1;
            int[] p = PointOf(main, sched, g, view, markDay, moveFrom, moveFromChair, moveMinutesNow);
            if (p == null) return 1;
            IntPtr at = Pos(p[0], p[1]);
            PostMessage(sched, WM_MOUSEMOVE, IntPtr.Zero, at);
            PostMessage(sched, WM_LBUTTONDOWN, new IntPtr(1), at);
            PostMessage(sched, WM_LBUTTONUP, IntPtr.Zero, at);
            PostMessage(sched, WM_LBUTTONDBLCLK, new IntPtr(1), at);
            PostMessage(sched, WM_LBUTTONUP, IntPtr.Zero, at);
            IntPtr edit = WaitNew(known, 15);
            string title = edit == IntPtr.Zero ? "" : FullTitle(edit);
            if (!IsEditFor(title) || !HasDate(title, moveFrom) || !HasTime(title, moveFrom)) { Say("STOPPED: \"" + title + "\" opened, not " + bookName + "'s Edit Appointment"); return 1; }
            Say("OK   1. \"" + title + "\" opened");
            if (!SetLength(edit)) return 1;                   // closed as Cancel: nothing changed
            IntPtr save = ButtonCalled(edit, "Save");
            if (save == IntPtr.Zero) { Say("STOPPED: no Save button"); return 1; }
            PressButton(save);
            Say("OK   2. Pressed Save");
            if (!Gone(edit, 10))
            {
                IntPtr q = WaitNew(known, 3);
                if (q != IntPtr.Zero) Answer(q, "\u0001never\u0001", "OK");
                Say("STOPPED: Edit Appointment stayed open after Save");
                return 1;
            }
            AnythingMore(main, known, 8);
            using (IDbConnection con = OwnLogin.OpenDatabase())
            {
                List<object[]> r = OwnLogin.Rows(con, "SELECT PatNum, AptDateTime, Op, AptStatus, CHAR_LENGTH(Pattern), Confirmed FROM appointment WHERE AptNum=" + moveApt);
                bool right = r.Count == 1 && Convert.ToInt64(r[0][0]) == bookPat && Convert.ToDateTime(r[0][1]) == moveFrom && Convert.ToInt64(r[0][2]) == moveFromChair
                             && Convert.ToInt32(r[0][3]) == 1 && Convert.ToInt32(r[0][4]) * 5 == moveMinutes && Convert.ToInt64(r[0][5]) == moveConfirmed;
                Say((right ? "OK   3. LENGTH CHANGED and read back: " : "FAILED 3. Not what was asked: ") + "appointment " + moveApt + (r.Count == 0 ? " is gone" : ", "
                    + Convert.ToDateTime(r[0][1]).ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture) + ", " + ChairName(Convert.ToInt64(r[0][2])) + ", status " + r[0][3] + ", "
                    + Convert.ToInt32(r[0][4]) * 5 + " min, \"" + DefName(Convert.ToInt64(r[0][5])) + "\""));
                return right ? 0 : 1;
            }
        }

        // ── The move ────────────────────────────────────────────────────────────
        static int MoveOnDesktop(IntPtr main)
        {
            var start = new List<IntPtr>(TopWindows(currentDesk, (uint)currentPid));
            var known = new List<IntPtr>(start);
            probeKnown = known;
            int apts0 = AppointmentsNow()[0];
            int maxApt0 = AppointmentsNow()[1];
            bool unscheduled = moveResume, lengthOk = true;
            try
            {
                if (moveSame) return ResizeOnDesktop(main, start, known);
                IntPtr sched; View view; Grid g; int[] p; IntPtr at; int st = -1;
                if (!moveResume)
                {
                // 1. To the appointment's day; right-click it; "Send to Unscheduled List"; OK
                Say("");
                Say("== Step 1: send appointment " + moveApt + " to the Unscheduled List");
                if (!GoToDay(main, moveFrom.Date)) return 1;
                Day fromDay = Day.Read(moveFrom.Date);
                markDay = fromDay;
                g = Show(main, fromDay, moveFrom, moveFromChair, moveMinutes, out sched, out view);
                if (g == null) return 1;
                p = PointOf(main, sched, g, view, fromDay, moveFrom, moveFromChair, moveMinutesNow);
                if (p == null) return 1;
                if (g.TimeAt(p[1]) != TimeSpan.FromMinutes(moveFrom.Hour * 60 + moveFrom.Minute)) { Say("STOPPED: the click point isn't on the appointment's start"); return 1; }
                at = Pos(p[0], p[1]);
                PostMessage(sched, WM_MOUSEMOVE, IntPtr.Zero, at);
                PostMessage(sched, WM_RBUTTONDOWN, new IntPtr(2), at);
                PostMessage(sched, WM_RBUTTONUP, IntPtr.Zero, at);
                Say("OK  1a. Right-clicked the appointment at (" + p[0] + ", " + p[1] + ")");
                IntPtr menu = WaitNew(known, 8);
                if (menu == IntPtr.Zero) { Say("STOPPED: Open Dental's menu didn't open"); return 1; }
                RECT mr; GetWindowRect(menu, out mr);
                Say("     opened: \"" + WindowText(menu) + "\" (" + ClassOf(menu) + "), " + (mr.Right - mr.Left) + " x " + (mr.Bottom - mr.Top));
                // Open Dental's menu order (ControlAppt.InitializeOnStartup): Copy to Pinboard, a line, Send to Unscheduled
                // List. By keys: this menu never answered the screen-reader way. The question after it must name exactly this.
                PostKey(menu, 0x28);
                Thread.Sleep(300);
                PostKey(menu, 0x28);
                Thread.Sleep(300);
                PostKey(menu, 0x0D);
                Say("OK  1b. Chose \"Send to Unscheduled List\" (keys: Down, Down, Enter)");
                IntPtr q1 = WaitNew(known, 8);
                if (q1 == IntPtr.Zero) { Say("STOPPED: Open Dental didn't ask to confirm"); return 1; }
                if (!Answer(q1, "Send Appointment to Unscheduled List", "OK")) return 1;
                Until(8, delegate () { AptNow(out st); return st == 3; });
                if (st == 3) unscheduled = true;
                IntPtr more = AnythingMore(main, known, 8);
                string now = AptNow(out st);
                if (more != IntPtr.Zero) { known.Add(more); Say("STOPPED: \"" + WindowText(more) + "\" opened after the Unscheduled List question"); return 1; }
                if (st != 3) { Say("STOPPED: after OK the appointment is: " + now + " (not on the Unscheduled List)"); return 1; }
                Say("OK  1c. In the database: appointment " + moveApt + " is on the Unscheduled List (status 3), same number");
                }
                else Say("OK   It's on the Unscheduled List already (a move that stopped): only the second half is left");

                // 2. To the new day; double-click the new spot; the patient; Create New Appt; "use existing" Yes; Save
                Say("");
                Say("== Step 2: put it on " + moveTo.ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture) + " in " + ChairName(moveToChair));
                if (!GoToDay(main, moveTo.Date)) return 1;
                Day toDay = Day.Read(moveTo.Date);
                markDay = toDay;
                g = Show(main, toDay, moveTo, moveToChair, moveMinutes, out sched, out view);
                if (g == null) return 1;
                p = PointFor(g, view, moveTo, moveToChair, moveMinutes);
                if (p == null) return 1;
                if (bookDouble) p[0] = g.NewSpotX(view.Chairs.IndexOf(moveToChair));      // another one can be there already
                at = Pos(p[0], p[1]);
                PostMessage(sched, WM_MOUSEMOVE, IntPtr.Zero, at);
                PostMessage(sched, WM_LBUTTONDOWN, new IntPtr(1), at);
                PostMessage(sched, WM_LBUTTONUP, IntPtr.Zero, at);
                PostMessage(sched, WM_LBUTTONDBLCLK, new IntPtr(1), at);
                PostMessage(sched, WM_LBUTTONUP, IntPtr.Zero, at);
                Say("OK  2a. Double-clicked the new spot at (" + p[0] + ", " + p[1] + ")");
                IntPtr sel = WaitNew(known, 15);
                if (sel == IntPtr.Zero || WindowText(sel) != "Select Patient") { Say("STOPPED: Select Patient didn't open"); return 1; }
                if (!SelectTestPatient(sel)) return 1;
                if (!Gone(sel, 8)) { Say("STOPPED: Select Patient stayed open"); return 1; }
                // Its other appointments, or (when it has no others) straight to the question about the unscheduled one
                IntPtr other = WaitNew(known, 12), q2;
                if (other != IntPtr.Zero && ClassOf(other) == "#32770") q2 = other;
                else
                {
                    if (other == IntPtr.Zero || !IsAppointmentsFor(other)) { Say("STOPPED: \"Appointments for " + bookLF + "\" didn't open" + (other == IntPtr.Zero ? "" : " (\"" + WindowText(other) + "\" did)")); return 1; }
                    Say("OK  2b. \"" + WindowText(other) + "\" opened");
                    IntPtr create = ButtonCalled(other, "Create New Appt");
                    if (create == IntPtr.Zero) { Say("STOPPED: no Create New Appt button"); return 1; }
                    PressButton(create);
                    Say("OK  2c. Pressed Create New Appt");
                    q2 = WaitNew(known, 10);
                }
                if (q2 == IntPtr.Zero) { Say("STOPPED: Open Dental didn't offer the unscheduled appointment"); return 1; }
                if (!Answer(q2, "would you like to use an existing unscheduled appointment", "Yes")) return 1;
                IntPtr edit = WaitNew(known, 12);
                if (edit == IntPtr.Zero) { Say("STOPPED: Edit Appointment didn't open"); return 1; }
                var tb = new StringBuilder(512); GetWindowText(edit, tb, tb.Capacity);
                string title = tb.ToString();
                if (!IsEditFor(title)) { Say("STOPPED: the window is \"" + title + "\", not " + bookName + "'s Edit Appointment"); return 1; }
                Say("OK  2d. \"" + title + "\" opened");
                lengthOk = SetLength(edit);        // even if not: the appointment must get back on the schedule
                IntPtr save = ButtonCalled(edit, "Save");
                if (save == IntPtr.Zero) { Say("STOPPED: no Save button"); return 1; }
                PressButton(save);
                Say("OK  2e. Pressed Save");
                if (!Gone(edit, 10))
                {
                    IntPtr q3 = WaitNew(known, 3);
                    if (q3 != IntPtr.Zero) Answer(q3, "\u0001never\u0001", "OK");
                    Say("STOPPED: Edit Appointment stayed open after Save");
                    return 1;
                }
                AnythingMore(main, known, 8);
                Until(8, delegate () { AptNow(out st); return st == 1; });

                // 3. Read back
                Say("");
                using (IDbConnection con = OwnLogin.OpenDatabase())
                {
                    List<object[]> r = OwnLogin.Rows(con, "SELECT PatNum, AptDateTime, Op, AptStatus, CHAR_LENGTH(Pattern) FROM appointment WHERE AptNum=" + moveApt);
                    var procs = new List<string>();
                    foreach (object[] q in OwnLogin.Rows(con, "SELECT c.ProcCode FROM procedurelog p JOIN procedurecode c ON c.CodeNum=p.CodeNum WHERE p.AptNum=" + moveApt + " ORDER BY p.ProcNum"))
                        procs.Add(Convert.ToString(q[0]));
                    int apts1 = Convert.ToInt32(OwnLogin.Scalar(con, "SELECT COUNT(*) FROM appointment WHERE PatNum=" + bookPat));
                    long newer = Convert.ToInt64(OwnLogin.Scalar(con, "SELECT COUNT(*) FROM appointment WHERE PatNum=" + bookPat + " AND AptNum>" + maxApt0));
                    bool right = r.Count == 1 && Convert.ToInt64(r[0][0]) == bookPat && Convert.ToDateTime(r[0][1]) == moveTo
                                 && Convert.ToInt64(r[0][2]) == moveToChair && Convert.ToInt32(r[0][3]) == 1;
                    bool sameProcs = string.Join(",", procs.ToArray()) == string.Join(",", moveProcs.ToArray());
                    if (r.Count == 1)
                        Say((right ? "OK   3. MOVED and read back: " : "FAILED 3. Not what was asked: ") + "appointment " + moveApt + ", patient " + r[0][0] + ", "
                            + Convert.ToDateTime(r[0][1]).ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture) + ", " + ChairName(Convert.ToInt64(r[0][2]))
                            + ", status " + r[0][3] + " (1 = scheduled)");
                    Say((sameProcs ? "OK   " : "FAILED ") + "Procedures on it: " + (procs.Count == 0 ? "none" : string.Join(", ", procs.ToArray()))
                        + (sameProcs ? " (the same as before)" : " (before: " + string.Join(", ", moveProcs.ToArray()) + ")"));
                    Say((apts1 == apts0 && newer == 0 ? "OK   " : "FAILED ") + "This patient's appointments: " + apts0 + " before, " + apts1 + " after; "
                        + (newer == 0 ? "no new appointment made" : newer + " new appointment(s) made"));
                    if (right) unscheduled = false;
                    int minutes = r.Count == 1 ? Convert.ToInt32(r[0][4]) * 5 : 0;
                    lengthOk = lengthOk && minutes == moveMinutes;
                    Say((lengthOk ? "OK   " : "FAILED ") + "Its length: " + minutes + " min" + (lengthOk ? (wantPattern == "" ? " (the same as before)" : " (was " + moveMinutesNow + ")") : " (wanted " + moveMinutes + ")"));
                    if (!(right && sameProcs && apts1 == apts0 && newer == 0)) return 1;
                }
                int kept = KeepConfirmation(main);
                return lengthOk ? kept : 1;
            }
            catch (Exception e) { Say("FAILED: " + e.GetType().Name + ": " + e.Message); return 1; }
            finally
            {
                CloseOurs(start, main);
                if (unscheduled)
                {
                    int st;
                    string now = AptNow(out st);
                    if (st == 3)
                        Say("ATTENTION: appointment " + moveApt + " is on the Unscheduled List now (it was " + moveFrom.ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture)
                            + " in " + ChairName(moveFromChair) + "). Nothing else changed. In Open Dental: Lists > Unscheduled List, or double-click a free spot for " + bookName
                            + " and answer Yes to \"use an existing unscheduled appointment\".");
                    else Say("     appointment " + moveApt + " now: " + now);
                }
            }
        }
    }
}
