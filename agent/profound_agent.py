"""
Profound Agent: runs on the clinic's main computer (the one with Open Dental's database and API Service), so the
Profound server never needs Open Dental's cloud (api.opendental.com / the eConnector).

WHAT IT DOES
  1. Runs the server's Open Dental requests here. It waits on the server for work (GET /c/<clinic>/agent/jobs),
     sends each request to Open Dental's API Service on this computer (http://localhost:30223/api/v1) and posts the
     answer back (POST /c/<clinic>/agent/results). Bookings, moves, reads: exactly what the server does today.
  2. Tells the server when something changes in Open Dental. Every few seconds it asks the API Service which
     appointments changed (DateTStamp) and posts them to the server's existing Open Dental address
     (/c/<clinic>/opendental), the same way Open Dental's own events do. Every minute it also checks whether an
     appointment disappeared (deleted) and says so.
  The clinic needs no open port: the agent always calls the server, never the other way round.

RUN
  ProfoundAgent.exe check     checks Open Dental's API Service here and the server, then stops
  ProfoundAgent.exe run       runs for good (what the Windows service does)
  ProfoundAgent.exe once      one look for changes, prints what it would send, sends nothing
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

VERSION = "0.1.0"
PAGE = 100                       # Open Dental answers lists in pages; a full page means "ask for the next one"
HERE = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
log = logging.getLogger("profound_agent")

DEFAULTS = {
    "server": "https://profound-connector.onrender.com",
    "clinic": "",
    "agent_token": "",
    "developer_key": "",
    "customer_key": "",
    "opendental": "http://localhost:30223/api/v1",
    "watch_seconds": 5,          # how often changed appointments are looked for
    "full_scan_seconds": 60,     # how often deleted appointments are looked for
    "days_back": 1,
    "days_ahead": 120,
    "workers": 4,                # server requests run at the same time (the booking form asks several at once)
}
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
    return cfg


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
        self.pool = ThreadPoolExecutor(max_workers=int(cfg.get("workers", 4)))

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
        jid = job.get("id")
        try:
            kw = {"params": job.get("params") or None, "headers": self.od_headers,
                  "timeout": float(job.get("timeout") or 30)}
            if job.get("json") is not None:
                kw["json"] = job["json"]
            r = self.http.request(str(job.get("method", "GET")).upper(), self.od + str(job.get("path", "")), **kw)
            keep = {k: v for k, v in r.headers.items() if k.lower() in ("content-type", "retry-after")}
            log.info(f"job {jid}: {job.get('method')} {str(job.get('path', '')).split('?')[0]} -> {r.status_code}")
            return {"id": jid, "status": r.status_code, "text": r.text, "headers": keep}
        except requests.RequestException as e:
            log.warning(f"job {jid}: Open Dental's API Service didn't answer ({type(e).__name__})")
            return {"id": jid, "error": f"Open Dental's API Service on the clinic's computer didn't answer "
                                        f"({type(e).__name__}). Is the OpenDentalAPIService service running?"}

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
            self.pool.submit(lambda j=job: self.post_result(self.run_job(j)))
        return len(jobs)

    def jobs_loop(self):
        delay = 2
        while not self.stop.is_set():
            try:
                self.jobs_once()
                delay = 2
            except PermissionError as e:
                log.error(str(e))
                self.stop.wait(60)
            except (requests.RequestException, ValueError) as e:
                log.warning(f"server not reachable for jobs ({type(e).__name__}); again in {delay} s")
                self.stop.wait(delay)
                delay = min(delay * 2, 60)

    # ── 2. Telling the server what changed ──

    def changed_since(self):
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

    def flush(self):
        for deleted, box in ((False, self.pending_changed), (True, self.pending_deleted)):
            nums = sorted(box)
            for i in range(0, len(nums), 50):
                part = nums[i:i + 50]
                if self.send(part, deleted=deleted):
                    box.difference_update(part)

    def watch_loop(self):
        last_full = 0.0
        while not self.stop.is_set():
            try:
                self.pending_changed.update(self.changed_since())
                if time.time() - last_full >= float(self.cfg["full_scan_seconds"]):
                    gone, moved = self.deleted_since()
                    self.pending_deleted.update(gone)
                    self.pending_changed.update(moved)
                    last_full = time.time()
            except requests.RequestException as e:
                log.warning(f"Open Dental's API Service didn't answer ({type(e).__name__}); trying again")
            except Exception as e:      # one bad answer must never stop the watching
                log.warning(f"change check failed: {type(e).__name__}: {str(e)[:200]}")
            self.flush()
            self.stop.wait(float(self.cfg["watch_seconds"]))

    # ── Start / check ──

    def hello(self):
        r = self.http.get(self.server + "/agent/hello", headers=self.agent_headers, timeout=20)
        return r.status_code, (r.json() if r.headers.get("content-type", "").startswith("application/json") else {})

    def run(self):
        log.info(f"Profound Agent {VERSION} starting for clinic '{self.cfg['clinic']}' -> {self.cfg['server']}")
        threads = [threading.Thread(target=self.jobs_loop, name="jobs", daemon=True),
                   threading.Thread(target=self.watch_loop, name="watch", daemon=True)]
        for t in threads:
            t.start()
        while not self.stop.is_set():
            self.stop.wait(1)
        self.pool.shutdown(wait=False)
        log.info("Profound Agent stopped")


def check(agent):
    """Plain checks, one line each. Returns True when everything works."""
    ok = True

    def line(good, text):
        nonlocal ok
        ok = ok and good
        print(("  OK    " if good else "  FAIL  ") + text)

    print(f"Profound Agent {VERSION} - checking (settings: {agent.cfg['_path']})")
    try:
        r = agent.od_get("/operatories", timeout=15)
        if r.status_code == 200:
            line(True, f"Open Dental's API Service answers here ({len(r.json())} operatories)")
        elif r.status_code == 401:
            line(False, "Open Dental's API Service refused the keys (developer_key / customer_key in agent.json; "
                        "the key must be enabled in Open Dental: Setup > Advanced Setup > API)")
        else:
            line(False, f"Open Dental's API Service answered {r.status_code}: {r.text[:200]}")
    except requests.RequestException as e:
        line(False, f"Open Dental's API Service doesn't answer at {agent.od} ({type(e).__name__}). In Open Dental: "
                    f"Tools > Misc Tools > Service Manager: is OpenDentalAPIService installed and running?")
    try:
        rows = agent.od_list("/appointments", {"DateTStamp": stamp(datetime.now() - timedelta(days=1))})
        line(True, f"changes can be read ({len(rows)} appointment(s) changed in the last 24 hours)")
    except Exception as e:
        line(False, f"changes can't be read ({type(e).__name__}: {str(e)[:150]})")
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
    p.add_argument("command", nargs="?", default="run", choices=["run", "check", "once"])
    p.add_argument("--config", help="path to agent.json (default: next to the program)")
    a = p.parse_args(argv)
    cfg = load_config(a.config)
    agent = Agent(cfg)
    if a.command == "check":
        return 0 if check(agent) else 1
    if a.command == "once":
        agent.since = stamp(datetime.now() - timedelta(hours=1))
        print("changed in the last hour:", agent.changed_since())
        agent.deleted_since()
        print(f"appointments from {cfg['days_back']} day(s) back to {cfg['days_ahead']} days ahead: {len(agent.known)}")
        return 0
    setup_logging()
    signal.signal(signal.SIGINT, lambda *_: agent.stop.set())
    signal.signal(signal.SIGTERM, lambda *_: agent.stop.set())
    agent.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
