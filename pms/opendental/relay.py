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


def route():
    r = str(getattr(config, "OPENDENTAL_ROUTE", "cloud") or "cloud").strip().lower()
    return r if r in ("cloud", "agent", "agent_then_cloud") else "cloud"


def token():
    return str(getattr(config, "AGENT_TOKEN", "") or "").strip()


def agent_online(now=None):
    return ((now or time.time()) - _state["last_seen"]) < OFFLINE_AFTER_SECONDS


def status():
    """For /health and the dashboard: where requests go, and when the agent was last heard from."""
    seen = _state["last_seen"]
    return {"route": route(), "online": agent_online(), "last_seen": seen or None,
            "seconds_ago": int(time.time() - seen) if seen else None,
            "version": _state["version"], "computer": _state["host"], "waiting_jobs": len(_queue)}


# ── The client side: what pms/opendental/client.py calls instead of requests.get / post / put / delete ──

class _Job:
    def __init__(self, method, path, params, body, timeout):
        self.id = str(next(_ids))
        self.method, self.path, self.params, self.body, self.timeout = method, path, params, body, timeout
        self.taken = False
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
            raise requests.HTTPError(f"{self.status_code} Error from Open Dental (through the clinic's agent) for "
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
        r = route()
        if r == "cloud" or not url.startswith(self.base_url):
            return _cloud(method, url, kw)
        if r == "agent_then_cloud" and not agent_online():
            return _cloud(method, url, kw)
        return _through_agent(method, url, url[len(self.base_url):] or "/", kw,
                              cloud_if_untaken=(r == "agent_then_cloud"))


def _cloud(method, url, kw):
    # requests.get / .post / ... looked up at the moment of the call, exactly as the client always did
    return getattr(requests, method.lower())(url, **kw)


def _fail(method, url, text):
    # Built like a failed trip to Open Dental (the URL keeps "opendental.com"), so the server treats it exactly like
    # an Open Dental outage: tried again later, never shown as our own error.
    return requests.ConnectionError(f"Open Dental (through the clinic's agent): {text}",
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

def seen(version="", host=""):
    _state["last_seen"] = time.time()
    if version:
        _state["version"] = str(version)[:40]
    if host:
        _state["host"] = str(host)[:80]


def take_jobs(wait=LONG_POLL_SECONDS):
    """The agent asks for work: up to MAX_JOBS_PER_POLL jobs, waiting up to `wait` s for the first one."""
    seen()
    deadline = time.time() + max(0.0, min(float(wait), LONG_POLL_SECONDS))
    with _lock:
        while not _queue:
            left = deadline - time.time()
            if left <= 0:
                break
            _lock.wait(left)
            seen()
        got = _queue[:MAX_JOBS_PER_POLL]
        del _queue[:len(got)]
        for job in got:
            job.taken = True
        _lock.notify_all()
    seen()
    return [j.wire() for j in got]


def give_results(results):
    """The agent's answers. Returns how many matched a job still waiting."""
    seen()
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
