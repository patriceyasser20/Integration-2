"""
Read-only client for the Oryx reporting API (Oryx API v1.3).

SWITCHED OFF (Dec 30): the clinic's account was locked over it, and Profound decided not to use the API again. Nothing is
sent to it unless ORYX_API = True (never set for a clinic; the tests answer in its place). Clinics are read through their own
computer: pms/oryx/window.py, which is this client with everything it asks replaced.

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
import uuid
import time
from datetime import datetime, timedelta

import requests

import clinic_time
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


class ApiOff(RuntimeError):
    """Something only the Oryx API could answer, and the API isn't used."""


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


def patient_source_text(row):
    """The PATIENT SOURCE: Oryx's intake answer to "how did you hear about us", as one plain string: "Google search"
    or "Google search, Instagram". It is a multi-select, so the value is a list of {"name": ...}.

    Oryx stores it in a field it happens to call "referral"; here it is always the patient source (a "referral" means
    a dentist sending a patient to another dentist, which this is not).
    Each entry may also carry a free-text "text" ("Friend or family" -> "Dr. Mindi"), which holds the name of a
    person. That is NOT used: it would put one patient's details on another patient's card in GHL."""
    v = row.get("referral")     # Oryx's own field name for the patient source
    if isinstance(v, dict):
        v = [v]
    if isinstance(v, str):
        v = [{"name": v}]
    if not isinstance(v, list):
        return ""
    names = []
    for item in v:
        n = (item or {}).get("name") if isinstance(item, dict) else item
        n = str(n or "").strip()
        if n and n not in names:
            names.append(n)
    return ", ".join(names)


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
    # Oryx's list: Cancelled, Cancelled Short Notice, No Show, Rescheduled free the chair (the moved appointment is a
    # new one); everything else (Unconfirmed ... Checked out complete, Running Late, Left message, ...) holds it.
    if any(w in t.replace(" ", "").replace("_", "").replace("-", "") for w in
           ("cancel", "broken", "noshow", "missed", "deleted", "removed", "reschedul")):
        return "Broken"
    if "unsched" in t or "waitlist" in t or "wait list" in t:
        return "UnschedList"
    if "complete" in t:
        return "Complete"
    return "Scheduled"


IN_CLINIC = ("arrived", "readytobeseated", "seated", "readyfordoctor", "intreatment", "readyforcheckout")


def _squash(text):
    return re.sub(r"[^a-z]", "", str(text or "").lower())


def in_clinic(raw_status):
    """The patient is in the clinic (Arrived ... Ready For Checkout). Checked out = AptStatus "Complete"."""
    return _squash(raw_status) in IN_CLINIC


def checked_out(raw_status):
    return _squash(raw_status).startswith("checkedout")


def _proc_counts(proc_status, appointment_checked_out):
    """Which procedures make up an appointment's fee. After checkout only the ones done (Completed, CompletedArchived:
    the front desk completes the fees at checkout); before, also the ones planned for it (Scheduled). Never Not
    Completed (treatment plan not done) or Inactive."""
    st = _squash(proc_status)
    if st in ("completed", "completedarchived"):
        return True
    return st == "scheduled" and not appointment_checked_out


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
    which chair, and when). Per provider, the chairs it is scheduled in at the appointment's start:
      * all of them point to one chair                         -> that chair
      * else exactly one chair is CERTAIN for some provider     -> that chair (a hygiene visit with a dentist's exam:
        the hygienist has one chair, the dentist works two -> the hygienist's chair)
      * else (nothing fits, or two providers certain of different chairs) -> None (the provider stands in)."""
    if not schedule or not providers or start is None:
        return None
    minute = start.hour * 60 + start.minute
    per = {}
    for r in schedule:
        if not isinstance(r, dict) or str(r.get("providerId")) not in providers or r.get("closed") is True:
            continue
        a, b = _part(r.get("startTime"), "hour", "minute"), _part(r.get("endTime"), "hour", "minute")
        if not (a and b):
            continue
        if a[0] * 60 + a[1] <= minute < b[0] * 60 + b[1] and r.get("operatoryId") not in (None, ""):
            per.setdefault(str(r["providerId"]), set()).add(str(r["operatoryId"]))
    every = set().union(*per.values()) if per else set()
    if len(every) == 1:
        return next(iter(every))
    certain = {next(iter(c)) for c in per.values() if len(c) == 1}
    return certain.pop() if len(certain) == 1 else None


REAL_CHAIRS_PATH = "/api/kois/appointment/all/{day}"


def real_chairs_from(data):
    """{appointment id: chair id} from the Oryx calendar page's appointment list
    ([{"appointment": {"id": ..., "apptInfo": {"operatoryId": ...}}}, ...])."""
    out = {}
    for r in (data if isinstance(data, list) else _rows(data)):
        a = (r or {}).get("appointment") if isinstance(r, dict) else None
        if not isinstance(a, dict) or a.get("id") is None:
            continue
        op = (a.get("apptInfo") or {}).get("operatoryId")
        if op not in (None, ""):
            out[str(a["id"])] = str(op)
    return out


def _op_of(row, schedule=None, start=None):
    """The chair. The v2 appointments report has no chair field: the REAL chair comes from the calendar page's
    appointment list (see OryxClient._real_chair); this is the fallback when that can't be read. The chair is then
    worked out from the operatory schedule (ORYX_CHAIR_FROM_SCHEDULE, default on). If that can't tell, the
    appointment's first provider stands in for it ("Provider 13"): put that in CALENDAR_MAP as "op" (with a "name")."""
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
        self._start_empty()

    def _start_empty(self):
        self._token = None
        self._lock = threading.Lock()
        self._apts = {}       # AptNum -> normalised appointment (from the latest read)
        self._patients = {}   # PatNum -> {"FName", "LName"}
        self._schedules = {}  # "YYYY-MM-DD" -> (read at, [operatory schedule rows])
        self._ranges = {}     # (from, to) -> (read at, appointments): one long range kept for 2 minutes
        self._proc_index = None   # (read at, since "YYYY-MM-DD", {procedure id: row}): see _procedures_on
        self._fresh_done = set()  # (appointment, status, procedures) already read fresh after its checkout
        self._directory = {}  # PatNum -> {"FName","LName","WirelessPhone","HmPhone","Email","Birthdate",
                              #          "PatientSource","CreatedAt"}
        self._directory_at = [0.0, 0.0]   # last full read, last recent read
        self._chairs = {}     # "YYYY-MM-DD" -> (read at, {appointment id: chair id}): see _real_chair
        self._chairs_off_until = 0.0      # the chair list failed: the schedule guess is used until then
        self._client_uuid = str(uuid.uuid4())   # (Dec 6) the calendar app's own id, sent with the chair list only

    # ── HTTP ────────────────────────────────────────────────────────
    def _send(self, method, path, **kw):
        """One HTTP call, the only place that reaches the API. A separate method so tests can replace it."""
        if getattr(config, "ORYX_API", False) is not True:
            raise ApiOff("Oryx's API is switched off: install the Profound program on the clinic's computer.")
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

    def _get(self, path, params=None, headers=None):
        with self._lock:
            for attempt in (1, 2):
                if not self._token:
                    self._login()
                resp = self._send("GET", path, params=params,
                                  headers=dict({"Content-Type": "application/json",
                                                "Cookie": f"EXSessionId={self._token}"}, **(headers or {})))
                if resp.status_code in (401, 403, 440) and attempt == 1:   # the session expired: log in again once
                    # (Dec 5: Mississauga's Oryx said 403, not 401, for hours: the session was never renewed)
                    self._token = None
                    continue
                resp.raise_for_status()
                return _decode(resp)

    # ── Appointments (the shape the rest of the sync expects) ──────
    def _normalise(self, row, chairs=True):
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
        real = self._real_chair(start.date(), apt) if chairs and not _pick(row, "op") else None
        out = {
            "AptNum": str(apt),
            "AptDateTime": start.strftime("%Y-%m-%d %H:%M:%S"),
            "Pattern": "X" * max(1, round(minutes / 5)),
            "Op": real or _op_of(row, self._schedule_for(start.date()) if chairs and not _pick(row, "op") else None,
                                 start),
            "AptStatus": _status(_pick(row, "status")),
            "PatNum": str(pat) if pat is not None else None,
        }
        out["Providers"] = _providers(row)
        raw = _pick(row, "status")
        out["OryxStatus"] = str(raw or "")
        # what the shared pipeline code reads as "the patient arrived" (Open Dental's Confirmed = Arrived)
        out["confirmed"] = (str(getattr(config, "TREATMENT_CONFIRMED_VALUE", "Arrived") or "Arrived")
                            if in_clinic(raw) else str(raw or ""))
        procs = row.get("procedures")
        out["ProcIds"] = [str(x.get("id") if isinstance(x, dict) else x) for x in procs] if isinstance(procs, list) else []
        if isinstance(row.get("newPatient"), bool):
            out["IsNewPatient"] = "true" if row["newPatient"] else "false"
        first, last = _pick(row, "first"), _pick(row, "last")
        if out["PatNum"] and (first or last):
            self._patients[out["PatNum"]] = {"FName": str(first or ""), "LName": str(last or "")}
        return out

    def get_appointments(self, date_start=None, date_end=None, offset=0, pat_num=None):
        """All appointments between two dates (YYYY-MM-DD), or only one patient's (pat_num). Oryx answers in one go,
        so a later page is empty. A long range (the pipeline adding up a patient's visits) is kept for 2 minutes."""
        if offset:
            return []
        long_range = False
        try:
            long_range = (datetime.fromisoformat(str(date_end)[:10]) - datetime.fromisoformat(str(date_start)[:10])).days > 90
        except ValueError:
            pass
        if long_range:
            key = (str(date_start)[:10], str(date_end)[:10])
            hit = self._ranges.get(key)
            if not hit or time.time() - hit[0] > 120:
                # a long range is for adding up visits: no chair lookups (one schedule read per day would be hundreds)
                hit = (time.time(), self._read_appointments(date_start, date_end, chairs=False))
                self._ranges.clear()
                self._ranges[key] = hit
            apts = hit[1]
        else:
            apts = self._read_appointments(date_start, date_end)
        if pat_num is not None:
            apts = [a for a in apts if str(a.get("PatNum")) == str(pat_num)]
        return apts

    def _read_appointments(self, date_start, date_end, chairs=True):
        out, page = [], 1
        while True:
            data = self._get(f"/api/dso/v2/report/appointments/{date_start}/{date_end}",
                             {"json": "true", "includePatient": "true", "page": page})
            rows = _rows(data)
            out.extend(rows)
            if len(rows) < 100000:
                break
            page += 1
        apts = [a for a in (self._normalise(r, chairs=chairs) for r in out) if a]
        if chairs:
            self._apts.update({a["AptNum"]: a for a in apts})
        else:   # never replace a chair worked out by the regular reads
            for a in apts:
                have = self._apts.get(a["AptNum"])
                self._apts[a["AptNum"]] = dict(a, Op=have["Op"]) if have else a
        return apts

    def _calendar_headers(self):
        """(Dec 6) The chair list is the Oryx calendar page's own: Mississauga's Oryx refused it (403) unless it's asked
        the way that page asks (its client id, the page as referer, a browser), while the same login opened it in a
        browser. Only for the chair list: every other read is asked as before."""
        return {"Accept": "application/json, text/plain, */*", "Referer": f"{self.base}/kois/index.html",
                "X-Client-UUID": self._client_uuid,
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                              "Chrome/158.0.0.0 Safari/537.36"}

    def _real_chair(self, day, apt_id):
        """The chair the appointment really is in, as the Oryx calendar shows it. The reporting API has no chair, so
        this reads the list the Oryx calendar page itself uses (REAL_CHAIRS_PATH, one read per day, with the sync's
        own login). Kept 2 minutes for the next 14 days, 10 minutes further out; read again sooner (at most every
        20 seconds) when an appointment isn't in it yet. ORYX_REAL_CHAIRS = False switches it off. If the list can't
        be read (Oryx changed it, or refuses it), None is returned for 30 minutes (10 after "too many requests") and
        the chair is guessed from the schedule as before: never an error for the sync."""
        if not getattr(config, "ORYX_REAL_CHAIRS", True):
            return None
        now = time.time()
        if now < self._chairs_off_until:
            return None
        key, apt_id = str(day)[:10], str(apt_id)
        got = self._chairs.get(key)
        near = key <= (datetime.now() + timedelta(days=14)).strftime("%Y-%m-%d")
        if got and now - got[0] < (120 if near else 600) and (apt_id in got[1] or now - got[0] < 20):
            return got[1].get(apt_id)
        try:
            found = real_chairs_from(self._get(REAL_CHAIRS_PATH.format(day=key), headers=self._calendar_headers()))
        except Exception as e:
            resp = getattr(e, "response", None)
            busy = getattr(resp, "status_code", None) == 429
            self._chairs_off_until = now + (600 if busy else 1800)
            import handlers
            handlers.log(f"Oryx: couldn't read the real chairs ({str(e)[:150]}); the chair is guessed from the "
                         f"schedule for the next {10 if busy else 30} minutes.")
            return got[1].get(apt_id) if got else None
        self._chairs[key] = (now, found)
        if len(self._chairs) > 120:   # days long gone
            for k in sorted(self._chairs)[:-90]:
                self._chairs.pop(k, None)
        return found.get(apt_id)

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

    PATIENT_TAG = "Oryx patient"   # the tag new GHL contacts get (Open Dental: "Open Dental Patient")

    def get_patient(self, pat_num):
        """Open Dental-style patient: FName, LName and, once the patient list is loaded (the pipeline needs it),
        WirelessPhone, HmPhone, Email and Birthdate. Kept in memory only, never written to disk."""
        p = dict(self._patients.get(str(pat_num), {"FName": "", "LName": ""}))
        if getattr(config, "ORYX_PIPELINE", False):
            self.knows_patient(pat_num)
            d = self._directory.get(str(pat_num))
            if d:
                p.update({k: v for k, v in d.items() if v not in (None, "")})
        return p

    def patient_source_of(self, pat_num):
        """The PATIENT SOURCE: where this patient said they heard about the clinic ("Google search", "Instagram",
        "Friend or family", ...), or "" when the front desk didn't ask. Used as the Source on their GHL card and
        contact, so GHL shows the real channel instead of the name of this program. Nothing is fetched: it comes
        from the patient list the pipeline already reads."""
        try:
            # _refresh_directory, not knows_patient: the pipeline has already looked this patient up by the time
            # a card is made, and a patient who still isn't listed simply has no patient source to read.
            self._refresh_directory()
            return (self._directory.get(str(pat_num)) or {}).get("PatientSource", "") or ""
        except Exception:
            return ""

    def patient_created_at(self, pat_num):
        """When the patient was created in Oryx, exactly as Oryx gives it ("2026-10-24T13:07:21Z"), or ""."""
        try:
            self._refresh_directory()
            return (self._directory.get(str(pat_num)) or {}).get("CreatedAt", "") or ""
        except Exception:
            return ""

    def knows_patient(self, pat_num):
        """True once the patient is in the loaded patient list. A patient created minutes ago may not be there yet:
        the newest patients are then read again (at most every ORYX_DIRECTORY_RETRY_SECONDS, default 15)."""
        self._refresh_directory()
        if str(pat_num) in self._directory:
            return True
        if time.time() - self._directory_at[1] > float(getattr(config, "ORYX_DIRECTORY_RETRY_SECONDS", 15)):
            self._directory_at[1] = 0.0
            self._refresh_directory()
        return str(pat_num) in self._directory

    def _refresh_directory(self, force=False):
        """The patient list (phone, email) from the patients report: all of it once a day
        (ORYX_DIRECTORY_HOURS), the newest patients every 10 minutes."""
        now = time.time()
        full_every = float(getattr(config, "ORYX_DIRECTORY_HOURS", 24)) * 3600
        if force or now - self._directory_at[0] > full_every:
            since = str(getattr(config, "ORYX_PATIENTS_SINCE", "2000-01-01"))
            self._directory_at[0] = self._directory_at[1] = now
        elif now - self._directory_at[1] > 600 or self._directory_at[1] == 0.0:
            since = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d")
            self._directory_at[1] = now
        else:
            return
        try:
            rows = _rows(self._get(f"/api/dso/v1/report/patients/{since}", {"json": "true"}))
        except Exception as e:
            import handlers
            handlers.log(f"Oryx: couldn't read the patient list ({str(e)[:200]}); phones and emails may be missing.")
            return
        for r in rows:
            if not isinstance(r, dict):
                continue
            r = _flatten(r)
            pid = _pick(r, "patient") or _pick(r, "id")
            if pid is None:
                continue
            dob = None
            for k in ("dob", "birthDate", "dateOfBirth"):
                v = r.get(k)
                if isinstance(v, dict) and _part(v, "year", "month", "day"):
                    y, mth, d = _part(v, "year", "month", "day")
                    dob = f"{y:04d}-{mth:02d}-{d:02d}"
                    break
            self._directory[str(pid)] = {
                "FName": str(_pick(r, "first") or "").strip(), "LName": str(_pick(r, "last") or "").strip(),
                "WirelessPhone": str(r.get("mobilePhone") or r.get("cellPhone") or "").strip(),
                "HmPhone": str(r.get("homePhone") or "").strip(),
                "Email": str(_pick(r, "email") or "").strip(),
                "Birthdate": dob or "",
                "PatientSource": patient_source_text(r),
                "CreatedAt": str(r.get("created") or ""),
            }

    def _procedures_on(self, day):
        """{procedure id: row} covering an appointment date. Oryx's procedures report lists every procedure CHANGED
        SINCE a date (measured at Mississauga: 1,854 rows 3 days back, 88 for today, 0 for a future date), so one read
        since the oldest date needed also covers every later date: it is kept as one index (5 minutes when it starts
        today or later, otherwise 10) and only read again further back when an older date is asked for. Dates older
        than ORYX_PROC_LOOKBACK_DAYS (default 60) aren't read."""
        key = str(day)[:10]
        oldest = (datetime.now() - timedelta(days=int(getattr(config, "ORYX_PROC_LOOKBACK_DAYS", 60)))).strftime("%Y-%m-%d")
        if key < oldest:
            return {}
        idx = self._proc_index
        today = datetime.now().strftime("%Y-%m-%d")
        fresh = bool(idx) and time.time() - idx[0] < (300 if idx[1] >= today else 600)
        if fresh and idx[1] <= key:
            return idx[2]
        since = min(key, idx[1]) if fresh else key
        rows, page = [], 1
        while True:
            got = _rows(self._get(f"/api/dso/v2/report/procedures/{since}", {"json": "true", "page": page}))
            rows.extend(got)
            if len(got) < 100000 or page >= 20:
                break
            page += 1
        keep = ("id", "patientId", "code", "category", "status", "total")   # only what the value needs
        found = {str(r.get("id")): {k: r.get(k) for k in keep}
                 for r in rows if isinstance(r, dict) and r.get("id") is not None}
        self._proc_index = (time.time(), since, found)
        return found

    def _fresh_procedures(self, day):
        """Read the procedures changed since `day` now and merge them into the index (newer rows win)."""
        got = _rows(self._get(f"/api/dso/v2/report/procedures/{str(day)[:10]}", {"json": "true"}))
        keep = ("id", "patientId", "code", "category", "status", "total")
        fresh = {str(r.get("id")): {k: r.get(k) for k in keep} for r in got if isinstance(r, dict) and r.get("id") is not None}
        idx = self._proc_index
        if idx and idx[1] <= str(day)[:10]:
            idx[2].update(fresh)
            return idx[2]
        self._proc_index = (time.time(), str(day)[:10], fresh)
        return fresh

    def procedures_changed_since(self, since):
        """Every row of Oryx's procedures report changed on or after `since` ("YYYY-MM-DD"), all pages. READ-ONLY.
        Used by production_job.py (the clinic's production per month): a procedure done in a month always changed
        in that month or later, so reading since the 1st of a month covers everything done from then on."""
        rows, page = [], 1
        while True:
            got = _rows(self._get(f"/api/dso/v2/report/procedures/{str(since)[:10]}", {"json": "true", "page": page}))
            rows.extend(got)
            if len(got) < 100000 or page >= 20:
                break
            page += 1
        return rows

    def get_procedures_for_appointment(self, apt_num):
        """Open Dental-style procedures of one appointment ({"ProcFee","ProcCode","descript"}): the appointment's
        procedure ids, looked up in the procedures report of its day. Which ones count: see _proc_counts."""
        a = self._apts.get(str(apt_num))
        if not a or not a.get("ProcIds"):
            return []
        oldest = (datetime.now() - timedelta(days=int(getattr(config, "ORYX_PROC_LOOKBACK_DAYS", 60)))).strftime("%Y-%m-%d")
        if a["AptDateTime"][:10] < oldest:
            return []   # beyond the look-back (see _procedures_on)
        done = checked_out(a.get("OryxStatus"))
        try:
            rows = self._procedures_on(a["AptDateTime"][:10])
            idx = self._proc_index
            mark = (a["AptNum"], a.get("OryxStatus"), tuple(a["ProcIds"]))
            stale_missing = any(str(p) not in rows for p in a["ProcIds"]) and idx and time.time() - idx[0] > 30
            if (done and mark not in self._fresh_done) or stale_missing:
                self._fresh_done.add(mark)   # once per checkout (several value look-ups follow in the same update)
                if len(self._fresh_done) > 5000:
                    self._fresh_done.clear()
                # checkout is when the procedures change (completed, fees): read them fresh from this day, a small
                # read, and merge it into the index, so the value is never the one from before checkout
                rows = self._fresh_procedures(a["AptDateTime"][:10])
        except Exception as e:
            import handlers
            handlers.log(f"Oryx: couldn't read the procedures for appointment {apt_num} ({str(e)[:200]}).")
            return []
        out, missing = [], 0
        for pid in a["ProcIds"]:
            r = rows.get(str(pid))
            if r is None:
                missing += 1
                continue
            if not _proc_counts(r.get("status"), done):
                continue
            try:
                fee = float(r.get("total") or 0)
            except (TypeError, ValueError):
                fee = 0.0
            out.append({"ProcFee": fee, "ProcCode": str(r.get("code") or ""), "descript": str(r.get("category") or ""),
                        "ProcNum": str(pid)})
        if missing and done:   # before checkout this is expected: Oryx lists procedures once they are completed
            import handlers
            handlers.log(f"Oryx: {missing} of appointment {apt_num}'s {len(a['ProcIds'])} procedure(s) aren't in the "
                         f"procedures report for {a['AptDateTime'][:10]}; its value counts only the ones found.")
        return out

    def get_patient_procedures(self, pat_num):
        """Open Dental marks a missed / cancelled break with procedure D9986 / D9987. Oryx has statuses instead:
        today's No Show / Cancelled appointment of this patient is given as that procedure, so the shared No Show
        logic works unchanged."""
        today = clinic_time.day()
        out = []
        for a in self._apts.values():
            if str(a.get("PatNum")) != str(pat_num) or a.get("AptStatus") != "Broken":
                continue
            raw = _squash(a.get("OryxStatus"))
            code = "D9986" if "noshow" in raw or "missed" in raw else "D9987" if "cancel" in raw else None
            if code:
                out.append({"ProcCode": code, "ProcDate": today, "ProcNum": f"oryx-{a['AptNum']}"})
        return out

    def get_payments(self, pat_num):
        return []   # the Oryx reports have no payments: Oryx clinics use VALUE_MODE "fees"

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
    """One shared client for the whole server: through the clinic's computer when it has the Profound program."""
    if not _shared:
        if str(getattr(config, "AGENT_TOKEN", "") or "").strip():
            from pms.oryx.window import OryxWindowClient
            _shared.append(OryxWindowClient())
        else:
            _shared.append(OryxClient())
    return _shared[0]