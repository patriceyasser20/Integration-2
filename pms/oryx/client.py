"""
Read-only client for the Oryx reporting API (Oryx API v1.3).

  Base:   https://{ORYX_OFFICE}.myoryx.com/api/...  (or .myoryx.ca: paste the clinic's whole Oryx address)
  Login:  POST /api/auth/dso/v1/login/   {"username": ..., "password": ...}  -> the token is in "message"
  Others: send the token as the cookie  EXSessionId=<token>

Oryx can only be READ. This client answers with the same shapes the rest of the sync already uses for Open Dental
(AptNum, AptDateTime, Pattern, Op, AptStatus, PatNum), so the calendar and booking-form code works unchanged.

The Oryx docs show no sample responses, so every field name below is a LIST OF CANDIDATES. Run `python oryx_probe.py`
once against the real practice and, if something is not picked up, set config.ORYX_FIELDS, e.g.
    ORYX_FIELDS = {"op": ["operatoryName"], "start": ["scheduledStart"]}
"""

import json
import re
import threading
import time
from datetime import datetime, timedelta

import requests

import config

LOGIN_PATH = "/api/auth/dso/v1/login/"

FIELDS = {
    "id":       ["appointmentId", "appointmentID", "aptNum", "appointmentNumber", "id"],
    "start":    ["startTime", "start", "appointmentDateTime", "appointmentStart", "dateTime", "startDateTime",
                 "appointmentDate", "date"],
    "date":     ["appointmentDate", "date", "day"],
    "end":      ["endTime", "end", "endDateTime", "appointmentEnd"],
    "minutes":  ["duration", "durationMinutes", "length", "lengthMinutes", "minutes"],
    "op":       ["operatoryId", "operatoryID", "operatory", "operatoryName", "opNum", "op", "chair", "room"],
    "status":   ["status", "appointmentStatus", "aptStatus", "state"],
    "patient":  ["patientId", "patientID", "patNum", "patient_id"],
    "first":    ["firstName", "first_name", "fName", "first"],
    "last":     ["lastName", "last_name", "lName", "last"],
    "phone":    ["cellPhone", "mobilePhone", "mobile", "phone", "phoneNumber", "wirelessPhone", "homePhone"],
    "email":    ["email", "emailAddress"],
}
LIST_KEYS = ("data", "rows", "results", "items", "appointments", "patients", "records", "result")


def _fields(name):
    over = getattr(config, "ORYX_FIELDS", {}) or {}
    return list(over.get(name, [])) + FIELDS[name]


def _pick(row, name):
    """First non-empty value among the candidate keys (also looks inside a nested "patient" object)."""
    if not isinstance(row, dict):
        return None
    for key in _fields(name):
        v = row.get(key)
        if v not in (None, "", []) and not isinstance(v, (dict, list)):
            return v
    return None


def _flatten(row):
    """A row with a nested {"patient": {...}} (includePatient=true) as one flat dict; nested keys never overwrite.
    Goes two levels down, for the patients report's {"patient": {"id", "patientInfo": {"firstName", ...}}}."""
    flat = dict(row)
    for k in ("patient", "Patient", "patientInfo", "patientDetails"):
        sub = row.get(k)
        if isinstance(sub, dict):
            if "id" in sub:
                flat.setdefault("patientId", sub["id"])
            for kk, vv in _flatten(sub).items():
                flat.setdefault(kk, vv)
    return flat


def _rows(data):
    """The list of records inside whatever the API answered with."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for k in LIST_KEYS:
            if isinstance(data.get(k), list):
                return data[k]
            if isinstance(data.get(k), dict):
                inner = _rows(data[k])
                if inner:
                    return inner
    return []


_TIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%m/%d/%Y %I:%M %p",
                 "%m/%d/%Y %H:%M", "%m/%d/%Y %I:%M:%S %p")


def parse_time(text):
    """A time string from Oryx -> naive clinic-local datetime (or None)."""
    import calendar_sync as cs
    text = str(text or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is not None:
            dt = dt.astimezone(cs._tz()).replace(tzinfo=None)
        return dt
    except ValueError:
        pass
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _part(v, *keys):
    """{"year": 2026, ...} -> the ints for the given keys (None if v isn't such an object)."""
    if not isinstance(v, dict):
        return None
    try:
        return [int(v.get(k) or 0) if k not in ("year", "month", "day") else int(v[k]) for k in keys]
    except (KeyError, TypeError, ValueError):
        return None


def _object_time(row, which):
    """Oryx v2 sends the day and the times as objects: "date": {"year","month","day"},
    "startTime"/"endTime": {"hour","minute","second"}. -> naive datetime, or None for other shapes."""
    day = None
    for k in _fields("date"):
        day = _part(row.get(k), "year", "month", "day")
        if day:
            break
    if not day:
        return None
    for k in _fields(which):
        clock = _part(row.get(k), "hour", "minute", "second")
        if clock:
            try:
                return datetime(day[0], day[1], day[2], clock[0], clock[1], clock[2])
            except ValueError:
                return None
    return None


def _status(text):
    t = str(text or "").lower()
    if any(w in t for w in ("cancel", "broken", "no show", "noshow", "no-show", "missed", "deleted", "removed")):
        return "Broken"
    if "unsched" in t or "waitlist" in t or "wait list" in t:
        return "UnschedList"
    if "complete" in t:
        return "Complete"
    return "Scheduled"


def _decode(resp):
    """The answer as data: JSON, else one JSON object per line, else a tab-separated table (header row first)."""
    try:
        return resp.json()
    except ValueError:
        pass
    text = (getattr(resp, "text", "") or "").strip()
    if not text:
        return []
    lines = [ln for ln in text.splitlines() if ln.strip()]
    try:
        return [json.loads(ln) for ln in lines]
    except ValueError:
        pass
    if "\t" in lines[0]:
        import csv, io
        return [dict(r) for r in csv.DictReader(io.StringIO("\n".join(lines)), delimiter="\t")]
    raise ValueError(f"Oryx answered with something that isn't JSON or a table: {text[:80]!r}")


def office_host(value, domain=None):
    """The Oryx server for ORYX_OFFICE. Accepts the bare office name ('abc' -> abc.<ORYX_DOMAIN>, default myoryx.com)
    or the whole address copied from the browser ('https://abc.myoryx.ca/kois/index.html#/schedule' -> abc.myoryx.ca)."""
    v = str(value or "").strip().strip('"').strip("'").lower()
    for prefix in ("https://", "http://"):
        if v.startswith(prefix):
            v = v[len(prefix):]
    v = v.split("/")[0].split("?")[0].split("#")[0].strip(".")
    if "." in v:
        return v
    d = str(domain or getattr(config, "ORYX_DOMAIN", "") or "myoryx.com").strip().strip(".").lower()
    return f"{v}.{d}" if v else ""


def office_name(value):
    """The office name alone ('abc'), whatever form ORYX_OFFICE was given in."""
    return office_host(value).split(".")[0]


def _providers(row):
    out = []
    for k in ("providers", "providerIds", "providerId", "provider"):
        v = row.get(k)
        for x in (v if isinstance(v, list) else [v]):
            if isinstance(x, dict):
                x = x.get("id")
            if x not in (None, "") and str(x) not in out:
                out.append(str(x))
    return out


def chair_from_schedule(schedule, providers, start):
    """The operatory an appointment is in, worked out from the day's operatory schedule (which provider works in
    which chair, and when): the one chair where one of its providers is scheduled at its start time.
    None when no chair or more than one chair fits (then the provider stands in)."""
    if not schedule or not providers or start is None:
        return None
    minute = start.hour * 60 + start.minute
    chairs = set()
    for r in schedule:
        if not isinstance(r, dict) or str(r.get("providerId")) not in providers or r.get("closed") is True:
            continue
        a, b = _part(r.get("startTime"), "hour", "minute"), _part(r.get("endTime"), "hour", "minute")
        if not (a and b):
            continue
        if a[0] * 60 + a[1] <= minute < b[0] * 60 + b[1] and r.get("operatoryId") not in (None, ""):
            chairs.add(str(r["operatoryId"]))
    return chairs.pop() if len(chairs) == 1 else None


def _op_of(row, schedule=None, start=None):
    """The chair. The v2 appointments report has no chair field, so it is worked out from the operatory schedule
    (ORYX_CHAIR_FROM_SCHEDULE, default on). If that can't tell, the appointment's first provider stands in for it
    ("Provider 13"): put that in CALENDAR_MAP as "op" (with a "name" to show)."""
    op = _pick(row, "op")
    if op not in (None, ""):
        return str(op)
    provs = _providers(row)
    chair = chair_from_schedule(schedule, provs, start)
    if chair:
        return chair
    return f"Provider {provs[0]}" if provs else ""


class OryxClient:
    def __init__(self):
        office = getattr(config, "ORYX_OFFICE", "") or ""
        user = getattr(config, "ORYX_USERNAME", "") or ""
        pw = getattr(config, "ORYX_PASSWORD", "") or ""
        if not (office and user and pw):
            raise ValueError("Oryx isn't set up: fill in ORYX_OFFICE, ORYX_USERNAME and ORYX_PASSWORD in config.py "
                             "(or as environment variables).")
        self.office = office_name(office)
        self.base = f"https://{office_host(office)}"
        self.user, self.pw = user, pw
        self._token = None
        self._lock = threading.Lock()
        self._apts = {}       # AptNum -> normalised appointment (from the latest read)
        self._patients = {}   # PatNum -> {"FName", "LName"}
        self._schedules = {}  # "YYYY-MM-DD" -> (read at, [operatory schedule rows])

    # ── HTTP ────────────────────────────────────────────────────────
    def _send(self, method, path, **kw):
        """One HTTP call. A separate method so tests can replace it."""
        try:
            return requests.request(method, self.base + path, timeout=30, **kw)
        except requests.exceptions.ConnectionError as e:
            if "resolve" in str(e).lower() or "getaddrinfo" in str(e).lower() or "name or service" in str(e).lower():
                raise ConnectionError(
                    f"Oryx server {self.base} was not found. Set ORYX_OFFICE to the address the clinic uses to log in "
                    f"to Oryx, copied from the browser, e.g. ORYX_OFFICE = \"https://abc123.myoryx.ca/\" "
                    f"(Canadian offices end in .myoryx.ca, others in .myoryx.com).") from None
            raise

    def _login(self):
        resp = self._send("POST", LOGIN_PATH, json={"username": self.user, "password": self.pw},
                          headers={"Content-Type": "application/json"})
        resp.raise_for_status()
        try:
            data = resp.json()
        except ValueError:
            data = resp.text
        token = None
        if isinstance(data, dict):
            msg = data.get("message")
            if isinstance(msg, dict):
                token = msg.get("extendedSessionId") or msg.get("token") or msg.get("EXSessionId")
            else:
                token = msg or data.get("token") or data.get("extendedSessionId")
        elif isinstance(data, str):
            token = data.strip().strip('"')
        if not token:
            raise RuntimeError("Oryx login worked but no session token was found in the answer.")
        self._token = str(token)

    def _get(self, path, params=None):
        with self._lock:
            for attempt in (1, 2):
                if not self._token:
                    self._login()
                resp = self._send("GET", path, params=params,
                                  headers={"Content-Type": "application/json",
                                           "Cookie": f"EXSessionId={self._token}"})
                if resp.status_code in (401, 440) and attempt == 1:   # the session expired: log in again once
                    self._token = None
                    continue
                resp.raise_for_status()
                return _decode(resp)

    # ── Appointments (the shape the rest of the sync expects) ──────
    def _normalise(self, row):
        row = _flatten(row)
        apt = _pick(row, "id")
        start = _object_time(row, "start") or parse_time(_pick(row, "start"))
        if start is not None and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(_pick(row, "start")).strip()):
            start = None   # a bare date has no time of day
        if start is None:   # separate date + time-of-day columns
            day, clock = _pick(row, "date"), None
            for k in _fields("start"):
                v = row.get(k)
                if v and re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?( ?[APap][Mm])?", str(v).strip()):
                    clock = str(v).strip(); break
            if day and clock:
                start = parse_time(f"{str(day)[:10]} {clock}")
        if apt is None or start is None:
            return None
        end = _object_time(row, "end") or parse_time(_pick(row, "end"))
        minutes = None
        if end is not None and end > start:
            minutes = int((end - start).total_seconds() // 60)
        else:
            try:
                minutes = int(float(_pick(row, "minutes")))
            except (TypeError, ValueError):
                minutes = None
        minutes = max(5, minutes or 60)
        pat = _pick(row, "patient")
        out = {
            "AptNum": str(apt),
            "AptDateTime": start.strftime("%Y-%m-%d %H:%M:%S"),
            "Pattern": "X" * max(1, round(minutes / 5)),
            "Op": _op_of(row, self._schedule_for(start.date()) if not _pick(row, "op") else None, start),
            "AptStatus": _status(_pick(row, "status")),
            "PatNum": str(pat) if pat is not None else None,
        }
        out["Providers"] = _providers(row)
        if isinstance(row.get("newPatient"), bool):
            out["IsNewPatient"] = "true" if row["newPatient"] else "false"
        first, last = _pick(row, "first"), _pick(row, "last")
        if out["PatNum"] and (first or last):
            self._patients[out["PatNum"]] = {"FName": str(first or ""), "LName": str(last or "")}
        return out

    def get_appointments(self, date_start=None, date_end=None, offset=0):
        """All appointments between two dates (YYYY-MM-DD). Oryx answers in one go, so a later page is empty."""
        if offset:
            return []
        out, page = [], 1
        while True:
            data = self._get(f"/api/dso/v2/report/appointments/{date_start}/{date_end}",
                             {"json": "true", "includePatient": "true", "page": page})
            rows = _rows(data)
            out.extend(rows)
            if len(rows) < 100000:
                break
            page += 1
        apts = [a for a in (self._normalise(r) for r in out) if a]
        self._apts.update({a["AptNum"]: a for a in apts})
        return apts

    def _schedule_for(self, day):
        """The operatory schedule for one day (who works in which chair), read at most once an hour per day."""
        if not getattr(config, "ORYX_CHAIR_FROM_SCHEDULE", True):
            return None
        key = str(day)
        got = self._schedules.get(key)
        if got and time.time() - got[0] < 3600:
            return got[1]
        try:
            rows = _rows(self._get(f"/api/dso/v1/operatory/schedule/{key}"))
        except Exception:
            rows = got[1] if got else []
        rows = [r for r in rows if isinstance(r, dict) and "operatoryId" in r]
        self._schedules[key] = (time.time(), rows)
        return rows

    def get_appointment(self, apt_num):
        a = self._apts.get(str(apt_num))
        if a is None:
            r = requests.Response(); r.status_code = 404
            raise requests.HTTPError("appointment not found", response=r)
        return a

    def get_patient(self, pat_num):
        return self._patients.get(str(pat_num), {"FName": "", "LName": ""})

    def get_procedures_for_appointment(self, apt_num):
        return []   # the Oryx reports used here don't list procedures per appointment

    # ── New patients ───────────────────────────────────────────────
    def new_patients(self, date_start, date_end):
        """[{"id","first","last","phone","email"}] created since date_start. Read from the patients report, which has
        the phone and email (the v2 new-patients report only counts them); the v2 report is tried if it fails."""
        try:
            rows = _rows(self._get(f"/api/dso/v1/report/patients/{date_start}", {"json": "true"}))
        except Exception:
            rows = []
            page = 1
            while True:
                got = _rows(self._get(f"/api/dso/v2/report/new-patients/{date_start}/{date_end}",
                                      {"json": "true", "page": page}))
                rows.extend(got)
                if len(got) < 100000:
                    break
                page += 1
        out = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            r = _flatten(r)
            pid = _pick(r, "patient") or _pick(r, "id")
            if pid is None or r.get("inactive") is True:
                continue
            out.append({"id": str(pid), "first": str(_pick(r, "first") or "").strip(),
                        "last": str(_pick(r, "last") or "").strip(),
                        "phone": _pick(r, "phone"), "email": _pick(r, "email")})
        return out

_shared = []


def get_client():
    """One shared client (one login) for the whole server."""
    if not _shared:
        _shared.append(OryxClient())
    return _shared[0]
