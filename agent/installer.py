"""The Profound Agent's installer (Dec 15): the clinic double-clicks ProfoundAgent.exe with the install file
(agent.json, downloaded from the dashboard's Clinic computer tab) next to it, and it all happens by itself:

  1. asks Windows for administrator rights (the usual "Do you want to allow..." box)
  2. finds the install file next to the program (agent.json, or "agent (1).json" if the browser renamed it)
  3. copies the program and the file to C:\\ProgramData\\ProfoundAgent, readable by administrators only
  4. makes the read-only database user with Open Dental's own login; only if that can't be read, asks once for the
     database password (typed hidden, used once, never saved or sent)
  5. asks which of the clinic's Open Dental users to sign in as, and the password (Dec 22): Open Dental itself does the
     writes, on a desktop nobody sees. Kept encrypted on this computer only. There's no way around it (Patrice, Dec 22):
     without a sign-in nothing is installed, and a program that was running before goes on
  6. installs the Windows service (starts with Windows, restarts itself, nobody needs to be signed in) and starts it
  7. checks it reached Profound's server, and says in plain words what's done and what isn't

Running it again updates the program (the read-only database user is kept). "ProfoundAgent.exe uninstall" removes it.
A clinic removed in the dashboard: the program removes itself (Dec 27, remove_later and uninstall_removed below).
Every Windows action goes through `System`, so tests run it on any computer with a stand-in.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

INSTALL_DIR = r"C:\ProgramData\ProfoundAgent"
SERVICE = "ProfoundAgent"
WINSW = "ProfoundAgentService.exe"
OD_DIRS = [r"C:\Program Files (x86)\Open Dental", r"C:\Program Files\Open Dental"]
ELEVATED = "elevated"   # install() handed over to the window with administrator rights (this one just closes)
INSTALL_FILE_SKIP = {"agent.example.json", "agent_database.json", "agent_state.json"}

SERVICE_XML = """<service>
  <id>ProfoundAgent</id>
  <name>Profound Agent</name>
  <description>Connects this clinic's Open Dental to Profound (online booking and GoHighLevel sync).</description>
  <executable>%BASE%\\ProfoundAgent.exe</executable>
  <arguments>run</arguments>
  <workingdirectory>%BASE%</workingdirectory>
  <startmode>Automatic</startmode>
  <delayedAutoStart>false</delayedAutoStart>
  <onfailure action="restart" delay="10 sec"/>
  <onfailure action="restart" delay="30 sec"/>
  <onfailure action="restart" delay="60 sec"/>
  <resetfailure>1 hour</resetfailure>
  <log mode="none"/>
</service>
"""


def mend_service(folder):
    """Dec 30: WinSW's own log (roll-by-size) can end WinSW itself when that file is in use: the program goes on without its
    service, and Windows starts another copy. agent.log has everything, so WinSW keeps none. Read at the next start of the
    service. True when it was changed."""
    path = os.path.join(folder, "ProfoundAgentService.xml")
    try:
        with open(path, encoding="utf-8") as f:
            old = f.read()
        new = re.sub(r'<log mode="roll-by-size">.*?</log>', '<log mode="none"/>', old, flags=re.S)
        if new == old:
            return False
        with open(path, "w", encoding="utf-8") as f:
            f.write(new)
        return True
    except OSError:
        return False


def _end_copies(folder):
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype, k.OpenProcess.argtypes = w.HANDLE, (w.DWORD, w.BOOL, w.DWORD)
    k.CloseHandle.argtypes = (w.HANDLE,)
    k.QueryFullProcessImageNameW.argtypes = (w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD))
    k.GetProcessTimes.argtypes = (w.HANDLE,) + (ctypes.POINTER(w.FILETIME),) * 4
    k.TerminateProcess.argtypes, k.WaitForSingleObject.argtypes = (w.HANDLE, w.UINT), (w.HANDLE, w.DWORD)
    ps = ctypes.WinDLL("psapi")
    ps.EnumProcesses.argtypes = (ctypes.POINTER(w.DWORD), w.DWORD, ctypes.POINTER(w.DWORD))

    def born(h):
        t = [w.FILETIME() for _ in range(4)]
        return (t[0].dwHighDateTime << 32) + t[0].dwLowDateTime if k.GetProcessTimes(h, *map(ctypes.byref, t)) else None

    def opened(pid, rights):
        return k.OpenProcess(rights, False, pid)
    LOOK, END = 0x1000, 0x1000 | 0x0001 | 0x00100000        # query (limited); + terminate, wait
    mine = {os.getpid(), os.getppid()}                        # one file made by PyInstaller is two programs: it and its starter
    since = []
    for pid in mine:
        h = opened(pid, LOOK)
        if h:
            since.append(born(h) or 0)
            k.CloseHandle(h)
    since = min([x for x in since if x], default=0)
    pids, size = (w.DWORD * 8192)(), w.DWORD()
    if not since or not ps.EnumProcesses(pids, ctypes.sizeof(pids), ctypes.byref(size)):
        return 0
    want = re.compile(re.escape(os.path.normcase(os.path.join(os.path.abspath(folder), "ProfoundAgent"))) + r"(\.\d+)?(\.old)?\.exe")
    ended = 0
    for pid in pids[:size.value // ctypes.sizeof(w.DWORD)]:
        h = opened(pid, END) if pid and pid not in mine else None
        if not h:
            continue
        name, n = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
        if k.QueryFullProcessImageNameW(h, 0, name, ctypes.byref(n)) and want.fullmatch(os.path.normcase(name.value)) \
                and (born(h) or since) < since and k.TerminateProcess(h, 1):
            k.WaitForSingleObject(h, 5000)
            ended += 1
        k.CloseHandle(h)
    return ended


class System:
    """The real Windows actions."""
    def is_admin(self):
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        except Exception:
            return False

    def elevate(self, args):
        """Starts this program again with administrator rights (Windows asks the user). True when it started."""
        import ctypes
        params = " ".join(f'"{a}"' for a in args)
        return ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1) > 32

    def run(self, cmd, cwd=None):
        try:
            r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=120,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return r.returncode, (r.stdout or "") + (r.stderr or "")
        except (OSError, subprocess.TimeoutExpired) as e:
            return 1, str(e)

    def run_with_input(self, cmd, text, cwd=None):
        """Like run, with something typed in (a sign-in: never on the command line, where others could see it)."""
        try:
            r = subprocess.run(cmd, cwd=cwd, input=text.encode("utf-8"), capture_output=True, timeout=60,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return r.returncode
        except (OSError, subprocess.TimeoutExpired):
            return 1

    def service_state(self, name):
        """"RUNNING", "STOPPED", ... or "" when the service isn't installed."""
        code, out = self.run(["sc", "query", name])
        if code != 0:
            return ""
        for word in ("RUNNING", "STOPPED", "START_PENDING", "STOP_PENDING"):
            if word in out:
                return word
        return "UNKNOWN"

    def end_copies(self, folder):
        """Ends the programs that run from this folder and were started before this one (also the copy that was moved aside,
        .old.exe): when its service ends the hard way, a program goes on alone, and two at once answer for each other. Never this
        one or the one that started it. How many were ended."""
        try:
            return _end_copies(folder)
        except Exception:
            return 0

    def lock_folder(self, path):
        # administrators (S-1-5-32-544) and the system (S-1-5-18) only: the folder holds the clinic's keys
        return self.run(["icacls", path, "/inheritance:r", "/grant:r", "*S-1-5-32-544:(OI)(CI)F",
                         "*S-1-5-18:(OI)(CI)F"])[0] == 0

    def bundled(self, name):
        """A file packed inside ProfoundAgent.exe by build.cmd (WinSW)."""
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        path = os.path.join(base, name)
        return path if os.path.exists(path) else ""

    def same_file(self, a, b):
        try:
            return os.path.samefile(a, b)
        except OSError:
            return False

    def sleep(self, s):
        time.sleep(s)

    def database_computer(self):
        """The computer Open Dental's database is on, as Open Dental's own settings on this computer say it
        (FreeDentalConfig.xml, else the API Service's / eConnector's OpenDentalWebConfig.xml). "" when unknown."""
        import xml.etree.ElementTree as ET
        for d in OD_DIRS:
            for path in (os.path.join(d, "FreeDentalConfig.xml"),
                         os.path.join(d, "OpenDentalAPIService", "OpenDentalWebConfig.xml"),
                         os.path.join(d, "OpenDentalEConnector", "OpenDentalWebConfig.xml")):
                try:
                    root = ET.parse(path).getroot()
                except (OSError, ET.ParseError):
                    continue
                for el in root.iter():
                    if el.tag.split("}")[-1].lower() == "computername" and (el.text or "").strip():
                        return el.text.strip()
        return ""

    def this_computer(self):
        """Every name and address this computer answers to, lower case."""
        import socket
        names = {"localhost", "127.0.0.1", "::1", "."}
        try:
            host = socket.gethostname()
            names |= {host.lower(), socket.getfqdn().lower()}
            names |= {ip for ip in socket.gethostbyname_ex(host)[2]}
        except OSError:
            pass
        return names

    def read_text(self, path):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except OSError:
            return None


def find_install_file(folder):
    """The install file next to the program: agent.json, or the newest agent*.json (a browser renames a second
    download "agent (1).json")."""
    exact = os.path.join(folder, "agent.json")
    if os.path.exists(exact):
        return exact
    found = [p for p in glob.glob(os.path.join(folder, "agent*.json"))
             if os.path.basename(p).lower() not in INSTALL_FILE_SKIP]
    return max(found, key=os.path.getmtime) if found else ""


def keep_sign_in(system, hidden, which, user, password):
    return system.run_with_input([hidden.exe, "keep-login", which], f"{user}\n{password}\n", cwd=hidden.folder) == 0


class TextFront:
    """Asks in plain text: the tests, the install on another computer, and "install --text". setup_window.py is the
    window everyone else sees; both have the same methods."""
    def __init__(self, say, ask, ask_secret):
        self.say, self.ask, self.ask_secret = say, ask, ask_secret
        self.ending = self.ending_title = ""
        self.undo = lambda: None

    def step(self, name, state, note=""):
        pass

    def about(self, name):
        """What this computer connects: "Open Dental", or "Oryx" (its setup has no Open Dental steps)."""

    def tell(self, text):
        """Something the person has to do outside this window."""
        self.say(text)

    def box(self, text):
        """A person has to sign in to Oryx (its own page, never seen by the setup); "" = done. In plain text: in the small box."""
        if text:
            self.tell(text.replace("Sign in with", "In the small box at the bottom right of the screen, sign in with"))

    def sign_in(self, names, wrong=""):
        if wrong:
            self.say("  " + wrong)
        self.say("Which Open Dental user should Profound work as? One of the users in Open Dental's Setup > Security,")
        self.say("not the MySQL user of the Choose Database window. Leave the password empty if that user has none.")
        if names:
            self.say("  Its users: " + ", ".join(names))
        user = (self.ask("Open Dental user name: ") or "").strip()
        return (user, self.ask_secret("Its password (the letters don't show): ") or "") if user else None

    def database(self, wrong=""):
        if wrong:
            self.say("  " + wrong)
        self.say("")
        self.say("Open Dental's database password is needed once: the MySQL one of its Choose Database window.")
        self.say("Your IT person or Open Dental support knows it. It's used once and never saved or sent.")
        pw = self.ask_secret("Database password: ")
        return ((self.ask("Database user [root]: ") or "root").strip(), pw) if pw else None

    def yes(self, title, text, yes, no):
        self.say(title)
        self.say(text)
        return _yes(self.ask(f"{yes}? (Y/N) [Y]: "))


def _hidden(system, install_dir):
    try:
        import hidden_od
    except ImportError:
        from agent import hidden_od
    return hidden_od.HiddenOD(os.path.join(install_dir, "od"), bundled=system.bundled(hidden_od.EXE))


def kept_user(system, hidden):
    """The Open Dental user kept on this computer; "" when it can't be read."""
    code, out = system.run([hidden.exe, "kept-user"], cwd=hidden.folder)
    try:
        return str(json.loads(out.strip())) if code == 0 else ""
    except ValueError:
        return ""


def ask_open_dental(system, front, hidden, names, wrong=""):
    """The clinic's own Open Dental sign-in, kept encrypted. True when given. A name that isn't one of Open Dental's users
    is asked for again here: Open Dental never sees it."""
    has_password = dict(names)
    names = list(has_password)
    while True:
        got = front.sign_in(names, wrong)
        if not got:
            return False
        user, password = got[0].strip(), got[1]
        real = next((n for n in names if n.lower() == user.lower()), "")
        if names and not real:
            wrong = f'"{user}" isn\'t one of Open Dental\'s users (in Open Dental: Setup > Security).'
        elif not password and has_password.get(real, True):
            wrong = f"{user} has a password in Open Dental: type it."
        elif keep_sign_in(system, hidden, "opendental", real or user, password):
            return True
        else:
            wrong = 'That can\'t be used (it can\'t have the " character in it).'


def ask_database(front, use, wrong="That password didn't work. Check it and try again."):
    """The database administrator's login, tried with use(user, password) until one works: (what use answered, the login)."""
    said = ""
    while True:
        got = front.database(said)
        if not got:
            return None, None
        done = use(*got)
        if done:
            return done, got
        said = wrong


def setup_open_dental(system, say, front, pa, cfg, install_dir, admin=None, refused=False):
    """Step 4. Returns the HiddenOD with a sign-in kept, or None when none was given.
    refused: the sign-in kept here before was one Open Dental didn't accept."""
    hidden = _hidden(system, install_dir)
    if not hidden.bundled:
        say("This copy of the program is missing a part (ProfoundOD). Ask Profound for a new ProfoundAgent.exe.")
        return None
    had = hidden.enabled()
    hidden.end_old_keeper()
    hidden.renew()
    names = pa.open_dental_users(cfg)
    if had:
        user, wrong = kept_user(system, hidden), ""
        if refused:
            wrong = f'Open Dental didn\'t accept the password given before for "{user}".' if user else \
                "Open Dental didn't accept the sign-in given before."
        if user and names and user.lower() not in [n.lower() for n, _has in names]:
            wrong = f'"{user}", given before, isn\'t one of Open Dental\'s users.'
        if wrong or not front.yes(f"Profound signs in to Open Dental as {user}" if user else
                                  "Open Dental's sign-in is already set up here", "Keep using this Open Dental user?",
                                  f"Keep {user}" if user else "Keep it", "Use another one"):
            ask_open_dental(system, front, hidden, names, wrong)
        return hidden
    say("New bookings and changes are put into Open Dental by Open Dental itself, in the background.")
    if not os.path.exists(os.path.join(hidden.folder, "odbridge_login.dat")):
        password = ""
        for user, pw in ([admin] if admin else []) + [(l["user"], l["password"]) for l in pa.open_dental_logins()]:
            password = password or pa.make_open_dental_db_user(cfg, user, pw)
        if not password:
            password, _login = ask_database(front, lambda u, p: pa.make_open_dental_db_user(cfg, u, p))
        if not password or not keep_sign_in(system, hidden, "database", pa.OD_USER, password):
            return None
    if not ask_open_dental(system, front, hidden, names):
        return None
    return hidden


def wait_open_dental(system, say, front, hidden, names, since, tries=60, again=2):
    """After the service started: Open Dental signed in? A sign-in it refuses is asked for again, `again` times at most: each
    is one try on the clinic's own account, and Open Dental locks an account for 5 minutes after 5."""
    problem = os.path.join(hidden.folder, "odbridge_serve.problem")

    def look():
        why = (system.read_text(problem) or "").strip()
        try:
            ready = os.path.getmtime(os.path.join(hidden.folder, "odbridge_serve.txt")) >= since
        except OSError:
            ready = False
        return why or ("ready" if ready else "")
    say("  Opening Open Dental in the background (up to 3 minutes the first time) ...")
    front.step("signin", "working", "Opening Open Dental")
    left = tries
    while left > 0:
        left -= 1
        state = look()
        if state == "ready":
            say("  Open Dental is signed in and ready.")
            front.step("signin", "done")
            return True
        if state == "signin":
            say("  Open Dental didn't open with that user name and password.")
            front.step("signin", "attention", "Not accepted")
            if not again:
                break
            again -= 1
            hidden.forget_problem()                      # the answer about the old one must not count for the new one
            since = time.time()
            if not ask_open_dental(system, front, hidden, names, "Open Dental didn't accept that user name and password."):
                break
            hidden.forget_problem()
            front.step("signin", "working", "Opening Open Dental")
            left = tries
        system.sleep(3)
    front.step("signin", "attention", "Not ready yet")
    say("  Open Dental isn't ready yet. Bookings wait and are added when it is; the dashboard's Clinic computer tab shows")
    say("  it. Check the user name and password in Open Dental, then run this again.")
    return False


def _oryx_window():
    try:
        import oryx_window
    except ImportError:
        from agent import oryx_window
    return oryx_window


def wait_oryx(system, say, front, state_file, tries=600, over=lambda: False):
    """After the service started: Oryx signed in? With a sign-in kept from before that happens by itself; otherwise the small box
    is open and a person signs in there (never here: the setup doesn't see that password). 10 minutes at most."""
    front.step("signin", "working", "Opening Oryx")
    told = False
    for _ in range(tries):
        if over():
            return False
        state = (system.read_text(state_file) or "").split(" ")[0]
        if state == "in":
            say("  Oryx is signed in and ready.")
            if told:
                front.box("")
            front.step("signin", "done")
            return True
        if state == "box" and not told:
            told = True
            front.step("signin", "working", "Waiting for you")
            front.box("Sign in with the clinic's Oryx username and password. They stay on this computer, so it's only needed once.")
        system.sleep(1)
    front.step("signin", "attention", "Not signed in yet")
    front.box("")
    say("  Oryx isn't signed in yet. The small box stays at the bottom right until somebody does.")
    return False


def put(src, dst):
    """A program's file in its place. Windows doesn't let a program that still runs be overwritten, but it can be renamed: the old
    one is moved aside then (the new program clears it away when it starts), as its own update does."""
    shutil.copyfile(src, dst + ".new")
    try:
        os.replace(dst + ".new", dst)
    except PermissionError:
        root, ext = os.path.splitext(dst)
        old = root + ".old" + ext
        if os.path.exists(old):
            try:
                os.remove(old)
            except OSError:                      # that one is still running as well
                old = f"{root}.{int(time.time())}.old{ext}"
        os.replace(dst, old)
        os.replace(dst + ".new", dst)


def install(src_dir, system=None, say=print, ask=input, ask_secret=None, pa=None, install_dir=INSTALL_DIR,
            wait_seconds=60, here=False, front=None):
    """Returns True when the agent is installed, running and reached Profound's server. Whatever goes wrong: what ran before
    runs again."""
    import getpass
    ask_secret = ask_secret or getpass.getpass
    front = front or TextFront(say, ask, ask_secret)
    try:
        return _install(src_dir, system or System(), say, ask, ask_secret, pa, install_dir, wait_seconds, here, front)
    except Exception:
        try:
            front.undo()
        except Exception:
            pass
        raise


def _install(src_dir, system, say, ask, ask_secret, pa, install_dir, wait_seconds, here, front):
    if pa is None:
        import profound_agent as pa
    say = front.say
    if not system.is_admin():
        if system.elevate(["install", "--from", src_dir] + (["--here"] if here else [])):
            return ELEVATED                      # the window with administrator rights does the rest
        say("Windows didn't give administrator rights. Right-click ProfoundAgent.exe > Run as administrator.")
        return False
    say("Profound Agent - installing")
    say("")
    # a removal that waited for the next start of Windows is about the program before this one
    system.run(["schtasks", "/delete", "/tn", REMOVAL_TASK, "/f"])

    front.step("copy", "working")
    refused = (system.read_text(os.path.join(install_dir, "od", "odbridge_serve.problem")) or "").strip() == "signin"

    # 1. the install file
    src_file = find_install_file(src_dir)
    if not src_file and os.path.exists(os.path.join(install_dir, "agent.json")):
        src_file = os.path.join(install_dir, "agent.json")   # already installed here: just a newer program
    if not src_file:
        say("The install file isn't next to this program.")
        say("If you opened it from inside the downloaded folder: close this, right-click the folder, choose")
        say("Extract All, and double-click ProfoundAgent in the extracted folder.")
        return False
    try:
        with open(src_file, encoding="utf-8") as f:
            data = json.load(f)
        oryx = str(data.get("pms") or "").strip().lower() == "oryx"
        missing = [k for k in pa.REQUIRED + (("office",) if oryx else ()) if not str(data.get(k) or "").strip()]
    except (OSError, ValueError):
        data, missing, oryx = {}, ["(the file can't be read)"], False
    if missing:
        say("The install file looks damaged. Download it again from the Profound dashboard.")
        return False
    say(f"  Install file found for clinic {str(data['clinic']).upper()}.")

    # Dec 20: only on the computer holding Open Dental's data (the one that's on whenever Open Dental works)
    if oryx:
        front.about("Oryx")
    where = "" if oryx else system.database_computer()       # Oryx is on the internet: any computer that stays on
    if where and not here and where.strip().lower() not in system.this_computer() \
            and where.split(".")[0].lower() not in {n.split(".")[0] for n in system.this_computer()}:
        return elsewhere(where, src_file, say, front)

    # 2. stop an older copy, then put the program and the file in place
    winsw = os.path.join(install_dir, WINSW)
    if system.service_state(SERVICE):
        front.undo = lambda: system.run([winsw, "start"], cwd=install_dir)     # stopped halfway: what ran before runs again
        system.run([winsw, "stop"], cwd=install_dir)
        for _ in range(90):                      # it closes the hidden Open Dental properly first
            if system.service_state(SERVICE) in ("STOPPED", ""):
                break
            system.sleep(1)
    system.end_copies(install_dir)               # one that lost its service isn't stopped with it
    os.makedirs(install_dir, exist_ok=True)
    exe = sys.executable if getattr(sys, "frozen", False) else ""
    if exe and not system.same_file(exe, os.path.join(install_dir, "ProfoundAgent.exe")):
        put(exe, os.path.join(install_dir, "ProfoundAgent.exe"))
    target = os.path.join(install_dir, "agent.json")
    old = {}
    if os.path.exists(target):
        try:
            with open(target, encoding="utf-8") as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = {}
    if not str((data.get("database") or {}).get("user") or "").strip() and (old.get("database") or {}).get("user"):
        data["database"] = old["database"]       # an update keeps the read-only database user
    with open(target, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    if not system.same_file(src_file, target):
        try:
            os.remove(src_file)                  # the copy in Downloads holds the clinic's keys: not left behind
        except OSError:
            pass
    winsw_src = system.bundled("WinSW-x64.exe")
    if winsw_src:
        put(winsw_src, winsw)
    if not os.path.exists(winsw):
        say("This copy of the program is missing a part (WinSW). Ask Profound for a new ProfoundAgent.exe.")
        return False
    system.lock_folder(install_dir)
    say("  Program copied to " + install_dir + " (administrators only).")
    front.step("copy", "done")
    if not oryx:
        front.step("data", "working")

    with open(os.path.join(install_dir, "ProfoundAgentService.xml"), "w", encoding="utf-8") as f:
        f.write(SERVICE_XML.replace("Open Dental", "Oryx") if oryx else SERVICE_XML)

    # 3. the read-only database user
    def not_finished(*lines):
        front.undo()                             # the program that was running before goes on as it was
        for line in lines:
            say(line)
        return False
    cfg = pa.load_config(target)
    admin = hidden = None
    if oryx:                                     # its window's files, and Microsoft's Edge part it needs
        ow, state_file = _oryx_window(), os.path.join(install_dir, "oryx.state")
        window = ow.OryxWindow(cfg["office"], folder=ow.home(), bundled=system.bundled)
        for left in (4, 3, 2, 1, 0):
            try:
                if not window.prepare():
                    return not_finished("This copy of the program is missing a part (the Oryx window). Ask Profound for a new ProfoundAgent.exe.")
                break
            except OSError:                      # the window before this one is still closing
                if not left:
                    return not_finished("The Oryx window from before is still open. Restart this computer, then open this program again.")
                system.sleep(3)
        if system.run([window.command[0], "runtime"])[0] == 3:
            return not_finished("This computer doesn't have Microsoft Edge WebView2, which the program needs to open Oryx.",
                                "Install Microsoft's \"Evergreen WebView2 Runtime\" (free, from microsoft.com), then open this program again.")
        try:
            os.remove(state_file)                # what the program before this one said doesn't count
        except OSError:
            pass
    result = "" if oryx else pa.auto_setup_database(cfg, warn=False)   # the plain-words question below says it, not the log
    if result == "needs a hand":
        done, admin = ask_database(front, lambda u, p: pa.setup_database(cfg, u, p, save=True, quiet=True))
        if not done:
            return not_finished("The setup isn't finished: Open Dental's database password is needed.",
                                "Your IT person or Open Dental support has it. Then open this program again.")
    if not oryx:
        say("  Read-only access to Open Dental's database is set up.")
        front.step("data", "done")

    # 4. the clinic's own Open Dental sign-in: Open Dental itself does the writes. There's no other way (Patrice, Dec 22)
    if not oryx:
        front.step("signin", "working")
        hidden = setup_open_dental(system, say, front, pa, cfg, install_dir, admin, refused)
    admin = None
    if not hidden and not oryx:
        return not_finished("The setup isn't finished: Profound has to sign in to Open Dental.",
                            "Open this program again when you have an Open Dental user and its password.")
    front.step("server", "working")
    started = time.time() - 2

    # 5. the Windows service
    if not system.service_state(SERVICE):
        code, out = system.run([winsw, "install"], cwd=install_dir)
        if code != 0:
            say("The Windows service couldn't be installed: " + out.strip()[:200])
            return False
    # Dec 15: an existing service kept "Delayed Start" after WinSW's refresh, and a delayed start didn't happen
    # after a restart. Windows itself is told: start with Windows, no delay.
    system.run(["sc.exe", "config", SERVICE, "start=", "auto"])
    system.run(["sc.exe", "config", SERVICE, "depend=", "/"])   # an older install waited for Open Dental's API Service
    system.run([winsw, "start"], cwd=install_dir)

    # 6. did it reach Profound? Oryx: beside it, the box is already open, and with slow internet this can take minutes
    agent, found = pa.Agent(cfg), {}

    def reach():
        until = time.time() + wait_seconds + 30
        for _ in range(max(1, wait_seconds)):
            if system.service_state(SERVICE) == "RUNNING":
                try:
                    found["code"] = agent.hello()[0]
                    if found["code"] in (200, 401):
                        break
                except Exception:
                    pass
            if time.time() > until:
                break
            system.sleep(1)
        ok = found.get("code") == 200
        if found.get("code") != 401:
            front.step("server", "done" if ok else "attention", "" if ok else "Still trying")
    looking = threading.Thread(target=reach, name="reach", daemon=True)
    looking.start()
    signed_in = False
    if oryx:
        signed_in = wait_oryx(system, say, front, state_file, over=lambda: found.get("code") == 401)
    looking.join()
    if found.get("code") == 401:
        say("Profound's server refused this install file (it was replaced on the dashboard?).")
        say("Download it again from the Clinic computer tab and run this again.")
        return False
    reached = found.get("code") == 200
    front.undo = lambda: None                    # the new one runs: closing the window now stops nothing
    if not oryx:
        signed_in = wait_open_dental(system, say, front, hidden, pa.open_dental_users(cfg), started)
    say("")
    if reached:
        say("Done. The Profound program is running on this computer and starts by itself with Windows.")
        say("The dashboard's Clinic computer tab shows it as Connected within a minute.")
        front.ending_title = "All set" if signed_in else "Almost done"
        front.ending = ("Profound is connected, but nobody has signed in to Oryx yet. Please sign in to Oryx in the small box at the bottom "
                        "right of the screen; it stays there until somebody does." if oryx and not signed_in else
                        "Profound is connected and starts by itself with Windows. You can close this window." if signed_in
                        else "Profound is connected, but Open Dental isn't signed in yet. New bookings wait until it is.\n\nCheck the user name and password in Open Dental, then open this program again.")
    else:
        say("Installed, but it hasn't reached Profound's server yet. Check this computer's internet connection;")
        say("it keeps trying by itself. If the dashboard doesn't show Connected in a few minutes, tell Profound.")
        front.ending_title = "Almost done"
        front.ending = ("Profound is installed" + ((" and signed in to Oryx" if oryx else " and signed in to Open Dental") if signed_in else "")
                        + ". It couldn't reach Profound's server yet, but it keeps trying by itself. You can close this window.\n\n"
                        "If Profound says this computer still isn't connected in a few minutes, check its internet connection.")
    return reached


# ── Dec 20: the program belongs on the computer holding Open Dental's data ────────────────────────────────────────────
def _yes(answer):
    return str(answer or "").strip().lower() in ("", "y", "yes")


def elsewhere(where, src_file, say, front):
    """This isn't the computer with Open Dental's data: how to open the setup there. (It can't be done from here: the clinic
    signs in to Open Dental on the computer that will keep that sign-in.)"""
    folder = os.path.basename(os.path.dirname(os.path.abspath(src_file)))
    say("")
    say(f"Open Dental's data is on the computer named {where}.")
    say("The Profound program has to be installed on that computer: it's the one that's on whenever Open Dental works.")
    say("")
    say(f"  1. Copy this whole folder ({folder}) to {where}, with a USB stick or a shared folder.")
    say(f"  2. On {where}, open the copied folder and double-click the Profound program.")
    say("  3. Then delete the folder from this computer and from the USB stick: it holds the clinic's connection")
    say("     details.")
    front.ending_title = f"Open this on {where}"
    front.ending = (f"Open Dental's data is on the computer named {where}, so Profound has to be installed there.\n\n"
                    f"1. Copy this whole folder ({folder}) to {where}, with a USB stick or a shared folder.\n\n"
                    f"2. On {where}, open the copied folder and double-click the Profound program.\n\n"
                    f"3. Then delete the folder from this computer and from the USB stick: it holds the clinic's connection details.")
    return False


def uninstall(system=None, say=print, install_dir=INSTALL_DIR):
    system = system or System()
    if not system.is_admin():
        if system.elevate(["uninstall"]):
            return ELEVATED
        say("Windows didn't give administrator rights. Right-click > Run as administrator.")
        return False
    winsw = os.path.join(install_dir, WINSW)
    if system.service_state(SERVICE):
        system.run([winsw, "stop"], cwd=install_dir)
        system.run([winsw, "uninstall"], cwd=install_dir)
    system.end_copies(install_dir)
    if os.path.isdir(os.path.join(install_dir, "od")):
        try:
            import hidden_od
        except ImportError:
            from agent import hidden_od
        hidden_od.HiddenOD(os.path.join(install_dir, "od")).end_old_keeper()   # the hidden Open Dental closes first
    shutil.rmtree(install_dir, ignore_errors=True)
    try:
        import notice
    except ImportError:
        from agent import notice
    notice.remove()                              # the message on the screen
    if _oryx_window().remove() is False:         # the Oryx window, and the clinic's sign-ins it kept
        say("The Profound program was removed, but the saved Oryx sign-in is still on this computer. Restart Windows and do this again.")
        return False
    say("The Profound program was removed from this computer.")
    return True


# ── The clinic was removed in the dashboard: the program takes itself off (Dec 27) ───────────────────────────────────────
# A running service can't delete itself, and what it starts is ended with it. So a copy of the program does it, started by
# Windows' own task scheduler: at once, and again at every start of Windows until it worked. That task and the copy delete
# themselves at the end. The task carries the fingerprint of the token of the program it's for: a program installed since
# then (another clinic, or this one added again) has another token and is never touched.

REMOVAL_TASK = "Profound Agent Removal"
REMOVAL_DIR = os.path.join(os.environ.get("ProgramFiles") or r"C:\Program Files", "Profound Agent Removal")   # only administrators can write there

TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Removes the Profound program of a clinic that was removed. Deletes itself afterwards.</Description></RegistrationInfo>
  <Triggers><BootTrigger><Enabled>true</Enabled></BootTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <ExecutionTimeLimit>PT30M</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author"><Exec><Command>{cmd}</Command><Arguments>{args}</Arguments><WorkingDirectory>{cwd}</WorkingDirectory></Exec></Actions>
</Task>
"""


def fingerprint(token):
    """The same as the server's agent_removal.fingerprint."""
    import hashlib
    return hashlib.sha256(str(token or "").strip().encode()).hexdigest()


def _sha_file(path):
    import hashlib
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def remove_later(token, exe=None, system=None, folder=None):
    """Called by the running program itself. True when Windows took the task over; this program is then stopped by it."""
    from xml.sax.saxutils import escape
    system, exe, folder = system or System(), exe or sys.executable, folder or REMOVAL_DIR
    if os.path.lexists(folder):
        shutil.rmtree(folder)
    os.mkdir(folder)                             # never a folder somebody else made
    if not system.lock_folder(folder):
        return False
    copy = os.path.join(folder, "ProfoundAgent.exe")
    shutil.copyfile(exe, copy)
    if _sha_file(copy) != _sha_file(exe):
        return False
    windows = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32")
    # only when it says it's finished (0) do the copy and the task go; otherwise the next start of Windows tries again. The
    # task goes last: switched off in between, the next start finds no copy and only deletes the task
    line = (f'/d /s /c "(if exist "{copy}" "{copy}" uninstall --removed {fingerprint(token)}) '
            f'&& (ping -n 3 127.0.0.1 >nul & rd /s /q "{folder}" & schtasks /delete /tn "{REMOVAL_TASK}" /f)"')
    xml = os.path.join(folder, "task.xml")
    with open(xml, "w", encoding="utf-16") as f:
        f.write(TASK_XML.format(cmd=escape(os.path.join(windows, "cmd.exe")), args=escape(line), cwd=escape(windows)))
    if system.run(["schtasks", "/create", "/tn", REMOVAL_TASK, "/xml", xml, "/f"])[0] != 0:
        return False
    return system.run(["schtasks", "/run", "/tn", REMOVAL_TASK])[0] == 0


def _tell_removed(cfg):
    """The dashboard's "Removed clinics" list. When it can't be told, it sees that the computer has gone silent."""
    import requests
    for wait in (0, 5, 20):
        time.sleep(wait)
        try:
            r = requests.post(f"{cfg['server'].rstrip('/')}/c/{cfg['clinic']}/agent/removed", json={}, timeout=20,
                              headers={"X-Agent-Token": cfg["agent_token"]})
            if r.status_code == 200:
                return True
        except requests.RequestException:
            pass
    return False


def uninstall_removed(mark, system=None, install_dir=INSTALL_DIR, tell=_tell_removed, tries=30):
    """The task's part. True = finished (removed, or there's nothing of that clinic here): don't come back."""
    system = system or System()
    if not system.is_admin() or not mark:
        return False
    settings = os.path.join(install_dir, "agent.json")
    if not os.path.exists(settings):
        return True                              # it goes last: nothing of it is left here
    try:
        with open(settings, encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return False
    if fingerprint(cfg.get("agent_token")) != mark:
        return True                              # another program was installed since: it stays
    winsw = os.path.join(install_dir, WINSW)
    for n in range(tries):
        state = system.service_state(SERVICE)
        if not state:
            break
        if state != "STOPPED":
            system.run([winsw, "stop"], cwd=install_dir)
        system.run([winsw, "uninstall"] if n < 5 else ["sc", "delete", SERVICE], cwd=install_dir)
        if not system.service_state(SERVICE):
            break
        system.sleep(2)
    else:
        return False
    system.end_copies(install_dir)
    try:
        import hidden_od
        import notice
    except ImportError:
        from agent import hidden_od, notice
    if os.path.isdir(os.path.join(install_dir, "od")):
        hidden_od.HiddenOD(os.path.join(install_dir, "od")).end_old_keeper()   # the hidden Open Dental closes first
    notice.remove()                              # the message on the screen
    if _oryx_window().remove() is False:         # the Oryx window, and the clinic's sign-ins it kept
        return False                             # still in use: the next start of Windows goes on
    for _ in range(tries):                       # a file can stay in use for a moment
        for name in os.listdir(install_dir):
            path = os.path.join(install_dir, name)
            if name == "agent.json":
                continue
            if os.path.isdir(path) and not os.path.islink(path):
                shutil.rmtree(path, ignore_errors=True)
            else:
                try:
                    os.remove(path)
                except OSError:
                    pass
        if os.listdir(install_dir) == ["agent.json"]:
            break
        system.sleep(2)
    else:
        return False                             # the settings are still there: the next start of Windows goes on
    shutil.rmtree(install_dir, ignore_errors=True)
    if os.path.exists(settings):
        return False
    tell(cfg)
    return True
