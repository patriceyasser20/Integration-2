"""
How the server reaches a clinic's Open Dental: straight to Open Dental's cloud (as always), or through the
Profound Agent installed on the clinic's own server (agent/profound_agent.py).

    OPENDENTAL_ROUTE = cloud              (default) every request goes to api.opendental.com, as before
    OPENDENTAL_ROUTE = agent              every request goes through the clinic's agent, which sends it to Open
                                          Dental's API Service ON THE CLINIC'S COMPUTER (port 30223). Open
                                          Dental's cloud is never used; with the agent offline, requests fail
                                          like an Open Dental outage (tried again later, as today)
    OPENDENTAL_ROUTE = agent_then_cloud   the agent while it's online; the cloud while it isn't

    AGENT_TOKEN        the clinic's own long random text; the agent sends it with every request (X-Agent-Token).
                       Per clinic, never shared. No token: the agent addresses refuse everything.

HOW A REQUEST TRAVELS (the clinic needs no open port: the agent always calls us)
    1. The Open Dental client (pms/opendental/client.py) makes a request exactly as before. Here it becomes a
       JOB in this clinic's queue and the caller waits.
    2. The agent is always waiting on GET /agent/jobs (a "long poll": we answer as soon as there is a job, or
       after ~20 s with none). It takes the job, sends it to Open Dental's API Service on the clinic's computer,
       and posts Open Dental's answer to POST /agent/results.
    3. The caller gets that answer as if Open Dental had answered it directly: same status, text and headers.

WHOLE JOBS (Dec 22): with an agent, Open Dental itself does the writes on the clinic's computer (agent/hidden_od.py), and
reads come from its database: no Open Dental API there at all. The client then sends a whole job (book = patient, time,
chair and procedures in one) with program_job() instead of single API changes. It never goes to Open Dental's cloud,
whatever the route. Clinics on the "cloud" route keep using Open Dental's API as always.

ORYX (Dec 30): an Oryx clinic's program answers the same way, from its hidden Oryx window (pms/oryx/window.py): its paths
start with /oryx/ and are asked with clinic_get(). Whatever the route, those only ever go to the clinic's computer.
An Oryx clinic can have several computers: only the one in charge gets the questions (pms/oryx/computers.py). One it took and
can't answer any more (it lost power) goes to the next one: asking twice does no harm. A job that WRITES into Oryx (clinic_job,
Dec 31) never does: it may be done already. It counts as "not known", and the caller tries again later (each job looks first
whether it's done).

A job the agent never took (offline) is sent to the cloud only with agent_then_cloud. A job the agent TOOK is never
sent anywhere else: the agent may already have done it (a booking made twice would be a double booking).
"""
import itertools
import json as _json
import threading
import time

import requests
from requests.structures import CaseInsensitiveDict

import config

LONG_POLL_SECONDS = 20       # how long GET /agent/jobs waits for a job before answering "none"
OFFLINE_AFTER_SECONDS = 60   # no poll for this long: the agent counts as offline
MAX_JOBS_PER_POLL = 8
EXTRA_WAIT_SECONDS = 15      # on top of the request's own timeout: the trip to the clinic and back

_lock = threading.Condition()
_queue = []                  # jobs waiting for the agent (oldest first)
_jobs = {}                   # id -> _Job, until answered or given up
_ids = itertools.count(1)
_state = {"last_seen": 0.0, "version": "", "host": ""}
PROGRAM_PATH = "/profound/job"
PROGRAM_TIMEOUT = 320        # a job in Open Dental: usually 5 to 20 seconds; it may have to wait for Open Dental to start


def _oryx():
    import pms
    return pms.name() == "oryx"


_fleet = [None]


def _computers():
    """Oryx only: the clinic's computers, and which one is in charge."""
    with _lock:
        if _fleet[0] is None:
            from pms.oryx.computers import Computers
            _fleet[0] = Computers()
        return _fleet[0]


def in_charge(who):
    """Is this the computer whose word counts (its checks, its details)? Always, for Open Dental's one computer."""
    return not _oryx() or _computers().turn() == str(who or "")[:120]


def _whose_turn():
    """The computer in charge. When that changed: what the one before took and never answered goes to the new one."""
    with _lock:
        fleet = _computers()
        before, now = fleet.charge, fleet.turn()
        if now != before:
            back = [j for j in _jobs.values() if j.taken and not j.done.is_set() and j.by != now and j.method == "GET"]
            for j in back:
                j.taken = False
            _queue[:0] = back
            _lock.notify_all()
        changed = now != before
    if changed and on_connect:
        try:
            on_connect()               # the dashboard's file, now
        except Exception:
            pass
    return now


def route():
    if _oryx():                         # Oryx has no cloud here: the clinic's computer, or nothing (Dec 30)
        return "agent" if token() else "cloud"
    r = str(getattr(config, "OPENDENTAL_ROUTE", "cloud") or "cloud").strip().lower()
    return r if r in ("cloud", "agent", "agent_then_cloud") else "cloud"


def token():
    return str(getattr(config, "AGENT_TOKEN", "") or "").strip()


def agent_online(now=None):
    return ((now or time.time()) - _state["last_seen"]) < OFFLINE_AFTER_SECONDS


def status():
    """For /health and the dashboard: where requests go, and when the agent was last heard from."""
    seen = _state["last_seen"]
    if _oryx():
        fleet = _computers()
        _whose_turn()
        rows = fleet.rows()
        mine = next((r for r in rows if r["charge"]), {})
        h = (_state.get("healths") or {}).get(fleet.charge)
        return {"route": route(), "online": agent_online(), "last_seen": seen or None, "seconds_ago": int(time.time() - seen) if seen else None,
                "version": mine.get("version") or "", "computer": mine.get("name") or "", "waiting_jobs": len(_queue), "computers": rows,
                "health": dict(h, oryx=mine.get("oryx") or h.get("oryx")) if isinstance(h, dict) else None, "update": _state.get("update")}
    return {"route": route(), "online": agent_online(), "last_seen": seen or None,
            "seconds_ago": int(time.time() - seen) if seen else None,
            "version": _state["version"], "computer": _state["host"], "waiting_jobs": len(_queue),
            "health": _state.get("health"), "update": _state.get("update")}


def health(snapshot, who=""):
    """Dec 20: the computer's latest health snapshot (agent/health.py)."""
    if _oryx():
        _state.setdefault("healths", {})[str(who or "")[:120]] = snapshot
    _state["health"] = snapshot


def update_progress(progress):
    """Dec 20: how the computer's update to a newer program is going (the dashboard's progress line)."""
    _state["update"] = progress


def program_writes():
    """Open Dental itself does this clinic's writes on its computer: whole jobs, not single API changes."""
    return route() != "cloud" and not _oryx()


def program_job(fields):
    """Runs one whole job on the clinic's computer: its answer {"result", "apt", "pat", "changed", "why"}. Raises like an
    Open Dental outage when the computer can't be reached or Open Dental isn't ready there: the change then waits."""
    base = str(getattr(config, "OPENDENTAL_BASE_URL", "")).rstrip("/") or "https://api.opendental.com/api/v1"
    url = base + PROGRAM_PATH
    r = _through_agent("POST", url, PROGRAM_PATH, {"json": fields, "timeout": PROGRAM_TIMEOUT}, cloud_if_untaken=False)
    try:
        a = r.json()
    except ValueError:
        a = None
    if r.status_code != 200 or not isinstance(a, dict) or not a.get("result"):
        raise _fail("POST", url, "the answer about the job couldn't be read")
    if a["result"] == "retry":
        raise _fail("POST", url, f"Open Dental on the clinic's computer isn't ready ({str(a.get('why') or '')[:200]})")
    if a["result"] not in ("done", "already"):
        what = {"refused": "it can't be done as asked", "taken": "it can't be done as asked", "failed": "it stopped, nothing was changed",
                "unfinished": "it stopped halfway"}.get(a["result"], a["result"])
        res = AgentResponse(409 if a["result"] in ("refused", "taken") else 500, _json.dumps(a), {}, url)
        e = requests.HTTPError(f"Open Dental on the clinic's computer: {what} ({str(a.get('why') or '')[:200]})", response=res)
        e.answer = a
        raise e
    return a


# ── The client side: what pms/opendental/client.py calls instead of requests.get / post / put / delete ──

class _Job:
    def __init__(self, method, path, params, body, timeout):
        self.id = str(next(_ids))
        self.method, self.path, self.params, self.body, self.timeout = method, path, params, body, timeout
        self.taken, self.by = False, ""          # by: the computer that took it (Oryx)
        self.result = None
        self.done = threading.Event()

    def wire(self):
        return {"id": self.id, "method": self.method, "path": self.path, "params": self.params or {},
                "json": self.body, "timeout": self.timeout}


class AgentResponse:
    """Looks like a requests.Response to the client (status_code, text, headers, json(), raise_for_status())."""

    def __init__(self, status_code, text, headers, url):
        self.status_code = int(status_code)
        self.text = text or ""
        self.content = self.text.encode("utf-8")
        self.headers = CaseInsensitiveDict(headers or {})
        self.url = url
        self.reason = ""

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        return _json.loads(self.text)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Error from {'Oryx' if self.url.startswith(ORYX_URL) else 'Open Dental'} "
                                     f"(through the clinic's agent) for "
                                     f"url: {self.url}", response=self)


class Transport:
    """Drop-in for the `requests` module inside the Open Dental client."""

    def __init__(self, base_url):
        self.base_url = base_url.rstrip("/")

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)

    def put(self, url, **kw):
        return self.request("PUT", url, **kw)

    def delete(self, url, **kw):
        return self.request("DELETE", url, **kw)

    def request(self, method, url, **kw):
        """kw are the caller's own arguments, passed on untouched to `requests` when the cloud is used."""
        in_clinic = kw.pop("_in_clinic", False)   # already inside the clinic's sync (/agent/relay): never hand on again
        r = route()
        if r == "cloud" or not url.startswith(self.base_url):
            return _cloud(method, url, kw)
        if helper_process() and not in_clinic:
            return _through_clinic(method, url, url[len(self.base_url):] or "/", kw)
        if r == "agent_then_cloud" and not agent_online():
            return _cloud(method, url, kw)
        return _through_agent(method, url, url[len(self.base_url):] or "/", kw,
                              cloud_if_untaken=(r == "agent_then_cloud"))


ORYX_URL = "https://oryx.clinic-computer"      # only a name for the errors: nothing is sent there


def clinic_get(path, params=None, timeout=45, in_clinic=False):
    """A question about Oryx ("/oryx/day/2026-12-29") for the clinic's computer. Raises like an outage when it can't be
    asked; a computer that's off is said at once."""
    url, kw = ORYX_URL + path, {"params": params or {}, "timeout": timeout}
    if helper_process() and not in_clinic:
        return _through_clinic("GET", url, path, kw)
    if not agent_online():
        raise clinic_failed(path, "the clinic's computer isn't connected (is it on, with the Profound program running?)")
    return _through_agent("GET", url, path, kw, cloud_if_untaken=False)


def clinic_job(job, timeout=135):
    """A job that writes into Oryx (its fields: "writing" in agent/oryx/oryx_page.js). Raises like an outage when it can't be
    done now or its outcome isn't known: the same job can always be sent again."""
    if helper_process():
        raise RuntimeError("only the clinic's own sync writes into Oryx")
    if not agent_online():
        raise clinic_failed(ORYX_JOB, "the clinic's computer isn't connected (is it on, with the Profound program running?)")
    r = _through_agent("POST", ORYX_URL + ORYX_JOB, ORYX_JOB, {"json": job, "timeout": timeout}, cloud_if_untaken=False)
    if r.status_code in (400, 404, 501):
        raise clinic_failed(ORYX_JOB, "the Profound program on the clinic's computer doesn't know this job: it needs a newer version")
    try:
        a = r.json()
    except ValueError:
        a = None
    if r.status_code != 200 or not isinstance(a, dict) or not isinstance(a.get("ok"), bool):
        raise clinic_failed(ORYX_JOB, "the answer about the job couldn't be read")
    return a


ORYX_JOB = "/oryx/do"


def clinic_failed(path, text):
    return _fail("GET", ORYX_URL + path, text)


def helper_process():
    """True in a dashboard helper (chairs list, connection check, missing-contacts scan, ...): it runs with the clinic's
    settings but in its OWN process (PORT 0), where no agent is waiting. Its Open Dental requests are handed to the
    clinic's running sync (POST /c/<id>/agent/relay), whose agent runs them, so they never use Open Dental's cloud."""
    import os
    return (os.environ.get("PORT") == "0" and bool(os.environ.get("CLINIC_ID"))
            and bool(os.environ.get("FRONT_DOOR_PORT")))


def _through_clinic(method, url, path, kw):
    import os
    timeout = kw.get("timeout") or 30
    timeout = float(sum(timeout)) if isinstance(timeout, tuple) else float(timeout)
    addr = f"http://127.0.0.1:{os.environ['FRONT_DOOR_PORT']}/c/{os.environ['CLINIC_ID']}/agent/relay"
    try:
        r = requests.post(addr, json={"method": method, "path": path, "params": kw.get("params") or {},
                                      "json": kw.get("json"), "timeout": timeout},
                          headers={"X-Agent-Token": token()}, timeout=timeout + EXTRA_WAIT_SECONDS + 30)
        res = r.json() if r.status_code == 200 else {"error": f"the clinic's sync answered {r.status_code}"}
    except (requests.RequestException, ValueError) as e:
        res = {"error": f"the clinic's sync couldn't be reached ({type(e).__name__})"}
    if res.get("error"):
        raise _fail(method, url, str(res["error"])[:300])
    return AgentResponse(res.get("status", 502), res.get("text", ""), res.get("headers") or {}, url)


def run_for_helper(method, path, params, body, timeout):
    """The clinic's sync runs a dashboard helper's request (the /agent/relay address): through the agent, exactly as
    its own requests go. Returns what _through_clinic expects."""
    if str(path).startswith("/oryx/"):
        try:
            r = clinic_get(str(path), params, timeout, in_clinic=True)
        except requests.RequestException as e:
            return {"error": str(e)[:300]}
        return {"status": r.status_code, "text": r.text, "headers": {}}
    base = str(getattr(config, "OPENDENTAL_BASE_URL", "")).rstrip("/")
    headers = {"Authorization": f"ODFHIR {getattr(config, 'OPENDENTAL_DEVELOPER_KEY', '')}/"
                                f"{getattr(config, 'OPENDENTAL_CUSTOMER_KEY', '')}",
               "Content-Type": "application/json"}
    kw = {"headers": headers, "timeout": timeout, "_in_clinic": True}
    if params:
        kw["params"] = params
    if body is not None:
        kw["json"] = body
    try:
        r = Transport(base).request(str(method).upper(), base + str(path), **kw)
    except requests.RequestException as e:
        return {"error": str(e)[:300]}
    keep = {k: v for k, v in r.headers.items() if k.lower() in ("content-type", "retry-after")}
    return {"status": r.status_code, "text": r.text, "headers": keep}


def _cloud(method, url, kw):
    # requests.get / .post / ... looked up at the moment of the call, exactly as the client always did
    return getattr(requests, method.lower())(url, **kw)


def _fail(method, url, text):
    # Built like a failed trip to Open Dental (the URL keeps "opendental.com"), so the server treats it exactly like
    # an Open Dental outage: tried again later, never shown as our own error.
    who = "Oryx (through the clinic's computer)" if url.startswith(ORYX_URL) else "Open Dental (through the clinic's agent)"
    return requests.ConnectionError(text if text.startswith(who) else f"{who}: {text}",
                                    request=requests.Request(method, url))


def _through_agent(method, url, path, kw, cloud_if_untaken):
    timeout = kw.get("timeout") or 30
    timeout = float(sum(timeout)) if isinstance(timeout, tuple) else float(timeout)
    job = _Job(method, path, kw.get("params"), kw.get("json"), timeout)
    with _lock:
        _jobs[job.id] = job
        _queue.append(job)
        _lock.notify_all()
    # Untaken after a short while (the agent stopped polling): with agent_then_cloud, go to the cloud instead.
    take_wait = min(timeout, LONG_POLL_SECONDS + 5)
    deadline_take = time.time() + take_wait
    with _lock:
        while not job.taken and not job.done.is_set():
            left = deadline_take - time.time()
            if left <= 0:
                break
            _lock.wait(left)
        if not job.taken:
            if job in _queue:
                _queue.remove(job)
            _jobs.pop(job.id, None)
            if cloud_if_untaken:
                untaken = True
            else:
                raise _fail(method, url, "the agent didn't pick up the request (is the clinic's computer on and the "
                                         "Profound Agent running?)")
        else:
            untaken = False
    if untaken:
        return _cloud(method, url, kw)
    if not job.done.wait(timeout + EXTRA_WAIT_SECONDS):
        with _lock:
            _jobs.pop(job.id, None)
        raise _fail(method, url, f"no answer within {int(timeout + EXTRA_WAIT_SECONDS)} s")
    res = job.result or {}
    if res.get("error"):
        raise _fail(method, url, str(res["error"])[:300])
    return AgentResponse(res.get("status", 502), res.get("text", ""), res.get("headers") or {}, url)


# ── The agent side: what webhook_server.py's /agent addresses call ──

on_connect = None   # Dec 27: called when the computer is heard from and wasn't connected (webhook_server: the dashboard's file)
on_back = None      # Dec 20: called when the computer is heard from after being off (webhook_server.computer_back)


def seen(version="", host="", who="", oryx=""):
    """who: the computer's own id; oryx: how Oryx is there (agent/oryx_window.py's states). Both only count for Oryx."""
    back = False
    if _oryx():
        back = _computers().seen(who, host, version, oryx)
        _whose_turn()
        host = ""                                 # several computers take turns calling: that's no news
    connecting = back or not agent_online() or bool(host and str(host)[:80] != _state["host"])
    was_off = bool(_state["last_seen"]) and time.time() - _state["last_seen"] >= OFFLINE_AFTER_SECONDS
    _state["last_seen"] = time.time()
    if was_off and on_back:
        try:
            on_back()
        except Exception:
            pass
    if version:
        _state["version"] = str(version)[:40]
    if host:
        _state["host"] = str(host)[:80]
    if connecting and on_connect:
        try:
            on_connect()
        except Exception:
            pass


def take_jobs(wait=LONG_POLL_SECONDS, who=""):
    """The agent asks for work: up to MAX_JOBS_PER_POLL jobs, waiting up to `wait` s for the first one. Oryx: only the computer
    in charge gets any; the others wait here, ready to take over (they said who they are in seen(), when they called)."""
    several = _oryx()
    who = str(who or "")[:120]
    alive = _alive if several else seen
    if several and who not in _computers().all:
        _computers().seen(who)
    alive()
    began = time.time()
    deadline = began + max(0.0, min(float(wait), LONG_POLL_SECONDS))
    with _lock:
        while not _queue or several and _whose_turn() != who:
            left = deadline - time.time()
            if several and _whose_turn() == who:         # the one in charge calls often: missed quickly when it's gone
                from pms.oryx.computers import CALLS
                left = min(left, began + CALLS - time.time())
            if left <= 0:
                break
            _lock.wait(min(left, 1.0) if several else left)
            alive()
        got = _queue[:MAX_JOBS_PER_POLL] if not several or _whose_turn() == who else []
        del _queue[:len(got)]
        for job in got:
            job.taken, job.by = True, who
        _lock.notify_all()
    alive()
    return [j.wire() for j in got]


def _alive():
    _state["last_seen"] = time.time()             # some computer of the clinic is on (each one's own time: seen())


def program_started(who=""):
    """The agent has just started: what the one before it took and never answered is lost (tried again by the caller)."""
    with _lock:
        for job in [j for j in _jobs.values() if j.taken and not j.done.is_set() and (not _oryx() or j.by == str(who or "")[:120])]:
            _jobs.pop(job.id, None)
            job.result = {"error": "the program on the clinic's computer restarted meanwhile"}
            job.done.set()
        _lock.notify_all()


def give_results(results):
    """The agent's answers. Returns how many matched a job still waiting."""
    _alive() if _oryx() else seen()
    matched = 0
    with _lock:
        for res in results or []:
            job = _jobs.pop(str((res or {}).get("id", "")), None)
            if job is None:
                continue
            job.result = res
            job.done.set()
            matched += 1
        _lock.notify_all()
    return matched


def _reset_for_tests():
    with _lock:
        _queue.clear()
        _jobs.clear()
        _state.update(last_seen=0.0, version="", host="")
        _state.pop("healths", None)
        _fleet[0] = None
