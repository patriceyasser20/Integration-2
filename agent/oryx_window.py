"""The clinic's Oryx, for the clinic program: starts the hidden Oryx window (oryx/ProfoundOryx.exe), keeps it running and
asks it things. No Oryx API, no key: the window reads Oryx's own pages as the person who signed in there (Dec 29).

ProfoundOryx.exe answers in lines of text (see the top of oryx/ProfoundOryx.cs). What it hands over is already cut down to what
the sync needs; medical history, notes and the like never leave Oryx's page.

The server's questions (pms/oryx/window.py) come in like Open Dental's, as jobs:
    GET /oryx/day/2026-12-29    {"rows": [...], "mark": "..."}; asked with ?mark=... that is still right: {"same": true}
    GET /oryx/patient/18474     the same for one patient's appointments
    GET /oryx/chairs            the same for the chairs
    POST /oryx/do               a job that writes into Oryx (its fields and answers: "writing" in oryx/oryx_page.js). For now only
                                for the test patient. "error" = not known or not done; the same job can always be sent again
Anything else is refused.

INSTALLED AT A CLINIC the program is a Windows service, which has no screen: "ProfoundOryx.exe host" then starts the window on the
screen of whoever is signed in to Windows. Its files live in "Program Files\\Profound Oryx" (everybody may read that folder, only
administrators and Windows may change it). Run by hand from the project folder it's "serve", on the same screen.

ORYX IN TROUBLE (Dec 30: 500, then 503 for over a minute, then 410 at 3:23 AM): after an answer like that nobody's question
reaches Oryx for 30 seconds, then 1, 2, 5, 10 minutes, until one is answered again. Whoever asks (the sync, a booking form).
"""
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from urllib.parse import quote

log = logging.getLogger("profound_agent")
EXE = "ProfoundOryx.exe"
FILES = (EXE, "Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll")
STATES = ("starting", "in", "out", "box", "nobody", "runtime")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WAIT_SECONDS = 40            # a little more than the window's own 30
JOB_SECONDS = 130            # the same for a job, whose own is 120
PAUSES = (30, 60, 120, 300, 600)      # seconds Oryx is left alone after an error of its own, longer each time
PATH = re.compile(r"/oryx/(?:(day)/(\d{4}-\d\d-\d\d)|(patient)/(\d{1,12})|(chairs))")
WHY = {"starting": "the Oryx window is still starting", "off": "the Oryx window isn't running",
       "nobody": "nobody is signed in to Windows on the clinic's computer",
       "runtime": "the clinic's computer doesn't have Microsoft Edge WebView2",
       "box": "Oryx needs a sign-in on the clinic's computer", "out": "Oryx signed the clinic's computer out; it signs in again by itself"}


class NotReady(Exception):
    """Oryx can't be read right now. The words are for the log and the Problems page: never a patient's."""


class OryxWindow:
    def __init__(self, office, command=None, on_ready=None, on_change=None, folder="", bundled=None, state_file=""):
        """command: what starts the window (tests put a stand-in there). on_ready: called when Oryx can be read (again).
        folder: installed, as the service: where the window's files belong; bundled(name): where this program carries them.
        state_file: the state is also written there (the setup reads it)."""
        self.folder, self.bundled, self.state_file = folder, bundled, state_file
        self.on_ready, self.on_change = on_ready, on_change      # on_change(state): every change
        here = os.path.dirname(os.path.abspath(__file__))
        if folder:
            self.command = [os.path.join(folder, EXE), "host", "--office", str(office)]
        else:
            self.command = list(command or [os.path.join(here, "oryx", EXE)]) + ["serve", "--office", str(office)]
        self.state = "off"             # off, or one of STATES (see WHY)
        self.since = time.time()       # since when it has been in that state
        self.proc = None
        self.lock = threading.Lock()
        self.waiting = {}              # number -> [event, answer]
        self.number = 0
        self.moved = False             # another address: started again at once
        self.troubles, self.quiet_until = 0, 0.0      # Oryx in trouble: how many times in a row, and until when it's left alone

    # ── keeping it running ──

    def prepare(self):
        """Installed: the window's files in their place, newer ones with a newer program. False when it can't be started."""
        if not self.folder:
            return True
        os.makedirs(self.folder, exist_ok=True)
        for name in FILES:
            src, dst = self.bundled(name) if self.bundled else "", os.path.join(self.folder, name)
            if not src:
                log.error(f"This copy of the program is missing a part ({name}).")
                return False
            if os.path.exists(dst) and _same(src, dst):
                continue
            shutil.copyfile(src, dst + ".new")
            os.replace(dst + ".new", dst)       # refused while the window before this one is still closing: tried again
        return True

    def keep_loop(self, stop, again=15.0):
        """Starts the window, reads what it says, and starts it again when it ended. Until `stop` (a threading.Event)."""
        while not stop.is_set():
            began = time.time()
            try:
                if self.prepare():
                    self._run(stop)
            except OSError as e:
                log.error(f"The Oryx window couldn't be started ({type(e).__name__}: {str(e)[:200]}).")
            self._set("off")
            if stop.is_set():
                return
            log.warning(f"The Oryx window ended after {time.time() - began:.0f} s; starting it again.")
            stop.wait(1 if self.moved else again)
            self.moved = False

    def _open(self):
        return subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                creationflags=NO_WINDOW)

    def move(self, office):
        """The clinic's Oryx address was changed: the window starts again with the new one."""
        self.command[self.command.index("--office") + 1] = str(office)
        self.moved = True
        with self.lock:
            p = self.proc
        if p is not None:
            self._end(p)                         # keep_loop starts it again

    def _run(self, stop):
        p = self._open()
        with self.lock:
            self.proc = p
        self._set("starting")
        threading.Thread(target=self._stop_with, args=(stop, p), name="oryx-stop", daemon=True).start()
        try:
            for raw in p.stdout:
                self._heard(raw.decode("utf-8", "replace").rstrip("\r\n"))
        finally:
            with self.lock:
                self.proc = None
                left, self.waiting = self.waiting, {}
            for box in left.values():          # nobody waits for an answer that can't come any more
                box[0].set()
            self._end(p)

    def _stop_with(self, stop, p):
        while p.poll() is None and not stop.wait(1):
            pass
        if p.poll() is None:
            self._end(p)

    def _end(self, p):
        """Asked politely (it notes that it's still signed in), then for good."""
        try:
            p.stdin.write(b"stop\n")
            p.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            p.wait(10)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(5)

    def _set(self, state):
        if state != self.state:
            self.state, self.since = state, time.time()
            if state == "in":
                self.troubles, self.quiet_until = 0, 0.0
            if self.state_file:
                try:
                    with open(self.state_file, "w", encoding="utf-8") as f:
                        f.write(f"{state} {time.time():.0f}")
                except OSError:
                    pass
            log.info(f"Oryx: {({'in': 'signed in'}).get(state) or WHY.get(state, state)}.")
            if self.on_change:
                self.on_change(state)
            if state == "in" and self.on_ready:
                threading.Thread(target=self.on_ready, name="oryx-ready", daemon=True).start()

    def _heard(self, line):
        head, _, rest = line.partition(" ")
        if head == "-":
            what, _, value = rest.partition(" ")
            if what == "state" and value in STATES:
                self._set(value)
            return
        with self.lock:
            box = self.waiting.pop(head, None)
        if box:
            box[1] = rest
            box[0].set()

    # ── asking ──

    def _trouble(self, why):
        """Oryx gave no proper answer: it's left alone for a while. Several at the same moment count once."""
        with self.lock:
            now = time.time()
            if now >= self.quiet_until:
                pause = PAUSES[min(self.troubles, len(PAUSES) - 1)]
                self.troubles += 1
                self.quiet_until = now + pause
                self.why = why
                log.warning(f"{why}. It's left alone for {pause} s.")
        return NotReady(why)

    def ask(self, question, wait=WAIT_SECONDS):
        """One question ("day 2026-12-29"). Its rows as JSON text, or NotReady."""
        if self.state != "in":
            raise NotReady(WHY.get(self.state, "the Oryx window isn't ready"))
        if time.time() < self.quiet_until:
            raise NotReady(f"{self.why}. It's left alone for a moment")
        box = [threading.Event(), None]
        with self.lock:
            p = self.proc
            if p is None:
                raise NotReady(WHY["off"])
            self.number += 1
            mine = str(self.number)
            self.waiting[mine] = box
            try:
                p.stdin.write(f"{mine} {question}\n".encode())
                p.stdin.flush()
            except (OSError, ValueError):
                self.waiting.pop(mine, None)
                raise NotReady(WHY["off"]) from None
        if not box[0].wait(wait):
            with self.lock:
                self.waiting.pop(mine, None)
            raise self._trouble("Oryx didn't answer in time")
        if box[1] is None:
            raise NotReady(WHY["off"])
        code, _, rows = box[1].partition(" ")
        if code == "0":                   # the window's own: not ready yet
            raise NotReady(WHY["starting"])
        if code in ("401", "440"):
            raise NotReady(WHY["out"])
        if code == "400":                 # our own question isn't right; Oryx was never asked
            raise ValueError("not a question the window knows")
        if code != "200":
            raise self._trouble("Oryx didn't answer in time" if code == "504" else f"Oryx refuses the question ({code})" if code in ("403", "429")
                                else f"Oryx isn't working properly right now ({code})")
        self.troubles = 0
        return rows

    def answer(self, job):
        """One job of the server (see the top). Always an answer, never an exception."""
        jid, path = job.get("id"), str(job.get("path", ""))
        if path == "/oryx/do" and str(job.get("method", "")).upper() == "POST":
            return self._write(jid, job.get("json"))
        m = PATH.fullmatch(path)
        if str(job.get("method", "GET")).upper() != "GET" or not m:
            log.warning(f"job {jid}: not something this program does in Oryx")
            return {"id": jid, "status": 501, "text": json.dumps({"message": "this program doesn't do that in Oryx"}), "headers": {}}
        what = m.group(1) or m.group(3) or m.group(5)
        try:
            text = self.ask(" ".join(x for x in (what, m.group(2) or m.group(4)) if x))
            rows = json.loads(text)
            if not isinstance(rows, list):
                raise ValueError("not a list")
        except NotReady as e:
            return {"id": jid, "error": str(e)}
        except ValueError:
            return {"id": jid, "error": str(self._trouble("Oryx's answer couldn't be used"))}
        mark = hashlib.sha256(text.encode()).hexdigest()[:20]
        same = str((job.get("params") or {}).get("mark") or "") == mark
        body = {"same": True} if same else {"mark": mark, "rows": rows}
        return {"id": jid, "status": 200, "text": json.dumps(body), "headers": {"Content-Type": "application/json; charset=utf-8"}}


    def _write(self, jid, what):
        """A job that writes. One line of percent-text, so nothing in it can be taken for another command."""
        if not isinstance(what, dict):
            return {"id": jid, "status": 400, "text": json.dumps({"message": "not a job"}), "headers": {}}
        try:
            text = self.ask("do " + quote(json.dumps(what), safe=""), wait=JOB_SECONDS)
        except NotReady as e:
            return {"id": jid, "error": str(e)}
        except ValueError:
            log.error(f"The Oryx window doesn't take this job ({str(what.get('job'))[:20]}).")
            return {"id": jid, "status": 400, "text": json.dumps({"message": "not a job this program knows"}), "headers": {}}
        try:
            got = json.loads(text)
            if not isinstance(got, dict) or not isinstance(got.get("ok"), bool):
                raise ValueError("not an answer to a job")
        except ValueError:
            return {"id": jid, "error": "Oryx's answer couldn't be used"}
        log.info(f"Oryx: {what.get('job')}: {got.get('what') if got['ok'] else 'not done, ' + str(got.get('why'))}.")
        return {"id": jid, "status": 200, "text": json.dumps(got), "headers": {"Content-Type": "application/json; charset=utf-8"}}


def _same(a, b):
    with open(a, "rb") as x, open(b, "rb") as y:
        return x.read() == y.read()


def home():
    """Where the installed window's files live ("" off Windows)."""
    base = os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or ""
    return os.path.join(base, "Profound Oryx") if base else ""


def _users():
    """The folders of everybody who has signed in to Windows on this computer (C:\\Users\\...)."""
    out = []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList") as all_:
            for n in range(winreg.QueryInfoKey(all_)[0]):
                try:
                    with winreg.OpenKey(all_, winreg.EnumKey(all_, n)) as one:
                        out.append(os.path.expandvars(winreg.QueryValueEx(one, "ProfileImagePath")[0]))
                except OSError:
                    pass
    except (ImportError, OSError):
        pass
    return out


def _saved(user):
    """Where that person's Oryx window keeps its sign-in (Program.Folder in ProfoundOryx.cs), "" when there's none. Never through
    a link: this runs with administrator rights, and everybody can put links in their own folder."""
    path = os.path.join(user, "AppData", "Local", "Profound", "Oryx")
    if not os.path.isdir(path):
        return ""
    real = os.path.normcase(os.path.realpath(path))
    return path if real == os.path.normcase(os.path.join(os.path.realpath(user), "AppData", "Local", "Profound", "Oryx")) else ""


def remove(folder=None, users=None, sleep=time.sleep):
    """For the uninstaller: the window goes, and the Oryx sign-ins kept on this computer, of every Windows user. False = one is
    still there. (Dec 30: only the window's own "away" removed them, which Windows allows only to the system itself; uninstalled
    by a person, the sign-in stayed and nobody was told.)"""
    folder = folder or home()
    ours = bool(folder) and os.path.basename(folder) == "Profound Oryx" and os.path.isdir(folder)
    windows = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32")
    kept = [p for p in map(_saved, _users() if users is None else users) if p]
    for cmd in ([[os.path.join(folder, EXE), "away"]] if ours else []) + (
            [[os.path.join(windows, "taskkill.exe"), "/F", "/T", "/IM", EXE]] if ours or kept else []):
        try:
            subprocess.run(cmd, cwd=folder if ours else None, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            pass
    for n in range(15):                                  # Edge's own part lets go of its files a moment later
        for path in kept:
            shutil.rmtree(path, ignore_errors=True)
        kept = [p for p in kept if os.path.exists(p)]
        if not kept:
            break
        sleep(1)
    if ours:
        shutil.rmtree(folder, ignore_errors=True)
    return not kept
