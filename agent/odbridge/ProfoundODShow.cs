// Bringing a time and chair into view on the schedule, before anything is clicked.
//   Scrolling   Open Dental's schedule has two standard scroll bars: one line = one hour down, 50 pixels sideways.
//   The view    when the view shown isn't one that can be checked (only the providers working that day), or it doesn't have
//               the chair, Open Dental's "none" view (all chairs) is chosen in its View list, and at the end of the job the
//               view from before is put back: Open Dental remembers the view for the signed-in user.
// Everything is measured again in a new picture after each change.
using System;
using System.Collections.Generic;
using System.Data;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Threading;

namespace Profound
{
    static partial class HiddenDesktop
    {
        const uint WM_VSCROLL = 0x0115, WM_HSCROLL = 0x0114;
        static string layoutNote = "STOPPED: ";
        static long viewBefore = -1;          // the view to put back at the end (-1: nothing was changed)

        // How many hour steps bring [top, bottom] (pixels of the whole day) into a part `visible` high now showing from `scroll`:
        // negative = up. 0 = it's in view.
        public static int HourSteps(double top, double bottom, int scroll, int visible, int hour)
        {
            if (top < scroll) return -(int)Math.Ceiling((scroll - top) / hour);
            if (bottom > scroll + visible) return (int)Math.Ceiling((bottom - scroll - visible) / hour);
            return 0;
        }

        // The same sideways, in steps of 50 pixels
        public static int SideSteps(double left, double right, int scroll, int visible)
        {
            if (left < scroll) return -(int)Math.Ceiling((scroll - left) / 50);
            if (right > scroll + visible + 1) return (int)Math.Ceiling((right - scroll - visible - 1) / 50);
            return 0;
        }

        static int ScrollAt(IntPtr bar)
        {
            var i = new SCROLLINFO(); i.cbSize = Marshal.SizeOf(typeof(SCROLLINFO)); i.fMask = SIF_ALL;
            return GetScrollInfo(bar, SB_CTL, ref i) ? i.nPos : -1;
        }

        static bool Scroll(IntPtr sched, IntPtr bar, uint msg, int steps)
        {
            for (int k = 0; k < Math.Abs(steps); k++)
            {
                int was = ScrollAt(bar);
                PostMessage(sched, msg, new IntPtr(steps > 0 ? 1 : 0), bar);       // SB_LINEDOWN / SB_LINEUP
                PostMessage(sched, msg, new IntPtr(8), bar);                       // SB_ENDSCROLL
                if (!Until(3, delegate () { return ScrollAt(bar) != was; })) return false;
            }
            return true;
        }

        // The view now remembered for this user (what Open Dental showed last), 0 = none
        static long ViewNow(IDbConnection con)
        {
            string user = OdUser.Name();
            object v = user == "" ? null : OwnLogin.Scalar(con, "SELECT v.ApptViewNum FROM userodapptview v JOIN userod u ON u.UserNum=v.UserNum WHERE v.ClinicNum=0 AND u.UserName=" + Quote(user) + " LIMIT 1");
            if (v == null || v == DBNull.Value) v = OwnLogin.Scalar(con, "SELECT ApptViewNum FROM computerpref WHERE ComputerName=" + Quote(Environment.MachineName) + " LIMIT 1");
            return v == null || v == DBNull.Value ? 0 : Convert.ToInt64(v);
        }

        static bool ChooseView(IntPtr main, long view)
        {
            var order = new List<long> { 0 };                 // "none" is first
            using (IDbConnection con = OwnLogin.OpenDatabase())
                foreach (object[] r in OwnLogin.Rows(con, "SELECT ApptViewNum FROM apptview WHERE ClinicNum=0 ORDER BY ItemOrder")) order.Add(Convert.ToInt64(r[0]));
            int at = order.IndexOf(view);
            if (at < 0) return false;
            IntPtr combo = PartWindow(main, "comboView");
            if (combo == IntPtr.Zero) { Say("--   Open Dental's View list wasn't found"); return false; }
            Pick(combo, order.Count, at);
            bool ok = Until(8, delegate () { using (IDbConnection con = OwnLogin.OpenDatabase()) return ViewNow(con) == view; });
            Answers(main);
            return ok;
        }

        // One of Open Dental's own drop-downs: wheel up past the top, then Down to the wanted line
        static void Pick(IntPtr combo, int count, int at)
        {
            RECT cr; GetWindowRect(combo, out cr);
            for (int i = 0; i <= count; i++)
                PostMessage(combo, WM_MOUSEWHEEL, new IntPtr(120 << 16), new IntPtr(((cr.Top + 5) << 16) | ((cr.Left + 5) & 0xFFFF)));
            uint scan = MapVirtualKey(0x28, 0);
            for (int i = 0; i < at; i++)
            {
                PostMessage(combo, WM_KEYDOWN, new IntPtr(0x28), new IntPtr((int)(1 | (scan << 16) | (1 << 24))));
                PostMessage(combo, WM_KEYUP, new IntPtr(0x28), new IntPtr(unchecked((int)(0xC0000001u | (scan << 16) | (1 << 24)))));
            }
        }

        // Tests: begin on this view (--start-view "Hyg"), as a clinic's computer may show it
        public static string StartView = "";
        static bool TestView(IntPtr main, out long real)
        {
            object num;
            using (IDbConnection con = OwnLogin.OpenDatabase())
            {
                real = ViewNow(con);
                num = OwnLogin.Scalar(con, "SELECT ApptViewNum FROM apptview WHERE ClinicNum=0 AND Description=" + Quote(StartView) + " LIMIT 1");
            }
            if (num == null) { Say("STOPPED: there's no view \"" + StartView + "\""); return false; }
            bool ok = ChooseView(main, Convert.ToInt64(num));
            Say((ok ? "OK   " : "STOPPED: ") + "test: the job begins on the view \"" + StartView + "\"");
            return ok;
        }

        // Tests: only go to a day and check the lines
        static bool dayMode;
        public static int DayLook(string folder, string args, DateTime day)
        {
            startArgs = args; markMode = true; dayMode = true;
            reportName = "Profound Open Dental day";
            markDay = Day.Read(day);
            return Run(folder);
        }

        static bool AllChairs(IntPtr main)
        {
            if (viewBefore >= 0) return false;                // already done once
            long was;
            using (IDbConnection con = OwnLogin.OpenDatabase()) was = ViewNow(con);
            if (was == 0) return false;
            Say("     switching Open Dental's view to all chairs for this job");
            viewBefore = was;
            return ChooseView(main, 0);
        }

        // At the end of every job
        static void ViewBack(IntPtr main)
        {
            if (viewBefore < 0) return;
            long v = viewBefore;
            viewBefore = -1;
            try { Say(ChooseView(main, v) ? "OK   Open Dental's own view is back" : "ATTENTION: Open Dental's view stayed on all chairs"); }
            catch (Exception e) { Say("ATTENTION: Open Dental's view stayed on all chairs (" + e.GetType().Name + ")"); }
        }

        // The layout with this time and chair fully in view, or null (and said why)
        static Grid Show(IntPtr main, Day day, DateTime t, long chair, int minutes, out IntPtr sched, out View view)
        {
            layoutNote = viewBefore < 0 ? "--   " : "STOPPED: ";
            layoutWait = 6;                                   // then the view with all chairs is tried
            Grid g = LayoutNow(main, day, out sched, out view);
            layoutWait = 15;
            layoutNote = "STOPPED: ";
            if ((g == null || !view.Chairs.Contains(chair)) && AllChairs(main)) g = LayoutNow(main, day, out sched, out view);
            if (g == null) { Say("STOPPED: the schedule couldn't be checked"); return null; }
            int i = view.Chairs.IndexOf(chair);
            if (i < 0) return g;                              // PointFor says so
            double top = t.TimeOfDay.TotalHours * g.PixelsPerHour, bottom = top + Math.Min(minutes, 30) / 60.0 * g.PixelsPerHour;
            int down = HourSteps(top, bottom, g.VScroll, g.VisibleHeight, g.PixelsPerHour);
            int side = g.SidewaysScroll ? SideSteps(i * g.ColumnWidth, (i + 1) * g.ColumnWidth, g.HScroll, Math.Min(g.VisibleWidth, g.PictureRight - g.Left)) : 0;
            if (down == 0 && side == 0) return g;
            IntPtr v, h;
            FindSchedule(main, out v, out h);
            bool ok = Scroll(sched, v, WM_VSCROLL, down) && Scroll(sched, h, WM_HSCROLL, side);
            Answers(main);
            Say((ok ? "OK   " : "--   ") + "Scrolled the schedule" + (down == 0 ? "" : " " + Math.Abs(down) + " hour(s) " + (down > 0 ? "down" : "up")) + (side == 0 ? "" : " and sideways"));
            return LayoutNow(main, day, out sched, out view);
        }
    }
}
