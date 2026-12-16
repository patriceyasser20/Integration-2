"""Keeps the dashboard's win dates up to date by itself (no one has to run win_dates.py by hand).

Runs inside each clinic's server, in the background, at night (clinic time):
  every night            the wins that have NO date yet          (win_dates.py ... --save)
  once every 30 days     ALL wins, to catch old leads the sync     (win_dates.py ... --all --save)
                         linked late
Only for a clinic with INTEGRATION_START set. It only READS GHL and Oryx / Open Dental and only writes
win_dates.json (never contact_map.json, cards or contacts). What it found goes to the log, and when the last run
happened is kept in win_dates_job.json.
"""
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime

import config

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = "win_dates_job.json"
NIGHT_HOUR = 4          # an hour after the pipeline's nightly count
FULL_EVERY_DAYS = 30
TIMEOUT = 3600


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def now_local():
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(getattr(config, "GHL_TIMEZONE", "") or os.environ.get("GHL_TIMEZONE")
                                     or "America/Toronto"))   # (Dec 16) the clinic's own zone first
    except Exception:
        return datetime.now()


def _load():
    try:
        with open(STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(s):
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f)
    os.replace(tmp, STATE)


def what_to_run(state, today):
    """None (nothing tonight), "new" (only wins with no date) or "all" (every win). today: "YYYY-MM-DD"."""
    if state.get("last_run") == today:
        return None
    last_full = state.get("last_full") or ""
    try:
        days = (datetime.fromisoformat(today) - datetime.fromisoformat(last_full)).days if last_full else None
    except ValueError:
        days = None
    return "all" if days is None or days >= FULL_EVERY_DAYS else "new"


def command(cid, start, kind):
    cmd = [sys.executable, os.path.join(HERE, "win_dates.py"), cid, "--start", start, "--save"]
    return cmd + (["--all"] if kind == "all" else [])


def run_once(kind):
    """Runs win_dates.py for this clinic now. Returns True when it finished without an error."""
    cid = os.environ.get("CLINIC_ID", "")
    start = str(getattr(config, "INTEGRATION_START", "") or "")[:10]
    if not cid or not start:
        return False
    env = dict(os.environ, WINDATES_CHILD="1", WINDATES_DIR=os.getcwd(),
               PYTHONPATH=HERE + os.pathsep + os.environ.get("PYTHONPATH", ""))
    log(f"Win dates: checking {'ALL wins' if kind == 'all' else 'wins with no date'} against GHL (start {start}).")
    try:
        r = subprocess.run(command(cid, start, kind), env=env, cwd=HERE, capture_output=True, text=True,
                           timeout=TIMEOUT)
    except Exception as e:
        log(f"Win dates: couldn't run ({str(e)[:150]}). Trying again tomorrow night.")
        return False
    lines = [l for l in (r.stdout or "").splitlines() if l.strip() and not l.startswith("  ... ")]
    keep = [l.strip() for l in lines if l.startswith(("Found a date", "  lead BEFORE", "Patient created", "Saved",
                                                       "Not found"))]
    log("Win dates: " + (" | ".join(keep) or "nothing to do") + ("" if r.returncode == 0 else
        f" | FAILED: {(r.stderr or '').strip().splitlines()[-1:] or ['?']}"))
    return r.returncode == 0


def start():
    """Background thread: checks every 10 minutes whether it's the night hour and something is due."""
    if not str(getattr(config, "INTEGRATION_START", "") or "").strip():
        log("Win dates: INTEGRATION_START isn't set for this clinic, so the nightly win dates check is off.")
        return None

    def loop():
        while True:
            try:
                now = now_local()
                state = _load()
                kind = what_to_run(state, now.strftime("%Y-%m-%d")) if now.hour == NIGHT_HOUR else None
                if kind:
                    ok = run_once(kind)
                    state["last_run"] = now.strftime("%Y-%m-%d")
                    if ok and kind == "all":
                        state["last_full"] = now.strftime("%Y-%m-%d")
                    _save(state)
            except Exception as e:
                log(f"Win dates: {str(e)[:150]}")
            time.sleep(600)
    t = threading.Thread(target=loop, name="win-dates", daemon=True)
    t.start()
    return t
