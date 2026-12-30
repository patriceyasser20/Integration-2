"""
Profound Agent: runs on the clinic's main computer (the one with Open Dental's database). It connects the clinic's Open
Dental to the Profound server without any Open Dental API: no API Service, no eConnector, no cloud (Patrice, Dec 22).

WHAT IT DOES
  1. Reads for the server. It waits on the server for work (GET /c/<clinic>/agent/jobs), answers each read from Open
     Dental's database with a user that can only read (od_db.py), and posts the answer back
     (POST /c/<clinic>/agent/results).
  2. Writes for the server: whole jobs (/profound/job), done by Open Dental itself, signed in as one of the clinic's own
     users on a desktop nobody sees (hidden_od.py). One Open Dental is kept ready from the moment Windows starts.
  3. Tells the server when something changes in Open Dental. Every few seconds it looks which appointments changed
     (DateTStamp) and posts them to /c/<clinic>/opendental. Every minute it also checks whether an appointment
     disappeared (deleted) and says so. An appointment the program itself is moving is told once, when the move is
     finished (own_moves.py), never as cancelled.
  The clinic needs no open port: the agent always calls the server, never the other way round.

AN ORYX CLINIC ("pms": "oryx" and "office": "abc.myoryx.ca" in agent.json, Dec 30) has none of that: the program keeps the hidden
Oryx window (oryx_window.py) and answers the server's questions from it. It only reads Oryx; everything else is refused.

RUN
  ProfoundAgent.exe           double-clicked outside its folder: the setup (installer.py, setup_window.py)
  ProfoundAgent.exe check     checks the database, the Open Dental sign-in and the server, then stops
  ProfoundAgent.exe run       runs for good (what the Windows service does)
  ProfoundAgent.exe once      one look for changes, prints what it would send, sends nothing
  ProfoundAgent.exe setup-database   makes the read-only database user (asks an administrator login once)
  (python profound_agent.py ... works the same while developing)

SETTINGS: agent.json next to the program (or --config <path>). See agent.example.json.
LOG: agent.log next to the program. It never holds keys or patient names: only appointment numbers.
"""
import argparse
import json
import logging
import logging.handlers
import os
import re
import secrets
import signal
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import requests

try:
    import od_db
except ImportError:          # run from the project folder (tests)
    from agent import od_db
try:
    import own_moves
except ImportError:
    from agent import own_moves
try:
    import hidden_od
except ImportError:
    from agent import hidden_od
try:
    import notice
except ImportError:
    from agent import notice
try:
    import oryx_window
except ImportError:
    from agent import oryx_window

VERSION = "0.7.15"
HERE = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
log = logging.getLogger("profound_agent")

DEFAULTS = {
    "server": "https://profound-connector.onrender.com",
    "clinic": "",
    "agent_token": "",
    "pms": "opendental",         # or "oryx", then with "office": the address the clinic opens Oryx at (abc.myoryx.ca)
    "office": "",
    "watch_seconds": 5,          # how often changed appointments are looked for
    "full_scan_seconds": 60,     # how often deleted appointments are looked for
    "days_back": 1,
    "days_ahead": 120,
    "workers": 4,                # server requests run at the same time (the booking form asks several at once)
    # Open Dental's database, read with a READ-ONLY user (the setup makes it)
    "database": {"host": "127.0.0.1", "port": 3306, "name": "opendental", "user": "", "password": ""},
}


REQUIRED = ("server", "clinic", "agent_token")


def computer_id():
    """This computer's own number, made once. With its name: copies of one Windows installation share the file."""
    path = os.path.join(HERE, "computer.id")
    try:
        with open(path, encoding="ascii") as f:
            number = f.read().strip()
    except (OSError, ValueError):
        number = ""
    if not re.fullmatch(r"[0-9a-f]{16}", number):
        number = secrets.token_hex(8)
        try:
            with open(path, "w", encoding="ascii") as f:
                f.write(number)
        except OSError:
            number = "0" * 16                                # can't be kept: its name alone
    return number + "-" + re.sub(r"[^A-Za-z0-9_.-]", "", socket.gethostname())[:60]


def is_oryx(cfg):
    return str(cfg.get("pms") or "").strip().lower() == "oryx"


def load_config(path=None):
    path = path or os.path.join(HERE, "agent.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    cfg = dict(DEFAULTS)
    cfg.update({k: v for k, v in data.items() if v not in (None, "")})
    missing = [k for k in REQUIRED + (("office",) if is_oryx(cfg) else ()) if not str(cfg.get(k, "")).strip()]
    if missing:
        raise SystemExit(f"agent.json is missing: {', '.join(missing)}")
    cfg["_path"] = path
    if not str((cfg.get("database") or {}).get("user") or "").strip():
        kept = _read_json(os.path.join(os.path.dirname(path), DB_FILE))   # a new agent.json from the dashboard:
        if isinstance(kept, dict) and kept.get("user"):                    # the read-only user made before stays
            cfg["database"] = dict(DEFAULTS["database"], **kept)
    return cfg


DB_FILE = "agent_database.json"   # the read-only database user the agent made itself (kept when agent.json is replaced)


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def setup_logging(console=True):
    log.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    fh = logging.handlers.RotatingFileHandler(os.path.join(HERE, "agent.log"), maxBytes=1_000_000, backupCount=5,
                                              encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(fh)
    if console:
        ch = logging.StreamHandler(sys.stdout)
        ch.setFormatter(fmt)
        log.addHandler(ch)


def windows_ends(event, agent, wait=4.5):
    """Windows tells a program in the background itself that it shuts down (6), maybe before the service is asked to stop. It may
    end the program as soon as this returns True, so the note is written first. Anything else (5: somebody signs out) stays as it is."""
    if event != 6:
        return False
    agent.stop.set()
    agent.said_goodbye.wait(wait)
    return True


def _listen_to_windows(agent):
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes
        kind = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
        agent.windows_ends = kind(lambda event: windows_ends(event, agent))         # kept: Windows calls it much later
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.SetConsoleCtrlHandler.argtypes = (kind, wintypes.BOOL)
        if not k.SetConsoleCtrlHandler(agent.windows_ends, True):
            log.warning("Windows' own shutdown signal can't be listened to")
    except Exception as e:
        log.warning(f"Windows' own shutdown signal can't be listened to ({type(e).__name__})")


def _one_of_us():
    """The service's program (not one run by hand): copies of it that lost their service end first (Dec 30: four ran at once,
    the newest couldn't open Oryx and spoke for all). And the service's own settings are the newest ones."""
    try:
        try:
            import installer
        except ImportError:
            from agent import installer
        if not getattr(sys, "frozen", False) or os.path.normcase(HERE) != os.path.normcase(installer.INSTALL_DIR):
            return
        ended = installer.System().end_copies(HERE)
        if ended:
            log.warning(f"{ended} older copies of this program were still running without their service: ended.")
        installer.mend_service(HERE)
    except Exception as e:                       # never a reason not to start
        log.warning(f"older copies couldn't be looked for ({type(e).__name__})")


def stamp(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def parse_stamp(text):
    text = str(text or "").strip().replace("T", " ")[:19]
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


UPDATE_FIRST_SECONDS = 120      # the first look for a newer program, after the start
UPDATE_EVERY_SECONDS = 3600


def _vt(v):
    try:
        return tuple(int(x) for x in str(v).strip().split("."))
    except ValueError:
        return ()


def _show_console():
    """The program is built with its text window hidden (build.cmd): the installer has a window of its own. A command that
    answers in text shows it again."""
    if getattr(sys, "frozen", False) and os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.ShowWindow(ctypes.windll.kernel32.GetConsoleWindow(), 5)
        except Exception:
            pass


def _packed(name):
    """A file packed inside ProfoundAgent.exe by build.cmd; "" when it isn't (run from the project folder)."""
    path = os.path.join(getattr(sys, "_MEIPASS", ""), name) if getattr(sys, "_MEIPASS", "") else ""
    return path if path and os.path.exists(path) else ""


def _own_console():
    """True when this program has a window to itself (Windows opened one, e.g. after asking for administrator rights),
    so its last lines would vanish when it ends. False in a PowerShell / Command Prompt it shares, and off Windows."""
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return False
    try:
        import ctypes
        ids = (ctypes.c_uint * 4)()
        return ctypes.windll.kernel32.GetConsoleProcessList(ids, 4) <= 1
    except Exception:
        return False


def _remove_quietly(path):
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _short(text, n=120):
    """The first words of a message, for the log."""
    return " ".join(str(text or "").split())[:n]


class ClinicRemoved(Exception):
    """The server says this clinic was removed in the dashboard (its agent_removal.py)."""


class Agent:
    def __init__(self, cfg, http=None):
        self.cfg = cfg
        self.http = http or requests.Session()
        self.server = cfg["server"].rstrip("/") + (f"/c/{cfg['clinic']}" if cfg.get("clinic") else "")
        self.agent_headers = {"X-Agent-Token": cfg["agent_token"], "X-Agent-Version": VERSION,
                              "X-Agent-Computer": socket.gethostname(),
                              "X-Agent-Writes": "program"}      # for a server from Dec 22, which asks before sending whole jobs
        self.agent_headers["X-Agent-Id"] = computer_id()    # an Oryx clinic has several computers; one is in charge
        self.stop = threading.Event()
        self.since = None            # appointments changed after this (Open Dental's own clock)
        self.recent = {}             # AptNum -> DateTStamp already told to the server
        self.known = None            # AptNums in the window at the last full scan
        self.pending_changed = set()  # not delivered yet (server unreachable): sent again next round
        self.pending_deleted = set()
        self.last_full = 0.0          # the last look for deleted appointments
        self.pool = ThreadPoolExecutor(max_workers=int(cfg.get("workers", 4)))
        installed = is_oryx(cfg) and self.installed()          # the service has no screen: the window's own folder and "host"
        self.oryx = oryx_window.OryxWindow(cfg["office"], on_ready=self.oryx_ready, on_change=self.oryx_changed, folder=oryx_window.home() if installed else "",
                                           bundled=_packed, state_file=os.path.join(HERE, "oryx.state") if installed else ""
                                           ) if is_oryx(cfg) else None
        if self.oryx:
            self.agent_headers["X-Agent-Oryx"] = self.oryx.state
        self.reader = None if self.oryx else make_reader(cfg)
        self.said_goodbye = threading.Event()      # the note "stopped properly" is written (and sent, if the server answers)
        self.exit_code = 0            # 3 after an update: the Windows service starts the new program
        self.health = None            # health.Health while running (Dec 20)
        self._updating_to = ""            # the version being downloaded (update progress)
        self.moves = own_moves.OwnMoves(os.path.join(HERE, own_moves.FILE))   # the program's own moves (Dec 22)
        self.hidden = hidden_od.HiddenOD(os.path.join(HERE, "od"), bundled=_packed(hidden_od.EXE))
        self.notices = notice.Notices(notice.home(), bundled=_packed(notice.EXE), read=self._read_for_notice,
                                      times_file=os.path.join(HERE, "notice_times.json"),      # the countdown on the screen (Dec 24)
                                      link=f"{cfg['server'].rstrip('/')}/dashboard/opendental/{cfg.get('clinic') or ''}/problems",
                                      help_file=_packed("problem_help.py"))
        self.job_pool = ThreadPoolExecutor(max_workers=1)         # those jobs, in the order they came
        self.back_at = 0.0
        self.update_now = threading.Event()   # set when the server says a newer program is waiting (Dec 20)


    # ── 1. Running the server's requests ──

    def run_job(self, job):
        """One request of the server. An appointment the program is moving is answered as it was before the move."""
        if self.oryx:
            return self.oryx.answer(job)
        res = self._run_job(job)
        if (str(job.get("method", "GET")).upper() == "GET" and res.get("status") == 200
                and str(job.get("path", "")).startswith("/appointments") and self.moves.moves):
            try:
                res = dict(res, text=json.dumps(self.moves.as_it_was(json.loads(res["text"]))))
            except ValueError:
                pass
        return res

    def _run_job(self, job):
        """A read, answered from Open Dental's database (read-only). Nothing is ever written this way: writes are whole jobs
        (run_program_job)."""
        jid = job.get("id")
        method = str(job.get("method", "GET")).upper()
        path = str(job.get("path", ""))
        label = f"job {jid}: {job.get('method')} {path.split('?')[0]}"
        if not (method == "GET" or (method == "PUT" and path.split("?")[0] == "/queries/ShortQuery")):
            log.warning(f"{label}: not done, Open Dental itself does the writes on this computer")
            return {"id": jid, "error": "this computer takes whole jobs, not single changes"}
        if not self.reader:
            return {"id": jid, "error": "Open Dental's data can't be read on this computer yet (open the Profound program there)"}
        try:
            status, data = self.reader.answer(method, path, job.get("params") or {}, job.get("json"))
        except od_db.Unsupported as e:         # not an outage: asking again wouldn't help
            log.warning(f"{label}: not something this program reads ({e})")
            return {"id": jid, "status": 501, "text": json.dumps({"message": "this program doesn't read that"}), "headers": {}}
        except Exception as e:
            log.warning(f"{label}: the database couldn't answer ({type(e).__name__}: {str(e)[:120]})")
            return {"id": jid, "error": f"Open Dental's data on the clinic's computer couldn't be read ({type(e).__name__})"}
        log.info(f"{label} -> {status}")
        return {"id": jid, "status": status, "text": json.dumps(data),
                "headers": {"Content-Type": "application/json; charset=utf-8"}}

    def _read_for_notice(self, path):
        status, data = self.reader.answer("GET", path) if self.reader else (0, None)
        return data if status == 200 else None

    def read_appointment(self, apt):
        """The appointment now, or None when it's deleted. Raises when Open Dental can't be read."""
        if not self.reader:
            raise RuntimeError("no database user yet")
        status, row = self.reader.answer("GET", f"/appointments/{apt}")
        return row if status == 200 else None

    def run_program_job(self, job, came):
        """One whole job in the hidden Open Dental. The answer's text is ProfoundOD's own (result, apt, pat, why)."""
        jid, f = job.get("id"), dict(job.get("json") or {})
        do = str(f.get("do") or "")
        while not self.hidden.lock.acquire(timeout=1):            # the program updating itself holds it for good
            if self.stop.is_set():
                return {"id": jid, "error": "the program on the clinic's computer is restarting"}
        try:
            if time.time() - came > float(job.get("timeout") or 30):
                return {"id": jid, "error": "it waited too long for the job before it"}   # the server gave it up: not done late
            if self.stop.is_set():
                return {"id": jid, "error": "the program on the clinic's computer is stopping"}
            began = time.time()
            shown = self.notices.begin(f) if self.hidden.enabled() else None      # on the clinic's screen, beside the job
            try:
                if not self.hidden.enabled():
                    a = {"result": "retry", "apt": 0, "pat": 0, "changed": False, "why": "no Open Dental sign-in on this computer yet"}
                elif do == "move":
                    apt = int(f.get("apt") or 0)
                    was = (self.moves.moves.get(apt) or {}).get("was") or {}      # a move that stopped halfway goes on
                    if was:
                        f.setdefault("keep", was.get("Confirmed"))
                        f.setdefault("chair", was.get("Op"))
                    a = self.run_move(apt, f"{f.get('date')} {f.get('time')}:00", lambda: self.hidden.job(f))
                else:
                    a = self.hidden.job(f)
                    if do == "break" and a.get("result") in ("done", "already") and self.moves.held(int(f["apt"])):
                        self.moves.release(int(f["apt"]))         # moved halfway, now cancelled: over
                        self.pending_changed.add(int(f["apt"]))
            except LookupError as e:
                a = {"result": "refused", "apt": f.get("apt"), "pat": 0, "changed": False, "why": str(e)}
            except Exception as e:                                # before anything was opened
                a = {"result": "retry", "apt": 0, "pat": 0, "changed": False, "why": f"{type(e).__name__}"}
            self.notices.end(shown, a)
        finally:
            self.hidden.lock.release()
        good, slow = a.get("result") in ("done", "already"), a.pop("slow", "")      # slow: for this log only
        (log.info if good else log.warning)(
            f"job {jid}: {do} -> {a.get('result')} (appointment {a.get('apt') or '-'}, patient {a.get('pat') or '-'}, "
            f"{time.time() - began:.0f} s)" + ("" if good else f": {_short(a.get('why'), 200)}"))
        if slow:
            log.info(f"job {jid}: seconds per step: {_short(slow, 2000)}")
        return {"id": jid, "status": 200, "text": json.dumps(a), "headers": {"Content-Type": "application/json"}}

    def post_result(self, result):
        for attempt in range(3):
            try:
                r = self.http.post(self.server + "/agent/results", json={"results": [result]},
                                   headers=self.agent_headers, timeout=20)
                if r.status_code < 500:
                    return
            except requests.RequestException:
                pass
            time.sleep(1 + attempt * 2)
        log.warning(f"job {result.get('id')}: couldn't hand the answer back to the server")

    def jobs_once(self, wait=20):
        r = self.http.get(self.server + "/agent/jobs", params={"wait": wait}, headers=self.agent_headers,
                          timeout=wait + 15)
        self.still_there(r)
        if r.status_code == 401:
            raise PermissionError("the server refused the agent token (agent_token in agent.json, AGENT_TOKEN on "
                                  "the server)")
        r.raise_for_status()
        jobs = (r.json() or {}).get("jobs") or []
        for job in jobs:
            if str(job.get("path", "")) == "/profound/job" and not self.oryx:
                self.job_pool.submit(lambda j=job, t=time.time(): self.post_result(self.run_program_job(j, t)))
            else:
                self.pool.submit(lambda j=job: self.post_result(self.run_job(j)))
        return len(jobs)

    def say_back(self, why):
        """Dec 20: tells the server this computer is back (started, or the server reachable again), so it writes
        what waited for Open Dental at once. Raises when the server can't be reached (said again on the next try)."""
        self.back_at = time.time()
        r = self.http.post(self.server + "/agent/back", json={"why": why}, headers=self.agent_headers, timeout=10)
        self.still_there(r)
        if r.status_code == 404:
            return                             # an older server: it notices by itself
        r.raise_for_status()
        log.info(f"Told the server this computer is back ({why}).")

    def still_there(self, r):
        """Raises ClinicRemoved for the server's exact answer about THIS clinic, and nothing else: an error page, a refused
        token or a server that's away never counts."""
        if r.status_code != 410:
            return
        try:
            said = r.json()
        except ValueError:
            return
        mine = str(self.cfg.get("clinic") or "").strip().lower()
        if isinstance(said, dict) and said.get("removed") is True and mine and str(said.get("clinic") or "").lower() == mine:
            raise ClinicRemoved(mine)

    def take_off(self, wait=20, system=None):
        """The clinic was removed in the dashboard (Dec 27): asks once more, then hands over to Windows, which stops this
        service and deletes the program (installer.remove_later). True when that was started."""
        self.stop.wait(wait)
        try:
            self.still_there(self.http.get(self.server + "/agent/hello", headers=self.agent_headers, timeout=20))
        except ClinicRemoved:
            pass
        else:
            log.warning("The server said this clinic was removed, and then not any more: nothing is done.")
            return False
        if not self.installed():
            log.warning("This clinic was removed in the dashboard. This copy isn't the installed one: it stays.")
            return False
        try:
            import installer
        except ImportError:
            from agent import installer
        if not self.hidden.lock.acquire(timeout=400):        # a job in Open Dental is finished first; none starts after it
            return False
        try:
            if installer.remove_later(self.cfg["agent_token"], system=system):
                log.info("This clinic was removed in the dashboard: the program is taking itself off this computer.")
                return True
            log.warning("The program couldn't start its own removal; tried again later.")
        except Exception as e:
            log.warning(f"The program couldn't start its own removal ({type(e).__name__}); tried again later.")
        self.hidden.lock.release()
        return False

    def new_office(self, office):
        """The server says the clinic's Oryx address with every report. Another one: used now, and kept for the next start, so
        nothing has to be installed again. Only an address of Oryx itself: the clinic's sign-in is typed there."""
        if not self.oryx or not isinstance(office, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]*\.myoryx\.(ca|com)", office) or office == self.cfg["office"]:
            return
        log.info(f"The clinic's Oryx address is now {office}.")
        self.cfg["office"] = office
        path = self.cfg["_path"]
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            data["office"] = office
            with open(path + ".new", "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            os.replace(path + ".new", path)
        except (OSError, ValueError) as e:
            log.warning(f"The new address couldn't be kept ({type(e).__name__}); the server says it again after a restart.")
        self.oryx.move(office)

    def oryx_changed(self, state):
        """How Oryx is on this computer goes with every call. A change is said at once: another computer may have to take over."""
        self.agent_headers["X-Agent-Oryx"] = state
        if self.stop.is_set():
            return                         # stopping: it said goodbye, a "hello" now would sound like it's on again

        def say():
            try:
                self.hello()
            except (requests.RequestException, ValueError):
                pass                                         # it goes with the next call
        threading.Thread(target=say, name="oryx-state", daemon=True).start()

    def oryx_ready(self):
        """Oryx can be read (again): the server looks at once, not on its next try."""
        try:
            self.hidden_ready("Oryx is ready")
        except (requests.RequestException, ClinicRemoved):
            pass                                             # the server finds out by itself

    def hidden_ready(self, why="Open Dental is ready"):
        """Open Dental is ready for jobs: what waited for it is written now. The server hears one "back" in 20 seconds."""
        self.stop.wait(max(0.0, self.back_at + 21 - time.time()))
        if not self.stop.is_set():
            self.say_back(why)

    def jobs_loop(self):
        delay = 2
        back = "started"                       # said once the server answers: at the start, and after it couldn't
        while not self.stop.is_set():
            try:
                if back:
                    self.say_back(back)
                    back = ""
                self.jobs_once()
                delay = 2
                if self.health:
                    self.health.net_ok()
            except PermissionError as e:
                log.error(str(e))
                self.stop.wait(60)
            except ClinicRemoved:
                going = self.take_off()
                self.stop.wait(1800 if going else 300)       # it's stopped from outside long before that
                if going and not self.stop.is_set():
                    self.hidden.lock.release()               # it wasn't: once more
            except (requests.RequestException, ValueError) as e:
                if self.health:
                    self.health.net_failed()
                back = back or "the server is reachable again"
                log.warning(f"server not reachable for jobs ({type(e).__name__}); again in {delay} s")
                self.stop.wait(delay)
                delay = min(delay * 2, 60)

    # ── 2. Telling the server what changed ──

    def changed_since(self):
        """AptNums whose appointment changed since the last look (Open Dental's DateTStamp)."""
        if self.since is None:
            self.since = stamp(parse_stamp(self.reader.now()) - timedelta(minutes=5))
        rows, now = self.reader.changed_since(self.since)
        fresh = []
        newest = None
        for n, ts in rows:
            if self.recent.get(n) == ts and ts:
                continue
            self.recent[n] = ts
            fresh.append(n)
            t = parse_stamp(ts)
            if t and (newest is None or t > newest):
                newest = t
        nxt = (newest or parse_stamp(now) or datetime.now()) - timedelta(seconds=2)
        if parse_stamp(self.since) is None or nxt > parse_stamp(self.since):
            self.since = stamp(nxt)
        if len(self.recent) > 5000:
            self.recent = dict(list(self.recent.items())[-2000:])
        return fresh

    def deleted_since(self):
        """(gone, moved): appointments that were in the window at the last scan and aren't any more."""
        today = datetime.now().date()
        now = self.reader.window(str(today - timedelta(days=int(self.cfg["days_back"]))),
                                 str(today + timedelta(days=int(self.cfg["days_ahead"]))))
        gone, moved = [], []
        if self.known is not None:
            for n in sorted(self.known - now):
                (moved if self.reader.exists(n) else gone).append(n)
        self.known = now
        return gone, moved

    def send(self, apt_nums, deleted=False):
        if not apt_nums:
            return True
        path = "/opendental/deleted" if deleted else "/opendental"
        headers = dict(self.agent_headers, **{"Event-Type": "AppointmentDeleted" if deleted else "AppointmentUpdated"})
        if self.cfg.get("customer_key"):         # an install file from before Dec 22: a server from then asks for it
            headers["Authorization"] = f"ODFHIR {self.cfg['customer_key']}"
        try:
            r = self.http.post(self.server + path, json=[{"AptNum": n} for n in apt_nums], headers=headers,
                               timeout=20)
            if r.status_code < 300:
                log.info(f"told the server: {'deleted' if deleted else 'changed'} {apt_nums}")
                return True
            log.warning(f"server answered {r.status_code} to {'deleted' if deleted else 'changed'} {apt_nums}")
        except requests.RequestException as e:
            log.warning(f"server not reachable for changes ({type(e).__name__}); kept for the next round")
        return False

    # ── the program's own moves (own_moves.py) ──

    def run_move(self, apt, to, mover):
        """Runs mover() (the move through Open Dental's windows) with the appointment held; its answer or error is the
        caller's. The move isn't started when the appointment can't be read or written down first."""
        apt = int(apt)
        row = self.read_appointment(apt)
        if row is None:
            raise LookupError(f"appointment {apt} isn't in Open Dental")
        self.moves.begin(apt, row, to)
        try:
            return mover()
        finally:
            self.moves.ended(apt)
            self.check_moves()

    def check_moves(self):
        """Every move that isn't running any more: finished (told as a change) or stuck on the Unscheduled List."""
        for apt in self.moves.to_check():
            try:
                row = self.read_appointment(apt)
                if row is not None and row.get("AptStatus") == "UnschedList":
                    self.moves.stuck(apt)
                    continue
                (self.pending_deleted if row is None else self.pending_changed).add(apt)
                self.moves.release(apt)
            except Exception as e:           # not readable now: held, looked at again next round
                log.warning(f"appointment {apt}: couldn't check the move ({type(e).__name__}); trying again")

    def tell_moves(self):
        for state, apt, m in self.moves.untold():
            body = {"state": state, "apt": apt}
            if state == "stuck":
                body.update({"from": m["was"].get("AptDateTime", ""), "to": m["to"], "patient": {"pat_num": m["pat"]}})
                try:                         # the name only travels to the server's Problems screen, never to a file here
                    p = json.loads(self._run_job({"id": "name", "method": "GET", "path": f"/patients/{m['pat']}"})["text"])
                    body["patient"]["name"] = f"{p.get('FName', '')} {p.get('LName', '')}".strip()
                except Exception:
                    pass
            try:
                r = self.http.post(self.server + "/agent/move", json=body, headers=self.agent_headers, timeout=20)
            except requests.RequestException:
                return                       # said again next round
            if r.status_code == 200 or r.status_code == 404:      # 404: an older server
                self.moves.told(state, apt)
                log.info(f"told the server: the move of appointment {apt} is {state}")

    def flush(self):
        for deleted, box in ((False, self.pending_changed), (True, self.pending_deleted)):
            nums = [n for n in sorted(box) if not self.moves.held(n)]    # being moved by the program: when it's done
            for i in range(0, len(nums), 50):
                part = nums[i:i + 50]
                if self.send(part, deleted=deleted):
                    box.difference_update(part)

    def watch_once(self):
        try:
            if not self.reader:
                raise RuntimeError("no database user yet")
            self.pending_changed.update(self.changed_since())
            if time.time() - self.last_full >= float(self.cfg["full_scan_seconds"]):
                gone, moved = self.deleted_since()
                self.pending_deleted.update(gone)
                self.pending_changed.update(moved)
                self.last_full = time.time()
        except Exception as e:      # one bad answer must never stop the watching
            log.warning(f"change check failed: {type(e).__name__}: {str(e)[:200]}")
        try:
            self.check_moves()
            self.tell_moves()
        except Exception as e:
            log.warning(f"checking the program's own moves failed: {type(e).__name__}: {str(e)[:200]}")
        self.flush()

    def watch_loop(self):
        while not self.stop.is_set():
            self.watch_once()
            self.stop.wait(float(self.cfg["watch_seconds"]))

    # ── 3. Updating itself (Dec 15) ──

    def update_once(self, exe=None):
        """Asks the server for a newer program; when there is one and its SHA-256 matches, puts it in place and
        returns True (the caller then exits with an error code, so the Windows service starts the new one). Only
        the installed copy updates itself (the service's), never one run by hand from a build folder."""
        exe = exe or sys.executable
        if not str(self.cfg.get("auto_update", True)).lower() in ("true", "1", "yes"):
            return False
        r = self.http.get(self.server + "/agent/update", headers=self.agent_headers, timeout=20)
        if r.status_code != 200:
            return False
        rel = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        new = str(rel.get("version") or "")
        if not new or _vt(new) <= _vt(VERSION) or not rel.get("sha256"):
            return False
        folder = os.path.dirname(os.path.abspath(exe))
        part = os.path.join(folder, "ProfoundAgent.new.exe")
        import hashlib
        digest, size = hashlib.sha256(), 0
        total = int(rel.get("size") or 0)
        self._updating_to = new
        self.update_progress("downloading", 0)
        with self.http.get(self.server + "/agent/update/file", headers=self.agent_headers, timeout=300,
                           stream=True) as d:
            if d.status_code != 200:
                self.update_progress("failed", reason="the server didn't send the file")
                return False
            total = total or int(d.headers.get("content-length") or 0)
            sent_pct, sent_at = 0, time.time()
            with open(part, "wb") as f:
                for chunk in d.iter_content(256 << 10):
                    digest.update(chunk)
                    size += len(chunk)
                    f.write(chunk)
                    pct = int(100 * size / total) if total else 0
                    if pct >= sent_pct + 5 or time.time() - sent_at >= 2:   # a few reports, not one per chunk
                        sent_pct, sent_at = pct, time.time()
                        self.update_progress("downloading", min(pct, 100))
        self.update_progress("checking")
        if digest.hexdigest() != str(rel["sha256"]).lower() or (rel.get("size") and size != int(rel["size"])):
            os.remove(part)
            log.warning(f"Update to {new} not used: the download didn't match (it's tried again later).")
            self.update_progress("failed", reason="the download was damaged")
            return False
        old = os.path.join(folder, "ProfoundAgent.old.exe")
        try:
            if os.path.exists(old):
                os.remove(old)
        except OSError:
            pass
        os.replace(exe, old)              # Windows lets a running program be renamed, not overwritten
        os.replace(part, exe)
        log.info(f"Updated from {VERSION} to {new}: restarting with the new version.")
        self.update_progress("restarting")
        return True

    def update_progress(self, stage, percent=None, reason=None):
        """Dec 20: tells the dashboard how the update is going (its progress line). Never stops the update."""
        try:
            self.http.post(self.server + "/agent/update/progress", headers=self.agent_headers, timeout=5,
                           json={"stage": stage, "percent": percent, "reason": reason,
                                 "version": getattr(self, "_updating_to", "") or ""})
        except Exception:
            pass

    def _nap(self, seconds):
        """Waits `seconds`, or less when the server says a newer program is waiting, or the program stops."""
        end = time.time() + seconds
        while not self.stop.is_set() and time.time() < end:
            if self.update_now.wait(min(5.0, max(0.05, end - time.time()))):
                self.update_now.clear()
                return

    def update_loop(self):
        self._nap(UPDATE_FIRST_SECONDS)
        while not self.stop.is_set():
            self._updating_to = ""
            try:
                if self.update_once():
                    self.hidden.lock.acquire()   # a job in Open Dental is finished first; none starts after it
                    self.exit_code = 3       # not 0: the Windows service restarts the program (the new one)
                    self.stop.set()
                    return
            except Exception as e:
                log.warning(f"update check failed: {type(e).__name__}: {str(e)[:150]}")
                if self._updating_to:        # it failed during the download, not just the check
                    self.update_progress("failed", reason="the download stopped")
            self._nap(UPDATE_EVERY_SECONDS)

    # ── Start / check ──

    def installed(self):
        """Running as the installed copy (the Windows service's), not a build run by hand."""
        try:
            import installer
        except ImportError:
            from agent import installer
        return getattr(sys, "frozen", False) and os.path.normcase(HERE) == os.path.normcase(installer.INSTALL_DIR)

    def hello(self):
        r = self.http.get(self.server + "/agent/hello", headers=dict(self.agent_headers), timeout=20)
        return r.status_code, (r.json() if r.headers.get("content-type", "").startswith("application/json") else {})

    def run(self):
        log.info(f"Profound Agent {VERSION} starting for clinic '{self.cfg['clinic']}' -> {self.cfg['server']}")
        try:
            import health as _health
        except ImportError:
            from agent import health as _health
        self.health = _health.Health(self, version=VERSION, folder=HERE)   # next to the program (not a temp folder)
        handler = _HealthErrors(self.health)
        log.addHandler(handler)
        threads = [threading.Thread(target=self.jobs_loop, name="jobs", daemon=True),
                   threading.Thread(target=self.health.loop, args=(self.stop,), name="health", daemon=True)]
        if self.oryx:
            threads.append(threading.Thread(target=self.oryx.keep_loop, args=(self.stop,), name="oryx", daemon=True))
        else:
            threads.append(threading.Thread(target=self.watch_loop, name="watch", daemon=True))
        if self.hidden.enabled() and not self.oryx:
            threads.append(threading.Thread(target=self.hidden.keep_loop, args=(self.stop, self.hidden_ready),
                                            name="opendental", daemon=True))
        if self.installed():
            for name in os.listdir(HERE):              # left by the last update, or by the setup
                if re.fullmatch(r"ProfoundAgent(Service)?(\.\d+)?\.old\.exe", name):
                    _remove_quietly(os.path.join(HERE, name))
            threads.append(threading.Thread(target=self.update_loop, name="update", daemon=True))
        for t in threads:
            t.start()
        while not self.stop.is_set():
            self.stop.wait(1)
        # First of all, before anything that takes time: Windows gives a program 5 to 20 seconds when it shuts down
        try:
            self.health.goodbye()    # Dec 20: "stopped properly at ..." (Windows shutting down, an update, a stop)
        except Exception:
            pass
        self.said_goodbye.set()
        self.pool.shutdown(wait=False)
        self.job_pool.shutdown(wait=False)
        for t in threads:
            if t.name == "oryx":
                t.join(12)                       # its window closes properly
        if self.hidden.enabled() and not self.oryx:
            self.hidden.ask_to_stop()            # the hidden Open Dental closes properly
        log.info("Profound Agent stopped")
        log.removeHandler(handler)


class _HealthErrors(logging.Handler):
    """The program's own warnings and errors go into the health report (cut short, no patient details)."""
    def __init__(self, health):
        super().__init__(level=logging.WARNING)
        self.health = health

    def emit(self, record):
        try:
            self.health.error(record.getMessage())
        except Exception:
            pass


def make_reader(cfg):
    db = dict(DEFAULTS["database"], **(cfg.get("database") or {}))
    if not str(db.get("user") or "").strip():
        return None

    def connect():
        import pymysql
        return pymysql.connect(host=db["host"], port=int(db.get("port") or 3306), user=db["user"],
                               password=str(db.get("password") or ""), database=db.get("name") or "opendental",
                               connect_timeout=10, read_timeout=60, charset="utf8mb4")
    return od_db.Reader(connect)


RO_USER = "profound_ro"
OD_USER = "profound_od"          # the hidden Open Dental's own way into its database (hidden_od.py)
OD_RIGHTS = "SELECT, INSERT, UPDATE, DELETE, CREATE TEMPORARY TABLES, LOCK TABLES"


def setup_database(cfg, admin_user=None, admin_password=None, connect=None, save=True, quiet=False):
    """Makes the agent's READ-ONLY database user (SELECT on Open Dental's database, nothing else) and writes it into
    agent.json. Asks once for a database administrator's login (typed hidden, never saved). Returns True when done."""
    import getpass
    import secrets
    db = dict(DEFAULTS["database"], **(cfg.get("database") or {}))
    name = str(db.get("name") or "opendental")
    say = (lambda m: log.info(m)) if quiet else print
    if not __import__("re").fullmatch(r"[A-Za-z0-9_]+", name):
        say("The database name in agent.json looks wrong.")
        return False
    if admin_user is None:
        print("This makes a database user that can ONLY READ Open Dental's data, for the Profound Agent.")
        print("It needs a database administrator's login once (often 'root' and the MySQL password Open Dental "
              "uses). It isn't saved anywhere.")
        admin_user = input("Administrator user [root]: ").strip() or "root"
    if admin_password is None:
        admin_password = getpass.getpass("Administrator password (hidden): ")
    if connect is None:
        def connect():
            import pymysql
            return pymysql.connect(host=db["host"], port=int(db.get("port") or 3306), user=admin_user,
                                   password=admin_password, connect_timeout=10, autocommit=True)
    password = secrets.token_urlsafe(24)
    try:
        con = connect()
        cur = con.cursor()
        cur.execute(f"SHOW TABLES FROM `{name}` LIKE 'appointment'")
        if not cur.fetchall():
            say(f"There's no Open Dental database called '{name}' here: check 'database' > 'name' in agent.json.")
            return False
        for host in ("localhost", "127.0.0.1"):
            cur.execute(f"DROP USER IF EXISTS '{RO_USER}'@'{host}'")
            cur.execute(f"CREATE USER '{RO_USER}'@'{host}' IDENTIFIED BY %s", (password,))
            cur.execute(f"GRANT SELECT ON `{name}`.* TO '{RO_USER}'@'{host}'")
        con.close()
    except Exception as e:
        say(f"Couldn't make the read-only database user: {type(e).__name__}: {str(e)[:200]}")
        if not quiet:
            print("Check the administrator login, and that MySQL/MariaDB runs on this computer.")
        return False
    db.update(user=RO_USER, password=password)
    cfg["database"] = db
    if save:
        path = cfg.get("_path") or os.path.join(HERE, "agent.json")
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        data["database"] = db
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        with open(os.path.join(os.path.dirname(path), DB_FILE), "w", encoding="utf-8") as f:
            json.dump(db, f, indent=2)
    if quiet:
        log.info(f"The read-only database user '{RO_USER}' was made by itself.")
    else:
        print(f"Done: the read-only user '{RO_USER}' is made and saved in agent.json (its password too; nobody needs "
              f"to know it). Now run:  ProfoundAgent.exe check")
    return True


def open_dental_users(cfg):
    """Open Dental's users (Setup > Security) for the installer's list: [(name, has a password)]. [] when the data can't be
    read. Only whether there's a password is asked, never what's kept about it."""
    db = cfg.get("database") or {}
    if not db.get("user"):
        return []
    try:
        import pymysql
        con = pymysql.connect(host=db.get("host") or "127.0.0.1", port=int(db.get("port") or 3306), user=db["user"],
                              password=db.get("password") or "", database=db.get("name") or "opendental", connect_timeout=10)
        try:
            cur = con.cursor()
            cur.execute("SELECT UserName, Password NOT IN ('', 'None$$') FROM userod WHERE IsHidden=0 ORDER BY UserName")
            return list({str(n).strip(): bool(has) for n, has in cur.fetchall() if str(n or "").strip()}.items())
        finally:
            con.close()
    except Exception as e:
        log.info(f"Open Dental's users couldn't be listed ({type(e).__name__})")
        return []


def make_open_dental_db_user(cfg, admin_user, admin_password, connect=None):
    """The database user the hidden Open Dental opens its database with (Open Dental's own rights on its own database, no
    other). Returns its password, or "" when that login can't make it. Nothing is written in agent.json."""
    import re
    import secrets
    db = dict(DEFAULTS["database"], **(cfg.get("database") or {}))
    name = str(db.get("name") or "opendental")
    if not re.fullmatch(r"[A-Za-z0-9_]+", name):
        return ""
    if connect is None:
        def connect():
            import pymysql
            return pymysql.connect(host=db["host"], port=int(db.get("port") or 3306), user=admin_user,
                                   password=admin_password, connect_timeout=10, autocommit=True)
    password = secrets.token_urlsafe(24)
    try:
        con = connect()
        cur = con.cursor()
        cur.execute(f"SHOW TABLES FROM `{name}` LIKE 'appointment'")
        if not cur.fetchall():
            return ""
        for host in ("localhost", "127.0.0.1"):
            cur.execute(f"DROP USER IF EXISTS '{OD_USER}'@'{host}'")
            cur.execute(f"CREATE USER '{OD_USER}'@'{host}' IDENTIFIED BY %s", (password,))
            cur.execute(f"GRANT {OD_RIGHTS} ON `{name}`.* TO '{OD_USER}'@'{host}'")
        con.close()
        return password
    except Exception as e:
        log.info(f"the hidden Open Dental's database user couldn't be made with that login ({type(e).__name__})")
        return ""


# ── Dec 15: the database user made BY ITSELF at the first start (nobody types anything at the clinic) ──
OD_DIRS = [r"C:\Program Files (x86)\Open Dental", r"C:\Program Files\Open Dental", r"C:\Open Dental"]
OD_CONFIGS = [os.path.join(d, "FreeDentalConfig.xml") for d in OD_DIRS] + [
    os.path.join(d, sub, "OpenDentalWebConfig.xml") for d in OD_DIRS
    for sub in ("OpenDentalAPIService", "OpenDentalEConnector")]


def open_dental_logins(paths=None):
    """The database logins Open Dental itself uses on this computer, read from its own settings files (they stay on
    this computer: never sent, never logged). Only plain ones: a password Open Dental keeps scrambled
    (MySQLPassHash) can't be used. [{"host", "name", "user", "password"}], best first."""
    import xml.etree.ElementTree as ET
    found = []
    for path in paths or OD_CONFIGS:
        try:
            root = ET.parse(path).getroot()
        except (OSError, ET.ParseError):
            continue
        vals = {}
        for el in root.iter():
            tag = el.tag.split("}")[-1].lower()
            if tag in ("computername", "database", "user", "password", "mysqlpasshash") and tag not in vals:
                vals[tag] = (el.text or "").strip()
        if not vals.get("user") or vals.get("mysqlpasshash") and not vals.get("password"):
            continue
        host = vals.get("computername") or "127.0.0.1"
        if host.lower() in ("localhost", socket.gethostname().lower()):
            host = "127.0.0.1"
        login = {"host": host, "name": vals.get("database") or "opendental", "user": vals["user"],
                 "password": vals.get("password") or ""}
        if login not in found:
            found.append(login)
    return found


def auto_setup_database(cfg, logins=None, connect_for=None, warn=True):
    """At the start: when there's no read-only database user yet, make it with Open Dental's own login. Returns
    "ready" (one already set), "made", or "needs a hand" (the setup then asks for the database's password)."""
    if str((cfg.get("database") or {}).get("user") or "").strip():
        return "ready"
    for login in (open_dental_logins() if logins is None else logins):
        db = dict(DEFAULTS["database"])
        db.update(cfg.get("database") or {})
        db.update(host=login["host"], name=login["name"])
        trial = dict(cfg, database=db)
        connect = connect_for(login) if connect_for else None
        if setup_database(trial, login["user"], login["password"], connect=connect, save=True, quiet=True):
            cfg["database"] = trial["database"]
            return "made"
    if warn:                                   # the installer says it in plain words itself (Dec 15)
        log.warning("The read-only database user couldn't be made by itself (Open Dental's database login isn't readable "
                    "here): open the Profound program on this computer to give it.")
    return "needs a hand"


def check(agent):
    """Plain checks, one line each. Returns True when everything works."""
    ok = True

    def line(good, text):
        nonlocal ok
        ok = ok and good
        print(("  OK    " if good else "  FAIL  ") + text)

    print(f"Profound Agent {VERSION} - checking (settings: {agent.cfg['_path']})")
    if agent.oryx:
        there = os.path.exists(agent.oryx.command[0])
        line(there, "the Oryx window is here" if there else "ProfoundOryx.exe isn't here (agent\\oryx\\build.cmd makes it)")
        return _check_server(agent, line) and ok
    try:
        if not agent.reader:
            raise RuntimeError("no database user in agent.json: open the Profound program to set it up")
        n = len(agent.reader.operatories({}))
        line(True, f"Open Dental's database can be read ({n} operatories)")
        try:
            line(*((True, "the database user can only read (as it must)") if od_db.read_only(agent.reader.grants()) else
                   (False, "the database user can do MORE than read: give the agent a read-only user (see README)")))
        except Exception:
            print("        note: couldn't list the database user's rights")
        rows, _now = agent.reader.changed_since(stamp(datetime.now() - timedelta(days=1)))
        line(True, f"changes can be read ({len(rows)} appointment(s) changed in the last 24 hours)")
    except Exception as e:
        line(False, f"Open Dental's database can't be read ({type(e).__name__}: {str(e)[:150]})")
    line(agent.hidden.enabled(), "the Open Dental sign-in is kept on this computer" if agent.hidden.enabled() else
         "no Open Dental sign-in here (only the installed copy has one): open the Profound program to give it")
    return _check_server(agent, line) and ok


def _check_server(agent, line):
    good = True
    try:
        code, body = agent.hello()
        good = code == 200
        if code == 200:
            line(True, f"the server knows this agent (clinic '{body.get('clinic')}', route '{body.get('route')}')")
            if body.get("route") == "cloud" and not agent.oryx:
                print("        note: the server still uses Open Dental's cloud for this clinic (it changes by itself once "
                      "this computer is connected)")
        elif code == 401:
            line(False, "the server refused the agent token (agent_token here must equal the clinic's AGENT_TOKEN)")
        else:
            line(False, f"the server answered {code} (is 'clinic' right in agent.json?)")
    except requests.RequestException as e:
        good = False
        line(False, f"the server can't be reached at {agent.server} ({type(e).__name__})")
    return good


def main(argv=None):
    p = argparse.ArgumentParser(prog="ProfoundAgent", description="Profound Agent for Open Dental")
    p.add_argument("command", nargs="?", default=None,
                   choices=["run", "check", "once", "setup-database", "install", "uninstall"])
    p.add_argument("--config", help="path to agent.json (default: next to the program)")
    p.add_argument("--from", dest="src", help=argparse.SUPPRESS)       # the installer, restarted as administrator
    p.add_argument("--here", action="store_true", help=argparse.SUPPRESS)        # install even if the data is elsewhere
    p.add_argument("--removed", help=argparse.SUPPRESS)      # uninstall: started by Windows after the clinic was removed
    p.add_argument("--text", action="store_true", help="install: ask in this window, not in one of its own")
    a = p.parse_args(argv)
    if a.command is None:
        # Dec 15: double-clicked where it was downloaded (not its installed folder): it installs itself
        try:
            import installer
        except ImportError:
            from agent import installer
        frozen = getattr(sys, "frozen", False)
        a.command = "install" if frozen and os.path.normcase(HERE) != os.path.normcase(installer.INSTALL_DIR) else "run"
    if a.command in ("install", "uninstall"):
        try:
            import installer
        except ImportError:
            from agent import installer
        if a.command == "uninstall" and a.removed is not None:       # nobody is there to read or press anything
            try:
                return 0 if installer.uninstall_removed(a.removed) else 1
            except Exception:
                return 1
        try:
            if a.command == "install" and not a.text and getattr(sys, "frozen", False):
                window = None
                try:
                    try:
                        import setup_window
                    except ImportError:
                        from agent import setup_window
                    window = setup_window.Window(lambda front: installer.install(a.src or HERE, here=a.here, front=front))
                except Exception as e:         # no window on this computer: in plain text instead
                    _show_console()
                    print(f"(The setup window couldn't open: {type(e).__name__})")
                if window:
                    return 0 if window.run() else 1
            _show_console()
            ok = (installer.install(a.src or HERE, here=a.here) if a.command == "install"
                  else installer.uninstall())
        except Exception as e:                 # never a window that closes on an error nobody could read
            print(f"Something went wrong: {type(e).__name__}: {str(e)[:300]}")
            print("Tell Profound what this says.")
            ok = False
        if ok == installer.ELEVATED:          # Dec 15: the first window had nothing to say; it just closes
            return 0
        if getattr(sys, "frozen", False):
            input("\nPress Enter to close this window.")
        return 0 if ok else 1
    if a.command != "run":
        _show_console()
    if a.command != "run" and _own_console():
        import atexit                          # Dec 15: started with administrator rights, Windows opened a window
        atexit.register(lambda: input("\nPress Enter to close this window."))   # of its own: keep it readable
    cfg = load_config(a.config)
    if a.command in ("run", "check"):
        if a.command == "run":
            alone = getattr(sys, "frozen", False)
            if alone:                            # the service's tool keeps no log: nobody reads what is printed
                sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
            setup_logging(console=not alone)
            _one_of_us()
        if not is_oryx(cfg):
            auto_setup_database(cfg)
    agent = Agent(cfg)
    if a.command == "check":
        good = check(agent)
        print("Everything works." if good else "Something needs fixing (see FAIL above).")
        return 0 if good else 1
    if a.command == "setup-database":
        return 0 if setup_database(cfg) else 1
    if a.command == "once":
        agent.since = stamp(datetime.now() - timedelta(hours=1))
        print("changed in the last hour:", agent.changed_since())
        agent.deleted_since()
        print(f"appointments from {cfg['days_back']} day(s) back to {cfg['days_ahead']} days ahead: {len(agent.known)}")
        return 0
    signal.signal(signal.SIGINT, lambda *_: agent.stop.set())
    signal.signal(signal.SIGTERM, lambda *_: agent.stop.set())
    _listen_to_windows(agent)
    agent.run()
    return agent.exit_code


if __name__ == "__main__":
    sys.exit(main())
