"""The Profound Agent's installer (Dec 15): the clinic double-clicks ProfoundAgent.exe with the install file
(agent.json, downloaded from the dashboard's Clinic computer tab) next to it, and it all happens by itself:

  1. asks Windows for administrator rights (the usual "Do you want to allow..." box)
  2. finds the install file next to the program (agent.json, or "agent (1).json" if the browser renamed it)
  3. copies the program and the file to C:\\ProgramData\\ProfoundAgent, readable by administrators only
  4. fixes Open Dental's API Service when its settings file is missing (the cause found on Dec 14)
  5. makes the read-only database user with Open Dental's own login; only if that can't be read, asks once for the
     database password (typed hidden, used once, never saved or sent)
  5b. asks for the clinic's own Open Dental user name and password (Dec 22): with it Open Dental itself does the writes,
     on a desktop nobody sees, and its API isn't needed for them. Kept encrypted on this computer only. Enter skips it
  6. installs the Windows service (starts with Windows, restarts itself, nobody needs to be signed in) and starts it
  7. checks it reached Profound's server, and says in plain words what's done and what isn't

Running it again updates the program (the read-only database user is kept). "ProfoundAgent.exe uninstall" removes it.
Every Windows action goes through `System`, so tests run it on any computer with a stand-in.
"""
import glob
import json
import ntpath
import os
import shutil
import subprocess
import sys
import time

INSTALL_DIR = r"C:\ProgramData\ProfoundAgent"
SERVICE = "ProfoundAgent"
WINSW = "ProfoundAgentService.exe"
API_SERVICE = "OpenDentalAPIService"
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
{depend}  <onfailure action="restart" delay="10 sec"/>
  <onfailure action="restart" delay="30 sec"/>
  <onfailure action="restart" delay="60 sec"/>
  <resetfailure>1 hour</resetfailure>
  <log mode="roll-by-size">
    <sizeThreshold>1024</sizeThreshold>
    <keepFiles>3</keepFiles>
  </log>
</service>
"""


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

    def restart_service(self, name):
        return self.run(["powershell", "-NoProfile", "-Command", f"Restart-Service {name} -Force"])[0] == 0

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

    def copy_to(self, src, dest):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copyfile(src, dest)

    def write_text(self, path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)

    def read_text(self, path):
        try:
            with open(path, encoding="utf-8") as f:
                return f.read()
        except OSError:
            return None

    def remove_tree(self, path):
        shutil.rmtree(path, ignore_errors=True)


def find_install_file(folder):
    """The install file next to the program: agent.json, or the newest agent*.json (a browser renames a second
    download "agent (1).json")."""
    exact = os.path.join(folder, "agent.json")
    if os.path.exists(exact):
        return exact
    found = [p for p in glob.glob(os.path.join(folder, "agent*.json"))
             if os.path.basename(p).lower() not in INSTALL_FILE_SKIP]
    return max(found, key=os.path.getmtime) if found else ""


def api_service_dir():
    for d in OD_DIRS:
        p = os.path.join(d, "OpenDentalAPIService")
        if os.path.isdir(p):
            return p
    return ""


def fix_api_service(system, say, api_dir=None, econnector_dir=None):
    """Open Dental's API Service without its settings file shows 'Running' but never answers (Dec 14). Copies the
    eConnector's file there and restarts it. Returns "ok", "fixed", "missing" (not installed) or "broken"."""
    api_dir = api_service_dir() if api_dir is None else api_dir
    if not api_dir or not system.service_state(API_SERVICE):
        return "missing"
    cfg = os.path.join(api_dir, "OpenDentalWebConfig.xml")
    if os.path.exists(cfg):
        if system.service_state(API_SERVICE) != "RUNNING":
            system.restart_service(API_SERVICE)
        return "ok"
    econ = econnector_dir or os.path.join(os.path.dirname(api_dir), "OpenDentalEConnector")
    src = os.path.join(econ, "OpenDentalWebConfig.xml")
    if not os.path.exists(src):
        return "broken"
    shutil.copyfile(src, cfg)
    system.restart_service(API_SERVICE)
    say("  Fixed Open Dental's API Service (its settings file was missing).")
    return "fixed"


def keep_sign_in(system, hidden, which, user, password):
    return system.run_with_input([hidden.exe, "keep-login", which], f"{user}\n{password}\n", cwd=hidden.folder) == 0


def ask_open_dental(system, say, ask, ask_secret, hidden):
    """The clinic's own Open Dental sign-in, kept encrypted. True when given."""
    for _ in range(3):
        user = (ask("Open Dental user name (or just press Enter to skip): ") or "").strip()
        if not user:
            return False
        if keep_sign_in(system, hidden, "opendental", user, ask_secret("Its password (the letters don't show): ") or ""):
            return True
        say('  That can\'t be used (it can\'t have the " character in it). Try again.')
    return False


def setup_open_dental(system, say, ask, ask_secret, pa, cfg, install_dir, admin=None):
    """Step 5b. Returns the HiddenOD when Open Dental will do the writes itself, else None (its API Service, as before)."""
    try:
        import hidden_od
    except ImportError:
        from agent import hidden_od
    hidden = hidden_od.HiddenOD(os.path.join(install_dir, "od"), bundled=system.bundled(hidden_od.EXE))
    if not hidden.bundled:
        return None
    had = hidden.enabled()
    say("")
    if had:
        if str(ask("Open Dental's sign-in is already set up here. Change it? (Y/N) [N]: ") or "").strip().lower() in ("y", "yes"):
            hidden.end_old_keeper()
            hidden.renew()
            ask_open_dental(system, say, ask, ask_secret, hidden)
        return hidden
    say("New bookings and changes are put into Open Dental by Open Dental itself, in the background.")
    say("For that it signs in with one of this clinic's own Open Dental users. The user name and password are kept")
    say("encrypted on this computer only and never sent anywhere.")
    hidden.renew()
    if not ask_open_dental(system, say, ask, ask_secret, hidden):
        say("  Skipped: Open Dental's API Service is used for the changes, as before. Run this again to set it up.")
        return None
    password = ""
    for user, pw in ([admin] if admin else []) + [(l["user"], l["password"]) for l in pa.open_dental_logins()]:
        password = password or pa.make_open_dental_db_user(cfg, user, pw)
    for _ in range(3):
        if password:
            break
        say("Open Dental's database password is needed once more, for this only. It's never saved or sent.")
        pw = ask_secret("Database password (or just press Enter to skip): ")
        if not pw:
            break
        password = pa.make_open_dental_db_user(cfg, (ask("Database user [root]: ") or "root").strip(), pw)
        if not password:
            say("  That didn't work. Check the password and try again.")
    if not password or not keep_sign_in(system, hidden, "database", pa.OD_USER, password):
        for name in hidden_od.SIGN_INS:                  # half set up would be neither one way nor the other
            hidden_od._remove(os.path.join(hidden.folder, name))
        say("  Not set up: Open Dental's API Service is used for the changes, as before. Run this again to try again.")
        return None
    say("  Kept.")
    return hidden


def wait_open_dental(system, say, ask, ask_secret, hidden, since, tries=60):
    """After the service started: Open Dental signed in? A sign-in it refuses is asked for once more, not more often (Open
    Dental locks an account after a few wrong passwords)."""
    def look():
        why = (system.read_text(os.path.join(hidden.folder, "odbridge_serve.problem")) or "").strip()
        try:
            ready = os.path.getmtime(os.path.join(hidden.folder, "odbridge_serve.txt")) >= since
        except OSError:
            ready = False
        return "ready" if ready and not why else why
    say("  Opening Open Dental in the background (up to 3 minutes the first time) ...")
    again = 1
    for _ in range(tries):
        state = look()
        if state == "ready":
            say("  Open Dental is signed in and ready.")
            return True
        if state == "signin":
            say("  Open Dental didn't open with that user name and password.")
            if not again:
                break
            again -= 1
            since = time.time()
            if not ask_open_dental(system, say, ask, ask_secret, hidden):
                break
            for _ in range(20):                          # it notices the new one by itself within seconds
                if look() != "signin":
                    break
                system.sleep(1)
        system.sleep(3)
    say("  Open Dental isn't ready yet. Bookings wait and are added when it is; the dashboard's Clinic computer tab shows")
    say("  it. If it stays that way, check the user name and password in Open Dental, then run this again.")
    return False


def install(src_dir, system=None, say=print, ask=input, ask_secret=None, pa=None, install_dir=INSTALL_DIR,
            wait_seconds=60, here=False, unattended=False):
    """Returns True when the agent is installed, running and reached Profound's server."""
    import getpass
    system = system or System()
    ask_secret = ask_secret or getpass.getpass
    if pa is None:
        import profound_agent as pa
    if unattended:                               # run on the database's computer by another computer's installer
        ask, ask_secret = (lambda q: ""), (lambda q: "")
    if not system.is_admin():
        if system.elevate(["install", "--from", src_dir] + (["--here"] if here else [])):
            return ELEVATED                      # the window with administrator rights does the rest
        say("Windows didn't give administrator rights. Right-click ProfoundAgent.exe > Run as administrator.")
        return False
    say("Profound Agent - installing")
    say("")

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
        missing = [k for k in pa.REQUIRED if not str(data.get(k) or "").strip()]
    except (OSError, ValueError):
        data, missing = {}, ["(the file can't be read)"]
    if missing:
        say("The install file looks damaged. Download it again from the Profound dashboard.")
        return False
    say(f"  Install file found for clinic {str(data['clinic']).upper()}.")

    # Dec 20: only on the computer holding Open Dental's data (the one that's on whenever Open Dental works)
    where = system.database_computer()
    if where and not here and where.strip().lower() not in system.this_computer() \
            and where.split(".")[0].lower() not in {n.split(".")[0] for n in system.this_computer()}:
        return elsewhere(where, src_file, data, system, say, ask, ask_secret)

    # 2. stop an older copy, then put the program and the file in place
    winsw = os.path.join(install_dir, WINSW)
    if system.service_state(SERVICE):
        system.run([winsw, "stop"], cwd=install_dir)
        for _ in range(20):
            if system.service_state(SERVICE) in ("STOPPED", ""):
                break
            system.sleep(1)
    os.makedirs(install_dir, exist_ok=True)
    exe = sys.executable if getattr(sys, "frozen", False) else ""
    if exe and not system.same_file(exe, os.path.join(install_dir, "ProfoundAgent.exe")):
        shutil.copyfile(exe, os.path.join(install_dir, "ProfoundAgent.exe"))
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
        shutil.copyfile(winsw_src, winsw)
    if not os.path.exists(winsw):
        say("This copy of the program is missing a part (WinSW). Ask Profound for a new ProfoundAgent.exe.")
        return False
    system.lock_folder(install_dir)
    say("  Program copied to " + install_dir + " (administrators only).")

    # 3. Open Dental's API Service
    api = fix_api_service(system, say)
    if api == "missing":
        say("  NOTE: Open Dental's API Service isn't installed on this computer. Profound will help set it up")
        say("        (Open Dental: Setup > Advanced Setup > API, and Tools > Service Manager).")
    elif api == "broken":
        say("  NOTE: Open Dental's API Service has no settings file and none could be copied. Tell Profound.")
    else:
        say("  Open Dental's API Service is ready.")
    with open(os.path.join(install_dir, "ProfoundAgentService.xml"), "w", encoding="utf-8") as f:
        f.write(SERVICE_XML.format(depend="  <depend>OpenDentalAPIService</depend>\n" if api != "missing" else ""))

    # 4. the read-only database user
    cfg = pa.load_config(target)
    admin = None
    result = pa.auto_setup_database(cfg, warn=False)   # the plain-words question below says it, not the log
    if result == "needs a hand":
        say("")
        say("Open Dental's database has a password, so it's needed once to let the program READ appointments.")
        say("Your IT person or Open Dental support knows it. It's used once and never saved or sent.")
        for _ in range(3):
            pw = ask_secret("Database password (or just press Enter to skip): ")
            if not pw:
                say("  Skipped: the program works, but can't read Open Dental while its API Service is down.")
                break
            user = (ask("Database user [root]: ") or "root").strip()
            if pa.setup_database(cfg, user, pw, save=True, quiet=True):
                result, admin = "made", (user, pw)
                break
            say("  That didn't work. Check the password and try again.")
    if result in ("made", "ready"):
        say("  Read-only access to Open Dental's database is set up.")

    # 5b. the clinic's own Open Dental sign-in: Open Dental itself does the writes
    hidden = None if unattended else setup_open_dental(system, say, ask, ask_secret, pa, cfg, install_dir, admin)
    admin = None
    started = time.time() - 2

    # 5. the Windows service
    if not system.service_state(SERVICE):
        code, out = system.run([winsw, "install"], cwd=install_dir)
        if code != 0:
            say("The Windows service couldn't be installed: " + out.strip()[:200])
            return False
    else:
        system.run([winsw, "refresh"], cwd=install_dir)   # an update: the service takes the new settings
    # Dec 15: an existing service kept "Delayed Start" after WinSW's refresh, and a delayed start didn't happen
    # after a restart. Windows itself is told: start with Windows, no delay.
    system.run(["sc.exe", "config", SERVICE, "start=", "auto"])
    system.run([winsw, "start"], cwd=install_dir)

    # 6. did it reach Profound?
    agent = pa.Agent(cfg)
    reached = False
    for _ in range(max(1, wait_seconds // 5)):
        if system.service_state(SERVICE) == "RUNNING":
            try:
                code, _body = agent.hello()
                if code == 200:
                    reached = True
                    break
                if code == 401:
                    say("Profound's server refused this install file (it was replaced on the dashboard?).")
                    say("Download it again from the Clinic computer tab and run this again.")
                    return False
            except Exception:
                pass
        system.sleep(5)
    if hidden:
        wait_open_dental(system, say, ask, ask_secret, hidden, started)
    elif unattended:
        say("  To let Open Dental itself do the changes, open the Profound program on this computer once and give")
        say("  the clinic's Open Dental user name and password.")
    say("")
    if reached:
        say("Done. The Profound program is running on this computer and starts by itself with Windows.")
        say("The dashboard's Clinic computer tab shows it as Connected within a minute.")
    else:
        say("Installed, but it hasn't reached Profound's server yet. Check this computer's internet connection;")
        say("it keeps trying by itself. If the dashboard doesn't show Connected in a few minutes, tell Profound.")
    return reached


# ── Dec 20: the program belongs on the computer holding Open Dental's data ────────────────────────────────────────────
SETUP_DIR = r"C:\ProgramData\ProfoundAgentSetup"   # on the other computer, only while it installs
SETUP_SERVICE = "ProfoundAgentSetup"
SETUP_XML = """<service>
  <id>ProfoundAgentSetup</id>
  <name>Profound Agent setup</name>
  <description>Installs the Profound program on this computer (started from another computer, then removed).</description>
  <executable>%BASE%\\ProfoundAgent.exe</executable>
  <arguments>install --from "%BASE%" --unattended</arguments>
  <workingdirectory>%BASE%</workingdirectory>
  <startmode>Manual</startmode>
</service>
"""


def _yes(answer):
    return str(answer or "").strip().lower() in ("", "y", "yes")


def elsewhere(where, src_file, data, system, say, ask, ask_secret):
    """This isn't the computer with Open Dental's data. Offers to install it there from here; else plain steps."""
    say("")
    say(f"Open Dental's data is on the computer named {where}.")
    say("The Profound program has to be installed on that computer: it's the one that's on whenever Open Dental")
    say("works, so the program never misses a change.")
    say("")
    if _yes(ask(f"Install it on {where} for you, from here? (Y/N) [Y]: ")):
        if install_remote(where, src_file, system, say, ask, ask_secret):
            return True
        say("")
        say(f"It wasn't installed on {where} from here.")
    folder = os.path.dirname(os.path.abspath(src_file))
    say("")
    say("To install it yourself:")
    say(f"  1. Copy this whole folder ({os.path.basename(folder)}) to {where}, with a USB stick or a shared folder.")
    say(f"  2. On {where}, open the copied folder and double-click the Profound program.")
    say("  3. Then delete the folder from this computer and from the USB stick: it holds the clinic's connection")
    say("     details.")
    return False


def install_remote(where, src_file, system, say, ask, ask_secret, waits=36):
    """Copies the program and the install file to `where` over the office network and has Windows there install it
    (a one-time service that runs the installer, then is removed). Needs an administrator login for `where`, asked
    here, used for this only and never saved. False (plainly said) when Windows doesn't allow it."""
    exe = sys.executable if getattr(sys, "frozen", False) else ""
    winsw = system.bundled("WinSW-x64.exe")
    if not exe or not winsw:
        say("  This copy of the program can't install on another computer.")
        return False
    say(f"An administrator login for {where} is needed once. It's used only for this and never saved.")
    user = (ask(f"User name on {where} [Administrator]: ") or "Administrator").strip()
    if "\\" not in user and "@" not in user:
        user = f"{where}\\{user}"
    password = ask_secret("Password (the letters don't show): ")
    share = f"\\\\{where}\\C$"
    remote = share + SETUP_DIR[2:]
    code, _out = system.run(["net", "use", share, password, f"/user:{user}"])
    password = None
    if code != 0:
        say(f"  {where} didn't accept that login, or it doesn't allow this from the network.")
        return False
    try:
        say(f"  Copying the program to {where} ...")
        system.remove_tree(remote)
        system.copy_to(exe, ntpath.join(remote, "ProfoundAgent.exe"))
        system.copy_to(src_file, ntpath.join(remote, "agent.json"))
        system.copy_to(winsw, ntpath.join(remote, "ProfoundSetup.exe"))
        system.write_text(ntpath.join(remote, "ProfoundSetup.xml"), SETUP_XML)
        target = f"\\\\{where}"
        system.run(["sc.exe", target, "delete", SETUP_SERVICE])
        code, _out = system.run(["sc.exe", target, "create", SETUP_SERVICE, "binPath=",
                                 SETUP_DIR + "\\ProfoundSetup.exe", "start=", "demand"])
        if code != 0:
            return False
        say(f"  Installing on {where} (this takes up to 3 minutes) ...")
        system.run(["sc.exe", target, "start", SETUP_SERVICE])
        result = None
        for _ in range(waits):
            text = system.read_text(ntpath.join(remote, "result.json"))
            if text:
                try:
                    result = json.loads(text)
                except ValueError:
                    result = None
                break
            system.sleep(5)
        system.run(["sc.exe", target, "delete", SETUP_SERVICE])
        if not result:
            say(f"  {where} didn't finish in time. Check there in a few minutes, or install it yourself (below).")
            return False
        for line in result.get("lines") or []:
            say(f"  {where}: {line.strip()}")
        if result.get("ok"):
            try:
                os.remove(src_file)          # the copy here holds the clinic's keys: not left behind
            except OSError:
                pass
            say("")
            say(f"Done. The Profound program is installed on {where} and starts by itself with Windows.")
            say("Nothing else is needed on this computer.")
        return bool(result.get("ok"))
    except OSError:
        return False
    finally:
        system.remove_tree(remote)
        system.run(["net", "use", share, "/delete", "/y"])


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
    if os.path.isdir(os.path.join(install_dir, "od")):
        try:
            import hidden_od
        except ImportError:
            from agent import hidden_od
        hidden_od.HiddenOD(os.path.join(install_dir, "od")).end_old_keeper()   # the hidden Open Dental closes first
    shutil.rmtree(install_dir, ignore_errors=True)
    say("The Profound program was removed from this computer.")
    return True
