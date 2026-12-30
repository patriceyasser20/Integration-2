"""The setup of an Oryx clinic's computer (agent/installer.py): nothing about Open Dental, and a person signs in to Oryx in the
small box.   python test_oryx_setup.py"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "agent"))
src_ = open(os.path.join(HERE, "test_agent_installer.py"), encoding="utf-8").read()
exec(src_.split('print("--- 1. double-click')[0])
import oryx_window  # noqa: E402

place = os.path.join(tempfile.mkdtemp(), "Profound Oryx")
oryx_window.home = lambda: place
FILE = {"server": "https://srv.test", "clinic": "ox200001", "agent_token": "T", "pms": "oryx", "office": "abc.myoryx.ca"}
PARTS = tempfile.mkdtemp()
for n in oryx_window.FILES:
    open(os.path.join(PARTS, n), "w").write("x " + n)


class Win(FakeWindows):
    def __init__(self, states=("starting", "box", "in"), runtime=0):
        super().__init__()
        self.states, self.runtime, self.target, self.slept = list(states), runtime, "", 0

    def database_computer(self):
        raise AssertionError("an Oryx clinic's computer isn't asked about Open Dental")

    def bundled(self, name):
        return os.path.join(PARTS, name) if name in oryx_window.FILES else super().bundled(name)

    def run(self, cmd, cwd=None):
        if cmd[-1] == "runtime":
            self.cmds.append(cmd)
            return self.runtime, ""
        r = super().run(cmd, cwd)
        if cmd[-1] == "start":
            self.target = cwd
        return r

    def sleep(self, s):
        self.slept += s
        if self.target and self.states:
            open(os.path.join(self.target, "oryx.state"), "w").write(self.states.pop(0) + " 1")


class PA(FakePA):
    is_oryx = staticmethod(pa.is_oryx)

    @classmethod
    def auto_setup_database(cls, cfg, warn=True):
        raise AssertionError("no database is touched for Oryx")


class Front(installer.TextFront):
    def __init__(self, say):
        super().__init__(say, self.no, self.no)
        self.steps, self.told, self.kind = [], [], ""

    @staticmethod
    def no(q):
        raise AssertionError("nothing is asked for Oryx: " + q)

    def step(self, name, state, note=""):
        self.steps.append((name, state))

    def about(self, name):
        self.kind = name

    def tell(self, text):
        self.told.append(text)


def go(win, src, target=None):
    out = []
    front = Front(out.append)
    target = target or os.path.join(tempfile.mkdtemp(), "ProfoundAgent")
    ok = installer.install(src, system=win, pa=PA, install_dir=target, wait_seconds=10, front=front)
    return ok, "\n".join(out), target, front


print("--- a new Oryx clinic")
win, src = Win(), downloads(body=FILE)
ok, said, target, front = go(win, src)
check("installed, running, reached Profound", ok and win.services[installer.SERVICE] == "RUNNING")
check("no word about Open Dental", "Open Dental" not in said + " ".join(front.told) + front.ending)
check("no Open Dental step in the window", front.kind == "Oryx" and not [s for s in front.steps if s[0] == "data"])
check("the Oryx window's files are in their place", sorted(os.listdir(place)) == sorted(oryx_window.FILES))
check("the person is told where to sign in", front.told and "bottom right" in front.told[0] and len(front.told) == 1)
check("... and it ends when Oryx is signed in", ("signin", "done") in front.steps and front.ending_title == "All set")
check("the install file is gone from Downloads", not os.path.exists(os.path.join(src, "agent.json")))
xml = open(os.path.join(target, "ProfoundAgentService.xml")).read()
check("the Windows service says what it is", "Oryx" in xml and "Open Dental" not in xml and "<startmode>Automatic</startmode>" in xml)
check("no hidden Open Dental was made", not os.path.exists(os.path.join(target, "od")) and not win.kept)

print("--- signed in there before (a newer program, or the same again)")
open(os.path.join(target, "oryx.state"), "w").write("in 1")
win2 = Win(states=[]); win2.services[installer.SERVICE] = "RUNNING"
ok, said, _t, front = go(win2, downloads(body=FILE), target)
check("the state from before the start doesn't count", front.ending_title != "All set" and ("signin", "attention") in front.steps)
win3 = Win(states=["in"]); win3.services[installer.SERVICE] = "RUNNING"
ok, said, _t, front = go(win3, downloads(body=FILE), target)
check("signed in by itself: nobody is told to do anything", ok and front.ending_title == "All set" and not front.told)

print("--- what can go wrong")
win = Win(states=["box"])
ok, said, target, front = go(win, downloads(body=FILE))
check("nobody signs in for 10 minutes: installed, said what is left to do", ok and front.ending_title == "Almost done" and "sign in to Oryx" in front.ending and 540 <= win.slept <= 700)
win = Win(runtime=3)
ok, said, target, front = go(win, downloads(body=FILE))
check("no WebView2: said before anything runs", ok is False and "WebView2" in said and "RUNNING" not in win.services.values())
win = Win()
ok, said, target, front = go(win, downloads(body={k: v for k, v in FILE.items() if k != "office"}))
check("an install file without the clinic's Oryx address is refused", ok is False and "damaged" in said)

print("--- taken off again")
gone = []
oryx_window.remove = lambda folder=None: gone.append(1)
import notice  # noqa: E402
notice.remove = lambda folder=None: None
win = Win(states=["in"]); ok, said, target, front = go(win, downloads(body=FILE))
installer.uninstall(system=win, say=lambda t: None, install_dir=target)
check("uninstall: its sign-in and its files go", gone == [1])
win = Win(states=["in"]); ok, said, target, front = go(win, downloads(body=FILE))
installer.uninstall_removed(installer.fingerprint("T"), system=win, install_dir=target, tell=lambda c: None)
check("the clinic removed in the dashboard: the same", gone == [1, 1])

print("--- the setup's window")
win_src = open(os.path.join(HERE, "agent", "setup_window.py"), encoding="utf-8").read()
check("the window knows both", all(f"def {n}(" in win_src for n in ("about", "tell", "on_about", "on_tell")))
build = open(os.path.join(HERE, "agent", "build.cmd"), encoding="utf-8").read()
check("the build makes the Oryx window and packs all its parts", 'oryx\\build.cmd' in build and all(n in build for n in oryx_window.FILES))
print("ALL ORYX SETUP TESTS PASSED" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
