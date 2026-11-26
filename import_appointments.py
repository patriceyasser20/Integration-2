"""ONE-TIME: bring the clinic's appointments from FROM to TO into GHL. Works for Oryx and Open Dental clinics.
Run on the Render Shell.

DEFAULT NOW (Patrice, Nov 12): NEW CARDS ONLY. A card already in GHL is left exactly as it is. A patient with a 2026
appointment and no card gets ONE card: came through us (a GHL lead first) -> Treatment Started with everything since
the first appointment if they completed an appointment, else Appointment Booked; came to the clinic directly ->
Existing Patient ($0, box ticked). The rules below (moving / updating existing cards) only run with --touch-existing.

    python import_appointments.py mississauga                       DRY RUN: what would happen, nothing changed
    python import_appointments.py mississauga --apply --limit 3     does it for 3 patients, to check in GHL
    python import_appointments.py mississauga --apply               does it for all
    options: --from 2026-01-01 --to 2026-10-31 (defaults)
             --value-since 2026-01-01   count only the visits from that day in the card's VALUE (default "first":
                                        everything since the patient's first appointment)

Only patients with a real appointment (not cancelled, no show, unscheduled or a treatment plan) in that window
are touched; a contact without one gets no card. For each of them:
  1. the patient's GHL contact: the sync's own link, else a contact with the SAME NAME and the same phone or email.
     Not in GHL -> the contact is CREATED, but only for a patient with a phone or an email (name, phone, email,
     the patient source as its source, tag "<system> import", and the date AND time the patient was created in the
     practice system in the "Patient Created ..." contact fields: a Date field gets the day, a text field
     "YYYY-MM-DD HH:MM"). A phone / email already on another contact (a family member, or the same person typed
     differently in GHL): this contact is made without it, tagged "phone number or email belongs to another
     contact", with a note naming the first contact.
     Every matched contact whose Source is empty or one of ours gets the PATIENT SOURCE as its Source.
  2. what the patient SPENT: the fees of every visit they came to (checked out / complete / arrived).
  3. the contact's card (opportunity), never a second one. Three kinds of patient:
     A came through us      the sync's own marketing win: Treatment Started once they completed an appointment,
                            value = the visits SINCE THE LEAD
     B lead, then direct    a lead's card is in GHL (a form, a call, an ad) but they went to the clinic directly:
                            Treatment Started once they completed an appointment, value = SINCE THE FIRST APPOINTMENT
     D direct               never a lead, or the lead card was made AFTER their first appointment (already a
                            patient: a call to the clinic, a form filled in later): Existing Patient, box ticked
     A / B with no completed appointment but an UPCOMING one -> Appointment Booked (left if already in Appointment
     Booked, Virtual Consult Booked or Treatment Started). D: Existing Patient even with an upcoming appointment
     (a direct patient's card already in Treatment Started is left where it is).
     No card -> CREATED ($0) in Existing Patient, with the patient
     source as its source and the first appointment as its "custom creation date"; the contact gets the tag
     "sync existing patient". A card in ANOTHER pipeline only -> left alone and listed.
A LEAD holding the patient's phone (else email) under another name ("Mike" on a form, "Michael" at the clinic) is the
same person (Patrice, Nov 19), unless that contact is another patient's. Records marked "_dup" are skipped.
Nothing is ever deleted, a value is never lowered or cleared, and an abandoned / lost card that is moved is
opened again. Only ids and counts are printed, no names. --check ID,ID shows what happens to those contacts.
"""
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
APPLY = "--apply" in sys.argv


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv and sys.argv.index(name) + 1 < len(sys.argv) else default


LIMIT = int(arg("--limit", "0") or 0)
CHECK = [c for c in (arg("--check", "") or "").split(",") if c]     # contact ids: print what happens to each
LIST_TS = "--list-ts" in sys.argv    # list the direct patients' cards that are in Treatment Started
SHOW = "--show" in sys.argv          # with --list-ts: names too (keep the output inside the team)
# Patrice, Nov 12: ONLY the imported appointments get cards; a card already in GHL is NOT touched (column, value,
# fields, status). --touch-existing brings back the older rules that also moved / updated existing cards.
TOUCH_EXISTING = "--touch-existing" in sys.argv
# contacts checked by hand: the same-name contact with a card is a DIFFERENT person -> they get their own card
NOT_SAME = {c for c in (arg("--not-same", "") or "").split(",") if c}
FROM, TO = arg("--from", "2026-01-01"), arg("--to", "2026-10-31")
VALUE_SINCE = arg("--value-since", "first")  # the card's VALUE counts visits from this day ("first" = the patient's
                                              # first appointment: their total since then)
WORKFLOW_SOURCES = {"instagram dm", "facebook dm"}     # a contact source that would start the clinic's DM workflow
SKIP_STATUS = ("Broken", "UnschedList", "Planned")

if os.environ.get("IMPAPT_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/impapt_data")
    env["IMPAPT_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
config.ORYX_PIPELINE = True                 # phones and emails from Oryx's patient list
import pms
import calendar_sync as cs
from ghl_client import GHLClient

g = GHLClient()
LABEL = pms.capabilities().label
ORYX = LABEL.lower() == "oryx"


def tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(getattr(config, "GHL_TIMEZONE", "") or "America/Toronto")
    except Exception:
        return timezone.utc


TZ = tz()


def call(method, url, **kw):
    r = None
    for attempt in range(6):
        try:
            r = requests.request(method, url, headers=g.headers, timeout=45, **kw)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            time.sleep(5 * (attempt + 1)); continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(8 * (attempt + 1)); continue
        time.sleep(0.12)
        return r
    return r


def cards_of(contact_id):
    """EVERY card of a contact, whatever its status (open, won, lost, abandoned). GHL's card search without
    status=all leaves out won / lost / abandoned cards - such a contact would wrongly look like it has no card and
    get a second one. Raises when GHL can't be read (the patient is then not given a card)."""
    r = call("GET", f"{g.base_url}/opportunities/search",
             params={"location_id": config.GHL_LOCATION_ID, "contact_id": contact_id, "status": "all", "limit": 100})
    if r is None or r.status_code >= 400:
        raise RuntimeError(f"couldn't read the cards of contact {contact_id} (HTTP {getattr(r, 'status_code', '?')})")
    return r.json().get("opportunities") or []


def all_pipeline_cards():
    """Every card of the pipeline, any status: {contact id: [card, ...]}."""
    out, seen, page, extra = {}, set(), 1, {}
    while True:
        params = {"location_id": config.GHL_LOCATION_ID, "pipeline_id": config.GHL_PIPELINE_ID, "limit": 100,
                  "status": "all"}
        params.update(extra or {"page": page})
        r = call("GET", f"{g.base_url}/opportunities/search", params=params)
        if r is None or r.status_code >= 400:
            raise SystemExit(f"Couldn't read the pipeline's cards (HTTP {getattr(r, 'status_code', '?')}). Stopped.")
        data = r.json()
        rows = [o for o in data.get("opportunities") or [] if o.get("id") not in seen]
        seen.update(o.get("id") for o in rows)
        for o in rows:
            out.setdefault(o.get("contactId") or (o.get("contact") or {}).get("id"), []).append(o)
        if len(data.get("opportunities") or []) < 100 or not rows:
            return out
        meta = data.get("meta") or {}
        if meta.get("startAfterId"):
            extra = {"startAfter": meta.get("startAfter"), "startAfterId": meta["startAfterId"]}
        else:
            page += 1


def all_contacts_by_name():
    """Every GHL contact: {"first last" (lower case): [contact id, ...]}."""
    out, after = {}, None
    while True:
        body = {"locationId": config.GHL_LOCATION_ID, "pageLimit": 100}
        if after:
            body["searchAfter"] = after
        r = call("POST", f"{g.base_url}/contacts/search", json=body)
        if r is None or r.status_code >= 400:
            raise SystemExit(f"Couldn't read the GHL contacts (HTTP {getattr(r, 'status_code', '?')}). Stopped.")
        rows = r.json().get("contacts") or []
        for c in rows:
            nm = " ".join(f"{c.get('firstName') or ''} {c.get('lastName') or ''}".lower().split())
            if nm:
                out.setdefault(nm, []).append(c["id"])
        if len(rows) < 100 or not rows[-1].get("searchAfter"):
            return out
        after = rows[-1]["searchAfter"]


def retry(fn, *a, **kw):
    """A GHL call that tries again when GHL is briefly down (503 / 502 / 429 / connection refused), up to 6 times over
    about 2 minutes, instead of stopping the whole run. Any other error is raised as before."""
    for attempt in range(6):
        try:
            return fn(*a, **kw)
        except requests.exceptions.HTTPError as e:
            code = getattr(e.response, "status_code", 0) or 0
            if code != 429 and code < 500 or attempt == 5:
                raise
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            if attempt == 5:
                raise
        print(f"    GHL didn't answer, trying again in {10 * (attempt + 1)} s")
        time.sleep(10 * (attempt + 1))


def squash(v):
    return "".join(ch for ch in str(v or "").lower() if ch.isalpha())


def digits(v):
    return "".join(ch for ch in str(v or "") if ch.isdigit())[-10:]


def phone_of(raw):
    d = re.sub(r"\D", "", str(raw or ""))
    if len(d) == 10:
        d = "1" + d
    return "+" + d if len(d) == 11 else None


def email_of(raw):
    e = str(raw or "").strip().lower()
    return e if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", e) else None


def field(model, *words):
    """Id of the custom field (contact / opportunity) whose name holds all these words, or None."""
    r = call("GET", f"{g.base_url}/locations/{config.GHL_LOCATION_ID}/customFields", params={"model": model})
    for f in (r.json().get("customFields") or []) if r is not None and r.status_code < 400 else []:
        n = str(f.get("name", "")).lower()
        if all(w in n for w in words):
            return f.get("id")
    return None


def fields_named(model, *words):
    """[(id, dataType)] of every custom field (contact / opportunity) whose name holds all these words."""
    r = call("GET", f"{g.base_url}/locations/{config.GHL_LOCATION_ID}/customFields", params={"model": model})
    out = []
    for f in (r.json().get("customFields") or []) if r is not None and r.status_code < 400 else []:
        n = str(f.get("name", "")).lower()
        if all(w in n for w in words):
            out.append((f.get("id"), str(f.get("dataType") or "").upper()))
    return out


def clinic_time(raw):
    """A creation time from the practice system -> "YYYY-MM-DD HH:MM" at the clinic ("" if unreadable)."""
    t = str(raw or "").strip()
    if not t:
        return ""
    try:
        dt = datetime.fromisoformat(t.replace("Z", "+00:00"))
    except ValueError:
        return t[:10] if re.match(r"\d{4}-\d{2}-\d{2}", t) else ""
    if dt.tzinfo is not None:
        dt = dt.astimezone(TZ)
    return dt.strftime("%Y-%m-%d %H:%M")


def field_value(card, fid):
    """A card's custom field value ("" if empty or not in the search result)."""
    for f in (card or {}).get("customFields") or []:
        if f.get("id") == fid:
            for k in ("fieldValueDate", "fieldValueString", "fieldValue", "value"):
                if f.get(k) not in (None, "", []):
                    return str(f[k])
    return ""


def day_of(iso):
    try:
        dt = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
    except ValueError:
        return ""
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(TZ).strftime("%Y-%m-%d")


# ── the practice system ─────────────────────────────────────────────

def came(a):
    """The patient came to this appointment."""
    if a.get("AptStatus") == "Complete":
        return True
    arrived = str(getattr(config, "TREATMENT_CONFIRMED_VALUE", "Arrived") or "Arrived").lower()
    return str(a.get("confirmed") or "").strip().lower() == arrived


def first_appointments(od, pats):
    """Patient -> day of their first real appointment (Oryx: earliest in its history; Open Dental: First Visit)."""
    out = {}
    if ORYX:
        from pms.oryx import client as oc
        for year in range(int(str(getattr(config, "ORYX_PATIENTS_SINCE", "2015-01-01"))[:4]), datetime.now().year + 1):
            try:
                rows = oc._rows(od._get(f"/api/dso/v2/report/appointments/{year}-01-01/{year}-12-31", {"json": "true"}))
            except Exception as e:
                print(f"    {year}: couldn't read ({str(e)[:100]})"); continue
            for r in rows:
                if not isinstance(r, dict):
                    continue
                r = oc._flatten(r)
                pid = str(oc._pick(r, "patient") or "")
                if pid not in pats or oc._status(oc._pick(r, "status")) in ("Broken", "UnschedList"):
                    continue
                d = oc._part(r.get("date"), "year", "month", "day")
                if d:
                    day = f"{d[0]:04d}-{d[1]:02d}-{d[2]:02d}"
                    if pid not in out or day < out[pid]:
                        out[pid] = day
        return out
    for p in pats:
        try:
            rec = od.get_patient(p)
        except Exception:
            continue
        rec = rec[0] if isinstance(rec, list) and rec else (rec or {})
        v = str(rec.get("DateFirstVisit") or "")[:10]
        if v and not v.startswith("0001"):
            out[p] = v
    return out


def od_created(rec):
    for k in ("SecDateEntry", "DateTimeEntry", "DateEntry", "SecDateTEntry"):
        v = str((rec or {}).get(k) or "")[:10]
        if re.match(r"\d{4}-\d{2}-\d{2}", v) and not v.startswith("0001"):
            return v
    return ""


def history(od, pats_first):
    """Patient -> their appointments from their FIRST appointment up to TO (real ones only)."""
    out = {p: [] for p in pats_first}
    if not pats_first:
        return out
    if ORYX:
        # One year at a time (Oryx times out on ten years in one read), and only the target patients' rows are kept:
        # holding every appointment of every patient for ten years is what ran the server out of memory.
        from pms.oryx import client as oc
        start = min(pats_first.values())
        for year in range(int(start[:4]), int(TO[:4]) + 1):
            a_from, a_to = max(start, f"{year}-01-01"), min(TO, f"{year}-12-31")
            rows = None
            for attempt in range(3):
                try:
                    rows = oc._rows(od._get(f"/api/dso/v2/report/appointments/{a_from}/{a_to}",
                                            {"json": "true", "includePatient": "true"}))
                    break
                except Exception as e:
                    print(f"    {year}: Oryx didn't answer ({str(e)[:80]}), trying again")
                    time.sleep(20 * (attempt + 1))
            if rows is None:
                raise RuntimeError(f"Oryx didn't give the {year} appointments after 3 tries: stopped, nothing written")
            kept = 0
            for r in rows:
                if not isinstance(r, dict):
                    continue
                pid = str(oc._pick(oc._flatten(r), "patient") or "")
                if pid not in out:
                    continue
                a = od._normalise(r, chairs=False)
                if a and a.get("AptStatus") not in SKIP_STATUS and a["AptDateTime"][:10] >= pats_first[pid]:
                    out[pid].append(a)
                    kept += 1
            print(f"    {year}: {len(rows)} appointment(s) read, {kept} kept")
            del rows
        return out
    for p, first in pats_first.items():
        offset = 0
        while True:
            try:
                page = od.get_appointments(date_start=first, date_end=TO, pat_num=p, offset=offset)
            except Exception as e:
                print(f"    couldn't read patient #{p}'s appointments ({str(e)[:80]})"); break
            page = page if isinstance(page, list) else []
            out[p] += [a for a in page if str(a.get("PatNum")) == p and a.get("AptStatus") not in SKIP_STATUS]
            if len(page) < 100:
                break
            offset += len(page)
    return out


def upcoming_patients(od, pats):
    """The patients (of pats) with a real appointment from today on that isn't completed yet: booked / rescheduled."""
    today = datetime.now(TZ).strftime("%Y-%m-%d")
    end = (datetime.now(TZ) + timedelta(days=365)).strftime("%Y-%m-%d")
    try:
        rows = cs._all_appointments(od, today, end)
    except Exception as e:
        raise RuntimeError(f"couldn't read the upcoming appointments ({str(e)[:100]}): stopped, nothing written")
    return {str(a.get("PatNum")) for a in rows
            if str(a.get("PatNum")) in pats and a.get("AptStatus") not in SKIP_STATUS and not came(a)
            and str(a.get("AptDateTime") or "")[:10] >= today}


def oryx_values(od, hist, since, cut=None):
    """Oryx: patient -> total fees of the visits they came to. The procedures report is read page by page and only
    the procedures of these visits are kept (the whole report since years back doesn't fit in memory)."""
    from pms.oryx import client as oc
    want = {}                      # procedure id -> (patient, the visit was checked out, the visit is from FROM on)
    for p, appts in hist.items():
        for a in appts:
            if came(a):
                for pid in a.get("ProcIds") or []:
                    want[str(pid)] = (p, oc.checked_out(a.get("OryxStatus")), a["AptDateTime"][:10] >= FROM,
                                      bool((cut or {}).get(p)) and a["AptDateTime"][:10] >= (cut or {})[p])
    found, page = {}, 1
    while want:
        rows = None
        for attempt in range(3):
            try:
                rows = oc._rows(od._get(f"/api/dso/v2/report/procedures/{since}", {"json": "true", "page": page}))
                break
            except Exception as e:
                print(f"    procedures page {page}: Oryx didn't answer ({str(e)[:80]}), trying again")
                time.sleep(20 * (attempt + 1))
        if rows is None:
            raise RuntimeError("Oryx didn't give the procedures after 3 tries: stopped, nothing written")
        for r in rows:
            if isinstance(r, dict) and str(r.get("id")) in want:
                found[str(r["id"])] = (r.get("status"), r.get("total"))
        print(f"    procedures page {page}: {len(rows)} read, {len(found)} of {len(want)} needed found so far")
        n = len(rows)
        del rows
        if n < 100000 or page >= 30:
            break
        page += 1
    out = {p: 0.0 for p in hist}
    recent = {p: 0.0 for p in hist}
    lead = {p: 0.0 for p in hist}
    for pid, (p, done, is_recent, after_lead) in want.items():
        st, total = found.get(pid, (None, None))
        if st is not None and oc._proc_counts(st, done):
            try:
                out[p] += float(total or 0)
                if is_recent:
                    recent[p] += float(total or 0)
                if after_lead:
                    lead[p] += float(total or 0)
            except (TypeError, ValueError):
                pass
    missing = sum(1 for pid in want if pid not in found)
    if missing:
        print(f"    note: {missing} procedure(s) of these visits weren't in Oryx's procedures report (not counted)")
    return {p: (round(v, 2), round(recent[p], 2), round(lead[p], 2)) for p, v in out.items()}


def value_total(od, appts, cut=""):
    """(total fees of every appointment they came to, the part from FROM on, the part from `cut` (the lead) on)."""
    total = recent = lead = 0.0
    for a in appts:
        if came(a):
            for pr in od.get_procedures_for_appointment(a["AptNum"]) or []:
                try:
                    fee = float(pr.get("ProcFee") or 0)
                except (TypeError, ValueError):
                    continue
                total += fee
                if str(a.get("AptDateTime") or "")[:10] >= FROM:
                    recent += fee
                if cut and str(a.get("AptDateTime") or "")[:10] >= cut:
                    lead += fee
    return round(total, 2), round(recent, 2), round(lead, 2)


# ── main ────────────────────────────────────────────────────────────

def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {LABEL}   appointments {FROM} to {TO}   '
          + ("WRITING" if APPLY else "DRY RUN"))
    S_BOOKED = config.GHL_STAGE_ID_NEW_APPOINTMENT
    S_TREAT = getattr(config, "GHL_STAGE_ID_TREATMENT_STARTED", "") or ""
    S_EXIST = getattr(config, "GHL_STAGE_ID_EXISTING_PATIENT", "") or ""
    if not (S_BOOKED and S_EXIST):
        print("This clinic's Appointment Booked / Existing Patient stages aren't set. Stopped."); return 1
    order = list(g.get_pipeline_stage_ids(config.GHL_PIPELINE_ID) or [])

    def between_booked_and_treat(stage):
        """A column AFTER Appointment Booked and BEFORE Treatment Started (e.g. "Virtual Consult Booked")."""
        if stage not in order or S_BOOKED not in order or S_TREAT not in order:
            return False
        return order.index(S_BOOKED) < order.index(stage) < order.index(S_TREAT)
    f_card_date = field("opportunity", "creation date")
    f_box = field("opportunity", "existing patient")      # the "Existing Patient" checkbox
    BOX = [{"id": f_box, "field_value": [getattr(config, "GHL_EXISTING_PATIENT_LABEL", "Existing Patient")]}] \
        if f_box else []
    f_pat_created = fields_named("contact", "patient created")
    print(f"Pipeline {config.GHL_PIPELINE_ID} ({len(order)} stages)   card date field {f_card_date or '-'}   "
          f"Patient Created fields {', '.join(f'{i} ({t.lower()})' for i, t in f_pat_created) or '-'}")

    od = pms.make_client()
    if ORYX:
        # big history reads (years of appointments, every procedure since the first visit) take Oryx longer than
        # the 30 seconds the live sync allows: this one-time script waits up to 5 minutes per read
        od._send = lambda method, path, **kw: requests.request(method, od.base + path, timeout=300, **kw)
    appts = [a for a in cs._all_appointments(od, FROM, TO) if a.get("AptStatus") not in SKIP_STATUS and a.get("PatNum")]
    by_pat = {}
    for a in appts:
        by_pat.setdefault(str(a["PatNum"]), []).append(a)
    print(f"{len(appts)} real appointment(s) for {len(by_pat)} patient(s).\n")

    try:
        cm = json.load(open(f"/var/data/{CID}/contact_map.json"))
    except (OSError, ValueError):
        cm = {}
    linked = {str(v["pat_num"]): cid for cid, v in cm.items() if isinstance(v, dict) and v.get("pat_num")}
    # The contacts import (tools/import_oryx_contacts.py) noted which contact it made / named for each patient. A family
    # member was created WITHOUT the shared phone / email, so a phone / email search can't find them: without this
    # list, a new duplicate contact would be made for them.
    try:
        imported = {str(k): v for k, v in json.load(open(f"/var/data/{CID}/oryx_contacts_done.json")).items() if v}
    except (OSError, ValueError):
        imported = {}
    print(f"{len(linked)} patient(s) linked by the sync, {len(imported)} by the contacts import.")
    owner_of = {cid: str(v["pat_num"]) for cid, v in cm.items() if isinstance(v, dict) and v.get("pat_num")}
    imported_owner = {str(c): p for p, c in imported.items()}

    # A phone / email that 10+ patients share is the clinic's or a staff member's (typed in when the patient gave
    # none): never used to match or create a contact.
    shared = set()
    if hasattr(od, "_refresh_directory"):
        od._refresh_directory(force=True)
        n = Counter()
        for r in od._directory.values():
            for v in (phone_of(r.get("WirelessPhone") or r.get("HmPhone")), email_of(r.get("Email"))):
                if v:
                    n[v] += 1
        shared = {v for v, c in n.items() if c >= 10}
        if shared:
            print(f"{len(shared)} phone(s)/email(s) shared by 10+ patients: not used (the clinic's, not the patient's).")
    plan, tally, tally_found = [], Counter(), Counter()
    for i, (pat, pa) in enumerate(sorted(by_pat.items()), 1):
        if i % 250 == 0:
            print(f"    ... {i}/{len(by_pat)} patients looked at")
        rec = od.get_patient(pat) or {}
        rec = rec[0] if isinstance(rec, list) and rec else rec
        first, last = str(rec.get("FName") or "").strip(), str(rec.get("LName") or "").strip()
        if g.is_dup_record(first, last):
            tally["record marked as a duplicate in the practice system (\"_dup\"): skipped"] += 1
            continue
        phone = phone_of(rec.get("WirelessPhone") or rec.get("HmPhone"))
        email = email_of(rec.get("Email"))
        phone = None if phone in shared else phone     # the clinic's own phone / email, typed in for many patients
        email = None if email in shared else email
        cid, contact = linked.get(pat), None
        if cid:
            try:
                contact = retry(g.get_contact, cid) or None
            except Exception:
                contact = None
            if not contact:
                cid = None
        if not cid and imported.get(pat):
            try:
                contact = retry(g.get_contact, imported[pat]) or None
            except Exception:
                contact = None
            cid = (contact or {}).get("id")
            if cid:
                tally_found["found through the contacts import's list (family member without the shared detail, "
                            "or a contact a search can't find)"] += 1
        if not cid and first and last and (phone or email):
            found = retry(g._same_person_contact, first, last, phone, email)
            contact = (found or {}).get("contact")
            cid = (contact or {}).get("id")
        if not cid and first and last and (phone or email):
            # a LEAD holding their phone / email under another name ("Mike" on a form): the same person, a marketing
            # win (Patrice, Nov 19) - never a contact that is another patient's (a family member)
            lead = retry(g.lead_holding, phone, email, first, last,
                         taken=lambda c: owner_of.get(c, pat) != pat or imported_owner.get(c, pat) != pat)
            if lead:
                contact, cid = lead, lead["id"]
                tally_found["a lead under another name (a nickname on a form): the same person by phone / email"] += 1
        if not cid and not (first and last):
            tally["patient has no first/last name: skipped"] += 1
            continue
        if not cid and not (phone or email):
            tally["patient has no phone and no email: not imported"] += 1
            continue
        made_at = od.patient_created_at(pat) if hasattr(od, "patient_created_at") else ""
        step = {"pat": pat, "first": first, "last": last, "phone": phone, "email": email, "cid": cid,
                "contact": contact or {}, "appts": pa, "came": any(came(a) for a in pa),
                "created": clinic_time(made_at or od_created(rec))}
        if not cid:
            step["do"] = "new contact + card"
            plan.append(step); continue
        try:
            cards = cards_of(cid)
        except RuntimeError:
            tally["couldn't read the contact's cards: skipped (run again later)"] += 1
            continue
        mine = [o for o in cards if o.get("pipelineId") == config.GHL_PIPELINE_ID]
        if mine:
            step["card"] = mine[0]
            step["do"] = "has a card"
        elif cards:
            step["do"] = "card only in another pipeline: left"
        else:
            step["do"] = "new card"
        plan.append(step)

    by_cid = {}
    for st in plan:
        if st.get("cid") and st["do"] in ("has a card", "new card"):
            by_cid.setdefault(st["cid"], []).append(st)
    shared_cid = 0
    for cid_, sts in by_cid.items():
        if len(sts) < 2:
            continue
        name = " ".join(f"{sts[0]['contact'].get('firstName') or ''} {sts[0]['contact'].get('lastName') or ''}"
                        .lower().split())
        keep = next((st for st in sts if " ".join(f"{st['first']} {st['last']}".lower().split()) == name),
                    next((st for st in sts if linked.get(st["pat"]) == cid_), sts[0]))
        for st in sts:
            if st is not keep:
                st["do"] = "contact is another patient's (a family sharing one contact): skipped, check by hand"
                shared_cid += 1
    if shared_cid:
        print(f"  {shared_cid} patient(s) matched a contact that belongs to another patient: skipped, listed below")

    # The value of every patient that matters for the decision: the fees of every visit they came to, from their
    # first appointment up to TO. Cards already in Treatment Started keep theirs, so they aren't counted.
    def made_by_import(s):
        """A card OUR earlier import (tools/import_cards.py) made: on a contact tagged "<system> import", named after the
        patient (the sync names its cards "Appointment - ..."), and with OUR source - the patient source or
        "<system> Sync". The contacts import also tagged call leads it named "<system> import": THEIR cards carry GHL's
        attribution ("Phone Call", "Invisalign Lead Campaign", ...) and are leads' cards (marketing wins), not ours."""
        tags = {str(t).strip().lower() for t in (s.get("contact") or {}).get("tags") or []}
        card = s.get("card") or {}
        src = str(card.get("source") or "").strip().lower()
        mine = str(od.patient_source_of(s["pat"]) or "").strip().lower() if hasattr(od, "patient_source_of") else ""
        ours = src in g.OUR_SOURCES or src == mine or src in (f"{LABEL.lower()} sync", f"{LABEL.lower()} import")
        return f"{LABEL.lower()} import" in tags and ours and \
            not str(card.get("name") or "").lower().startswith("appointment -")

    def is_win(s):     # the sync's "new" patient (a GHL lead who became a patient): its card holds the sync's value
        return (cm.get(s.get("cid") or "") or {}).get("status") == "new" and not s.get("patient_before_lead")
    def lead_card(s):
        """A MARKETING WIN's card: the card was made in GHL by a lead (a form, a call, an ad), not by the sync or an
        import, whether or not the person was already the clinic's patient. Told apart by its Source: the sync and
        the imports write the patient source or "Oryx Sync" / "Oryx import"; a lead's card has GHL's attribution
        ("Website Form", "Phone Call", ...). The sync's own "new" patients are wins too."""
        if s["do"] != "has a card":
            return False
        if is_win(s):
            return True
        if made_by_import(s):
            return False
        src = str(s["card"].get("source") or "").strip().lower()
        mine = str(od.patient_source_of(s["pat"]) or "").strip().lower() if hasattr(od, "patient_source_of") else ""
        return bool(src) and src not in g.OUR_SOURCES and src != mine and \
            src not in (f"{LABEL.lower()} sync", f"{LABEL.lower()} import")

    lead_since = {}
    for s in plan:
        if lead_card(s):
            s["win"] = True
            lead_since[s["pat"]] = (str((cm.get(s.get("cid") or "") or {}).get("since") or "")[:10] if is_win(s)
                                    else "") or day_of(s["card"].get("createdAt") or "") or FROM
    need = [s for s in plan if s["do"] in ("new contact + card", "new card", "has a card")]
    pats = {s["pat"] for s in need}
    print(f"\nFinding the first appointment of {len(pats)} patient(s) ...")
    firsts = first_appointments(od, pats) if pats else {}
    if firsts:
        yrs = Counter(d[:4] for d in firsts.values())
        print("  first appointment, by year: " + ", ".join(f"{y}: {n}" for y, n in sorted(yrs.items())))
    # Patrice's test for a marketing win: WAS THEY A LEAD BEFORE THEY WENT TO THE CLINIC? A lead card made AFTER the
    # patient's first appointment (an existing patient calling the clinic, a form they filled in later) is not a
    # marketing win: that patient is a direct patient (Existing Patient). The same day counts as a lead first.
    def as_day(v):
        """A custom date field's value as YYYY-MM-DD (GHL gives a date, an ISO time or milliseconds)."""
        v = str(v or "").strip()
        if v.isdigit() and len(v) >= 12:
            return datetime.fromtimestamp(int(v) / 1000, timezone.utc).strftime("%Y-%m-%d")
        return day_of(v) if "T" in v else (v[:10] if re.match(r"\d{4}-\d{2}-\d{2}", v) else "")

    was_patient_first, by_custom = 0, 0
    for s in plan:
        if s.get("win"):
            # The lead's day: the EARLIEST of the day its card was made, the card's "Opportunity Creation Date
            # (Custom)" (the real date of a lead whose card was imported into GHL later, in bulk) and the sync's
            # lead day.
            made = day_of(s["card"].get("createdAt") or "")
            fv = firsts.get(s["pat"])
            custom = as_day(field_value(s["card"], f_card_date)) if f_card_date else ""
            if custom and fv and custom >= fv:
                custom = ""     # fill_creation_date.py wrote the FIRST APPOINTMENT there: not a lead date
            days = [d for d in (made, custom, lead_since.get(s["pat"]) or "") if d]
            ld = min(days) if days else ""
            if fv and ld and fv < ld:
                s["win"] = False
                s["patient_before_lead"] = True
                lead_since.pop(s["pat"], None)
                was_patient_first += 1
            elif fv and made and fv < made:
                by_custom += 1          # the card was made after the first visit, but its custom date is earlier
    print(f"  {was_patient_first} lead card(s) came AFTER the patient's first appointment (already a patient): "
          f"treated as direct patients, not marketing wins")
    # Lead cards made on a day when 20+ lead cards were made (a batch put into GHL at once): the card's date may not be
    # the lead's date, so whether they were a lead first isn't known. Until the marketing team confirms, those that
    # look like "already a patient" are LEFT EXACTLY AS THEY ARE (column, value, fields).
    made_days = Counter(day_of(s["card"].get("createdAt") or "") for s in plan if s.get("win") or s.get("patient_before_lead"))
    batch_days = {d for d, n in made_days.items() if d and n >= 20}
    held = 0
    for s in plan:
        if s.get("patient_before_lead") and day_of(s["card"].get("createdAt") or "") in batch_days:
            s["hold"] = True
            held += 1
    if batch_days:
        print(f"  batch days (20+ lead cards made the same day): {', '.join(sorted(batch_days))}; {held} of the cards "
              f"above were made on one of them: LEFT AS THEY ARE until the marketing team confirms")
    if by_custom:
        print(f"  {by_custom} lead card(s) were made in GHL after the first appointment, but their custom creation "
              f"date is before it: marketing wins")
    since = "" if VALUE_SINCE == "first" else VALUE_SINCE
    start = {p: min(FROM, max(firsts.get(p) or FROM, since)) for p in pats}
    print("Reading their visits from their first appointment" + (f" (or {since} if later)" if since else "")
          + f" up to {TO}: the TOTAL goes on the card, what they spent from {FROM} picks the column ...")
    hist = history(od, start) if pats else {}
    if ORYX:
        values = oryx_values(od, hist, min(start.values()), lead_since) if pats else {}
    else:
        values = {p: value_total(od, hist.get(p, []), lead_since.get(p, "")) for p in pats}

    # ── THE RULES (Patrice, Nov 11) ────────────────────────────────────────────────────────────────────────────────
    # Three kinds of patient:
    #   A "came through us"   the sync's own marketing win (contact_map status "new"): a GHL lead the sync booked.
    #                         Value = the visits SINCE THE LEAD.
    #   B "lead, then direct" a lead's card is in GHL (GHL's attribution: a form, a call, an ad), but the patient went
    #                         to the clinic directly. Value = everything SINCE THEIR FIRST APPOINTMENT.
    #   D "direct"            the clinic's own patient, never a lead: Existing Patient, $0, box ticked.
    # For A and B, by their appointments:
    #   completed an appointment          -> Treatment Started with the value (a value already on the card that is
    #                                        HIGHER is kept: a value is never lowered)
    #   no completed one, an UPCOMING one -> Appointment Booked (a card already in Appointment Booked, a booked column
    #                                        after it - Virtual Consult Booked - or Treatment Started is left)
    #   neither                           -> left where it is
    # For D: always Existing Patient, upcoming appointment or not (a new card is made there; a card in Treatment
    # Started is left). The import never lowers or clears a value, never deletes, never makes a second card.
    upcoming = upcoming_patients(od, pats)
    print(f"  {len(upcoming)} of these patients have an UPCOMING appointment (from today on).")
    for st in plan:
        if st["do"] not in ("new contact + card", "new card", "has a card"):
            continue
        v_all, v, v_lead = values.get(st["pat"], (0.0, 0.0, 0.0))
        st["spent"] = v
        card = st.get("card") or {}
        cur = card.get("pipelineStageId")
        up = st["pat"] in upcoming
        fv = firsts.get(st["pat"])
        booked_col = cur == S_BOOKED or between_booked_and_treat(cur)
        if st.get("win"):
            kind = "A" if is_win(st) else "B"
            st["kind"] = kind
            since_lead = lead_since.get(st["pat"]) or FROM
            done_appts = [a for a in st.get("appts") or [] if came(a)
                          and (kind == "B" or str(a.get("AptDateTime") or "")[:10] >= since_lead)]
            val = v_lead if kind == "A" else v_all
            cur_val = round(float(card.get("monetaryValue") or 0), 2)
            st["untick"] = bool(BOX) and bool(field_value(card, f_box))
            st["card_date"] = None                       # a lead's card keeps its own date
            label = "came through us (value since the lead)" if kind == "A" else \
                "lead, then went to the clinic directly (value since the first appointment)"
            if done_appts:
                st["value"] = max(round(val, 2), cur_val)
                st["write_value"] = st["value"] != cur_val
                st["kept_higher"] = cur_val > round(val, 2)
                if cur != S_TREAT:
                    st["target"] = S_TREAT
                    st["do"] = f"{label}: completed -> Treatment Started"
                else:
                    st["do"] = f"{label}: completed, already in Treatment Started" + \
                        (": value written" if st["write_value"] else ": value already right")
            elif up and not (booked_col or cur == S_TREAT):
                st["target"], st["value"] = S_BOOKED, cur_val
                st["do"] = f"{label}: upcoming appointment -> Appointment Booked"
            else:
                st["value"] = cur_val
                st["do"] = f"{label}: " + ("upcoming appointment, already in a booked column / Treatment Started"
                                           if up else "no completed or upcoming appointment") + ": left"
            continue
        st["kind"] = "D"
        st["value"] = 0.0
        why = " (lead card made after their first appointment)" if st.get("patient_before_lead") else ""
        if st.get("hold") or (st["do"] == "has a card" and cur == S_TREAT):
            # a batch-day lead card (not known whether a lead first), or a direct patient's card in Treatment
            # Started: left exactly as it is (Patrice, Nov 12)
            st["value"] = round(float(card.get("monetaryValue") or 0), 2)
            st["do"] = ("lead card from a batch day, maybe a lead first: left as it is" if st.get("hold") else
                        "direct patient: card left in Treatment Started" + why)
            continue
        if st["do"] in ("new contact + card", "new card"):
            st["stage"] = S_EXIST                        # a direct patient: Existing Patient, upcoming or not
            st["created_from_first"] = bool(fv and st.get("created") and fv < st["created"][:10])
            continue
        cur_val = round(float(card.get("monetaryValue") or 0), 2)
        st["value"] = cur_val
        if cur in (S_TREAT, S_EXIST):
            st["do"] = "direct patient: card left in " + ("Treatment Started" if cur == S_TREAT else "Existing Patient") \
                + why
        else:
            st["target"] = S_EXIST
            st["do"] = "direct patient: -> Existing Patient" + (" (has an upcoming appointment)" if up else "") + why
        # the first appointment as the card's custom creation date when the card was made after it (the field is only
        # filled when empty on a card that isn't moved); the box ticked on the clinic's own patient's card
        made = day_of(card.get("createdAt") or "")
        st["card_date"] = fv if (f_card_date and fv and made and fv < made) else None
        if st["card_date"] and not st.get("target") and field_value(card, f_card_date):
            st["card_date"] = None
        st["tick"] = bool(BOX) and cur != S_TREAT and not field_value(card, f_box)

    # ── NEW CARDS ONLY (Patrice, Nov 12) ─────────────────────────────────────────────────────────────────────────
    #   * a card already in GHL: left exactly as it is
    #   * a patient with no card gets ONE card (all their 2026 appointments on it):
    #       came through us (a GHL lead first: the sync's "new" patient, or a GHL contact that existed before their
    #       first appointment and wasn't made by the sync)  -> completed an appointment: Treatment Started, value =
    #                                                          everything since the first appointment
    #                                                        -> otherwise: Appointment Booked
    #       came to the clinic directly                      -> Existing Patient, $0, box ticked
    sync_tags = {"oryx patient", "open dental patient", "sync existing patient"}
    if not TOUCH_EXISTING:
        for st in plan:
            if st["do"] == "has a card" or st.get("card"):
                for k in ("target", "write_value", "card_date", "tick", "untick", "kept_higher", "kind", "win"):
                    st.pop(k, None)
                st["do"] = "card already in GHL: left exactly as it is"
                continue
            if st["do"] not in ("new contact + card", "new card"):
                continue
            c = st.get("contact") or {}
            tags = {str(t).strip().lower() for t in c.get("tags") or []}
            fv = firsts.get(st["pat"]) or ""
            added = day_of(c.get("dateAdded") or "")
            through_us = st["do"] == "new card" and (
                (cm.get(st.get("cid") or "") or {}).get("status") == "new"
                or (not (tags & sync_tags) and added and fv and added <= fv))
            st["through_us"] = through_us
            st.pop("kind", None)
            st["value"] = 0.0
            if through_us and st["came"]:
                st["stage"] = S_TREAT
                st["value"] = round(values.get(st["pat"], (0.0, 0.0, 0.0))[0], 2)
            elif through_us:
                st["stage"] = S_BOOKED
            else:
                st["stage"] = S_EXIST
            st["do"] = ("came through us" if through_us else "came to the clinic directly") + ": new card in " + \
                {S_TREAT: "Treatment Started", S_BOOKED: "Appointment Booked", S_EXIST: "Existing Patient"}[st["stage"]]
            if not st.get("cid"):
                st["do"] = "new contact + card"

    def is_new(st):
        return st["do"] == "new contact + card" or "new card in" in st["do"] or st["do"] == "new card"

    # A patient may have TWO GHL contacts (e.g. Taylor Trudeau: the import's contact with the phone, and an older one
    # holding his card). Before making a new card: if ANOTHER contact with the same name already has a card in the
    # pipeline, no card is made - listed to check / merge by hand.
    if not TOUCH_EXISTING and any(is_new(st) for st in plan):
        print("Checking for a card on ANOTHER contact with the same name (reading every card and contact) ...")
        holders = all_pipeline_cards()
        by_name = all_contacts_by_name()
        twin = []
        for st in plan:
            if not is_new(st):
                continue
            nm = " ".join(f"{st['first']} {st['last']}".lower().split())
            others = [c for c in by_name.get(nm, []) if c != st.get("cid") and holders.get(c)]
            if others and st.get("cid") in NOT_SAME:
                tally_found["checked by hand: a different person from the same-name contact with a card -> own "
                            "card (--not-same)"] += 1
                continue
            if others:
                st["twin"] = others[0]
                st["do"] = "another contact with the same name already has a card: no card made, check by hand"
                twin.append((st.get("cid") or "(new)", others[0]))
        if twin:
            print(f"  {len(twin)} patient(s): another contact with the same name has a card (contact -> contact "
                  f"with the card), first 30:")
            for a, b in twin[:30]:
                print(f"    {a}  ->  {b}")

    def changes(st):
        """What will be written on an existing card (empty: nothing)."""
        if is_new(st) or not st.get("card"):
            return {}
        out = {}
        if st.get("target"):
            out["column"] = st["target"]
        if st.get("write_value"):
            out["value"] = st["value"]
        if st.get("card_date"):
            out["card date"] = st["card_date"]
        if st.get("tick"):
            out["box ticked"] = True
        if st.get("untick"):
            out["box cleared"] = True
        return out

    for st in plan:
        tally[st["do"]] += 1
    names = {S_BOOKED: "Appointment Booked", S_TREAT: "Treatment Started", S_EXIST: "Existing Patient"}
    print()
    for k, n in sorted(tally.items(), key=lambda kv: (-kv[1], kv[0])):
        print(f"  {n:5}  {k}")
    for k, n in tally_found.items():
        print(f"  ({n} of them: {k})")
    acted = [st for st in plan if st.get("kind")]
    for kind, title in (("A", "CAME THROUGH US (sync's marketing wins)"),
                        ("B", "LEAD, THEN DIRECT TO THE CLINIC"), ("D", "DIRECT PATIENTS")):
        ks = [st for st in acted if st["kind"] == kind]
        if not ks:
            continue
        ts = [st for st in ks if (st.get("target") or st.get("stage") or (st.get("card") or {}).get("pipelineStageId"))
              == S_TREAT]
        print(f"  {title}: {len(ks)}; ending in Treatment Started {len(ts)}, total value "
              f"{sum(st.get('value') or 0 for st in ts):,.2f}")
    for kind, title in (("A", "came through us"), ("B", "lead, then direct")):
        ks = [st for st in acted if st["kind"] == kind]
        if not ks:
            continue
        by_src, val_src = Counter(), Counter()
        before = 0
        for st in ks:
            src = str((st.get("card") or {}).get("source") or "-").strip()[:40]
            by_src[src] += 1
            if (st.get("target") or (st.get("card") or {}).get("pipelineStageId")) == S_TREAT:
                val_src[src] += st.get("value") or 0
            made = day_of((st.get("card") or {}).get("createdAt") or "")
            if firsts.get(st["pat"]) and made and firsts[st["pat"]] < made:
                before += 1
        print(f"  {title}, by the card's source (cards, Treatment Started value):")
        for src, n in by_src.most_common(15):
            print(f"      {n:4}  {val_src[src]:>13,.2f}  {src}")
        print(f"    {before} of the {len(ks)} were ALREADY the clinic's patients before their lead card was made "
              f"(first appointment earlier)")
    zero = [st for st in acted if st["kind"] in ("A", "B") and st.get("target") == S_TREAT and not st.get("value")]
    if zero:
        print(f"  {len(zero)} lead card(s) go to Treatment Started with $0 (they came, nothing was charged - e.g. a "
              f"free consult), first 10: {', '.join(st['cid'] for st in zero[:10])}")
    moves = Counter(names.get(st["target"], "?") for st in plan if st.get("target"))
    if moves:
        print("  cards moving to: " + ", ".join(f"{k} {n}" for k, n in moves.items()))
    kept_hi = sum(1 for st in plan if st.get("kept_higher"))
    if kept_hi:
        print(f"  {kept_hi} card(s) already hold a HIGHER value than the visits add up to: kept (never lowered)")
    reopen = Counter(str(st["card"].get("status")).lower() for st in plan if st.get("target")
                     and str((st.get("card") or {}).get("status") or "open").lower() in ("abandoned", "lost"))
    if reopen:
        print("  of the cards moving, opened again (they are " + ", ".join(f"{n} {k}" for k, n in reopen.items())
              + "; the patient has 2026 visits)")
    ep_val = [st for st in plan if st.get("target") == S_EXIST and float(st["card"].get("monetaryValue") or 0) > 0]
    if ep_val:
        print(f"  {len(ep_val)} card(s) moving to Existing Patient have a value: the value is left on them")
    news = Counter(names.get(st.get("stage"), "?") for st in plan if is_new(st))
    if news:
        print("  NEW cards: " + ", ".join(f"{k} {n}" for k, n in news.items()))
        tsn = [st for st in plan if is_new(st) and st.get("stage") == S_TREAT]
        if tsn:
            print(f"    new Treatment Started cards (came through us, completed): {len(tsn)}, value since the first "
                  f"appointment: total {sum(st['value'] for st in tsn):,.2f}")
        thr = [st["cid"] for st in plan if is_new(st) and st.get("through_us")]
        if thr:
            print(f"    came through us (first 20 contacts, to check): {', '.join(thr[:20])}")
    cd = sum(1 for st in plan if changes(st).get("card date"))
    if cd:
        print(f"  {cd} existing card(s) get the custom creation date (first appointment); leads' cards don't")
    tk = sum(1 for st in plan if st.get("tick")) + sum(1 for st in plan if is_new(st) and st.get("stage") == S_EXIST)
    print(f"  'Existing Patient' box: " + (f"ticked on {tk} direct patients' card(s); cleared on "
                                          f"{sum(1 for st in plan if st.get('untick'))} lead card(s)" if BOX
                                          else "NO such field on cards"))
    nc = [st for st in plan if st["do"] == "new contact + card"]
    if nc:
        print(f"  of the {len(nc)} new contacts, {sum(1 for st in nc if st.get('created_from_first'))} get their first "
              f"appointment as Patient Created (Oryx's date is later: the day the records were moved into Oryx)")
    fam = [st["cid"] for st in plan if st["do"].startswith("contact is another patient's")]
    if fam:
        print(f"  contacts matched by 2+ patients (first 20): {', '.join(fam[:20])}")
    other = [st["cid"] for st in plan if st["do"] == "card only in another pipeline: left"]
    if other:
        print(f"  contacts whose card is in another pipeline (first 10): {', '.join(other[:10])}")

    def describe(st):
        ch = changes(st)
        if is_new(st):
            return f"NEW card in {names.get(st.get('stage'))}, value {st.get('value') or 0:,.2f}"
        if not ch:
            return "nothing changes"
        return ", ".join(f"{k} -> {names.get(v, v) if k == 'column' else v}" if v is not True else k
                         for k, v in ch.items())

    if LIST_TS:
        ts_d = [st for st in plan if st.get("kind") == "D" and (st.get("card") or {}).get("pipelineStageId") == S_TREAT]
        ts_d.sort(key=lambda st: -float(st["card"].get("monetaryValue") or 0))
        print(f"\n  DIRECT PATIENTS' CARDS IN TREATMENT STARTED: {len(ts_d)} (biggest value first)")
        print("    contact               first appt  card made   value        lead card?  source"
              + ("   name" if SHOW else ""))
        for st in ts_d:
            card = st["card"]
            src = " ".join(str(card.get("source") or "-").split())[:30]
            print(f"    {st['cid']:<22}{firsts.get(st['pat'], '-'):<12}{day_of(card.get('createdAt') or '') or '-':<12}"
                  f"{float(card.get('monetaryValue') or 0):>10,.2f}   {'yes' if st.get('patient_before_lead') else 'no ':<11} "
                  f"{src}" + (f"   {st['first']} {st['last']}" if SHOW else ""))
    for c in CHECK:
        sts = [st for st in plan if st.get("cid") == c]
        if not sts:
            print(f"  --check {c}: not acted on (no 2026 appointment, or not matched to a patient)")
        for st in sts:
            print(f"  --check {c}: [{st.get('kind', '-')}] {st['do']} | {describe(st)} | card source "
                  f"{(st.get('card') or {}).get('source') or '-'}")
    todo = [st for st in plan if is_new(st) or changes(st)]
    if LIMIT:
        todo = todo[:LIMIT]
        for st in todo:
            print(f"  --limit: contact {st.get('cid') or '(new)'}: [{st.get('kind')}] {st['do']} | {describe(st)}")
    if not APPLY:
        print(f"\nWould act on {len(todo)} patient(s). Nothing was changed. Add --apply to do it.")
        return 0

    done = Counter()
    for i, s in enumerate(todo, 1):
        src = od.patient_source_of(s["pat"]) if hasattr(od, "patient_source_of") else ""
        name = f"{s['first']} {s['last']}".strip() or "Patient"
        try:
            if s["do"] == "new contact + card":
                extra = {}
                if src and src.strip().lower() not in WORKFLOW_SOURCES:
                    extra["source"] = src
                fv = firsts.get(s["pat"])
                if fv and (not s["created"] or fv < s["created"][:10]):
                    s["created"] = fv          # Oryx's date is the day the records were moved in: first visit instead
                if f_pat_created and s["created"]:
                    extra["customFields"] = [{"id": fid, "field_value": s["created"][:10] if "DATE" in t else s["created"]}
                                             for fid, t in f_pat_created]
                res = g.upsert_contact(s["first"], s["last"], s["phone"], s["email"],
                                       tags=[f"{LABEL.lower()} import"], extra=extra or None)
                s["cid"] = (res.get("contact") or {}).get("id") or res.get("id")
                done["contacts created"] += 1
            if is_new(s):
                if cards_of(s["cid"]):
                    done["skipped: has a card now"] += 1; continue
                fields = ([{"id": f_card_date, "field_value": firsts[s["pat"]]}]
                          if f_card_date and firsts.get(s["pat"]) else []) \
                    + (BOX if s["stage"] == S_EXIST else []) or None
                g.create_opportunity(contact_id=s["cid"], name=name,
                                     monetary_value=s.get("value") or 0 if s["stage"] == S_TREAT else 0,
                                     source=src or f"{LABEL} Sync", custom_fields=fields, stage_id=s["stage"])
                tag = getattr(config, "GHL_TAG_NEW_PATIENT", "od new patient") if s.get("through_us") else \
                    getattr(config, "GHL_TAG_EXISTING_PATIENT", "sync existing patient")
                try:
                    retry(g.add_contact_tags, s["cid"], [tag])
                except Exception:
                    pass
                done[f"cards created ({names.get(s['stage'])})"] += 1
                continue
            ch = changes(s)
            card = s["card"]
            kw = {}
            if "column" in ch:
                kw["stage_id"] = ch["column"]
            if "value" in ch:
                kw["monetary_value"] = ch["value"]
            cf = ([{"id": f_card_date, "field_value": ch["card date"]}] if "card date" in ch else []) \
                + (BOX if ch.get("box ticked") else []) + ([{"id": f_box, "field_value": []}] if ch.get("box cleared")
                                                           else [])
            if cf:
                kw["custom_fields"] = cf
            retry(g.update_opportunity, card["id"], **kw)
            if "column" in ch:
                done[f"cards moved to {names.get(ch['column'])}"] += 1
                if str(card.get("status") or "open").lower() in ("abandoned", "lost"):
                    retry(g.update_opportunity_status, card["id"], "open")
                    done["abandoned / lost cards opened again (the patient has 2026 visits)"] += 1
            else:
                done["cards left in their column: " + ", ".join(k for k in ch) + " written"] += 1
        except Exception as e:
            done["failed"] += 1
            print(f"  FAILED patient #{i} ({s['do']}): {str(e)[:200]}")
        if i % 50 == 0:
            print(f"  ... {i}/{len(todo)}")
    # The patient source on every matched contact whose Source is empty or one of ours (rule: patient source on the
    # contact). A lead's own attribution is never replaced.
    for s in todo:          # only the patients who got a NEW card (an existing card's contact isn't touched)
        if s["do"] in ("new contact + card",) or not s.get("cid"):
            continue
        src = od.patient_source_of(s["pat"]) if hasattr(od, "patient_source_of") else ""
        if not src or src.strip().lower() in WORKFLOW_SOURCES:
            continue
        try:
            if g.set_contact_source(s["cid"], src, current=(s.get("contact") or {}).get("source")):
                done["contact Source set to the patient source"] += 1
        except Exception as e:
            done["contact Source not set (error)"] += 1
    print()
    for k, n in done.most_common():
        print(f"  {n:5}  {k}")
    if LIMIT:
        print("Check those in GHL, then run again without --limit (nothing already done is done twice).")
    return 0 if not done.get("failed") else 1


if __name__ == "__main__":
    sys.exit(main())