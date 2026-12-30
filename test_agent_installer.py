"""The Profound Agent's installer (Dec 15): the clinic double-clicks ProfoundAgent.exe with the install file next to
it and everything happens by itself. Runs on any computer: Windows (services, rights, the folder lock) is a stand-in.
    python test_agent_installer.py"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "agent"))
import installer  # noqa: E402
import profound_agent as pa  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


ROOT_ = os.path.dirname(os.path.abspath(__file__))


class FakeWindows:
    def __init__(self, admin=True):
        self.admin, self.services, self.cmds, self.locked, self.elevated = admin, {}, [], [], []
        self.winsw = os.path.join(tempfile.mkdtemp(), "WinSW-x64.exe")
        open(self.winsw, "w").write("winsw")
        self.odexe = os.path.join(tempfile.mkdtemp(), "ProfoundOD.exe")
        open(self.odexe, "w").write("od")
        self.folder, self.kept, self.opens = "", {}, True      # opens: Open Dental takes the sign-in

    def is_admin(self):
        return self.admin

    def elevate(self, args):
        self.elevated.append(args)
        return True

    def run(self, cmd, cwd=None):
        self.cmds.append(cmd)
        if cmd[-1] == "kept-user":
            return (0, json.dumps(self.kept["opendental"])) if "opendental" in self.kept else (1, "")
        if cmd[-1] == "install":
            self.services[installer.SERVICE] = "STOPPED"
        elif cmd[-1] == "start":
            self.services[installer.SERVICE] = "RUNNING"
            if self.folder:            # the program opens Open Dental in the background
                name = "odbridge_serve.txt" if self.opens else "odbridge_serve.problem"
                open(os.path.join(self.folder, name), "w").write("1 1" if self.opens else "signin")
        elif cmd[-1] == "stop":
            self.services[installer.SERVICE] = "STOPPED"
        elif cmd[-1] == "uninstall":
            self.services.pop(installer.SERVICE, None)
        return 0, ""

    def service_state(self, name):
        return self.services.get(name, "")

    def run_with_input(self, cmd, text, cwd=None):
        self.kept[cmd[-1]], self.folder = text.split("\n")[0], cwd
        open(os.path.join(cwd, "odbridge_login.dat" if cmd[-1] == "database" else "odbridge_user.dat"), "w").write("x")
        return 0

    def lock_folder(self, path):
        self.locked.append(path)
        return True

    def bundled(self, name):
        return {"WinSW-x64.exe": self.winsw, "ProfoundOD.exe": self.odexe}.get(name, "")

    def same_file(self, a, b):
        return os.path.abspath(a) == os.path.abspath(b)

    def sleep(self, s):
        pass

    ended = ()

    def end_copies(self, folder):
        self.ended = self.ended + ((folder, self.services.get(installer.SERVICE), os.path.exists(os.path.join(folder, "ProfoundAgent.exe"))),)
        return 0

    db_on = ""                      # Dec 20: where Open Dental's settings say the data is ("" = here / unknown)

    def database_computer(self):
        return self.db_on

    def this_computer(self):
        return {"localhost", "127.0.0.1", "front-pc", "192.168.1.20"}

    def read_text(self, path):
        return open(path).read() if os.path.exists(path) else None


class FakePA:
    """profound_agent, with the database and the server stood in."""
    REQUIRED = pa.REQUIRED
    load_config = staticmethod(pa.load_config)
    db_result = "made"
    hello_code = 200
    setup_calls = []

    warned = []

    @classmethod
    def auto_setup_database(cls, cfg, warn=True):
        cls.warned.append(warn)
        if cls.db_result == "made":
            cfg["database"] = dict(cfg.get("database") or {}, user="profound_ro", password="RANDOM")
            path = cfg["_path"]
            data = json.load(open(path))
            data["database"] = cfg["database"]
            json.dump(data, open(path, "w"))
        return cls.db_result

    @classmethod
    def setup_database(cls, cfg, user, pw, save=True, quiet=False):
        cls.setup_calls.append((user, pw))
        return pw == "right-pw"

    OD_USER = "profound_od"
    open_dental_users = staticmethod(lambda cfg: [("Admin", False), ("Front", True)])
    open_dental_logins = staticmethod(lambda: [])
    make_open_dental_db_user = staticmethod(lambda cfg, user, pw: "dbpw" if pw == "right-pw" else "")

    class Agent:
        def __init__(self, cfg):
            pass

        def hello(self):
            return FakePA.hello_code, {}


INSTALL_FILE = {"server": "https://srv.test", "clinic": "od230196", "agent_token": "T", "developer_key": "D",
                "customer_key": "C", "database": {"host": "127.0.0.1", "port": 3306, "name": "opendental",
                                                  "user": "", "password": ""}}


def downloads(name="agent.json", body=None):
    d = tempfile.mkdtemp()
    json.dump(INSTALL_FILE if body is None else body, open(os.path.join(d, name), "w"))
    return d


def people(user="Front", od_pw="od-pw", db_pw="right-pw"):
    """Someone who answers what's asked."""
    return {"ask": lambda q: user if "Open Dental user" in q else "",
            "ask_secret": lambda q: db_pw if "Database password" in q else od_pw}


def run(win, src, **kw):
    out = []
    kw = dict(people(), **kw)
    target = kw.pop("install_dir", None) or os.path.join(tempfile.mkdtemp(), "ProfoundAgent")
    ok = installer.install(src, system=win, say=out.append, pa=FakePA, install_dir=target, wait_seconds=10, **kw)
    return ok, "\n".join(out), target


print("--- 1. double-click without administrator rights: Windows asks, the admin window does it")
win = FakeWindows(admin=False)
ok, said, _ = run(win, downloads())
check("it asks Windows for administrator rights, passing where the install file is",
      ok == installer.ELEVATED and win.elevated and win.elevated[0][:2] == ["install", "--from"])

print("--- 2. the usual clinic: everything by itself")
win, src = FakeWindows(), downloads()
ok, said, target = run(win, src)
check("installed, running, reached Profound", ok and win.services[installer.SERVICE] == "RUNNING")
check("the install file copied to the program's folder", json.load(open(os.path.join(target, "agent.json")))["clinic"]
      == "od230196")
check("...and removed from Downloads (it holds the clinic's keys)", not os.path.exists(os.path.join(src, "agent.json")))
check("the folder locked to administrators", win.locked == [target])
xml = open(os.path.join(target, "ProfoundAgentService.xml")).read()
check("the Windows service starts with Windows, restarts itself, and waits for nothing of Open Dental's API",
      "<startmode>Automatic</startmode>" in xml and "<depend>" not in xml and ["sc.exe", "config", installer.SERVICE, "depend=", "/"] in win.cmds
      and 'onfailure action="restart"' in xml and os.path.exists(os.path.join(target, installer.WINSW)))
check("the database user made by itself (no question asked)", "Read-only access" in said and not FakePA.setup_calls)
check("Open Dental signed in as the clinic's own user", win.kept == {"opendental": "Front", "database": "profound_od"}
      and "Open Dental is signed in and ready" in said)
check("plain words at the end", "Done." in said and "starts by itself with Windows" in said)

print("--- 3. run again (a new program or a new install file): an update")
win.cmds.clear()
json.dump(dict(INSTALL_FILE, agent_token="T2"), open(os.path.join(src, "agent (1).json"), "w"))  # browser renamed it
FakePA.db_result = "ready"
ok, said, _ = run(win, src, install_dir=target)
saved = json.load(open(os.path.join(target, "agent.json")))
check("finds 'agent (1).json', stops the old copy first, starts it again",
      ok and ["stop"] == [c[-1] for c in win.cmds if c[-1] == "stop"] and win.cmds[-1][-1] == "start")
check("the new token is used, the read-only database user kept", saved["agent_token"] == "T2"
      and saved["database"]["user"] == "profound_ro")
check("...the service isn't installed twice; nothing is asked that this WinSW doesn't know (refresh)", not [c for c in win.cmds if c[-1] in ("install", "refresh")])
check("copies that lost their service (Dec 30: four of them ran) are ended before anything is put in place", win.ended[-1][0] == target and win.ended[-1][1] == "STOPPED")
check("the service's tool keeps no log of its own: rolling one ended it and left the program without a service", '<log mode="none"/>' in installer.SERVICE_XML and "roll" not in installer.SERVICE_XML
      and '<log mode="none"/>' in open(os.path.join(ROOT_, "agent", "ProfoundAgentService.xml"), encoding="utf-8").read())
d_ = tempfile.mkdtemp(); x_ = os.path.join(d_, "ProfoundAgentService.xml")
open(x_, "w").write("<service>\n  <id>A</id>\n  <log mode=\"roll-by-size\">\n    <sizeThreshold>1024</sizeThreshold>\n  </log>\n</service>\n")
check("a clinic that has the old setting gets the new one from an update too", installer.mend_service(d_) is True and open(x_).read() == '<service>\n  <id>A</id>\n  <log mode="none"/>\n</service>\n')
check("... once, and without the file nothing happens", installer.mend_service(d_) is False and installer.mend_service(tempfile.mkdtemp()) is False)
check("it starts at boot right away, not 'delayed' (Dec 15: a delayed start didn't happen after a restart)",
      "<delayedAutoStart>false</delayedAutoStart>" in installer.SERVICE_XML
      and "<startmode>Automatic</startmode>" in installer.SERVICE_XML
      and ["sc.exe", "config", installer.SERVICE, "start=", "auto"] in win.cmds)

win.cmds.clear()
ok, said, _ = run(win, tempfile.mkdtemp(), install_dir=target)    # a newer program alone, no install file next to it
check("already installed: a newer program alone updates it, with the installed file (nothing to copy)",
      ok and "Install file found" in said and os.path.exists(os.path.join(target, "agent.json"))
      and win.cmds[-1][-1] == "start")

print("--- 4. Open Dental keeps its database password scrambled: asked once, hidden")
FakePA.db_result = "needs a hand"
answers = iter(["wrong", "right-pw"])
ok, said, _ = run(FakeWindows(), downloads(), ask_secret=lambda q: next(answers) if "Database" in q else "od-pw")
check("a wrong password: asked again; the right one: done", ok and FakePA.setup_calls[-2:] == [("root", "wrong"),
                                                                                          ("root", "right-pw")]
      and "Read-only access" in said)
check("...it says why in plain words", "IT person" in said and "never saved or sent" in said)
check("...and the program's technical log line isn't shown in the window", FakePA.warned and not any(FakePA.warned))
FakePA.setup_calls.clear()
win = FakeWindows()
ok, said, _ = run(win, downloads(), **people(db_pw=""))
check("not given: not installed, and it says what's needed", not ok and "isn't finished" in said
      and installer.SERVICE not in win.services)
FakePA.db_result = "made"

print("--- 4b. the Open Dental sign-in is the only way (Patrice, Dec 22)")
win = FakeWindows()
ok, said, _ = run(win, downloads(), **people(user=""))
check("none given on a first install: nothing is installed", not ok and "has to sign in to Open Dental" in said
      and installer.SERVICE not in win.services)
win.services[installer.SERVICE] = "RUNNING"
ok, said, _ = run(win, downloads(), **people(user=""))
check("none given on a computer that had the program: that one runs again", not ok and win.services[installer.SERVICE] == "RUNNING")
check("Open Dental's API Service isn't mentioned or touched", "API" not in said and "API Service" not in
      open(os.path.join(HERE, "agent", "setup_window.py")).read())
win = FakeWindows()
win.opens = False
ok, said, _ = run(win, downloads())
check("Open Dental never accepts it: said, not called ready", "isn't ready yet" in said and "signed in and ready" not in said)
win = FakeWindows()
win.odexe = ""
ok, said, _ = run(win, downloads())
check("a program without its Open Dental part: said, not installed", not ok and "missing a part" in said)

print("--- 5. what it can't do, it says")
ok, said, _ = run(FakeWindows(), tempfile.mkdtemp())
check("no install file: probably opened inside the zip, so how to extract it", not ok and "Extract All" in said)
ok, said, _ = run(FakeWindows(), downloads(body={"clinic": "x"}))
check("a damaged install file: download it again", not ok and "damaged" in said)
FakePA.hello_code = 401
ok, said, _ = run(FakeWindows(), downloads())
check("a replaced install file (refused by the server): download it again", not ok and "Download it again" in said)
FakePA.hello_code = 500
ok, said, _ = run(FakeWindows(), downloads())
check("the server not reached: installed, keeps trying, says so", not ok and "keeps trying" in said)
FakePA.hello_code = 200

print("--- 5b. Dec 20: only on the computer holding Open Dental's data")
win = FakeWindows()
win.db_on = "localhost"
ok, said, _ = run(win, downloads())
check("the data is on this computer: installs as usual", ok and "Done." in said)
win = FakeWindows()
win.db_on = "192.168.1.20"
ok, said, _ = run(win, downloads())
check("...also when Open Dental names this computer by its address", ok)
win = FakeWindows()
win.db_on = "FRONT-SERVER"
src = downloads()
ok, said, target = run(win, src)
check("the data is on another computer: NOT installed here", not ok and installer.SERVICE not in win.services
      and not os.path.exists(os.path.join(target, "agent.json")))
check("...it names that computer, in plain words", "Open Dental's data is on the computer named FRONT-SERVER" in said)
check("...and says how to do it by hand (copy the folder, double-click there, delete the copies)",
      "Copy this whole folder" in said and "On FRONT-SERVER" in said and "delete the folder" in said)
check("...the install file stays in the folder, for copying", os.path.exists(os.path.join(src, "agent.json")))

print("--- 6. uninstall")
win, out = FakeWindows(), []
ok, _, target = run(win, downloads())
installer.uninstall(system=win, say=out.append, install_dir=target)
check("the service removed and the folder deleted", installer.SERVICE not in win.services and not os.path.exists(target))

print("--- 7. double-click picks install; the service runs it with 'run'")
import inspect  # noqa: E402
src_main = inspect.getsource(pa.main)
check("no command + frozen outside its folder -> install; the service passes 'run'",
      '"install" if frozen' in src_main and "<arguments>run</arguments>" in installer.SERVICE_XML)

print("--- Windows still holds the running program's file (Patrice, Dec 30: 'Permission denied' in the middle of the setup)")
real_copy, real_replace, exe_was = installer.shutil.copyfile, os.replace, sys.executable
new_exe = os.path.join(tempfile.mkdtemp(), "ProfoundAgent-9.9.9.exe")
open(new_exe, "w").write("NEW")


def held(target, for_good=True):
    """The installed ProfoundAgent.exe can be renamed, not overwritten: as Windows does with a program that runs."""
    exe = os.path.join(target, "ProfoundAgent.exe")

    def copy(a, b):
        if os.path.abspath(b) == exe and os.path.exists(exe):
            raise PermissionError(13, "Permission denied", b)
        return real_copy(a, b)

    def replace(a, b):
        if os.path.abspath(b) == exe and os.path.exists(exe):
            raise PermissionError(13, "Permission denied", b)
        return real_replace(a, b)
    installer.shutil.copyfile, os.replace = copy, replace


win, target = FakeWindows(), os.path.join(tempfile.mkdtemp(), "ProfoundAgent")
os.makedirs(target); open(os.path.join(target, "ProfoundAgent.exe"), "w").write("OLD")
win.services[installer.SERVICE] = "RUNNING"
sys.frozen, sys.executable = True, new_exe
held(target)
try:
    ok, said, _ = run(win, downloads(), install_dir=target)
except PermissionError as e:
    ok = e
installer.shutil.copyfile, os.replace = real_copy, real_replace
check("the setup goes on: the old file is moved aside, the new one is in its place", ok is True and open(os.path.join(target, "ProfoundAgent.exe")).read() == "NEW")
check("... and the old one is what the program clears away at its next start", open(os.path.join(target, "ProfoundAgent.old.exe")).read() == "OLD")


class Slow(FakeWindows):
    left = 45

    def service_state(self, name):
        s = super().service_state(name)
        if s == "STOPPED" and self.left > 0 and ["stop"] in [c[-1:] for c in self.cmds]:
            return "STOP_PENDING"
        return s

    def sleep(self, s):
        self.left -= s

    def run(self, cmd, cwd=None):
        if cmd[-1] == "start":
            self.started_with = self.left
        return super().run(cmd, cwd)


win = Slow(); win.services[installer.SERVICE] = "RUNNING"
ok, said, _ = run(win, downloads(), install_dir=target)
check("a program that takes 45 seconds to stop is waited for", ok is True and win.started_with <= 0)

win = FakeWindows(); win.services[installer.SERVICE] = "RUNNING"


def broken(a, b):
    raise PermissionError(13, "Permission denied", b)


installer.shutil.copyfile = broken
try:
    run(win, downloads(), install_dir=target); got = None
except PermissionError as e:
    got = e
installer.shutil.copyfile, sys.executable = real_copy, exe_was
del sys.frozen
check("an error nobody thought of: the program that ran before runs again", got is not None and win.services[installer.SERVICE] == "RUNNING")
wsrc = open(os.path.join(HERE, "agent", "setup_window.py"), encoding="utf-8").read()
check("the setup's window shows a big circle that turns while it works", "class Circle" in wsrc and "self.circle(" in wsrc[wsrc.index("def quiet("):wsrc.index("def quiet(") + 700])

print(f"\n{'AGENT INSTALLER TESTS PASSED' if not failed else f'{failed} FAILED'}")
sys.exit(1 if failed else 0)
