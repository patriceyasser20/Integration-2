// Profound: Open Dental on a hidden desktop (option 6), step 1: "ui-look".
//
// Starts a second copy of Open Dental on a separate, hidden Windows desktop, the way a person would start it
// (no special arguments, no sign-in), waits for its first window, and writes down what's there: each window's title,
// its parts (buttons, boxes, lists) and a picture of it. Then it closes that copy and the hidden desktop.
//
// It does NOT sign in, does NOT click or type anything, and changes no patient or appointment. The copy of Open
// Dental the front desk uses is never touched (only the copy this started is closed). Nothing shows on the screen.
//
// C# 5, .NET 4.x, x86: built by build.cmd with Windows' own compiler, together with ProfoundOD.cs.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace Profound
{
    public static partial class HiddenDesktop
    {
        // ── Windows functions ─────────────────────────────────────────────────
        delegate bool EnumProc(IntPtr hwnd, IntPtr lParam);

        [StructLayout(LayoutKind.Sequential)]
        struct RECT { public int Left, Top, Right, Bottom; }

        [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
        struct STARTUPINFO
        {
            public int cb;
            public string lpReserved;
            public string lpDesktop;
            public string lpTitle;
            public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags;
            public short wShowWindow, cbReserved2;
            public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
        }

        [StructLayout(LayoutKind.Sequential)]
        struct PROCESS_INFORMATION { public IntPtr hProcess, hThread; public int dwProcessId, dwThreadId; }

        [DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        static extern IntPtr CreateDesktop(string lpszDesktop, IntPtr lpszDevice, IntPtr pDevmode, int dwFlags,
                                           uint dwDesiredAccess, IntPtr lpsa);
        [DllImport("user32.dll", SetLastError = true)] static extern bool CloseDesktop(IntPtr hDesktop);
        [DllImport("user32.dll", SetLastError = true)] static extern bool SetThreadDesktop(IntPtr hDesktop);
        [DllImport("user32.dll", SetLastError = true)] static extern IntPtr GetThreadDesktop(uint threadId);
        [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
        [DllImport("user32.dll", SetLastError = true)] static extern bool EnumDesktopWindows(IntPtr hDesktop, EnumProc f, IntPtr l);
        [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr parent, EnumProc f, IntPtr l);
        [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr hwnd, StringBuilder s, int n);
        [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr hwnd, StringBuilder s, int n);
        [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
        [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr hwnd, out RECT r);
        [DllImport("user32.dll")] static extern IntPtr GetParent(IntPtr hwnd);
        [DllImport("user32.dll")] static extern int GetDlgCtrlID(IntPtr hwnd);
        [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr hwnd, IntPtr hdc, uint flags);
        [DllImport("user32.dll")] static extern bool PostMessage(IntPtr hwnd, uint msg, IntPtr w, IntPtr l);
        [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
        static extern bool CreateProcess(string app, StringBuilder cmd, IntPtr pa, IntPtr ta, bool inherit, uint flags,
                                         IntPtr env, string dir, ref STARTUPINFO si, out PROCESS_INFORMATION pi);
        [DllImport("kernel32.dll", SetLastError = true)] static extern bool CloseHandle(IntPtr h);

        const uint GENERIC_ALL = 0x10000000;
        const uint WM_CLOSE = 0x0010;
        const uint PW_RENDERFULLCONTENT = 0x00000002;
        const string DesktopName = "ProfoundOpenDental";              // the copy kept running by serve
        // A copy started for one job (no --attach) gets its own desktop. Two Open Dentals on one desktop cover each other,
        // and Windows Forms drops a double-click when another window is on top at that point (it checks WindowFromPoint).
        const string OneJobDesktop = "ProfoundOpenDentalOneJob";

        static readonly StringBuilder Report = new StringBuilder();
        public static bool Short;      // --short: the window shows only the steps; the report keeps everything
        static void Say(string line)
        {
            line = OD.Clean(line);
            if (Private) line = Masked(line);
            Watch(line);
            if (Quiet) { Log(line); return; }          // serve in the background: its log file only
            if (!Short || (line.Length > 0 && line[0] != ' ')) Console.WriteLine(line);
            Report.AppendLine(line);
        }

        static string WindowText(IntPtr h)
        {
            var sb = new StringBuilder(512);
            GetWindowText(h, sb, sb.Capacity);
            string t = sb.ToString().Replace("\r", " ").Replace("\n", " ");
            return t.Length > 80 ? t.Substring(0, 80) + "..." : t;
        }

        static string ClassOf(IntPtr h)
        {
            var sb = new StringBuilder(256);
            GetClassName(h, sb, sb.Capacity);
            return sb.ToString();
        }

        static List<IntPtr> TopWindows(IntPtr desk, uint pid)
        {
            var list = new List<IntPtr>();
            EnumDesktopWindows(desk, delegate (IntPtr h, IntPtr l)
            {
                uint p;
                GetWindowThreadProcessId(h, out p);
                if (p == pid && IsWindowVisible(h)) list.Add(h);
                return true;
            }, IntPtr.Zero);
            return list;
        }

        static string Signature(List<IntPtr> windows)
        {
            var parts = new List<string>();
            foreach (IntPtr h in windows) parts.Add(WindowText(h) + "|" + ClassOf(h));
            parts.Sort();
            return string.Join(";", parts.ToArray());
        }

        static int currentPid;
        static IntPtr currentDesk;
        static string startArgs = "";            // Open Dental's own start-up options (sign-in); never written to the report
        static string reportName = "Profound Open Dental look";

        public static int Look(string folder)
        {
            Say("Profound: Open Dental on a hidden desktop, look only (no sign-in, no clicks, nothing changed)");
            return Run(folder);
        }

        // Step 2: signed in as the "Profound" Open Dental user, with Open Dental's own start-up options (ServerName=,
        // DatabaseName=, MySqlUser=, MySqlPassword=, UserName=, OdPassword=). Open Dental then skips "Choose Database" and
        // the sign-in window, and doesn't save these into its settings file (CentralConnections.TrySaveConnectionSettings:
        // "if(isCommandLineArgs) return false"). Still no clicks and nothing changed by Profound; Open Dental itself notes
        // the sign-in in its own history, as it does for any user.
        public static int SignInLook(string folder, string args)
        {
            startArgs = args;
            reportName = "Profound Open Dental signed in";
            Say("Profound: Open Dental on a hidden desktop, signed in as Profound (no clicks, nothing changed)");
            return Run(folder);
        }

        static int Run(string folder)
        {
            Say("Made: " + DateTime.Now.ToString("yyyy-MM-dd HH:mm") + "; " + (Environment.Is64BitProcess ? "64-bit" : "32-bit"));
            string exe = Path.Combine(folder, "OpenDental.exe");
            if (!File.Exists(exe)) { Say("FAILED: OpenDental.exe isn't in " + folder); Save(); return 1; }
            Say("Open Dental: " + exe + " (" + (FileVersionInfo.GetVersionInfo(exe).FileVersion ?? "") + ")");

            int result = 1;
            touched = true;
            // Everything that touches the hidden desktop runs on its own thread, attached to that desktop.
            var t = new Thread(delegate () { result = Attach ? OnKept() : LookOnDesktop(folder, exe); });
            t.SetApartmentState(ApartmentState.STA);
            t.Start();
            t.Join();
            Save();
            return result;
        }

        static int LookOnDesktop(string folder, string exe)
        {
            IntPtr home = GetThreadDesktop(GetCurrentThreadId());   // to come back to before closing the hidden one
            IntPtr desk = CreateDesktop(OneJobDesktop, IntPtr.Zero, IntPtr.Zero, 0, GENERIC_ALL, IntPtr.Zero);
            if (desk == IntPtr.Zero)
            {
                Say("FAILED 1. Couldn't make the hidden desktop (Windows error " + Marshal.GetLastWin32Error() + ")");
                return 1;
            }
            Say("OK   1. Hidden desktop made");
            int pid = 0;
            IntPtr hProcess = IntPtr.Zero;
            try
            {
                if (!SetThreadDesktop(desk))
                    Say("--   Couldn't attach to the hidden desktop (Windows error " + Marshal.GetLastWin32Error() + "); looking from outside it");
                var si = new STARTUPINFO();
                si.cb = Marshal.SizeOf(typeof(STARTUPINFO));
                si.lpDesktop = @"WinSta0\" + OneJobDesktop;
                PROCESS_INFORMATION pi;
                var cmd = new StringBuilder("\"" + exe + "\"" + (startArgs == "" ? "" : " " + startArgs));
                if (!CreateProcess(exe, cmd, IntPtr.Zero, IntPtr.Zero, false, 0, IntPtr.Zero, folder, ref si, out pi))
                {
                    Say("FAILED 2. Couldn't start Open Dental there (Windows error " + Marshal.GetLastWin32Error() + ")");
                    return 1;
                }
                pid = pi.dwProcessId;
                currentPid = pid;
                currentDesk = desk;
                hProcess = pi.hProcess;
                CloseHandle(pi.hThread);
                Say("OK   2. Open Dental started on the hidden desktop (its own copy, number " + pid + ")");

                // Wait for its windows to settle: the same windows for 8 seconds, at most 3 minutes.
                var watch = Stopwatch.StartNew();
                string last = "";
                long stableSince = 0;
                var seen = new List<string>();
                Process proc = Process.GetProcessById(pid);
                while (watch.Elapsed.TotalSeconds < 180)
                {
                    Thread.Sleep(1000);
                    if (proc.HasExited) { Say("--   Open Dental closed by itself after " + (int)watch.Elapsed.TotalSeconds + " s (exit code " + proc.ExitCode + ")"); break; }
                    List<IntPtr> tops = TopWindows(desk, (uint)pid);
                    string sig = Signature(tops);
                    foreach (IntPtr h in tops)
                    {
                        string name = "\"" + WindowText(h) + "\" (" + ClassOf(h) + ")";
                        if (!seen.Contains(name)) { seen.Add(name); Say("     after " + (int)watch.Elapsed.TotalSeconds + " s: window " + name); }
                    }
                    if (sig != last) { last = sig; stableSince = (long)watch.Elapsed.TotalSeconds; }
                    else if (tops.Count > 0 && watch.Elapsed.TotalSeconds - stableSince >= 8 && watch.Elapsed.TotalSeconds >= 15) break;
                }
                List<IntPtr> final = proc.HasExited ? new List<IntPtr>() : TopWindows(desk, (uint)pid);
                if (final.Count == 0)
                    Say("--   3. No window to look at" + (proc.HasExited ? "" : " after 3 minutes"));
                else
                    Say("OK   3. " + final.Count + " window(s) settled after " + (int)watch.Elapsed.TotalSeconds + " s");

                if (markMode) return Dispatch(final);
                string picDir = Path.Combine(Place.Reports, reportName);
                int n = 0;
                foreach (IntPtr h in final)
                {
                    n++;
                    RECT r;
                    GetWindowRect(h, out r);
                    Say("");
                    Say("== Window " + n + ": \"" + WindowText(h) + "\" (" + ClassOf(h) + "), " + (r.Right - r.Left) + " x " + (r.Bottom - r.Top));
                    DescribeChildren(h);
                    string pic = Picture(h, r, picDir, n);
                    Say("   picture: " + pic);
                }
                return final.Count > 0 ? 0 : 1;
            }
            catch (Exception e)
            {
                Say("FAILED: " + e.GetType().Name + ": " + e.Message);
                return 1;
            }
            finally
            {
                Say("");
                Close(desk, pid);
                if (hProcess != IntPtr.Zero) CloseHandle(hProcess);
                if (home != IntPtr.Zero) SetThreadDesktop(home);       // a desktop in use by this thread can't be closed
                if (CloseDesktop(desk)) Say("OK   Hidden desktop closed");
                else Say("--   The hidden desktop closes by itself once nothing runs on it (Windows error " + Marshal.GetLastWin32Error() + ")");
                Say(moveMode || confirmMode || breakMode ? "Only " + bookName + "'s appointment was used (see the steps above for what Open Dental changed)."
                    : procsMode ? "Only appointment " + moveApt + " of " + bookName + " was used (see steps 7-9 for what Open Dental saved)."
                    : birthMode ? "Only the made-up patient " + bookName + " was used (see step 6 for what Open Dental saved)."
                    : newPatMode ? "Only the made-up patient " + bookName + " was added (see N9 for what Open Dental kept)."
                    : bookMode ? "Only " + bookName + " was used (step 17 says whether an appointment was saved)."
                    : pressMode ? "Only test lewis was used; Edit Appointment and every other window were closed as Cancel (see step 11 for what Open Dental kept)."
                    : probeMode ? "One double-click was sent and whatever opened was closed; nothing was saved by Profound (see step 11)."
                    : startArgs == "" ? "Nothing was signed in to, clicked or changed." : "Nothing was clicked, typed or changed.");
            }
        }


        // The job on Open Dental's signed-in main window (a fresh copy, or with --attach the one kept running by serve)
        static int Dispatch(List<IntPtr> final)
        {
            long real = -1;
            try
            {
                if (StartView != "" && !TestView(MainOf(final), out real)) return 1;
                if (dayMode)
                {
                    IntPtr m = MainOf(final), s; View v;
                    if (!GoToDay(m, markDay.Date) || LayoutNow(m, markDay, out s, out v) == null) return 1;
                    Say("OK   " + markDay.Date.ToString("ddd MMM d", CultureInfo.InvariantCulture) + " is shown, the lines are checked, and nothing was clicked on the schedule");
                    return 0;
                }
                return DispatchJob(final);
            }
            finally
            {
                ViewBack(MainOf(final));
                if (real >= 0) Say(ChooseView(MainOf(final), real) ? "OK   test: the view from before the test is back" : "ATTENTION: test: the view wasn't put back");
            }
        }

        static int DispatchJob(List<IntPtr> final)
        {
            if (markMode && eyesMode) return MainOf(final) == IntPtr.Zero ? 1 : EyesOnDesktop(MainOf(final));
            if (markMode && procsMode)
            {
                IntPtr main4 = IntPtr.Zero;
                foreach (IntPtr h in final) if (WindowText(h).StartsWith("Open Dental {")) main4 = h;
                if (main4 == IntPtr.Zero) { Say("STOPPED: Open Dental's main window (signed in) isn't there"); return 1; }
                return ProcsOnDesktop(main4);
            }
            if (markMode && birthMode)
            {
                IntPtr main3 = IntPtr.Zero;
                foreach (IntPtr h in final) if (WindowText(h).StartsWith("Open Dental {")) main3 = h;
                if (main3 == IntPtr.Zero) { Say("STOPPED: Open Dental's main window (signed in) isn't there"); return 1; }
                return BirthOnDesktop(main3);
            }
            if (markMode && breakMode)
            {
                IntPtr main2 = IntPtr.Zero;
                foreach (IntPtr h in final) if (WindowText(h).StartsWith("Open Dental {")) main2 = h;
                if (main2 == IntPtr.Zero) { Say("STOPPED: Open Dental's main window (signed in) isn't there"); return 1; }
                return BreakOnDesktop(main2);
            }
            if (markMode && confirmMode)
            {
                IntPtr main1 = IntPtr.Zero;
                foreach (IntPtr h in final) if (WindowText(h).StartsWith("Open Dental {")) main1 = h;
                if (main1 == IntPtr.Zero) { Say("STOPPED: Open Dental's main window (signed in) isn't there"); return 1; }
                return ConfirmOnDesktop(main1);
            }
            if (markMode && moveMode)
            {
                IntPtr main0 = IntPtr.Zero;
                foreach (IntPtr h in final) if (WindowText(h).StartsWith("Open Dental {")) main0 = h;
                if (main0 == IntPtr.Zero) { Say("STOPPED: Open Dental's main window (signed in) isn't there"); return 1; }
                return MoveOnDesktop(main0);
            }
            {
                IntPtr main = IntPtr.Zero;
                foreach (IntPtr h in final) if (WindowText(h).StartsWith("Open Dental {")) main = h;
                if (main == IntPtr.Zero) { Say("STOPPED: Open Dental's main window (signed in) isn't there"); return 1; }
                return MarkOnDesktop(main);
            }
        }

        static void DescribeChildren(IntPtr top)
        {
            int count = 0;
            EnumChildWindows(top, delegate (IntPtr h, IntPtr l)
            {
                count++;
                if (count > 400) return false;
                int depth = 0;
                for (IntPtr p = GetParent(h); p != IntPtr.Zero && p != top && depth < 20; p = GetParent(p)) depth++;
                string text = WindowText(h);
                Say("   " + new string(' ', depth * 2) + "- " + ClassOf(h) + (text != "" ? " \"" + text + "\"" : "")
                    + " id=" + GetDlgCtrlID(h) + (IsWindowVisible(h) ? "" : " (hidden)"));
                return true;
            }, IntPtr.Zero);
            if (count == 0) Say("   (no separate parts: drawn by Open Dental itself)");
            if (count > 400) Say("   (more parts not listed)");
        }

        static string Picture(IntPtr h, RECT r, string dir, int n) { return Picture(h, r, dir, n.ToString(), PW_RENDERFULLCONTENT); }

        static string Picture(IntPtr h, RECT r, string dir, string n, uint flags)
        {
            int w = r.Right - r.Left, ht = r.Bottom - r.Top;
            if (Private) return "not kept";
            if (w <= 0 || ht <= 0 || w > 8000 || ht > 8000) return "none (size " + w + " x " + ht + ")";
            try
            {
                Directory.CreateDirectory(dir);
                string file = Path.Combine(dir, "Window " + n + ".png");
                using (var bmp = new Bitmap(w, ht))
                {
                    if (flags == PW_RENDERFULLCONTENT) Shoot(h, bmp);
                    else
                    using (Graphics g = Graphics.FromImage(bmp))
                    {
                        IntPtr hdc = g.GetHdc();
                        try { PrintWindow(h, hdc, flags); }
                        finally { g.ReleaseHdc(hdc); }
                    }
                    bmp.Save(file, ImageFormat.Png);
                }
                return file;
            }
            catch (Exception e) { return "none (" + e.GetType().Name + ": " + e.Message + ")"; }
        }

        static void Close(IntPtr desk, int pid)
        {
            if (pid == 0) return;
            Process proc;
            try { proc = Process.GetProcessById(pid); }
            catch (ArgumentException) { Say("OK   That copy of Open Dental is already closed"); return; }
            if (proc.HasExited) { Say("OK   That copy of Open Dental is already closed"); return; }
            // Politely first, as clicking the X would: only the windows of the copy this started.
            foreach (IntPtr h in TopWindows(desk, (uint)pid)) PostMessage(h, WM_CLOSE, IntPtr.Zero, IntPtr.Zero);
            if (proc.WaitForExit(15000)) { Say("OK   That copy of Open Dental closed"); return; }
            try
            {
                proc.Kill();
                proc.WaitForExit(10000);
                Say("OK   That copy of Open Dental was stopped (it didn't close by itself within 15 s)");
            }
            catch (Exception e) { Say("FAILED to stop that copy of Open Dental (number " + pid + "): " + e.Message); }
        }

        static void Save()
        {
            if (Private) return;
            try
            {
                string file = Path.Combine(Place.Reports, reportName + ".txt");
                File.WriteAllText(file, Report.ToString(), Encoding.UTF8);
                Console.WriteLine();
                Console.WriteLine("Saved: " + file);
            }
            catch (Exception e) { Console.WriteLine("Couldn't save the report: " + e.Message); }
        }
    }
}
