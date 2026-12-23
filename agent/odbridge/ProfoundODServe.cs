// serve: ONE hidden Open Dental kept running, signed in, for all the jobs (Patrice, Dec 22: "keep one running").
//   ProfoundOD.exe serve           starts the hidden desktop and Open Dental once, then watches it: a copy that closed,
//                                  stopped answering, or was left with a window open after a job is closed and started
//                                  again. Stops when the stop file appears (ProfoundOD.exe ui-serve stop) or on Ctrl+C.
//   ProfoundOD.exe <job> --attach  a job (ui-book, ui-move, ...) on that running copy instead of a fresh one: it finds
//                                  the copy from the state file, checks it is idle (only its main window, answering,
//                                  the Appointments module), presses Today, runs the job, and leaves it running.
// Each job is still its own short process, so nothing from one job can leak into the next. A lock file makes jobs
// wait for each other, and serve never restarts Open Dental while a job holds it.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

namespace Profound
{
    static partial class HiddenDesktop
    {
        public static bool Attach;           // --attach: use the copy kept running by serve
        public static bool Quiet;            // serve --quiet: the log file only

        [DllImport("user32.dll", SetLastError = true)]
        static extern IntPtr OpenDesktop(string name, int flags, bool inherit, uint access);

        static string Home { get { Directory.CreateDirectory(Place.Data); return Place.Data; } }
        static string StateFile { get { return Path.Combine(Home, "odbridge_serve.txt"); } }
        static string StopFile { get { return Path.Combine(Home, "odbridge_serve.stop"); } }
        static string LockFile { get { return Path.Combine(Home, "odbridge_job.lock"); } }

        static bool Answers(IntPtr h)
        {
            IntPtr r;
            return SendMessageTimeout(h, 0 /* WM_NULL */, IntPtr.Zero, IntPtr.Zero, 0x0002 /* SMTO_ABORTIFHUNG */, 5000, out r) != IntPtr.Zero;
        }

        // A signed-in Open Dental always has these three of Windows' own untitled helper windows next to its main one.
        // Only these exact classes are ignored: Open Dental's own questions can have an empty title too.
        static readonly string[] HelperClasses = { "Internet Explorer_Hidden", "UAC Input Indicator", "UAC_InputIndicatorOverlayWnd" };

        static List<IntPtr> RealWindows(IntPtr desk, int pid)
        {
            var list = new List<IntPtr>();
            foreach (IntPtr h in TopWindows(desk, (uint)pid))
                if (WindowText(h) != "" || Array.IndexOf(HelperClasses, ClassOf(h)) < 0) list.Add(h);
            return list;
        }

        static string Names(List<IntPtr> tops)
        {
            var names = new List<string>();
            foreach (IntPtr h in tops) names.Add("\"" + WindowText(h) + "\" (" + ClassOf(h) + ")");
            return names.Count == 0 ? "none" : string.Join(", ", names.ToArray());
        }

        static IntPtr MainOf(List<IntPtr> tops)
        {
            foreach (IntPtr h in tops) if (WindowText(h).StartsWith("Open Dental {")) return h;
            return IntPtr.Zero;
        }

        static Process KeptProcess()
        {
            try
            {
                if (!File.Exists(StateFile)) return null;
                string[] parts = File.ReadAllText(StateFile).Trim().Split(' ');
                Process p = Process.GetProcessById(int.Parse(parts[0]));
                if (p.HasExited || !string.Equals(p.ProcessName, "OpenDental", StringComparison.OrdinalIgnoreCase)) return null;
                // Windows reuses process numbers: the start time must match too, so the clinic's own Open Dental is
                // never taken for ours (and closed)
                return parts.Length > 1 && SameStart(p, parts[1]) ? p : null;
            }
            catch { return null; }
        }

        // The start time is kept in UTC. Dec 23: it was kept in the computer's local time, the computer's time zone changed, and
        // every job (a new program each time, so with the new zone) said "no Open Dental is kept running" while serve, started
        // with the old zone, saw it running well: nothing was written any more.
        static void Remember(Process p) { File.WriteAllText(StateFile, p.Id + " " + p.StartTime.ToUniversalTime().Ticks); }

        static bool SameStart(Process p, string kept)
        {
            long t;
            return long.TryParse(kept, out t) && Math.Abs(p.StartTime.ToUniversalTime().Ticks - t) < 2 * TimeSpan.TicksPerSecond;
        }

        // ---------------------------------------------------------------- a job on the kept copy
        static int OnKept()
        {
            Say("OK   1. Using the Open Dental kept running by \"serve\"");
            FileStream lk = null;
            var wait = Stopwatch.StartNew();
            while (lk == null)
            {
                lk = TryLock();
                if (lk == null)
                {
                    if (wait.Elapsed.TotalSeconds > 300) { Say("STOPPED: another job has been running for 5 minutes"); return 3; }
                    Thread.Sleep(1000);
                }
            }
            IntPtr desk = IntPtr.Zero;
            try
            {
                Process p = KeptProcess();
                if (p == null) { Say("STOPPED: no Open Dental is kept running (start \"ProfoundOD.exe serve\")"); return 3; }
                desk = OpenDesktop(DesktopName, 0, false, GENERIC_ALL);
                if (desk == IntPtr.Zero) { Say("STOPPED: the hidden desktop isn't there (Windows error " + Marshal.GetLastWin32Error() + ")"); return 3; }
                currentDesk = desk;
                currentPid = p.Id;
                List<IntPtr> tops = RealWindows(desk, p.Id);
                IntPtr main = MainOf(tops);
                if (main == IntPtr.Zero || tops.Count != 1)
                { Say("STOPPED: that Open Dental isn't idle (open: " + Names(tops) + "); serve will start it again"); return 3; }
                if (!Answers(main)) { Say("STOPPED: that Open Dental isn't answering; serve will start it again"); return 3; }
                if (ButtonCalled(main, "Today") == IntPtr.Zero) { Say("STOPPED: that Open Dental isn't on the Appointments module; serve will start it again"); return 3; }
                if (!GoToDay(main, DateTime.Today)) return 3;
                Say("OK   2. It is idle, answering, and back on today");
                int result = Dispatch(tops);
                List<IntPtr> after = RealWindows(desk, p.Id);
                if (after.Count != 1) Say("--   still open after the job: " + Names(after) + "; serve will start Open Dental again");
                return result;
            }
            catch (Exception e) { Say("FAILED: " + e.GetType().Name + ": " + e.Message); return 1; }
            finally
            {
                if (desk != IntPtr.Zero) CloseDesktop(desk);      // only this process's handle; the desktop stays
                lk.Dispose();
            }
        }

        // ---------------------------------------------------------------- serve
        public static int Serve(string folder, string args)
        {
            startArgs = args;
            string exe = Path.Combine(folder, "OpenDental.exe");
            if (!File.Exists(exe)) { Console.WriteLine("OpenDental.exe isn't in " + folder); return 1; }
            FileStream one;                                     // held as long as this serve runs: only one at a time
            try { one = new FileStream(ServeLockFile, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None); }
            catch (IOException) { Log("Another serve is already running; this one stops"); return 1; }
            if (File.Exists(StopFile)) File.Delete(StopFile);
            bool stop = false;
            Console.CancelKeyPress += delegate (object s, ConsoleCancelEventArgs e) { e.Cancel = true; stop = true; };
            Log("Profound: keeping one hidden Open Dental running (" + exe + "). Stop: Ctrl+C or ProfoundOD.exe ui-serve stop");
            IntPtr desk = IntPtr.Zero;
            int failures = 0, refusals = 0;
            DateTime login = LoginTime();
            DateTime strayFrom = DateTime.MinValue;
            try
            {
                while (!stop && !File.Exists(StopFile))
                {
                    if (desk == IntPtr.Zero)
                    {
                        desk = CreateDesktop(DesktopName, IntPtr.Zero, IntPtr.Zero, 0, GENERIC_ALL, IntPtr.Zero);
                        if (desk == IntPtr.Zero) { Log("FAILED: couldn't make the hidden desktop (Windows error " + Marshal.GetLastWin32Error() + ")"); return 1; }
                        currentDesk = desk;
                        CloseLeftovers(desk);
                    }
                    // The job lock is held while looking and restarting: a job never meets a half-started Open Dental,
                    // and Open Dental is never restarted under a job.
                    int pause = 0;
                    FileStream lk = TryLock();
                    if (lk != null)
                    {
                        try
                        {
                            Process kept = KeptProcess();
                            string why = null;
                            if (kept == null) why = "not running";
                            else
                            {
                                List<IntPtr> tops = RealWindows(desk, kept.Id);
                                IntPtr main = MainOf(tops);
                                if (main == IntPtr.Zero) why = "its main window is gone";
                                else if (!Answers(main)) why = "it stopped answering";
                                else if (tops.Count != 1)
                                {
                                    if (strayFrom == DateTime.MinValue) strayFrom = DateTime.Now;
                                    else if ((DateTime.Now - strayFrom).TotalSeconds > 30) why = "left open with no job running: " + Names(tops);
                                }
                                else strayFrom = DateTime.MinValue;
                            }
                            if (why != null)
                            {
                                strayFrom = DateTime.MinValue;
                                if (kept != null) { Log("Open Dental (" + kept.Id + "): " + why + "; closing it"); Close(desk, kept.Id); }
                                else if (lastReady == 0) Log("Open Dental: " + why + "; starting it");
                                try { File.Delete(StateFile); } catch (Exception) { }      // not ready until the new one is: the clinic program looks at this
                                int ready = MayStart(folder);
                                int pid = ready != 0 ? 0 : StartKept(folder, exe, desk);
                                if (ready != 0)                  // not a failed try: nothing was started
                                {
                                    pause = 5;
                                    Problem(ready == 5 ? "update" : "database");
                                    if (lastReady != ready) Log(ready == 5 ? "Open Dental is being updated: waiting until that's done" : "Open Dental's database doesn't answer yet: waiting");
                                    lastReady = ready;
                                }
                                else if (pid == 0)
                                {
                                    lastReady = 0;
                                    failures++;
                                    refusals = !startRefused ? 0 : startRefusedForSure ? 2 : refusals + 1;
                                    pause = PauseAfter(failures, refusals);
                                    Problem(refusals >= 2 ? "signin" : "start");
                                    Log("FAILED to start Open Dental (try " + failures + "); trying again in " + pause + " s"
                                        + (refusals >= 2 ? ", or as soon as another sign-in is given" : ""));
                                }
                                else
                                {
                                    failures = 0; refusals = 0; lastReady = 0;
                                    Problem("");
                                    Remember(Process.GetProcessById(pid));
                                    Log("OK   Open Dental ready (" + pid + ")");
                                }
                            }
                        }
                        finally { lk.Dispose(); }
                    }
                    for (int i = 0; i < pause && !stop && !File.Exists(StopFile) && LoginTime() == login; i++) Thread.Sleep(1000);
                    if (LoginTime() != login)
                    {
                        login = LoginTime();
                        Problem("");                       // that was about the old one
                        refusals = 0;
                        try { startArgs = OdUser.StartArgs(); } catch (Exception e) { Log("The new sign-in can't be read: " + e.GetType().Name); }
                    }
                    for (int i = 0; i < 10 && !stop && !File.Exists(StopFile); i++) Thread.Sleep(1000);
                }
            }
            finally
            {
                Process kept = KeptProcess();
                if (kept != null) { Log("Stopping: closing Open Dental (" + kept.Id + ")"); Close(desk, kept.Id); }
                try { File.Delete(StateFile); } catch { }
                if (desk != IntPtr.Zero) CloseDesktop(desk);
                Log("Stopped");
                one.Dispose();
            }
            return 0;
        }

        // Open Dental locks an account after a few wrong passwords, and this is the clinic's own account. So after two starts
        // that didn't end signed in, only one try an hour, until another sign-in is given.
        public static int PauseAfter(int failures, int refusals) { return refusals >= 2 ? 3600 : Math.Min(300, 15 * failures); }

        static int lastReady;
        static int MayStart(string folder)
        {
            try
            {
                var psi = new ProcessStartInfo(Process.GetCurrentProcess().MainModule.FileName, "ready --folder \"" + folder + "\"");
                psi.UseShellExecute = false; psi.CreateNoWindow = true;
                using (Process p = Process.Start(psi))
                {
                    if (!p.WaitForExit(60000)) { p.Kill(); return 4; }
                    return p.ExitCode == 0 || p.ExitCode == 5 ? p.ExitCode : 4;
                }
            }
            catch (Exception) { return 4; }
        }

        static bool startRefusedForSure;                       // Open Dental said it: a wrong name or password, or a locked account

        // Open Dental's own message about a sign-in it doesn't take: "Invalid username or password." or "Account has been locked
        // due to failed log in attempts." (Userods.CheckUserAndPassword)
        public static bool SaysRefused(string text)
        {
            text = (text ?? "").ToLowerInvariant();
            return text.Contains("invalid username") || text.Contains("username or password") || text.Contains("account has been locked");
        }

        static bool RefusedBox(IntPtr desk, int pid)
        {
            foreach (IntPtr h in RealWindows(desk, pid))
            {
                bool said = false;
                EnumChildWindows(h, delegate (IntPtr c, IntPtr l) { if (SaysRefused(WindowText(c))) said = true; return !said; }, IntPtr.Zero);
                if (said) return true;
            }
            return false;
        }

        static bool startRefused;                              // the last start ended on some window other than the main one
        static DateTime LoginTime() { try { return File.GetLastWriteTimeUtc(OdUser.FilePath()); } catch (Exception) { return DateTime.MinValue; } }

        // For the clinic program: "signin" (Open Dental opened but didn't get in), "start" (it didn't open); no file = fine
        static void Problem(string what)
        {
            string f = Path.Combine(Home, "odbridge_serve.problem");
            try { if (what == "") File.Delete(f); else File.WriteAllText(f, what); } catch (Exception) { }
        }

        // An Open Dental left on the hidden desktop by a serve that was killed. Only Profound's program ever starts
        // anything on that desktop, so the clinic's own Open Dental (on the normal one) can't be among them.
        static void CloseLeftovers(IntPtr desk)
        {
            Process kept = KeptProcess();
            var pids = new List<int>();
            EnumDesktopWindows(desk, delegate (IntPtr h, IntPtr l)
            {
                uint p;
                GetWindowThreadProcessId(h, out p);
                if (!pids.Contains((int)p)) pids.Add((int)p);
                return true;
            }, IntPtr.Zero);
            foreach (int pid in pids)
            {
                if (kept != null && kept.Id == pid) continue;
                try { if (!string.Equals(Process.GetProcessById(pid).ProcessName, "OpenDental", StringComparison.OrdinalIgnoreCase)) continue; }
                catch (ArgumentException) { continue; }
                Log("Open Dental (" + pid + ") was left on the hidden desktop by an earlier run; closing it");
                Close(desk, pid);
            }
        }

        static FileStream TryLock()
        {
            try { return new FileStream(LockFile, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None); }
            catch (IOException) { return null; }
        }

        static string ServeLockFile { get { return Path.Combine(Home, "odbridge_serve.lock"); } }

        static bool ServeRunning()
        {
            try { using (new FileStream(ServeLockFile, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None)) { } return false; }
            catch (IOException) { return true; }
        }

        static void Log(string line)
        {
            line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + "  " + OD.Clean(line);
            if (!Quiet) Console.WriteLine(line);
            try
            {
                string f = Path.Combine(Home, "odbridge_serve.log");
                if (File.Exists(f) && new FileInfo(f).Length > 1000000) File.Delete(f);
                File.AppendAllText(f, line + Environment.NewLine, Encoding.UTF8);
            }
            catch { }
        }

        // Starts a signed-in Open Dental on the hidden desktop and waits until only its main window is open.
        static int StartKept(string folder, string exe, IntPtr desk)
        {
            startRefused = startRefusedForSure = false;
            var si = new STARTUPINFO();
            si.cb = Marshal.SizeOf(typeof(STARTUPINFO));
            si.lpDesktop = @"WinSta0\" + DesktopName;
            PROCESS_INFORMATION pi;
            var cmd = new StringBuilder("\"" + exe + "\"" + (startArgs == "" ? "" : " " + startArgs));
            if (!CreateProcess(exe, cmd, IntPtr.Zero, IntPtr.Zero, false, 0, IntPtr.Zero, folder, ref si, out pi))
            { Log("Couldn't start Open Dental (Windows error " + Marshal.GetLastWin32Error() + ")"); return 0; }
            CloseHandle(pi.hThread);
            CloseHandle(pi.hProcess);
            int pid = pi.dwProcessId;
            Process proc = Process.GetProcessById(pid);
            var watch = Stopwatch.StartNew();
            string last = "";
            double stableSince = 0;
            while (watch.Elapsed.TotalSeconds < 180)
            {
                Thread.Sleep(1000);
                if (proc.HasExited) { Log("Open Dental closed by itself (exit code " + proc.ExitCode + ")"); return 0; }
                if (RefusedBox(desk, pid))
                {
                    startRefused = startRefusedForSure = true;
                    Log("Open Dental didn't accept the user name and password");
                    Close(desk, pid);
                    return 0;
                }
                List<IntPtr> tops = TopWindows(desk, (uint)pid);
                string sig = Signature(tops);
                if (sig != last) { last = sig; stableSince = watch.Elapsed.TotalSeconds; }
                else if (watch.Elapsed.TotalSeconds - stableSince >= 8 && watch.Elapsed.TotalSeconds >= 15)
                {
                    List<IntPtr> real = RealWindows(desk, pid);
                    if (MainOf(real) != IntPtr.Zero && real.Count == 1) return pid;
                    startRefused = true;
                    Log("Open Dental settled but isn't signed in and idle: " + Names(real));
                    Close(desk, pid);
                    return 0;
                }
            }
            Log("Open Dental didn't settle within 3 minutes");
            Close(desk, pid);
            return 0;
        }

        // ui-serve start: serve in the background, with no window, so the caller isn't held up
        public static int ServeStart()
        {
            if (ServeRunning())
            {
                if (!File.Exists(StopFile))
                {
                    Process k = KeptProcess();
                    Console.WriteLine("Already running" + (k == null ? "; Open Dental isn't ready yet" : ": Open Dental " + k.Id + " is kept ready."));
                    return k == null ? ServeStatus() : 0;
                }
                if (ServeStop() != 0) return 1;                 // one is still stopping: let it finish first
            }
            if (File.Exists(StopFile)) File.Delete(StopFile);
            // inherit = false: serve gets none of our handles. A caller reading our output (the test runner, the agent)
            // must not end up waiting on serve, which never ends.
            string me = Process.GetCurrentProcess().MainModule.FileName;
            var si = new STARTUPINFO();
            si.cb = Marshal.SizeOf(typeof(STARTUPINFO));
            PROCESS_INFORMATION pi;
            if (!CreateProcess(me, new StringBuilder("\"" + me + "\" serve --quiet"), IntPtr.Zero, IntPtr.Zero, false, 0x08000000 /* CREATE_NO_WINDOW */,
                               IntPtr.Zero, AppDomain.CurrentDomain.BaseDirectory, ref si, out pi))
            { Console.WriteLine("FAILED: couldn't start serve (Windows error " + Marshal.GetLastWin32Error() + ")"); return 1; }
            CloseHandle(pi.hThread);
            CloseHandle(pi.hProcess);
            var w = Stopwatch.StartNew();
            while (w.Elapsed.TotalSeconds < 120)
            {
                Thread.Sleep(2000);
                Process kp = KeptProcess();
                if (kp != null) { Console.WriteLine("OK   serve started; Open Dental " + kp.Id + " is ready (" + (int)w.Elapsed.TotalSeconds + " s)"); return 0; }
            }
            Console.WriteLine("serve started, but Open Dental wasn't ready within 2 minutes. Its log:");
            ServeStatus();
            return 1;
        }

        public static int ServeStatus()
        {
            Process k = KeptProcess();
            Console.WriteLine(k == null ? "No Open Dental is kept running." : "Open Dental " + k.Id + " is kept running (started " + k.StartTime.ToString("HH:mm:ss") + ").");
            Console.WriteLine(ServeRunning() ? "serve is running." : "serve isn't running.");
            string f = Path.Combine(Home, "odbridge_serve.log");
            if (File.Exists(f))
            {
                string[] lines = File.ReadAllLines(f);
                Console.WriteLine("Last lines of its log:");
                for (int i = Math.Max(0, lines.Length - 15); i < lines.Length; i++) Console.WriteLine("  " + lines[i]);
            }
            return k == null ? 1 : 0;
        }

        public static int ServeStop()
        {
            File.WriteAllText(StopFile, DateTime.Now.ToString("s"));
            var w = Stopwatch.StartNew();
            while (w.Elapsed.TotalSeconds < 60 && (ServeRunning() || KeptProcess() != null)) Thread.Sleep(1000);
            if (!ServeRunning() && KeptProcess() == null) { Console.WriteLine("OK   serve stopped and its Open Dental closed (" + (int)w.Elapsed.TotalSeconds + " s)"); return 0; }
            Console.WriteLine("Asked serve to stop, but it is still running after 60 s");
            return 1;
        }
    }
}
