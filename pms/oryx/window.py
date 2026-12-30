"""Oryx through the clinic's own computer (Dec 30): no Oryx API and no Oryx sign-in on our server.

The Profound program there keeps a hidden Oryx window, signed in by the clinic (agent/oryx_window.py), and answers our
questions through the same connection Open Dental's clinics use (pms/opendental/relay.py):
    /oryx/day/<date>     one day's appointments, each with its patient and procedures
    /oryx/patient/<id>   one patient's appointments, any date
    /oryx/chairs         the chairs
A clinic uses this as soon as it has an AGENT_TOKEN. The answers have the same shapes as before (it is an OryxClient), so
the sync, the pipeline and the booking form work unchanged. It only reads.

HOW OFTEN. Every day is remembered and only asked again when it's older than:
    today and tomorrow 20 seconds; the next two weeks 2 minutes; later days 15 minutes; one or two days asked for on
    their own (a booking being made) 20 seconds, and the very moment of booking always (expect_fresh)
The question carries the mark of what we have; when nothing changed only "same" comes back. A day that can't be read fails
the whole look: an appointment is never taken for cancelled because its day couldn't be read.

WHAT IT CAN'T DO (only the API could): lists over years for all patients, production per month, the whole patient list.
Asked for those it raises ApiOff. New patients are the ones seen in the appointments it has read.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import clinic_time
import config
from pms.opendental import relay
from pms.oryx.client import ApiOff, OryxClient, _proc_counts, checked_out, patient_source_text

NEAR, SOON, LATER = 20, 120, 900      # seconds, see the top
AT_ONCE = 2                           # gently: 60 days take about 10 seconds
MAX_DAYS = 130                        # of everybody's appointments in one look
OFF_THE_LIST = ("Cancelled", "CancelledShortNotice", "Rescheduled")    # Oryx's own list keeps them; the sync never saw them


class OryxWindowClient(OryxClient):
    def __init__(self):               # no office, user or password: nothing here signs in anywhere
        self._start_empty()
        self._days = {}               # "YYYY-MM-DD" -> {"at", "mark", "rows"} (rows as the program sent them)
        self._people = {}             # patient id -> the same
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
        if few or abs((d - today).days) <= 1:
            return NEAR
        return SOON if 0 <= (d - today).days <= 14 else LATER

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
            return [a for a in self._apts_of(rows) if first.isoformat() <= a["AptDateTime"][:10] <= last.isoformat()]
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
        return self._apts_of(r for rows in got for r in rows)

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
