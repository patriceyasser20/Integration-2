// Profound's bridge to Open Dental's own code (no API).
//
// A small 32-bit program that loads the Open Dental installed on this computer (its OpenDentBusiness.dll, the same
// code Open Dental's own windows use) and works through it. Open Dental's files are only used where they are
// installed; nothing of Open Dental's is copied or shipped with Profound.
//
// Step 2 (this file today): "check" connects through Open Dental's code exactly as Open Dental's own HL7 service
// does, and only READS: the version, the chairs, the providers, the next two weeks' appointment count, whether
// those appointments pass Open Dental's own integrity check, and whether a "Profound" Open Dental user exists.
// It writes nothing. It prints no patient, no password.
//
// Built on the clinic's computer with the C# compiler that comes with Windows (see build.cmd): C# 5, .NET 4.x, x86.
// Open Dental's code is reached by name (reflection), so it works with whichever version is installed.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Data;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Reflection;
using System.Text;
using System.Xml;
using Microsoft.Win32;

namespace Profound
{
    public static class OD
    {
        public static string Folder = "";
        static readonly List<Assembly> Loaded = new List<Assembly>();
        static readonly List<string> secrets = new List<string>();   // passwords, kept only to remove them from any message
        public static readonly List<string> Notes = new List<string>();   // what the settings say (never the password)

        // ── Where Open Dental is ─────────────────────────────────────────────
        public static string FindFolder()
        {
            var candidates = new List<string>();
            foreach (RegistryView view in new[] { RegistryView.Registry32, RegistryView.Registry64 })
            {
                try
                {
                    using (var root = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, view))
                    using (var un = root.OpenSubKey(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"))
                    {
                        if (un == null) continue;
                        foreach (string sub in un.GetSubKeyNames())
                        {
                            using (var k = un.OpenSubKey(sub))
                            {
                                if (k == null) continue;
                                string name = Convert.ToString(k.GetValue("DisplayName") ?? "");
                                string loc = Convert.ToString(k.GetValue("InstallLocation") ?? "");
                                if (name.StartsWith("Open Dental", StringComparison.OrdinalIgnoreCase) && loc != "")
                                    candidates.Add(loc);
                            }
                        }
                    }
                }
                catch (Exception) { }
            }
            string pf86 = Environment.GetEnvironmentVariable("ProgramFiles(x86)");
            string pf = Environment.GetEnvironmentVariable("ProgramFiles");
            if (!string.IsNullOrEmpty(pf86)) candidates.Add(Path.Combine(pf86, "Open Dental"));
            if (!string.IsNullOrEmpty(pf)) candidates.Add(Path.Combine(pf, "Open Dental"));
            candidates.Add(@"C:\Program Files (x86)\Open Dental");
            candidates.Add(@"C:\Program Files\Open Dental");
            foreach (string c in candidates)
                if (File.Exists(Path.Combine(c, "OpenDentBusiness.dll"))) return Path.GetFullPath(c);
            return "";
        }

        // ── Loading Open Dental's code from its own folder ───────────────────
        public static void Load(string folder)
        {
            Folder = folder;
            AppDomain.CurrentDomain.AssemblyResolve += delegate (object sender, ResolveEventArgs e)
            {
                // Open Dental's files ask for each other (and for MySqlConnector etc.): always the copy in its folder,
                // whatever version number is asked for, as Open Dental's own settings would.
                string name = new AssemblyName(e.Name).Name;
                foreach (string ext in new[] { ".dll", ".exe" })
                {
                    string p = Path.Combine(Folder, name + ext);
                    if (File.Exists(p)) return Assembly.LoadFrom(p);
                }
                return null;
            };
            foreach (string f in new[] { "OpenDentBusiness.dll", "DataConnectionBase.dll", "CodeBase.dll", "CDT.dll", "MySqlConnector.dll" })
            {
                string p = Path.Combine(folder, f);
                if (File.Exists(p)) Loaded.Add(Assembly.LoadFrom(p));
            }
        }

        public static string FileVersion(string file)
        {
            string p = Path.Combine(Folder, file);
            return File.Exists(p) ? (FileVersionInfo.GetVersionInfo(p).FileVersion ?? "") : "";
        }

        public static Type T(string fullName)
        {
            foreach (Assembly a in Loaded)
            {
                Type t = a.GetType(fullName, false);
                if (t != null) return t;
            }
            throw new MissingStep("Open Dental's code has no " + fullName);
        }

        public static object Enum(string fullName, string value)
        {
            return System.Enum.Parse(T(fullName), value);
        }

        static MethodInfo Method(Type t, string name, Type[] sig, bool isStatic)
        {
            BindingFlags f = BindingFlags.Public | (isStatic ? BindingFlags.Static : BindingFlags.Instance);
            MethodInfo m = t.GetMethod(name, f, null, sig, null);
            if (m == null)
            {
                var names = new List<string>();
                foreach (Type s in sig) names.Add(s.Name);
                throw new MissingStep("Open Dental's code has no " + t.Name + "." + name + "(" + string.Join(", ", names.ToArray()) + ")");
            }
            return m;
        }

        public static object Call(string typeName, string name, Type[] sig, params object[] args)
        {
            return Invoke(Method(T(typeName), name, sig, true), null, args);
        }

        public static object CallOn(object target, string name, Type[] sig, params object[] args)
        {
            return Invoke(Method(target.GetType(), name, sig, false), target, args);
        }

        static object Invoke(MethodInfo m, object target, object[] args)
        {
            try { return m.Invoke(target, args); }
            catch (TargetInvocationException e)
            {
                if (e.InnerException == null) throw;
                // keep Open Dental's own place in the report (where in its code it stopped)
                System.Runtime.ExceptionServices.ExceptionDispatchInfo.Capture(e.InnerException).Throw();
                return null;
            }
        }

        public static object Get(object o, string field)
        {
            Type t = o.GetType();
            FieldInfo f = t.GetField(field, BindingFlags.Public | BindingFlags.Instance);
            if (f != null) return f.GetValue(o);
            PropertyInfo p = t.GetProperty(field, BindingFlags.Public | BindingFlags.Instance);
            if (p != null) return p.GetValue(o, null);
            throw new MissingStep("Open Dental's " + t.Name + " has no " + field);
        }

        public static int Count(object list)
        {
            var c = list as ICollection;
            if (c != null) return c.Count;
            int n = 0;
            var e = list as IEnumerable;
            if (e != null) foreach (object x in e) n++;
            return n;
        }

        public static string Clean(string text)
        {
            if (text == null) return "";
            foreach (string x in secrets) if (x != "") text = text.Replace(x, "***");
            return text;
        }

        // ── Connecting the way Open Dental's HL7 service does (OpenDentHL7 ServiceHL7.StartManually) ─────
        public static string Connect()
        {
            string cfg = Path.Combine(Folder, "FreeDentalConfig.xml");
            if (!File.Exists(cfg)) throw new Stop("Open Dental's settings file (FreeDentalConfig.xml) isn't in " + Folder);
            var doc = new XmlDocument();
            doc.Load(cfg);
            XmlNode uri = doc.SelectSingleNode("//ServerConnection/URI");
            if (uri != null && uri.InnerText.Trim() != "")
                throw new Stop("This Open Dental connects through a Middle Tier server, not to the database directly. Not supported yet.");
            XmlNode con = doc.SelectSingleNode("//DatabaseConnection");
            if (con == null) throw new Stop("FreeDentalConfig.xml has no DatabaseConnection section.");
            string server = Text(con, "ComputerName"), db = Text(con, "Database"), user = Text(con, "User");
            string password = Text(con, "Password"), hash = Text(con, "MySQLPassHash");
            XmlNode cs = doc.SelectSingleNode("//ConnectionString");
            Notes.Add("settings file: " + cfg);
            Notes.Add("  database user: " + (user == "" ? "(none)" : user) + "; plain password: " + (password == "" ? "empty" : "filled in")
                      + "; scrambled password: " + (hash == "" ? "none" : hash.Length + " characters")
                      + "; connection string: " + (cs != null && cs.InnerText.Trim() != "" ? "present" : "none"));
            string[] own = OwnLogin.Load();
            if (own != null)
            {
                user = own[0];
                password = own[1];
                Notes.Add("  using Profound's own database login (" + user + "), not Open Dental's");
            }
            else if (password == "" && hash != "")
            {
                // Open Dental scrambles the password in its settings; its own code unscrambles it (CDT.Class1.Decrypt).
                object[] a = new object[] { hash, null };
                object ok = null;
                try { ok = Method(T("CDT.Class1"), "Decrypt", new[] { typeof(string), typeof(string).MakeByRefType() }, true).Invoke(null, a); }
                catch (TargetInvocationException e) { Notes.Add("  unscrambling failed: " + (e.InnerException ?? e).GetType().Name + ": " + Clean((e.InnerException ?? e).Message)); }
                password = (string)(a[1] ?? "");
                Notes.Add("  Open Dental's unscrambling answered: " + Convert.ToString(ok) + "; result: " + (password == "" ? "empty" : password.Length + " characters"));
            }
            Secret(password);
            Type dbType = T("DataConnectionBase.DatabaseType");
            object mysql = System.Enum.Parse(dbType, "MySql");
            Type dc = T("DataConnectionBase.DataConnection");
            FieldInfo dbtypeField = dc.GetField("DBtype", BindingFlags.Public | BindingFlags.Static);
            if (dbtypeField != null) dbtypeField.SetValue(null, mysql);
            else
            {
                PropertyInfo dbtypeProp = dc.GetProperty("DBtype", BindingFlags.Public | BindingFlags.Static);
                if (dbtypeProp != null && dbtypeProp.CanWrite) dbtypeProp.SetValue(null, mysql, null);
            }
            object conn = Activator.CreateInstance(dc);
            CallOn(conn, "SetDb", new[] { typeof(string), typeof(string), typeof(string), typeof(string), typeof(string),
                                          typeof(string), dbType, typeof(string) },
                   server, db, user, password, "", "", mysql, "");
            // "a direct connection": the same as Open Dental's own services
            Call("OpenDentBusiness.RemotingClient", "SetRemotingRoleT", new[] { T("OpenDentBusiness.MiddleTierRole") },
                 Enum("OpenDentBusiness.MiddleTierRole", "ClientDirect"));
            return server + " / " + db;
        }

        public static string[] ServerAndDatabase()
        {
            string cfg = Path.Combine(Folder, "FreeDentalConfig.xml");
            if (!File.Exists(cfg)) throw new Stop("Open Dental's settings file (FreeDentalConfig.xml) isn't in " + Folder);
            var doc = new XmlDocument();
            doc.Load(cfg);
            XmlNode con = doc.SelectSingleNode("//DatabaseConnection");
            if (con == null) throw new Stop("FreeDentalConfig.xml has no DatabaseConnection section.");
            string server = Text(con, "ComputerName"), db = Text(con, "Database");
            return new[] { server == "" ? "localhost" : server, db == "" ? "opendental" : db };
        }

        public static void Secret(string s) { if (!string.IsNullOrEmpty(s) && !secrets.Contains(s)) secrets.Add(s); }

        static string Text(XmlNode parent, string name)
        {
            XmlNode n = parent.SelectSingleNode(name);
            return n == null ? "" : n.InnerText.Trim();
        }

        public static string Pref(string prefName)
        {
            return Convert.ToString(Call("OpenDentBusiness.PrefC", "GetString", new[] { T("OpenDentBusiness.PrefName") },
                                         Enum("OpenDentBusiness.PrefName", prefName)));
        }
    }

    // Profound's own database login for the bridge, made once with a database administrator's login (typed hidden,
    // never saved) the same way the program's read-only user was made. Kept encrypted by Windows for this Windows
    // user (DPAPI), in this user's own folder (not OneDrive). Nobody needs to know its password.
    public static partial class OwnLogin
    {
        public const string User = "profound_od";

        public static string FilePath()
        {
            return Path.Combine(Place.Data, "odbridge_login.dat");
        }

        public static string[] Load()
        {
            string p = FilePath();
            if (!File.Exists(p)) return null;
            byte[] plain = ProtectedData.Unprotect(File.ReadAllBytes(p), null, Place.Scope);
            string[] parts = Encoding.UTF8.GetString(plain).Split('\n');
            if (parts.Length < 2 || parts[0] == "") return null;
            OD.Secret(parts[1]);
            return new[] { parts[0], parts[1] };
        }

        static void Save(string user, string password)
        {
            string p = FilePath();
            Directory.CreateDirectory(Path.GetDirectoryName(p));
            byte[] data = ProtectedData.Protect(Encoding.UTF8.GetBytes(user + "\n" + password), null, Place.Scope);
            File.WriteAllBytes(p, data);
        }

        public static string ReadHiddenPublic() { return ReadHidden(); }

        static string ReadHidden()
        {
            if (Console.IsInputRedirected) return Console.ReadLine() ?? "";
            var sb = new StringBuilder();
            while (true)
            {
                ConsoleKeyInfo k = Console.ReadKey(true);
                if (k.Key == ConsoleKey.Enter) { Console.WriteLine(); return sb.ToString(); }
                if (k.Key == ConsoleKey.Backspace) { if (sb.Length > 0) sb.Length--; continue; }
                if (k.KeyChar != '\0') sb.Append(k.KeyChar);
            }
        }

        static string NewPassword()
        {
            const string chars = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789";
            byte[] b = new byte[32];
            using (var rng = new RNGCryptoServiceProvider()) rng.GetBytes(b);
            var sb = new StringBuilder();
            foreach (byte x in b) sb.Append(chars[x % chars.Length]);
            return sb.ToString();
        }

        static IDbConnection Open(string server, string user, string password)
        {
            // MySqlConnector: the database driver Open Dental itself uses, from its folder
            Type t = OD.T("MySqlConnector.MySqlConnection");
            string cs = "Server=" + server + ";Port=3306;User ID=" + user + ";Password=" + password
                        + ";AllowPublicKeyRetrieval=true;Connection Timeout=10";
            var con = (IDbConnection)Activator.CreateInstance(t, cs);
            con.Open();
            return con;
        }

        public static object Scalar(IDbConnection con, string sql)
        {
            using (IDbCommand c = con.CreateCommand()) { c.CommandText = sql; return c.ExecuteScalar(); }
        }

        static void Run(IDbConnection con, string sql)
        {
            using (IDbCommand c = con.CreateCommand()) { c.CommandText = sql; c.ExecuteNonQuery(); }
        }

        public static int Setup()
        {
            string[] sd = OD.ServerAndDatabase();
            string server = sd[0], db = sd[1];
            foreach (char ch in db)
                if (!(char.IsLetterOrDigit(ch) || ch == '_')) { Console.WriteLine("The database name in Open Dental's settings looks wrong."); return 1; }
            Console.WriteLine("This makes Profound's own database login for saving through Open Dental's code.");
            Console.WriteLine("It can read and change Open Dental's data only (not create or delete tables, not manage users).");
            Console.WriteLine("It needs a database administrator's login once (often 'root' and the MySQL password");
            Console.WriteLine("Open Dental uses). That login isn't saved anywhere.");
            Console.Write("Administrator user [root]: ");
            string admin = (Console.ReadLine() ?? "").Trim();
            if (admin == "") admin = "root";
            Console.Write("Administrator password (hidden): ");
            string adminPw = ReadHidden();
            OD.Secret(adminPw);
            string pw = NewPassword();
            try
            {
                using (IDbConnection con = Open(server, admin, adminPw))
                {
                    object has = Scalar(con, "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='" + db + "' AND table_name='appointment'");
                    if (Convert.ToInt64(has) == 0) { Console.WriteLine("There's no Open Dental database called '" + db + "' here."); return 1; }
                    foreach (string host in new[] { "localhost", "127.0.0.1" })
                    {
                        Run(con, "DROP USER IF EXISTS '" + User + "'@'" + host + "'");
                        Run(con, "CREATE USER '" + User + "'@'" + host + "' IDENTIFIED BY '" + pw + "'");
                        Run(con, "GRANT SELECT, INSERT, UPDATE, DELETE, CREATE TEMPORARY TABLES, LOCK TABLES ON `" + db + "`.* TO '"
                                 + User + "'@'" + host + "'");
                    }
                }
                Save(User, pw);
            }
            catch (Exception e)
            {
                Exception x = e is TargetInvocationException && e.InnerException != null ? e.InnerException : e;
                Console.WriteLine(OD.Clean("Couldn't make the login: " + x.GetType().Name + ": " + x.Message));
                Console.WriteLine("Check the administrator login, and that MySQL/MariaDB runs on this computer.");
                return 1;
            }
            Console.WriteLine("Done: Profound's database login '" + User + "' is made and kept encrypted on this computer.");
            Console.WriteLine("Now run:  .\\agent\\odbridge\\ProfoundOD.exe check");
            return 0;
        }
    }

    // The "Profound" Open Dental user's sign-in (made in Open Dental: Setup > Security), typed once, kept encrypted by
    // Windows for this Windows user next to the database login.
    public static class OdUser
    {
        public static string FilePath()
        {
            return Path.Combine(Path.GetDirectoryName(OwnLogin.FilePath()), "odbridge_user.dat");
        }

        public static string[] Load()
        {
            string p = FilePath();
            if (!File.Exists(p)) return null;
            byte[] plain = ProtectedData.Unprotect(File.ReadAllBytes(p), null, Place.Scope);
            string[] parts = Encoding.UTF8.GetString(plain).Split('\n');
            if (parts.Length < 2 || parts[0] == "") return null;
            OD.Secret(parts[1]);
            return new[] { parts[0], parts[1] };
        }

        public static string Name() { string[] u = Load(); return u == null ? "" : u[0]; }

        public static int Setup()
        {
            Console.WriteLine("This keeps the sign-in of the Open Dental user Profound works as (made in Open Dental:");
            Console.WriteLine("Setup > Security). It's kept encrypted on this computer for this Windows user only.");
            Console.Write("Open Dental user [Profound]: ");
            string user = (Console.ReadLine() ?? "").Trim();
            if (user == "") user = "Profound";
            Console.Write("Its password (hidden): ");
            string pw = OwnLogin.ReadHiddenPublic();
            if (user.IndexOf('"') >= 0 || pw.IndexOf('"') >= 0)
            {
                Console.WriteLine("The user name and password can't contain the \" character. Change it in Open Dental and try again.");
                return 1;
            }
            string p = FilePath();
            Directory.CreateDirectory(Path.GetDirectoryName(p));
            File.WriteAllBytes(p, ProtectedData.Protect(Encoding.UTF8.GetBytes(user + "\n" + pw), null, Place.Scope));
            Console.WriteLine("Kept. Now run:  .\\agent\\odbridge\\ProfoundOD.exe ui-signin");
            return 0;
        }

        // Open Dental's own start-up options for signing in: database login + Open Dental user
        public static string StartArgs()
        {
            string[] db = OwnLogin.Load();
            if (db == null) throw new Stop("Profound's database login isn't made yet: run  .\\agent\\odbridge\\ProfoundOD.exe setup-database");
            string[] od = Load();
            if (od == null) throw new Stop("The Profound Open Dental user's sign-in isn't kept yet: run  .\\agent\\odbridge\\ProfoundOD.exe setup-user");
            string[] sd = OD.ServerAndDatabase();
            return Arg("ServerName", sd[0]) + " " + Arg("DatabaseName", sd[1]) + " " + Arg("MySqlUser", db[0]) + " "
                   + Arg("MySqlPassword", db[1]) + " " + Arg("UserName", od[0]) + " " + Arg("OdPassword", od[1]);
        }

        static string Arg(string name, string value) { return "\"" + name + "=" + value + "\""; }
    }

    public class Stop : Exception { public Stop(string m) : base(m) { } }
    public class MissingStep : Exception { public MissingStep(string m) : base(m) { } }

    public static class Program
    {
        static readonly StringBuilder Report = new StringBuilder();

        static void Say(string line)
        {
            line = OD.Clean(line);
            Console.WriteLine(line);
            Report.AppendLine(line);
        }

        // Open Dental draws in real screen pixels (it handles display scaling itself). This program must too, or Windows
        // hands it scaled-down window positions and sizes while Open Dental's scroll bars and pictures are in real pixels.
        [System.Runtime.InteropServices.DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr value);
        [System.Runtime.InteropServices.DllImport("user32.dll")] static extern bool SetProcessDPIAware();
        public static string Scaling = "not set";

        static void RealPixels()
        {
            try { if (SetProcessDpiAwarenessContext(new IntPtr(-4))) { Scaling = "per monitor"; return; } }   // PER_MONITOR_AWARE_V2
            catch (EntryPointNotFoundException) { }
            catch (DllNotFoundException) { return; }
            try { if (SetProcessDPIAware()) Scaling = "system"; }
            catch (EntryPointNotFoundException) { }
        }

        static int Main(string[] args)
        {
            if (Environment.OSVersion.Platform == PlatformID.Win32NT) RealPixels();
            string command = args.Length > 0 ? args[0].ToLowerInvariant() : "check";
            string folder = "";
            for (int i = 1; i + 1 < args.Length; i++)
                if (args[i] == "--folder") folder = args[i + 1];
            if (command == "setup-database")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Load(folder);
                return OwnLogin.Setup();
            }
            if (command == "keep-login") return Boot.KeepLogin(args);
            if (command == "kept-user") return Boot.KeptUser();
            // ready: may Open Dental be started now? 0 yes, 4 its database doesn't answer (yet), 5 it's being updated.
            // A short program of its own, so serve never holds a file of Open Dental's folder open.
            if (command == "ready")
            {
                try
                {
                    if (folder == "") folder = OD.FindFolder();
                    if (folder == "") return 4;
                    OD.Folder = folder;
                    OD.Load(folder);
                    using (System.Data.IDbConnection con = OwnLogin.OpenDatabase())
                    {
                        object on = OwnLogin.Scalar(con, "SELECT ValueString FROM preference WHERE PrefName='UpdateInProgressOnComputerName'");
                        return on != null && Convert.ToString(on).Trim() != "" ? 5 : 0;
                    }
                }
                catch (Exception e) { Console.WriteLine(OD.Clean(e.GetType().Name + ": " + e.Message)); return 4; }
            }
            if (command == "serve" || command == "job")
            {
                int elsewhere = Boot.OnNormalStation(args);
                if (elsewhere != -1) return elsewhere;
            }
            if (command == "setup-user")
            {
                return OdUser.Setup();
            }
            if (command == "ui-signin")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Folder = folder;
                string startArgs;
                try { startArgs = OdUser.StartArgs(); }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                return HiddenDesktop.SignInLook(folder, startArgs);
            }
            if (command == "ui-doubleclick")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Folder = folder;
                OD.Load(folder);
                string startArgs;
                try { startArgs = OdUser.StartArgs() + " \"PatNum=90\""; }      // test lewis selected, so the window that opens is about them
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                return HiddenDesktop.ProbeLook(folder, startArgs);
            }
            if (Array.IndexOf(args, "--details") > 0) HiddenDesktop.Details = true;
            if (Array.IndexOf(args, "--plain") > 0) HiddenDesktop.Plain = true;
            // --attach: the job uses the Open Dental kept running by serve (not for ui-birthdate: it needs the Family module)
            if (Array.IndexOf(args, "--attach") > 0 && command.StartsWith("ui-") && command != "ui-birthdate" && command != "ui-details" && command != "ui-serve")
            {
                HiddenDesktop.Attach = true;
                var rest = new System.Collections.Generic.List<string>(args);
                rest.Remove("--attach");
                if (command != "ui-fulltest") args = rest.ToArray();
            }
            int startView = Array.IndexOf(args, "--start-view");
            if (startView > 0 && startView + 1 < args.Length) HiddenDesktop.StartView = args[startView + 1];
            // What the clinic program asks for (real patients), and the same for the tests (test patients only): ProfoundODJob.cs
            if (command == "job" || command == "ui-job")
            {
                bool real = command == "job";
                int ii = Array.IndexOf(args, real ? "--in" : "--name"), oi = Array.IndexOf(args, "--out");
                if (ii < 0 || ii + 1 >= args.Length || (real && (oi < 0 || oi + 1 >= args.Length))) { Console.WriteLine("Usage: ProfoundOD.exe job --in <file> --out <file>"); return 2; }
                string file = real ? args[ii + 1] : Path.Combine(Path.Combine(Path.GetDirectoryName(System.Reflection.Assembly.GetExecutingAssembly().Location), "jobs"), args[ii + 1] + ".txt");
                string text, answer;
                try { text = File.ReadAllText(file, Encoding.UTF8); }
                catch (IOException) { Console.WriteLine("The job's file isn't there"); return 2; }
                if (real) try { File.Delete(file); } catch (IOException) { }        // it holds the patient's details
                try
                {
                    if (folder == "") folder = OD.FindFolder();
                    if (folder == "") throw new Stop("Open Dental's folder wasn't found");
                    OD.Folder = folder;
                    OD.Load(folder);
                    answer = HiddenDesktop.RunJob(folder, OdUser.StartArgs(), text, real);
                }
                catch (Stop e) { answer = "{\"result\": \"retry\", \"apt\": 0, \"pat\": 0, \"changed\": false, \"why\": " + HiddenDesktop.Json(OD.Clean(e.Message)) + "}"; }
                if (real) File.WriteAllText(args[oi + 1], answer, new UTF8Encoding(false));
                Console.WriteLine("ANSWER " + answer);
                return 0;
            }
            if (command == "ui-day")
            {
                if (folder == "") folder = OD.FindFolder();
                OD.Folder = folder;
                OD.Load(folder);
                DateTime day;
                int di = Array.IndexOf(args, "--date");
                if (di < 0 || di + 1 >= args.Length || !DateTime.TryParseExact(args[di + 1], "yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture, System.Globalization.DateTimeStyles.None, out day))
                { Console.WriteLine("Usage: ProfoundOD.exe ui-day --date 2026-12-15   (only shows the day)"); return 2; }
                try { return HiddenDesktop.DayLook(folder, OdUser.StartArgs(), day); }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
            }
            if (command == "ui-eyes")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Folder = folder;
                string startArgs;
                try { startArgs = OdUser.StartArgs(); }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                return HiddenDesktop.EyesLook(folder, startArgs);
            }
            if (command == "ui-boot") return Boot.Command(args);
            if (command == "boot-run") return Boot.Run();
            if (command == "boot-service") { System.ServiceProcess.ServiceBase.Run(new StartService()); return 0; }
            if (command == "serve" || command == "ui-serve")
            {
                string sub = command == "serve" ? "run" : (args.Length > 1 ? args[1].ToLowerInvariant() : "status");
                if (sub == "stop") return HiddenDesktop.ServeStop();
                if (sub == "status") return HiddenDesktop.ServeStatus();
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Folder = folder;
                string startArgs;
                try { startArgs = OdUser.StartArgs(); }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                if (sub == "start") return HiddenDesktop.ServeStart();
                HiddenDesktop.Quiet = Array.IndexOf(args, "--quiet") > 0;
                return HiddenDesktop.Serve(folder, startArgs);
            }
            // ui-history --apt N: Open Dental's own audit trail for one appointment (read only; test patients only)
            if (command == "ui-history")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Folder = folder;
                OD.Load(folder);
                long apt = 0;
                for (int i = 1; i + 1 < args.Length; i++) if (args[i] == "--apt") long.TryParse(args[i + 1], out apt);
                if (apt <= 0) { Console.WriteLine("Usage: ProfoundOD.exe ui-history --apt N"); return 2; }
                using (System.Data.IDbConnection con = OwnLogin.OpenDatabase())
                {
                    object pat = OwnLogin.Scalar(con, "SELECT a.PatNum FROM appointment a JOIN patient p ON p.PatNum=a.PatNum WHERE a.AptNum=" + apt + " AND (a.PatNum=90 OR p.LName='Profoundtest')");
                    if (pat == null) { Console.WriteLine("Appointment " + apt + " isn't a test patient's (or doesn't exist)"); return 1; }
                    foreach (object[] r in OwnLogin.Rows(con, "SELECT AptStatus, AptDateTime, Op, DateTStamp FROM appointment WHERE AptNum=" + apt))
                        Console.WriteLine("Now: status " + r[0] + ", " + r[1] + ", chair " + r[2] + ", last changed " + r[3]);
                    foreach (object[] r in OwnLogin.Rows(con, "SELECT s.LogDateTime, u.UserName, s.CompName, s.PermType, s.LogText FROM securitylog s LEFT JOIN userod u ON u.UserNum=s.UserNum WHERE s.PatNum=" + pat + " AND s.LogDateTime >= DATE_SUB(NOW(), INTERVAL 2 HOUR) ORDER BY s.LogDateTime, s.SecurityLogNum"))
                        Console.WriteLine(r[0] + "  user " + r[1] + "  on " + r[2] + "  [" + r[3] + "]  " + r[4]);
                }
                return 0;
            }
            if (command == "ui-fulltest") return FullTest(args);
            if (command == "ui-break")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Folder = folder;
                OD.Load(folder);
                long apt = 0; string type = null, then = null;
                for (int i = 1; i < args.Length; i++)
                {
                    if (args[i] == "--short") HiddenDesktop.Short = true;
                    if (i + 1 < args.Length && args[i] == "--apt") long.TryParse(args[i + 1], out apt);
                    if (i + 1 < args.Length && args[i] == "--type") type = args[i + 1];
                    if (i + 1 < args.Length && args[i] == "--then") then = args[i + 1];
                }
                if (type != null) type = type.ToLowerInvariant() == "missed" ? "Missed" : type.ToLowerInvariant() == "cancelled" ? "Cancelled" : null;
                if (then != null) then = then.ToLowerInvariant();
                if (apt <= 0 || type == null || (then != "unscheduled" && then != "leave"))
                { Console.WriteLine("Usage: ProfoundOD.exe ui-break --apt 130 --type Cancelled|Missed --then unscheduled|leave [--short]"); return 2; }
                string startArgs;
                try { startArgs = OdUser.StartArgs() + " \"PatNum=90\""; }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                return HiddenDesktop.BreakLook(folder, startArgs, apt, type, then == "unscheduled");
            }
            if (command == "ui-confirm")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Folder = folder;
                OD.Load(folder);
                long apt = 0; string status = null;
                for (int i = 1; i < args.Length; i++)
                {
                    if (args[i] == "--short") HiddenDesktop.Short = true;
                    if (i + 1 < args.Length && args[i] == "--apt") long.TryParse(args[i + 1], out apt);
                    if (i + 1 < args.Length && args[i] == "--status") status = args[i + 1];
                }
                if (apt <= 0 || string.IsNullOrEmpty(status))
                { Console.WriteLine("Usage: ProfoundOD.exe ui-confirm --apt 130 --status Confirmed [--short]"); return 2; }
                string startArgs;
                try { startArgs = OdUser.StartArgs() + " \"PatNum=90\""; }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                return HiddenDesktop.ConfirmLook(folder, startArgs, apt, status);
            }
            if (command == "ui-move")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Folder = folder;
                OD.Load(folder);
                long apt = 0, keep = 0; string date = null, time = null, chair = null, pattern = "";
                for (int i = 1; i < args.Length; i++)
                {
                    if (args[i] == "--short") HiddenDesktop.Short = true;
                    if (i + 1 < args.Length)
                    {
                        if (args[i] == "--apt") long.TryParse(args[i + 1], out apt);
                        if (args[i] == "--date") date = args[i + 1];
                        if (args[i] == "--time") time = args[i + 1];
                        if (args[i] == "--chair") chair = args[i + 1];
                        if (args[i] == "--pattern") pattern = args[i + 1].Replace('o', '/');
                        if (args[i] == "--keep-status") long.TryParse(args[i + 1], out keep);      // finishing a stopped move: the confirmation it had
                    }
                }
                DateTime to;
                if (apt <= 0 || date == null || time == null
                    || !DateTime.TryParseExact(date + " " + time, "yyyy-MM-dd H:mm", System.Globalization.CultureInfo.InvariantCulture,
                                               System.Globalization.DateTimeStyles.None, out to))
                {
                    Console.WriteLine("Usage: ProfoundOD.exe ui-move --apt 130 --date 2026-12-22 --time 10:00 [--chair \"Operatory 2\"] [--short]");
                    return 2;
                }
                string startArgs;
                try { startArgs = OdUser.StartArgs() + " \"PatNum=90\""; }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                if (!System.Text.RegularExpressions.Regex.IsMatch(pattern, "^[X/]{0,96}$")) { Console.WriteLine("--pattern: one letter per 5 minutes, X = provider time, o = not"); return 2; }
                return HiddenDesktop.MoveLook(folder, startArgs, apt, to, chair, pattern, keep);
            }
            if (command == "ui-book")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Folder = folder;
                OD.Load(folder);
                string startArgs;
                try { startArgs = OdUser.StartArgs() + " \"PatNum=90\""; }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                int days = 1;
                for (int i = 1; i < args.Length; i++)
                {
                    if (args[i] == "--short") HiddenDesktop.Short = true;
                    if (args[i] == "--date" && i + 1 < args.Length)
                    {
                        DateTime d;
                        if (!DateTime.TryParseExact(args[i + 1], "yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture,
                                                    System.Globalization.DateTimeStyles.None, out d))
                        { Console.WriteLine("The date must look like 2026-12-23"); return 2; }
                        days = (d.Date - DateTime.Today).Days;
                        if (days < 1 || days > HiddenDesktop.MaxDays) { Console.WriteLine("The date must be from tomorrow up to " + HiddenDesktop.MaxDays + " days ahead"); return 2; }
                    }
                }
                long pat = 90;
                int at = -1;
                string chair = null;
                for (int i = 1; i + 1 < args.Length; i++)
                {
                    DateTime t;
                    if (args[i] == "--pat") long.TryParse(args[i + 1], out pat);
                    if (args[i] == "--chair") chair = args[i + 1];
                    if (args[i] == "--time" && DateTime.TryParseExact(args[i + 1], "H:mm", System.Globalization.CultureInfo.InvariantCulture, System.Globalization.DateTimeStyles.None, out t)) at = t.Hour * 60 + t.Minute;
                }
                if (pat <= 0 || (at >= 0) != (chair != null) || (at < 0 && Array.IndexOf(args, "--time") > 0))
                { Console.WriteLine("Usage: ProfoundOD.exe ui-book --date 2026-12-28 [--pat N] [--time 9:00 --chair \"Operatory 1\"]"); return 2; }
                long prov = 0; string pattern = "", codes = ""; bool? isNew = null;
                for (int i = 1; i < args.Length; i++)
                {
                    if (args[i] == "--show") HiddenDesktop.ShowEdit = true;
                    if (args[i] == "--new") isNew = true;
                    if (args[i] == "--not-new") isNew = false;
                    if (i + 1 >= args.Length) continue;
                    if (args[i] == "--prov") long.TryParse(args[i + 1], out prov);
                    if (args[i] == "--pattern") pattern = args[i + 1].Replace('o', '/');        // o = not provider time (the test runner takes no "/")
                    if (args[i] == "--codes") codes = args[i + 1];
                }
                if (!System.Text.RegularExpressions.Regex.IsMatch(pattern, "^[X/]{0,96}$")) { Console.WriteLine("--pattern: one letter per 5 minutes, X = provider time, o = not, like ooXXXXXXXXoo"); return 2; }
                try { if (!HiddenDesktop.Wants(prov, isNew, pattern, codes)) return 1; }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                return HiddenDesktop.BookLook(folder, startArgs, days, pat, at, chair);
            }
            if (command == "ui-procedures")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Folder = folder;
                OD.Load(folder);
                long apt = 0;
                string add = null, remove = null;
                for (int i = 1; i < args.Length; i++)
                {
                    if (args[i] == "--short") HiddenDesktop.Short = true;
                    if (i + 1 >= args.Length) continue;
                    if (args[i] == "--apt") long.TryParse(args[i + 1], out apt);
                    if (args[i] == "--add") add = args[i + 1];
                    if (args[i] == "--remove") remove = args[i + 1];
                }
                if (apt <= 0 || string.IsNullOrEmpty(add) || string.IsNullOrEmpty(remove) || !System.Text.RegularExpressions.Regex.IsMatch(remove, "^[A-Za-z0-9.]{1,15}$"))
                { Console.WriteLine("Usage: ProfoundOD.exe ui-procedures --apt N --add \"Prophy-Adult\" --remove T1356   (a quick-add name; a procedure code)"); return 2; }
                long pat;
                using (System.Data.IDbConnection con = OwnLogin.OpenDatabase())
                {
                    object p = OwnLogin.Scalar(con, "SELECT PatNum FROM appointment WHERE AptNum=" + apt);
                    if (p == null) { Console.WriteLine("There's no appointment " + apt); return 1; }
                    pat = Convert.ToInt64(p);
                }
                string startArgs;
                try { startArgs = OdUser.StartArgs() + " \"PatNum=" + pat + "\""; }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                return HiddenDesktop.ProcsLook(folder, startArgs, apt, add, remove);
            }
            if (command == "ui-birthdate" || command == "ui-details")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Folder = folder;
                OD.Load(folder);
                long pat = 0;
                DateTime birth = DateTime.MinValue;
                string phone = "", email = "";
                if (Array.IndexOf(args, "--test-email") > 0) email = "profoundtest2@example.com";     // the test runner takes no "@"
                for (int i = 1; i + 1 < args.Length; i++)
                {
                    if (args[i] == "--short") HiddenDesktop.Short = true;
                    if (args[i] == "--pat") long.TryParse(args[i + 1], out pat);
                    if (args[i] == "--phone") phone = args[i + 1];
                    if (args[i] == "--email") email = args[i + 1];
                    if (args[i] == "--date") DateTime.TryParseExact(args[i + 1], "yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture, System.Globalization.DateTimeStyles.None, out birth);
                }
                if (args.Length > 0 && args[args.Length - 1] == "--short") HiddenDesktop.Short = true;
                bool noDate = Array.IndexOf(args, "--date") < 0;
                if (pat <= 0 || (!noDate && (birth.Year < 1900 || birth > DateTime.Today)) || (noDate && phone == "" && email == "")
                    || (phone != "" && !System.Text.RegularExpressions.Regex.IsMatch(phone, "^[2-9][0-9]{9}$"))
                    || (email != "" && !System.Text.RegularExpressions.Regex.IsMatch(email, "^[^@ ]+@[^@ ]+[.][^@ ]+$")))
                { Console.WriteLine("Usage: ProfoundOD.exe ui-details --pat N [--date 1990-01-15] [--phone 5555550142] [--email a@b.com]   (a made-up Profoundtest patient; only empty fields are filled)"); return 2; }
                string startArgs;
                try { startArgs = OdUser.StartArgs() + " \"PatNum=" + pat + "\" \"Module=family\""; }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                return HiddenDesktop.BirthLook(folder, startArgs, pat, birth, phone, email);
            }
            if (command == "ui-newpatient")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Folder = folder;
                OD.Load(folder);
                string startArgs;
                try { startArgs = OdUser.StartArgs() + " \"PatNum=90\""; }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                int days = 0;
                bool book = false;
                string first = "", chair = null, pattern = "", codes = "", gender = "";
                long prov = 0;
                int at = -1;
                bool? isNew = null;
                for (int i = 1; i < args.Length; i++)
                {
                    if (args[i] == "--new") isNew = true;
                    if (args[i] == "--not-new") isNew = false;
                    if (args[i] == "--show") HiddenDesktop.ShowEdit = true;
                    if (i + 1 < args.Length)
                    {
                        DateTime t;
                        if (args[i] == "--prov") long.TryParse(args[i + 1], out prov);
                        if (args[i] == "--pattern") pattern = args[i + 1].Replace('o', '/');
                        if (args[i] == "--codes") codes = args[i + 1];
                        if (args[i] == "--chair") chair = args[i + 1];
                        if (args[i] == "--gender") gender = args[i + 1];
                        if (args[i] == "--time" && DateTime.TryParseExact(args[i + 1], "H:mm", System.Globalization.CultureInfo.InvariantCulture, System.Globalization.DateTimeStyles.None, out t)) at = t.Hour * 60 + t.Minute;
                    }
                    if (args[i] == "--short") HiddenDesktop.Short = true;
                    if (args[i] == "--book") book = true;
                    if (args[i] == "--no-birthdate") HiddenDesktop.NoBirthdate = true;
                    if (args[i] == "--no-contact") HiddenDesktop.NoContact();
                    if (args[i] == "--first" && i + 1 < args.Length)
                    {
                        first = args[i + 1];
                        if (!System.Text.RegularExpressions.Regex.IsMatch(first, "^[A-Z][a-z0-9]{1,20}$"))
                        { Console.WriteLine("The first name must be one word starting with a capital letter, like Ada"); return 2; }
                    }
                    if (args[i] == "--date" && i + 1 < args.Length)
                    {
                        DateTime d;
                        if (!DateTime.TryParseExact(args[i + 1], "yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture,
                                                    System.Globalization.DateTimeStyles.None, out d))
                        { Console.WriteLine("The date must look like 2026-12-23"); return 2; }
                        days = (d.Date - DateTime.Today).Days;
                        if (days < 1 || days > HiddenDesktop.MaxDays) { Console.WriteLine("The date must be from tomorrow up to " + HiddenDesktop.MaxDays + " days ahead"); return 2; }
                    }
                }
                if (days == 0) { Console.WriteLine("Usage: ProfoundOD.exe ui-newpatient --date 2026-12-28 [--book] [--first Ada]"); return 2; }
                if ((at >= 0) != (chair != null) || (gender != "" && gender != "Male" && gender != "Female") || !System.Text.RegularExpressions.Regex.IsMatch(pattern, "^[X/]{0,96}$"))
                { Console.WriteLine("Usage: ... [--time 9:00 --chair \"Operatory 1\"] [--gender Male|Female] [--prov N] [--pattern XXXX] [--codes \"D0150\"] [--new|--not-new]"); return 2; }
                try { if (!HiddenDesktop.Wants(prov, isNew, pattern, codes)) return 1; }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                return HiddenDesktop.NewPatientLook(folder, startArgs, days, book, first, at, chair, gender);
            }
            if (command == "ui-selectpatient")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Folder = folder;
                OD.Load(folder);
                string startArgs;
                try { startArgs = OdUser.StartArgs() + " \"PatNum=90\""; }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                return HiddenDesktop.PressLook(folder, startArgs);
            }
            if (command == "ui-mark")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                OD.Folder = folder;
                OD.Load(folder);
                string startArgs;
                try { startArgs = OdUser.StartArgs(); }
                catch (Stop e) { Console.WriteLine(e.Message); return 1; }
                return HiddenDesktop.MarkLook(folder, startArgs);
            }
            if (command == "ui-look")
            {
                if (folder == "") folder = OD.FindFolder();
                if (folder == "") { Console.WriteLine("Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
                return HiddenDesktop.Look(folder);
            }
            if (command != "check")
            {
                Console.WriteLine("Usage: ProfoundOD.exe check | setup-database | setup-user | ui-look | ui-signin | ui-mark | ui-doubleclick | ui-selectpatient | ui-book [--date 2026-12-23] [--short] | ui-move --apt N --date D --time T [--chair C] | ui-confirm --apt N --status S | ui-break --apt N --type Cancelled|Missed --then unscheduled|leave | ui-newpatient --date D [--book] [--no-birthdate] | ui-birthdate --pat N --date D | ui-procedures --apt N --add Q --remove CODE | ui-fulltest --date D [--folder \"C:\\Program Files (x86)\\Open Dental\"]");
                return 2;
            }
            int code = Check(folder);
            try
            {
                string desktop = Place.Reports;
                string file = Path.Combine(desktop, "Profound Open Dental connection check.txt");
                File.WriteAllText(file, Report.ToString(), Encoding.UTF8);
                Console.WriteLine();
                Console.WriteLine("Saved: " + file);
            }
            catch (Exception e) { Console.WriteLine("Couldn't save the report: " + e.Message); }
            return code;
        }

        // The whole process in one go, each step its own run of this program (a fresh hidden Open Dental each time) with its
        // own database read-back: book a new appointment for test lewis, confirm it, move it, break it. Stops at the first
        // step that fails. One report: agent\odbridge\results\full test.txt (and on the Desktop).
        static int FullTest(string[] args)
        {
            string date = null, moveTime = "11:00", moveChair = "Operatory 2", breakThen = "leave";
            for (int i = 1; i + 1 < args.Length; i++)
            {
                if (args[i] == "--date") date = args[i + 1];
                if (args[i] == "--move-time") moveTime = args[i + 1];
                if (args[i] == "--move-chair") moveChair = args[i + 1];
                if (args[i] == "--break-then") breakThen = args[i + 1];
            }
            DateTime d;
            if (date == null || !DateTime.TryParseExact(date, "yyyy-MM-dd", System.Globalization.CultureInfo.InvariantCulture, System.Globalization.DateTimeStyles.None, out d)
                || (d.Date - DateTime.Today).Days < 1 || (d.Date - DateTime.Today).Days > 60 || (breakThen != "leave" && breakThen != "unscheduled"))
            {
                Console.WriteLine("Usage: ProfoundOD.exe ui-fulltest --date 2026-12-28 [--move-time 11:00] [--move-chair \"Operatory 2\"] [--break-then leave|unscheduled]");
                return 2;
            }
            string exe = System.Reflection.Assembly.GetExecutingAssembly().Location;
            var report = new StringBuilder();
            var summary = new List<string>();
            Action<string> say = delegate (string line) { Console.WriteLine(line); report.AppendLine(line); };
            say("Profound: the full process through Open Dental's own windows, for test lewis on " + d.ToString("ddd MMM d", System.Globalization.CultureInfo.InvariantCulture)
                + ": book, confirm, move to " + moveTime + " in " + moveChair + ", break (Cancelled, " + (breakThen == "leave" ? "left on the schedule as broken" : "to the Unscheduled List") + ")"
                + "; then a new made-up patient books online (no birthdate), the birthdate is filled in, and that appointment's procedures change (add Prophy-Adult, remove the Exam)");
            say("Made: " + DateTime.Now.ToString("yyyy-MM-dd HH:mm"));
            Func<string, string, string[]> step = delegate (string title, string cmdArgs)
            {
                say("");
                say("################ " + title + ": ProfoundOD.exe " + cmdArgs);
                if (HiddenDesktop.Attach && !cmdArgs.StartsWith("ui-birthdate")) cmdArgs += " --attach";
                if (HiddenDesktop.Plain) cmdArgs += " --plain";
                var psi = new ProcessStartInfo(exe, cmdArgs);
                psi.UseShellExecute = false;
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;
                psi.CreateNoWindow = true;
                var started = DateTime.Now;
                using (var p2 = Process.Start(psi))
                {
                    string output = p2.StandardOutput.ReadToEnd() + p2.StandardError.ReadToEnd();
                    p2.WaitForExit();
                    foreach (string l in output.Replace("\r", "").Split('\n')) if (!l.StartsWith("Saved: ")) say(l);
                    int secs = (int)(DateTime.Now - started).TotalSeconds;
                    summary.Add((p2.ExitCode == 0 ? "OK      " : "FAILED  ") + title + " (" + secs + " s)");
                    return new[] { p2.ExitCode.ToString(), output };
                }
            };
            int code = 1;
            string apt = null, newPat = null, newApt = null;
            string[] r = step("1. Book", "ui-book --date " + date);
            var m = System.Text.RegularExpressions.Regex.Match(r[1], "BOOKED and read back: appointment (\\d+)");
            if (r[0] == "0" && m.Success)
            {
                apt = m.Groups[1].Value;
                r = step("2. Confirm", "ui-confirm --apt " + apt + " --status Confirmed");
                if (r[0] == "0")
                {
                    r = step("3. Move", "ui-move --apt " + apt + " --date " + date + " --time " + moveTime + " --chair \"" + moveChair + "\"");
                    if (r[0] == "0")
                    {
                        r = step("4. Break", "ui-break --apt " + apt + " --type Cancelled --then " + breakThen);
                        if (r[0] == "0")
                        {
                            // a new lead books online: a new patient (no birthdate yet) and their appointment
                            r = step("5. New patient + booking", "ui-newpatient --date " + date + " --book --no-birthdate");
                            var mp = System.Text.RegularExpressions.Regex.Match(r[1], "NEW PATIENT read back: patient (\\d+)");
                            var ma = System.Text.RegularExpressions.Regex.Match(r[1], "BOOKED and read back: appointment (\\d+)");
                            if (r[0] == "0" && mp.Success && ma.Success)
                            {
                                newPat = mp.Groups[1].Value; newApt = ma.Groups[1].Value;
                                r = step("6. Birthdate", "ui-birthdate --pat " + newPat + " --date 1990-01-15");
                                if (r[0] == "0")
                                {
                                    r = step("7. Procedures", "ui-procedures --apt " + newApt + " --add \"Prophy-Adult\" --remove T1356");
                                    if (r[0] == "0") code = 0;
                                }
                            }
                        }
                    }
                }
            }
            say("");
            say("################ Summary" + (apt == null ? "" : " (test lewis's appointment " + apt + ")") + (newPat == null ? "" : "; new patient " + newPat + ", appointment " + newApt));
            foreach (string l in summary) say(l);
            say(code == 0 ? "ALL STEPS PASSED" : "STOPPED at the first step that failed (see above)");
            try
            {
                string dir = Path.Combine(Path.GetDirectoryName(exe), "results");
                Directory.CreateDirectory(dir);
                File.WriteAllText(Path.Combine(dir, "full test.txt"), report.ToString(), Encoding.UTF8);
                File.WriteAllText(Path.Combine(Place.Reports, "Profound Open Dental full test.txt"), report.ToString(), Encoding.UTF8);
            }
            catch (Exception e) { Console.WriteLine("Couldn't save the report: " + e.Message); }
            return code;
        }

        static int Check(string folder)
        {
            Say("Profound: Open Dental connection check (reads only, writes nothing)");
            Say("Made: " + DateTime.Now.ToString("yyyy-MM-dd HH:mm") + "; " + (Environment.Is64BitProcess ? "64-bit" : "32-bit")
                + "; .NET " + Environment.Version);
            if (Environment.Is64BitProcess) Say("NOTE: this should run as 32-bit (Open Dental's files are 32-bit). Rebuild with build.cmd.");
            if (folder == "") folder = OD.FindFolder();
            if (folder == "") { Say("FAILED: Open Dental's folder wasn't found (no OpenDentBusiness.dll)."); return 1; }
            OD.Folder = folder;
            Say("Open Dental: " + folder + " (" + OD.FileVersion("OpenDentBusiness.dll") + ")");
            int step = 0;
            try
            {
                step = 1;
                OD.Load(folder);
                Say("OK   1. Open Dental's code loaded");

                step = 2;
                string where;
                try { where = OD.Connect(); }
                finally { foreach (string n in OD.Notes) Say("     " + n); }
                Say("OK   2. Connected through Open Dental's code to " + where);

                step = 3;
                string dbVersion = OD.Pref("ProgramVersion");
                string fileVersion = OD.FileVersion("OpenDentBusiness.dll");
                bool same = SameVersion(dbVersion, fileVersion);
                Say((same ? "OK   " : "FAILED ") + "3. Database version " + dbVersion + ", program files " + fileVersion
                    + (same ? "" : ": they must match (as Open Dental's own services require). Stopped."));
                if (!same) return 1;

                step = 4;
                object ops = OD.Call("OpenDentBusiness.Operatories", "GetDeepCopy", new[] { typeof(bool) }, true);
                object provs = OD.Call("OpenDentBusiness.Providers", "GetDeepCopy", new[] { typeof(bool) }, true);
                Say("OK   4. Chairs in use: " + OD.Count(ops) + "; providers in use: " + OD.Count(provs));

                step = 5;
                DateTime start = DateTime.Today, end = DateTime.Today.AddDays(14);
                object apts = OD.Call("OpenDentBusiness.Appointments", "GetForPeriodList",
                                      new[] { typeof(DateTime), typeof(DateTime), typeof(long) }, start, end, 0L);
                int total = 0, valid = 0, invalid = 0;
                foreach (object a in (IEnumerable)apts)
                {
                    total++;
                    bool ok = (bool)OD.Call("OpenDentBusiness.Appointments", "IsAppointmentHashValid",
                                            new[] { OD.T("OpenDentBusiness.Appointment") }, a);
                    if (ok) valid++; else invalid++;
                }
                Say("OK   5. Appointments in the next 14 days: " + total + " (Open Dental's integrity check: " + valid
                    + " pass, " + invalid + " would show a warning)");

                step = 6;
                object profound = OD.Call("OpenDentBusiness.Userods", "GetUserByNameNoCache", new[] { typeof(string) }, "Profound");
                if (profound != null)
                    Say("OK   6. An Open Dental user named \"Profound\" exists (user number " + OD.Get(profound, "UserNum") + ")");
                else
                    Say("--   6. No Open Dental user named \"Profound\" yet (needed for step 3: it's whose name the changes are made in)");

                step = 7;
                object defs = OD.Call("OpenDentBusiness.Defs", "GetDefsForCategory",
                                      new[] { OD.T("OpenDentBusiness.DefCat"), typeof(bool) },
                                      OD.Enum("OpenDentBusiness.DefCat", "ApptConfirmed"), true);
                var names = new List<string>();
                foreach (object d in (IEnumerable)defs) names.Add(OD.Get(d, "ItemName") + "=" + OD.Get(d, "DefNum"));
                Say("OK   7. Confirmation statuses: " + string.Join(", ", names.ToArray()));
                Say("OK   8. Broken appointment setting: procedure " + OD.Pref("BrokenApptProcedure")
                    + ", commlog " + OD.Pref("BrokenApptCommLog") + ", adjustment " + OD.Pref("BrokenApptAdjustment"));
                Say("");
                Say("Done. Nothing was written.");
                return 0;
            }
            catch (Exception e)
            {
                Say("FAILED at step " + step + ": " + e.GetType().Name + ": " + e.Message);
                Exception inner = e.InnerException;
                while (inner != null)
                {
                    Say("   because " + inner.GetType().Name + ": " + inner.Message);
                    inner = inner.InnerException;
                }
                string[] frames = (e.StackTrace ?? "").Split('\n');
                for (int i = 0; i < frames.Length && i < 3; i++)
                    if (frames[i].Trim() != "") Say("   " + frames[i].Trim());
                Say("Nothing was written.");
                return 1;
            }
        }

        static bool SameVersion(string a, string b)
        {
            string[] x = (a ?? "").Split('.'), y = (b ?? "").Split('.');
            if (x.Length < 3 || y.Length < 3) return false;
            for (int i = 0; i < 3; i++)
                if (x[i].Trim() != y[i].Trim()) return false;
            return true;
        }
    }
}
