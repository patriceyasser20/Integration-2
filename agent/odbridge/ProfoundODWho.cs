// Whose appointment a job is about. The patient is always picked by number in Open Dental (exactly one record), and every
// window after that must carry the name Open Dental itself builds for that patient (Patients.GetNameFL / GetNameLF:
// preferred name and middle initial included), so a job can never go on in somebody else's window.
// The test commands only work on test lewis (90) and the made-up "Profoundtest" patients.
using System;
using System.Collections.Generic;
using System.Data;
using System.Text;

namespace Profound
{
    static partial class HiddenDesktop
    {
        public const int MaxDays = 300;           // the day label has no year, so never near a year ahead
        public const int MaxBack = 60;            // No Show is marked on the day or soon after

        // Days a job may work on. Only the day counts, never "is this time over?": Dec 23, a 3:30 PM booking was refused as "in the
        // past" because this computer's clock said 5:50 PM (it's in another time zone than the clinic), and a booking that waited
        // while the computer was off can be over too. The server decides what is booked; the patient was told "booked".
        public static bool DayInReach(DateTime day, DateTime today)
        {
            int days = (day.Date - today.Date).Days;
            return days >= -MaxBack && days <= MaxDays;
        }

        static string bookLF = "lewis, test";     // how "Appointments for ..." names the patient (bookName: Edit Appointment)

        static string Spaced(string s) { return s == "" || s.EndsWith(" ") ? s : s + " "; }

        public static string NameFL(string last, string first, string preferred, string middle)
        {
            string s = first;
            if (preferred.Trim() != "") s = Spaced(s) + "'" + preferred + "'";
            if (middle.Trim() != "") s = Spaced(s) + middle;
            return Spaced(s) + last;
        }

        public static string NameLF(string last, string first, string preferred, string middle)
        {
            string s = last;
            if (first != "" || middle != "" || preferred != "") s += ",";
            if (preferred != "") s += " '" + preferred + "'";
            if (first != "") s = Spaced(s) + first;
            if (middle != "") s = Spaced(s) + middle;
            return s;
        }

        // The patient this job is about. False (and said why) when appointments can't be made for them.
        static bool About(IDbConnection con, long pat)
        {
            List<object[]> r = OwnLogin.Rows(con, "SELECT LName, FName, Preferred, MiddleI, PatStatus FROM patient WHERE PatNum=" + pat);
            if (r.Count == 0) { Say("STOPPED: there's no patient " + pat); return false; }
            string last = Convert.ToString(r[0][0]), first = Convert.ToString(r[0][1]), pref = Convert.ToString(r[0][2]), mid = Convert.ToString(r[0][3]);
            if (!MayTouch(pat, last)) return false;
            int st = Convert.ToInt32(r[0][4]);
            if (st == 3 || st == 4 || st == 5) { Say("STOPPED: patient " + pat + " is " + (st == 3 ? "archived" : st == 4 ? "deleted" : "deceased") + " in Open Dental"); return false; }
            bookPat = pat;
            bookName = NameFL(last, first, pref, mid);
            bookLF = NameLF(last, first, pref, mid);
            return true;
        }

        static string FullTitle(IntPtr h)
        {
            var b = new StringBuilder(1024);
            GetWindowText(h, b, b.Capacity);
            return b.ToString();
        }

        static bool IsAppointmentsFor(IntPtr h) { return FullTitle(h).Trim() == ("Appointments for " + bookLF).Trim(); }

        // "Edit Appointment - <name> on <day>, <date and time> | <chair>"
        static bool IsEditFor(string title) { return title.StartsWith("Edit Appointment - " + bookName + " on "); }

        // Open Dental's own notes while booking, with the front desk's answer. Null: not one of them.
        static bool? BookingNote(IntPtr box)
        {
            var words = new StringBuilder();
            foreach (IntPtr h in Children(box, false)) if (ClassOf(h).IndexOf("STATIC", StringComparison.OrdinalIgnoreCase) >= 0) words.Append(ScreenText(h) + " ");
            foreach (string t in new[] { "status will change from Prospective to Patient", "status will be set to Prospective", "minutes early at" })
                if (words.ToString().IndexOf(t, StringComparison.OrdinalIgnoreCase) >= 0) return Answer(box, t, "OK");
            // the provider was changed and has other fees: the procedures get that provider's fees
            if (words.ToString().IndexOf("newly selected provider's fee", StringComparison.OrdinalIgnoreCase) >= 0) return Answer(box, "newly selected provider's fee", "Yes");
            return null;
        }
    }
}
