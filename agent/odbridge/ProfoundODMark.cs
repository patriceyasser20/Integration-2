// Profound: Open Dental on a hidden desktop (option 6), step 3: "ui-mark".
//
// Signs in as Profound on the hidden desktop (like ui-signin), then works out where on Open Dental's schedule a free
// half hour is, and saves a picture with that spot marked. It does NOT click, type, press or move anything, and
// changes nothing. No patient's name or details are read or written down.
//
// How the spot is worked out (Open Dental's own rules, ControlApptPanel.cs, YPosToTime and XPosToOpIdx):
//   time  = (y - header height + vertical scroll) / pixels per hour
//   chair = (x - time column - provider bars + sideways scroll) / column width
// The schedule's two scroll bars are standard Windows scroll bars, so other programs can read them:
//   the vertical one starts right under the header, its page size is one hour in pixels, its position is the scroll;
//   the sideways one starts right after the time column and the provider bars, and is exactly as wide as the chairs.
// Then the picture itself is checked: Open Dental's hour lines and chair lines must be where the rules say.
//
// C# 5, .NET 4.x, x86: built by build.cmd with Windows' own compiler, together with the other ProfoundOD*.cs files.
using System;
using System.Collections.Generic;
using System.Data;
using System.Drawing;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Automation;

namespace Profound
{
    // The schedule's layout, worked out from its scroll bars. No Windows calls in here, so it can be tested anywhere.
    public class Grid
    {
        public int Header;            // header height (chair names), pixels from the schedule's top
        public int PixelsPerHour;     // the vertical scroll bar's page size
        public int VScroll;           // the vertical scroll bar's position
        public int VisibleHeight;     // the vertical scroll bar's height
        public int Left;              // where the first chair starts (sideways scroll bar's left - 1)
        public int VisibleWidth;      // the sideways scroll bar's width
        public bool SidewaysScroll;   // the sideways scroll bar is on (chairs wider than the screen)
        public int HScroll;           // its position
        public int WidthOpMinimum;    // from the appointment view (0 for the None view)
        public int Chairs;            // how many chairs show
        public int MinutesPerIncrement;
        public int RowsPerIncrement;
        public TimeSpan? Now;         // the time on the clock: Open Dental draws a line there (on every day), in any color
        public int PictureRight = int.MaxValue;   // the window's right edge, in schedule coords (the schedule can be wider)

        public float ColumnWidth
        {
            get
            {
                if (Chairs <= 0) return 0;
                return SidewaysScroll ? WidthOpMinimum : (float)VisibleWidth / Chairs;
            }
        }

        public float RowHeight { get { return (float)PixelsPerHour / (60f / MinutesPerIncrement * RowsPerIncrement); } }

        public float Y(TimeSpan t) { return Header + (float)t.TotalHours * PixelsPerHour - VScroll; }

        public float ChairLeft(int i) { return Left + i * ColumnWidth - HScroll; }

        // Two appointments at once (Open Dental's ControlApptPanel.PlaceAppointments, HitTestAppt): it draws them side by side,
        // and keeps 3 pixels at the chair's right edge free. A double-click there is always a NEW appointment.
        public int NewSpotX(int i) { return (int)Math.Ceiling(ChairLeft(i + 1)) - 2; }

        // Where the appointment can be when `others` share its time: the middles of the halves, thirds, ... (more parts than
        // appointments happen when those overlap others again). Which one it is, only a click tells.
        public List<int> SharedX(int i, int others)
        {
            var list = new List<int>();
            for (int parts = others + 1; parts <= others + 3; parts++)
                for (int k = 0; k < parts; k++)
                {
                    int x = (int)Math.Round(ChairLeft(i) + (ColumnWidth - 3) * (k + 0.5f) / parts);
                    if (!list.Contains(x)) list.Add(x);
                }
            return list;
        }

        // Open Dental's YPosToTime, then RoundTimeDown to the increment (what a double-click books)
        public TimeSpan TimeAt(int y)
        {
            float yMain = y - Header + VScroll;
            TimeSpan t = TimeSpan.FromHours(yMain / (float)PixelsPerHour);
            int m = (int)Math.Floor(t.TotalMinutes / MinutesPerIncrement) * MinutesPerIncrement;
            return TimeSpan.FromMinutes(m);
        }

        // Open Dental's XPosToOpIdx (day view)
        public int ChairAt(int x)
        {
            int i = (int)Math.Floor((x - Left + HScroll) / ColumnWidth);
            if (i > Chairs - 1) i = Chairs - 1;
            if (i < 0) i = 0;
            return i;
        }

        public string Problem()
        {
            if (PixelsPerHour <= 0) return "the schedule's scroll bar has no page size";
            if (MinutesPerIncrement <= 0 || 60 % MinutesPerIncrement != 0) return "the time increment (" + MinutesPerIncrement + " min) doesn't divide an hour";
            if (RowsPerIncrement <= 0) return "rows per increment is " + RowsPerIncrement;
            if (Chairs <= 0) return "no chairs show";
            if (ColumnWidth < 10) return "the chairs are too narrow (" + ColumnWidth + " px)";
            if (VisibleHeight < PixelsPerHour) return "less than an hour of the schedule shows";
            return null;
        }

        // The first free spot of `minutes` that is fully on screen, from `from` on, chair by chair in screen order.
        // busy[i] = the taken times of chair i (appointments and blockouts), as start/end minutes of the day.
        public bool FindFree(List<int[]>[] busy, int minutes, int fromMinute, int step, out int chair, out int start)
        {
            chair = -1; start = -1;
            int firstVisible = (int)Math.Ceiling((VScroll / (double)PixelsPerHour) * 60);
            int lastVisible = (int)Math.Floor(((VScroll + VisibleHeight) / (double)PixelsPerHour) * 60);
            int s0 = Math.Max(fromMinute, firstVisible);
            s0 = (s0 + step - 1) / step * step;
            for (int s = s0; s + minutes <= Math.Min(lastVisible, 24 * 60); s += step)
                for (int i = 0; i < Chairs; i++)
                {
                    float l = ChairLeft(i), r = ChairLeft(i + 1);
                    if (l < Left || r > Left + VisibleWidth + 1 || r > PictureRight) continue;   // not fully in view sideways
                    bool free = true;
                    foreach (int[] b in busy[i]) if (b[0] < s + minutes && s < b[1]) { free = false; break; }
                    if (free) { chair = i; start = s; return true; }
                }
            return false;
        }

        // Every line going down the chairs area that the picture shows (in most hour rows, so appointment edges don't count)
        public List<int> LinesDown(Func<int, int, int> lum, int firstHour, int lastHour)
        {
            var found = new List<int>();
            int from = Left + 4, to = Math.Min(Left + VisibleWidth, PictureRight) - 5;
            for (int x = from; x <= to; x++)
            {
                int votes = 0, tries = 0;
                for (int h = firstHour; h <= lastHour && h <= 23; h++)
                {
                    int y = (int)Math.Round(Y(TimeSpan.FromHours(h)) + RowHeight / 2);
                    tries++;
                    if (lum(x, y) < Math.Min(lum(x - 4, y), lum(x + 4, y)) - 25) votes++;
                }
                if (tries > 0 && votes * 2 > tries && (found.Count == 0 || x - found[found.Count - 1] > 2)) found.Add(x);
            }
            return found;
        }

        // An hour's line in the time column and provider bars at the left, which appointments never cover. (Not in the chairs:
        // appointments starting on the half hour have edges there that look just like it.)
        public bool HourLine(Func<int, int, int> lum, int y)
        {
            int yes = 0, all = 0;
            for (int x = 2; x < Left - 2; x += 2)
            {
                int line = Math.Min(lum(x, y - 1), Math.Min(lum(x, y), lum(x, y + 1)));
                all++;
                if (line < Math.Max(lum(x, y - 3), lum(x, y + 3)) - 25 && line < Math.Max(lum(x, y - 4), lum(x, y + 4)) - 25) yes++;
            }
            return all >= 8 && yes * 10 >= all * 8;
        }

        // The chair edges in the row with the chairs' names, which nothing covers: { found, wanted, edges that aren't a chair's }.
        // An edge = a line, or one chair's color ending and the next one's starting, down the whole row (letters are shorter).
        public int[] HeaderEdges(Func<int, int, int> lum)
        {
            int y0 = 2, y1 = Header - 4, to = Math.Min(Left + VisibleWidth, PictureRight) - 6;
            if (y1 - y0 < 6) return new[] { 0, 1, 0 };
            var edges = new List<int>();
            var lines = new List<int>(); var all = new List<int>();        // one edge = everything seen within a few pixels
            Action close = delegate ()
            {
                if (all.Count == 0) return;
                List<int> best = lines.Count > 0 ? lines : all;
                edges.Add((best[0] + best[best.Count - 1]) / 2);
                lines.Clear(); all.Clear();
            };
            for (int x = Left + 5; x <= to; x++)
            {
                int line = 0, step = 0, rows = 0;
                for (int y = y0; y <= y1; y++)
                {
                    int a = lum(x - 4, y), m = lum(x, y), b = lum(x + 4, y);
                    rows++;
                    if ((m < a - 12 && m < b - 12) || (m > a + 12 && m > b + 12)) line++;
                    if (Math.Abs(a - b) > 12) step++;
                }
                bool isLine = line * 10 >= rows * 9;
                if (!isLine && step * 10 < rows * 9) continue;
                if (all.Count > 0 && x - all[all.Count - 1] > 4) close();
                all.Add(x);
                if (isLine) lines.Add(x);
            }
            close();
            int found = 0, wanted = 0, other = 0;
            for (int i = 1; i < Chairs; i++)
            {
                float x = ChairLeft(i);
                if (x < Left + 8 || x > to - 4) continue;
                wanted++;
                foreach (int e in edges) if (Math.Abs(e - x) <= 3) { found++; break; }
            }
            foreach (int e in edges)
            {
                bool known = false;
                for (int i = 0; i <= Chairs; i++) if (Math.Abs(ChairLeft(i) - e) <= (i == 0 ? 6 : 3)) known = true;
                if (!known) other++;
            }
            return new[] { found, wanted, other };
        }

        // Are Open Dental's own lines where the rules say? lum(x, y) = brightness 0-255 of the picture, schedule coords.
        // A line is "there" when it's clearly darker than the middle of the row or column next to it. The chairs count when
        // either the row of chair names or the schedule itself shows exactly them.
        public int[] CheckLines(Func<int, int, int> lum, out string detail)
        {
            int hoursOk = 0, hours = 0, chairsOk = 0, chairsTotal = 0;
            var sb = new StringBuilder();
            int firstHour = (int)Math.Ceiling(VScroll / (double)PixelsPerHour);
            int lastHour = (int)Math.Floor((VScroll + VisibleHeight - RowHeight) / (double)PixelsPerHour);
            for (int h = firstHour; h <= lastHour && h <= 23; h++)
            {
                int y = (int)Math.Round(Y(TimeSpan.FromHours(h)));
                if (y <= Header) continue;
                if (h % RowsPerIncrement != 0) continue;       // with several rows per increment the time column has only these
                // the clock's line lies on or right by this hour's line (it moves about once a minute): this one proves nothing now
                if (Now != null && Math.Abs(Y(Now.Value) - y) <= Math.Max(8, PixelsPerHour * 6 / 60)) continue;
                hours++;
                int line = lum(3, y), mid = lum(3, y + 4);
                bool ok = HourLine(lum, y);
                if (ok) hoursOk++; else sb.Append(" hour " + h + " (line " + line + ", row " + mid + ")");
            }
            for (int i = 1; i < Chairs; i++)
            {
                int x = (int)Math.Round(ChairLeft(i));
                if (x <= Left || x >= Left + VisibleWidth || x + ColumnWidth / 2 >= PictureRight) continue;
                chairsTotal++;
                int votes = 0, tries = 0;
                for (int h = firstHour; h <= lastHour && h <= 23; h++)
                {
                    int y = (int)Math.Round(Y(TimeSpan.FromHours(h)) + RowHeight / 2);
                    int line = Math.Min(lum(x - 1, y), Math.Min(lum(x, y), lum(x + 1, y)));
                    int mid = lum(x + (int)(ColumnWidth / 2), y);
                    tries++;
                    if (line < mid - 25) votes++;
                }
                if (tries > 0 && votes * 2 > tries) chairsOk++; else sb.Append(" chair line " + i + " (" + votes + " of " + tries + ")");
            }
            // ...and every chair line the picture has must be one of these (else the real chairs are narrower or wider)
            int unexplained = 0;
            foreach (int x in LinesDown(lum, firstHour, lastHour))
            {
                bool known = false;
                for (int i = 1; i < Chairs; i++) if (Math.Abs(ChairLeft(i) - x) <= 2) known = true;
                if (!known) { unexplained++; sb.Append(" a line at x=" + x + " that isn't a chair edge"); }
            }
            int[] names = HeaderEdges(lum);
            if (names[0] == names[1] && names[2] == 0 && names[1] == chairsTotal) { chairsOk = chairsTotal; unexplained = 0; }
            detail = sb.ToString();
            return new[] { hoursOk, hours, chairsOk, chairsTotal, unexplained };
        }
    }

    // One way the schedule can be laid out: the None view (all chairs) or one of the office's appointment views.
    public class View
    {
        public string Name;
        public List<long> Chairs = new List<long>();
        public int RowsPerIncrement = 1;
        public int WidthOpMinimum;
        public bool ThisComputer;      // the view Open Dental last used on this computer (its computerpref)
        public string Key { get { var p = new List<string>(); foreach (long c in Chairs) p.Add(c.ToString()); return string.Join(",", p.ToArray()); } }
    }

    // What the database says about today's schedule (no patient details).
    public class Day
    {
        public DateTime Date = DateTime.Today;
        public int MinutesPerIncrement;
        public Dictionary<long, string> ChairName = new Dictionary<long, string>();
        public Dictionary<long, List<int[]>> BusyByChair = new Dictionary<long, List<int[]>>();
        public Dictionary<long, List<int[]>> BlockedByChair = new Dictionary<long, List<int[]>>();      // the blockouts only
        public List<View> Views = new List<View>();
        public List<string> Skipped = new List<string>();
        public int Appointments, Blockouts;

        public List<int[]>[] Busy(View v)
        {
            var b = new List<int[]>[v.Chairs.Count];
            for (int i = 0; i < b.Length; i++) b[i] = BusyByChair.ContainsKey(v.Chairs[i]) ? BusyByChair[v.Chairs[i]] : new List<int[]>();
            return b;
        }

        public string Names(View v)
        {
            var n = new List<string>();
            foreach (long c in v.Chairs) n.Add(ChairName[c]);
            return string.Join(", ", n.ToArray());
        }

        public static Day Read() { return Read(DateTime.Today); }

        public static Day Read(DateTime date)
        {
            var d = new Day();
            d.Date = date.Date;
            using (IDbConnection con = OwnLogin.OpenDatabase())
            {
                object clinics = OwnLogin.Scalar(con, "SELECT ValueString FROM preference WHERE PrefName='EasyNoClinics'");
                if (Convert.ToString(clinics) == "0")
                    throw new Stop("This Open Dental has clinics turned on. The mark test only handles one office for now.");
                object inc = OwnLogin.Scalar(con, "SELECT ValueString FROM preference WHERE PrefName='AppointmentTimeIncrement'");
                int m;
                if (!int.TryParse(Convert.ToString(inc), out m) || m <= 0) m = 10;
                d.MinutesPerIncrement = m;

                // Chairs in Open Dental's order (ItemOrder), hidden ones left out, as ApptViewItemL.FillForApptView does
                var order = new List<long>();
                foreach (object[] r in OwnLogin.Rows(con, "SELECT OperatoryNum, OpName FROM operatory WHERE IsHidden=0 ORDER BY ItemOrder"))
                {
                    long n = Convert.ToInt64(r[0]);
                    order.Add(n);
                    d.ChairName[n] = Convert.ToString(r[1]);
                    d.BusyByChair[n] = new List<int[]>();
                    d.BlockedByChair[n] = new List<int[]>();
                }
                var none = new View { Name = "None (all chairs)" };
                none.Chairs.AddRange(order);
                d.Views.Add(none);

                long mine = 0;
                string pc = Environment.MachineName;
                bool safeName = pc.Length > 0;
                foreach (char ch in pc) if (!(char.IsLetterOrDigit(ch) || ch == '-' || ch == '_')) safeName = false;
                if (safeName)
                {
                    object v = OwnLogin.Scalar(con, "SELECT ApptViewNum FROM computerpref WHERE ComputerName='" + pc + "' LIMIT 1");
                    if (v != null && v != DBNull.Value) mine = Convert.ToInt64(v);
                }

                var items = new Dictionary<long, List<long>>();
                foreach (object[] r in OwnLogin.Rows(con, "SELECT ApptViewNum, OpNum FROM apptviewitem WHERE OpNum>0 AND IsMobile=0"))
                {
                    long view = Convert.ToInt64(r[0]);
                    if (!items.ContainsKey(view)) items[view] = new List<long>();
                    items[view].Add(Convert.ToInt64(r[1]));
                }
                foreach (object[] r in OwnLogin.Rows(con, "SELECT ApptViewNum, Description, RowsPerIncr, OnlyScheduledProvs, WidthOpMinimum FROM apptview WHERE ClinicNum=0 ORDER BY ItemOrder"))
                {
                    long num = Convert.ToInt64(r[0]);
                    string name = Convert.ToString(r[1]);
                    if (Convert.ToInt32(r[3]) != 0) { d.Skipped.Add(name + " (shows only scheduled providers' chairs, which changes by the day)"); continue; }
                    var v = new View { Name = name, RowsPerIncrement = Math.Max(1, Convert.ToInt32(r[2])), WidthOpMinimum = Convert.ToInt32(r[4]), ThisComputer = num == mine };
                    List<long> ops = items.ContainsKey(num) ? items[num] : new List<long>();
                    foreach (long c in order) if (ops.Contains(c)) v.Chairs.Add(c);      // sorted like CompareOps
                    if (v.Chairs.Count == 0) { d.Skipped.Add(name + " (no chairs)"); continue; }
                    d.Views.Add(v);
                }

                string day = d.Date.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
                string next = d.Date.AddDays(1).ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
                // Everything that sits on the schedule: scheduled, complete, ASAP, broken, patient notes (not planned/unscheduled)
                foreach (object[] r in OwnLogin.Rows(con, "SELECT Op, AptDateTime, CHAR_LENGTH(Pattern) FROM appointment WHERE AptDateTime>='" + day
                                                          + "' AND AptDateTime<'" + next + "' AND AptStatus IN (1,2,4,5,7,8)"))
                {
                    long op = Convert.ToInt64(r[0]);
                    if (!d.BusyByChair.ContainsKey(op)) continue;
                    DateTime t = Convert.ToDateTime(r[1]);
                    int s = t.Hour * 60 + t.Minute;
                    int len = Math.Max(5, Convert.ToInt32(r[2]) * 5);     // Open Dental's pattern: one letter per 5 minutes
                    d.BusyByChair[op].Add(new[] { s, s + len });
                    d.Appointments++;
                }
                foreach (object[] r in OwnLogin.Rows(con, "SELECT so.OperatoryNum, s.StartTime, s.StopTime FROM schedule s JOIN scheduleop so ON so.ScheduleNum=s.ScheduleNum"
                                                          + " WHERE s.SchedDate='" + day + "' AND s.SchedType=2"))
                {
                    long op = Convert.ToInt64(r[0]);
                    if (!d.BusyByChair.ContainsKey(op)) continue;
                    d.BusyByChair[op].Add(new[] { Minutes(r[1]), Minutes(r[2]) });
                    d.BlockedByChair[op].Add(new[] { Minutes(r[1]), Minutes(r[2]) });
                    d.Blockouts++;
                }
            }
            return d;
        }

        // Has somebody else got this time in this chair by now? (Dec 26: the front desk can save an appointment while the program
        // is filling in its own; Open Dental itself doesn't mind two at once.) Only real appointments (scheduled, complete, ASAP):
        // a blockout, a note or a broken one isn't somebody else's booking. Open Dental sometimes writes a new appointment when
        // its Edit Appointment window opens, before Save, so `pat`'s own isn't counted.
        public static bool TakenBySomebodyElse(IDbConnection con, DateTime start, int minutes, long chair, long pat)
        {
            string day = start.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture), next = start.Date.AddDays(1).ToString("yyyy-MM-dd", CultureInfo.InvariantCulture);
            foreach (object[] r in OwnLogin.Rows(con, "SELECT AptDateTime, CHAR_LENGTH(Pattern) FROM appointment WHERE AptDateTime>='" + day + "' AND AptDateTime<'" + next
                                                      + "' AND Op=" + chair + " AND PatNum<>" + pat + " AND AptStatus IN (1,2,4)"))
            {
                DateTime s = Convert.ToDateTime(r[0]), e = s.AddMinutes(Math.Max(5, Convert.ToInt32(r[1]) * 5));
                if (s < start.AddMinutes(minutes) && start < e) return true;
            }
            return false;
        }

        static int Minutes(object v)
        {
            if (v is TimeSpan) return (int)((TimeSpan)v).TotalMinutes;
            if (v is DateTime) return ((DateTime)v).Hour * 60 + ((DateTime)v).Minute;
            return (int)TimeSpan.Parse(Convert.ToString(v), CultureInfo.InvariantCulture).TotalMinutes;
        }
    }

    public static partial class HiddenDesktop
    {
        [StructLayout(LayoutKind.Sequential)]
        struct SCROLLINFO { public int cbSize, fMask, nMin, nMax, nPage, nPos, nTrackPos; }
        [StructLayout(LayoutKind.Sequential)]
        struct POINT { public int X, Y; }

        [DllImport("user32.dll")] static extern bool GetScrollInfo(IntPtr hwnd, int bar, ref SCROLLINFO si);
        [DllImport("user32.dll")] static extern bool IsWindowEnabled(IntPtr hwnd);
        [DllImport("user32.dll")] static extern bool GetClientRect(IntPtr hwnd, out RECT r);
        [DllImport("user32.dll")] static extern bool ClientToScreen(IntPtr hwnd, ref POINT p);

        const int SB_CTL = 2, SIF_ALL = 0x17;

        static bool markMode, probeMode, pressMode, bookMode, saved;
        static int daysAhead;
        static DateTime jobDay = DateTime.MinValue;      // a job's own day; the tests count from today (daysAhead)
        static DateTime MarkDate() { return jobDay > DateTime.MinValue ? jobDay : DateTime.Today.AddDays(daysAhead); }
        static DateTime expectedStart;
        static long expectedChair;

        // Step 7: a real booking for test lewis, tomorrow: everything as before, then Save in Edit Appointment, and the
        // new appointment is read back from the database (patient, time, chair, status).
        public static int BookLook(string folder, string args) { return BookLook(folder, args, 1); }

        // For a patient, at a time and in a chair (time -1: the first free half hour from 9:00)
        public static int BookLook(string folder, string args, int days, long pat, int at, string chair)
        {
            try { using (IDbConnection con = OwnLogin.OpenDatabase()) if (!About(con, pat)) return 1; }
            catch (Stop e) { Say("STOPPED: " + e.Message); return 1; }
            bookAt = at;
            bookChairName = chair;
            return BookLook(folder, args, days);
        }

        public static int BookLook(string folder, string args, int days)
        {
            bookMode = true;
            daysAhead = days;
            return PressLook(folder, args);
        }
        const uint WM_MOUSEMOVE = 0x0200, WM_LBUTTONDOWN = 0x0201, WM_LBUTTONUP = 0x0202, WM_LBUTTONDBLCLK = 0x0203;

        // Step 4: the double-click only. Posts it to the schedule at the marked spot, writes down the window Open Dental
        // opens (picture + parts), closes it as Cancel would (the X), and checks in the database that nothing was added.
        public static int ProbeLook(string folder, string args)
        {
            probeMode = true;
            int r = MarkLook(folder, args);
            return r;
        }

        // Step 5: ...and in Select Patient: Patient Number = 90, Search, exactly 1 record, OK. Whatever opens next is read and
        // closed as Cancel. Any appointment Open Dental makes on the way is reported, and whether Cancel took it away.
        public static int PressLook(string folder, string args)
        {
            pressMode = true;
            return ProbeLook(folder, args);
        }

        const long TestPatient = 90;     // test lewis: the only patient this test touches
        static int bookAt = -1, bookMinutes = 30;         // a chosen start (minutes of the day), else the first free half hour from 9:00
        static long bookChair;
        static string bookChairName;

        static void ClickAt(IntPtr hwnd, int screenX, int screenY)
        {
            var o = new POINT();
            ClientToScreen(hwnd, ref o);
            IntPtr p = Pos(screenX - o.X, screenY - o.Y);
            PostMessage(hwnd, WM_MOUSEMOVE, IntPtr.Zero, p);
            PostMessage(hwnd, WM_LBUTTONDOWN, new IntPtr(1), p);
            PostMessage(hwnd, WM_LBUTTONUP, IntPtr.Zero, p);
        }

        // Press a button: the screen-reader way (Invoke) when offered, else a click in its middle.
        // The clinic lets this chair hold two appointments at once (the dashboard's "Allow double booking", the job's double=yes).
        // Open Dental's own setting can forbid it: then it's a chair like any other.
        static bool bookDouble;

        static void MayDouble(bool wanted)
        {
            bookDouble = wanted;
            if (!wanted) return;
            using (IDbConnection con = OwnLogin.OpenDatabase())
                bookDouble = Convert.ToString(OwnLogin.Scalar(con, "SELECT ValueString FROM preference WHERE PrefName='ApptsAllowOverlap'")) != "0";
            Say(bookDouble ? "     this chair may hold two appointments at once" : "--   This chair may hold two at once, but Open Dental is set not to allow that");
        }

        // Edit Appointment's title ends with the chair's short name ("... 9:00:00 AM | OP-1"). The click for a double booking is at
        // the chair's very edge, so this is looked at before Save.
        static bool RightChair(string title)
        {
            int i = title.LastIndexOf(" | ");
            if (i < 0) return true;
            using (IDbConnection con = OwnLogin.OpenDatabase())
                return title.Substring(i + 3).Trim().StartsWith(Convert.ToString(OwnLogin.Scalar(con, "SELECT Abbrev FROM operatory WHERE OperatoryNum=" + expectedChair)).Trim());
        }

        static bool timeTaken;            // the booking's time isn't free (any more): the job's answer is "taken"

        // The last look before Save. When it can't be read, Save goes on: the server looks once more afterwards.
        // The looks while the booking is being made: before a patient is added or picked, before anything is filled in, right
        // before Save. The earlier it's seen, the sooner the front desk is told (Dec 27).
        static bool JustTaken()
        {
            if (!TakenNow(expectedStart, expectedChair)) return false;
            timeTaken = true;
            Say("STOPPED: " + expectedStart.ToString("h:mm tt", CultureInfo.InvariantCulture) + " in " + ChairName(expectedChair) + " isn't free for " + bookMinutes
                + " minutes any more: somebody saved an appointment there meanwhile; not saving");
            return true;
        }

        static bool TakenNow(DateTime start, long chair)
        {
            if (bookDouble) return false;
            try { using (IDbConnection con = OwnLogin.OpenDatabase()) return Day.TakenBySomebodyElse(con, start, bookMinutes, chair, bookPat); }
            catch (Exception) { return false; }
        }

        static bool Press(IntPtr hwnd, AutomationElementRef b, string what)
        {
            string err;
            bool invoked = Uia.Timed(delegate () { return Uia.Invoke(b.E); }, 10, out err);
            if (err != null) { Say("--   Pressing " + what + " failed: " + err); return false; }
            if (invoked) { Say("OK   Pressed " + what + " (the screen-reader way)"); return true; }
            int[] m = Uia.Timed(delegate () { return Uia.Middle(b.E); }, 10, out err);
            if (m == null) { Say("--   " + what + " has no position" + (err == null ? "" : ": " + err)); return false; }
            ClickAt(hwnd, m[0], m[1]);
            Say("OK   Clicked " + what + " in its middle");
            return true;
        }

        [DllImport("user32.dll")] static extern uint MapVirtualKey(uint code, uint mapType);
        const uint WM_KEYDOWN = 0x0100, WM_KEYUP = 0x0101, WM_CHAR = 0x0102, WM_SYSKEYDOWN = 0x0104, WM_SYSKEYUP = 0x0105, WM_SYSCHAR = 0x0106;

        static void PostKey(IntPtr hwnd, uint vk)
        {
            uint scan = MapVirtualKey(vk, 0);
            PostMessage(hwnd, WM_KEYDOWN, new IntPtr(vk), new IntPtr((int)(1 | (scan << 16))));
            if (vk == 0x0D) PostMessage(hwnd, WM_CHAR, new IntPtr(0x0D), new IntPtr((int)(1 | (scan << 16))));
            PostMessage(hwnd, WM_KEYUP, new IntPtr(vk), new IntPtr(unchecked((int)(0xC0000001u | (scan << 16)))));
        }

        static void PostAltKey(IntPtr hwnd, char letter)
        {
            uint alt = MapVirtualKey(0x12, 0), vk = (uint)char.ToUpperInvariant(letter), scan = MapVirtualKey(vk, 0);
            PostMessage(hwnd, WM_SYSKEYDOWN, new IntPtr(0x12), new IntPtr((int)(0x20000001u | (alt << 16))));
            PostMessage(hwnd, WM_SYSKEYDOWN, new IntPtr(vk), new IntPtr((int)(0x20000001u | (scan << 16))));
            PostMessage(hwnd, WM_SYSCHAR, new IntPtr(char.ToLowerInvariant(letter)), new IntPtr((int)(0x20000001u | (scan << 16))));
            PostMessage(hwnd, WM_SYSKEYUP, new IntPtr(vk), new IntPtr(unchecked((int)(0xE0000001u | (scan << 16)))));
            PostMessage(hwnd, WM_KEYUP, new IntPtr(0x12), new IntPtr(unchecked((int)(0xC0000001u | (alt << 16)))));
        }

        static long procStart;     // newest procedure number before the test

        // Edit Appointment's quick-add list (Open Dental's "Appt Procs Quick Add", definition category 3): click one line.
        // Its click is a mouse-down on an older-style list, which takes clicks sent from outside. Checked in the database.
        static bool AddProcedure(IntPtr win, string wanted)
        {
            var names = new List<string>(); var codes = new List<string>();
            using (IDbConnection con = OwnLogin.OpenDatabase())
            {
                foreach (object[] r in OwnLogin.Rows(con, "SELECT ItemName, ItemValue FROM definition WHERE Category=3 AND IsHidden=0 ORDER BY ItemOrder"))
                { names.Add(Convert.ToString(r[0])); codes.Add(Convert.ToString(r[1])); }
                procStart = Convert.ToInt64(OwnLogin.Scalar(con, "SELECT COALESCE(MAX(ProcNum),0) FROM procedurelog"));
            }
            int index = names.IndexOf(wanted);
            if (index < 0) { Say("--   The quick-add list has no \"" + wanted + "\" (it has: " + string.Join(", ", names.ToArray()) + ")"); return false; }
            Say("     quick-add list from the database: " + string.Join(", ", names.ToArray()) + "; \"" + wanted + "\" = line " + (index + 1) + " (codes " + codes[index] + ")");

            string err;
            int[] info = Uia.Timed(delegate ()
            {
                var l = Uia.Find(AutomationElement.FromHandle(win), "listQuickAdd");
                if (l == null) return null;
                var r = l.Current.BoundingRectangle;
                return new[] { l.Current.NativeWindowHandle, (int)r.X, (int)r.Y, (int)r.Width, (int)r.Height };
            }, 10, out err);
            if (info == null || info[0] == 0) { Say("--   Edit Appointment's quick-add list wasn't found" + (err == null ? "" : ": " + err)); return false; }
            IntPtr list = new IntPtr(info[0]);

            // The list's lines, checked against the picture (waits until the list is fully drawn)
            var lines = new List<int[]>();
            Until(5, delegate () { lines = LinesOf(win, list, names.Count, 22); return lines.Count > 0; });
            if (lines.Count == 0) { Say("--   The quick-add list's lines don't fit its picture (the database has " + names.Count + "); not clicking"); return false; }
            if (index >= lines.Count) { Say("--   \"" + wanted + "\" is line " + (index + 1) + ", below what the list shows (" + lines.Count + "); not clicking"); return false; }
            ClickAt(list, info[1] + 20, (lines[index][0] + lines[index][1]) / 2);
            Say("OK  15b. Clicked \"" + wanted + "\" in the quick-add list (line " + (index + 1) + " of " + names.Count + ")");
            // in the database at once; a quick-add can hold several codes, so until the count stops changing
            long have = -1;
            Until(8, delegate ()
            {
                long n;
                using (IDbConnection con = OwnLogin.OpenDatabase()) n = Convert.ToInt64(OwnLogin.Scalar(con, "SELECT COUNT(*) FROM procedurelog WHERE PatNum=" + bookPat + " AND ProcNum>" + procStart));
                bool same = n > 0 && n == have;
                have = n;
                System.Threading.Thread.Sleep(300);
                return same;
            });
            Answers(win);
            var added = new List<string>();
            using (IDbConnection con = OwnLogin.OpenDatabase())
                foreach (object[] r in OwnLogin.Rows(con, "SELECT p.ProcNum, p.PatNum, c.ProcCode, p.ProcStatus FROM procedurelog p JOIN procedurecode c ON c.CodeNum=p.CodeNum WHERE p.PatNum=" + bookPat + " AND p.ProcNum>" + procStart))
                    added.Add("procedure " + r[0] + " (patient " + r[1] + ", " + r[2] + ", status " + r[3] + ")");
            if (added.Count == 0) { Say("--   Nothing was added after the click (the list didn't take it)"); return false; }
            Say("OK  15c. Open Dental added: " + string.Join("; ", added.ToArray()));
            return true;
        }

        static List<IntPtr> probeKnown = new List<IntPtr>(), probeStart = new List<IntPtr>();
        static bool createPressed;
        const uint BM_CLICK = 0x00F5;

        // "Appointments for <patient>": its Create New Appt is a standard Windows button.
        static bool PressCreateNew(IntPtr win)
        {
            IntPtr button = IntPtr.Zero;
            foreach (IntPtr h in Children(win, false))
                if (ClassOf(h).IndexOf("BUTTON", StringComparison.OrdinalIgnoreCase) >= 0 && ScreenText(h).Replace("&", "") == "Create New Appt") button = h;
            if (button == IntPtr.Zero) { Say("STOPPED: no Create New Appt button"); return false; }
            PressButton(button);
            Say("OK  15. Pressed Create New Appt");
            return true;
        }
        static int NewWindowsBesides(IntPtr win)
        {
            int n = 0;
            foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid)) if (h != win && !probeKnown.Contains(h)) n++;
            return n;
        }

        static string Records(AutomationElementRef root)
        {
            string err;
            return Uia.Timed(delegate () { var l = Uia.Find(root.E, "labelMatchingRecords"); return l == null ? "" : Uia.AllText(l); }, 10, out err) ?? "";
        }

        // Select Patient: type 90 in Patient Number, Search, check 1 record, OK. True once OK was pressed.
        static bool SelectTestPatient(IntPtr win)
        {
            string err;
            var root = Uia.Timed(delegate () { return new AutomationElementRef(System.Windows.Automation.AutomationElement.FromHandle(win)); }, 10, out err);
            if (root == null) { Say("--   Couldn't read Select Patient: " + err); return false; }
            var parts = PartsWithBoxes(root.E, "textPatNum", "textLName", "butSearch", "butOK");
            AutomationElementRef box = new AutomationElementRef(parts["textPatNum"]), search = new AutomationElementRef(parts["butSearch"]),
                                 ok = new AutomationElementRef(parts["butOK"]), lastName = new AutomationElementRef(parts["textLName"]);
            if (box.E == null || search.E == null || ok.E == null)
            { Say("STOPPED: Select Patient's Patient Number box, Search or OK wasn't found"); return false; }
            if (Details) Say("     what they offer: Patient Number box: " + Uia.Timed(delegate () { return Uia.Patterns(box.E); }, 10, out err)
                + "; Search: " + Uia.Timed(delegate () { return Uia.Patterns(search.E); }, 10, out err)
                + "; OK: " + Uia.Timed(delegate () { return Uia.Patterns(ok.E); }, 10, out err));

            // Open Dental opens this window with the last name of the patient already selected typed in, and that patient
            // in the list (FrmPatientSelect_Loaded, PatNumInitial). So: that name out; a number nobody has, until the list
            // is empty; then ours. Going from 0 records to 1 proves the one shown is the answer to our number.
            if (lastName.E == null) { Say("STOPPED: Select Patient's Last Name box wasn't found"); return false; }
            string records = "";
            PutAll(new List<AutomationElement> { box.E, lastName.E }, new List<string> { "999999999", "" });
            string leftName = Uia.Timed(delegate () { return Uia.GetText(lastName.E); }, 10, out err);
            if (leftName != "") { Say("STOPPED: couldn't clear Last Name (it shows \"" + leftName + "\")"); return false; }
            Func<string, bool> list = delegate (string start) { return Until(6, delegate () { records = Records(root); return records.StartsWith(start); }); };
            if (!list("0 ") && !(Press(win, search, "Search") && list("0 "))) { Say("STOPPED: the list didn't empty for a number nobody has (\"" + records + "\")"); return false; }

            bool typed = PutAll(new List<AutomationElement> { box.E }, new List<string> { bookPat.ToString() });
            string now = Uia.Timed(delegate () { return Uia.GetText(box.E); }, 10, out err);
            if (!typed || now != bookPat.ToString()) { Say("STOPPED: couldn't put " + bookPat + " in Patient Number (it shows \"" + now + "\")"); return false; }
            Say("OK  12. Patient Number = " + bookPat + " (" + bookName + ")");
            // "Refresh while typing" searches by itself; if this Open Dental has it off, press Search
            if (!list("1 ") && !(Press(win, search, "Search") && list("1 "))) { Say("STOPPED: after Search it says \"" + records + "\", not exactly 1 record"); return false; }
            System.Threading.Thread.Sleep(300);
            if (!Records(root).StartsWith("1 ")) { Say("STOPPED: the list changed again (\"" + Records(root) + "\")"); return false; }
            Say("OK  13. Search shows exactly one patient: \"" + records + "\"");
            // The keyboard (posted clicks don't reach this WPF window): the cursor in Patient Number (a screen-reader action), then Enter; if still open, Alt+O (the O of "_OK")
            err = Cursor(box.E);
            Say(err == null ? "OK  13b. Cursor put in Patient Number" : "--  13b. Couldn't put the cursor in Patient Number: " + err);
            PostKey(win, 0x0D);
            Say("OK  13c. Sent Enter");
            Gone(win, 6);
            if (TopWindows(currentDesk, (uint)currentPid).Contains(win) && NewWindowsBesides(win) == 0)
            {
                PostAltKey(win, 'O');
                Say("OK  13d. Enter didn't close it; sent Alt+O");
                Gone(win, 6);
            }
            Say(TopWindows(currentDesk, (uint)currentPid).Contains(win) ? "--  14. Select Patient is still open" : "OK  14. Select Patient closed (as OK)");
            return true;
        }

        // New appointments since the test started (no patient details beyond the number)
        static List<string> NewAppointments(int sinceAptNum)
        {
            var list = new List<string>();
            using (IDbConnection con = OwnLogin.OpenDatabase())
                foreach (object[] r in OwnLogin.Rows(con, "SELECT AptNum, PatNum, AptDateTime, Op, AptStatus FROM appointment WHERE PatNum=" + bookPat + " AND AptNum>" + sinceAptNum))
                {
                    long op = Convert.ToInt64(r[3]);
                    list.Add("appointment " + r[0] + " (patient " + r[1] + ", " + Convert.ToDateTime(r[2]).ToString("MMM d h:mm tt", CultureInfo.InvariantCulture)
                             + ", " + (markDay.ChairName.ContainsKey(op) ? markDay.ChairName[op] : "chair " + op) + ", status " + r[4] + ")");
                }
            return list;
        }

        static IntPtr Pos(int x, int y) { return new IntPtr((y << 16) | (x & 0xFFFF)); }

        static int[] AppointmentsNow()
        {
            using (IDbConnection con = OwnLogin.OpenDatabase())
                return new[] { Convert.ToInt32(OwnLogin.Scalar(con, "SELECT COUNT(*) FROM appointment WHERE PatNum=" + bookPat)),       // this patient's: the front desk works at the same time
                               Convert.ToInt32(OwnLogin.Scalar(con, "SELECT COALESCE(MAX(AptNum),0) FROM appointment")) };
        }

        // What a window holds, for the report (parts, texts, pictures)
        static void Describe(IntPtr found, RECT r, string dir, int opened)
        {
            if (Private) return;              // a window's contents are the patient's
            DescribeChildren(found);
            string uiaError;
            List<Uia.Part> parts = Uia.Read(found, 20, out uiaError);
            if (uiaError != null) Say("--   Couldn't read its parts with UI Automation: " + uiaError);
            else
            {
                Say("   its parts, read with UI Automation (" + parts.Count + "; positions inside the window):");
                foreach (Uia.Part part in parts) Say(Uia.Line(part, r.Left, r.Top));
            }
            Say("   picture: " + Picture(found, r, dir, 100 + opened));
            Say("   picture (other way): " + Picture(found, r, dir, (100 + opened) + " b", 0));
        }

        static int Probe(IntPtr main, IntPtr sched, int x, int y)
        {
            Say("");
            Say("== The double-click (only that; whatever opens is closed as Cancel)");
            int[] before = AppointmentsNow();
            var known = new List<IntPtr>(TopWindows(currentDesk, (uint)currentPid));
            probeKnown = known;
            probeStart = new List<IntPtr>(known);
            IntPtr p = Pos(x, y);
            PostMessage(sched, WM_MOUSEMOVE, IntPtr.Zero, p);
            PostMessage(sched, WM_LBUTTONDOWN, new IntPtr(1), p);
            PostMessage(sched, WM_LBUTTONUP, IntPtr.Zero, p);
            PostMessage(sched, WM_LBUTTONDBLCLK, new IntPtr(1), p);
            PostMessage(sched, WM_LBUTTONUP, IntPtr.Zero, p);
            Say("OK   9. Double-click sent to the schedule at (" + x + ", " + y + ")");

            string dir = Path.Combine(Place.Reports, reportName);
            int opened = 0;
            bool pressed = false;
            createPressed = false;
            bool editSaved = false;
            for (int round = 0; round < (newPatMode ? 9 : 6); round++)
            {
                IntPtr found = IntPtr.Zero;
                if (editSaved || timeTaken)      // saved and closed, or given up: only what Open Dental still opens by itself
                {
                    found = AnythingMore(main, known, timeTaken ? 2 : 10);
                    if (found == IntPtr.Zero) break;
                }
                var watch = System.Diagnostics.Stopwatch.StartNew();
                while (watch.Elapsed.TotalSeconds < (round == 0 ? 15 : 10) && found == IntPtr.Zero)
                {
                    System.Threading.Thread.Sleep(100);
                    foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid)) if (!known.Contains(h)) { found = h; break; }
                }
                if (found == IntPtr.Zero)
                {
                    if (round == 0) Say("--  10. No window opened within 15 s (the double-click didn't reach Open Dental)");
                    break;
                }
                Settle(found);      // let it finish loading and drawing
                opened++;
                RECT r; GetWindowRect(found, out r);
                Say("");
                Say("== Opened " + opened + ": \"" + WindowText(found) + "\" (" + ClassOf(found) + "), " + (r.Right - r.Left) + " x " + (r.Bottom - r.Top));
                if (Details || !bookMode) Describe(found, r, dir, opened);
                known.Add(found);
                if (newPatMode && ClassOf(found) == "#32770")
                {
                    if (NewPatQuestion(found)) continue;
                    newPatStopped = true;
                    break;
                }
                if (newPatMode && pressed && !newPatSaved && WindowText(found).StartsWith("Edit Patient Information"))
                {
                    Say("");
                    Say("== Edit Patient Information: mobile phone and email, then Save");
                    if (FillNewPatient(found))
                    {
                        Until(12, delegate () { return !TopWindows(currentDesk, (uint)currentPid).Contains(found) || NewWindowsBesides(found) > 0; });
                        if (!TopWindows(currentDesk, (uint)currentPid).Contains(found)) { Say("OK   Edit Patient Information closed after Save"); createPressed = true; continue; }
                        Say("--   Edit Patient Information is still open after Save (a question may be waiting; see the next window)");
                        createPressed = true;
                        continue;
                    }
                    newPatStopped = true;      // closed below as Cancel: Open Dental then deletes the half-made patient
                }
                // A new booking for a patient who has an appointment on the Unscheduled List: Open Dental asks whether to use
                // that one instead (FormApptsOther.MakeAppointment). For a NEW booking the answer is No.
                if (bookMode && (createPressed || pressed) && ClassOf(found) == "#32770")
                {
                    bool? note = BookingNote(found);
                    if (note == true) continue;
                    if (note == false) break;
                    if (Answer(found, "would you like to use an existing unscheduled appointment", "No")) { Say("OK  15a. Answered No: this is a new appointment, not the unscheduled one"); continue; }
                    Say("STOPPED: an unexpected question came after Create New Appt (answered safely)");
                    break;
                }
                List<string> made = NewAppointments(before[1]);
                foreach (string m in made) Say("--   Open Dental has made " + m + " so far");
                if (bookMode && (createPressed || pressed) && !saved && WindowText(found).StartsWith("Edit Appointment"))   // (straight here for a patient with no other appointments)
                {
                    Say("");
                    string title = WindowText(found);
                    string d1 = expectedStart.ToString("M/d/yyyy", CultureInfo.InvariantCulture), t1 = expectedStart.ToString("h:mm:ss tt", CultureInfo.InvariantCulture);
                    var tb = new StringBuilder(512); GetWindowText(found, tb, tb.Capacity); title = tb.ToString();
                    if (!HasDate(title, expectedStart) || !HasTime(title, expectedStart) || !IsEditFor(title))
                        Say("STOPPED: Edit Appointment isn't for " + bookName + " on " + d1 + " " + t1 + " (it says \"" + title + "\"); not saving");
                    else if (bookDouble && !RightChair(title)) Say("STOPPED: Edit Appointment isn't for " + ChairName(expectedChair) + " (it says \"" + title + "\"); not saving");
                    else
                    {
                        IntPtr save = IntPtr.Zero;
                        foreach (IntPtr h in Children(found, false))
                            if (ClassOf(h).IndexOf("BUTTON", StringComparison.OrdinalIgnoreCase) >= 0 && ScreenText(h).Replace("&", "") == "Save") save = h;
                        if (save == IntPtr.Zero) Say("STOPPED: no Save button in Edit Appointment");
                        else if (JustTaken()) { }
                        else if (!FillAppointment(found, true)) Say("     not saved");
                        else if (JustTaken()) { }
                        else
                        {
                            Say("== Edit Appointment is for " + bookName + " on " + d1 + " " + t1 + ": Save");
                            PressButton(save);
                            saved = true;
                            Say("OK  16. Pressed Save");
                            var w4 = System.Diagnostics.Stopwatch.StartNew();
                            while (w4.Elapsed.TotalSeconds < 10 && TopWindows(currentDesk, (uint)currentPid).Contains(found)) System.Threading.Thread.Sleep(50);
                            if (!TopWindows(currentDesk, (uint)currentPid).Contains(found)) { Say("OK   Edit Appointment closed after Save"); editSaved = true; continue; }
                            Say("--   Edit Appointment is still open after Save (a question may be waiting; see the next window)");
                            continue;
                        }
                    }
                }
                if (pressMode && pressed && !createPressed && IsAppointmentsFor(found))
                {
                    Say("");
                    Say("== In \"" + WindowText(found) + "\": Create New Appt (Open Dental makes the appointment on the double-clicked spot)");
                    createPressed = PressCreateNew(found);
                    if (createPressed) continue;      // don't close it: Edit Appointment opens from it
                }
                if (bookMode && !pressed && JustTaken()) newPatStopped = newPatMode;      // closed below as Cancel (the click can also have opened the front desk's own)
                if (!timeTaken && newPatMode && !pressed && WindowText(found) == "Select Patient")
                {
                    Say("");
                    Say("== In Select Patient: a new made-up patient, then Add Pt");
                    pressed = AddNewTestPatient(found, known);
                    if (pressed) continue;       // don't close it: Edit Patient Information opened from it
                    newPatStopped = true;
                }
                if (!timeTaken && pressMode && !newPatMode && !pressed && WindowText(found) == "Select Patient")
                {
                    Say("");
                    Say("== In Select Patient: patient " + bookPat + " only, then OK");
                    pressed = SelectTestPatient(found);
                    if (pressed)
                    {
                        var w3 = System.Diagnostics.Stopwatch.StartNew();
                        while (w3.Elapsed.TotalSeconds < 8 && TopWindows(currentDesk, (uint)currentPid).Contains(found)) System.Threading.Thread.Sleep(50);
                        if (!TopWindows(currentDesk, (uint)currentPid).Contains(found)) { Say("OK   Select Patient closed after OK"); continue; }
                        Say("--   Select Patient is still open after OK");
                        foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid))
                        {
                            if (known.Contains(h)) continue;
                            known.Add(h);
                            string e2;
                            string words = Uia.Timed(delegate () { return Uia.AllText(System.Windows.Automation.AutomationElement.FromHandle(h)); }, 10, out e2);
                            Say("--   A message opened: \"" + WindowText(h) + "\": \"" + (words ?? e2) + "\"");
                            PostMessage(h, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
                            System.Threading.Thread.Sleep(1500);
                        }
                    }
                }
                if (bookMode && !Details && !timeTaken) Describe(found, r, dir, opened);       // not expected here: keep what it was
                PostMessage(found, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
                var w2 = System.Diagnostics.Stopwatch.StartNew();
                while (w2.Elapsed.TotalSeconds < 8 && TopWindows(currentDesk, (uint)currentPid).Contains(found)) System.Threading.Thread.Sleep(50);
                Say(TopWindows(currentDesk, (uint)currentPid).Contains(found) ? "--   It didn't close (as Cancel) within 8 s" : "OK   Closed it (as Cancel / the X)");
            }
            // Anything of ours still open (e.g. "Appointments for ..." under Edit Appointment) is closed as Cancel too
            foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid))
                if (h != main && known.Contains(h) && !probeStart.Contains(h))
                {
                    IntPtr one = h;
                    PostMessage(one, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
                    Until(5, delegate () { return !TopWindows(currentDesk, (uint)currentPid).Contains(one); });
                    Say("OK   Closed \"" + WindowText(h) + "\" (as Cancel)");
                }
            if (bookMode && saved) Until(8, delegate () { return AppointmentsNow()[0] > before[0]; });
            else if (timeTaken) Until(5, delegate () { return IsWindowEnabled(main) && AppointmentsNow()[0] == before[0]; });     // Cancel takes back what Open Dental had made
            else System.Threading.Thread.Sleep(2000);
            List<string> left = NewAppointments(before[1]);
            bool npOk = !newPatMode || NewPatReadBack(before[0], before[1]);
            if (newPatMode && !bookMode)
            {
                int[] a = AppointmentsNow();
                Say((a[0] == before[0] ? "OK  N11. " : "FAILED N11. ") + "This patient's appointments: " + before[0] + " before, " + a[0] + " after");
                return npOk && a[0] == before[0] ? 0 : 1;
            }
            if (bookMode)
            {
                bool ok = false;
                using (IDbConnection con = OwnLogin.OpenDatabase())
                    foreach (object[] r in OwnLogin.Rows(con, "SELECT AptNum, PatNum, AptDateTime, Op, AptStatus, CHAR_LENGTH(Pattern) FROM appointment WHERE PatNum=" + bookPat + " AND AptNum>" + before[1]))
                    {
                        bool right = Convert.ToInt64(r[1]) == bookPat && Convert.ToDateTime(r[2]) == expectedStart
                                     && Convert.ToInt64(r[3]) == expectedChair && Convert.ToInt32(r[4]) == 1;
                        Say((right ? "OK  17. BOOKED and read back: " : "FAILED 17. Not what was asked: ") + "appointment " + r[0] + ", patient " + r[1] + ", "
                            + Convert.ToDateTime(r[2]).ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture) + ", "
                            + (markDay.ChairName.ContainsKey(Convert.ToInt64(r[3])) ? markDay.ChairName[Convert.ToInt64(r[3])] : "chair " + r[3])
                            + ", status " + r[4] + " (1 = scheduled), " + (Convert.ToInt32(r[5]) * 5) + " min");
                        if (right)
                        {
                            ok = ExtrasRight(con, r[0]);
                            var att = new List<string>();
                            foreach (object[] q in OwnLogin.Rows(con, "SELECT c.ProcCode FROM procedurelog p JOIN procedurecode c ON c.CodeNum=p.CodeNum WHERE p.AptNum=" + r[0]))
                                att.Add(Convert.ToString(q[0]));
                            Say("     procedures on it: " + (att.Count == 0 ? "none" : string.Join(", ", att.ToArray())));
                        }
                    }
                if (!ok) Say("FAILED 17. No appointment for " + bookName + " at " + expectedStart.ToString("ddd MMM d h:mm tt", CultureInfo.InvariantCulture) + " was saved");
                int[] after2 = AppointmentsNow();
                Say("     This patient's appointments: " + before[0] + " before, " + after2[0] + " after");
                return ok && npOk && after2[0] == before[0] + 1 ? 0 : 1;
            }
            foreach (string m in left) Say("FAILED: " + m + " is STILL in Open Dental after Cancel. Delete it in Open Dental (it's for " + bookName + ").");
            int[] after = AppointmentsNow();
            bool same = before[0] == after[0] && left.Count == 0;
            Say((same ? "OK  11. " : "FAILED 11. ") + "This patient's appointments: " + before[0] + " before, " + after[0] + " after; newest number "
                + before[1] + " before, " + after[1] + " after" + (same ? " (nothing added)" : " (SOMETHING WAS ADDED: check Open Dental)"));
            if (pressMode && !pressed) Say("--   OK was not pressed (see above)");
            return same && left.Count == 0 && opened > 0 && (!pressMode || pressed) ? 0 : 1;
        }
        static Day markDay;

        public static int MarkLook(string folder, string args)
        {
            startArgs = args;
            reportName = newPatMode ? "Profound Open Dental new patient" : bookMode ? "Profound Open Dental booking" : pressMode ? "Profound Open Dental select patient" : probeMode ? "Profound Open Dental double-click" : "Profound Open Dental mark";
            markMode = true;
            Say(newPatMode ? "Profound: a NEW made-up patient (" + bookName + ") through Open Dental's own windows, from a double-click on "
                    + MarkDate().ToString("ddd MMM d", CultureInfo.InvariantCulture)
                    + (bookMode ? "; the appointment Open Dental opens for them is booked (Exam, Save)" : "; the appointment Open Dental opens for them is closed as Cancel")
                : bookMode ? "Profound: a REAL booking for " + bookName + " (" + bookPat + ") on " + MarkDate().ToString("ddd MMM d", CultureInfo.InvariantCulture) + ", through Open Dental's own windows, read back from the database"
                : pressMode ? "Profound: double-click a free spot, test lewis (90), OK, Create New Appt; Edit Appointment is closed as Cancel"
                : probeMode ? "Profound: a double-click on a free spot of Open Dental's schedule; whatever opens is closed as Cancel (nothing saved)"
                          : "Profound: where a free half hour is on Open Dental's schedule, marked on a picture (no clicks, nothing changed)");
            try { markDay = Day.Read(MarkDate()); }
            catch (Stop e) { Say("STOPPED: " + e.Message); Save(); return 1; }
            catch (Exception e) { Say("FAILED reading the schedule: " + e.GetType().Name + ": " + e.Message); Save(); return 1; }
            Say("OK   0. Read " + (daysAhead == 0 ? "today's" : "the") + " schedule from the database (" + markDay.Date.ToString("ddd MMM d", CultureInfo.InvariantCulture) + "): "
                + markDay.ChairName.Count + " chairs, " + markDay.MinutesPerIncrement + "-minute increments, " + markDay.Appointments
                + " appointment(s), " + markDay.Blockouts + " blockout(s)");
            bookMinutes = (bookMinutes + markDay.MinutesPerIncrement - 1) / markDay.MinutesPerIncrement * markDay.MinutesPerIncrement;     // whole rows of the time bar
            if (bookAt >= 0)
            {
                bookChair = ChairFrom(markDay, bookChairName);
                string at = markDay.Date.AddMinutes(bookAt).ToString("h:mm tt", CultureInfo.InvariantCulture);
                string no = bookChair < 0 ? "there's no chair called \"" + bookChairName + "\""
                    : bookAt % markDay.MinutesPerIncrement != 0 ? at + " isn't on Open Dental's " + markDay.MinutesPerIncrement + "-minute steps" : null;
                if (no == null) foreach (int[] b in (bookDouble ? markDay.BlockedByChair : markDay.BusyByChair)[bookChair]) if (b[0] < bookAt + bookMinutes && bookAt < b[1]) no = at + " in " + ChairName(bookChair) + " isn't free for " + bookMinutes + " minutes";
                if (no != null && bookChair >= 0) timeTaken = TakenNow(markDay.Date.AddMinutes(bookAt), bookChair);     // by an appointment, not a blockout
                if (no != null) { Say("STOPPED: " + no); Save(); return 1; }
                Say("OK   0b. " + at + " in " + ChairName(bookChair) + " is free for " + bookMinutes + " minutes");
            }
            foreach (View v in markDay.Views)
                Say("     view \"" + v.Name + "\": " + markDay.Names(v) + (v.ThisComputer ? " (last used on this computer)" : ""));
            foreach (string x in markDay.Skipped) Say("     view skipped: " + x);
            return Run(folder);
        }

        static string ScreenText(IntPtr h)
        {
            var sb = new StringBuilder(512);
            GetWindowText(h, sb, sb.Capacity);
            return sb.ToString();
        }

        static List<IntPtr> Children(IntPtr parent, bool directOnly)
        {
            var list = new List<IntPtr>();
            EnumChildWindows(parent, delegate (IntPtr h, IntPtr l)
            {
                if (!directOnly || GetParent(h) == parent) list.Add(h);
                return true;
            }, IntPtr.Zero);
            return list;
        }

        // The schedule: the visible part that holds exactly one vertical and one sideways scroll bar; the biggest one.
        static IntPtr FindSchedule(IntPtr main, out IntPtr vbar, out IntPtr hbar)
        {
            IntPtr best = IntPtr.Zero; long bestArea = 0;
            vbar = IntPtr.Zero; hbar = IntPtr.Zero;
            foreach (IntPtr h in Children(main, false))
            {
                if (!IsWindowVisible(h) || ClassOf(h).IndexOf("SCROLLBAR", StringComparison.OrdinalIgnoreCase) >= 0) continue;
                IntPtr v = IntPtr.Zero, s = IntPtr.Zero; int bars = 0;
                foreach (IntPtr c in Children(h, true))
                {
                    if (ClassOf(c).IndexOf("SCROLLBAR", StringComparison.OrdinalIgnoreCase) < 0) continue;
                    bars++;
                    RECT r; GetWindowRect(c, out r);
                    if (r.Bottom - r.Top > r.Right - r.Left) v = c; else s = c;
                }
                if (bars != 2 || v == IntPtr.Zero || s == IntPtr.Zero) continue;
                RECT pr; GetWindowRect(h, out pr);
                long area = (long)(pr.Right - pr.Left) * (pr.Bottom - pr.Top);
                if (area > bestArea) { bestArea = area; best = h; vbar = v; hbar = s; }
            }
            return best;
        }

        static int MarkOnDesktop(IntPtr main)
        {
            Say("");
            Say("== Working out the spot on \"" + WindowText(main) + "\"");

            if (!GoToDay(main, markDay.Date)) return 1;
            if (bookAt >= 0) { IntPtr s0; View v0; if (Show(main, markDay, markDay.Date.AddMinutes(bookAt), bookChair, bookMinutes, out s0, out v0) == null) return 1; }

            IntPtr vbar, hbar;
            IntPtr sched = FindSchedule(main, out vbar, out hbar);
            if (sched == IntPtr.Zero) { Say("STOPPED: couldn't find the schedule (the part with two scroll bars)"); return 1; }
            var vi = new SCROLLINFO(); vi.cbSize = Marshal.SizeOf(typeof(SCROLLINFO)); vi.fMask = SIF_ALL;
            var hi = new SCROLLINFO(); hi.cbSize = vi.cbSize; hi.fMask = SIF_ALL;
            if (!GetScrollInfo(vbar, SB_CTL, ref vi)) { Say("STOPPED: couldn't read the schedule's scroll bar (Windows error " + Marshal.GetLastWin32Error() + ")"); return 1; }
            bool hOn = IsWindowEnabled(hbar);
            if (hOn && !GetScrollInfo(hbar, SB_CTL, ref hi)) { Say("STOPPED: couldn't read the sideways scroll bar"); return 1; }

            var o = new POINT();
            ClientToScreen(sched, ref o);              // the schedule's own (0,0) on the desktop
            RECT vr, hr, wr, cr;
            GetWindowRect(vbar, out vr); GetWindowRect(hbar, out hr); GetWindowRect(main, out wr); GetClientRect(sched, out cr);

            int w = wr.Right - wr.Left, ht = wr.Bottom - wr.Top;
            int dx = o.X - wr.Left, dy = o.Y - wr.Top;     // schedule coords -> picture coords
            string dir = Path.Combine(Place.Reports, reportName);
            if (!Private) Directory.CreateDirectory(dir);
            using (var bmp = new Bitmap(w, ht))
            {
                Shoot(main, bmp);
                Func<int, int, int> lum = delegate (int x, int y)
                {
                    int px = x + dx, py = y + dy;
                    if (px < 0 || py < 0 || px >= w || py >= ht) return 255;   // never asked: chairs past the window are skipped
                    Color c = bmp.GetPixel(px, py);
                    return (c.R * 299 + c.G * 587 + c.B * 114) / 1000;
                };

                Say("     real pixels: " + Program.Scaling + "; window " + w + " x " + ht + "; schedule " + (cr.Right - cr.Left) + " x " + (cr.Bottom - cr.Top)
                    + " at (" + dx + ", " + dy + ") in the picture; header " + (vr.Top - o.Y) + " px; one hour = " + vi.nPage + " px; scrolled " + vi.nPos
                    + " px; chairs start at " + (hr.Left - o.X - 1) + " px, " + (hr.Right - hr.Left) + " px of chairs" + (hOn ? ", scrolled sideways " + hi.nPos + " px" : ""));
                // Which view is showing? Try each: only the right chair count puts the chair lines where Open Dental drew them.
                Grid g = null; View shown = null;
                var matching = new List<View>(); var grids = new List<Grid>();
                string firstDetail = "";
                foreach (View v in markDay.Views)
                {
                    var t0 = new Grid();
                    t0.Header = vr.Top - o.Y;
                    t0.PixelsPerHour = vi.nPage;
                    t0.VScroll = vi.nPos;
                    t0.VisibleHeight = vr.Bottom - vr.Top;
                    t0.Left = hr.Left - o.X - 1;
                    t0.VisibleWidth = hr.Right - hr.Left;
                    t0.SidewaysScroll = hOn;
                    t0.HScroll = hOn ? hi.nPos : 0;
                    t0.WidthOpMinimum = v.WidthOpMinimum;
                    t0.Chairs = v.Chairs.Count;
                    t0.MinutesPerIncrement = markDay.MinutesPerIncrement;
                    t0.RowsPerIncrement = v.RowsPerIncrement;
                    t0.PictureRight = wr.Right - o.X;
                    t0.Now = DateTime.Now.TimeOfDay;
                    string problem = t0.Problem();
                    if (problem != null) { Say("     view \"" + v.Name + "\": can't be it (" + problem + ")"); continue; }
                    string detail;
                    int[] lines = t0.CheckLines(lum, out detail);
                    bool ok = lines[1] >= 2 && lines[0] == lines[1] && lines[2] == lines[3] && lines[4] == 0 && (lines[3] >= 1 || v.Chairs.Count == 1);
                    Say("     view \"" + v.Name + "\" (" + v.Chairs.Count + " chairs): hour lines " + lines[0] + " of " + lines[1] + ", chair lines "
                        + lines[2] + " of " + lines[3] + (lines[4] > 0 ? ", " + lines[4] + " other line(s)" : "") + (ok ? "  <- matches" : ""));
                    if (ok) { matching.Add(v); grids.Add(t0); }
                    else if (firstDetail == "") firstDetail = detail;
                }
                var keys = new List<string>();
                foreach (View v in matching) if (!keys.Contains(v.Key)) keys.Add(v.Key);
                if (keys.Count == 0)
                {
                    Say("STOPPED: no view's chairs line up with the picture" + (firstDetail == "" ? "" : " (off:" + firstDetail + ")"));
                    // What the picture itself shows, to compare: black lines down the first chair, gray lines across one row
                    var ys = new List<string>(); var xs = new List<string>();
                    int sx = hr.Left - o.X + 60, sy = (vr.Top - o.Y) + 40;
                    for (int y = 0; y < ht - dy && ys.Count < 12; y++) if (lum(sx, y) < 80) ys.Add(y.ToString());
                    for (int x = hr.Left - o.X - 40; x < w - dx && xs.Count < 12; x++) if (lum(x, sy) < 195 && lum(x, sy) < lum(x + 3, sy) - 25) xs.Add(x.ToString());
                    Say("     the picture has dark lines across at y = " + string.Join(", ", ys.ToArray()) + "; lines down at x = " + string.Join(", ", xs.ToArray()) + " (schedule coords)");
                    if (!Private) bmp.Save(Path.Combine(dir, "Mark.png"), ImageFormat.Png);
                    return 1;
                }
                if (keys.Count > 1)
                {
                    // Same number of chairs, different chairs: prefer the view this computer last used, else stop.
                    int pick = -1;
                    for (int i = 0; i < matching.Count; i++) if (matching[i].ThisComputer) pick = i;
                    if (pick < 0)
                    {
                        var names = new List<string>();
                        foreach (View v in matching) names.Add("\"" + v.Name + "\"");
                        Say("STOPPED: these views all fit the picture but show different chairs: " + string.Join(", ", names.ToArray()));
                        if (!Private) bmp.Save(Path.Combine(dir, "Mark.png"), ImageFormat.Png);
                        return 1;
                    }
                    shown = matching[pick]; g = grids[pick];
                    Say("--   Several views fit; using the one last used on this computer");
                }
                else { shown = matching[0]; g = grids[0]; }
                Say("     schedule " + (cr.Right - cr.Left) + " x " + (cr.Bottom - cr.Top) + "; header " + g.Header + " px; one hour = " + g.PixelsPerHour
                    + " px (a row = " + g.RowHeight.ToString("0.##", CultureInfo.InvariantCulture) + " px); scrolled " + g.VScroll + " px (top = "
                    + TimeSpan.FromHours(g.VScroll / (double)g.PixelsPerHour).ToString(@"hh\:mm") + "); chairs start at " + g.Left + " px, each "
                    + g.ColumnWidth.ToString("0.#", CultureInfo.InvariantCulture) + " px wide" + (hOn ? ", scrolled sideways " + g.HScroll + " px" : ""));
                Say("OK   5. The schedule shows view \"" + shown.Name + "\": " + markDay.Names(shown));
                Say("OK   6. Open Dental's own hour and chair lines are where the rules say");
                bool linesOk = true;
                var chairNames = new List<string>();
                foreach (long c in shown.Chairs) chairNames.Add(markDay.ChairName[c]);

                int chair, start;
                if (bookAt >= 0)
                {
                    if (PointFor(g, shown, markDay.Date.AddMinutes(bookAt), bookChair, bookMinutes) == null) return 1;
                    chair = shown.Chairs.IndexOf(bookChair);
                    start = bookAt;
                }
                else if (!g.FindFree(markDay.Busy(shown), bookMinutes, 9 * 60, 30, out chair, out start))
                {
                    Say("--   7. No free half hour on screen today from 9:00");
                    if (!Private) bmp.Save(Path.Combine(dir, "Mark.png"), ImageFormat.Png);
                    return 1;
                }
                TimeSpan t = TimeSpan.FromMinutes(start);
                expectedStart = markDay.Date.Add(t);
                expectedChair = shown.Chairs[chair];
                float top = g.Y(t), bottom = g.Y(t.Add(TimeSpan.FromMinutes(30)));
                float left = g.ChairLeft(chair), right = g.ChairLeft(chair + 1);
                int clickX = bookDouble ? g.NewSpotX(chair) : (int)Math.Round(left + g.ColumnWidth / 2), clickY = (int)Math.Round(top + g.RowHeight / 2);
                TimeSpan back = g.TimeAt(clickY);
                int backChair = g.ChairAt(clickX);
                bool roundTrip = back == t && backChair == chair;
                Say("OK   7. Free: " + markDay.Date.Add(t).ToString("h:mm tt", CultureInfo.InvariantCulture) + " to "
                    + markDay.Date.Add(t).AddMinutes(30).ToString("h:mm tt", CultureInfo.InvariantCulture) + " in " + chairNames[chair]);
                Say((roundTrip ? "OK   8. " : "--   8. ") + "A double-click at (" + clickX + ", " + clickY + ") on the schedule would read, by Open Dental's rules, as "
                    + markDay.Date.Add(back).ToString("h:mm tt", CultureInfo.InvariantCulture) + " in " + chairNames[backChair]);

                using (Graphics gr = Graphics.FromImage(bmp))
                using (var pen = new Pen(Color.Red, 3))
                using (var thin = new Pen(Color.Red, 1))
                {
                    gr.DrawRectangle(pen, left + dx + 2, top + dy + 1, right - left - 4, bottom - top - 2);
                    int cx = clickX + dx, cy = clickY + dy;
                    gr.DrawLine(thin, cx - 8, cy, cx + 8, cy);
                    gr.DrawLine(thin, cx, cy - 8, cx, cy + 8);
                }
                string file = Path.Combine(dir, "Mark.png");
                if (!Private) bmp.Save(file, ImageFormat.Png);
                Say("     picture: " + file);
                Say("     (red box = the free half hour; red cross = where a double-click would go)");
                if (!(linesOk && roundTrip)) return 1;
                if (!probeMode) return 0;
                return Probe(main, sched, clickX, clickY);
            }
        }
    }

    public static partial class OwnLogin
    {
        public static IDbConnection OpenDatabase()
        {
            string[] login = Load();
            if (login == null) throw new Stop("Profound's database login isn't made yet: run  .\\agent\\odbridge\\ProfoundOD.exe setup-database");
            string[] sd = OD.ServerAndDatabase();
            IDbConnection con = Open(sd[0], login[0], login[1]);
            con.ChangeDatabase(sd[1]);
            return con;
        }

        public static List<object[]> Rows(IDbConnection con, string sql)
        {
            var list = new List<object[]>();
            using (IDbCommand c = con.CreateCommand())
            {
                c.CommandText = sql;
                using (IDataReader r = c.ExecuteReader())
                    while (r.Read())
                    {
                        var row = new object[r.FieldCount];
                        r.GetValues(row);
                        list.Add(row);
                    }
            }
            return list;
        }
    }
}

namespace Profound
{
    // A holder so a UI Automation part can come back from Uia.Timed (which can return null on a time-out).
    public class AutomationElementRef
    {
        public System.Windows.Automation.AutomationElement E;
        public AutomationElementRef(System.Windows.Automation.AutomationElement e) { E = e; }
    }
}
