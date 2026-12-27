"""The message on the clinic's screen while an appointment goes into Open Dental (Dec 24, Patrice): what is coming, for when
and in which chair, and a countdown until it's there. New bookings, moves and cancellations only. Never a patient's name,
phone or email: anyone who can see the screen can read it.

This program is a Windows service, which can't show anything itself: screen/ProfoundNotice.cs does, started in the session of
whoever is signed in, with that person's own rights. It lives in "Program Files\\Profound Notice" (everybody may read that
folder, only administrators and Windows may change it), with one small text file per message in "now".

It can never get in the way of a job: everything here happens beside it, and whatever goes wrong is only a line in the log.
"""
import hashlib
import importlib.util
import json
import logging
import os
import shutil
import statistics
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

log = logging.getLogger("profound_agent")
EXE = "ProfoundNotice.exe"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
#        while it's going on       it worked                       it didn't
WORDS = {"new_patient": ("New appointment", "Added to Open Dental", "Couldn't be added to Open Dental"),
         "book": ("New appointment", "Added to Open Dental", "Couldn't be added to Open Dental"),
         "move": ("Appointment moving", "Moved in Open Dental", "Couldn't be moved in Open Dental"),
         "break": ("Cancellation", "Cancelled in Open Dental", "Couldn't be cancelled in Open Dental")}
TAKEN = "That time was just taken in Open Dental. Call the patient to book another time."
USUAL = {"new_patient": 13, "book": 15, "move": 14, "break": 8}      # seconds, until this computer has its own times
KEEP_TIMES = 7


def home():
    """Where the message's program lives ("" off Windows)."""
    base = os.environ.get("ProgramW6432") or os.environ.get("ProgramFiles") or ""
    return os.path.join(base, "Profound Notice") if base else ""


def when_text(date, clock):
    """"Thu Dec 24, 4:00 PM" from 2026-12-24 and 16:00. Never "today": the computer can be in another time zone."""
    t = datetime.strptime(f"{str(date)[:10]} {str(clock)[:5]}", "%Y-%m-%d %H:%M")
    return f"{t.strftime('%a %b')} {t.day}, {t.hour % 12 or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


class Notices:
    def __init__(self, folder, bundled="", read=None, times_file="", link="", help_file=""):
        """link: the clinic's Problems page. help_file: the server's problem_help.py, packed inside this program, so a failure
        is explained here in the same words as on that page. read(path): one of the program's own reads of Open Dental's database ("/operatories", "/appointments/5")."""
        self.folder, self.bundled, self.read, self.times_file = folder, bundled, read, times_file
        self.link, self.help_file, self.help = link, help_file, None
        self.line = ThreadPoolExecutor(max_workers=1, thread_name_prefix="notice")     # in order, beside the job
        self.chairs = {}
        self.ready = False

    # ── called around a job; both come back at once and never raise ──

    def begin(self, fields):
        """A job starts. Returns what end() needs, or None when this kind isn't shown."""
        do = str(fields.get("do") or "")
        if do not in WORDS or not self.folder or not self.bundled:
            return None
        note = {"do": do, "started": time.time(), "fields": {k: fields.get(k) for k in ("apt", "date", "time", "chair", "because")}}
        self._beside(self._begin, note)
        return note

    def end(self, note, answer):
        if note:
            took = time.time() - note["started"]
            self._beside(self._end, note, str((answer or {}).get("result") or ""), str((answer or {}).get("why") or ""), took)

    def _beside(self, fn, *args):
        def safely():
            try:
                fn(*args)
            except Exception as e:
                log.info(f"The message on the screen couldn't be shown ({type(e).__name__})")    # not a health problem
        try:
            self.line.submit(safely)
        except RuntimeError:                 # the program is stopping
            pass

    # ── beside the job ──

    def _begin(self, note):
        self._prepare()
        f, do = note["fields"], note["do"]
        apt = int(f.get("apt") or 0)
        date, clock, chair = f.get("date"), f.get("time"), f.get("chair")
        if apt and (not date or not clock or not chair):         # a cancellation says only which appointment
            row = self._read(f"/appointments/{apt}") or {}
            at = str(row.get("AptDateTime") or "")
            date, clock, chair = date or at[:10], clock or at[11:16], chair or row.get("Op")
        parts = []
        try:
            parts.append(when_text(date, clock))
        except ValueError:
            pass
        name = self._chair(chair)
        if name:
            parts.append(name)
        note["line"] = ", ".join(parts)
        # the same job tried again = the same message, which starts over
        key = f"{do if apt else 'new'}|{apt}|" + ("" if do == "break" else f"{date}|{clock}|{chair}")
        note["id"] = hashlib.sha256(key.encode()).hexdigest()[:16]
        note["gives_way"] = do == "break" and f.get("because") == "taken"      # an online booking leaves its time to the front desk's
        self._write(note, "working", "Online booking coming off" if note["gives_way"] else WORDS[do][0], "")
        self._send(note)

    def _send(self, note):
        r = subprocess.run([os.path.join(self.folder, EXE), "send", note["id"]], cwd=self.folder, creationflags=NO_WINDOW,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
        if r.returncode:
            log.info(f"The message on the screen couldn't be shown (code {r.returncode})")

    def _end(self, note, result, why, took):
        if "id" not in note:
            return                           # it never got on the screen
        going, good, bad = WORDS[note["do"]]
        if result == "taken" or (note["gives_way"] and result in ("done", "already")):
            # (Dec 26) not a success for whoever reads it: the patient thinks they are booked
            self._write(note, "failed", "Online booking taken off the schedule" if note["gives_way"] else bad, TAKEN)
            self._send(note)
        elif result in ("done", "already"):
            self._write(note, "done", good, "")
            if result == "done":
                self._remember(note["do"], took)
        elif result == "retry":
            self._write(note, "waiting", going, "Open Dental isn't ready yet. It's tried again by itself.")
        elif result == "unfinished":
            self._write(note, "failed", "Not finished: check this appointment", self._why(result, why))
            self._send(note)                 # closed meanwhile: a failure is shown again (an open one just goes on)
        else:
            self._write(note, "failed", bad, self._why(result, why))
            self._send(note)

    def _why(self, result, why):
        """The reason in a few plain words, never with a patient's name in it (problem_help.py's rules). The program's own
        answer is only looked at, never shown: a window's title in it can hold a name."""
        try:
            if self.help is None:
                spec = importlib.util.spec_from_file_location("problem_help_for_notice", self.help_file)
                self.help = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(self.help)
            how = {"refused": "it can't be done as asked", "unfinished": "it stopped halfway"}.get(result, "it stopped, nothing was changed")
            text = f"ghl_appt x: Open Dental on the clinic's computer: {how} ({why[:200]})"        # as relay.program_job words it
            return self.help.explain({"kind": "failed", "text": text, "about": {"job": "ghl_appt"}}, pms="Open Dental")["why"]
        except Exception as e:
            log.info(f"The reason for the message on the screen couldn't be found ({type(e).__name__})")
            return "It didn't go through."

    def _write(self, note, state, title, small):
        path = os.path.join(self.folder, "now", note["id"] + ".txt")
        lines = {"run": f"{note['started']:.3f}", "state": state, "title": title, "line": note["line"], "note": small,
                 "link": self.link if state == "failed" else "",
                 "started": f"{note['started']:.3f}", "seconds": self._usual(note["do"])}
        with open(path + ".new", "w", encoding="utf-8", newline="\n") as f:
            f.write("".join(f"{k}={' '.join(str(v).split())}\n" for k, v in lines.items()))
        for left in (4, 3, 2, 1, 0):         # the open message may be reading it this very moment
            try:
                os.replace(path + ".new", path)
                return
            except OSError:
                if not left:
                    raise
                time.sleep(0.05)

    def _prepare(self):
        """The message's program in its place (a newer one with a newer clinic program), and yesterday's texts gone."""
        now = os.path.join(self.folder, "now")
        os.makedirs(now, exist_ok=True)
        for name in os.listdir(now):
            path = os.path.join(now, name)
            try:
                if time.time() - os.path.getmtime(path) > 86400:
                    os.remove(path)
            except OSError:
                pass
        if self.ready:
            return
        exe = os.path.join(self.folder, EXE)
        if not os.path.exists(exe) or not _same(self.bundled, exe):
            shutil.copyfile(self.bundled, exe + ".new")
            try:
                os.replace(exe + ".new", exe)
            except OSError:                  # a message is open: the older one goes on, looked at again next time
                if not os.path.exists(exe):
                    raise
                return
        self.ready = True

    def _read(self, path):
        try:
            return self.read(path) if self.read else None
        except Exception:
            return None

    def _chair(self, num):
        num = str(num or "")
        if not num or num == "0":
            return ""
        if num not in self.chairs:
            self.chairs = {str(r.get("OperatoryNum")): str(r.get("OpName") or r.get("Abbrev") or "")
                           for r in self._read("/operatories") or []}
        return self.chairs.get(num, "")

    # ── how long such a job usually takes on this computer ──

    def _times(self):
        try:
            with open(self.times_file, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _usual(self, do):
        own = [float(x) for x in self._times().get(do) or [] if isinstance(x, (int, float))]
        return max(2, min(60, round(statistics.median(own) if own else USUAL[do])))

    def _remember(self, do, took):
        data = self._times()
        data[do] = ([x for x in data.get(do) or []] + [round(took, 1)])[-KEEP_TIMES:]
        with open(self.times_file + ".new", "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(self.times_file + ".new", self.times_file)


def _same(a, b):
    with open(a, "rb") as x, open(b, "rb") as y:
        return x.read() == y.read()


def remove(folder=None):
    """For the uninstaller."""
    folder = folder or home()
    if folder and os.path.basename(folder) == "Profound Notice":
        shutil.rmtree(folder, ignore_errors=True)
