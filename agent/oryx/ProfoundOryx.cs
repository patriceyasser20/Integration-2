/* ProfoundOryx.exe: a window that shows the clinic's Oryx, so the program can read it as the person signed in there (Oryx has
no key for us). Built by build.cmd with the C# compiler that comes with Windows (C# 5). The page part is oryx_page.js.

    ProfoundOryx.exe look --office <the clinic's Oryx address, e.g. abc.myoryx.ca>
        The first try (Dec 29): READS ONLY. A person signs in; it counts the coming days and watches for changes.
        Below the page, and in "Profound Oryx look.txt" on the Desktop, it says what it saw: counts, statuses, kinds of
        changes and times. Never a name. It never types, and never signs in by itself.
        --day 2027-11-25 (can be given more than once): also watches that day, every 10 seconds, and says what changed there.
        Today is watched every minute (a full day is about half a megabyte).
    ProfoundOryx.exe hidden --office <address> [--day ...]
        The same, but nobody sees it (Patrice, Dec 29). Only when Oryx needs a person to sign in, a small box opens at the
        bottom right, where our notification cards come (agent/screen), with Oryx's own sign-in page in it. It can't be
        closed, only moved; once somebody signed in it's gone again.
        What was typed there is kept once Oryx accepted it (class SignIn), and used when Oryx signs us out: ONE try, never a
        second one with the same sign-in, so Oryx doesn't lock the account. If that doesn't work the box opens.
    ProfoundOryx.exe serve --office <address>
        Hidden, and working for the clinic program (agent/oryx_window.py), which starts it. Lines of text both ways:
            in    7 day 2026-12-29        one day's appointments, cut down to what the sync needs (cut() in oryx_page.js)
                  8 patient 18474         one patient's appointments
                  9 chairs                the chairs
                  stop
            out   7 200 [...]             Oryx's number and the rows. 401: nobody is signed in, 0: not ready yet,
                                          504: no answer in time, 598 / 599: an answer that can't be used
                  - state in              starting | in | out | box (a person has to sign in: the box is open)
        It ends when the clinic program ends. Its report is oryx.log in the folder below, not on the Desktop.
    ProfoundOryx.exe host --office <address>
        What the clinic program starts when it's the Windows service, which has no screen: the same lines as "serve". It starts
        "serve" on the screen of whoever is signed in to Windows, with that person's own rights, and passes the lines on through
        a pipe only that person and Windows can open. When the person signs out it waits for the next one. Two more states:
        nobody (nobody is signed in to Windows) and runtime (this computer has no WebView2, Microsoft's Edge part).
        --here: on this same screen, without the service (for trying it out).
    ProfoundOryx.exe runtime
        Code 0 when this computer has WebView2, 3 when it doesn't. Shows nothing.
    ProfoundOryx.exe away
        For the uninstaller (the service): the signed-in person's window forgets its sign-in ("forget", without a message).
    ProfoundOryx.exe stop
        Ends the hidden one.
    ProfoundOryx.exe forget
        Signs this window out of Oryx for good: deletes its own browser folder on this computer.

Oryx's own sign-in (its cookie) stays in the window's browser folder, %LOCALAPPDATA%\Profound\Oryx, apart from Edge and Chrome.
"look" keeps no username or password. "hidden" keeps them in signin.dat there, encrypted by Windows for this Windows user on this
computer. They go nowhere but into Oryx's own sign-in page: not to our server, not into the report. */
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Text;
using System.Globalization;
using System.Diagnostics;
using System.IO;
using System.IO.Pipes;
using System.Reflection;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

[assembly: AssemblyTitle("Profound Oryx window")]
[assembly: AssemblyCompany("Profound Marketing")]
[assembly: AssemblyProduct("Profound program")]
[assembly: AssemblyVersion("0.4.1.0")]

static class Program
{
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();

    public static string Folder
    {
        get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Profound", "Oryx"); }
    }

    [STAThread]
    static int Main(string[] args)
    {
        try { SetProcessDPIAware(); } catch (Exception) { }
        Application.EnableVisualStyles();
        string what = args.Length > 0 ? args[0] : "";
        quiet = Array.IndexOf(args, "--quiet") > 0;
        if (what == "runtime") return Runtime() ? 0 : 3;
        if (what == "away") return Host.Away();
        if (what == "host")
        {
            string at = "";
            for (int i = 1; i < args.Length - 1; i++) if (args[i] == "--office") at = Office(args[i + 1]);
            return at == "" ? 2 : new Host(at, Array.IndexOf(args, "--here") > 0).Run();
        }
        if (what == "stop" || what == "forget") Stop();
        bool first;
        using (Mutex one = new Mutex(true, "Local\\ProfoundOryxWindow", out first))
        {
            if (!first && (what == "stop" || what == "forget")) first = Ended(one);
            if (!first && what == "serve") return 4;       // nobody reads a message box there
            if (!first) return Say("The Oryx window is open or running hidden already.\n\nTo end the hidden one: ProfoundOryx.exe stop", 1);
            if (what == "forget") return Forget();
            if (what == "stop") return Say("The Oryx program is stopped.", 0);
            string office = "";
            string pipe = "";
            List<string> days = new List<string>();
            for (int i = 1; i < args.Length - 1; i++)
            {
                DateTime d;
                if (args[i] == "--office") office = Office(args[i + 1]);
                if (args[i] == "--pipe" && Regex.IsMatch(args[i + 1], "^ProfoundOryx-[0-9a-f]{32}$")) pipe = args[i + 1];
                if (args[i] != "--day") continue;
                if (!DateTime.TryParseExact(args[i + 1], "yyyy-MM-dd", CultureInfo.InvariantCulture, DateTimeStyles.None, out d))
                    return Say("Write the day like this: --day 2027-11-25", 2);
                days.Add(d.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture));
            }
            if ((what != "look" && what != "hidden" && what != "serve") || office == "")
                return Say("Start it like this, with the clinic's own Oryx address:\n\nProfoundOryx.exe look --office abc.myoryx.ca", 2);
            if (!Runtime())
            { if (what == "serve") return 3; return Say("This computer doesn't have Microsoft Edge WebView2. Install \"Evergreen WebView2 Runtime\" from Microsoft, then try again.", 3); }
            Application.Run(new Window(office, days, what != "look", what == "serve", pipe));
            return 0;
        }
    }

    static bool quiet;                    // --quiet: no message box

    static bool Runtime()
    {
        try { return !string.IsNullOrEmpty(CoreWebView2Environment.GetAvailableBrowserVersionString()); }
        catch (Exception) { return false; }
    }

    public const string StopName = "Local\\ProfoundOryxStop";

    static void Stop()
    {
        try { using (EventWaitHandle e = EventWaitHandle.OpenExisting(StopName)) e.Set(); }
        catch (Exception) { }                 // nothing runs hidden
    }

    static bool Ended(Mutex one)
    {
        try { return one.WaitOne(10000); }
        catch (AbandonedMutexException) { return true; }
    }

    /* "https://ABC.myoryx.ca/kois/index.html#/schedule" -> "abc.myoryx.ca"; "" when it isn't an Oryx address */
    static string Office(string text)
    {
        Match m = Regex.Match(text.Trim().ToLowerInvariant(), @"^(?:https://)?([a-z0-9-]+\.myoryx\.(?:ca|com))(?:/.*)?$");
        return m.Success ? m.Groups[1].Value : "";
    }

    static int Forget()
    {
        try { if (Directory.Exists(Folder)) Directory.Delete(Folder, true); }
        catch (Exception e) { return Say("Couldn't sign out yet: " + e.Message + "\n\nWait a few seconds and try again.", 1); }
        return Say("Signed out: this window's Oryx sign-in is gone from this computer.", 0);
    }

    static int Say(string text, int code)
    {
        if (!quiet) MessageBox.Show(text, "Profound", MessageBoxButtons.OK, code == 0 ? MessageBoxIcon.Information : MessageBoxIcon.Warning);
        return code;
    }
}

class Window : Form
{
    const int DAYS = 5;                   // today and the next four
    readonly string office;
    readonly List<string> days;           // the days from --day
    readonly WebView2 web = new WebView2();
    readonly TextBox said = new TextBox();
    readonly System.Windows.Forms.Timer clock = new System.Windows.Forms.Timer();
    readonly string report;
    readonly string times = Path.Combine(Program.Folder, "signed_in.txt");   // when this sign-in began and was last seen
    string auth = "";                     // "", "in", "out", "unknown": what was last heard
    bool known;                           // signed in or out has been said once
    bool signedIn;
    DateTime asked = DateTime.MinValue, looked = DateTime.MinValue, watched = DateTime.MinValue, today = DateTime.MinValue, noAnswer = DateTime.MinValue;

    readonly bool hidden, serve;
    readonly string pipe;                 // serve: the host's pipe; "" = the lines come and go as this program's own input and output
    readonly float k = 1;                 // the screen's size setting (1.25 at 125%)
    readonly EventWaitHandle stop;
    readonly Panel head = new Panel();
    bool stopping, boxOpen;
    int outs;                             // how often in a row Oryx said "signed out"
    string typed;                         // what a person just typed in the box, until Oryx accepts it
    DateTime typedAt, sentAt = DateTime.MinValue;       // when the saved sign-in was sent
    int looks;                            // how often the sign-in form was looked for
    bool didntWork;
    DateTime loadAgain = DateTime.MaxValue;
    Point held;

    public Window(string office, List<string> days, bool hidden, bool serve, string pipe)
    {
        this.office = office;
        SignIn.Office = office;
        this.days = days;
        this.hidden = hidden;
        this.serve = serve;
        this.pipe = pipe;
        report = serve ? Path.Combine(Program.Folder, "oryx.log")
                       : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "Profound Oryx look.txt");
        Text = hidden ? "Profound notice" : "Profound: Oryx (test, only reads)";
        try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch (Exception) { }
        using (Graphics g = CreateGraphics()) k = Math.Max(1, g.DpiX / 96f);
        web.Dock = DockStyle.Fill;
        if (hidden)
        {
            stop = new EventWaitHandle(false, EventResetMode.AutoReset, Program.StopName);
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            TopMost = true;
            StartPosition = FormStartPosition.Manual;
            BackColor = Head.Edge; Padding = new Padding(1);
            Rectangle area = Screen.PrimaryScreen.WorkingArea;
            Size = new Size(Math.Min((int)(440 * k), area.Width), Math.Min((int)(505 * k), area.Height - (int)(24 * k)));
            head.Dock = DockStyle.Top; head.Height = (int)(88 * k); head.BackColor = Head.Back; head.Cursor = Cursors.SizeAll;
            head.Paint += delegate(object o, PaintEventArgs e) { Head.Draw(e.Graphics, didntWork ? "Please sign in to Oryx again" : "Please sign in to Oryx", k); };
            head.MouseDown += delegate(object o, MouseEventArgs e) { held = e.Location; };
            head.MouseMove += delegate(object o, MouseEventArgs e)
            {
                if (e.Button == MouseButtons.Left) Location = Inside(new Point(Left + e.X - held.X, Top + e.Y - held.Y));
            };
            Controls.Add(web); Controls.Add(head);
            web.BringToFront();
            Away();
        }
        else
        {
            Rectangle screen = Screen.PrimaryScreen.WorkingArea;
            Size = new Size(Math.Min(1400, screen.Width), Math.Min(950, screen.Height));
            StartPosition = FormStartPosition.CenterScreen;
            said.Multiline = true; said.ReadOnly = true; said.ScrollBars = ScrollBars.Vertical;
            said.Dock = DockStyle.Bottom; said.Height = Math.Max(180, ClientSize.Height / 4);
            said.Font = new Font("Consolas", 9f); said.BackColor = Color.White; said.TabStop = false;
            Controls.Add(web); Controls.Add(said);
            web.BringToFront();
        }
        Load += delegate { if (serve) Serve(); Start(); };
        FormClosing += Closing_;
        clock.Interval = 1000;
        clock.Tick += delegate { Tick(); };
    }

    // Shown without taking the keyboard from what somebody is typing, and not in Alt+Tab
    protected override bool ShowWithoutActivation { get { return hidden; } }
    protected override CreateParams CreateParams
    {
        get { CreateParams p = base.CreateParams; if (hidden) p.ExStyle |= 0x00000080; /* TOOLWINDOW */ return p; }
    }

    // A person can't close the box (Alt+F4 neither): only signing in puts it away. Windows itself always can.
    void Closing_(object o, FormClosingEventArgs e)
    {
        if (hidden && !stopping && e.CloseReason == CloseReason.UserClosing) { e.Cancel = true; return; }
        clock.Stop();
        Line((hidden ? "The hidden program ended" : "Window closed") + (signedIn ? ", still signed in" : "") + ".");
    }

    // ---- the box
    // Hidden means beside every screen, not "invisible": Edge would put an invisible page to sleep
    void Away()
    {
        Rectangle all = SystemInformation.VirtualScreen;
        Location = new Point(all.Left - Width - 2000, all.Top);
    }

    void Box(bool open)
    {
        if (!hidden || open == boxOpen) return;
        boxOpen = open;
        if (open)
        {
            Rectangle area = Screen.PrimaryScreen.WorkingArea;
            int gap = (int)(12 * k);
            Location = Inside(new Point(area.Right - Width - gap, area.Bottom - Height - gap));
            TopMost = true;
            head.Invalidate();
        }
        else Away();
        Line(open ? "The sign-in box is open, bottom right." : "The sign-in box is gone: hidden again.");
    }

    // ---- serve: the clinic program's questions
    readonly Dictionary<string, DateTime> waiting = new Dictionary<string, DateTime>();
    Stream answers;
    string toldState = "";
    const int ANSWER_SECONDS = 30;

    void Serve()
    {
        Stream questions;
        if (pipe != "")
        {
            NamedPipeClientStream p = new NamedPipeClientStream(".", pipe, PipeDirection.InOut, PipeOptions.Asynchronous, TokenImpersonationLevel.Anonymous);
            try { p.Connect(15000); } catch (Exception) { stopping = true; Close(); return; }
            questions = answers = p;
        }
        else { answers = Console.OpenStandardOutput(); questions = Console.OpenStandardInput(); }
        StreamReader from = new StreamReader(questions, new UTF8Encoding(false));
        Thread t = new Thread(delegate()
        {
            string line;
            do
            {
                try { line = from.ReadLine(); } catch (Exception) { line = null; }
                string l = line;
                try { BeginInvoke((MethodInvoker)delegate { Asked(l); }); } catch (Exception) { return; }     // the window is gone
            } while (line != null);
        });
        t.IsBackground = true;
        t.Start();
        TellState();
    }

    void Tell(string line)
    {
        byte[] b = new UTF8Encoding(false).GetBytes(line + "\n");
        try { answers.Write(b, 0, b.Length); answers.Flush(); }
        catch (Exception) { stopping = true; Close(); }        // the clinic program is gone
    }

    void TellState()
    {
        if (!serve || answers == null) return;
        string now = signedIn ? "in" : boxOpen ? "box" : known ? "out" : "starting";
        if (now != toldState) { toldState = now; Tell("- state " + now); }
    }

    static readonly Regex Ask1 = new Regex(@"^(\d{1,12}) (?:(day) (\d{4}-\d\d-\d\d)|(patient) (\d{1,12})|(chairs))$");

    void Asked(string line)
    {
        if (line == null) { stopping = true; Close(); }
        if (line == null || line == "") return;
        if (line == "stop") { stopping = true; Close(); return; }
        Match m = Ask1.Match(line);
        if (!m.Success) return;
        string id = m.Groups[1].Value;
        if (!signedIn) { Tell(id + (known ? " 401" : " 0")); return; }
        waiting[id] = DateTime.Now;
        string what = m.Groups[2].Value + m.Groups[4].Value + m.Groups[6].Value, arg = m.Groups[3].Value + m.Groups[5].Value;
        Ask("give('" + id + "', '" + what + "', '" + arg + "')");
    }

    /* "7 200 [...]" from the page */
    void Answered(string text)
    {
        int i = text.IndexOf(' ');
        if (i < 1 || !waiting.Remove(text.Substring(0, i))) return;
        if (text.IndexOf('\n') >= 0) text = text.Substring(0, i) + " 598";
        Tell(text);
        string code = text.Substring(i + 1);
        if (code == "401" || code == "403" || code == "440") asked = DateTime.MinValue;       // signed out? looked at right now
    }

    void Late()
    {
        List<string> late = new List<string>();
        foreach (KeyValuePair<string, DateTime> w in waiting) if ((DateTime.Now - w.Value).TotalSeconds > ANSWER_SECONDS) late.Add(w.Key);
        foreach (string id in late) { waiting.Remove(id); Tell(id + " 504"); }
    }

    // ---- the saved sign-in. One try each time Oryx signs us out; anything unexpected opens the box
    void TrySavedSignIn()
    {
        if (sentAt != DateTime.MinValue)
        {
            if ((DateTime.Now - sentAt).TotalSeconds < 30) return;       // Oryx is still answering
            Line("The saved sign-in didn't work. Not tried again.");
            didntWork = true;
            sentAt = DateTime.MinValue;
            Box(true);
            return;
        }
        string who, word;
        if (SignIn.Tried || SignIn.TooOften || !SignIn.Load(out who, out word)) { didntWork = SignIn.Tried; Box(true); return; }
        looks++;
        if (looks == 3) { web.CoreWebView2.Navigate("https://" + office + "/kois/index.html"); return; }     // still the old page
        if (looks > 6) { Line("Oryx's sign-in form wasn't found."); Box(true); return; }
        SignIn.Tried = true;              // on disk before it's sent: a restart in between never makes it two tries
        Ask("signin('" + Safe(who) + "', '" + Safe(word) + "')");
    }

    static string Safe(string t) { return Uri.EscapeDataString(t).Replace("'", "%27"); }

    /* a sign-in that was refused once is only trusted again when a person typed a new one, or when it did work after all */
    void Keep()
    {
        if (typed != null && (DateTime.Now - typedAt).TotalMinutes < 5 && SignIn.Save(typed)) { SignIn.Tried = false; Line("This computer remembers the sign-in now."); }
        else if (sentAt != DateTime.MinValue) { SignIn.Tried = false; SignIn.Count(); Line("Signed in with the saved sign-in: nobody had to do anything."); }
        else if (!known) SignIn.Tried = false;          // sent just before the program was started again: it worked
        typed = null; sentAt = DateTime.MinValue; looks = 0; didntWork = false;
    }

    // moved by its top, but never off the screen: it could not be found again
    Point Inside(Point p)
    {
        Rectangle area = Screen.FromPoint(new Point(p.X + Width / 2, p.Y + 20)).WorkingArea;
        return new Point(Math.Max(area.Left, Math.Min(p.X, area.Right - Width)), Math.Max(area.Top, Math.Min(p.Y, area.Bottom - Height)));
    }

    async void Start()
    {
        try
        {
            Directory.CreateDirectory(Program.Folder);
            Line("==== The Oryx window opened. It only reads; no names are written down.");
            CoreWebView2Environment env = await CoreWebView2Environment.CreateAsync(null, Path.Combine(Program.Folder, "browser"));
            await web.EnsureCoreWebView2Async(env);
            CoreWebView2 page = web.CoreWebView2;
            page.Settings.IsPasswordAutosaveEnabled = false;
            page.Settings.IsGeneralAutofillEnabled = false;
            page.Settings.AreDevToolsEnabled = false;
            page.Settings.IsStatusBarEnabled = false;
            if (hidden) Quiet(page);
            page.NavigationCompleted += delegate(object o, CoreWebView2NavigationCompletedEventArgs e)
            {
                if (!e.IsSuccess && e.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled && e.HttpStatusCode == 0) Later("Oryx's page didn't load (" + e.WebErrorStatus + ")");
            };
            page.WebMessageReceived += Heard;
            page.ProcessFailed += delegate(object o, CoreWebView2ProcessFailedEventArgs e) { Later("The page stopped working (" + e.ProcessFailedKind + ")"); };
            await page.AddScriptToExecuteOnDocumentCreatedAsync(PagePart());
            page.Navigate("https://" + office + "/kois/index.html");
            clock.Start();
        }
        catch (Exception e) { Line("Couldn't open Oryx: " + e.Message); }
    }

    // nothing of Oryx's page may show or sound outside the box
    void Quiet(CoreWebView2 page)
    {
        page.Settings.AreDefaultScriptDialogsEnabled = false;
        page.Settings.AreDefaultContextMenusEnabled = false;
        page.IsMuted = true;
        page.NewWindowRequested += delegate(object o, CoreWebView2NewWindowRequestedEventArgs e) { e.Handled = true; };
        page.DownloadStarting += delegate(object o, CoreWebView2DownloadStartingEventArgs e) { e.Cancel = true; };
        page.PermissionRequested += delegate(object o, CoreWebView2PermissionRequestedEventArgs e) { e.State = CoreWebView2PermissionState.Deny; };
        web.ZoomFactor = 0.8;
    }

    void Later(string why)
    {
        if (loadAgain == DateTime.MaxValue) Line(why + ". Loaded again in 30 seconds.");
        loadAgain = DateTime.Now.AddSeconds(30);
    }

    string PagePart()
    {
        using (Stream s = Assembly.GetExecutingAssembly().GetManifestResourceStream("oryx_page.js"))
        using (StreamReader r = new StreamReader(s, Encoding.UTF8))
            return r.ReadToEnd().Replace("%OFFICE%", office);
    }

    bool FromOryx(string address)
    {
        Uri u;
        return Uri.TryCreate(address, UriKind.Absolute, out u) && u.Scheme == "https" && u.Host == office;
    }

    /* the answer comes later, as a message (Heard). While a page loads there is nobody to ask: nothing happens */
    async void Ask(string what)
    {
        try
        {
            if (web.CoreWebView2 != null && FromOryx(web.CoreWebView2.Source))
                await web.CoreWebView2.ExecuteScriptAsync("window.profound && profound." + what);
        }
        catch (Exception) { }             // the page just closed or changed: asked again at the next tick
    }

    void Tick()
    {
        DateTime now = DateTime.Now;
        if (hidden && stop.WaitOne(0)) { stopping = true; Close(); return; }
        if (serve) { Late(); TellState(); }
        if (hidden && !boxOpen) Away();   // screens may have been plugged in or out
        if (now >= loadAgain)
        {
            loadAgain = DateTime.MaxValue;
            try { web.CoreWebView2.Navigate("https://" + office + "/kois/index.html"); } catch (Exception e) { Later("Couldn't load Oryx (" + e.GetType().Name + ")"); }
            return;
        }
        if (boxOpen) Ask("remember()");
        if ((now - asked).TotalSeconds >= (signedIn ? 60 : boxOpen ? 2 : 5)) { asked = now; Ask("auth()"); }
        if (signedIn && (now - watched).TotalSeconds >= 10)
        {
            watched = now;
            foreach (string d in days) Ask("watch('" + d + "')");
        }
        if (!serve && signedIn && (now - today).TotalSeconds >= 60) { today = now; Ask("watch('" + Day(now) + "')"); }
        if (signedIn && (now - looked).TotalMinutes >= 30)
        {
            looked = now;
            DateTime began, last;
            if (Times(out began, out last)) Line("Still signed in, " + Span(now - began) + " after signing in.");
        }
    }

    void Heard(object o, CoreWebView2WebMessageReceivedEventArgs e)
    {
        if (!FromOryx(e.Source)) return;
        string text;
        try { text = e.TryGetWebMessageAsString(); } catch (ArgumentException) { return; }
        if (text == null) return;
        if (text.StartsWith("profound:line:")) Line(text.Substring(14));
        else if (text.StartsWith("profound:auth:")) { Auth(text.Substring(14)); TellState(); }
        else if (serve && text.StartsWith("profound:answer:")) Answered(text.Substring(16));
        else if (text == "profound:signin:sent") { sentAt = DateTime.Now; Line("Oryx signed us out: signing in with the saved sign-in."); }
        else if (text == "profound:signin:noform") SignIn.Tried = false;      // nothing was sent
        else if (text.StartsWith("profound:typed:") && boxOpen && text.Length < 1000) { typed = text.Substring(15); typedAt = DateTime.Now; }
    }

    void Auth(string now)
    {
        if (now == "unknown")
        {
            if (auth != "unknown") { noAnswer = DateTime.Now; Line("Oryx doesn't answer properly. Asked again until it does."); }
            auth = now;
            return;                       // no proper answer isn't "signed out"
        }
        if (auth == "unknown") Line("Oryx answers again, after " + Span(DateTime.Now - noAnswer) + ".");
        auth = now;
        bool is_in = now == "in";
        outs = is_in ? 0 : outs + 1;
        if (is_in) { if (hidden && (typed != null || sentAt != DateTime.MinValue || SignIn.Tried)) Keep(); Box(false); }
        else if (hidden && !boxOpen && outs >= 2) TrySavedSignIn();      // twice: not for a page that is just loading
        if (is_in && (!signedIn || !known)) SignedIn();
        else if (!is_in && (signedIn || !known)) SignedOut();
        if (is_in) Remember(false);
        known = true;
    }

    void SignedIn()
    {
        DateTime began, last;
        bool kept = !known && Times(out began, out last);     // in at the very first answer: nobody typed anything
        Line(kept ? "SIGNED IN, without typing anything: the sign-in was kept." : "Signed in.");
        if (kept)
        {
            Times(out began, out last);
            Line("   This sign-in is " + Span(DateTime.Now - began) + " old. The window was last signed in " + Span(DateTime.Now - last) + " ago.");
        }
        signedIn = true;
        Remember(!kept);
        looked = DateTime.Now;
        if (serve) return;                // it's asked what the server needs; nothing is counted for a report
        Ask("session()");
        for (int i = 0; i < DAYS; i++) Ask("day('" + Day(DateTime.Now.AddDays(i)) + "')");
    }

    void SignedOut()
    {
        DateTime began, last;
        bool had = Times(out began, out last);
        if (signedIn) Line("SIGNED OUT by Oryx, " + Span(DateTime.Now - began) + " after signing in." + (hidden ? "" : " Somebody has to sign in again."));
        else if (had) Line("Not signed in any more. The last sign-in was " + Span(DateTime.Now - began) + " ago, last seen working " + Span(DateTime.Now - last) + " ago.");
        else Line("Not signed in yet: somebody has to sign in to Oryx.");
        signedIn = false;
        try { File.Delete(times); } catch (IOException) { }
    }

    /* signed_in.txt: when the sign-in began, and when it was last seen working */
    void Remember(bool begins)
    {
        DateTime began, last;
        if (begins || !Times(out began, out last)) began = DateTime.Now;
        try { File.WriteAllText(times, Stamp(began) + "\n" + Stamp(DateTime.Now)); } catch (IOException) { }
    }

    bool Times(out DateTime began, out DateTime last)
    {
        began = last = DateTime.Now;
        try
        {
            string[] t = File.ReadAllLines(times);
            began = DateTime.Parse(t[0], CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind).ToLocalTime();
            last = DateTime.Parse(t[1], CultureInfo.InvariantCulture, DateTimeStyles.RoundtripKind).ToLocalTime();
            return true;
        }
        catch (Exception) { return false; }
    }

    static string Stamp(DateTime t) { return t.ToUniversalTime().ToString("o", CultureInfo.InvariantCulture); }
    static string Day(DateTime t) { return t.ToString("yyyy-MM-dd", CultureInfo.InvariantCulture); }

    static string Span(TimeSpan t)
    {
        if (t.TotalSeconds < 90) return Math.Max(0, (int)t.TotalSeconds) + " seconds";
        if (t.TotalMinutes < 90) return (int)t.TotalMinutes + " minutes";
        return ((int)t.TotalHours) + " h " + t.Minutes + " min";
    }

    void Line(string text)
    {
        string line = DateTime.Now.ToString("ddd HH:mm:ss", CultureInfo.InvariantCulture) + "  " + text + Environment.NewLine;
        said.AppendText(line);
        try
        {
            if (serve && File.Exists(report) && new FileInfo(report).Length > 500000) { File.Copy(report, report + ".old", true); File.Delete(report); }
            File.AppendAllText(report, line, Encoding.UTF8);
        } catch (Exception) { }     // the window still shows it
    }
}

/* The clinic's Oryx sign-in, on this computer only: signin.dat, encrypted by Windows for this Windows user (DPAPI) */
static class SignIn
{
    static readonly byte[] mark = Encoding.ASCII.GetBytes("Profound Oryx sign-in");
    static string Data { get { return Path.Combine(Program.Folder, "signin.dat"); } }
    static string Mark { get { return Path.Combine(Program.Folder, "signin_tried.txt"); } }
    static string Times { get { return Path.Combine(Program.Folder, "signin_times.txt"); } }

    /* "<username>&<password>", each escaped as the page sent it */
    public static bool Save(string escaped)
    {
        try
        {
            if (escaped.Split('&').Length != 2) return false;
            File.WriteAllBytes(Data, ProtectedData.Protect(Encoding.UTF8.GetBytes(escaped), mark, DataProtectionScope.CurrentUser));
            return true;
        }
        catch (Exception) { return false; }
    }

    public static bool Load(out string who, out string word)
    {
        who = word = "";
        try
        {
            string[] two = Encoding.UTF8.GetString(ProtectedData.Unprotect(File.ReadAllBytes(Data), mark, DataProtectionScope.CurrentUser)).Split('&');
            who = Uri.UnescapeDataString(two[0]); word = Uri.UnescapeDataString(two[1]);
            return who != "" && word != "";
        }
        catch (Exception) { return false; }     // none yet, or another Windows user's
    }

    /* the clinic's Oryx address: it can be changed on the dashboard, and each address gets its own one try */
    public static string Office = "";

    /* sent once and not accepted (yet). Only a sign-in that worked takes it away */
    public static bool Tried
    {
        get
        {
            try { string t = File.ReadAllText(Mark).Trim(); return t == "1" || t == Office; }      // "1": from before 0.4.1
            catch (Exception) { return File.Exists(Mark); }
        }
        set { if (value) File.WriteAllText(Mark, Office); else try { File.Delete(Mark); } catch (Exception) { } }
    }

    /* Oryx signs us out again and again: 3 times in an hour is enough, a person has to look */
    public static bool TooOften
    {
        get
        {
            int n = 0;
            try
            {
                foreach (string l in File.ReadAllLines(Times))
                    if ((DateTime.UtcNow - new DateTime(long.Parse(l, CultureInfo.InvariantCulture), DateTimeKind.Utc)).TotalMinutes < 60) n++;
            }
            catch (Exception) { }
            return n >= 3;
        }
    }

    public static void Count()
    {
        try
        {
            if (File.Exists(Times) && new FileInfo(Times).Length > 5000) File.Delete(Times);
            File.AppendAllText(Times, DateTime.UtcNow.Ticks.ToString(CultureInfo.InvariantCulture) + "\n");
        }
        catch (Exception) { }
    }
}

/* The top of the sign-in box, in the look of our notification cards (agent/screen/ProfoundNotice.cs) */
static class Head
{
    public static readonly Color Back = Color.FromArgb(22, 34, 43), Edge = Color.FromArgb(52, 70, 82);
    static readonly Color Text1 = Color.FromArgb(240, 246, 250), Text2 = Color.FromArgb(166, 187, 200);
    static readonly Image logo = Logo();

    static Image Logo()
    {
        try { return Image.FromStream(Assembly.GetExecutingAssembly().GetManifestResourceStream("logo.png")); }
        catch (Exception) { return null; }
    }

    public static void Draw(Graphics g, string text, float k)
    {
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.TextRenderingHint = TextRenderingHint.ClearTypeGridFit;
        g.InterpolationMode = InterpolationMode.HighQualityBicubic;
        using (Font small = new Font("Segoe UI", 12f * k, GraphicsUnit.Pixel))
        using (Font title = new Font("Segoe UI Semibold", 15.3f * k, GraphicsUnit.Pixel))
        using (Font line = new Font("Segoe UI", 13.3f * k, GraphicsUnit.Pixel))
        using (Brush b1 = new SolidBrush(Text1)) using (Brush b2 = new SolidBrush(Text2))
        {
            float x = 16 * k;
            if (logo != null) g.DrawImage(logo, x, 10 * k, 18 * k, 18 * k);
            g.DrawString("Profound", small, b2, x + 24 * k, 10.5f * k);
            g.DrawString(text, title, b1, x - 2 * k, 33 * k);
            g.DrawString("This computer remembers it for next time.", line, b2, x - 2 * k, 57 * k);
        }
    }
}

/* The Windows service's end (see "host" at the top). A service has no screen, so the window is started on the screen of whoever
   is signed in to Windows. Every line is passed on as it is: nothing is read, kept or written down here. */
class Host
{
    readonly string office;
    readonly bool here;
    readonly object mouth = new object(), hand = new object();
    readonly Stream answers = Console.OpenStandardOutput();
    readonly HashSet<string> left = new HashSet<string>();     // questions the window hasn't answered yet
    readonly ManualResetEvent over = new ManualResetEvent(false);
    Stream window;                                            // to the window, while there is one
    string state = "";

    public Host(string office, bool here) { this.office = office; this.here = here; }

    void Tell(string line)
    {
        byte[] b = new UTF8Encoding(false).GetBytes(line + "\n");
        try { lock (mouth) { answers.Write(b, 0, b.Length); answers.Flush(); } }
        catch (Exception) { over.Set(); }                      // the clinic program is gone
    }

    void State(string now) { if (state != now) { state = now; Tell("- state " + now); } }

    public int Run()
    {
        Thread t = new Thread(Listen);
        t.IsBackground = true;
        t.Start();
        State("starting");
        while (!over.WaitOne(0))
        {
            int code = Once();
            Drop();
            if (over.WaitOne(0)) break;
            State(code == NOBODY ? "nobody" : code == 3 ? "runtime" : "starting");
            over.WaitOne(code == NOBODY ? 3000 : code == 3 ? 60000 : 10000);
        }
        return 0;
    }

    /* the clinic program's lines; no more of them = it ended */
    void Listen()
    {
        StreamReader from = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false));
        while (true)
        {
            string line;
            try { line = from.ReadLine(); } catch (Exception) { line = null; }
            if (line == null || line == "stop") { over.Set(); return; }
            int i = line.IndexOf(' ');
            string id = i > 0 ? line.Substring(0, i) : "";
            if (id == "") continue;
            bool sent = false;
            lock (hand)
            {
                if (window != null)
                {
                    left.Add(id);
                    sent = Put(line);
                    if (!sent) left.Remove(id);
                }
            }
            if (!sent) Tell(id + " 0");
        }
    }

    bool Put(string line)
    {
        byte[] b = new UTF8Encoding(false).GetBytes(line + "\n");
        try { window.Write(b, 0, b.Length); window.Flush(); return true; }
        catch (Exception) { return false; }
    }

    /* the window ended: what it hasn't answered is answered now */
    void Drop()
    {
        string[] ids;
        lock (hand) { window = null; ids = new List<string>(left).ToArray(); left.Clear(); }
        foreach (string id in ids) Tell(id + " 0");
    }

    const int NOBODY = -1;

    /* one window, from its start to its end: its exit code, or NOBODY */
    int Once()
    {
        int session = 0;
        IntPtr token = IntPtr.Zero;
        if (!here)
        {
            session = Screens.Active(-1);
            if (session < 0 || !Screens.WTSQueryUserToken(session, out token)) return NOBODY;
        }
        byte[] r = new byte[16];
        using (RandomNumberGenerator g = RandomNumberGenerator.Create()) g.GetBytes(r);
        string name = "ProfoundOryx-" + BitConverter.ToString(r).Replace("-", "").ToLowerInvariant();
        Child p = null;
        try
        {
            using (NamedPipeServerStream pipe = new NamedPipeServerStream(name, PipeDirection.InOut, 1, PipeTransmissionMode.Byte, PipeOptions.Asynchronous, 65536, 65536, Allowed(token)))
            {
                string exe = Assembly.GetExecutingAssembly().Location;
                string cmd = "serve --office " + office + " --pipe " + name;
                if (here) p = new Child(Process.Start(new ProcessStartInfo(exe, cmd) { UseShellExecute = false, WorkingDirectory = Path.GetDirectoryName(exe) }));
                else p = Screens.Start(token, exe, cmd);
                if (p == null) return 1;
                IAsyncResult w = pipe.BeginWaitForConnection(null, null);
                DateTime until = DateTime.Now.AddSeconds(30);
                while (!w.AsyncWaitHandle.WaitOne(200))
                {
                    if (p.Ended(0)) return p.Code;        // 3: no WebView2. 4: a window is open there already
                    if (DateTime.Now > until || over.WaitOne(0)) { End(p, 0); return 1; }
                }
                pipe.EndWaitForConnection(w);
                int who;
                if (!Screens.GetNamedPipeClientProcessId(pipe.SafePipeHandle.DangerousGetHandle(), out who) || who != p.Id) { End(p, 0); return 1; }     // not our window
                lock (hand) window = pipe;
                Thread t = new Thread(delegate() { Hear(pipe); });
                t.IsBackground = true;
                t.Start();
                int since = 0;
                while (!t.Join(1000) && !over.WaitOne(0))
                {
                    // another person took over the screen (Switch user): the window goes with them, unless it's working where it is
                    since = !here && state != "in" && Screens.Active(session) != session && Screens.Active(session) >= 0 ? since + 1 : 0;
                    if (since >= 10) break;
                }
                lock (hand) Put("stop");
                End(p, 8000);
                return p.Code == 3 ? 3 : 0;
            }
        }
        catch (Exception) { if (p != null) End(p, 0); return 1; }
        finally { if (token != IntPtr.Zero) Screens.CloseHandle(token); if (p != null) p.Dispose(); }
    }

    /* the window's lines, passed on */
    void Hear(Stream pipe)
    {
        StreamReader from = new StreamReader(pipe, new UTF8Encoding(false));
        while (true)
        {
            string line;
            try { line = from.ReadLine(); } catch (Exception) { line = null; }
            if (line == null) return;
            if (line.StartsWith("- state ")) { State(line.Substring(8)); continue; }
            int i = line.IndexOf(' ');
            if (i < 1) continue;
            bool mine;
            lock (hand) mine = left.Remove(line.Substring(0, i));
            if (mine) Tell(line);
        }
    }

    static void End(Child p, int wait) { if (!p.Ended(wait)) { p.Kill(); p.Ended(3000); } }

    /* the pipe: Windows itself and the person whose screen it is, nobody else and nothing over the network */
    static PipeSecurity Allowed(IntPtr token)
    {
        PipeSecurity s = new PipeSecurity();
        s.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.NetworkSid, null), PipeAccessRights.FullControl, AccessControlType.Deny));
        s.AddAccessRule(new PipeAccessRule(WindowsIdentity.GetCurrent().User, PipeAccessRights.FullControl, AccessControlType.Allow));
        if (token != IntPtr.Zero)
            using (WindowsIdentity person = new WindowsIdentity(token))
                s.AddAccessRule(new PipeAccessRule(person.User, PipeAccessRights.ReadWrite, AccessControlType.Allow));
        return s;
    }

    public static int Away()
    {
        IntPtr token;
        int session = Screens.Active(-1);
        if (session < 0 || !Screens.WTSQueryUserToken(session, out token)) return 0;
        try
        {
            Child p = Screens.Start(token, Assembly.GetExecutingAssembly().Location, "forget --quiet");
            if (p == null) return 1;
            End(p, 20000);
            p.Dispose();
            return 0;
        }
        finally { Screens.CloseHandle(token); }
    }
}

/* A program that was started, by the handle Windows gave for it (its code can be read however fast it ended) */
class Child : IDisposable
{
    [DllImport("kernel32.dll")] static extern int WaitForSingleObject(IntPtr h, int ms);
    [DllImport("kernel32.dll")] static extern bool GetExitCodeProcess(IntPtr h, out int code);
    [DllImport("kernel32.dll")] static extern bool TerminateProcess(IntPtr h, int code);
    readonly IntPtr h;
    readonly Process of;                                       // keeps the handle open when it's its own
    public readonly int Id;
    public Child(IntPtr handle, int id) { h = handle; Id = id; }
    public Child(Process p) { of = p; h = p.Handle; Id = p.Id; }
    public bool Ended(int wait) { return WaitForSingleObject(h, wait) == 0; }
    public int Code { get { int c; return GetExitCodeProcess(h, out c) ? c : 1; } }
    public void Kill() { TerminateProcess(h, 1); }
    public void Dispose() { if (of != null) of.Dispose(); else Screens.CloseHandle(h); }
}

/* The screens of this computer, and starting something on one of them (as agent/screen/ProfoundNotice.cs does) */
static class Screens
{
    [StructLayout(LayoutKind.Sequential)] struct WTS_SESSION_INFO { public int SessionId; public IntPtr Name; public int State; }
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct STARTUPINFO
    {
        public int cb; public string lpReserved, lpDesktop, lpTitle;
        public int dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags;
        public short wShowWindow, cbReserved2; public IntPtr lpReserved2, hStdInput, hStdOutput, hStdError;
    }
    [StructLayout(LayoutKind.Sequential)] struct PROCESS_INFORMATION { public IntPtr hProcess, hThread; public int dwProcessId, dwThreadId; }

    [DllImport("wtsapi32.dll", SetLastError = true)] static extern bool WTSEnumerateSessions(IntPtr server, int reserved, int version, out IntPtr list, out int count);
    [DllImport("wtsapi32.dll")] static extern void WTSFreeMemory(IntPtr p);
    [DllImport("wtsapi32.dll", SetLastError = true)] public static extern bool WTSQueryUserToken(int session, out IntPtr token);
    [DllImport("kernel32.dll")] static extern int WTSGetActiveConsoleSessionId();
    [DllImport("userenv.dll", SetLastError = true)] static extern bool CreateEnvironmentBlock(out IntPtr env, IntPtr token, bool inherit);
    [DllImport("userenv.dll")] static extern bool DestroyEnvironmentBlock(IntPtr env);
    [DllImport("kernel32.dll")] public static extern bool CloseHandle(IntPtr h);
    [DllImport("kernel32.dll", SetLastError = true)] public static extern bool GetNamedPipeClientProcessId(IntPtr pipe, out int id);
    [DllImport("advapi32.dll", SetLastError = true, CharSet = CharSet.Unicode)]
    static extern bool CreateProcessAsUser(IntPtr token, string app, StringBuilder cmd, IntPtr pa, IntPtr ta, bool inherit, uint flags,
                                           IntPtr env, string dir, ref STARTUPINFO si, out PROCESS_INFORMATION pi);

    /* a screen somebody is using: `mine` if it still is one, else the computer's own, else a remote one. -1: none */
    public static int Active(int mine)
    {
        IntPtr list; int count, found = -1;
        if (!WTSEnumerateSessions(IntPtr.Zero, 0, 1, out list, out count)) return -1;
        try
        {
            int console = WTSGetActiveConsoleSessionId(), size = Marshal.SizeOf(typeof(WTS_SESSION_INFO));
            for (int i = 0; i < count; i++)
            {
                WTS_SESSION_INFO s = (WTS_SESSION_INFO)Marshal.PtrToStructure(new IntPtr(list.ToInt64() + i * size), typeof(WTS_SESSION_INFO));
                IntPtr token;
                if (s.State != 0 /* active */ || s.SessionId == 0 || !WTSQueryUserToken(s.SessionId, out token)) continue;     // the sign-in screen has no person
                CloseHandle(token);
                if (s.SessionId == mine) return mine;
                if (found < 0 || s.SessionId == console) found = s.SessionId;
            }
        }
        finally { WTSFreeMemory(list); }
        return found;
    }

    /* with that person's rights, never the service's own */
    public static Child Start(IntPtr token, string exe, string args)
    {
        IntPtr env = IntPtr.Zero;
        try
        {
            if (!CreateEnvironmentBlock(out env, token, false)) return null;      // without it the window wouldn't find the person's own folder
            STARTUPINFO si = new STARTUPINFO(); si.cb = Marshal.SizeOf(typeof(STARTUPINFO)); si.lpDesktop = @"winsta0\default";
            PROCESS_INFORMATION pi;
            if (!CreateProcessAsUser(token, exe, new StringBuilder("\"" + exe + "\" " + args), IntPtr.Zero, IntPtr.Zero, false,
                                     0x00000400 /* CREATE_UNICODE_ENVIRONMENT */, env, Path.GetDirectoryName(exe), ref si, out pi)) return null;
            CloseHandle(pi.hThread);
            return new Child(pi.hProcess, pi.dwProcessId);
        }
        finally { if (env != IntPtr.Zero) DestroyEnvironmentBlock(env); }
    }
}
