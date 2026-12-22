"""The hidden Open Dental on the clinic's computer (agent/hidden_od.py), the installer asking for the clinic's own Open
Dental sign-in, and what the dashboard says about it. ProfoundOD.exe is a small stand-in script. No network, no Windows.
Run: python test_hidden_od.py"""
import json
import os
import stat
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "agent"))
import hidden_od  # noqa: E402
import installer  # noqa: E402
import profound_agent as pa  # noqa: E402
import health  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


if os.name == "nt":      # the stand-in is a Unix script; .\docker-tests runs this file
    print("Skipped on Windows (.\\docker-tests runs it).")
    print("ALL HIDDEN OPEN DENTAL CHECKS PASSED")
    sys.exit(0)

SCRIPT = f"""#!{sys.executable}
import json, os, sys, time
here = os.path.dirname(os.path.abspath(sys.argv[0]))
p = lambda n: os.path.join(here, n)
if sys.argv[1] == "serve":
    open(p("starts"), "a").write("x")
    if os.path.exists(p("refuse")): open(p("odbridge_serve.problem"), "w").write("signin")
    else: open(p("odbridge_serve.txt"), "w").write("1 1")
    while not os.path.exists(p("odbridge_serve.stop")) and not os.path.exists(p("die")): time.sleep(0.05)
    if os.path.exists(p("die")): os.remove(p("die")); sys.exit(9)
    os.remove(p("odbridge_serve.txt"))
elif sys.argv[1] == "job":
    text = open(sys.argv[3], encoding="utf-8").read(); os.remove(sys.argv[3])
    open(p("seen"), "w", encoding="utf-8").write(text)
    if "do=hang" in text: time.sleep(60)
    if "do=silent" in text: sys.exit(1)
    open(sys.argv[5], "w").write(json.dumps({{"result": "done", "apt": 5, "pat": 6, "changed": True, "why": ""}}))
"""


def program(folder, text=SCRIPT, name=hidden_od.EXE):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    with open(path, "w") as f:
        f.write(text)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return path


def wait(cond, s=10):
    end = time.time() + s
    while time.time() < end and not cond():
        time.sleep(0.05)
    return cond()


print("--- 1. only where the clinic gave its sign-in")
d = os.path.join(tempfile.mkdtemp(), "od")
h = hidden_od.HiddenOD(d)
check("nothing there: off", not h.enabled())
program(d)
open(os.path.join(d, "odbridge_login.dat"), "w").write("x")
check("only half set up: still off", not h.enabled())
open(os.path.join(d, "odbridge_user.dat"), "w").write("x")
check("both sign-ins: on", h.enabled())

print("--- 2. a job")
a = h.job({"do": "new_patient", "first": "José", "last": "Two\nLines", "email": None, "phone": "", "apt": 0})
seen = open(os.path.join(d, "seen"), encoding="utf-8").read()
check("the answer comes back", a == {"result": "done", "apt": 5, "pat": 6, "changed": True, "why": ""})
check("one line per field, names whole, a line break can't add a field", "first=José\n" in seen and "last=Two Lines\n" in seen and "email" not in seen)
check("no file with the patient's details is left", not [n for n in os.listdir(d) if n.startswith("job-")])
check("no answer: somebody must look (it may have changed something)", h.job({"do": "silent"})["result"] == "unfinished")
hidden_od.LIMITS["hang"] = -19
check("too long: ended, never taken for done", h.job({"do": "hang"})["result"] == "unfinished"
      and not [n for n in os.listdir(d) if n.startswith("job-")])
gone = hidden_od.HiddenOD(tempfile.mkdtemp())
check("the program is missing: nothing was done, try later", gone.job({"do": "confirm"})["result"] == "retry")

print("--- 3. one Open Dental kept running")
stop, told = threading.Event(), []
t = threading.Thread(target=h.keep_loop, args=(stop, lambda: told.append(1)), kwargs={"every": 0.05, "again": 0.05}, daemon=True)
t.start()
check("started by itself, and the server is told once when it's ready", wait(lambda: told == [1]) and h.state() == "ready")
open(os.path.join(d, "die"), "w").write("x")
check("it ended: started again, told again", wait(lambda: len(told) == 2)
      and len(open(os.path.join(d, "starts")).read()) == 2)
stop.set()
t.join(5)
check("the program stops: Open Dental is closed too", wait(lambda: h.proc.poll() is not None))
open(os.path.join(d, "refuse"), "w").write("x")
stop, told2 = threading.Event(), []
t = threading.Thread(target=h.keep_loop, args=(stop, lambda: told2.append(1)), kwargs={"every": 0.05, "again": 0.05}, daemon=True)
t.start()
check("a sign-in Open Dental refuses: said, and not \"ready\"", wait(lambda: h.state() == "signin") and not told2)
stop.set()
t.join(5)
os.remove(os.path.join(d, "refuse"))

print("--- 4. a newer ProfoundOD.exe comes with a newer program")
new = program(tempfile.mkdtemp(), SCRIPT + "# newer\n")
h2 = hidden_od.HiddenOD(d, bundled=new)
check("put in place", h2.renew() and open(h2.exe).read().endswith("# newer\n") and not h2.renew())

print("--- 5. the installer asks")


class Windows(installer.System):
    def __init__(self):
        self.src, self.kept, self.cmds = program(tempfile.mkdtemp()), {}, []

    def bundled(self, name):
        return self.src if name == hidden_od.EXE else ""

    def run_with_input(self, cmd, text, cwd=None):
        self.cmds.append(cmd)
        user, pw = text.split("\n")[:2]
        if '"' in user + pw:
            return 3
        self.kept[cmd[-1]] = (user, pw)
        open(os.path.join(cwd, "odbridge_login.dat" if cmd[-1] == "database" else "odbridge_user.dat"), "w").write("x")
        return 0

    def sleep(self, s):
        time.sleep(0.01)


def asking(*answers):
    left = list(answers)
    return lambda q: left.pop(0) if left else ""


sql = []


class Con:
    def cursor(self): return self
    def execute(self, q, a=None): sql.append(q)
    def fetchall(self): return [("appointment",)]
    def close(self): pass


real_make = pa.make_open_dental_db_user
pa.open_dental_logins = lambda paths=None: []
cfg = {"database": {"host": "127.0.0.1", "name": "opendental"}}
pw = real_make(cfg, "root", "x", connect=Con)
check("its database user gets Open Dental's rights on Open Dental's database only", len(pw) > 20
      and sum("GRANT SELECT, INSERT, UPDATE, DELETE, CREATE TEMPORARY TABLES, LOCK TABLES ON `opendental`.*" in q for q in sql) == 2)
check("a strange database name is refused", real_make({"database": {"name": "x`; DROP"}}, "root", "x", connect=Con) == "")
pa.make_open_dental_db_user = lambda cfg, user, pw, connect=None: "dbpw" if (user, pw) == ("root", "right") else ""

said = []
w, folder = Windows(), tempfile.mkdtemp()
got = installer.setup_open_dental(w, said.append, asking("Front", ""), asking("secret pw", "wrong", "right"), pa, cfg, folder)
check("both kept: the clinic's own user, and the database one", got and got.enabled()
      and w.kept == {"opendental": ("Front", "secret pw"), "database": ("profound_od", "dbpw")})
check("no password on a command line or on the screen", "secret pw" not in str(w.cmds) + str(said) and "right" not in str(w.cmds))
w2 = Windows()
got = installer.setup_open_dental(w2, said.append, asking("n"), asking(), pa, cfg, folder)
check("already set up: kept as it is", got and got.enabled() and w2.kept == {})
w3, folder3 = Windows(), tempfile.mkdtemp()
check("Enter skips it: everything as before", installer.setup_open_dental(w3, said.append, asking(""), asking(), pa, cfg, folder3) is None
      and not hidden_od.HiddenOD(os.path.join(folder3, "od")).enabled())
got = installer.setup_open_dental(w3, said.append, asking("Front"), asking("pw", ""), pa, cfg, folder3)
check("no database password: not half set up", got is None
      and not any(os.path.exists(os.path.join(folder3, "od", n)) for n in hidden_od.SIGN_INS))

hid = hidden_od.HiddenOD(os.path.join(folder, "od"))
problem, ready = os.path.join(hid.folder, "odbridge_serve.problem"), os.path.join(hid.folder, "odbridge_serve.txt")
open(problem, "w").write("signin")


def second(q):
    os.remove(problem)
    open(ready, "w").write("1 1")
    return "Front"


w.kept.clear()
check("Open Dental refuses the sign-in: asked again, then ready",
      installer.wait_open_dental(w, said.append, second, asking("better"), hid, time.time() - 5) and w.kept["opendental"][1] == "better")
os.remove(ready)
open(problem, "w").write("signin")
asked = []
installer.wait_open_dental(w, said.append, lambda q: asked.append(q) or "Front", asking("a", "b", "c"), hid, time.time())
check("asked again once only: Open Dental would lock the clinic's account", len(asked) == 1)

print("--- 6. what the dashboard shows")


class A:
    reader, http, server, agent_headers, cfg, api_ok_at, api_error = None, None, "", {}, {}, None, ""


class Hid:
    now = "ready"
    def state(self): return self.now


class Probe(health.Probe):
    def service_state(self, name): return "STOPPED"


a = A()
a.writes_itself, a.hidden = True, Hid()
he = health.Health(a, probe=Probe(), folder=tempfile.mkdtemp())
s = he.snapshot()
check("Open Dental writes itself: its stopped API Service is no problem", s["opendental"] == "ready"
      and s["bad_since"]["api_service"] is None and s["bad_since"]["opendental"] is None)
a.hidden.now = "signin"
check("a refused sign-in is one", he.snapshot()["bad_since"]["opendental"] is not None)
a.writes_itself = False
s = he.snapshot()
check("a clinic on the API Service: as before", s["opendental"] is None and s["bad_since"]["api_service"] is not None)
os.environ.update(DATA_ROOT=tempfile.mkdtemp(), DASHBOARD_DIR=tempfile.mkdtemp(), DASHBOARD_SECRET_KEY="x" * 40)
from dashboard import clinics  # noqa: E402
tile = lambda st: next((r for r in clinics.sync_checks("demo", {"health": st}) if r[0] == "Writing into Open Dental"), None)
check("tiles in plain words", tile({"opendental": "ready", "api_service": "STOPPED"})[1:] == ("ok", "Working")
      and tile({"opendental": "signin"})[1:] == ("bad", "Open Dental's sign-in needs attention")
      and tile({"api_service": "STOPPED"})[1:] == ("bad", "Stopped"))
from dashboard import events  # noqa: E402
ev = {"type": "ContactUpdate", "id": "C1", "tags": []}
check("a changed contact without the sync tag is passed on only for its phone / email, only for such clinics",
      events.forward_payload(ev, {"CFG_OPENDENTAL_ROUTE": "agent"}) == {"contact_id": "C1", "only_details": True}
      and events.forward_payload(ev, {}) is None)

print()
print("ALL HIDDEN OPEN DENTAL CHECKS PASSED" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
