"""Runs dashboard/missing.py for a clinic in the background and keeps its result (patient names: same privacy as
the Problems screen) in DATA_ROOT/dashboard/missing/<clinic>.json. One scan at a time per clinic."""
import json
import os
import subprocess
import sys
import threading
import time

_RUNNING = {}


def _dir():
    root = os.environ.get("DATA_ROOT") or os.environ.get("DATA_DIR") or "."
    d = os.path.join(os.environ.get("DASHBOARD_DIR") or os.path.join(root, "dashboard"), "missing")
    os.makedirs(d, exist_ok=True)
    return d


def load(cid):
    try:
        with open(os.path.join(_dir(), f"{cid}.json")) as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    if data.get("state") == "running" and cid not in _RUNNING:
        data["state"] = "interrupted"
    return data


def _write(cid, data):
    p = os.path.join(_dir(), f"{cid}.json")
    with open(p + ".tmp", "w") as f:
        json.dump(data, f)
    os.replace(p + ".tmp", p)


def default_window():
    from datetime import date, timedelta
    t = date.today()
    return (t - timedelta(days=365)).isoformat(), (t + timedelta(days=90)).isoformat()


def _safe(line):
    """Only the scan's own count lines are shown or kept (a practice system's raw answer can hold patient details)."""
    t = line.strip()
    return bool(t) and "DEBUG" not in t and "body" not in t.lower() and "patient #" not in t


def _progress(cid, line):
    """The scan's latest progress line, shown on the page while it runs (counts only, never patient details)."""
    if not _safe(line):
        return
    try:
        data = load(cid)
        if data.get("state") == "running":
            data["progress"] = line.strip()[:160]
            _write(cid, data)
    except Exception:
        pass


def run(cid, frm=None, to=None):
    """The scan itself (blocking): {"patients": [...], "looked_at": N, ...} or {"error": ...}."""
    from .golive import _env
    from .clinics import PROJECT
    try:
        proc = subprocess.Popen([sys.executable, "-m", "dashboard.missing"] + ([frm, to] if frm and to else []),
                                env=_env(cid), cwd=PROJECT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True)
        killer = threading.Timer(3600, proc.kill)
        killer.start()
        result, last, tail = None, 0.0, []
        for ln in proc.stdout:
            if ln.startswith("{"):
                result = ln
                continue
            if not _safe(ln):
                continue
            tail = (tail + [ln])[-5:]
            if time.time() - last > 5:
                last = time.time()
                _progress(cid, ln)
        proc.wait()
        killer.cancel()
        return json.loads(result) if result else {"error": f"no answer (exit {proc.returncode}): {''.join(tail)[-200:]}"}
    except Exception as e:
        return {"error": str(e)[:200]}


RUN = run                  # tests replace this


def start(cid, who, frm=None, to=None):
    """"" or why it didn't start. frm / to: the appointments window (default: 12 months back, 3 months ahead)."""
    if cid in _RUNNING:
        return "a scan is already running for this clinic"
    old = load(cid)
    _RUNNING[cid] = True
    old.pop("progress", None)
    _write(cid, dict(old, state="running", started=time.strftime("%Y-%m-%d %H:%M", time.gmtime()), by=who))

    def go():
        try:
            res = RUN(cid, frm, to)
        finally:
            _RUNNING.pop(cid, None)
        data = dict(res, state="error" if res.get("error") else "done", by=who,
                    at=time.strftime("%Y-%m-%d %H:%M", time.gmtime()))
        if res.get("error"):                       # keep the last good list, with the error beside it
            data = dict(old, state="error", error=res["error"], by=who, at=data["at"])
        _write(cid, data)
    threading.Thread(target=go, daemon=True).start()
    return ""


_NIGHTLY = []


def start_nightly(hour_utc=8, minute=30):
    """Every night (08:30 UTC = 3:30 AM Toronto) every clinic is scanned again, one after the other, so each clinic's
    list is never more than a day old without anyone clicking. Started once per process."""
    if _NIGHTLY or os.environ.get("DASHBOARD_NIGHTLY_SCAN", "1") == "0":
        return
    _NIGHTLY.append(True)

    def loop():
        from . import clinics
        while True:
            now = time.gmtime()
            wait = ((hour_utc - now.tm_hour) * 3600 + (minute - now.tm_min) * 60 - now.tm_sec) % 86400 or 86400
            time.sleep(wait)
            from . import sources
            try:                                                    # Open Dental's instant updates, kept right
                from .golive import od_events_all, public_base
                if public_base():
                    od_events_all(public_base())
            except Exception:
                pass
            for cid in clinics.clinic_ids():
                try:
                    sources.refresh(cid, "nightly", wait=True)      # where each contact came from (Appointments)
                except Exception:
                    pass
                if start(cid, "nightly scan") == "":
                    while cid in _RUNNING:
                        time.sleep(20)
    threading.Thread(target=loop, daemon=True, name="nightly-contact-scan").start()
