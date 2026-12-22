// The start-up test (Patrice, Dec 22: "the second the computer is on the hidden open dental starts working, not
// depending on clinic opening open dental"). Proves that Open Dental's own windows work when a Windows service starts
// them, before anyone signs in, with a real service like the agent's.
//   ui-boot install --dates "2027-01-13 2027-01-14"   as administrator. Copies this program to C:\ProgramData\ProfoundStartTest
//                        (only Windows itself and administrators can open it), keeps the two sign-ins there encrypted for
//                        this COMPUTER (a service can't read ones encrypted for a person), makes the service
//                        "ProfoundStartTest" (starts with Windows) and starts it. Each start uses up one date.
//   ui-boot result       the reports of the runs (no administrator needed)
//   ui-boot remove       as administrator: stops and deletes the service and the folder
// One run: the service starts boot-run in WinSta0 (a service's own window station has no usable windows: Windows Forms
// refuses to show a dialog there); boot-run waits for the database, starts serve, runs ui-fulltest --attach, stops serve.
// Everything stays off the screen: services live in session 0, which nobody ever sees.
using System;
using System.Collections.Generic;
using System.Data;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Security.Principal;
using System.ServiceProcess;
using System.Text;
using System.Threading;

namespace Profound
{
    // Where things are kept: for a person (their own folders, encrypted for them), or, run by a service as Windows
    // itself, in the locked folder (encrypted for this computer).
    public static class Place
    {
        public static readonly bool Machine = IsWindowsItself();
        public static string MachineFolder { get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "ProfoundStartTest"); } }
        public static string MachineReports { get { return Path.Combine(MachineFolder, "reports"); } }
        // Next to this program: the clinic program keeps it, its sign-ins and its state in its own locked folder
        // (C:\ProgramData\ProfoundAgent\od), the start-up test in the test's.
        public static string Here { get { return AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/'); } }

        static bool IsWindowsItself()
        {
            try { using (WindowsIdentity me = WindowsIdentity.GetCurrent()) return me.IsSystem; }
            catch (Exception) { return false; }
        }

        public static string Data { get { return Machine ? Here : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Profound"); } }
        public static string Reports
        {
            get
            {
                if (!Machine) return Environment.GetFolderPath(Environment.SpecialFolder.Desktop);
                string dir = Path.Combine(Here, "reports");
                Directory.CreateDirectory(dir);
                return dir;
            }
        }
        public static DataProtectionScope Scope { get { return Machine ? DataProtectionScope.LocalMachine : DataProtectionScope.CurrentUser; } }
    }

    class StartService : ServiceBase
    {
        public StartService() { ServiceName = Boot.Service; CanStop = true; CanShutdown = true; }
        protected override void OnStart(string[] args)
        {
            var t = new Thread(delegate () { Boot.RunInWinSta0(); try { Stop(); } catch (Exception) { } });
            t.IsBackground = true;
            t.Start();
        }
        protected override void OnStop() { HiddenDesktop.AskServeToStop(); }
        protected override void OnShutdown() { HiddenDesktop.AskServeToStop(); }
    }

    public static class Boot
    {
        public const string Service = "ProfoundStartTest";
        static string Dates { get { return Path.Combine(Place.MachineFolder, "dates.txt"); } }
        static string ExeThere { get { return Path.Combine(Place.MachineFolder, "ProfoundOD.exe"); } }

        [DllImport("user32.dll")] static extern int GetSystemMetrics(int i);
        [DllImport("user32.dll", SetLastError = true)] static extern IntPtr GetProcessWindowStation();
        [DllImport("user32.dll", SetLastError = true, CharSet = CharSet.Unicode, EntryPoint = "GetUserObjectInformationW")]
        static extern bool GetUserObjectInformation(IntPtr h, int index, StringBuilder text, int length, out int needed);
        [DllImport("kernel32.dll")] static extern ulong GetTickCount64();

        static string StationName()
        {
            var name = new StringBuilder(256); int need;
            return GetUserObjectInformation(GetProcessWindowStation(), 2 /* UOI_NAME */, name, 512, out need) ? name.ToString() : "";
        }

        // Started by a Windows service, a program is on the service's own invisible window station, where Open Dental's
        // windows can't be worked in. Then this starts itself again on the normal one and hands back its exit code;
        // -1 = nothing to do, already in the right place.
        public static int OnNormalStation(string[] args)
        {
            if (!Place.Machine || string.Equals(StationName(), "WinSta0", StringComparison.OrdinalIgnoreCase)) return -1;
            var line = new StringBuilder("\"" + Process.GetCurrentProcess().MainModule.FileName + "\"");
            uint limit = 0xFFFFFFFF;
            for (int i = 0; i < args.Length; i++)
            {
                line.Append(" \"").Append(args[i]).Append('"');      // our own words, numbers and file paths: never a quote in them
                uint s;
                if (args[i] == "--limit" && i + 1 < args.Length && uint.TryParse(args[i + 1], out s)) limit = s * 1000;
            }
            int code;
            if (!HiddenDesktop.StartAndWait(line.ToString(), @"WinSta0\Default", Place.Here, limit, out code))
            { Console.WriteLine("FAILED: couldn't start on the normal window station (Windows error " + Marshal.GetLastWin32Error() + ")"); return 1; }
            return code;
        }

        // keep-login database|opendental: two lines come in (user, password), from the clinic program's installer. Kept next
        // to this program, encrypted for this computer; the folder is readable by Windows and administrators only.
        public static int KeepLogin(string[] args)
        {
            string which = args.Length > 1 ? args[1] : "";
            if (which != "database" && which != "opendental") { Console.WriteLine("Usage: ProfoundOD.exe keep-login database|opendental   (user and password on two lines)"); return 2; }
            using (var r = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false)))
            {
                string user = (r.ReadLine() ?? "").Trim(), pw = r.ReadLine() ?? "";
                if (user == "" || user.IndexOf('"') >= 0 || pw.IndexOf('"') >= 0) { Console.WriteLine("The user name is empty, or one of them has a \" in it"); return 3; }
                string f = Path.Combine(Place.Here, which == "database" ? "odbridge_login.dat" : "odbridge_user.dat");
                File.WriteAllBytes(f + ".tmp", ProtectedData.Protect(Encoding.UTF8.GetBytes(user + "\n" + pw), null, DataProtectionScope.LocalMachine));
                if (File.Exists(f)) File.Replace(f + ".tmp", f, null);      // never a moment without one: serve may be reading it
                else File.Move(f + ".tmp", f);
            }
            Console.WriteLine("Kept");
            return 0;
        }

        // kept-user: the Open Dental user name kept next to this program (never the password), as one JSON string
        public static int KeptUser()
        {
            try
            {
                byte[] plain = ProtectedData.Unprotect(File.ReadAllBytes(Path.Combine(Place.Here, "odbridge_user.dat")), null, DataProtectionScope.LocalMachine);
                Console.WriteLine(HiddenDesktop.Json(Encoding.UTF8.GetString(plain).Split('\n')[0]));
                return 0;
            }
            catch (Exception) { return 1; }
        }

        static bool IsAdmin()
        {
            using (WindowsIdentity me = WindowsIdentity.GetCurrent()) return new WindowsPrincipal(me).IsInRole(WindowsBuiltInRole.Administrator);
        }

        static int Tool(string exe, string args, bool show)
        {
            var psi = new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, exe), args);
            psi.UseShellExecute = false; psi.CreateNoWindow = true; psi.RedirectStandardOutput = true; psi.RedirectStandardError = true;
            using (Process p = Process.Start(psi))
            {
                string o = p.StandardOutput.ReadToEnd() + p.StandardError.ReadToEnd();
                p.WaitForExit();
                if (show && p.ExitCode != 0) Console.WriteLine("  " + exe + " said: " + o.Trim());
                return p.ExitCode;
            }
        }

        public static int Command(string[] args)
        {
            string sub = args.Length > 1 ? args[1].ToLowerInvariant() : "";
            if (sub == "result") return Result();
            if (sub != "install" && sub != "remove")
            { Console.WriteLine("Usage: ProfoundOD.exe ui-boot install --dates \"2027-01-13 2027-01-14\" | ui-boot result | ui-boot remove"); return 2; }
            if (!IsAdmin()) { Console.WriteLine("This needs administrator rights: start PowerShell with \"Run as administrator\"."); return 1; }
            if (sub == "remove") return Remove(true);

            var dates = new List<string>();
            for (int i = 1; i + 1 < args.Length; i++)
                if (args[i] == "--dates")
                    foreach (string d in args[i + 1].Split(new[] { ',', ' ' }, StringSplitOptions.RemoveEmptyEntries))
                    {
                        DateTime t;
                        if (!DateTime.TryParseExact(d.Trim(), "yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture, System.Globalization.DateTimeStyles.None, out t)
                            || (t - DateTime.Today).Days < 1 || (t - DateTime.Today).Days > 60) { Console.WriteLine("\"" + d + "\" isn't a day from tomorrow up to 60 days ahead (like 2027-01-13)"); return 2; }
                        dates.Add(d.Trim());
                    }
            if (dates.Count == 0) { Console.WriteLine("Give the days to test on: --dates \"2027-01-13 2027-01-14\""); return 2; }

            string[] db, od;
            try { db = OwnLogin.Load(); od = OdUser.Load(); }
            catch (CryptographicException) { Console.WriteLine("The kept sign-ins belong to another Windows user. Run this as the user who made them (an administrator window of that same user)."); return 1; }
            if (db == null || od == null) { Console.WriteLine("The database login or the Open Dental sign-in isn't kept yet (setup-database, setup-user)."); return 1; }

            if (Remove(false) != 0) return 1;
            Directory.CreateDirectory(Place.MachineFolder);
            // S-1-5-18 = Windows itself, S-1-5-32-544 = administrators, S-1-5-32-545 = everyone with an account here
            if (Tool("icacls.exe", "\"" + Place.MachineFolder + "\" /inheritance:r /grant:r *S-1-5-18:(OI)(CI)F *S-1-5-32-544:(OI)(CI)F", true) != 0)
            { Console.WriteLine("FAILED: couldn't lock the folder; nothing was put in it"); return 1; }
            Directory.CreateDirectory(Place.MachineReports);
            Tool("icacls.exe", "\"" + Place.MachineReports + "\" /grant *S-1-5-32-545:(OI)(CI)RX", true);
            Console.WriteLine("OK   1. Folder made and locked: " + Place.MachineFolder);
            Keep("odbridge_login.dat", db);
            Keep("odbridge_user.dat", od);
            Console.WriteLine("OK   2. The two sign-ins are kept there, encrypted for this computer");
            File.Copy(Process.GetCurrentProcess().MainModule.FileName, ExeThere, true);
            File.WriteAllLines(Dates, dates.ToArray());
            if (Tool("sc.exe", "create " + Service + " binPath= \"\\\"" + ExeThere + "\\\" boot-service\" start= auto obj= LocalSystem DisplayName= \"Profound start-up test\"", true) != 0)
            { Console.WriteLine("FAILED: couldn't make the service"); return 1; }
            Console.WriteLine("OK   3. Service made: it starts with Windows, before anyone signs in");
            if (Tool("sc.exe", "start " + Service, true) != 0) { Console.WriteLine("FAILED: couldn't start the service"); return 1; }
            Console.WriteLine("OK   4. Service started: the first run is going now (about 3 minutes); see \"ui-boot result\"");
            return 0;
        }

        static void Keep(string file, string[] login)
        {
            File.WriteAllBytes(Path.Combine(Place.MachineFolder, file),
                               ProtectedData.Protect(Encoding.UTF8.GetBytes(login[0] + "\n" + login[1]), null, DataProtectionScope.LocalMachine));
        }

        static int Remove(bool say)
        {
            if (Tool("sc.exe", "query " + Service, false) == 0)
            {
                Tool("sc.exe", "stop " + Service, false);
                for (int i = 0; i < 40 && Running(); i++) Thread.Sleep(1000);
                Tool("sc.exe", "delete " + Service, true);
            }
            // whatever of ours is still running from that folder, then the folder
            foreach (Process p in Process.GetProcessesByName("ProfoundOD"))
                try { if (string.Equals(p.MainModule.FileName, ExeThere, StringComparison.OrdinalIgnoreCase)) { p.Kill(); p.WaitForExit(5000); } } catch (Exception) { }
            for (int i = 0; i < 20 && Tool("sc.exe", "query " + Service, false) == 0; i++) Thread.Sleep(500);
            for (int i = 0; i < 10 && Directory.Exists(Place.MachineFolder); i++)
                try { Directory.Delete(Place.MachineFolder, true); } catch (Exception) { Thread.Sleep(1000); }
            if (Directory.Exists(Place.MachineFolder)) { Console.WriteLine("FAILED: couldn't delete " + Place.MachineFolder); return 1; }
            if (say) Console.WriteLine("OK   The start-up test's service and folder are gone");
            return 0;
        }

        static bool Running()
        {
            foreach (Process p in Process.GetProcessesByName("ProfoundOD"))
                try { if (string.Equals(p.MainModule.FileName, ExeThere, StringComparison.OrdinalIgnoreCase)) return true; } catch (Exception) { }
            return false;
        }

        static int Result()
        {
            if (!Directory.Exists(Place.MachineReports)) { Console.WriteLine("No start-up test here (or it was removed)."); return 1; }
            string[] files = Directory.GetFiles(Place.MachineReports, "start-up run *.txt");
            Array.Sort(files);
            if (files.Length == 0) { Console.WriteLine("No run yet."); return 1; }
            // its pictures (test patients only) next to this program's results
            string pics = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "results", "start-up pictures");
            foreach (string p in Directory.GetFiles(Place.MachineReports, "*.png", SearchOption.AllDirectories))
                try { Directory.CreateDirectory(pics); File.Copy(p, Path.Combine(pics, Path.GetFileName(Path.GetDirectoryName(p)) + " - " + Path.GetFileName(p)), true); }
                catch (Exception e) { Console.WriteLine("Couldn't copy a picture: " + e.Message); }
            foreach (string f in files)
            {
                Console.WriteLine("######## " + Path.GetFileName(f));
                using (var s = new StreamReader(new FileStream(f, FileMode.Open, FileAccess.Read, FileShare.ReadWrite), Encoding.UTF8)) Console.WriteLine(s.ReadToEnd());
            }
            return 0;
        }

        // ---------------------------------------------------------------- as Windows itself
        public static void RunInWinSta0() { HiddenDesktop.StartAndWait("\"" + ExeThere + "\" boot-run", @"WinSta0\Default", Place.MachineFolder); }

        public static int Run()
        {
            if (!Place.Machine) { Console.WriteLine("Only the service runs this."); return 2; }
            string file = Path.Combine(Place.Reports, "start-up run " + DateTime.Now.ToString("yyyy-MM-dd HH-mm-ss") + ".txt");
            Action<string> say = delegate (string l) { File.AppendAllText(file, OD.Clean(l) + "\r\n", Encoding.UTF8); };
            try
            {
                int people = Process.GetProcessesByName("explorer").Length;
                var name = new StringBuilder(256); int need;
                GetUserObjectInformation(GetProcessWindowStation(), 2 /* UOI_NAME */, name, 512, out need);
                say("Profound: Open Dental started by a Windows service");
                say("Now: " + DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + ", " + (GetTickCount64() / 1000) + " s after Windows started");
                say("Signed in to Windows: " + (people == 0 ? "NOBODY" : people + " desktop(s) open"));
                say("Running as: " + WindowsIdentity.GetCurrent().Name + ", session " + Process.GetCurrentProcess().SessionId + ", window station " + name
                    + ", screen " + GetSystemMetrics(0) + " x " + GetSystemMetrics(1) + ", windows allowed: " + Environment.UserInteractive);
                var dates = new List<string>(File.Exists(Dates) ? File.ReadAllLines(Dates) : new string[0]);
                if (dates.Count == 0) { say("No day left to test on; nothing done."); return 0; }
                string date = dates[0];
                dates.RemoveAt(0);
                File.WriteAllLines(Dates, dates.ToArray());      // used up first: a crash can't repeat a day

                string folder = OD.FindFolder();
                if (folder == "") { say("STOPPED: Open Dental's folder wasn't found"); return 1; }
                OD.Folder = folder;
                OD.Load(folder);
                var w = Stopwatch.StartNew();
                string why = null;
                while (true)
                {
                    try { using (IDbConnection con = OwnLogin.OpenDatabase()) OwnLogin.Scalar(con, "SELECT 1"); break; }
                    catch (Exception e) { why = e.GetType().Name + ": " + e.Message; }
                    if (w.Elapsed.TotalSeconds > 300) { say("STOPPED: the database didn't answer within 5 minutes: " + why); return 1; }
                    Thread.Sleep(2000);
                }
                say("OK   1. The database answers (after " + (int)w.Elapsed.TotalSeconds + " s)");
                say("");
                say(Child("ui-serve start"));
                if (lastCode != 0) { say("STOPPED: Open Dental wasn't ready"); return 1; }
                say("OK   2. The hidden Open Dental is ready, " + (GetTickCount64() / 1000) + " s after Windows started; signed in to Windows: "
                    + (Process.GetProcessesByName("explorer").Length == 0 ? "NOBODY" : "someone"));
                say("");
                say(Child("ui-eyes --attach"));
                say("");
                say(Child("ui-fulltest --date " + date + " --attach"));
                bool ok = lastCode == 0;
                say(Child("ui-serve status"));
                say(Child("ui-serve stop"));
                say(ok ? "START-UP TEST PASSED" : "START-UP TEST STOPPED (see above)");
                return ok ? 0 : 1;
            }
            catch (Exception e) { say("FAILED: " + e.GetType().Name + ": " + e.Message); return 1; }
        }

        static int lastCode;
        static string Child(string args)
        {
            var psi = new ProcessStartInfo(ExeThere, args);
            psi.UseShellExecute = false; psi.CreateNoWindow = true; psi.RedirectStandardOutput = true; psi.RedirectStandardError = true;
            using (Process p = Process.Start(psi))
            {
                string o = p.StandardOutput.ReadToEnd() + p.StandardError.ReadToEnd();
                p.WaitForExit();
                lastCode = p.ExitCode;
                return "> " + args + "  (exit code " + p.ExitCode + ")\r\n" + o.TrimEnd();
            }
        }
    }

    public static partial class HiddenDesktop
    {
        [DllImport("kernel32.dll")] static extern uint WaitForSingleObject(IntPtr h, uint ms);

        public static void AskServeToStop() { try { File.WriteAllText(StopFile, DateTime.Now.ToString("s")); } catch (Exception) { } }

        [DllImport("kernel32.dll", SetLastError = true)] static extern bool GetExitCodeProcess(IntPtr h, out int code);
        [DllImport("kernel32.dll", SetLastError = true)] static extern bool TerminateProcess(IntPtr h, uint code);

        // A program of ours on the given window station and desktop; waits until it ends
        public static bool StartAndWait(string commandLine, string desktop, string dir)
        {
            int code;
            return StartAndWait(commandLine, desktop, dir, 0xFFFFFFFF, out code);
        }

        // The same with a time limit (ms): past it the program is ended and the code is 124
        public static bool StartAndWait(string commandLine, string desktop, string dir, uint limit, out int code)
        {
            code = 1;
            var si = new STARTUPINFO();
            si.cb = Marshal.SizeOf(typeof(STARTUPINFO));
            si.lpDesktop = desktop;
            PROCESS_INFORMATION pi;
            if (!CreateProcess(null, new StringBuilder(commandLine), IntPtr.Zero, IntPtr.Zero, false, 0x08000000 /* CREATE_NO_WINDOW */, IntPtr.Zero, dir, ref si, out pi)) return false;
            CloseHandle(pi.hThread);
            if (WaitForSingleObject(pi.hProcess, limit) != 0) { TerminateProcess(pi.hProcess, 124); WaitForSingleObject(pi.hProcess, 10000); code = 124; }
            else GetExitCodeProcess(pi.hProcess, out code);
            CloseHandle(pi.hProcess);
            return true;
        }
    }
}
