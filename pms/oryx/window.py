"""Oryx through the clinic's own computer (Dec 30): no Oryx API and no Oryx sign-in on our server.

The Profound program there keeps a hidden Oryx window, signed in by the clinic (agent/oryx_window.py), and answers our
questions through the same connection Open Dental's clinics use (pms/opendental/relay.py):
    /oryx/day/<date>     one day's appointments, each with its patient and procedures
    /oryx/patient/<id>   one patient's appointments, any date
    /oryx/chairs         the chairs
A clinic uses this as soon as it has an AGENT_TOKEN. The answers have the same shapes as before (it is an OryxClient), so
the sync, the pipeline and the booking form work unchanged.
WRITING (Dec 31, only with ORYX_WRITES, see pms/oryx/bookings.py): /oryx/do, whole jobs like Open Dental's (whole_jobs()). What a
job changed is known here at once and stays known: a day read before it and answered after it can't bring the old place back
(_wrote). After a restart nothing is known until it's read: then an appointment is "not read yet", never "gone".

HOW OFTEN (Patrice, Dec 31: "if its going to be instantly by looking too hard, then do it"). Oryx tells nobody when something changes (its
live messages missed 9 of 9 changes, Dec 29) and has no short "did anything change": a busy day is about 490 KB each time. So this is as
hard as is practical: by day about 130 questions and 30 MB a minute, all through the clinic's internet. Every day is remembered and only
asked again when it's older than:
    from 7 to 21 o'clock: today 3 seconds, tomorrow 5, the rest of the week 10, the second week 20, later days a minute
    at night: 30 seconds, 2 minutes and 10 minutes
    one or two days asked for on their own (a booking being made) 3 seconds, and the very moment of booking always (expect_fresh)
When Oryx answers with an error or refuses, it's left alone by itself (agent/oryx_window.py: 30 seconds, then longer each time).
ORYX_SLOWER = 3 makes all of it three times slower, should Oryx ever complain.
The question carries the mark of what we have; when nothing changed only "same" comes back. A day that can't be read fails
the whole look: an appointment is never taken for cancelled because its day couldn't be read.

WHAT IT CAN'T DO (only the API could): lists over years for all patients, production per month, the whole patient list.
Asked for those it raises ApiOff. New patients are the ones seen in the appointments it has read.
"""
import json
import re
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, datetime, timedelta

import requests

import chair_rules
import clinic_time
import config
from pms.opendental import relay
from pms.oryx.client import ApiOff, OryxClient, _proc_counts, checked_out, patient_source_text

NEAR = 3                              # seconds, see the top
OPEN = (7, 21)                        # clinic time: somebody may be working in Oryx
BY_DAY = ((0, 3), (1, 5), (6, 10), (14, 20), (9999, 55))       # (up to so many days ahead, seconds)
AT_NIGHT = ((1, 30), (14, 120), (9999, 600))
AT_ONCE = 3                           # 60 days take about 7 seconds
MAX_DAYS = 130                        # of everybody's appointments in one look
CODE = re.compile(r"[A-Za-z0-9.]{1,10}")                        # a procedure code, as oryx_page.js takes it
OFF_THE_LIST = ("Cancelled", "CancelledShortNotice", "Rescheduled")    # Oryx's own list keeps them; the sync never saw them


REFUSALS = {"taken": "that time is taken in Oryx", "gone": "it isn't in Oryx any more", "changed": "it was moved in Oryx meanwhile",
            "started": "the patient is already there, or the visit is over, in Oryx", "refused": "Oryx didn't accept it",
            "several": "more than one patient in Oryx has this name and phone or email", "inactive": "the patient is deactivated in Oryx",
            "notours": "only the test patients' bookings go into Oryx for now", "provider": "no provider is known for that chair in Oryx"}


class _Booking(threading.local):
    beside = False                    # the booking being made by this thread may share its time (see pms/base.py: booking)
    codes, note = (), ""              # its treatment, and the line for the front desk


_booking = _Booking()


def _no(why):
    """Oryx's clear no, as the shared code expects it (e.answer, like Open Dental's program)."""
    r = relay.AgentResponse(404 if why == "gone" else 409, json.dumps({"why": why}), {}, relay.ORYX_URL + relay.ORYX_JOB)
    e = requests.HTTPError(f"Oryx on the clinic's computer: {REFUSALS.get(why, 'it can\'t be done as asked')}", response=r)
    e.answer = {"result": "taken" if why == "taken" else "refused", "why": why}
    e.final = why not in ("taken", "gone", "refused")            # trying again right away changes nothing
    return e


class OryxWindowClient(OryxClient):
    def __init__(self):               # no office, user or password: nothing here signs in anywhere
        self._start_empty()
        self._days = {}               # "YYYY-MM-DD" -> {"at", "mark", "rows"} (rows as the program sent them)
        self._people = {}             # patient id -> the same
        self._written = {}            # appointment -> its row as our own last job left it (see _wrote)
        self._day_locks = {}
        self._guard = threading.Lock()

    # ── nothing of the API ──
    def _send(self, method, path, **kw):
        raise ApiOff("Oryx is read through the clinic's computer; its API isn't used.")

    def _login(self):
        self._send("POST", "")

    def _get(self, path, params=None, headers=None):
        self._send("GET", path)

    def procedures_changed_since(self, since):
        self._send("GET", "")

    # ── asking the clinic's computer ──
    def _ask(self, path, mark=""):
        r = relay.clinic_get(path, {"mark": mark} if mark else {})
        r.raise_for_status()
        d = r.json()
        if not isinstance(d, dict) or not (d.get("same") is True and mark or isinstance(d.get("rows"), list)):
            raise relay.clinic_failed(path, "the answer couldn't be read")
        return d

    def _kept(self, store, key, path, max_age):
        """What `store` has for `key`, asked again when it's older than max_age. All who want it at once wait for one read."""
        with self._guard:
            lock = self._day_locks.setdefault(path, threading.Lock())
        with lock:
            have = store.get(key)
            if have and time.time() - have["at"] < max_age:
                return have["rows"]
            asked = time.time()
            d = self._ask(path, have["mark"] if have else "")
            rows = have["rows"] if d.get("same") else d["rows"]
            store[key] = {"at": asked, "mark": have["mark"] if d.get("same") else str(d.get("mark") or ""), "rows": rows}
            if not d.get("same"):
                self._learn(rows)
            return rows

    def _age(self, d, today, few):
        try:
            slower = max(1.0, float(getattr(config, "ORYX_SLOWER", 1) or 1))
        except (TypeError, ValueError):
            slower = 1.0
        if few:
            return NEAR * slower
        ahead, pace = (d - today).days, BY_DAY if OPEN[0] <= clinic_time.now().hour < OPEN[1] else AT_NIGHT
        if ahead < 0:                          # yesterday: only a late checkout
            ahead = 6
        return next(s for upto, s in pace if ahead <= upto) * slower

    def expect_fresh(self, first, last):
        """A booking is being made: these days are read again now, whatever we remember. Only for a few days at a time (the
        watcher of an open form asks for all of them every 5 seconds: those keep their own pace)."""
        a, b = date.fromisoformat(str(first)[:10]), date.fromisoformat(str(last)[:10])
        for n in range((b - a).days + 1 if (b - a).days <= 7 else 0):
            have = self._days.get((a + timedelta(days=n)).isoformat())
            if have:
                self._days[(a + timedelta(days=n)).isoformat()] = dict(have, at=0.0)

    # ── from the program's rows to what the sync knows ──
    def _learn(self, rows):
        for r in rows:
            w = r.get("who")
            if not w:
                continue
            dob = w.get("dob")
            pid = str(w["id"])
            self._patients[pid] = {"FName": w.get("first") or "", "LName": w.get("last") or ""}
            self._directory[pid] = {
                "FName": str(w.get("first") or "").strip(), "LName": str(w.get("last") or "").strip(),
                "WirelessPhone": str(w.get("mobile") or "").strip(), "HmPhone": str(w.get("home") or "").strip(),
                "Email": str(w.get("email") or "").strip(), "Birthdate": "%04d-%02d-%02d" % tuple(dob) if dob else "",
                "PatientSource": patient_source_text({"referral": [{"name": n} for n in w.get("source") or []]}),
                "CreatedAt": str(w.get("created") or ""), "Inactive": bool(w.get("inactive"))}

    def _apt(self, r):
        """One row as the shared code knows it, or None when it doesn't hold a chair."""
        if r.get("status") in OFF_THE_LIST or not r.get("date") or not r.get("start"):
            return None
        clock = lambda t: {"hour": t[0], "minute": t[1], "second": 0} if t else None
        y, m, d = r["date"]
        a = self._normalise({"id": r["id"], "date": {"year": y, "month": m, "day": d}, "startTime": clock(r["start"]),
                             "endTime": clock(r.get("end")), "operatoryId": r.get("chair"), "status": r.get("status"),
                             "patientId": r.get("patient"), "providers": r.get("providers") or [],
                             "procedures": [{"id": p["id"]} for p in r.get("procs") or []], "newPatient": r.get("new") is True},
                            chairs=False)
        if a:
            a["_version"], a["_procs"] = r.get("v") or 0, r.get("procs") or []
        return a

    def _apts_of(self, rows):
        out = {}
        rows = [w if (w := self._written.get(r["id"])) and (r.get("v") or 0) < (w.get("v") or 0) else r for r in rows]
        for a in (self._apt(r) for r in rows):
            if a and (a["AptNum"] not in out or a["_version"] >= out[a["AptNum"]]["_version"]):   # moved between two reads: the newer one
                out[a["AptNum"]] = a
        self._apts.update(out)
        return sorted(out.values(), key=lambda a: a["AptDateTime"])

    # ── what the sync asks ──
    def get_appointments(self, date_start=None, date_end=None, offset=0, pat_num=None):
        if offset:
            return []
        first, last = date.fromisoformat(str(date_start)[:10]), date.fromisoformat(str(date_end)[:10])
        if pat_num is not None:
            rows = self._kept(self._people, str(int(pat_num)), f"/oryx/patient/{int(pat_num)}", NEAR)
            if len(self._people) > 500:
                self._people.clear()
            return self._between(self._apts_of(rows), first, last)
        days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
        if len(days) > MAX_DAYS:
            raise ApiOff("Oryx can't list everybody's appointments over such a long time without its API.")
        today = clinic_time.today()
        read = lambda d: self._kept(self._days, d.isoformat(), f"/oryx/day/{d}", self._age(d, today, len(days) <= 2))
        with ThreadPoolExecutor(max_workers=AT_ONCE) as pool:
            got = list(pool.map(read, days))              # one that can't be read raises here
        old = (today - timedelta(days=40)).isoformat()
        for k in [k for k in list(self._days) if k < old and k < first.isoformat()]:
            self._days.pop(k, None)
        return self._between(self._apts_of(r for rows in got for r in rows), first, last)

    @staticmethod
    def _between(apts, first, last):
        return [a for a in apts if first.isoformat() <= a["AptDateTime"][:10] <= last.isoformat()]

    def really_gone(self, apt_num, pat_num, first, last):
        """An appointment is missing from the days that were read (at different moments): cancelled, or moved to a day read
        before the move? Oryx is asked about its patient. False: it's still there, and its new day is read on the next look."""
        if pat_num in (None, "", "None"):
            return True
        self._people.pop(str(pat_num), None)
        for a in self.get_appointments("2000-01-01", "2100-01-01", pat_num=pat_num):
            day = a["AptDateTime"][:10]
            if a["AptNum"] == str(apt_num) and first <= day <= last:
                self.expect_fresh(day, day)
                return False
        return True

    def get_operatories(self):
        rows = self._ask("/oryx/chairs")["rows"]
        return [{"OperatoryNum": str(r["id"]), "OpName": r.get("name") or f"Chair {r['id']}"} for r in rows if not r.get("deleted")]

    def get_procedures_for_appointment(self, apt_num):
        """They come with the appointment itself. Which ones count: _proc_counts, as before; not further back than
        ORYX_PROC_LOOKBACK_DAYS (default 60), as before."""
        a = self._apts.get(str(apt_num))
        oldest = (datetime.now() - timedelta(days=int(getattr(config, "ORYX_PROC_LOOKBACK_DAYS", 60)))).strftime("%Y-%m-%d")
        if not a or a["AptDateTime"][:10] < oldest:
            return []
        done = checked_out(a.get("OryxStatus"))
        return [{"ProcFee": float(p.get("fee") or 0), "ProcCode": str(p.get("code") or ""), "descript": str(p.get("category") or ""),
                 "ProcNum": str(p["id"])} for p in a["_procs"] if _proc_counts(p.get("status"), done)]

    # ── patients: those of the appointments read ──
    def _refresh_directory(self, force=False):
        if force:
            self._send("GET", "")     # the whole patient list: only the API had it

    def knows_patient(self, pat_num):
        return str(pat_num) in self._directory

    def new_patients(self, date_start, date_end):
        out = [{"id": pid, "first": d["FName"], "last": d["LName"], "phone": d["WirelessPhone"] or d["HmPhone"], "email": d["Email"]}
               for pid, d in list(self._directory.items())
               if str(date_start)[:10] <= d["CreatedAt"][:10] and not d["Inactive"]]
        return sorted(out, key=lambda p: int(p["id"]))

    # ── writing: whole jobs, as pms/opendental/client.py has them (only used with ORYX_WRITES, pms/oryx/bookings.py) ──
    @staticmethod
    def whole_jobs():
        from pms.oryx import bookings
        return bookings.on()

    @contextmanager
    def booking(self, apt_datetime, beside=False, picked=(), note="", **_what):
        """picked: the codes of the service, as the clinic's own buttons in Oryx have them; none: the front desk adds the treatment,
        and the note says what was booked. Never Open Dental's default code."""
        before = (_booking.beside, _booking.codes, _booking.note)
        _booking.beside, _booking.codes, _booking.note = bool(beside), list(dict.fromkeys(str(c) for c in picked or ())), str(note or "")
        try:
            yield
        finally:
            _booking.beside, _booking.codes, _booking.note = before

    def _do(self, job):
        a = relay.clinic_job(job)
        row = a.get("appt")
        if isinstance(row, dict) and row.get("id"):
            if a["ok"] or a.get("why") in ("changed", "double"):
                self._wrote(row)
            else:                                  # it was there for a moment
                self._read_again(row)
        return a

    def _read_again(self, row):
        day = "%04d-%02d-%02d" % tuple(row["date"]) if row.get("date") else ""
        with self._guard:
            for store, key in ((self._days, day), (self._people, str(row.get("patient")))):
                if key in store:
                    store[key] = dict(store[key], at=0.0)

    def _wrote(self, row):
        """Our own job left this appointment like this: known at once, in every day and list remembered here."""
        day = "%04d-%02d-%02d" % tuple(row["date"]) if row.get("date") else ""
        with self._guard:
            self._written.pop(row["id"], None)
            self._written[row["id"]] = row
            for k in list(self._written)[:-2000]:
                self._written.pop(k)
            for store, key in ((self._days, day), (self._people, str(row.get("patient")))):
                for k, kept in list(store.items()):
                    had = any(r["id"] == row["id"] for r in kept["rows"])
                    if had or k == key:             # mark "": the next answer brings all rows, never just "same"
                        store[k] = {"at": 0.0, "mark": "", "rows": [r for r in kept["rows"] if r["id"] != row["id"]] + ([row] if k == key else [])}
        self._learn([row])
        before = self._apts.get(str(row["id"]))
        if not self._apts_of([row]) and before:
            self._apts[str(row["id"])] = dict(before, AptStatus="Broken", OryxStatus=str(row.get("status") or ""))

    def get_appointment(self, apt_num):
        if self.whole_jobs() and str(apt_num) not in self._apts:
            raise relay.clinic_failed("/oryx/day", "this appointment hasn't been read yet (the server just started)")
        return super().get_appointment(apt_num)

    def get_patient(self, pat_num):
        if self.whole_jobs() and str(pat_num or "").isdigit() and str(pat_num) not in self._patients:
            self._kept(self._people, str(int(pat_num)), f"/oryx/patient/{int(pat_num)}", NEAR)      # (learns who it is)
            if str(pat_num) not in self._patients:
                raise relay.clinic_failed("/oryx/patient", "this patient hasn't been read yet")
        return super().get_patient(pat_num)

    def _person(self, first, last, phone, email, **more):
        digits = "".join(ch for ch in str(phone or "") if ch.isdigit())[-10:]
        email = str(email or "").strip()
        return dict({"job": "patient", "first": str(first).strip(), "last": str(last).strip(), "phone": digits if len(digits) == 10 else "",
                     "email": email if "@" in email else ""}, **more)

    def _known(self, a, job):
        """The patient of an answer, remembered like one that was read."""
        pid = str(a["patient"])
        self._patients.setdefault(pid, {"FName": job["first"], "LName": job["last"]})
        self._directory.setdefault(pid, {"FName": job["first"], "LName": job["last"], "WirelessPhone": job["phone"], "HmPhone": "", "Email": job["email"],
                                         "Birthdate": "", "PatientSource": "", "CreatedAt": str(a.get("created") or ""), "Inactive": False})
        return {"PatNum": pid, "FName": job["first"], "LName": job["last"]}

    def find_patient_by_phone_or_email(self, phone=None, email=None, first_name=None, last_name=None):
        """The same rule as for Open Dental: the same first and last name, and the same phone or email. Looks only."""
        if not (str(first_name or "").strip() and str(last_name or "").strip()):
            return None
        job = self._person(first_name, last_name, phone, email, look=True)
        if not (job["phone"] or job["email"]):
            return None
        a = self._do(job)
        if a["ok"]:
            return self._known(a, job)
        if a.get("why") == "gone":
            return None
        raise _no(a.get("why"))

    def create_patient(self, first_name, last_name, phone, email, birthdate=None, gender=None):
        job = self._person(first_name, last_name, phone, email, **({"dob": str(birthdate)[:10]} if birthdate else {}),
                           **({"sex": gender} if gender in ("Male", "Female") else {}))
        a = self._do(job)
        if not a["ok"]:
            raise _no(a.get("why"))
        return self._known(a, job)

    def _provider(self, op, day):
        """Who the appointment is with: the calendar's own provider ("prov" in CALENDAR_MAP), else who works in that chair that
        day, else who does most often. None when nobody is known: never guessed."""
        import calendar_sync
        prov = str((calendar_sync.calendar_for_op(op) or {}).get("prov") or "").strip()
        if prov.isdigit() and int(prov) > 0:
            return int(prov)
        there = [a for a in list(self._apts.values()) if str(a.get("Op")) == str(op) and a.get("Providers")]
        for some in ([a for a in there if a["AptDateTime"][:10] == day], there):
            if some:
                return int(Counter(a["Providers"][0] for a in some).most_common(1)[0][0])
        return None

    def create_appointment(self, pat_num, apt_datetime, prov_num=None, op=None, is_new_patient=None, pattern=None):
        when = str(apt_datetime)
        provider = self._provider(op, when[:10])
        if provider is None:
            raise _no("provider")
        codes = [c for c in _booking.codes if CODE.fullmatch(c)][:10]
        more = dict({"codes": codes} if codes else {}, **({"note": _booking.note[:100]} if _booking.note else {}))
        a = self._do({"job": "book", "patient": int(pat_num), "date": when[:10], "start": when[11:16], "mins": 5 * len(pattern or "") or 60, "chair": int(op),
                      "provider": provider, "status": "Unconfirmed", "new": is_new_patient is True, "beside": _booking.beside or chair_rules.double_ok(op), **more})
        if not a["ok"] and a.get("why") != "double":             # double: it's in, next to the front desk's; it gives way (calendar_sync)
            raise _no(a.get("why"))
        left = [c for c in _booking.codes if c not in codes or c in (a.get("left") or [])]
        if left:
            import handlers
            handlers.log(f"WARNING: Oryx appointment {a['appt']['id']} was booked without {', '.join(left)}: Oryx has no such treatment button for a "
                         f"first visit, or didn't take it. The front desk adds it.")
        if a.get("noted") is False:
            import handlers
            handlers.log(f"WARNING: Oryx appointment {a['appt']['id']} was booked without its note ({_booking.note[:100]}).")
        return self.get_appointment(a["appt"]["id"])

    def update_appointment(self, apt_num, apt_datetime, pattern=None, op=None):
        """Moved in GHL by the clinic: also onto a time that's taken (both stay; the Problems page says so). Moved in Oryx since we
        last looked: Oryx's place stays."""
        have, when = self.get_appointment(apt_num), str(apt_datetime)
        a = self._do({"job": "move", "id": int(apt_num), "date": when[:10], "start": when[11:16], "mins": 5 * len(pattern or have["Pattern"]),
                      "chair": int(op if op is not None else have["Op"]), "beside": True,
                      "was": {"date": have["AptDateTime"][:10], "start": have["AptDateTime"][11:16], "chair": int(have["Op"])}})
        if not a["ok"]:
            raise _no(a.get("why"))
        return self.get_appointment(apt_num)

    def break_appointment(self, apt_num, send_to_unscheduled_list=None, break_type=None, because=None):
        """Cancelled. Oryx has no Unscheduled List. A missed visit isn't set from here: the front desk does that in Oryx."""
        if break_type == "Missed":
            raise requests.HTTPError("a missed visit is set in Oryx itself", response=relay.AgentResponse(400, "", {}, relay.ORYX_URL + relay.ORYX_JOB))
        a = self._do({"job": "status", "id": int(apt_num), "to": "Cancelled",
                      "reason": "This time was already taken" if because == "taken" else "Cancelled in GHL"})
        if not a["ok"]:
            raise _no(a.get("why"))
        return {}

    def set_confirmed(self, apt_num, status):
        if status != "Confirmed":
            raise RuntimeError(f"Oryx keeps its own status; {status} isn't set from GHL")
        a = self._do({"job": "status", "id": int(apt_num), "to": "Confirmed"})
        if not a["ok"]:
            raise _no(a.get("why"))
        return {}
