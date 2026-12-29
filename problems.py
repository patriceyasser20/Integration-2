"""What the sync couldn't do, kept for the dashboard's Problems screen (problems.json in the clinic's folder).

    record("no_details", "No phone and no email in Oryx: no contact or card in GHL", key="no_details:123",
           patient={"pat_num": 123, "name": "Jane Doe"})
    resolve("no_details:123")          # it got fixed (e.g. the clinic added a phone): the entry goes away

problem_help.py turns an entry into what happened, why and what to do (the dashboard, the alert emails, the log); "about" holds
what it needs for that. One entry per problem (key), with when it was first and last seen and how often. The patient's name is kept apart
from the text, so the dashboard can show it only to the people allowed to see it. Entries not seen for 30 days are
dropped; at most 1000 are kept. Never raises into the sync.
"""
import json
import os
import threading
from datetime import datetime, timedelta

FILE = "problems.json"
KEEP_DAYS = 30
MAX_ENTRIES = 1000
LOCK = threading.Lock()
KINDS = {
    "no_details": "Patient not imported: no phone and no email",
    "refused_detail": "GHL refused a phone or email",
    "failed": "A change failed after every retry",
    "waiting": "Online booking not in the practice system yet (added automatically when it can be written)",
    "waited_taken": "Online booking cancelled: its time was taken in the practice system",
    "double_booked": "An online booking shares its time and chair with another appointment (both stay)",
    "move_stuck": "A move in Open Dental stopped halfway: the appointment is on its Unscheduled List",
}


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _load():
    try:
        with open(FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(data):
    tmp = FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, FILE)


def record(kind, text, key=None, patient=None, about=None):
    """about: what problem_help.explain needs to say what happened and what to do ({"job", "new", "when", "contact", "said", ...}):
    never a patient's name (that's `patient`)."""
    try:
        key = key or f"{kind}:{text}"[:200]
        with LOCK:
            data = _load()
            e = data.get(key) or {"kind": kind, "first": _now(), "count": 0}
            e.update(kind=kind, text=str(text)[:300], last=_now(), count=int(e.get("count") or 0) + 1)
            if patient:
                e["patient"] = {k: v for k, v in patient.items() if v not in (None, "")}
            if about:
                e["about"] = {k: v for k, v in about.items() if v not in (None, "")}
            data[key] = e
            cutoff = (datetime.now() - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d %H:%M:%S")
            data = {k: v for k, v in data.items() if str(v.get("last") or "") >= cutoff}
            if len(data) > MAX_ENTRIES:
                data = dict(sorted(data.items(), key=lambda kv: kv[1].get("last") or "")[-MAX_ENTRIES:])
            _save(data)
    except Exception:
        pass


def resolve(key):
    try:
        with LOCK:
            data = _load()
            if data.pop(key, None) is not None:
                _save(data)
    except Exception:
        pass
