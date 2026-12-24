// ui-newpatient: a NEW patient through Open Dental's own windows, the way the front desk adds one from the schedule:
// double-click a free spot -> Select Patient -> type last name, first name, birthdate -> Add Pt (Open Dental writes the
// patient at once, status "Deleted") -> Edit Patient Information: mobile phone and email -> Save (status becomes
// Patient) -> Open Dental goes straight to a new appointment on the double-clicked spot (ControlAppt
// ApptMainAreaDoubleClicked, IsNewPatientAdded) -> without --book that Edit Appointment is closed as Cancel (Open Dental
// deletes the appointment); with --book it gets an Exam and Save, like ui-book.
// If anything stops inside Edit Patient Information, the window is closed as Cancel, and Open Dental deletes the
// half-made patient (FormPatientEdit_Closing, IsNew).
// The patient is made up: last name Profoundtest, first name Run<month day hour minute>, so every run is a new name
// and Open Dental's "This patient might already exist" question never comes up.
using System;
using System.Collections.Generic;
using System.Data;
using System.Globalization;
using System.Text;
using System.Threading;
using System.Windows.Automation;

namespace Profound
{
    static partial class HiddenDesktop
    {
        static bool newPatMode, newPatAdded, newPatSaved, newPatStopped;
        static string npLast = "Profoundtest", npFirst = "", npPhone = "5555550142", npEmail = "profoundtest@example.com";
        static DateTime npBirth = new DateTime(1990, 1, 15);
        public static bool NoBirthdate;       // --no-birthdate: the new patient is made without one (to test ui-birthdate)
        public static void NoContact() { npPhone = ""; npEmail = ""; }   // --no-contact: without phone and email (to test ui-details)
        static string npGender = "";          // "Male" or "Female"; "" = as Open Dental sets it
        static long npMaxPatBefore, npPatNum;
        static long bookPat = TestPatient;      // whose appointment the booking read-back looks for
        static string bookName = "test lewis";  // how Edit Appointment's title names that patient

        public static int NewPatientLook(string folder, string args, int days, bool book, string first, int at, string chair, string gender)
        {
            bookAt = at;
            bookChairName = chair;
            npGender = gender;
            newPatMode = true;
            npFirst = string.IsNullOrEmpty(first) ? "Run" + DateTime.Now.ToString("MMddHHmm", CultureInfo.InvariantCulture) : first;
            bookName = npFirst + " " + npLast;
            bookPat = -1;
            using (IDbConnection con = OwnLogin.OpenDatabase())
                npMaxPatBefore = Convert.ToInt64(OwnLogin.Scalar(con, "SELECT COALESCE(MAX(PatNum),0) FROM patient"));
            pressMode = true;
            probeMode = true;
            bookMode = book;
            daysAhead = days;
            return MarkLook(folder, args);
        }

        static AutomationElementRef WpfBox(AutomationElementRef root, string name)
        {
            string err;
            return Uia.Timed(delegate () { var f = Uia.Find(root.E, name); return f == null ? null : new AutomationElementRef(Uia.Find(f, "textBox")); }, 10, out err);
        }

        // Select Patient: the three boxes, then Add Pt. True once Edit Patient Information opened.
        static bool AddNewTestPatient(IntPtr win, List<IntPtr> known)
        {
            string err;
            var root = Uia.Timed(delegate () { return new AutomationElementRef(AutomationElement.FromHandle(win)); }, 10, out err);
            if (root == null) { Say("--   Couldn't read Select Patient: " + err); return false; }
            string birth = npBirth.ToString(CultureInfo.CurrentCulture.DateTimeFormat.ShortDatePattern, CultureInfo.CurrentCulture);
            var boxes = new List<AutomationElement>(); var texts = new List<string>();
            var parts = PartsWithBoxes(root.E, "textPatNum", "textLName", "textFName", "textBirthdate", "butAddPatient");
            foreach (string[] f in new[] { new[] { "textPatNum", "", "" }, new[] { "textLName", npLast, "Last Name" }, new[] { "textFName", npFirst, "First Name" },
                                           new[] { "textBirthdate", birth, "Birthdate" } })
            {
                if (f[2] == "Birthdate" && NoBirthdate) { Say("OK   N3. Birthdate left empty (--no-birthdate)"); continue; }
                AutomationElement b = parts[f[0]];
                if (b == null) { if (f[2] == "") continue; Say("STOPPED: Select Patient's " + f[2] + " box wasn't found"); return false; }
                boxes.Add(b); texts.Add(f[1]);
            }
            if (!PutAll(boxes, texts)) { Say("STOPPED: couldn't put the new patient's name and birthdate in Select Patient"); return false; }
            Say("OK   N1-N3. Last Name, First Name" + (NoBirthdate ? "" : ", Birthdate") + " are in");
            // its list follows what's typed: until it's done
            string list = null;
            Until(1.5, delegate () { string now = Records(root); bool same = now == list; list = now; if (!same) Thread.Sleep(150); return same; });
            AutomationElement add = parts["butAddPatient"];
            if (add == null) { Say("STOPPED: there's no Add Pt button (Open Dental hides it when patients can't be added here)"); return false; }
            // Open Dental's WPF button reacts only to a mouse press (OnMouseDown); posted clicks don't reach WPF on the hidden
            // desktop. Select Patient also presses it on Alt+A (FrmPatientSelect_PreviewKeyDown, IsAltKey), which reads
            // Windows' real Alt state. So: the cursor in one of its boxes, Alt held in Open Dental's own key state, Alt+A.
            bool invoked = Uia.Timed(delegate () { return Uia.Invoke(add); }, 10, out err);
            IntPtr edit = IntPtr.Zero;
            if (invoked) { Say("OK  N4. Pressed Add Pt (the screen-reader way)"); edit = WaitTitled(known, "Edit Patient Information", 15); }
            else
            {
                bool there = CursorIn(boxes);           // typing put it there already: placing it again takes about 2.5 s
                if (there) Say("OK  N4. The cursor is in Select Patient already");
                for (int go = there ? 0 : 1; go < 2 && edit == IntPtr.Zero; go++)
                {
                    if (go == 1)
                    {
                        // A second time only when the first Alt+A surely did nothing: Add Pt writes the patient at once
                        if (there && AddPtStarted(win)) { edit = WaitTitled(known, "Edit Patient Information", 11); break; }
                        err = Cursor(parts["textLName"]);
                        Say(err == null ? "OK  N4. Cursor put in Last Name" : "--  N4. Couldn't put the cursor in Last Name: " + err);
                    }
                    string how = AltKeyHeld(win, 'A');
                    Say((how == null ? "OK  N4. Sent Alt+A with Alt held" : "--  N4. Alt+A with Alt held: " + how));
                    edit = WaitTitled(known, "Edit Patient Information", go == 0 ? 4 : 15);
                }
            }
            if (edit == IntPtr.Zero) { Say("STOPPED: Edit Patient Information didn't open (Add Pt wasn't pressed, so nothing was added)"); return false; }
            if (ClassOf(edit) == "#32770") { Say("--  N5. Open Dental asked something after Add Pt (see the next window)"); return true; }
            newPatAdded = true;
            Say("OK  N5. \"Edit Patient Information\" opened");
            return true;
        }

        // Did Add Pt do anything? Open Dental writes the new patient (as "deleted") before it opens Edit Patient. Also true
        // while it's busy, or when that can't be told: then it's never pressed twice.
        static bool AddPtStarted(IntPtr win)
        {
            if (!Answers(win)) return true;
            try
            {
                using (IDbConnection con = OwnLogin.OpenDatabase())
                    return Convert.ToInt64(OwnLogin.Scalar(con, "SELECT COUNT(*) FROM patient WHERE PatNum>" + npMaxPatBefore + " AND LName=" + Quote(npLast) + " AND FName=" + Quote(npFirst))) > 0;
            }
            catch (Exception) { return true; }
        }

        [System.Runtime.InteropServices.DllImport("user32.dll", SetLastError = true)] static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool fAttach);
        [System.Runtime.InteropServices.DllImport("user32.dll", SetLastError = true)] static extern bool GetKeyboardState(byte[] state);
        [System.Runtime.InteropServices.DllImport("user32.dll", SetLastError = true)] static extern bool SetKeyboardState(byte[] state);
        [System.Runtime.InteropServices.DllImport("user32.dll")] static extern bool PeekMessage(byte[] msg, IntPtr hwnd, uint min, uint max, uint remove);

        // Alt+<letter> to a window on the hidden desktop with Alt really held in its thread's key state: a fresh thread
        // moves to the hidden desktop (no windows yet, so Windows allows it), shares Open Dental's input state
        // (AttachThreadInput), sets Alt down (SetKeyboardState), sends the keys and waits for them to be handled, then
        // puts the key state back and lets go. Null when it went through; else what failed.
        static string AltKeyHeld(IntPtr win, char letter)
        {
            string result = "didn't finish";
            var t = new Thread(delegate ()
            {
                try
                {
                    if (!SetThreadDesktop(currentDesk)) { result = "couldn't move to the hidden desktop (Windows error " + System.Runtime.InteropServices.Marshal.GetLastWin32Error() + ")"; return; }
                    PeekMessage(new byte[64], IntPtr.Zero, 0, 0, 0);       // gives this thread its message queue
                    uint pid;
                    uint od = GetWindowThreadProcessId(win, out pid), me = GetCurrentThreadId();
                    if (!AttachThreadInput(me, od, true)) { result = "couldn't share Open Dental's input (Windows error " + System.Runtime.InteropServices.Marshal.GetLastWin32Error() + ")"; return; }
                    var before = new byte[256];
                    GetKeyboardState(before);
                    try
                    {
                        var held = (byte[])before.Clone();
                        held[0x12] = 0x80; held[0xA4] = 0x80;                  // VK_MENU, VK_LMENU down
                        if (!SetKeyboardState(held)) { result = "couldn't hold Alt (Windows error " + System.Runtime.InteropServices.Marshal.GetLastWin32Error() + ")"; return; }
                        uint alt = MapVirtualKey(0x12, 0), vk = (uint)char.ToUpperInvariant(letter), scan = MapVirtualKey(vk, 0);
                        // posted, like the Enter that works: WPF reads keys in its message loop; Alt stays held until it has
                        PostMessage(win, WM_SYSKEYDOWN, new IntPtr(0x12), new IntPtr((int)(0x20000001u | (alt << 16))));
                        PostMessage(win, WM_SYSKEYDOWN, new IntPtr(vk), new IntPtr((int)(0x20000001u | (scan << 16))));
                        Until(2.5, delegate ()          // until its window opened
                        {
                            foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid)) if (!probeKnown.Contains(h)) return true;
                            return false;
                        });
                        PostMessage(win, WM_SYSKEYUP, new IntPtr(vk), new IntPtr(unchecked((int)(0xE0000001u | (scan << 16)))));
                        result = null;
                    }
                    finally
                    {
                        before[0x12] = 0; before[0xA4] = 0;
                        SetKeyboardState(before);
                        AttachThreadInput(me, od, false);
                    }
                }
                catch (Exception e) { result = e.GetType().Name + ": " + e.Message; }
            });
            t.IsBackground = true;
            t.Start();
            if (!t.Join(20000)) return "no answer within 20 s";
            return result;
        }

        // Waits for a new window whose title starts with `title`; a message box on the way is left for the main loop.
        static IntPtr WaitTitled(List<IntPtr> known, string title, int seconds)
        {
            var watch = System.Diagnostics.Stopwatch.StartNew();
            while (watch.Elapsed.TotalSeconds < seconds)
            {
                Thread.Sleep(50);
                foreach (IntPtr h in TopWindows(currentDesk, (uint)currentPid))
                    if (!known.Contains(h) && (WindowText(h).StartsWith(title) || ClassOf(h) == "#32770")) return h;
            }
            return IntPtr.Zero;
        }

        // Edit Patient Information (WinForms): checks the names, puts mobile phone and email, Save.
        static bool FillNewPatient(IntPtr win)
        {
            string err;
            var root = Uia.Timed(delegate () { return new AutomationElementRef(AutomationElement.FromHandle(win)); }, 10, out err);
            if (root == null) { Say("STOPPED: couldn't read Edit Patient Information: " + err); return false; }
            Dictionary<string, AutomationElement> all = Parts(root.E, "textLName", "textFName", "textPatNum", "textWirelessPhone", "textEmail", "butSave");
            Func<string, AutomationElementRef> part = delegate (string id) { return new AutomationElementRef(all.ContainsKey(id) ? all[id] : null); };
            Func<AutomationElementRef, string> text = delegate (AutomationElementRef b) { string e; return b == null || b.E == null ? null : Uia.Timed(delegate () { return Uia.GetText(b.E); }, 10, out e); };
            string last = text(part("textLName")), first = text(part("textFName"));
            if (last != npLast || first != npFirst)
            { Say("STOPPED: Edit Patient Information shows \"" + first + " " + last + "\", not " + npFirst + " " + npLast); return false; }
            string num = text(part("textPatNum"));
            long pn;
            if (!long.TryParse(num, out pn) || pn <= npMaxPatBefore) { Say("STOPPED: Edit Patient Information's patient number \"" + num + "\" isn't a new one"); return false; }
            bookPat = pn;          // the booking's checks (procedure, read-back) are for this patient
            Say("OK  N6. It shows " + npFirst + " " + npLast + ", patient number " + num);
            foreach (string[] f in new[] { new[] { "textWirelessPhone", npPhone, "Wireless Phone" }, new[] { "textEmail", npEmail, "E-mail" } })
            {
                if (f[1] == "") { Say("OK  N7. " + f[2] + " left empty (--no-contact)"); continue; }
                var b = part(f[0]);
                if (b == null || b.E == null) { Say("STOPPED: no " + f[2] + " box"); return false; }
                string v = f[1];
                Put(b.E, v);
                string now = text(b) ?? "";
                if (Digits(now) != Digits(v) || (f[0] == "textEmail" && now != v))
                { Say("STOPPED: couldn't put " + f[2] + " (it shows \"" + now + "\")"); return false; }
                Say("OK  N7. " + f[2] + " = " + now);
            }
            if (npGender != "")
            {
                IntPtr list = PartWindow(win, "listGender");
                if (list == IntPtr.Zero) { Say("STOPPED: no Gender list"); return false; }
                var lines = new List<int[]>();
                Until(4, delegate () { lines = LinesOf(win, list, 4, 2); return lines.Count >= 2; });
                if (lines.Count < 2) { Say("STOPPED: the Gender list couldn't be read"); return false; }
                RECT lr; GetWindowRect(list, out lr);
                int line = npGender == "Male" ? 0 : 1;            // Open Dental's order: Male, Female, Unknown, Other
                ClickAt(list, lr.Left + 12, (lines[line][0] + lines[line][1]) / 2);
                Answers(win);
                Say("OK  N7. Gender = " + npGender + " (line " + (line + 1) + " of " + lines.Count + ")");
            }
            var save = part("butSave");
            if (save == null || save.E == null) { Say("STOPPED: no Save button"); return false; }
            PressButton(HandleOf(save.E));
            newPatSaved = true;
            Say("OK  N8. Pressed Save");
            return true;
        }

        static string Digits(string s)
        {
            var b = new StringBuilder();
            foreach (char c in s ?? "") if (char.IsDigit(c)) b.Append(c);
            return b.ToString();
        }

        // The questions Open Dental may ask on this path, and the front desk's answer. False: stop.
        static bool NewPatQuestion(IntPtr box)
        {
            var words = new StringBuilder();
            foreach (IntPtr h in Children(box, false)) if (ClassOf(h).IndexOf("STATIC", StringComparison.OrdinalIgnoreCase) >= 0) words.Append(ScreenText(h) + " ");
            string t = words.ToString();
            if (t.IndexOf("status will be set to Prospective", StringComparison.OrdinalIgnoreCase) >= 0) return Answer(box, "status will be set to Prospective", "OK");
            if (t.IndexOf("minutes early at", StringComparison.OrdinalIgnoreCase) >= 0) return Answer(box, "minutes early at", "OK");
            if (t.IndexOf("Texting settings have changed", StringComparison.OrdinalIgnoreCase) >= 0) return Answer(box, "Texting settings have changed", "No");
            // Another patient with this name: the server compared phone and email too, and this isn't them
            if (t.IndexOf("This patient might already exist", StringComparison.OrdinalIgnoreCase) >= 0) return Answer(box, "This patient might already exist", "OK");
            if (t.IndexOf("Required fields are missing", StringComparison.OrdinalIgnoreCase) >= 0)
            {
                Answer(box, "Required fields are missing", "Cancel");
                Say("STOPPED: this Open Dental requires more patient details than name, birthdate, phone and email (Setup > Required Fields); the new patient is not saved");
                return false;
            }
            Answer(box, "\u0001never\u0001", "Cancel");     // anything else: the safe button, then stop
            return false;
        }

        // After the run: what Open Dental kept. True when it is what was asked.
        static bool NewPatReadBack(int aptsBefore, long maxAptBefore)
        {
            bool ok = true;
            using (IDbConnection con = OwnLogin.OpenDatabase())
            {
                List<object[]> pats = OwnLogin.Rows(con, "SELECT PatNum, LName, FName, Birthdate, PatStatus, WirelessPhone, Email, Gender FROM patient WHERE PatNum>" + npMaxPatBefore);
                npPatNum = 0;
                foreach (object[] r in pats)
                {
                    bool ours = Convert.ToString(r[1]) == npLast && Convert.ToString(r[2]) == npFirst;
                    if (!ours) { Say("--   Someone else added patient " + r[0] + " meanwhile (not ours; not read)"); continue; }
                    int st = Convert.ToInt32(r[4]);
                    bool right = !newPatStopped && (st == 0 || st == 6) && (NoBirthdate ? Convert.ToDateTime(r[3]).Year < 1880 : Convert.ToDateTime(r[3]).Date == npBirth)
                                 && Digits(Convert.ToString(r[5])) == npPhone && Convert.ToString(r[6]) == npEmail
                                 && (npGender == "" || Convert.ToInt32(r[7]) == (npGender == "Male" ? 0 : 1));
                    Say((right ? "OK  N9. NEW PATIENT read back: " : (newPatStopped ? "FAILED N9. Left behind after the stop: " : "FAILED N9. Not what was asked: "))
                        + "patient " + r[0] + ", " + r[2] + " " + r[1] + ", born " + (Convert.ToDateTime(r[3]).Year < 1880 ? "(none)" : Convert.ToDateTime(r[3]).ToString("yyyy-MM-dd", CultureInfo.InvariantCulture))
                        + ", status " + st + " (0 = patient, 6 = prospective, 4 = deleted), phone " + r[5] + ", email " + r[6] + ", gender " + r[7] + " (0 = male, 1 = female, 2 = unknown)");
                    if (right) npPatNum = Convert.ToInt64(r[0]); else ok = false;
                }
                if (pats.Count == 0) Say(newPatStopped || !newPatSaved ? "OK  N9. No patient was left behind" : "FAILED N9. No new patient was saved");
                if (npPatNum == 0 && !newPatStopped && newPatSaved) ok = false;
                if (newPatStopped || !newPatSaved) ok = false;
                if (npPatNum != 0 && !bookMode)
                {
                    long n = Convert.ToInt64(OwnLogin.Scalar(con, "SELECT COUNT(*) FROM appointment WHERE PatNum=" + npPatNum));
                    Say((n == 0 ? "OK  N10. " : "FAILED N10. ") + "Appointments for the new patient: " + n + " (Edit Appointment was closed as Cancel, so Open Dental should have deleted it)");
                    if (n != 0) ok = false;
                }
            }
            if (npPatNum != 0) bookPat = npPatNum;
            return ok;
        }
    }
}
