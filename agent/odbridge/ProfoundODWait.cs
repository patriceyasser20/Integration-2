// Waiting for what really happened instead of for time to pass (Patrice, Dec 22: "fix the speed").
//   Until(seconds, check)    the check itself, asked again and again; false when it never came true
//   Settle(window)           a window that just opened: it answers, and its title and parts stopped changing
//   AnythingMore(main, ...)  after a Save: the next window Open Dental opens, or none once its main window is usable
//                            again (Open Dental turns its main window off while any of its dialogs is open)
//   GoToDay(main, day)       week and day arrows, each press checked on Open Dental's own day label
// Every step still ends with its database read-back, so a wait that ends early can only stop a step, not pass it.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text.RegularExpressions;
using System.Threading;

namespace Profound
{
    public static partial class HiddenDesktop
    {
        public static bool Details;      // --details: describe and picture every window that opens (as the first tests did)

        static bool Until(double seconds, Func<bool> check)
        {
            var w = System.Diagnostics.Stopwatch.StartNew();
            while (true)
            {
                if (check()) return true;
                if (w.Elapsed.TotalSeconds >= seconds) return false;
                Thread.Sleep(100);
            }
        }

        static void Settle(IntPtr win)
        {
            var w = System.Diagnostics.Stopwatch.StartNew();
            string last = null;
            // The newer (WPF) windows still fill their boxes after they answer (Select Patient's last name): longer looks there
            int pause = ClassOf(win).StartsWith("HwndWrapper") ? 250 : 120;
            while (w.Elapsed.TotalSeconds < 6)
            {
                Thread.Sleep(pause);
                if (!TopWindows(currentDesk, (uint)currentPid).Contains(win)) return;     // closed again
                string now = Answers(win) ? WindowText(win) + "|" + Children(win, false).Count : null;
                if (now != null && now == last) return;
                last = now;
            }
        }

        static IntPtr AnythingMore(IntPtr main, List<IntPtr> known, double seconds)
        {
            var w = System.Diagnostics.Stopwatch.StartNew();
            int calm = 0;
            while (w.Elapsed.TotalSeconds < seconds)
            {
                bool answers = Answers(main);
                foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid))
                    if (!known.Contains(h)) { Settle(h); return h; }
                calm = answers && IsWindowEnabled(main) ? calm + 1 : 0;
                if (calm >= 5) return IntPtr.Zero;       // a full second: usable, answering, nothing new
                Thread.Sleep(200);
            }
            return IntPtr.Zero;
        }

        // ── The day shown ───────────────────────────────────────────────────────
        static DateTime shownDay = DateTime.MinValue;      // the day this job last brought up (and checked)

        // "-  Jan 1" is Jan 1, "-  Jan 12" isn't
        public static bool SaysDay(string label, DateTime day)
        {
            foreach (CultureInfo c in new[] { CultureInfo.CurrentCulture, CultureInfo.InvariantCulture })
                if (Regex.IsMatch(label, @"(?<![\p{L}\d])" + Regex.Escape(day.ToString("MMM d", c)) + @"(?!\d)", RegexOptions.IgnoreCase)) return true;
            return false;
        }

        static bool DayShows(IntPtr main, DateTime day)
        {
            foreach (IntPtr h in Children(main, false))
                if (ClassOf(h).IndexOf("STATIC", StringComparison.OrdinalIgnoreCase) >= 0 && IsWindowVisible(h) && SaysDay(ScreenText(h), day)) return true;
            return false;
        }

        // How far each press goes: weeks first, then days
        public static List<int> Presses(int days, bool hasWeek)
        {
            var list = new List<int>();
            while (hasWeek && days >= 7) { list.Add(7); days -= 7; }
            while (days > 0) { list.Add(1); days--; }
            return list;
        }

        static bool GoToDay(IntPtr main, DateTime day)
        {
            day = day.Date;
            string want = day.ToString("MMM d", CultureInfo.InvariantCulture);
            if (shownDay == day && DayShows(main, day)) { Say("OK   Open Dental shows " + want); return true; }
            IntPtr today = ButtonCalled(main, "Today");
            if (today == IntPtr.Zero) { Say("STOPPED: Open Dental's Today button isn't there"); return false; }
            if (shownDay == DateTime.MinValue || shownDay > day || !DayShows(main, shownDay))
            {
                shownDay = DateTime.MinValue;
                PressButton(today);
                if (!Until(15, delegate () { return DayShows(main, DateTime.Today); })) { Say("STOPPED: Open Dental doesn't show today after its Today button"); return false; }
                Answers(main);
                shownDay = DateTime.Today;
            }
            RECT tr; GetWindowRect(today, out tr);
            bool back = day < shownDay;                 // from today back: the same buttons, left of Today
            IntPtr next = IntPtr.Zero, week = IntPtr.Zero;
            int best = int.MaxValue, bestWeek = int.MaxValue;
            foreach (IntPtr h in Children(main, false))
            {
                if (ClassOf(h).IndexOf("BUTTON", StringComparison.OrdinalIgnoreCase) < 0 || !IsWindowVisible(h)) continue;
                RECT r; GetWindowRect(h, out r);
                int gap = back ? tr.Left - r.Right : r.Left - tr.Right;
                if (Math.Abs(r.Top - tr.Top) > 10 || gap < -2) continue;       // the same row, right of Today
                string t = ScreenText(h).Replace("&", "");
                if (t == "" && gap < best) { best = gap; next = h; }
                if (t == "W" && gap < bestWeek) { bestWeek = gap; week = h; }
            }
            List<int> presses = Presses(Math.Abs((day - shownDay).Days), week != IntPtr.Zero);
            if (presses.Contains(1) && (next == IntPtr.Zero || best > 20)) { Say("STOPPED: Open Dental's " + (back ? "day-before arrow (left" : "next-day arrow (right") + " of Today) isn't there"); return false; }
            foreach (int step in presses)
            {
                DateTime to = shownDay.AddDays(back ? -step : step);
                PressButton(step == 7 ? week : next);
                if (!Until(15, delegate () { return DayShows(main, to); }))
                { Say("STOPPED: Open Dental doesn't show " + to.ToString("MMM d", CultureInfo.InvariantCulture) + " after its " + (back ? "back-" : "next-") + (step == 7 ? "week" : "day") + " button"); shownDay = DateTime.MinValue; return false; }
                shownDay = to;
            }
            Answers(main);
            Say("OK   Open Dental shows " + want + (presses.Count == 0 ? "" : " (" + presses.Count + " press(es))"));
            return true;
        }
    }
}
