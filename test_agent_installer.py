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


class FakeWindows:
    def __init__(self, admin=True, api="ok"):
        self.admin, self.services, self.cmds, self.locked, self.elevated, self.restarted = admin, {}, [], [], [], []
        if api:
            self.services[installer.API_SERVICE] = "RUNNING"
        self.winsw = os.path.join(tempfile.mkdtemp(), "WinSW-x64.exe")
        open(self.winsw, "w").write("winsw")

    def is_admin(self):
        return self.admin

    def elevate(self, args):
        self.elevated.append(args)
        return True

    def run(self, cmd, cwd=None):
        self.cmds.append(cmd)
        if cmd[-1] == "install":
            self.services[installer.SERVICE] = "STOPPED"
        elif cmd[-1] == "start":
            self.services[installer.SERVICE] = "RUNNING"
        elif cmd[-1] == "stop":
            self.services[installer.SERVICE] = "STOPPED"
        elif cmd[-1] == "uninstall":
            self.services.pop(installer.SERVICE, None)
        return 0, ""

    def service_state(self, name):
        return self.services.get(name, "")

    def restart_service(self, name):
        self.restarted.append(name)
        self.services[name] = "RUNNING"
        return True

    def lock_folder(self, path):
        self.locked.append(path)
        return True

    def bundled(self, name):
        return self.winsw if name == "WinSW-x64.exe" else ""

    def same_file(self, a, b):
        return os.path.abspath(a) == os.path.abspath(b)

    def sleep(self, s):
        pass

    db_on = ""                      # Dec 20: where Open Dental's settings say the data is ("" = here / unknown)

    def database_computer(self):
        return self.db_on

    def this_computer(self):
        return {"localhost", "127.0.0.1", "front-pc", "192.168.1.20"}

    files = None

    def copy_to(self, src, dest):
        self.files = self.files or {}
        self.files[dest] = src

    def write_text(self, path, text):
        self.files = self.files or {}
        self.files[path] = text

    def read_text(self, path):
        return (self.files or {}).get(path) if path.endswith("result.json") else None

    def remove_tree(self, path):
        pass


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


def run(win, src, **kw):
    out = []
    target = kw.pop("install_dir", None) or os.path.join(tempfile.mkdtemp(), "ProfoundAgent")
    ok = installer.install(src, system=win, say=out.append, pa=FakePA, install_dir=target, wait_seconds=10, **kw)
    return ok, "\n".join(out), target


# a stand-in Open Dental API Service folder without its settings file (the Dec 14 cause), and the eConnector's
od = tempfile.mkdtemp()
api_dir, econ = os.path.join(od, "OpenDentalAPIService"), os.path.join(od, "OpenDentalEConnector")
os.makedirs(api_dir)
os.makedirs(econ)
open(os.path.join(econ, "OpenDentalWebConfig.xml"), "w").write("<x/>")
installer.api_service_dir = lambda: api_dir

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
check("the API Service's missing settings file fixed, the service restarted",
      os.path.exists(os.path.join(api_dir, "OpenDentalWebConfig.xml")) and win.restarted == [installer.API_SERVICE])
xml = open(os.path.join(target, "ProfoundAgentService.xml")).read()
check("the Windows service starts with Windows, after the API Service, restarts itself",
      "<startmode>Automatic</startmode>" in xml and "<depend>OpenDentalAPIService</depend>" in xml
      and 'onfailure action="restart"' in xml and os.path.exists(os.path.join(target, installer.WINSW)))
check("the database user made by itself (no question asked)", "Read-only access" in said and not FakePA.setup_calls)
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
check("...the service isn't installed twice, its settings refreshed", not [c for c in win.cmds if c[-1] == "install"]
      and [c for c in win.cmds if c[-1] == "refresh"])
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
ok, said, _ = run(FakeWindows(), downloads(), ask_secret=lambda q: next(answers), ask=lambda q: "")
check("a wrong password: asked again; the right one: done", ok and FakePA.setup_calls[-2:] == [("root", "wrong"),
                                                                                          ("root", "right-pw")]
      and "Read-only access" in said)
check("...it says why in plain words", "IT person" in said and "never saved or sent" in said)
check("...and the program's technical log line isn't shown in the window", FakePA.warned and not any(FakePA.warned))
FakePA.setup_calls.clear()
ok, said, _ = run(FakeWindows(), downloads(), ask_secret=lambda q: "", ask=lambda q: "")
check("Enter skips it: installed anyway, and it says what that means", ok and "Skipped" in said
      and not FakePA.setup_calls)
FakePA.db_result = "made"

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
win = FakeWindows(api=None)
ok, said, target = run(win, downloads())
check("no API Service on the computer: installed, a plain note, no dependency on it",
      ok and "API Service isn't installed" in said
      and "<depend>" not in open(os.path.join(target, "ProfoundAgentService.xml")).read())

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
ok, said, target = run(win, src, ask=lambda q: "n")
check("the data is on another computer: NOT installed here", not ok and installer.SERVICE not in win.services
      and not os.path.exists(os.path.join(target, "agent.json")))
check("...it names that computer, in plain words", "Open Dental's data is on the computer named FRONT-SERVER" in said)
check("...and says how to do it by hand (copy the folder, double-click there, delete the copies)",
      "Copy this whole folder" in said and "On FRONT-SERVER" in said and "delete the folder" in said)
check("...the install file stays in the folder, for copying", os.path.exists(os.path.join(src, "agent.json")))

print("--- 5c. 'Install it there for me'")
real_frozen = getattr(sys, "frozen", None)
sys.frozen = True


class Network(FakeWindows):
    def __init__(self, allow=True, finished=True, ok=True):
        super().__init__()
        self.db_on, self.allow, self.finished, self.ok = "FRONT-SERVER", allow, finished, ok

    def run(self, cmd, cwd=None):
        self.cmds.append(cmd)
        if cmd[:2] == ["net", "use"] and "/delete" not in cmd:
            return (0, "") if self.allow else (2, "System error 5. Access is denied.")
        if cmd[0] == "sc.exe" and cmd[2] == "start" and self.finished:
            self.files[r"\\FRONT-SERVER\C$\ProgramData\ProfoundAgentSetup\result.json"] = json.dumps(
                {"ok": self.ok, "lines": ["Install file found for clinic OD230196.", "Done. ..."] if self.ok
                 else ["The install file looks damaged."]})
        return 0, ""


answers = iter(["y", "itadmin"])
net = Network()
src = downloads()
ok, said, target = run(net, src, ask=lambda q: next(answers), ask_secret=lambda q: "Pa55word!")
check("an administrator login for that computer is asked (user and hidden password)",
      any(c[:2] == ["net", "use"] and "/user:FRONT-SERVER\\itadmin" in c for c in net.cmds))
check("the program, the install file and the setup helper are copied there",
      "\\\\FRONT-SERVER\\C$\\ProgramData\\ProfoundAgentSetup\\ProfoundAgent.exe" in net.files
      and "\\\\FRONT-SERVER\\C$\\ProgramData\\ProfoundAgentSetup\\agent.json" in net.files
      and any(k.endswith("ProfoundSetup.xml") and "--unattended" in v for k, v in net.files.items()))
check("...Windows there runs the installer once (a one-time setup service), which is removed after",
      [c[2] for c in net.cmds if c[0] == "sc.exe"] == ["delete", "create", "start", "delete"]
      and all(c[1] == "\\\\FRONT-SERVER" for c in net.cmds if c[0] == "sc.exe"))
check("...it reports what happened there, and Done", ok and "FRONT-SERVER: Install file found" in said
      and "Done. The Profound program is installed on FRONT-SERVER" in said)
check("...nothing installed on this computer, and the install file here deleted",
      installer.SERVICE not in net.services and not os.path.exists(os.path.join(src, "agent.json")))
check("...the network connection closed, the password nowhere in what's kept",
      ["net", "use", "\\\\FRONT-SERVER\\C$", "/delete", "/y"] in net.cmds and "Pa55word!" not in json.dumps(net.files))
answers = iter(["", ""])
net = Network(allow=False)
src = downloads()
ok, said, _ = run(net, src, ask=lambda q: next(answers), ask_secret=lambda q: "x")
check("Windows refuses (a small office network): it says so plainly, then the steps by hand",
      not ok and "didn't accept that login" in said and "Copy this whole folder" in said
      and os.path.exists(os.path.join(src, "agent.json")))
answers = iter(["", ""])
net = Network(finished=False)
ok, said, _ = run(net, downloads(), ask=lambda q: next(answers), ask_secret=lambda q: "x")
check("...or it doesn't finish in time there: said, with the steps by hand",
      not ok and "didn't finish in time" in said and "Copy this whole folder" in said)
if real_frozen is None:
    del sys.frozen
check("installed there, it runs with no questions (unattended) and is told it IS the right computer",
      "--unattended" in installer.SETUP_XML and "install --from" in installer.SETUP_XML)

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

print(f"\n{'AGENT INSTALLER TESTS PASSED' if not failed else f'{failed} FAILED'}")
sys.exit(1 if failed else 0)
