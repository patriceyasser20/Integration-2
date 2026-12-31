"""
Thin client for the Open Dental API.

Docs: https://www.opendental.com/resources/OpenDentalAPI.pdf
Auth: every request needs an Authorization header of the form
      "ODFHIR {DeveloperKey}/{CustomerKey}"

Important operational notes (learned from the eConnector testing
you were doing earlier):
- The request travels: your code -> api.opendental.com -> the
  clinic's eConnector -> the clinic's Open Dental server -> back.
- If the clinic's eConnector service is down or Critical, every
  call here will fail or time out. That's not a bug in this script.
- Throttling is per CUSTOMER key. Don't poll too aggressively.
"""

import re
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta

import requests
import chair_rules
import config

from pms.opendental import relay


class _Booking(threading.local):
    now = None                   # the whole booking being made by this thread (see booking() below)


_booking = _Booking()


class OpenDentalClient:
    """Where Open Dental itself does the writes on the clinic's computer (relay.program_writes()), every write below goes
    there as a whole job. Open Dental can't save an appointment without a procedure or keep a new patient without one
    more step, so a booking says all it needs first:

        with od.booking("2027-01-05 09:00:00", prov_num=1, op=3, pattern="XXXXXX", codes=["D0150"]):
            patient = od.create_patient(...)        # a new patient: the patient AND the appointment, in one job
            apt = od.create_appointment(...)        # already there then; for a known patient: the booking, with its codes
            od.attach_procedure(...)                # already on it

    beside=True: the time has an appointment already, and this one goes next to it (Dec 29).
    Through the API nothing changes: booking() only remembers."""

    @contextmanager
    def booking(self, apt_datetime, prov_num=None, op=None, pattern=None, codes=(), beside=False, **_oryx_only):
        before, _booking.now = _booking.now, {"when": str(apt_datetime), "prov": prov_num, "op": op, "pattern": pattern,
                                              "codes": list(dict.fromkeys(str(c) for c in codes or ())), "apt": None,
                                              "pat": None, "beside": beside}
        try:
            yield
        finally:
            _booking.now = before

    @staticmethod
    def whole_jobs():
        return relay.program_writes()

    @staticmethod
    def _slot(when, prov, op, pattern, codes):
        pattern = pattern or getattr(config, "OPENDENTAL_DEFAULT_APPT_PATTERN", "//XXXXXXXX//")
        return {"date": str(when)[:10], "time": str(when)[11:16], "prov": prov, "chair": op, "pattern": pattern,
                "codes": " ".join(codes or [str(config.OPENDENTAL_DEFAULT_PROC_CODE)]),
                "double": "yes" if chair_rules.double_ok(op) or (_booking.now or {}).get("beside") else ""}   # next to another one

    def _new_patient_job(self, first_name, last_name, phone, email, birthdate, gender):
        b = _booking.now
        if not b:
            raise RuntimeError("a new patient goes into Open Dental together with an appointment (od.booking)")
        job = dict(self._slot(b["when"], b["prov"], b["op"], b["pattern"], b["codes"]), do="new_patient", new="yes",
                   first=first_name, last=last_name, phone=self._phone_digits(phone), email=email or "",
                   birthdate=birthdate or "", gender=gender if gender in ("Male", "Female") else "")
        try:
            a = relay.program_job(job)
        except requests.HTTPError as e:
            a = getattr(e, "answer", None) or {}
            if not a.get("pat") or a.get("result") == "taken":     # taken: its time is gone, there's nothing to try again
                raise
            # The patient is there but not the appointment: said, so the caller remembers the patient; its
            # create_appointment then books it (or says why it can't).
        else:
            b.update(apt=a.get("apt") or None, pat=a["pat"])
        return self.get_patient(a["pat"])

    def _book_job(self, pat_num, apt_datetime, prov_num, op, is_new_patient, pattern):
        b = _booking.now
        if b and b["apt"] and str(b["pat"]) == str(pat_num) and b["when"] == str(apt_datetime):
            return self.get_appointment(b["apt"])          # made together with the patient
        job = dict(self._slot(apt_datetime, prov_num, op, pattern, b["codes"] if b else []), do="book", pat=pat_num)
        if is_new_patient is not None:
            job["new"] = "yes" if is_new_patient else "no"
        a = relay.program_job(job)
        if b:
            b.update(apt=a["apt"], pat=pat_num)
        return self.get_appointment(a["apt"])

    def set_procedures(self, apt_num, codes):
        """The whole list of codes the appointment should have (whole jobs only)."""
        return relay.program_job({"do": "procedures", "apt": apt_num, "codes": " ".join(dict.fromkeys(codes))})

    def fill_contact_if_missing(self, pat_num, phone=None, email=None):
        """A phone / email for a patient who has none in Open Dental (whole jobs only). What's there is never replaced.
        Returns the names of what was filled in."""
        p = self.get_patient(pat_num)
        want = {}
        digits = self._phone_digits(phone)
        if len(digits) == 10 and not any(self._phone_digits(p.get(k)) for k in ("WirelessPhone", "HmPhone", "WkPhone")):
            want["phone"] = digits
        if str(email or "").strip() and not str(p.get("Email") or "").strip():
            want["email"] = str(email).strip()
        if want:
            relay.program_job(dict(want, do="details", pat=pat_num))
        return sorted(want)
    def __init__(self):
        if relay.route() == "cloud" and not (config.OPENDENTAL_DEVELOPER_KEY and config.OPENDENTAL_CUSTOMER_KEY):
            raise ValueError(
                "Missing Open Dental API keys. Set OPENDENTAL_DEVELOPER_KEY "
                "and OPENDENTAL_CUSTOMER_KEY as environment variables."
            )
        self.base_url = config.OPENDENTAL_BASE_URL
        self.headers = {
            "Authorization": (
                f"ODFHIR {config.OPENDENTAL_DEVELOPER_KEY}/"
                f"{config.OPENDENTAL_CUSTOMER_KEY}"
            ),
            "Content-Type": "application/json",
        }

    @property
    def _http(self):
        """Straight to Open Dental's cloud, or through the clinic's Profound Agent: see pms/opendental/relay.py.
        A property (not set in __init__) so a client made without __init__ (tests, tools) works the same."""
        t = self.__dict__.get("_transport")
        if t is None or t.base_url != str(self.base_url).rstrip("/"):
            t = self.__dict__["_transport"] = relay.Transport(self.base_url)
        return t

    def get_appointments(self, date_start=None, date_end=None, offset=0, pat_num=None, op=None):
        """
        Fetch appointments, optionally filtered by date range.
        Open Dental paginates in blocks of 100; use `offset` to page
        through (e.g. offset=100 returns records 100-199).
        """
        params = {"Offset": offset, "ClinicNum": 0}
        if pat_num:
            params["PatNum"] = pat_num   # one patient only (callers still check PatNum on each result)
        if op is not None:
            params["Op"] = op            # one chair only (callers still check Op on each result)
        if date_start:
            params["dateStart"] = date_start  # format: YYYY-MM-DD
        if date_end:
            params["dateEnd"] = date_end

        resp = self._http.get(
            f"{self.base_url}/appointments",
            headers=self.headers,
            params=params,
            timeout=30,
        )
        self._raise_for_status(resp)
        return resp.json()

    def get_operatories(self):
        """The clinic's operatories (chairs): OpNum, OpName, Abbrev, ..."""
        resp = self._http.get(f"{self.base_url}/operatories", headers=self.headers, timeout=30)
        self._raise_for_status(resp)
        data = resp.json()
        return data if isinstance(data, list) else []

    def get_patient(self, pat_num):
        """Fetch a single patient's details by their Open Dental PatNum."""
        resp = self._http.get(
            f"{self.base_url}/patients/{pat_num}",
            headers=self.headers,
            timeout=30,
        )
        self._raise_for_status(resp)
        return resp.json()

    # Open Dental's list of patient sources is short and fixed per clinic ("Google", "Friend", ...): read once.
    _source_names = None

    @staticmethod
    def _is_doctor(row):
        return str(row.get("IsDoctor", "")).strip().lower() in ("true", "1", "yes")

    def patient_source_of(self, pat_num):
        """The PATIENT SOURCE: where this patient said they heard about the clinic ("Google", "Walk-in", ...), or ""
        when nobody filled it in. Used as the Source on their GHL card and contact.

        Open Dental keeps it in its "referral" tables (referralattaches joins a patient to a row of the list), and
        that list ALSO holds dentists. A dentist sending a patient to the clinic is a REFERRAL, not a patient source,
        so rows marked IsDoctor are skipped; so are outgoing rows (RefType other than 1: specialists the clinic sent
        the patient TO). Any failure is swallowed: a missing source must never stop an appointment from syncing."""
        try:
            resp = self._http.get(f"{self.base_url}/referralattaches", headers=self.headers,
                                params={"PatNum": pat_num}, timeout=30)
            if resp.status_code >= 400:
                return ""
            rows = resp.json()
            if not isinstance(rows, list):
                return ""
            if self._source_names is None:
                r = self._http.get(f"{self.base_url}/referrals", headers=self.headers, timeout=30)
                data = r.json() if r.status_code < 400 else []
                type(self)._source_names = {
                    str(x.get("ReferralNum")): ("" if self._is_doctor(x)
                                                else str(x.get("LName") or x.get("FName") or "").strip())
                    for x in (data if isinstance(data, list) else [])
                }
            names = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                # RefType 1 / "RefFrom" = the patient came FROM here. 0 / "RefTo" and 2 are the clinic sending them
                # somewhere (0 is a real value, not "missing": it must not count as 1).
                rt = row.get("RefType")
                if str("1" if rt in (None, "") else rt) not in ("1", "RefFrom"):
                    continue
                n = self._source_names.get(str(row.get("ReferralNum")), "")   # "" for a dentist
                if n and n not in names:
                    names.append(n)
            return ", ".join(names)
        except Exception:
            return ""

    def patient_created_at(self, pat_num):
        """When the patient was entered in Open Dental, if Open Dental's answer says ("" otherwise)."""
        try:
            rec = self.get_patient(pat_num) or {}
        except Exception:
            return ""
        for k in ("SecDateEntry", "SecDateTEntry", "DateTimeEntry", "DateEntry"):
            v = str(rec.get(k) or "")
            if len(v) >= 10 and v[4] == "-" and not v.startswith("0001"):
                return v
        return ""

    def set_birthdate_if_missing(self, pat_num, birthdate):
        """Fill in the birth date of a patient who has none (Open Dental shows 01/01/0001). A date that is
        already there is never overwritten. Returns True if it was written."""
        cur = str(self.get_patient(pat_num).get("Birthdate") or "")
        if cur and not cur.startswith("0001") and cur != "0000-00-00":
            return False
        if self.whole_jobs():
            relay.program_job({"do": "details", "pat": pat_num, "birthdate": birthdate})
            return True
        resp = self._http.put(f"{self.base_url}/patients/{pat_num}", headers=self.headers,
                            json={"Birthdate": birthdate}, timeout=30)
        self._raise_for_status(resp)
        return True

    def get_procedures_for_appointment(self, apt_num):
        """
        Fetch the procedures attached to a specific appointment, so we
        can total up their fees (ProcFee) for the GHL opportunity value.
        Returns a list of procedure records (possibly empty).
        """
        resp = self._http.get(
            f"{self.base_url}/procedurelogs",
            headers=self.headers,
            params={"AptNum": apt_num},
            timeout=30,
        )
        self._raise_for_status(resp)
        procs = resp.json()
        if not isinstance(procs, list):
            return []
        # Don't trust the server-side filter: your totals came out far
        # higher than Open Dental's "Fee This Appt", so keep only
        # procedures that are really attached to THIS appointment, and
        # ignore deleted ones.
        mine = []
        for p in procs:
            if "AptNum" in p and str(p.get("AptNum")) != str(apt_num):
                continue
            if str(p.get("ProcStatus", "")).upper() in ("D", "DELETED"):
                continue
            mine.append(p)
        return mine

    def get_patient_procedures(self, pat_num):
        """Every procedure on a patient's chart (used to see whether Open Dental recorded a
        broken appointment as Missed, D9986, or Cancelled, D9987)."""
        resp = self._http.get(
            f"{self.base_url}/procedurelogs",
            headers=self.headers,
            params={"PatNum": pat_num},
            timeout=30,
        )
        self._raise_for_status(resp)
        procs = resp.json()
        return procs if isinstance(procs, list) else []

    def production_by_day(self, since):
        """The clinic's production per day from `since` ("YYYY-MM-DD") on: {"YYYY-MM-DD": {"count", "total"}}.
        A READ-ONLY query (PUT /queries/ShortQuery; Open Dental screens it to be read-only), read 100 rows a page:
        completed procedures (ProcStatus 2), fee x units, by procedure date -- the "Production" column of Open Dental's
        Production and Income report (checked on the Demo clinic, Oct 2026: $539.00 both). Scheduled work isn't
        counted. Used by production_job.py. No patient columns are read."""
        since = str(since or "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", since):
            raise ValueError(f"not a date: {since[:20]!r}")
        sql = ("SELECT DATE_FORMAT(ProcDate,'%Y-%m-%d') AS ProdDay, COUNT(*) AS Procs, "
               "ROUND(SUM(ProcFee*(UnitQty+BaseUnits)),2) AS Gross FROM procedurelog "
               f"WHERE ProcStatus=2 AND ProcDate >= '{since}' GROUP BY ProdDay ORDER BY ProdDay")
        out, offset = {}, 0
        for _ in range(100):                      # 100 pages x 100 days: far more than any clinic needs
            url = f"{self.base_url}/queries/ShortQuery" + (f"?Offset={offset}" if offset else "")
            resp = self._http.put(url, headers=self.headers, json={"SqlCommand": sql}, timeout=120)
            self._raise_for_status(resp)
            rows = resp.json()
            rows = rows if isinstance(rows, list) else []
            for r in rows:
                day = str((r or {}).get("ProdDay") or "")
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                    continue
                try:
                    v = out.setdefault(day, {"count": 0, "total": 0.0})
                    v["count"] += int(float(r.get("Procs") or 0))
                    v["total"] = round(v["total"] + float(r.get("Gross") or 0), 2)
                except (TypeError, ValueError):
                    continue
            if len(rows) < 100:
                break
            offset += len(rows)
        return out

    @staticmethod
    def _phone_digits(phone):
        """Digits only, last 10 -- so GHL's "+10120658898" matches Open
        Dental's "012-0658898"."""
        digits = "".join(ch for ch in str(phone or "") if ch.isdigit())
        return digits[-10:] if len(digits) > 10 else digits

    def find_patient_by_phone_or_email(self, phone=None, email=None,
                                       first_name=None, last_name=None):
        """
        Look for an existing patient before creating a new one. Searches by
        email, then by phone (Open Dental's `Phone` filter checks home, work
        and wireless). When a name is given, the match must have that name,
        so a family member who shares a phone or email isn't reused.

        NOTE: Open Dental's GET /patients only accepts LName, FName, Phone,
        Birthdate, Email, ... -- NOT "WirelessPhone".
        """
        # THE RULE: the same first AND last name, plus the same email OR the same phone (either one is
        # enough, the other may differ). A phone or email alone never identifies a patient: a family shares them.
        if not (str(first_name or "").strip() and str(last_name or "").strip()):
            return None
        searches = []
        if email:
            searches.append({"Email": email})
        digits = self._phone_digits(phone)
        if digits:
            searches.append({"Phone": digits})

        for params in searches:
            resp = self._http.get(
                f"{self.base_url}/patients",
                headers=self.headers,
                params=params,
                timeout=30,
            )
            self._raise_for_status(resp)
            results = resp.json()
            if not isinstance(results, list):
                continue
            for p in results:
                same = (
                    str(p.get("FName", "")).strip().lower() == first_name.strip().lower()
                    and str(p.get("LName", "")).strip().lower() == last_name.strip().lower()
                )
                if same:
                    return p
        return None

    def create_patient(self, first_name, last_name, phone, email, birthdate=None, gender=None):
        """Create a new patient record, or return the existing one if
        a match is found by phone/email (and name) first."""
        if self.whole_jobs():      # the program on the clinic's computer looks for them itself, right before it adds them
            return self._new_patient_job(first_name, last_name, phone, email, birthdate, gender)
        existing = self.find_patient_by_phone_or_email(
            phone=phone, email=email, first_name=first_name, last_name=last_name
        )
        if existing:
            return existing

        payload = {
            "LName": last_name,
            "FName": first_name,
            "WirelessPhone": phone or "",
            "Email": email or "",
        }
        if birthdate:
            payload["Birthdate"] = birthdate   # yyyy-MM-dd
        if gender in ("Male", "Female"):
            payload["Gender"] = gender
        resp = self._http.post(
            f"{self.base_url}/patients",
            headers=self.headers,
            json=payload,
            timeout=30,
        )
        self._raise_for_status(resp)
        return resp.json()

    def create_appointment(self, pat_num, apt_datetime, prov_num, op, is_new_patient=None, pattern=None):
        """
        Create a new appointment. apt_datetime should be a string like
        "2026-10-15 14:30:00". Open Dental's desktop UI enforces "at
        least one procedure must be attached" before an appointment can
        be saved -- this call creates the appointment itself; call
        attach_procedure() afterward to satisfy that requirement.

        is_new_patient: True/False sets the appointment's "New Patient"
        checkbox; None leaves it alone. If this Open Dental version doesn't
        accept the field, the appointment is created without it.
        """
        if self.whole_jobs():
            return self._book_job(pat_num, apt_datetime, prov_num, op, is_new_patient, pattern)
        payload = {
            "PatNum": pat_num,
            "AptDateTime": apt_datetime,
            "ProvNum": prov_num,
            "Op": op,
            "AptStatus": "Scheduled",
            # Duration: each character is 5 minutes ("/" = assistant time,
            # "X" = provider time). Without a pattern the appointment can
            # end up with no length and not draw on the schedule.
            # 12 characters = 60 minutes. Override in config.py with
            # OPENDENTAL_DEFAULT_APPT_PATTERN if you want a different length.
            "Pattern": pattern or getattr(config, "OPENDENTAL_DEFAULT_APPT_PATTERN", "//XXXXXXXX//"),
        }
        if is_new_patient is not None:
            payload["IsNewPatient"] = "true" if is_new_patient else "false"
        resp = self._http.post(
            f"{self.base_url}/appointments",
            headers=self.headers,
            json=payload,
            timeout=30,
        )
        if resp.status_code == 400 and "IsNewPatient" in payload and "IsNewPatient" in resp.text:
            print("  NOTE: this Open Dental version didn't accept IsNewPatient; booking without it.")
            payload.pop("IsNewPatient")
            resp = self._http.post(
                f"{self.base_url}/appointments",
                headers=self.headers,
                json=payload,
                timeout=30,
            )
        self._raise_for_status(resp)
        return resp.json()

    def attach_procedure(self, pat_num, apt_num, proc_code, proc_date=None):
        """
        Attach a procedure to an appointment via /procedurelogs. This
        mirrors the "at least one procedure must be attached" rule the
        desktop UI enforces -- untested against a real clinic's fee
        schedule, so confirm proc_code and the resulting fee are what
        you expect before relying on this in production.
        """
        if self.whole_jobs():
            b = _booking.now
            if b and str(b["apt"]) == str(apt_num) and str(proc_code) in (b["codes"] or [str(config.OPENDENTAL_DEFAULT_PROC_CODE)]):
                return {}                                   # it went with the booking
            have = [str(p.get("procCode") or p.get("ProcCode") or "") for p in self.get_procedures_for_appointment(apt_num)]
            return self.set_procedures(apt_num, [c for c in have if c] + [str(proc_code)])
        payload = {
            "PatNum": pat_num,
            "AptNum": apt_num,
            "procCode": proc_code,  # Open Dental's docs spell it this way
            "ProcCode": proc_code,  # harmless duplicate in case casing matters
            "ProcDate": proc_date,  # required: "YYYY-MM-DD"
            "ProcStatus": "TP",  # Treatment Planned
        }
        resp = self._http.post(
            f"{self.base_url}/procedurelogs",
            headers=self.headers,
            json=payload,
            timeout=30,
        )
        self._raise_for_status(resp)
        return resp.json()

    def delete_procedure(self, proc_num):
        """Remove a procedure from the chart (DELETE /procedurelogs/{ProcNum})."""
        if self.whole_jobs():
            raise RuntimeError("procedures change as a whole list on this clinic's computer (od.set_procedures)")
        resp = self._http.delete(
            f"{self.base_url}/procedurelogs/{proc_num}",
            headers=self.headers,
            timeout=30,
        )
        self._raise_for_status(resp)

    def get_payments(self, pat_num):
        """All payments recorded for one patient (PayNum, PayDate, PayAmt ...).
        Refunds come back as negative amounts."""
        timeout = getattr(config, "OPENDENTAL_PAYMENT_TIMEOUT", 90)
        for attempt in (1, 2):  # Open Dental's API is sometimes slow: one retry
            try:
                resp = self._http.get(
                    f"{self.base_url}/payments",
                    headers=self.headers,
                    params={"PatNum": pat_num},
                    timeout=timeout,
                )
                break
            except requests.exceptions.Timeout:
                if attempt == 2:
                    raise
        self._raise_for_status(resp)
        data = resp.json()
        return data if isinstance(data, list) else []

    def get_appointment(self, apt_num):
        """Fetch a single appointment by AptNum (404 if it was deleted)."""
        resp = self._http.get(
            f"{self.base_url}/appointments/{apt_num}",
            headers=self.headers,
            timeout=30,
        )
        self._raise_for_status(resp)
        return resp.json()

    def _taken(self, appt, when, pattern=None):
        """Is another appointment in this one's chair at that time? The clinic may move it there all the same (Dec 29)."""
        def span(start, p):
            start = datetime.strptime(str(start)[:16].replace("T", " "), "%Y-%m-%d %H:%M")
            return start, start + timedelta(minutes=5 * len(p or "") or 60)
        s1, e1 = span(when, pattern or appt.get("Pattern"))
        offset, seen = 0, set()
        while True:
            rows = self.get_appointments(date_start=when[:10], date_end=when[:10], offset=offset, op=appt.get("Op"))
            new = [a for a in rows or [] if a.get("AptNum") not in seen]
            for a in new:
                seen.add(a.get("AptNum"))
                if (str(a.get("AptNum")) == str(appt.get("AptNum")) or str(a.get("Op")) != str(appt.get("Op"))
                        or a.get("AptStatus") not in ("Scheduled", "Complete", "ASAP")):
                    continue
                s2, e2 = span(a.get("AptDateTime"), a.get("Pattern"))
                if s1 < e2 and e1 > s2:
                    return True
            if not new:
                return False
            offset += len(rows)

    def update_appointment(self, apt_num, apt_datetime, pattern=None, op=None):
        """Move an existing appointment to a new date/time (and, if `pattern`
        is given, change its length: one character = 5 minutes; if `op` is
        given, to that chair: Dec 29)."""
        if self.whole_jobs():
            a = dict(self.get_appointment(apt_num) or {}, **({"Op": op} if op is not None else {}))
            double = chair_rules.double_ok(a.get("Op")) or self._taken(a, str(apt_datetime), pattern)
            relay.program_job(dict({"do": "move", "apt": apt_num, "date": str(apt_datetime)[:10],
                               "time": str(apt_datetime)[11:16], "pattern": pattern or "", "double": "yes" if double else ""},
                                   **({"chair": op} if op is not None else {})))      # not named: its own chair
            return self.get_appointment(apt_num)
        body = {"AptDateTime": apt_datetime}
        if pattern:
            body["Pattern"] = pattern
        if op is not None:
            body["Op"] = int(op)
        resp = self._http.put(
            f"{self.base_url}/appointments/{apt_num}",
            headers=self.headers,
            json=body,
            timeout=30,
        )
        self._raise_for_status(resp)
        return resp.json()

    def break_appointment(self, apt_num, send_to_unscheduled_list=None, break_type=None, because=None):
        """Cancel (break) an appointment. Open Dental REQUIRES the sendToUnscheduledList field:
          True  -> the appointment leaves the schedule and goes to the
                   Unscheduled List (ready to be rebooked)
          False -> it is marked broken and stays where it was on the schedule,
                   drawn with a cross through it
        break_type: "Missed" or "Cancelled" (the two Break Appointment choices in Open Dental).
        because="taken": only for the message on the clinic's screen (whole jobs): an online booking gives way.
        Default for the first comes from config.OPENDENTAL_BREAK_SEND_TO_UNSCHEDULED (True)."""
        if send_to_unscheduled_list is None:
            send_to_unscheduled_list = bool(
                getattr(config, "OPENDENTAL_BREAK_SEND_TO_UNSCHEDULED", True)
            )
        if self.whole_jobs():
            return relay.program_job(dict({"do": "break", "apt": apt_num, "type": break_type or "Cancelled",
                                           "then": "unscheduled" if send_to_unscheduled_list else "leave"},
                                          **({"because": because} if because else {})))
        body = {"sendToUnscheduledList": send_to_unscheduled_list}
        if break_type:
            body["breakType"] = break_type
        resp = self._http.put(
            f"{self.base_url}/appointments/{apt_num}/Break",
            headers=self.headers,
            json=body,
            timeout=30,
        )
        if resp.status_code == 400 and break_type and "breakType" in resp.text:
            print("  NOTE: this Open Dental version didn't accept breakType; breaking without it.")
            body.pop("breakType")
            resp = self._http.put(
                f"{self.base_url}/appointments/{apt_num}/Break",
                headers=self.headers,
                json=body,
                timeout=30,
            )
        self._raise_for_status(resp)
        return resp.json() if resp.content else {}

    # ── confirmation status (Unconfirmed / Confirmed / Arrived ...) ─────
    def _learn_confirmations(self, appts):
        """Open Dental returns BOTH "Confirmed": 22 and "confirmed": "Arrived" on every appointment,
        which tells us each status' number without any extra setup."""
        cache = self.__dict__.setdefault("_conf_defnums", {})
        for a in appts or []:
            num, name = a.get("Confirmed"), a.get("confirmed")
            if name and str(num).strip().isdigit() and not str(name).strip().isdigit():
                cache[str(name).strip().lower()] = int(num)

    def confirmation_defnum(self, status_name):
        """Open Dental's number (DefNum) for a confirmation status name, or None.
        Order: config.OPENDENTAL_CONFIRMED_DEFNUMS, TREATMENT_CONFIRMED_DEFNUM (Arrived), then learned
        from the appointments Open Dental returns."""
        from datetime import date, timedelta
        want = str(status_name).strip().lower()
        known = {str(k).lower(): v for k, v in (getattr(config, "OPENDENTAL_CONFIRMED_DEFNUMS", {}) or {}).items()}
        if want == "arrived" and str(getattr(config, "TREATMENT_CONFIRMED_DEFNUM", "") or "").strip():
            known.setdefault("arrived", config.TREATMENT_CONFIRMED_DEFNUM)
        if str(known.get(want, "")).strip():
            return int(known[want])
        cache = self.__dict__.setdefault("_conf_defnums", {})
        if want not in cache and not self.__dict__.get("_defs_asked"):
            # Open Dental's own list of confirmation statuses (Setup -> Definitions -> Appt Confirmed, category 2):
            # gives every number even when no appointment has that status yet
            self._defs_asked = True
            try:
                resp = self._http.get(f"{self.base_url}/definitions", headers=self.headers,
                                    params={"Category": 2}, timeout=30)
                self._raise_for_status(resp)
                for d in resp.json() or []:
                    name, num = d.get("ItemName"), d.get("DefNum")
                    if name and str(num).strip().isdigit() and str(d.get("Category", 2)) == "2":
                        cache.setdefault(str(name).strip().lower(), int(num))
            except Exception:
                pass   # older Open Dental without this list: learned from the appointments below
        for back, ahead in ((60, 120), (400, 400)):
            if want in cache:
                break
            for offset in range(0, 500, 100):
                page = self.get_appointments(
                    date_start=(date.today() - timedelta(days=back)).isoformat(),
                    date_end=(date.today() + timedelta(days=ahead)).isoformat(), offset=offset)
                self._learn_confirmations(page)
                if want in cache or not isinstance(page, list) or len(page) < 100:
                    break
        return cache.get(want)

    def set_confirmed(self, apt_num, status_name):
        """Set the appointment's confirmation status by name and CHECK that Open Dental really changed it
        (Open Dental ignores fields it doesn't recognise and still answers 200). Raises if it didn't."""
        if self.whole_jobs():
            relay.program_job({"do": "confirm", "apt": apt_num, "status": status_name})   # it reads it back itself
            return self.get_appointment(apt_num)
        defnum = self.confirmation_defnum(status_name)
        if defnum is None:
            raise RuntimeError(
                f"don't know Open Dental's number for the status '{status_name}'. Add it in config.py, e.g. "
                f"OPENDENTAL_CONFIRMED_DEFNUMS = {{'{status_name}': 22}} (the number shows as \"Confirmed\" "
                f"on an appointment that already has that status, see tools/show_appointment.py)")
        got = None
        for body in ({"Confirmed": defnum}, {"confirmed": defnum}):
            resp = self._http.put(
                f"{self.base_url}/appointments/{apt_num}",
                headers=self.headers,
                json=body,
                timeout=30,
            )
            self._raise_for_status(resp)
            got = self.get_appointment(apt_num)
            got = got[0] if isinstance(got, list) and got else (got or {})
            names = [str(v).strip().lower() for k, v in got.items() if str(k).lower() == "confirmed"]
            if str(status_name).strip().lower() in names or str(defnum) in names:
                return got
        raise RuntimeError(f"Open Dental accepted the change to '{status_name}' but the appointment still shows "
                           f"{[v for k, v in got.items() if str(k).lower() == 'confirmed']}")

    @staticmethod
    def _raise_for_status(resp):
        if resp.status_code == 429:
            retry_after = resp.headers.get("Retry-After", "unknown")
            raise RuntimeError(
                f"Open Dental API rate-limited us. Retry-After: {retry_after}s. "
                "Slow down the poll interval."
            )
        if resp.status_code == 401:
            raise RuntimeError(
                "Open Dental API rejected credentials. Check that the "
                "Developer Key and Customer Key are both correct, and that "
                "the clinic hasn't disabled the key under Setup -> "
                "Advanced Setup -> API."
            )
        if resp.status_code >= 400:
            print(f"  DEBUG - Open Dental response body: {resp.text}")
        resp.raise_for_status()
