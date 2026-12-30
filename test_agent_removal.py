"""A clinic removed in the dashboard: the program on its computer takes itself off (Dec 27, Patrice).  python test_agent_removal.py
Most of it is about what must NOT happen: a program that should stay is never removed. The server is the real front door and
the real dashboard with a store of its own; Windows (service, task, rights) is a stand-in."""
import hashlib
import json
import os
import re
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "agent"))
ROOT = tempfile.mkdtemp()
os.environ.update(VAULT_SQLITE=os.path.join(ROOT, "vault.db"), DATABASE_URL="", DATA_ROOT=ROOT, DATA_DIR=ROOT, CLINICS="",
                  DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="k" * 40, DASHBOARD_INSECURE_COOKIES="1",
                  DASHBOARD_CLINICS="", NO_PROXY="*", no_proxy="*")
import vault  # noqa: E402

os.environ["VAULT_KEY"] = vault.make_key()
import agent_removal  # noqa: E402
import clinic_registry as reg  # noqa: E402
import launcher  # noqa: E402
from dashboard import app as dash, clinics, golive, store  # noqa: E402
import installer  # noqa: E402
import profound_agent as pa  # noqa: E402

golive.od_events = lambda *a, **k: {"own_computer": True}         # never Open Dental's cloud from a test
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


launcher.CHILD_CMD = [sys.executable, "-c", "import time; time.sleep(60)"]   # stands in for one clinic's program


def probe(cid):
    return {"system": "Open Dental", "system_key": "opendental", "settings": {"GHL_LOCATION_ID": {"secret": False, "value": None}}}


clinics.PROBE, clinics.PROBE_TTL = probe, 0
from werkzeug.security import generate_password_hash  # noqa: E402

store.add_user("boss@x.com", "profound_admin")
users = json.load(open(os.path.join(ROOT, "dashboard", "users.json")))
for u in users:
    users[u].update(hash=generate_password_hash("S3cret-pass", method="pbkdf2:sha256:1000"), must_change=False)
json.dump(users, open(os.path.join(ROOT, "dashboard", "users.json"), "w"))
launcher.start_dashboard(os.environ, ROOT)
front, admin = launcher.app.test_client(), launcher.app.test_client()


def csrf(page):
    return re.search(r'name="csrf" value="([^"]+)"', page).group(1)


admin.post("/dashboard/login", data={"csrf": csrf(admin.get("/dashboard/login").get_data(as_text=True)), "email": "boss@x.com", "password": "S3cret-pass"})


def clinic(cid, name, version="0.7.6", computer="FRONTDESK"):
    reg.add(cid, name, "opendental", {}, {}, "boss@x.com")
    os.makedirs(os.path.join(ROOT, cid), exist_ok=True)
    if version:
        with open(os.path.join(ROOT, cid, "heartbeat.json"), "w") as f:
            json.dump({"at": time.time(), "agent": {"route": "agent", "last_seen": time.time(), "version": version, "computer": computer}}, f)
    clinics._cache.clear()
    return reg.agent_token(cid)


def remove(cid, **form):
    tok = csrf(admin.get(f"/dashboard/clinics/{cid}/setup").get_data(as_text=True))
    data = dict({"csrf": tok, "confirm": cid, "program_shown": "1", "program": "1"}, **form)
    return admin.post(f"/dashboard/clinics/{cid}/remove", data={k: v for k, v in data.items() if v is not None}).get_data(as_text=True)


def call(cid, token, path="/agent/jobs", method="GET", version="0.7.6"):
    r = front.open(f"/c/{cid}{path}", method=method, headers={"X-Agent-Token": token or "", "X-Agent-Version": version, "X-Agent-Computer": "FRONTDESK"})
    return r.status_code, (r.get_json(silent=True) or {})


def program_page():
    return admin.get("/dashboard/clinic-program").get_data(as_text=True)


print("--- 1. the server: only after a real removal, only that program")
clinic("od100009", "Stays Dental")                # (the dashboard is never without any clinic)
A, B = clinic("od100001", "Alpha Dental"), clinic("od100002", "Beta Dental")
setup = admin.get("/dashboard/clinics/od100001/setup").get_data(as_text=True)
check("the Remove card says it and it's ticked", "Also remove the Profound program from the clinic" in setup and re.search(r'name="program" value="1" checked', setup))
check("a clinic that exists: its program is told nothing", call("od100001", A)[0] == 404)
check("the wrong id typed: nothing happens", "type its id" in remove("od100001", confirm="nope") and reg.get("od100001") and not vault.get(*agent_removal.KEY))
said = remove("od100001")
check("removed, and the page says what happens at the clinic", "Clinic removed" in said and "removes itself in a few minutes, or when that computer is on again" in said)
kept = json.dumps(vault.get(*agent_removal.KEY))
check("the token itself isn't kept, only its fingerprint", A not in kept and hashlib.sha256(A.encode()).hexdigest() in kept)
check("the list: waiting for that computer", "Waiting for that computer" in program_page() and "Alpha Dental" in program_page())
check("its program is told, for its own clinic", call("od100001", A) == (410, {"removed": True, "clinic": "od100001"}))
check("...on every address it asks", all(call("od100001", A, p, m)[0] == 410 for p, m in (("/agent/hello", "GET"), ("/agent/back", "POST"))))
check("...the list says so", "Being removed now" in program_page())
check("another token there: no", call("od100001", B)[0] == 404 and call("od100001", "")[0] == 404 and call("od100001", "x" * 43)[0] == 404)
check("its token at another clinic's address: no", call("od100002", A)[0] == 404 and call("od999999", A)[0] == 404)
check("only the program's addresses", call("od100001", A, "/opendental", "POST")[0] == 404 and call("od100001", A, "/")[0] == 404)
check("the other clinic's program: never", call("od100002", B)[0] == 404)
check("it says it's done", call("od100001", A, "/agent/removed", "POST")[0] == 200 and "Removed 20" in program_page())
check("somebody else can't say that", call("od100001", B, "/agent/removed", "POST")[0] == 404)

print("--- 2. the server: when the program must stay")
said = remove("od100002", program=None)
check("not ticked: the clinic goes, the program stays", "Clinic removed" in said and "removes itself" not in said and call("od100002", B)[0] == 404)
C = clinic("od100003", "Gamma Dental")
real_remove = reg.remove
reg.remove = lambda cid: "it's running"
check("the removal is refused: nothing is noted", "Not removed" in remove("od100003") and call("od100003", C)[0] == 404
      and hashlib.sha256(C.encode()).hexdigest() not in vault.get(*agent_removal.KEY))
def broken(cid): raise RuntimeError("database away")
reg.remove = broken
try: remove("od100003")
except RuntimeError: pass
check("...or it fails: nothing is noted", hashlib.sha256(C.encode()).hexdigest() not in vault.get(*agent_removal.KEY))
reg.remove = real_remove
agent_removal.ask("od100003", "Gamma Dental", C, "x")            # as bad as it can get: noted, while the clinic is there
check("a clinic that exists is protected even then", call("od100003", C)[0] == 404)
agent_removal.cancel(agent_removal.fingerprint(C))
real_running, reg.running = reg.running, lambda cid: True
remove("od100003")
check("a running clinic: refused, nothing noted", reg.get("od100003") and agent_removal.fingerprint(C) not in vault.get(*agent_removal.KEY))
reg.running = real_running
remove("od100003")
C2 = clinic("od100003", "Gamma Dental")
check("added again with the same id: the new program isn't told anything, nor is the old one", C2 != C and call("od100003", C2)[0] == 404 and call("od100003", C)[0] == 404)
remove("od100003")
agent_removal._forget()
real_get = vault.get
def away(*a): raise OSError("away")
vault.get = away
check("the store can't be read: nobody is told", call("od100003", C2)[0] == 404)
vault.get = real_get
agent_removal._forget()
check("...and once it can, it goes on", call("od100003", C2)[0] == 410)
D = clinic("od100004", "Old Dental", version="0.7.5")
check("a program too old for this: said, by hand", "too old to remove itself" in remove("od100004") and "Too old to remove itself" in program_page())
clinic("od100005", "Never Installed", version="")
check("never installed anywhere: no promise, not in the list", "removes itself" not in remove("od100005") and "Never Installed" not in program_page())
rows = agent_removal.rows(now=time.time() + 3600)
check("its last word got lost: silent for a while = gone", next(r for r in rows if r["clinic"] == "od100003" and r.get("heard_at"))["state"] == "gone")

print("--- 3. the program: it believes only the exact answer, twice")


class Answer:
    def __init__(self, code, body=None): self.status_code, self.body, self.headers = code, body, {"content-type": "application/json"}
    def json(self):
        if self.body is None: raise ValueError("not json")
        return self.body
    def raise_for_status(self):
        if self.status_code >= 400: raise pa.requests.HTTPError(str(self.status_code))


class Net:
    def __init__(self, *answers): self.answers, self.asked = list(answers), []
    def _next(self, url):
        self.asked.append(url)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
    def get(self, url, **k): return self._next(url)
    def post(self, url, **k): return self._next(url)


YES = Answer(410, {"removed": True, "clinic": "od1"})
handed = []
real_later, installer.remove_later = installer.remove_later, lambda token, **k: handed.append(token) or True


def program(*answers, installed=True):
    a = pa.Agent({**pa.DEFAULTS, "server": "https://x.test", "clinic": "OD1", "agent_token": "TOK"}, http=Net(*answers))
    a.installed = lambda: installed
    return a


def believes(answer):
    a = program(answer)
    try:
        a.jobs_once()
    except pa.ClinicRemoved:
        return True
    except Exception:
        pass
    return False


check("the server's exact answer for this clinic", believes(YES))
check("nothing else: another clinic, an error page, 404, a refused token, a busy server, half an answer",
      not any(believes(x) for x in (Answer(410, {"removed": True, "clinic": "od2"}), Answer(410), Answer(404, YES.body), Answer(401, YES.body),
                                    Answer(503, YES.body), Answer(200, dict(YES.body, jobs=[])), Answer(410, {"clinic": "od1"}),
                                    Answer(410, {"removed": "yes", "clinic": "od1"}), Answer(410, ["removed"]), Answer(410, {"removed": True}))))
a = program(YES)
check("asked a second time, then handed over with its own token", a.take_off(wait=0) is True and handed == ["TOK"] and a.http.asked == ["https://x.test/c/OD1/agent/hello"])
check("...and no job starts in Open Dental any more", a.hidden.lock.locked())
for name, second in (("not any more", Answer(200, {"ok": True})), ("a server that's away", Answer(503))):
    handed.clear()
    check(f"the second answer is {name}: nothing happens", program(second).take_off(wait=0) is False and not handed)
handed.clear()
check("a copy run by hand isn't touched", program(YES, installed=False).take_off(wait=0) is False and not handed)
installer.remove_later = lambda token, **k: False
a = program(YES)
check("it couldn't be started: jobs go on, tried again later", a.take_off(wait=0) is False and not a.hidden.lock.locked())
a = program(YES)
tried = []
a.take_off = lambda: tried.append(1) or a.stop.set()
a.jobs_loop()
check("the loop acts on the very first call after a start too", tried == [1])
installer.remove_later = real_later

print("--- 4. Windows does it: the task")


class Windows:
    def end_copies(self, folder):
        return 0

    def __init__(self, admin=True, stuck=0):
        self.admin, self.cmds, self.locked, self.service, self.stuck, self.sleeps = admin, [], [], "RUNNING", stuck, 0
        self.fail = ""
    def is_admin(self): return self.admin
    def lock_folder(self, p): self.locked.append(p); return True
    def sleep(self, s): self.sleeps += 1
    def service_state(self, n): return self.service
    def run(self, cmd, cwd=None):
        self.cmds.append(cmd)
        if self.fail and self.fail in cmd: return 1, ""
        if cmd[-1] == "stop": self.service = "STOPPED"
        if cmd[-1] == "uninstall" or cmd[:2] == ["sc", "delete"]:
            self.stuck -= 1
            if self.stuck < 0: self.service = ""
        return 0, ""


exe = os.path.join(tempfile.mkdtemp(), "ProfoundAgent.exe")
open(exe, "wb").write(b"MZ the program")
place = os.path.join(tempfile.mkdtemp(), "Profound Agent Removal")
os.mkdir(place); open(os.path.join(place, "planted.dll"), "w").write("x")
win = Windows()
check("a copy, in a folder only administrators can change, emptied first", installer.remove_later("TOK", exe=exe, system=win, folder=place)
      and win.locked == [place] and sorted(os.listdir(place)) == ["ProfoundAgent.exe", "task.xml"] and open(os.path.join(place, "ProfoundAgent.exe"), "rb").read() == b"MZ the program")
check("the task is made, then started", [c[1] for c in win.cmds] == ["/create", "/run"] and all(installer.REMOVAL_TASK in c for c in win.cmds))
raw = open(os.path.join(place, "task.xml"), "rb").read()
t = ET.fromstring(raw.decode("utf-16").split("?>", 1)[1])
ns = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
get = lambda n: t.find(".//" + ns + n).text
check("as Windows itself, also on battery, also at the next start of Windows", raw[:2] in (b"\xff\xfe", b"\xfe\xff") and get("UserId") == "S-1-5-18" and get("DisallowStartIfOnBatteries") == "false"
      and get("StopIfGoingOnBatteries") == "false" and t.find(".//" + ns + "BootTrigger") is not None)
args = get("Arguments")
mark = hashlib.sha256(b"TOK").hexdigest()
check("the command: remove, and only when that worked the copy and then the task go", args ==
      f'/d /s /c "(if exist "{place}{os.sep}ProfoundAgent.exe" "{place}{os.sep}ProfoundAgent.exe" uninstall --removed {mark}) && (ping -n 3 127.0.0.1 >nul & rd /s /q "{place}" & schtasks /delete /tn "{installer.REMOVAL_TASK}" /f)"'
      and get("Command").endswith("cmd.exe") and place not in get("WorkingDirectory"))
check("the token isn't in it", "TOK" not in args)
for word in ("/create", "/run"):
    win = Windows(); win.fail = word
    check(f"{word} refused by Windows: said, not hidden", installer.remove_later("TOK", exe=exe, system=win, folder=place) is False)
check("the server and the program make the same fingerprint", installer.fingerprint(" TOK ") == agent_removal.fingerprint("TOK") == mark)

print("--- 5. Windows does it: the removal")
import notice  # noqa: E402
notices = []
notice.remove = lambda folder=None: notices.append(1)


def installed(token="TOK"):
    d = os.path.join(tempfile.mkdtemp(), "ProfoundAgent")
    os.makedirs(os.path.join(d, "od")); os.makedirs(os.path.join(d, "logs"))
    for n in ("ProfoundAgent.exe", "ProfoundAgentService.exe", "agent_database.json", "agent.log", os.path.join("od", "odbridge_user.dat")):
        open(os.path.join(d, n), "w").write("x")
    with open(os.path.join(d, "agent.json"), "w") as f: json.dump({"server": "https://x.test", "clinic": "od1", "agent_token": token}, f)
    return d


told = []
d, win = installed(), Windows()
check("service stopped and removed, everything deleted, the sign-ins too, and the server told", installer.uninstall_removed(mark, win, d, told.append) is True
      and not os.path.exists(d) and win.service == "" and notices and told[0]["clinic"] == "od1" and [c[-1] for c in win.cmds] == ["stop", "uninstall"])
d, win = installed("ANOTHER"), Windows()
check("another program was installed since: untouched, and it doesn't come back", installer.uninstall_removed(mark, win, d, told.append) is True
      and len(os.listdir(d)) == 7 and win.service == "RUNNING" and not win.cmds and len(told) == 1)
check("nothing there any more: finished", installer.uninstall_removed(mark, Windows(), os.path.join(d, "gone"), told.append) is True)
d, win = installed(), Windows(admin=False)
check("without rights: nothing, tried again", installer.uninstall_removed(mark, win, d, told.append) is False and len(os.listdir(d)) == 7)
check("without a fingerprint: nothing", installer.uninstall_removed("", Windows(), d, told.append) is False and len(os.listdir(d)) == 7)
d, win = installed(), Windows(stuck=7)
check("Windows takes its time with the service: asked again, then directly", installer.uninstall_removed(mark, win, d, told.append) is True and not os.path.exists(d) and ["sc", "delete", "ProfoundAgent"] in win.cmds)
d, win = installed(), Windows(stuck=999)
check("the service won't go: no file is deleted, tried again at the next start", installer.uninstall_removed(mark, win, d, told.append, tries=8) is False and len(os.listdir(d)) == 7)
d, win, n = installed(), Windows(), len(told)
real_unlink = os.remove
def in_use(p, *a, **k):
    if str(p).endswith("ProfoundAgent.exe"): raise PermissionError("in use")
    return real_unlink(p, *a, **k)
os.remove = in_use
first = installer.uninstall_removed(mark, win, d, told.append, tries=3)
left = sorted(os.listdir(d))
os.remove = real_unlink
check("a file in use: the settings stay until the end, so the next start knows what to finish", first is False and left == ["ProfoundAgent.exe", "agent.json"] and len(told) == n)
check("...and it does", installer.uninstall_removed(mark, win, d, told.append) is True and not os.path.exists(d) and len(told) == n + 1)
called = []
real_un, installer.uninstall_removed = installer.uninstall_removed, lambda m: called.append(m) or True
check("started by the task: no window, no question", pa.main(["uninstall", "--removed", mark]) == 0 and called == [mark])
def oops(m): raise OSError("x")
installer.uninstall_removed = oops
check("...an error = not finished", pa.main(["uninstall", "--removed", mark]) == 1)
installer.uninstall_removed = real_un
import inspect  # noqa: E402
src = inspect.getsource(installer._install)
check("a new install cancels a removal that was still waiting", '"/delete", "/tn", REMOVAL_TASK' in src and src.index("REMOVAL_TASK") < src.index("find_install_file"))

print("--- 6. it ships")
check("the server's new file is in the deploy list", '"agent_removal.py"' in open(os.path.join(HERE, "prepare_deploy.py"), encoding="utf-8").read())
check("the version it needs is this one or older", pa._vt(agent_removal.FIRST_VERSION) <= pa._vt(pa.VERSION))
print("ALL REMOVAL TESTS PASSED" if not failed else f"{failed} FAILED")
os._exit(1 if failed else 0)
