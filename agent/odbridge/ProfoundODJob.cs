// Jobs: what the clinic program asks for, one at a time.   ProfoundOD.exe job --in <file> --out <file>
//
// IN: a UTF-8 text file, one "key=value" per line.
//   do=book          pat, date (yyyy-MM-dd), time (HH:mm), chair (OperatoryNum); prov, new (yes/no), pattern, codes (spaces)
//   do=new_patient   first, last; phone, email, birthdate, gender (Male/Female); then as book (always with an appointment)
//   do=move          apt, date, time; chair, pattern, keep (confirmation DefNum to give back when finishing a stopped move)
//   do=confirm       apt, status (Open Dental's name for it)
//   do=break         apt, type (Missed/Cancelled), then (unscheduled/leave)
//   do=details       pat; birthdate, phone, email (only empty fields are filled)
//   do=procedures    apt, codes (the whole list the appointment should have)
// OUT: one line of JSON: { "result", "apt", "pat", "changed", "why" }
//   done        it's in Open Dental as asked, read back
//   already     it was so before: nothing was opened (a job sent twice changes nothing the second time)
//   refused     it can't be done as asked (a blockout, no such chair, ...); nothing was changed
//   taken       a booking whose time isn't free, or was taken while it was being filled in: no appointment was made. A new
//               patient can be in Open Dental already ("pat"); booking them again uses that one
//   retry       Open Dental wasn't ready; nothing was changed
//   failed      stopped on the way; the database shows nothing was changed
//   unfinished  stopped on the way and something was changed: somebody must look ("why" says where it stopped)
//
// No patient's name, phone, email or birthdate goes into the output, the log or a file, and no picture is kept.
// "ui-job --name N" runs jobs\N.txt next to the program for the tests: only test lewis and "Profoundtest" patients.
using System;
using System.Collections.Generic;
using System.Data;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

namespace Profound
{
    static partial class HiddenDesktop
    {
        const string TestLast = "Profoundtest";
        static bool RealPatients;             // only "job": the tests can't reach a real patient
        public static bool Private;           // a job: nothing about the patient is written down
        static readonly List<string> hide = new List<string>();
        static string trouble = "";           // the first thing that stopped the job
        static bool touched;                  // the checks passed: Open Dental was worked in

        static bool MayTouch(long pat, string last)
        {
            if (RealPatients || pat == TestPatient || last == TestLast) return true;
            Say("STOPPED: patient " + pat + " isn't test lewis or a made-up test patient (last name " + TestLast + ")");
            return false;
        }

        public static void Hide(string text)
        {
            text = (text ?? "").Trim();
            if (text.Length >= 2 && !hide.Contains(text)) { hide.Add(text); hide.Sort(delegate (string a, string b) { return b.Length.CompareTo(a.Length); }); }
        }

        // A line of the report without anything about a patient (also one whose window opened by surprise)
        public static string Masked(string line)
        {
            line = Regex.Replace(line, @"(Edit (?:Planned )?Appointment - ).+?( on (?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day)", "$1[patient]$2");
            line = Regex.Replace(line, "(Edit (?:Planned )?Appointment - )(?!\\[patient\\])[^\"]+", "$1[patient]");
            line = Regex.Replace(line, "(Appointments for )[^\"]+", "$1[patient]");
            line = Regex.Replace(line, "(Open Dental \\{[^}]*\\} - )(?!Developer)[^\"]*", "$1[patient]");
            line = Regex.Replace(line, @"[^\s""=]+@[^\s"",;]+", "[email]");
            line = Regex.Replace(line, @"\(?\b\d{3}\)?[-. ]?\d{3}[-. ]\d{4}\b", "[phone]");
            foreach (string h in hide) line = Regex.Replace(line, @"(?<![\p{L}\d])" + Regex.Escape(h) + @"(?![\p{L}\d])", "[patient]", RegexOptions.IgnoreCase);
            return line;
        }

        // Dec 23 (a booking took 36 s as a service, 14 in the tests): which steps took the time. "1.6 N4. Pressed Add Pt" =
        // 1.6 s passed before that line was written. Without anything in quotes and masked like the report: no patient in it.
        static readonly System.Diagnostics.Stopwatch jobClock = new System.Diagnostics.Stopwatch();
        static double lastLine;
        static readonly List<string> slowSteps = new List<string>();

        static void Timing(string line)
        {
            if (!jobClock.IsRunning || line.Trim() == "") return;
            double now = jobClock.Elapsed.TotalSeconds, took = now - lastLine;
            lastLine = now;
            if (took < 0.25 || slowSteps.Count >= 40) return;
            string t = Regex.Replace(Masked(OD.Clean(line)), "\"[^\"]*\"", "").Replace("OK ", "").Replace("== ", "").Split('=')[0].Trim();     // (what was typed comes after a =)
            slowSteps.Add(took.ToString("0.0", CultureInfo.InvariantCulture) + " " + (t.Length > 38 ? t.Substring(0, 38) : t));
        }

        static void Watch(string line)        // every line of the report comes by here
        {
            Timing(line);
            if (trouble == "" && (line.StartsWith("STOPPED") || line.StartsWith("FAILED") || line.StartsWith("ATTENTION"))) trouble = line;
        }

        public static Dictionary<string, string> ReadJob(string text)
        {
            var d = new Dictionary<string, string>();
            foreach (string l in text.Replace("\r", "").Split('\n'))
            {
                int i = l.IndexOf('=');
                if (i > 0) d[l.Substring(0, i).Trim().ToLowerInvariant()] = l.Substring(i + 1).Trim();
            }
            return d;
        }

        public static string Json(string s)
        {
            var b = new StringBuilder("\"");
            foreach (char c in s ?? "")
            {
                if (c == '"' || c == '\\') b.Append('\\').Append(c);
                else if (c < ' ' || c > '~') b.Append("\\u").Append(((int)c).ToString("x4"));
                else b.Append(c);
            }
            return b.Append('"').ToString();
        }

        static string Get(Dictionary<string, string> j, string key) { string v; return j.TryGetValue(key, out v) ? v : ""; }
        static long Num(Dictionary<string, string> j, string key) { long n; return long.TryParse(Get(j, key), out n) ? n : 0; }

        // As Open Dental writes a new patient's name (Patients.CreateNewPatientNameHelper)
        public static string FirstBig(string s) { s = (s ?? "").Trim(); return s == "" ? "" : s.Substring(0, 1).ToUpper() + s.Substring(1); }

        // The digits Open Dental would get: 10 for the USA and Canada, whatever the country code in front
        public static string Phone10(string s)
        {
            string d = Digits(s);
            return d.Length == 11 && d[0] == '1' ? d.Substring(1) : d;
        }

        // Everything a job may change about a patient, as one text: the same before and after = nothing was changed
        static string PatientState(long pat, string last, string first)
        {
            var b = new StringBuilder();
            using (IDbConnection con = OwnLogin.OpenDatabase())
            {
                string who = pat > 0 ? "=" + pat : " IN (SELECT PatNum FROM patient WHERE LName=" + Quote(last) + " AND FName=" + Quote(first) + " AND PatStatus<>4)";
                foreach (string sql in new[] {
                    "SELECT PatNum, LName, FName, Birthdate, PatStatus, WirelessPhone, Email, Gender FROM patient WHERE PatStatus<>4 AND PatNum" + who + " ORDER BY PatNum",
                    "SELECT AptNum, AptDateTime, Op, AptStatus, Pattern, Confirmed, ProvNum, IsNewPatient FROM appointment WHERE PatNum" + who + " ORDER BY AptNum",
                    "SELECT ProcNum, AptNum, ProcStatus, CodeNum FROM procedurelog WHERE PatNum" + who + " AND ProcStatus<>6 ORDER BY ProcNum" })
                    foreach (object[] r in OwnLogin.Rows(con, sql))
                    {
                        foreach (object v in r) b.Append(Convert.ToString(v, CultureInfo.InvariantCulture)).Append('\u0001');
                        b.Append('\n');
                    }
            }
            return b.ToString();
        }

        static string JobProblem(Dictionary<string, string> j, out DateTime when, out DateTime birth)
        {
            when = DateTime.MinValue; birth = DateTime.MinValue;
            string what = Get(j, "do");
            if (Array.IndexOf(new[] { "book", "new_patient", "move", "confirm", "break", "details", "procedures" }, what) < 0) return "unknown job \"" + what + "\"";
            bool timed = what == "book" || what == "new_patient" || what == "move";
            if (timed && !DateTime.TryParseExact(Get(j, "date") + " " + Get(j, "time"), "yyyy-MM-dd HH:mm", CultureInfo.InvariantCulture, DateTimeStyles.None, out when)) return "date or time isn't right";
            if ((what == "book" || what == "details") && Num(j, "pat") <= 0) return "no patient";
            if ((what == "book" || what == "new_patient") && Num(j, "chair") <= 0) return "no chair";
            if ((what == "move" || what == "confirm" || what == "break" || what == "procedures") && Num(j, "apt") <= 0) return "no appointment";
            if (what == "new_patient" && (Get(j, "first") == "" || Get(j, "last") == "")) return "a new patient needs a first and a last name";
            if (what == "confirm" && Get(j, "status") == "") return "no status";
            if (what == "procedures" && Get(j, "codes") == "") return "no codes";
            if (what == "break" && Get(j, "type") != "Missed" && Get(j, "type") != "Cancelled") return "type must be Missed or Cancelled";
            if (what == "break" && Get(j, "then") != "unscheduled" && Get(j, "then") != "leave") return "then must be unscheduled or leave";
            if (!Regex.IsMatch(Get(j, "pattern"), "^[X/]{0,96}$")) return "pattern isn't right";
            if (!Regex.IsMatch(Get(j, "codes"), "^[A-Za-z0-9. ]*$")) return "codes aren't right";
            if (Get(j, "gender") != "" && Get(j, "gender") != "Male" && Get(j, "gender") != "Female") return "gender must be Male or Female";
            string b = Get(j, "birthdate");
            if (b != "" && (!DateTime.TryParseExact(b, "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out birth) || birth.Year < 1890 || birth > DateTime.Today)) return "birthdate isn't right";
            if (timed && !DayInReach(when, DateTime.Today)) return "the day must be from " + MaxBack + " days ago up to " + MaxDays + " days ahead";
            return null;
        }

        public static string RunJob(string folder, string args, string text, bool real)
        {
            RealPatients = real;
            Private = true;
            jobClock.Start();
            Dictionary<string, string> j = ReadJob(text);
            foreach (string k in new[] { "first", "last", "email", "phone", "birthdate" }) Hide(Get(j, k));
            DateTime when, birth;
            string what = Get(j, "do"), result, bad = JobProblem(j, out when, out birth);
            long pat = Num(j, "pat"), apt = Num(j, "apt");
            bool changed = false;
            string first = FirstBig(Get(j, "first")), last = FirstBig(Get(j, "last")), phone = Phone10(Get(j, "phone")), email = Get(j, "email");
            try
            {
                if (bad != null) { trouble = "STOPPED: " + bad; Say(trouble); return Answered("refused", apt, pat, false); }
                if (birth.Year > 1880) { Hide(birth.ToString("M/d/yyyy", CultureInfo.InvariantCulture)); Hide(birth.ToString("MM/dd/yyyy", CultureInfo.InvariantCulture)); Hide(birth.ToString(CultureInfo.CurrentCulture.DateTimeFormat.ShortDatePattern, CultureInfo.CurrentCulture)); }
                using (IDbConnection con = OwnLogin.OpenDatabase())
                {
                    if (apt > 0)
                    {
                        object p = OwnLogin.Scalar(con, "SELECT PatNum FROM appointment WHERE AptNum=" + apt);
                        if (p == null) { trouble = "STOPPED: there's no appointment " + apt; Say(trouble); return Answered("refused", apt, pat, false); }
                        pat = Convert.ToInt64(p);
                    }
                    // A new patient sent a second time (the first answer got lost): they're there already. The server's own rule:
                    // the same first and last name plus the same phone or email.
                    if (what == "new_patient")
                    {
                        if (!MayTouch(0, last)) return Answered("refused", 0, 0, false);
                        foreach (object[] r in OwnLogin.Rows(con, "SELECT PatNum, HmPhone, WkPhone, WirelessPhone, Email FROM patient WHERE PatStatus IN (0,1,2,6) AND LName=" + Quote(last) + " AND FName=" + Quote(first)))
                        {
                            bool same = email != "" && string.Equals(Convert.ToString(r[4]).Trim(), email, StringComparison.OrdinalIgnoreCase);
                            for (int i = 1; i <= 3; i++) if (phone != "" && Phone10(Convert.ToString(r[i])) == phone) same = true;
                            if (same) { pat = Convert.ToInt64(r[0]); what = "book"; Say("     this patient is in Open Dental already (patient " + pat + "): only the appointment is made"); break; }
                        }
                    }
                    if (what == "book")
                    {
                        object there = OwnLogin.Scalar(con, "SELECT AptNum FROM appointment WHERE PatNum=" + pat + " AND AptStatus=1 AND Op=" + Num(j, "chair") + " AND AptDateTime='" + when.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) + "' LIMIT 1");
                        if (there != null) { Say("OK   ALREADY: appointment " + there + " is there"); return Answered("already", Convert.ToInt64(there), pat, false); }
                    }
                    if (apt > 0 && what == "break")
                    {
                        int st = Convert.ToInt32(OwnLogin.Scalar(con, "SELECT AptStatus FROM appointment WHERE AptNum=" + apt));
                        if (st == 5 || st == 3) { Say("OK   ALREADY: appointment " + apt + " is " + (st == 5 ? "broken" : "on the Unscheduled List")); return Answered("already", apt, pat, false); }
                    }
                    if (apt > 0 && what == "confirm")
                    {
                        object same = OwnLogin.Scalar(con, "SELECT 1 FROM appointment a JOIN definition d ON d.DefNum=a.Confirmed WHERE a.AptNum=" + apt + " AND (d.ItemName=" + Quote(Get(j, "status")) + " OR d.ItemValue=" + Quote(Get(j, "status")) + ")");
                        if (same != null) { Say("OK   ALREADY: appointment " + apt + " has that status"); return Answered("already", apt, pat, false); }
                    }
                    if (pat > 0) foreach (object[] r in OwnLogin.Rows(con, "SELECT LName, FName, Preferred, WirelessPhone, HmPhone, WkPhone, Email FROM patient WHERE PatNum=" + pat)) foreach (object v in r) Hide(Convert.ToString(v));
                }
                string before = PatientState(pat, last, first);
                Attach = what != "details";              // that one needs the Family module: its own copy of Open Dental
                string chair = Num(j, "chair") > 0 ? "#" + Num(j, "chair") : null;
                jobDay = when.Date;                      // the day itself, not "so many days from today": midnight can't move it
                int code = 1, days = (when.Date - DateTime.Today).Days, at = when.Hour * 60 + when.Minute;
                bool? isNew = Get(j, "new") == "" ? (bool?)null : Get(j, "new") == "yes";
                if (what == "book" || what == "new_patient" || what == "move") MayDouble(Get(j, "double") == "yes");
                if (what == "book") code = Wants(Num(j, "prov"), isNew, Get(j, "pattern"), Get(j, "codes")) ? BookLook(folder, args, days, pat, at, chair) : 1;
                else if (what == "new_patient")
                {
                    npLast = last; npPhone = phone; npEmail = email;
                    if (birth.Year > 1880) npBirth = birth; else NoBirthdate = true;
                    code = Wants(Num(j, "prov"), isNew, Get(j, "pattern"), Get(j, "codes")) ? NewPatientLook(folder, args, days, true, first, at, chair, Get(j, "gender")) : 1;
                    if (npPatNum > 0) pat = npPatNum;
                }
                else if (what == "move") code = MoveLook(folder, args, apt, when, chair, Get(j, "pattern"), Num(j, "keep"));
                else if (what == "confirm") code = ConfirmLook(folder, args, apt, Get(j, "status"));
                else if (what == "break") code = BreakLook(folder, args, apt, Get(j, "type"), Get(j, "then") == "unscheduled");
                else if (what == "details") code = BirthLook(folder, args + " \"PatNum=" + pat + "\" \"Module=family\"", pat, birth, phone, email);
                else code = ProcsWanted(folder, args, apt, Get(j, "codes"));
                changed = PatientState(what == "new_patient" ? 0 : pat, last, first) != before;
                if (what == "new_patient" && code != 0 && changed && pat <= 0) using (IDbConnection con = OwnLogin.OpenDatabase())
                    pat = Convert.ToInt64(OwnLogin.Scalar(con, "SELECT COALESCE(MAX(PatNum),0) FROM patient WHERE PatStatus<>4 AND PatNum>" + npMaxPatBefore + " AND LName=" + Quote(last) + " AND FName=" + Quote(first)));
                if (apt == 0 && (what == "book" || what == "new_patient") && pat > 0) using (IDbConnection con = OwnLogin.OpenDatabase())
                    apt = Convert.ToInt64(OwnLogin.Scalar(con, "SELECT COALESCE(MAX(AptNum),0) FROM appointment WHERE PatNum=" + pat + " AND AptStatus=1 AND AptDateTime='" + when.ToString("yyyy-MM-dd HH:mm:ss", CultureInfo.InvariantCulture) + "'"));
                result = code == 0 ? (changed ? "done" : "already") : timeTaken && apt == 0 ? "taken" : changed ? "unfinished" : code == 3 ? "retry" : touched ? "failed" : "refused";
            }
            catch (Stop e) { trouble = "STOPPED: " + e.Message; result = touched ? "unfinished" : "retry"; }
            catch (Exception e) { if (trouble == "") trouble = "FAILED: " + e.GetType().Name + ": " + e.Message; result = touched ? "unfinished" : "retry"; }
            return Answered(result, apt, pat, changed);
        }

        static string Answered(string result, long apt, long pat, bool changed)
        {
            string why = result == "done" || result == "already" ? "" : Regex.Replace(Masked(OD.Clean(trouble)), "^(STOPPED|FAILED|ATTENTION)[^:]*: ", "");
            return "{\"result\": " + Json(result) + ", \"apt\": " + apt + ", \"pat\": " + pat + ", \"changed\": " + (changed ? "true" : "false") + ", \"why\": " + Json(why)
                + ", \"slow\": " + Json(string.Join(" | ", slowSteps.ToArray())) + "}";
        }

        // Chairs come as "#<number>" from a job (names can repeat), by name in the tests
        static long ChairFrom(Day day, string chair)
        {
            long n;
            if (chair.StartsWith("#") && long.TryParse(chair.Substring(1), out n)) return day.ChairName.ContainsKey(n) ? n : -1;
            foreach (var kv in day.ChairName) if (string.Equals(kv.Value, chair, StringComparison.OrdinalIgnoreCase)) return kv.Key;
            return -1;
        }
    }
}
