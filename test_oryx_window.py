"""The Oryx window (agent/oryx): what its page part reads from Oryx and says about it. A pretend Oryx answers as the
recorded one did (Dec 28). It can only read, and no name, phone or email ever leaves the page.
python test_oryx_window.py"""
import json
import os
import re
import sys
import threading
import time
from urllib.parse import quote, unquote
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
OX = os.path.join(HERE, "agent", "oryx")
failed = 0
unq = lambda t: tuple(unquote(x) for x in t[len("profound:typed:"):].split("&"))


def check(name, ok, more=""):
    global failed
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   {more}"))
    failed += 0 if ok else 1


js = open(os.path.join(OX, "oryx_page.js"), encoding="utf-8").read()
cs = open(os.path.join(OX, "ProfoundOryx.cs"), encoding="utf-8").read()
cmd = open(os.path.join(OX, "build.cmd"), encoding="utf-8").read()

print("--- the files")
code = re.sub(r"/\*.*?\*/", "", js, flags=re.S)
check("never Oryx's reporting API, whose sign-in got the clinic's account locked (Patrice's instructor, Dec 29)",
      "dso" not in code.lower() and "/api/dso" not in cs)
check("the day to watch comes from --day, and must be a day", '"--day"' in cs and "TryParseExact" in cs)
check("the program asks for one page part and nothing else in the page",
      set(re.findall(r'Ask\("([a-z]+)', cs)) == {"auth", "session", "day", "watch", "remember", "signin", "asks", "give"} and cs.count("ExecuteScriptAsync") == 1)
check("only messages from the clinic's own Oryx are believed", "FromOryx(e.Source)" in cs)
check("the window never saves a password by itself", "IsPasswordAutosaveEnabled = false" in cs
      and "IsGeneralAutofillEnabled = false" in cs)
check("nothing of Oryx's page is changed or listened to: no live messages (none came for real changes, Dec 29)",
      "EventSource" not in js and "PerformanceObserver" not in js)
check("the page part writes in one place only (jobs, see test_oryx_write.py), and only to these five addresses", re.findall(r"method:\s*\"(\w+)\"", js) == ["GET", "GET", "POST"]
      and not re.search(r"XMLHttpRequest|sendBeacon|\"(PUT|DELETE|PATCH)\"", js) and "WRITES.indexOf(path) < 0" in js
      and re.findall(r'"([^"]+)"', js[js.index("var WRITES"):js.index("];", js.index("var WRITES"))]) == ["/api/kois/appointment/add", "/api/kois/appointment/update", "/api/kois/appointment/update?removeCompleted=true", "/api/kois/patient/add", "/api/kois/appointment/addNote/"])
check("it doesn't hide what it is from Oryx", not re.search(r"webdriver|userAgent|UserAgent", js + cs))
check("Microsoft's files are only used with Microsoft's signature",
      cmd.index("Get-AuthenticodeSignature") < cmd.index('"%CSC%" /nologo') and "O=Microsoft Corporation" in cmd)
check("the same code keeps its file (Microsoft Defender)", cmd.index('unchanged.py" check') < cmd.index('"%CSC%" /nologo')
      < cmd.index('unchanged.py" mark'))
ignored = open(os.path.join(HERE, ".gitignore"), encoding="utf-8").read()
check("the built program and Microsoft's files aren't committed", "agent/oryx/*.exe" in ignored and "agent/oryx/*.dll" in ignored)
check("the page part is packed inside the program", "/resource:" in cmd and "oryx_page.js" in cmd)

print("--- hidden, with a small box to sign in (Patrice, Dec 29)")
body = lambda head: cs[cs.index(head):cs.index("\n    }\n", cs.index(head))]
check("not in the taskbar, not in Alt+Tab, never takes the keyboard", "ShowInTaskbar = false" in cs and "0x00000080" in cs
      and "ShowWithoutActivation { get { return hidden" in cs)
check("the box has no close button and can't be closed by a person", "FormBorderStyle.None" in cs
      and "e.Cancel = true" in body("void Closing_(") and "!= CloseReason.WindowsShutDown" in body("void Closing_("))
check("but Windows can shut down, and 'stop' ends it", "!stopping" in body("void Closing_(") and "stopping" in body("void Closing_("))
check("the same title as our notification cards, so those come above the box", 'Text = hidden ? "Profound notice"' in cs)
check("nothing of Oryx's page shows or sounds while it's hidden", "AreDefaultScriptDialogsEnabled = false" in cs and "IsMuted = true" in cs
      and "page.NewWindowRequested" in cs and "page.DownloadStarting" in cs and "CoreWebView2PermissionState.Deny" in cs)
check("the open box comes back by itself when something covered it (Show desktop, a full screen), but never over our own cards",
      "if (boxOpen && !docked && !parked) Front();" in cs and "SetWindowPos(Handle, TOPMOST" in cs and "NOACTIVATE" in cs and 'top.ToString() == Text' in cs)
su = open(os.path.join(HERE, "agent", "setup_window.py"), encoding="utf-8").read()
check("the setup and the window agree on the names of the place inside the setup", all(f'"ProfoundBox{n}"' in cs and "ProfoundBox" in su for n in "XYWH") and '"Profound setup"' in cs and 'title("Profound setup")' in su)
check("the box opens only after Oryx said 'signed out' twice", "outs >= 2" in cs)
check("a page that didn't load (no internet) is loaded again", "!e.IsSuccess" in cs)

print("--- serve: answering the clinic program")
check("three questions, only with a number, a day or nothing, and a job as percent-text", r'@"^(\d{1,12}) (?:(day) (\d{4}-\d\d-\d\d)|(patient) (\d{1,12})|(chairs)|(do) ([A-Za-z0-9%._~-]{1,4000}))$"' in cs)
check("signed out or not ready: answered at once, never as an empty day", '" 401"' in body("void Asked(") and '" 0"' in body("void Asked(") and " 503" not in body("void Asked("))
check("an answer nobody waits for (or twice) isn't passed on", "waiting.Remove(" in body("void Answered("))
check("no answer in time: said", '" 504"' in cs)
check("nothing on the Desktop at a clinic", 'serve ? Path.Combine(Program.Folder, "oryx.log")' in cs)
check("the clinic program ends: the window ends too", "if (line == null) { stopping = true; Close(); }" in cs)

print("--- host: the Windows service's end (run for real under Wine on Dec 30: both ends, 28 questions at once, a killed window)")
host = cs[cs.index("class Host"):]
check("the pipe's name can't be guessed", "RandomNumberGenerator" in host and "ProfoundOryx-[0-9a-f]{32}" in cs)
check("only Windows and the person whose screen it is may open it, nothing over the network", "NetworkSid" in host and "AccessControlType.Deny" in host and "person.User, PipeAccessRights.ReadWrite" in host
      and "WorldSid" not in host and "AuthenticatedUserSid" not in host)
check("and only the window it started itself is listened to", "who != p.Id" in host)
check("the window runs with that person's rights", "CreateProcessAsUser(token" in host and "WTSQueryUserToken" in host)
check("a window that ended: its open questions are answered at once", 'foreach (string id in ids) Tell(id + " 0")' in host)
check("the host writes nothing down", "AppendAllText" not in host and "WriteAll" not in host and "report" not in host)
check("the clinic program ends: the host ends", 'if (line == null || line == "stop") { over.Set(); return; }' in host)

check("one try per address: an address typed wrong and corrected doesn't use it up", "SignIn.Office = office;" in cs and "t == Office" in cs[cs.index("public static bool Tried"):cs.index("public static bool TooOften")])

print("--- the saved sign-in (Patrice, Dec 29: \"store the username and password and use them when signed out\")")
check("kept encrypted by Windows, for this Windows user only", "ProtectedData.Protect" in cs and "DataProtectionScope.CurrentUser" in cs
      and "DataProtectionScope.LocalMachine" not in cs)
check("only kept after Oryx accepted it", "Keep()" in body("void Auth(") and cs.count("SignIn.Save(") == 1)
check("never in the report", not re.search(r"Line\([^;]*(typed|user|pass)", cs))
check("one try: noted on disk before it's sent, so a restart doesn't try again", body("void TrySavedSignIn(").index("SignIn.Tried = true")
      < body("void TrySavedSignIn(").index("signin("))
check("our own fields: sent once for each press, and only Oryx saying 'signed in' puts the box away", "if (!gone) { gone = true;" in body("void Sent(") and cs.count("Box(false)") == 1
      and "if (is_in)" in body("void Auth(")[:body("void Auth(").index("Box(false)")])
check("the password isn't kept in the field: not after a wrong try, not when it worked", 'word.Text = ""' in body("void Sent(") and 'word.Text = ""' in body("void Clean("))
check("in the setup it goes above that window the way Windows allows a program in the background, else to the small box", "SetWindowPos(Handle, TOPMOST, 0, 0, 0, 0, 1 | 2 | 0x10)" in body("void Dock_(")
      and "noDock = true" in body("void Dock_(") and "noDock = false" in body("void Box("))
check("a field starts below its name, whatever the letters measure on that computer", "userBox.SetBounds(x, u.Bottom +" in cs and "wordBox.SetBounds(x, p.Bottom +" in cs)
rgb = lambda t: "#%02x%02x%02x" % tuple(int(n) for n in re.search(t + r" = Color.FromArgb\((\d+), (\d+), (\d+)\)", cs).groups())
check("the setup and the sign-in in it have the same colours (Patrice, Dec 30)", all(f'"{c}"' in su for c in (rgb("Back"), rgb("Ink"), rgb("Muted"), rgb("Ice"), rgb("Red"), "#0d161d")), [rgb(x) for x in ("Back", "Ink", "Muted", "Ice", "Red")])
check("no button for Oryx's own page (Patrice, Dec 30); it comes by itself when Oryx wants something else", "Use Oryx's own page" not in cs and "LinkLabel" not in cs
      and "OwnPage();" in body("void Sent(") and "OwnPage();" in body("void Sending("))
check("the eye hides the password again when it's done", "show.Open = false" in body("void Clean(") and "UseSystemPasswordChar = true" in cs)
check("a wrong try is said in words, and the second one warns of a locked account", "didn't accept this username or password" in cs and "too many wrong tries can lock the account" in cs)
check("sent only to the clinic's own Oryx", "FromOryx(web.CoreWebView2.Source)" in body("async void Ask("))
check("'forget' takes the saved sign-in away too", 'Path.Combine(Program.Folder, "signin.dat")' in cs)

# ---- the pretend Oryx
NAMES = ["Marguerite", "Oleander", "+14165550142", "marguerite@example.com"]
S = {"in": False, "broken": False, "asked": [], "odd": False}


def appt(n, status, chair, procs=1, patient=True, hour=9):
    info = {"operatoryId": chair, "date": {"year": 2026, "month": 12, "day": 29},
            "startTime": {"hour": hour, "minute": 0}, "endTime": {"hour": hour + 1, "minute": 0}}
    if patient:
        info["patientId"] = 1000 + n
    return {"appointment": {"id": n, "version": 0, "apptInfo": info, "status": {"i": 1, "name": status}, "deleted": False},
            "patient": {"patientInfo": {"firstName": NAMES[0], "lastName": NAMES[1], "mobilePhone": NAMES[2], "email": NAMES[3]}},
            "procedures": [{}] * procs}


DAY = [appt(1, "Confirmed", 4), appt(2, "Confirmed", 5), appt(3, "Unconfirmed", 5, procs=0), appt(4, "Cancelled", 4),
       appt(5, "Unconfirmed", 6, patient=False)]


FAR, ALL = [], []
SECRETS = ["Metformin", "Diabetes", "penicillin", "note about her", "82kg", "Friend Oleander", "SPOUSE", "Dr. Somebody", "11 Private St"]
# as Oryx's day list really is (the recording of Dec 28): it also carries medical history, which must never leave the page
FULL = {"appointment": {"id": 70, "version": 3, "apptInfo": {"operatoryId": 5, "patientId": 1070, "date": {"year": 2026, "month": 12, "day": 31},
            "startTime": {"hour": 9, "minute": 30, "second": 0, "millis": 0}, "endTime": {"hour": 10, "minute": 0, "second": 0, "millis": 0},
            "realm": "x", "cancellationReason": "note about her"}, "status": {"i": 3, "name": "Confirmed"}, "deleted": False,
            "background": False, "pending": False, "shortList": False, "newPatient": True, "onlineAppt": {"online": True}, "tags": {"tag1": "note about her"}},
        "patient": {"id": 1070, "inactive": False, "created": "2026-12-20T10:00:00", "userId": 1,
            "patientInfo": {"firstName": NAMES[0], "lastName": NAMES[1], "middleName": "SPOUSE", "mobilePhone": NAMES[2], "homePhone": "", "email": NAMES[3],
                "dob": {"year": 1990, "month": 1, "day": 15}, "referral": [{"name": "Google search"}, {"name": "Friend or family", "text": "Friend Oleander"}]},
            "spouseInfo": {"spouseFirst": "SPOUSE"}, "workInfo": {"employer": "11 Private St"}},
        "patientMedicalHistory": {"medicationList": {"drugs": [{"name": "Metformin", "purpose": "Diabetes"}]}, "weight": "82kg", "physicianName": "Dr. Somebody"},
        "alerts": ["penicillin"], "hasAllergies": True, "notes": [{"text": "note about her"}], "patientFlags": [{"name": "Diabetes"}],
        "apptProviders": [{"appointmentId": 70, "providerId": 13, "mins": 30, "order": 1}, {"appointmentId": 70, "providerId": 9, "order": 2}],
        "procedures": [{"p": {"id": 501, "category": "Exam", "status": {"visit": 1, "status": {"i": 3, "name": "Scheduled"}, "state": {"name": "Accepted"}},
                              "recommended": {"patientPortion": 10.0}}, "adaCode": {"code": "01103", "info": {"name": "x"}}, "totalCharge": 191.0}]}
NOBODY = {"appointment": {"id": 71, "version": 0, "apptInfo": {"operatoryId": 6, "date": {"year": 2026, "month": 12, "day": 31},
            "startTime": {"hour": 11, "minute": 0}, "endTime": {"hour": 11, "minute": 30}}, "status": {"name": "Unconfirmed"}}, "procedures": []}


FORM = """<html><body><form onsubmit="window.sent = [seen.u, seen.p]; return false;"><input type="hidden" name="t" value="x">
<input name="search" style="display:none"><input id="u" type="text"><input id="p" type="password">
<button type="button" id="eye" onclick="var p = document.getElementById('p'); p.type = p.type === 'password' ? 'text' : 'password'">o</button>%s</form><script>var seen = {};
document.getElementById('u').addEventListener('input', function (e) { seen.u = e.target.value; });
document.getElementById('p').addEventListener('input', function (e) { seen.p = e.target.value; });</script></body></html>"""
LOGIN = {"/login": FORM % '<button type="button">Forgot password?</button><button type="submit">Log in</button>',
         "/login-pin": '<html><body><form onsubmit="return false"><input type="password" id="p"><button type="submit">Unlock</button></form></body></html>',
         "/login-none": "<html><body>Schedule</body></html>"}


class Oryx(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a): pass

    def out(self, code, body, kind="application/json"):
        body = body.encode()
        self.send_response(code); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)

    def do_POST(self):
        S["asked"].append(("POST", self.path)); self.out(200, "{}")
    do_PUT = do_DELETE = do_POST

    def do_GET(self):
        p = self.path
        if p.startswith("/api"):
            S["asked"].append(("GET", p, self.headers.get("X-Client-UUID")))
        if p == "/kois/index.html":
            return self.out(200, "<html><body>Oryx<script>window.pageOpens = function () { window.es = new EventSource("
                                 "'/api/sse/11111111-2222-3333-4444-555555555555'); };</script></body></html>", "text/html")
        if p.startswith("/login"):
            return self.out(200, LOGIN[p.split("?")[0]], "text/html")
        if S["broken"]:
            return self.out(502, "<html>bad gateway</html>", "text/html")
        if p == "/api/auth/isAuthenticated":
            return self.out(200 if S["in"] else 401, json.dumps({"success": S["in"], "user": {"name": NAMES[0]}}))
        if not S["in"]:
            return self.out(401, "{}")
        if p == "/api/admin/session/expiration":
            return self.out(200, '{"seconds": 18000}')
        if p == "/api/kois/operatory/all":
            return self.out(200, json.dumps([{"operatory": {"id": n, "name": f"Chair {n}", "order": n, "deleted": False, "realm": "x"}, "blockSchedule": []} for n in (4, 5, 6, 7)]))
        if p == "/api/kois/appointment/all/2026-12-29":
            return self.out(200, json.dumps({"obj": NAMES[0]} if S["odd"] else DAY))
        if p == "/api/kois/appointment/all/2026-12-31":
            return self.out(200, json.dumps([FULL, NOBODY]))
        if p == "/api/kois/appointment/patientId/1070":
            return self.out(200, json.dumps([FULL]))
        if p == "/api/kois/appointment/all/2027-11-25":
            return self.out(200, json.dumps({"x": 1} if S["odd"] else FAR))
        if p.startswith("/api/kois/appointment/all/"):
            return self.out(200, "[]")
        self.out(404, "{}")


try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None
    print("(no browser here: the browser part is skipped)")


def browser_part(pg, url):
    got = lambda: pg.evaluate("window.__got")
    clear = lambda: pg.evaluate("window.__got = []")

    def wait(what, seconds=5):
        end = time.time() + seconds
        while time.time() < end:
            hit = [g for g in got() if what in g]
            if hit:
                return hit[0]
            pg.wait_for_timeout(40)
        return ""

    print("--- signed out, signed in")
    pg.goto(url + "/kois/index.html")
    pg.evaluate("profound.auth()")
    check("nobody signed in: 'out'", wait("auth:") == "profound:auth:out", got())
    clear(); S["broken"] = True; pg.evaluate("profound.auth()")
    check("Oryx doesn't answer properly: 'unknown', never 'out'", wait("auth:") == "profound:auth:unknown", got())
    clear(); S["broken"] = False; S["in"] = True; pg.evaluate("profound.auth()")
    check("signed in: 'in'", wait("auth:") == "profound:auth:in", got())
    clear(); pg.evaluate("profound.session()")
    check("how long Oryx keeps the sign-in", "5 hours" in wait("line:"), got())

    print("--- one day")
    clear(); pg.evaluate("profound.day('2026-12-29')")
    line = wait("line:")
    check("counts: 5 appointments, 1 cancelled apart", "5 appointments" in line and "Cancelled 1" in line, line)
    check("by status", "Confirmed 2" in line and "Unconfirmed 2" in line, line)
    check("chairs, without a procedure, without a patient", "in 3 of 4 chairs" in line
          and "1 without a procedure" in line and "1 without a patient" in line, line)
    check("nothing the sync needs is missing", "all with a time and a chair" in line, line)
    DAY.append(appt(6, "Marguerite Oleander", None)); clear(); pg.evaluate("profound.day('2026-12-29')")
    line = wait("line:")
    check("a missing chair is said", "1 WITHOUT a time or a chair" in line, line)
    check("a status it doesn't know is never repeated", "other 1" in line and "Marguerite" not in line, line)
    DAY.pop(); DAY.extend([appt(7, "CheckedoutCompleted", 4), appt(8, "CheckedoutNotCompleted", 4)])
    clear(); pg.evaluate("profound.day('2026-12-29')"); line = wait("line:")
    check("checked out, by Oryx's own two names", "CheckedoutCompleted 1" in line and "CheckedoutNotCompleted 1" in line and "other" not in line, line)
    del DAY[-2:]; clear(); pg.evaluate("profound.day('2026-12-30')")
    check("an empty day", "0 appointments" in wait("line:"), got())
    clear(); S["odd"] = True; pg.evaluate("profound.day('2026-12-29')")
    check("an answer it doesn't understand is said, not counted as an empty day", "didn't understand" in wait("line:"), got())
    S["odd"] = False; clear(); S["in"] = False; pg.evaluate("profound.day('2026-12-29')")
    check("signed out meanwhile: said", "401" in wait("line:"), got()); S["in"] = True

    print("--- watching a day, by looking at it again and again")
    def look():
        clear(); pg.evaluate("profound.watch('2027-11-25')"); pg.wait_for_timeout(250)
        return " | ".join(got())
    check("the first look says what is there", "2027-11-25: watching it, 0 appointments" in look(), got())
    check("nothing changed: nothing is said", look() == "", got())
    FAR.append(appt(70, "Unconfirmed", 5, hour=10))
    check("a new appointment, far away", "Changed on 2027-11-25: new, 10:00, Unconfirmed" in look(), got())
    FAR[0] = appt(70, "Unconfirmed", 5, hour=11)
    check("moved", "Changed on 2027-11-25: 10:00 -> 11:00" in look(), got())
    FAR[0] = appt(70, "Confirmed", 6, hour=11)
    check("another chair and status", "11:00, another chair, Unconfirmed -> Confirmed" in look(), got())
    S["broken"] = True; line = look()
    check("no answer isn't 'everything is gone'", "gone" not in line and "502" in line, line)
    check("... said once, not at every look", look() == "", got()); S["broken"] = False
    S["odd"] = True; check("nor is an odd answer", "gone" not in look(), got()); S["odd"] = False
    check("and nothing changed meanwhile", "Changed" not in look(), got())
    FAR[0] = appt(70, "Cancelled", 6, hour=11)
    check("cancelled", "Confirmed -> Cancelled" in look(), got())
    pg.goto(url + "/kois/index.html")
    check("the first look also says the statuses", "watching it, 1 appointments (Cancelled 1)" in look(), got())
    FAR.clear()
    check("gone (moved to another day)", "11:00, gone from this day" in look(), got())
    clear(); before = len(S["asked"]); pg.evaluate("profound.watch('2027-11-25/x')"); pg.wait_for_timeout(150)
    check("only a day can be watched", len(S["asked"]) == before)

    print("--- giving a day to the clinic program: only what the sync needs")
    def give(what, arg=""):
        clear(); pg.evaluate(f"profound.give('7', '{what}', '{arg}')")
        text = wait("answer:")
        head, _, body = text[len("profound:answer:"):].partition(" ")[2].partition(" ")
        return text.split(" ")[0], head, (json.loads(body) if body else None), text
    head, code, rows, text = give("day", "2026-12-31")
    check("answered under its number", head == "profound:answer:7" and code == "200" and len(rows) == 2, text)
    check("exactly these fields", rows[0] == {"id": 70, "v": 3, "date": [2026, 12, 31], "start": [9, 30], "end": [10, 0], "chair": 5, "patient": 1070,
          "status": "Confirmed", "new": True, "online": True, "background": False, "providers": [13, 9],
          "procs": [{"id": 501, "code": "01103", "category": "Exam", "status": "Scheduled", "fee": 191}],
          "who": {"id": 1070, "first": NAMES[0], "last": NAMES[1], "mobile": NAMES[2], "home": "", "email": NAMES[3], "dob": [1990, 1, 15],
                  "created": "2026-12-20T10:00:00", "source": ["Google search", "Friend or family"], "inactive": False}}, rows[0])
    check("no medical history, note, tag, reason, flag, spouse or work", not any(x.lower() in text.lower() for x in SECRETS), text)
    check("an appointment without a patient", rows[1]["patient"] is None and rows[1]["who"] is None and rows[1]["procs"] == [], rows[1])
    head, code, got_chairs, text = give("chairs")
    check("the chairs", code == "200" and [c["id"] for c in got_chairs] == [4, 5, 6, 7] and got_chairs[0]["name"] == "Chair 4", text)
    head, code, rows, text = give("patient", "1070")
    check("one patient's appointments, cut down the same way", code == "200" and rows[0]["id"] == 70 and not any(x.lower() in text.lower() for x in SECRETS), text)
    S["in"] = False; check("signed out: 401, no rows", give("day", "2026-12-31")[1:3] == ("401", None), got()); S["in"] = True
    S["broken"] = True; check("Oryx down: its number", give("day", "2026-12-31")[1:3] == ("502", None), got()); S["broken"] = False
    S["odd"] = True; check("an answer that isn't a list is never an empty day", give("day", "2026-12-29")[1:3] == ("599", None), got()); S["odd"] = False
    for what, arg in (("day", "2026-12-31/../x"), ("patient", "1070/x"), ("patient", ""), ("note", "1"), ("chairs", "x")):
        before = len(S["asked"]); code = give(what, arg)[1]
        check(f"only what it knows: {what} {arg!r} asks nothing", code == "400" and len(S["asked"]) == before, (code, S["asked"][before:]))
    long = json.loads(json.dumps(FULL)); long["patient"]["patientInfo"]["firstName"] = "x" * 500; long["appointment"]["status"]["name"] = "note about her <b>"
    FAR[:] = [long]; rows = give("day", "2027-11-25")[2]; FAR.clear()
    check("texts are kept short, and a status is one of Oryx's own words", len(rows[0]["who"]["first"]) == 100 and rows[0]["status"] == "other", rows[0]["status"])

    print("--- signing in with the saved sign-in")
    U, W = "front.desk@clinic.ca", "p'a\\\"s %&é</script>1"
    arg = lambda t: "'" + quote(t, safe="") + "'"
    pg.goto(url + "/login"); pg.evaluate("profound.remember()"); pg.evaluate(f"profound.signin({arg(U)}, {arg(W)})")
    check("typed into Oryx's own form, as a person would, and sent once", wait("signin:") == "profound:signin:sent"
          and pg.evaluate("window.sent") == [U, W], pg.evaluate("window.sent"))
    check("the program isn't told what it told itself", not [g for g in got() if "typed" in g], got())
    pg.goto(url + "/login-pin"); pg.evaluate(f"profound.signin({arg(U)}, {arg(W)})")
    check("a page that asks something else (a PIN): nothing typed", wait("signin:") == "profound:signin:noform"
          and pg.evaluate("document.getElementById('p').value") == "", got())
    pg.goto(url + "/login-none"); pg.evaluate(f"profound.signin({arg(U)}, {arg(W)})")
    check("no sign-in form: said", wait("signin:") == "profound:signin:noform", got())
    pg.evaluate("profound.asks()"); check("something else is asked: said, so Oryx's own page is shown", wait("signin:other") == "profound:signin:other", got())
    pg.goto(url + "/login"); pg.evaluate("profound.asks()"); check("still the sign-in form: it wasn't accepted", wait("signin:form") == "profound:signin:form", got())
    pg.evaluate("window.clicks = 0; document.addEventListener('click', function () { window.clicks++; }, true)")
    pg.evaluate(f"profound.signin({arg(U)}, {arg(W)}); profound.signin({arg(U)}, {arg(W)})"); pg.wait_for_timeout(300)
    check("asked twice within a moment: sent to Oryx once (a wrong one must not count double)", pg.evaluate("window.clicks") == 1, pg.evaluate("window.clicks"))
    pg.goto(url + "/login"); pg.evaluate(f"profound.remember(); profound.signin({arg(U)}, {arg('wrong')})"); pg.wait_for_timeout(300)
    pg.fill("#u", U); pg.fill("#p", W); pg.wait_for_timeout(600)
    check("a person goes on in Oryx's own page: that is what is told", [unq(g) for g in got() if "typed" in g][-1:] == [unq("profound:typed:" + quote(U, safe="") + "&" + quote(W, safe=""))], got())
    print("--- remembering what a person types in the box")
    pg.goto(url + "/login"); pg.fill("#u", U); pg.fill("#p", W); pg.click("text=Log in"); pg.wait_for_timeout(100)
    check("not unless the program asks for it", not [g for g in got() if "typed" in g], got())
    want = "profound:typed:" + quote(U, safe="") + "&" + quote(W, safe="")
    last = lambda: [unq(g) for g in got() if "typed" in g][-1:]
    for how in ("click", "enter", "script"):                       # "script": the page signs in in a way we don't see
        pg.goto(url + "/login"); pg.evaluate("profound.remember()"); pg.fill("#u", U); pg.fill("#p", "wrong"); pg.wait_for_timeout(400)
        pg.fill("#p", W)
        pg.click("text=Log in") if how == "click" else pg.press("#p", "Enter") if how == "enter" else pg.wait_for_timeout(400)
        check(f"what was typed last is what the program has ({how})", last() == [unq(want)], got())
    pg.goto(url + "/login"); pg.evaluate("profound.remember()"); pg.wait_for_timeout(400); pg.click("#eye"); pg.fill("#u", U); pg.fill("#p", W)
    pg.press("#p", "Enter"); pg.wait_for_timeout(300)
    check("also with Oryx's eye button: the password shown while it's typed", last() == [unq(want)], got())
    pg.click("#eye"); pg.wait_for_timeout(300)
    n = len(got()); pg.wait_for_timeout(700)
    check("the same isn't told again and again", len(got()) == n, got())
    pg.goto(url + "/login"); pg.evaluate("profound.remember()"); pg.fill("#u", U); pg.wait_for_timeout(400)
    check("a username alone isn't a sign-in", last() == [], got())
    pg.goto(url + "/login-pin"); pg.evaluate("profound.remember()"); pg.fill("#p", "1234"); pg.click("text=Unlock"); pg.wait_for_timeout(100)
    check("a PIN is never remembered", not [g for g in got() if "typed" in g], got())
    pg.goto(url + "/kois/index.html")

    print("--- only reading, only Oryx")
    check("nothing but GET reached Oryx", {a[0] for a in S["asked"]} == {"GET"}, S["asked"])
    ok = r"/api/(auth/isAuthenticated|admin/session/expiration|kois/operatory/all|kois/appointment/(all/\d{4}-\d\d-\d\d|patientId/\d+))$"
    check("only the addresses it needs", all(re.match(ok, a[1]) for a in S["asked"]), S["asked"])
    clear(); before = len(S["asked"]); pg.evaluate("profound.day('2026-12-29/../../../admin/user')")
    pg.wait_for_timeout(200)
    check("a day that isn't a day asks nothing", len(S["asked"]) == before, S["asked"][before:])
    every = " ".join(t for t in ALL if not t.startswith("profound:answer:"))      # a day given to the program does hold names: checked above
    check("no name, phone or email in anything else it says (the report)", every and not any(n in every for n in NAMES))
    pg.goto(url.replace("127.0.0.1", "localhost") + "/kois/index.html")
    check("another website than the clinic's Oryx: it isn't there at all", pg.evaluate("typeof window.profound") == "undefined")


if sync_playwright:
    srv = ThreadingHTTPServer(("0.0.0.0", 0), Oryx); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with sync_playwright() as p:
        try:
            br = p.chromium.launch()
        except Exception as e:
            br = None
            print(f"(no browser here, skipped: {str(e)[:90]})".replace("\n", " "))
        if br:
            pg = br.new_page()
            pg.add_init_script("window.__got = []; window.chrome = window.chrome || {}; window.chrome.webview = "
                               "{postMessage: function (t) { window.__got.push(t); window.keepAll(t); }};\n"
                               + js.replace("%OFFICE%", "127.0.0.1"))
            pg.expose_function("keepAll", lambda t: ALL.append(t))
            errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
            try:
                browser_part(pg, f"http://127.0.0.1:{srv.server_port}")
            finally:
                br.close()
            check("no script errors", not errors, errors)

print("ALL ORYX WINDOW TESTS PASSED" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
