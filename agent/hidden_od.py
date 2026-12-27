"""The clinic's Open Dental, worked by ProfoundOD.exe on a desktop nobody sees (Dec 22): no Open Dental API needed for
writing. The setup gives it the clinic's own Open Dental sign-in; until then the server's changes wait.

  - keeps one hidden Open Dental running from the moment Windows starts (ProfoundOD.exe serve), and starts it again if it ends
  - runs the server's jobs in it, one at a time (ProfoundOD.exe job): book, new_patient, move, confirm, break, details,
    procedures. What a job file holds and what the answers mean is written at the top of odbridge/ProfoundODJob.cs

Everything is in the "od" folder next to the program, inside the folder only Windows and administrators can open:
ProfoundOD.exe, the two sign-ins (encrypted for this computer; never sent anywhere) and Open Dental's state. A job's file
holds the patient's details for the moment the job starts, then it's deleted.
"""
import hashlib
import json
import logging
import os
import subprocess
import threading
import time
import uuid

log = logging.getLogger("profound_agent")
EXE = "ProfoundOD.exe"
SIGN_INS = ("odbridge_login.dat", "odbridge_user.dat")
LIMITS = {"details": 300}        # seconds a job may take (details opens an Open Dental of its own)
LIMIT = 240
RESULTS = ("done", "already", "refused", "taken", "retry", "failed", "unfinished")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class HiddenOD:
    def __init__(self, folder, bundled=""):
        self.folder, self.bundled = folder, bundled      # bundled: the ProfoundOD.exe packed inside this program
        self.exe = os.path.join(folder, EXE)
        self.lock = threading.Lock()                     # one job at a time; an update of the program takes it too
        self.proc = None                                 # the running "serve"
        self.lost, self.healed_at = 0, 0                 # jobs in a row that didn't find a "ready" Open Dental (see _look_after)

    def _file(self, name):
        return os.path.join(self.folder, name)

    def enabled(self):
        """The clinic gave its Open Dental sign-in on this computer."""
        return all(os.path.exists(self._file(n)) for n in (EXE,) + SIGN_INS)

    # ── the kept Open Dental ──

    def state(self):
        """"ready", "starting", or why it isn't: "signin" (Open Dental didn't accept the sign-in, or shows a question),
        "start" (it doesn't open), "database" (its database doesn't answer yet), "update" (it's being updated)."""
        try:
            with open(self._file("odbridge_serve.problem"), encoding="utf-8") as f:
                why = f.read().strip()
            if why in ("signin", "start", "database", "update"):
                return why
        except OSError:
            pass
        if not self.enabled():
            return "signin"
        running = self.proc is not None and self.proc.poll() is None
        return "ready" if running and os.path.exists(self._file("odbridge_serve.txt")) else "starting"

    def forget_problem(self):
        _remove(self._file("odbridge_serve.problem"))

    def _keeper_alive(self):
        """A "serve" (this program's or one left by the program before it) holds its lock file open."""
        try:
            with open(self._file("odbridge_serve.lock"), "r+b"):
                return False
        except FileNotFoundError:
            return False
        except OSError:
            return True

    def end_old_keeper(self, wait=90):
        """One left running by the program before this one (it crashed, or was updated) ends first."""
        end = time.time() + wait
        if self._keeper_alive():
            self.ask_to_stop()
        while self._keeper_alive() and time.time() < end:
            time.sleep(1)
        if not self._keeper_alive():                     # what it left behind isn't true any more
            for name in ("odbridge_serve.txt", "odbridge_serve.problem", "odbridge_serve.stop"):
                _remove(self._file(name))

    def renew(self, wait=90):
        """Puts the ProfoundOD.exe that came with this program in place, when it's missing or another one."""
        if not self.bundled or (os.path.exists(self.exe) and _sha(self.bundled) == _sha(self.exe)):
            return False
        os.makedirs(self.folder, exist_ok=True)
        end = time.time() + wait
        part = self.exe + ".new"
        with open(self.bundled, "rb") as src, open(part, "wb") as dst:
            dst.write(src.read())
        while True:
            try:
                os.replace(part, self.exe)
                return True
            except OSError:
                if time.time() >= end:
                    log.warning("The hidden Open Dental's program is still in use: the older one goes on for now.")
                    return False
                time.sleep(1)

    def ask_to_stop(self):
        try:
            with open(self._file("odbridge_serve.stop"), "w", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%dT%H:%M:%S"))
        except OSError:
            pass

    def keep_loop(self, stop, on_ready=None, every=2.0, again=15.0):
        """Keeps "serve" running until `stop`. on_ready() each time Open Dental becomes ready for jobs."""
        self.end_old_keeper()
        try:
            self.renew()
        except OSError as e:
            log.warning(f"The hidden Open Dental's program couldn't be renewed ({type(e).__name__})")
        was = ""
        while not stop.is_set():
            if self.proc is None or self.proc.poll() is not None:
                if self.proc is not None:
                    log.warning(f"The hidden Open Dental's keeper ended (code {self.proc.returncode}); starting it again.")
                    was = ""                             # ready again = said again
                    stop.wait(again)
                    if stop.is_set():
                        break
                try:
                    self.proc = subprocess.Popen([self.exe, "serve", "--quiet"], cwd=self.folder, creationflags=NO_WINDOW,
                                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                 stderr=subprocess.DEVNULL)
                except OSError as e:
                    self.proc = None
                    log.warning(f"The hidden Open Dental's program couldn't be started ({type(e).__name__})")
                    stop.wait(again)
                    continue
            now = self.state()
            if now != was:
                (log.info if now in ("ready", "starting") else log.warning)(f"Hidden Open Dental: {now}")
                was = now
                if now == "ready" and on_ready:
                    try:
                        on_ready()
                    except Exception as e:
                        log.warning(f"couldn't tell the server Open Dental is ready ({type(e).__name__})")
            stop.wait(every)
        self.ask_to_stop()

    # ── one job ──

    def job(self, fields):
        """Runs one job; {"result", "apt", "pat", "changed", "why"} as ProfoundOD.exe answered it."""
        answer = self._run(fields)
        self._look_after(answer)
        return answer

    def _look_after(self, answer):
        """Open Dental counts as ready, but two jobs in a row couldn't use it (Dec 23: the computer's time zone had changed,
        and they didn't recognise it any more; nothing was written until somebody restarted the program). Whatever the reason
        is, the keeper ends it and starts a new one; ready again = the server writes what waited. At most every 10 minutes."""
        self.lost = self.lost + 1 if answer.get("result") == "retry" and self.state() == "ready" else 0
        if self.lost >= 2 and time.time() - self.healed_at >= 600:
            self.lost, self.healed_at = 0, time.time()
            log.warning(f"The hidden Open Dental runs, but the jobs can't use it ({str(answer.get('why') or '')[:120]}): "
                        f"starting it over.")
            self.ask_to_stop()

    def _run(self, fields):
        do = str(fields.get("do") or "")
        limit = LIMITS.get(do, LIMIT)
        name = self._file("job-" + uuid.uuid4().hex)
        lines = []
        for k, v in fields.items():
            if v is None or v == "":
                continue
            v = " ".join(str(v).split()) if k != "pattern" else str(v)      # one line each, whatever GHL holds
            lines.append(f"{k}={v}")
        try:
            with open(name + ".in", "w", encoding="utf-8", newline="\n") as f:
                f.write("\n".join(lines) + "\n")
            try:
                subprocess.run([self.exe, "job", "--in", name + ".in", "--out", name + ".out", "--limit", str(limit)],
                               cwd=self.folder, creationflags=NO_WINDOW, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=limit + 20)
            except subprocess.TimeoutExpired:
                pass
            try:
                with open(name + ".out", encoding="utf-8") as f:
                    answer = json.load(f)
            except (OSError, ValueError):
                answer = {}
            if not isinstance(answer, dict) or answer.get("result") not in RESULTS:
                return {"result": "unfinished", "apt": 0, "pat": 0, "changed": True,
                        "why": "it took too long or stopped without an answer"}
            return answer
        except OSError as e:                             # couldn't even be started: nothing was done
            return {"result": "retry", "apt": 0, "pat": 0, "changed": False,
                    "why": f"the hidden Open Dental's program couldn't be started ({type(e).__name__})"}
        finally:
            _remove(name + ".in")
            _remove(name + ".out")


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def _sha(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()
