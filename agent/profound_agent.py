"""
Profound Agent: runs on the clinic's main computer (the one with Open Dental's database and API Service), so the
Profound server never needs Open Dental's cloud (api.opendental.com / the eConnector).

WHAT IT DOES
  1. Runs the server's Open Dental requests here. It waits on the server for work (GET /c/<clinic>/agent/jobs),
     sends each request to Open Dental's API Service on this computer (http://127.0.0.1:30223/api/v1) and posts the
     answer back (POST /c/<clinic>/agent/results). Bookings, moves, reads: exactly what the server does today.
  2. Tells the server when something changes in Open Dental. Every few seconds it asks the API Service which
     appointments changed (DateTStamp) and posts them to the server's existing Open Dental address
     (/c/<clinic>/opendental), the same way Open Dental's own events do. Every minute it also checks whether an
     appointment disappeared (deleted) and says so. An appointment the program itself is moving is told once, when the
     move is finished (own_moves.py), never as cancelled.
  3. Where the clinic gave its own Open Dental sign-in (the installer asks), writing doesn't need Open Dental's API:
     the server sends whole jobs (/profound/job) and Open Dental itself does them, on a desktop nobody sees
     (hidden_od.py). One Open Dental is kept ready from the moment Windows starts. Reads then come from the database.
  The clinic needs no open port: the agent always calls the server, never the other way round.

RUN
  ProfoundAgent.exe check     checks Open Dental's API Service here and the server, then stops
  ProfoundAgent.exe run       runs for good (what the Windows service does)
  ProfoundAgent.exe once      one look for changes, prints what it would send, sends nothing
  ProfoundAgent.exe setup-database   makes the read-only database user (asks an administrator login once)
  ProfoundAgent.exe compare   the same reads from the API Service and the database, side by side (names only)
  (python profound_agent.py ... works the same while developing)

SETTINGS: agent.json next to the program (or --config <path>). See agent.example.json.
LOG: agent.log next to the program. It never holds keys or patient names: only appointment numbers.
"""
import argparse
import json
import logging
import logging.handlers
import os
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

VERSION = "0.6.0"
PAGE = 100                       # Open Dental answers lists in pages; a full page means "ask for the next one"
HERE = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
log = logging.getLogger("profound_agent")

DEFAULTS = {
    "server": "https://profound-connector.onrender.com",
    "clinic": "",
    "agent_token": "",
    "developer_key": "",
    "customer_key": "",
    "opendental": "http://127.0.0.1:30223/api/v1",
    "watch_seconds": 5,          # how often changed appointments are looked for
    "full_scan_seconds": 60,     # how often deleted appointments are looked for
    "days_back": 1,
    "days_ahead": 120,
    "workers": 4,                # server requests run at the same time (the booking form asks several at once)
    # Open Dental's database, read with a READ-ONLY user (see README): reads keep working when the API Service
    # can't answer (its key check needs Open Dental's servers every six hours). Leave "user" empty to switch it off.
    "database": {"host": "127.0.0.1", "port": 3306, "name": "opendental", "user": "", "password": ""},
    # "fallback": reads go to the API Service, and to the database when it can't answer (default)
    # "first": reads go to the database, and to the API Service for anything it doesn't know
    # "off": the database is never used
    "database_reads": "fallback",
}
API_DOWN_SECONDS = 300           # after the API Service failed a read, reads use the database for this long
REQUIRED = ("server", "clinic", "agent_token", "developer_key", "customer_key")


def load_config(path=None):
    path = path or os.path.join(HERE, "agent.json")
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    cfg = dict(DEFAULTS)
    cfg.update({k: v for k, v in data.items() if v not in (None, "")})
    missing = [k for k in REQUIRED if not str(cfg.get(k, "")).strip()]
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


def stamp(dt):
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def parse_stamp(text):
    text = str(text or "").strip().replace("T", " ")[:19]
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


_KEY_WORDS = ("credential", "key", "licens", "validat", "authoriz", "unauthor", "econnector", "not enabled",
              "subscription", "hq", "connect to open dental", "unable to process request")


UPDATE_FIRST_SECONDS = 120      # the first look for a newer program, after the start
UPDATE_EVERY_SECONDS = 3600


def _vt(v):
    try:
        return tuple(int(x) for x in str(v).strip().split("."))
    except ValueError:
        return ()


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


def _sounds_like_keys(text):
    """The API Service's answer says it couldn't confirm the keys / reach Open Dental's servers."""
    t = str(text or "").lower()
    return any(w in t for w in _KEY_WORDS)


def _short(text, n=120):
    """The first words of the API Service's refusal, for the log (its error messages hold no patient details)."""
    return " ".join(str(text or "").split())[:n]


class Agent:
    def __init__(self, cfg, http=None):
        self.cfg = cfg
        self.http = http or requests.Session()
        self.server = cfg["server"].rstrip("/") + (f"/c/{cfg['clinic']}" if cfg.get("clinic") else "")
        self.od = cfg["opendental"].rstrip("/")
        self.od_headers = {"Authorization": f"ODFHIR {cfg['developer_key']}/{cfg['customer_key']}",
                           "Content-Type": "application/json"}
        self.agent_headers = {"X-Agent-Token": cfg["agent_token"], "X-Agent-Version": VERSION,
                              "X-Agent-Computer": socket.gethostname()}
        self.stop = threading.Event()
        self.since = None            # appointments changed after this (Open Dental's own clock)
        self.recent = {}             # AptNum -> DateTStamp already told to the server
        self.known = None            # AptNums in the window at the last full scan
        self.pending_changed = set()  # not delivered yet (server unreachable): sent again next round
        self.pending_deleted = set()
        self.last_full = 0.0          # the last look for deleted appointments
        self.pool = ThreadPoolExecutor(max_workers=int(cfg.get("workers", 4)))
        self.reader = make_reader(cfg)
        self.db_mode = str(cfg.get("database_reads") or "fallback").lower() if self.reader else "off"
        self.api_down_until = 0.0     # the API Service failed a read: the database answers reads until then
        self.exit_code = 0            # 3 after an update: the Windows service starts the new program
        self.api_ok_at, self.api_error = None, ""   # the API Service's last good answer / last trouble (health)
        self.health = None            # health.Health while running (Dec 20)
        self._updating_to = ""            # the version being downloaded (update progress)
        self.moves = own_moves.OwnMoves(os.path.join(HERE, own_moves.FILE))   # the program's own moves (Dec 22)
        self.hidden = hidden_od.HiddenOD(os.path.join(HERE, "od"), bundled=_packed(hidden_od.EXE))
        self.writes_itself = self.hidden.enabled()    # Open Dental does the writes, not its API Service (Dec 22)
        if self.writes_itself:
            self.agent_headers["X-Agent-Writes"] = "program"      # the server then sends whole jobs
            if self.reader and self.db_mode == "fallback":
                self.db_mode = "first"
        self.job_pool = ThreadPoolExecutor(max_workers=1)         # those jobs, in the order they came
        self.back_at = 0.0
        self.update_now = threading.Event()   # set when the server says a newer program is waiting (Dec 20)

    # ── Open Dental (the API Service on this computer) ──

    def od_get(self, path, params=None, timeout=30):
        return self.http.get(self.od + path, params=params, headers=self.od_headers, timeout=timeout)

    def od_list(self, path, params):
        rows, offset = [], 0
        while True:
            r = self.od_get(path, dict(params, Offset=offset))
            r.raise_for_status()
            page = r.json()
            page = page if isinstance(page, list) else []
            rows += page
            if len(page) < PAGE:
                return rows
            offset += len(page)

    # ── 1. Running the server's requests ──

    def run_job(self, job):
        """One request of the server. An appointment the program is moving is answered as it was before the move."""
        res = self._run_job(job)
        if (str(job.get("method", "GET")).upper() == "GET" and res.get("status") == 200
                and str(job.get("path", "")).startswith("/appointments") and self.moves.moves):
            try:
                res = dict(res, text=json.dumps(self.moves.as_it_was(json.loads(res["text"]))))
            except ValueError:
                pass
        return res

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
            try:
                if do == "move":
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
        finally:
            self.hidden.lock.release()
        good = a.get("result") in ("done", "already")
        (log.info if good else log.warning)(
            f"job {jid}: {do} -> {a.get('result')} (appointment {a.get('apt') or '-'}, patient {a.get('pat') or '-'}, "
            f"{time.time() - began:.0f} s)" + ("" if good else f": {_short(a.get('why'), 200)}"))
        return {"id": jid, "status": 200, "text": json.dumps(a), "headers": {"Content-Type": "application/json"}}

    def _run_job(self, job):
        jid = job.get("id")
        method = str(job.get("method", "GET")).upper()
        path = str(job.get("path", ""))
        label = f"job {jid}: {job.get('method')} {path.split('?')[0]}"
        reads = method == "GET" or (method == "PUT" and path.split("?")[0] == "/queries/ShortQuery")
        if self.writes_itself and not reads:                      # never half a booking through another door
            log.warning(f"{label}: not done, Open Dental itself does the writes on this computer")
            return {"id": jid, "error": "this computer takes whole jobs, not single changes"}
        use_db = reads and self.db_mode != "off" and (self.db_mode == "first" or time.time() < self.api_down_until)
        if use_db:
            res = self.from_database(jid, method, path, job, label)
            if res:
                return res
        try:
            kw = {"params": job.get("params") or None, "headers": self.od_headers,
                  "timeout": float(job.get("timeout") or 30)}
            if job.get("json") is not None:
                kw["json"] = job["json"]
            r = self.http.request(method, self.od + path, **kw)
            said = _short(r.text) if r.status_code >= 400 else ""
            if r.status_code < 400 or r.status_code == 404:   # for the health report (Dec 20)
                self.api_ok_at = time.time()
            else:
                self.api_error = f"{r.status_code}: {said}"
            if reads and self.db_mode == "fallback" and (r.status_code in (400, 401, 403) or r.status_code >= 500):
                # The API Service answered, but couldn't serve the read: most likely its key check with Open
                # Dental's servers failed (Dec 15: after a restart with Open Dental's servers out of reach it answers
                # 400 to every read). The database can answer it.
                res = self.from_database(jid, method, path, job, label,
                                         why=f"the API Service answered {r.status_code}" + (f": {said}" if said else ""))
                if res:
                    if r.status_code != 400 or _sounds_like_keys(r.text):
                        self.api_down_until = time.time() + API_DOWN_SECONDS
                    return res
            keep = {k: v for k, v in r.headers.items() if k.lower() in ("content-type", "retry-after")}
            log.info(f"{label} -> {r.status_code}" + (f" ({said})" if said else ""))
            return {"id": jid, "status": r.status_code, "text": r.text, "headers": keep}
        except requests.RequestException as e:
            self.api_error = f"didn't answer ({type(e).__name__})"
            if reads and self.db_mode == "fallback":
                res = self.from_database(jid, method, path, job, label,
                                         why=f"the API Service didn't answer ({type(e).__name__})")
                if res:
                    self.api_down_until = time.time() + API_DOWN_SECONDS
                    return res
            log.warning(f"{label}: Open Dental's API Service didn't answer ({type(e).__name__})")
            return {"id": jid, "error": f"Open Dental's API Service on the clinic's computer didn't answer "
                                        f"({type(e).__name__}). Is the OpenDentalAPIService service running?"}

    def from_database(self, jid, method, path, job, label, why=""):
        """The read answered from Open Dental's database (read-only), or None when it can't be."""
        if not self.reader:
            return None
        try:
            status, data = self.reader.answer(method, path, job.get("params") or {}, job.get("json"))
        except od_db.Unsupported:
            return None
        except Exception as e:       # the database can't be reached: the API Service's own answer stands
            log.warning(f"{label}: the database couldn't answer ({type(e).__name__}: {str(e)[:120]})")
            return None
        log.info(f"{label} -> {status} (database{'; ' + why if why else ''})")
        return {"id": jid, "status": status, "text": json.dumps(data),
                "headers": {"Content-Type": "application/json; charset=utf-8"}}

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
        if r.status_code == 401:
            raise PermissionError("the server refused the agent token (agent_token in agent.json, AGENT_TOKEN on "
                                  "the server)")
        r.raise_for_status()
        jobs = (r.json() or {}).get("jobs") or []
        for job in jobs:
            if str(job.get("path", "")) == "/profound/job":
                self.job_pool.submit(lambda j=job, t=time.time(): self.post_result(self.run_program_job(j, t)))
            else:
                self.pool.submit(lambda j=job: self.post_result(self.run_job(j)))
        return len(jobs)

    def say_back(self, why):
        """Dec 20: tells the server this computer is back (started, or the server reachable again), so it writes
        what waited for Open Dental at once. Raises when the server can't be reached (said again on the next try)."""
        self.back_at = time.time()
        r = self.http.post(self.server + "/agent/back", json={"why": why}, headers=self.agent_headers, timeout=10)
        if r.status_code == 404:
            return                             # an older server: it notices by itself
        r.raise_for_status()
        log.info(f"Told the server this computer is back ({why}).")

    def hidden_ready(self):
        """Open Dental is ready for jobs: what waited for it is written now. The server hears one "back" in 20 seconds."""
        self.stop.wait(max(0.0, self.back_at + 21 - time.time()))
        if not self.stop.is_set():
            self.say_back("Open Dental is ready")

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
            except (requests.RequestException, ValueError) as e:
                if self.health:
                    self.health.net_failed()
                back = back or "the server is reachable again"
                log.warning(f"server not reachable for jobs ({type(e).__name__}); again in {delay} s")
                self.stop.wait(delay)
                delay = min(delay * 2, 60)

    # ── 2. Telling the server what changed ──

    def changed_since(self):
        if self.reader and self.db_mode != "off":
            try:
                return self._changed_since_db()
            except Exception as e:
                log.warning(f"change check: the database couldn't answer ({type(e).__name__}); asking the API Service")
        return self._changed_since_api()

    def _changed_since_db(self):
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

    def _changed_since_api(self):
        """AptNums whose appointment changed since the last look (Open Dental's DateTStamp)."""
        if self.since is None:
            self.since = stamp(datetime.now() - timedelta(minutes=5))   # same computer as Open Dental's database
        asked_at = datetime.now()
        rows = self.od_list("/appointments", {"DateTStamp": self.since})
        newest = None
        fresh = []
        for row in rows:
            n = row.get("AptNum")
            if n is None:
                continue
            ts = str(row.get("DateTStamp") or "")
            if self.recent.get(n) == ts and ts:
                continue          # already told, unchanged since
            self.recent[n] = ts
            fresh.append(int(n))
            for key in ("serverDateTime", "DateTStamp"):
                t = parse_stamp(row.get(key))
                if t and (newest is None or t > newest):
                    newest = t
        # Next look starts 2 s before the newest change seen, so nothing saved in the same second is missed
        # (the same appointment is not sent twice: `recent` remembers what was sent).
        nxt = (newest or asked_at) - timedelta(seconds=2)
        if parse_stamp(self.since) is None or nxt > parse_stamp(self.since):
            self.since = stamp(nxt)
        if len(self.recent) > 5000:
            self.recent = dict(list(self.recent.items())[-2000:])
        return fresh

    def deleted_since(self):
        if self.reader and self.db_mode != "off":
            try:
                return self._deleted_since_db()
            except Exception as e:
                log.warning(f"deletion check: the database couldn't answer ({type(e).__name__}); asking the API Service")
        return self._deleted_since_api()

    def _deleted_since_db(self):
        today = datetime.now().date()
        now = self.reader.window(str(today - timedelta(days=int(self.cfg["days_back"]))),
                                 str(today + timedelta(days=int(self.cfg["days_ahead"]))))
        gone, moved = [], []
        if self.known is not None:
            for n in sorted(self.known - now):
                (moved if self.reader.exists(n) else gone).append(n)
        self.known = now
        return gone, moved

    def _deleted_since_api(self):
        """AptNums that were in the window at the last scan and are gone from Open Dental now."""
        today = datetime.now().date()
        rows = self.od_list("/appointments", {"dateStart": str(today - timedelta(days=int(self.cfg["days_back"]))),
                                              "dateEnd": str(today + timedelta(days=int(self.cfg["days_ahead"])))})
        now = {int(r["AptNum"]) for r in rows if r.get("AptNum") is not None}
        gone, moved = [], []
        if self.known is not None:
            for n in sorted(self.known - now):
                r = self.od_get(f"/appointments/{n}")
                if r.status_code == 404:
                    gone.append(n)
                elif r.status_code < 400:
                    moved.append(n)     # still exists, moved out of the window: an ordinary change
        self.known = now
        return gone, moved

    def send(self, apt_nums, deleted=False):
        if not apt_nums:
            return True
        path = "/opendental/deleted" if deleted else "/opendental"
        headers = {"Authorization": self.od_headers["Authorization"],
                   "Event-Type": "AppointmentDeleted" if deleted else "AppointmentUpdated",
                   "X-Agent-Version": VERSION}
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

    def read_appointment(self, apt):
        """The appointment now, or None when it's deleted. Raises when Open Dental can't be read."""
        if self.reader and self.db_mode != "off":
            try:
                status, row = self.reader.answer("GET", f"/appointments/{apt}")
                return row if status == 200 else None
            except Exception as e:
                log.warning(f"appointment {apt}: the database couldn't answer ({type(e).__name__}); asking the API Service")
        r = self.od_get(f"/appointments/{apt}")
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()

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
            self.pending_changed.update(self.changed_since())
            if time.time() - self.last_full >= float(self.cfg["full_scan_seconds"]):
                gone, moved = self.deleted_since()
                self.pending_deleted.update(gone)
                self.pending_changed.update(moved)
                self.last_full = time.time()
        except requests.RequestException as e:
            log.warning(f"Open Dental's API Service didn't answer ({type(e).__name__}); trying again")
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
        r = self.http.get(self.server + "/agent/hello", headers=self.agent_headers, timeout=20)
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
                   threading.Thread(target=self.watch_loop, name="watch", daemon=True),
                   threading.Thread(target=self.health.loop, args=(self.stop,), name="health", daemon=True)]
        if self.writes_itself:
            threads.append(threading.Thread(target=self.hidden.keep_loop, args=(self.stop, self.hidden_ready),
                                            name="opendental", daemon=True))
        if self.installed():
            _remove_quietly(os.path.join(HERE, "ProfoundAgent.old.exe"))   # left by the last update
            threads.append(threading.Thread(target=self.update_loop, name="update", daemon=True))
        for t in threads:
            t.start()
        while not self.stop.is_set():
            self.stop.wait(1)
        self.pool.shutdown(wait=False)
        self.job_pool.shutdown(wait=False)
        if self.writes_itself:
            self.hidden.ask_to_stop()            # the hidden Open Dental closes properly
        log.info("Profound Agent stopped")
        try:
            self.health.goodbye()    # Dec 20: "stopped properly at ..." (Windows shutting down, an update, a stop)
        except Exception:
            pass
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


def _port(url):
    try:
        from urllib.parse import urlparse
        return urlparse(url).port
    except ValueError:
        return None


def describe_port(url):
    p = _port(url)
    if p == 30223:
        return "Open Dental's API Service (port 30223)"
    if p == 30222:
        return "Open Dental's Local API (port 30222, only while Open Dental is open)"
    return "Open Dental's API"


IS_WINDOWS = os.name == "nt"
API_SERVICE_DIR = r"C:\Program Files (x86)\Open Dental\OpenDentalAPIService"
ECONNECTOR_DIR = r"C:\Program Files (x86)\Open Dental\OpenDentalEConnector"


def port_hints(url, err):
    """What to look at when Open Dental doesn't answer: the plain causes found on a real computer (Dec 14)."""
    p = _port(url)
    refused = isinstance(err, requests.ConnectionError) and not isinstance(err, requests.Timeout)
    if p == 30222:
        hints = ["The Local API runs only while Open Dental is open and signed in on this computer (only the first",
                 "Open Dental window opens it). For a clinic, use the API Service: http://127.0.0.1:30223/api/v1"]
        if "localhost" in url:
            hints.append("Tip: use 127.0.0.1 instead of localhost in agent.json (some computers refuse localhost's "
                         "IPv6 address).")
        return hints
    hints = ["In Open Dental: Setup > Advanced Setup > API: 'Enabled' must be ticked and the key enabled.",
             "Tools > Misc Tools > Service Manager: OpenDentalAPIService installed and running."]
    if refused or p == 30223:
        cfg = os.path.join(API_SERVICE_DIR, "OpenDentalWebConfig.xml")
        if IS_WINDOWS and os.path.isdir(API_SERVICE_DIR) and not os.path.exists(cfg):
            hints += ["FOUND THE CAUSE: the API Service has no settings file, so it can't reach the database and",
                      f"never opens its port (it still shows 'Running'). Missing: {cfg}",
                      "Fix (PowerShell as administrator):",
                      f'  Copy-Item "{os.path.join(ECONNECTOR_DIR, "OpenDentalWebConfig.xml")}" "{cfg}"',
                      "  Restart-Service OpenDentalAPIService"]
        else:
            hints += ["If the service shows 'Running' but nothing listens (netstat -ano | findstr \":30223\"), its log",
                      f"says why: {os.path.join(API_SERVICE_DIR, 'Logger', 'APIService')}",
                      "A missing OpenDentalWebConfig.xml in its folder is the usual cause: copy it from the",
                      "OpenDentalEConnector folder, then Restart-Service OpenDentalAPIService."]
    if "localhost" in url:
        hints.append("Tip: use 127.0.0.1 instead of localhost in agent.json (some computers refuse localhost's IPv6 address).")
    return hints


def make_reader(cfg):
    db = dict(DEFAULTS["database"], **(cfg.get("database") or {}))
    if not str(db.get("user") or "").strip() or str(cfg.get("database_reads") or "").lower() == "off":
        return None

    def connect():
        import pymysql
        return pymysql.connect(host=db["host"], port=int(db.get("port") or 3306), user=db["user"],
                               password=str(db.get("password") or ""), database=db.get("name") or "opendental",
                               connect_timeout=10, read_timeout=60, charset="utf8mb4")
    return od_db.Reader(connect)


COMPARE_SKIP = {"serverDateTime", "SSN"}      # the SSN never leaves the clinic's computer through the agent


def _id_key(rows):
    """The field that names each row: the first of these present in every row AND different in every row
    (procedures share their AptNum, so they are matched by ProcNum)."""
    for k in ("ProcNum", "PayNum", "RefAttachNum", "ScheduleNum", "AptNum", "PatNum", "OperatoryNum", "ProvNum",
              "DefNum", "ReferralNum", "ProdDay"):
        if rows and all(isinstance(r, dict) and k in r for r in rows) and \
                len({str(r[k]) for r in rows}) == len(rows):
            return k
    return None


def compare_answers(api, db):
    """Field names that differ between the API's answer and the database's (never the values)."""
    notes = []
    a = api if isinstance(api, list) else [api]
    d = db if isinstance(db, list) else [db]
    key = _id_key(a) or _id_key(d)
    if key:
        am = {str(r.get(key)): r for r in a if isinstance(r, dict)}
        dm = {str(r.get(key)): r for r in d if isinstance(r, dict)}
        if set(am) != set(dm):
            notes.append(f"rows differ: API {len(am)}, database {len(dm)} ({len(set(am) - set(dm))} only in the "
                         f"API, {len(set(dm) - set(am))} only in the database)")
        pairs = [(am[k], dm[k]) for k in am if k in dm]
    else:
        if len(a) != len(d):
            notes.append(f"rows differ: API {len(a)}, database {len(d)}")
        pairs = list(zip(a, d))
    missing, extra, differ = {}, {}, {}
    for x, y in pairs:
        if not (isinstance(x, dict) and isinstance(y, dict)):
            continue
        for k in x:
            if k in COMPARE_SKIP:
                continue
            if k not in y:
                missing[k] = missing.get(k, 0) + 1
            elif str(x[k]).strip() != str(y[k]).strip():
                differ[k] = differ.get(k, 0) + 1
        for k in y:
            if k not in x and k not in COMPARE_SKIP:
                extra[k] = extra.get(k, 0) + 1
    if differ:
        notes.append("different values in: " + ", ".join(f"{k} ({n})" for k, n in sorted(differ.items())))
    if missing:
        notes.append("not in the database's answer: " + ", ".join(sorted(missing)))
    if extra:
        notes.append("only in the database's answer (harmless): " + ", ".join(sorted(extra)))
    return notes


def compare(agent):
    """The same reads from the API Service and from the database, side by side. Prints field names only."""
    if not agent.reader:
        print("No database settings in agent.json (database > user): nothing to compare.")
        return False
    today = datetime.now().date()
    print(f"Profound Agent {VERSION} - comparing the API Service with the database (names only, no patient data)")
    reads = [("GET", "/operatories", {}), ("GET", "/providers", {}), ("GET", "/definitions", {"Category": 2}),
             ("GET", "/appointments", {"dateStart": str(today - timedelta(days=30)),
                                        "dateEnd": str(today + timedelta(days=60)), "ClinicNum": 0, "Offset": 0}),
             ("GET", "/appointments", {"DateTStamp": stamp(datetime.now() - timedelta(days=7))}),
             ("GET", "/schedules", {"dateStart": str(today), "dateEnd": str(today + timedelta(days=30)),
                                    "SchedType": "Provider", "Offset": 0}),
             ("GET", "/patients/Simple", {"Offset": 0}),
             ("PUT", "/queries/ShortQuery", {"_body": {"SqlCommand":
                 "SELECT DATE_FORMAT(ProcDate,'%Y-%m-%d') AS ProdDay, COUNT(*) AS Procs, "
                 "ROUND(SUM(ProcFee*(UnitQty+BaseUnits)),2) AS Gross FROM procedurelog WHERE ProcStatus=2 AND "
                 f"ProcDate >= '{today - timedelta(days=90)}' GROUP BY ProdDay ORDER BY ProdDay"}})]
    all_ok = True
    sample = {}

    def one(method, path, params):
        nonlocal all_ok
        body = params.pop("_body", None) if isinstance(params, dict) else None
        name = path + ("?" + "&".join(f"{k}" for k in params) if params else "")
        try:
            r = agent.http.request(method, agent.od + path, params=params or None, json=body,
                                   headers=agent.od_headers, timeout=60)
            api = r.json() if r.status_code == 200 else None
            if r.status_code != 200:
                try:
                    st, _db = agent.reader.answer(method, path, params, body)
                except Exception:
                    st = None
                same = st == r.status_code
                all_ok = all_ok and (same or st is None)
                print(("  SAME  " if same else "  ?     ") + f"{name}: the API Service answered {r.status_code}"
                      + (", the database too" if same else (f", the database {st}" if st else "; not compared")))
                return None
        except requests.RequestException as e:
            print(f"  ?     {name}: the API Service didn't answer ({type(e).__name__}); not compared")
            return None
        try:
            status, db = agent.reader.answer(method, path, params, body)
        except od_db.Unsupported as e:
            print(f"  -     {name}: not read from the database ({e}); the API Service is used for it")
            return api
        except Exception as e:
            all_ok = False
            print(f"  FAIL  {name}: the database couldn't answer ({type(e).__name__}: {str(e)[:150]})")
            return api
        if status != 200:
            print(f"  DIFF  {name}: the API Service answered 200, the database {status}")
            all_ok = False
            return api
        notes = compare_answers(api, db)
        serious = [n for n in notes if not n.startswith("only in the database")]
        all_ok = all_ok and not serious
        print(("  SAME  " if not serious else "  DIFF  ") + name +
              (f" ({len(api) if isinstance(api, list) else 1} row(s))" if api is not None else ""))
        for n in notes:
            print("          " + n)
        return api

    for method, path, params in reads:
        got = one(method, path, dict(params))
        if path == "/appointments" and isinstance(got, list) and got and "apt" not in sample:
            sample["apt"] = got[0]
    apt = sample.get("apt") or {}
    if apt.get("AptNum"):
        one("GET", f"/appointments/{apt['AptNum']}", {})
        one("GET", "/procedurelogs", {"AptNum": apt["AptNum"]})
    if apt.get("PatNum"):
        pat = one("GET", f"/patients/{apt['PatNum']}", {}) or {}
        one("GET", "/procedurelogs", {"PatNum": apt["PatNum"]})
        one("GET", "/payments", {"PatNum": apt["PatNum"]})
        one("GET", "/referralattaches", {"PatNum": apt["PatNum"]})
        phone = od_db.digits(pat.get("WirelessPhone") or pat.get("HmPhone") or "")
        if phone:
            one("GET", "/patients", {"Phone": phone})
        if pat.get("Email"):
            one("GET", "/patients", {"Email": pat["Email"]})
    one("GET", "/appointments/999999999", {})
    print("Everything matches." if all_ok else "Some answers differ: send the DIFF lines to Profound before relying "
                                                "on the database.")
    return all_ok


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
        data.setdefault("database_reads", "fallback")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        with open(os.path.join(os.path.dirname(path), DB_FILE), "w", encoding="utf-8") as f:
            json.dump(db, f, indent=2)
    if quiet:
        log.info(f"The read-only database user '{RO_USER}' was made by itself: reads keep working when Open "
                 f"Dental's API Service can't answer.")
    else:
        print(f"Done: the read-only user '{RO_USER}' is made and saved in agent.json (its password too; nobody needs "
              f"to know it). Now run:  ProfoundAgent.exe check")
    return True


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
    "ready" (one already set), "made", or "needs a hand" (the agent still works, through the API Service only)."""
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
                    "here). The agent works through the API Service only. Profound can run:  ProfoundAgent.exe "
                    "setup-database")
    return "needs a hand"


def check(agent):
    """Plain checks, one line each. Returns True when everything works."""
    ok = True

    def line(good, text):
        nonlocal ok
        ok = ok and good
        print(("  OK    " if good else "  FAIL  ") + text)

    print(f"Profound Agent {VERSION} - checking (settings: {agent.cfg['_path']})")
    what = describe_port(agent.od)
    r, err = None, None
    for wait in (60, 60):                      # the first answer after the service starts can take a while: it
        try:                                   # checks the keys with Open Dental once (then good for six hours)
            r = agent.od_get("/operatories", timeout=wait)
            break
        except requests.ReadTimeout as e:
            err = e
            print(f"        {what} is slow to answer (the first answer after a start can be); trying once more")
        except requests.RequestException as e:
            err = e
            break
    if r is not None and r.status_code == 200:
        line(True, f"{what} answers here ({len(r.json())} operatories)")
    elif r is not None and r.status_code == 401:
        line(False, f"{what} refused the keys (developer_key / customer_key in agent.json; the key must be enabled "
                    f"in Open Dental: Setup > Advanced Setup > API)")
    elif r is not None:
        line(False, f"{what} answered {r.status_code}: {r.text[:200]}")
    else:
        line(False, f"{what} doesn't answer at {agent.od} ({type(err).__name__}).")
        for hint in port_hints(agent.od, err):
            print("        " + hint)
    try:
        rows = agent.od_list("/appointments", {"DateTStamp": stamp(datetime.now() - timedelta(days=1))})
        line(True, f"changes can be read ({len(rows)} appointment(s) changed in the last 24 hours)")
    except Exception as e:
        line(False, f"changes can't be read ({type(e).__name__}: {str(e)[:150]})")
    if agent.reader:
        try:
            n = len(agent.reader.operatories({}))
            line(True, f"Open Dental's database can be read ({n} operatories; reads keep working without the API "
                       f"Service, mode '{agent.db_mode}')")
            try:
                grants = agent.reader.grants()
                if od_db.read_only(grants):
                    line(True, "the database user can only read (as it must)")
                else:
                    line(False, "the database user can do MORE than read: give the agent a read-only user "
                                "(see README: 'Read-only database user')")
            except Exception:
                print("        note: couldn't list the database user's rights")
        except Exception as e:
            line(False, f"Open Dental's database can't be read ({type(e).__name__}: {str(e)[:150]}). Check "
                        f"'database' in agent.json (host, port, name, user, password)")
    else:
        print("        note: no database settings: reads need the API Service (see README: 'Read-only database user')")
    try:
        code, body = agent.hello()
        if code == 200:
            line(True, f"the server knows this agent (clinic '{body.get('clinic')}', route '{body.get('route')}')")
            if body.get("route") == "cloud":
                print("        note: the server still sends Open Dental requests to the cloud "
                      "(set OPENDENTAL_ROUTE=agent for this clinic to use this agent)")
        elif code == 401:
            line(False, "the server refused the agent token (agent_token here must equal the clinic's AGENT_TOKEN)")
        else:
            line(False, f"the server answered {code} (is 'clinic' right in agent.json?)")
    except requests.RequestException as e:
        line(False, f"the server can't be reached at {agent.server} ({type(e).__name__})")
    print("Everything works." if ok else "Something needs fixing (see FAIL above).")
    return ok


def main(argv=None):
    p = argparse.ArgumentParser(prog="ProfoundAgent", description="Profound Agent for Open Dental")
    p.add_argument("command", nargs="?", default=None,
                   choices=["run", "check", "once", "compare", "setup-database", "install", "uninstall"])
    p.add_argument("--config", help="path to agent.json (default: next to the program)")
    p.add_argument("--from", dest="src", help=argparse.SUPPRESS)       # the installer, restarted as administrator
    p.add_argument("--here", action="store_true", help=argparse.SUPPRESS)        # install even if the data is elsewhere
    p.add_argument("--unattended", action="store_true", help=argparse.SUPPRESS)  # run by another computer's installer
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
        try:
            if a.command == "install" and a.unattended:
                lines = []
                ok = installer.install(a.src or HERE, say=lines.append, here=True, unattended=True)
                with open(os.path.join(a.src or HERE, "result.json"), "w", encoding="utf-8") as f:
                    json.dump({"ok": bool(ok), "lines": [x for x in lines if x.strip()]}, f)
                return 0 if ok else 1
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
    if a.command != "run" and _own_console():
        import atexit                          # Dec 15: started with administrator rights, Windows opened a window
        atexit.register(lambda: input("\nPress Enter to close this window."))   # of its own: keep it readable
    cfg = load_config(a.config)
    if a.command in ("run", "check"):
        if a.command == "run":
            setup_logging()
        auto_setup_database(cfg)
    agent = Agent(cfg)
    if a.command == "check":
        return 0 if check(agent) else 1
    if a.command == "compare":
        return 0 if compare(agent) else 1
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
    agent.run()
    return agent.exit_code


if __name__ == "__main__":
    sys.exit(main())
