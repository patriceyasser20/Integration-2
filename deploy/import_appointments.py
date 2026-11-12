"""ONE-TIME: bring the clinic's appointments from FROM to TO into GHL. Works for Oryx and Open Dental clinics.
Run on the Render Shell.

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
     WHICH column is decided by what they spent from FROM to TO (2026); the VALUE written on a Treatment Started
     card is their TOTAL since their first appointment (up to TO; --value-since changes the start).
  3. the contact's card (opportunity), never a second one:
     * in Treatment Started            -> left as it is; an EXISTING patient's card gets the total value (the
                                          sync's own "new" patients, its marketing wins, keep the sync's value)
     * in Existing Patient             -> left there (its value too), box ticked if empty; EXCEPT a card our earlier
                                          import made (named after the patient, contact tagged "oryx import") whose
                                          patient spent in 2026 -> Treatment Started with the total value
     * any other column, spent in 2026 -> moved to Treatment Started with the total value
     * nothing spent in 2026            -> Existing Patient, $0 (a marketing win's card is left to the sync)
     * a card only in ANOTHER pipeline -> left alone and listed (a follow-up pipeline: check it by hand).
     * no card -> CREATED: spent in 2026 -> Treatment Started with the total value; else Existing Patient, $0. Named
       with the patient's name, the patient source as its source, and the "custom creation date" field (if the
       clinic has it) = the patient's first appointment. An EXISTING card the import moves gets that field too,
       unless it is a lead's card (made in GHL before the first appointment: its own date is right).
       The contact gets the tag "sync existing patient".
Nothing is ever deleted, and no card moves backwards. Only ids and counts are printed, no names.
"""
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
APPLY = "--apply" in sys.argv


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv and sys.argv.index(name) + 1 < len(sys.argv) else default


LIMIT = int(arg("--limit", "0") or 0)
CHECK = [c for c in (arg("--check", "") or "").split(",") if c]     # contact ids: print what happens to each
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
    # The contacts import (import_oryx_contacts.py) noted which contact it made / named for each patient. A family
    # member was created WITHOUT the shared phone / email, so a phone / email search can't find them: without this
    # list, a new duplicate contact would be made for them.
    try:
        imported = {str(k): v for k, v in json.load(open(f"/var/data/{CID}/oryx_contacts_done.json")).items() if v}
    except (OSError, ValueError):
        imported = {}
    print(f"{len(linked)} patient(s) linked by the sync, {len(imported)} by the contacts import.")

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
        phone = phone_of(rec.get("WirelessPhone") or rec.get("HmPhone"))
        email = email_of(rec.get("Email"))
        phone = None if phone in shared else phone     # the clinic's own phone / email, typed in for many patients
        email = None if email in shared else email
        cid, contact = linked.get(pat), None
        if cid:
            try:
                contact = g.get_contact(cid) or None
            except Exception:
                contact = None
            if not contact:
                cid = None
        if not cid and imported.get(pat):
            try:
                contact = g.get_contact(imported[pat]) or None
            except Exception:
                contact = None
            cid = (contact or {}).get("id")
            if cid:
                tally_found["found through the contacts import's list (family member without the shared detail, "
                            "or a contact a search can't find)"] += 1
        if not cid and first and last and (phone or email):
            found = g._same_person_contact(first, last, phone, email)
            contact = (found or {}).get("contact")
            cid = (contact or {}).get("id")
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
        cards = [o for o in (g.search_opportunities_by_contact(cid) or [])]
        mine = [o for o in cards if o.get("pipelineId") == config.GHL_PIPELINE_ID]
        if mine:
            step["card"] = mine[0]
            step["do"] = "has a card"
        elif cards:
            step["do"] = "card only in another pipeline: left"
        else:
            step["do"] = "new card"
        plan.append(step)

    # The value of every patient that matters for the decision: the fees of every visit they came to, from their
    # first appointment up to TO. Cards already in Treatment Started keep theirs, so they aren't counted.
    def made_by_import(s):
        """A card OUR earlier import (import_cards.py) made: on a contact tagged "<system> import", named after the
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
        return (cm.get(s.get("cid") or "") or {}).get("status") == "new"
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
            lead_since[s["pat"]] = day_of(s["card"].get("createdAt") or "") or FROM
    need = [s for s in plan if s["do"] in ("new contact + card", "new card", "has a card")]
    pats = {s["pat"] for s in need}
    print(f"\nFinding the first appointment of {len(pats)} patient(s) ...")
    firsts = first_appointments(od, pats) if pats else {}
    if firsts:
        yrs = Counter(d[:4] for d in firsts.values())
        print("  first appointment, by year: " + ", ".join(f"{y}: {n}" for y, n in sorted(yrs.items())))
    since = "" if VALUE_SINCE == "first" else VALUE_SINCE
    start = {p: min(FROM, max(firsts.get(p) or FROM, since)) for p in pats}
    print("Reading their visits from their first appointment" + (f" (or {since} if later)" if since else "")
          + f" up to {TO}: the TOTAL goes on the card, what they spent from {FROM} picks the column ...")
    hist = history(od, start) if pats else {}
    if ORYX:
        values = oryx_values(od, hist, min(start.values()), lead_since) if pats else {}
    else:
        values = {p: value_total(od, hist.get(p, []), lead_since.get(p, "")) for p in pats}

    # The rule (from the instructor): a value -> Treatment Started with it; no value -> Existing Patient for the
    # clinic's own patients, Appointment Booked ($0) for a lead's card. Never backwards, never a second card.
    for st in plan:
        v_all, v, v_lead = values.get(st["pat"], (0.0, 0.0, 0.0))
        st["value"], st["spent"] = v_all, v       # v: spent from FROM (decides the column); v_all goes on the card
        if st.get("win"):
            # A MARKETING WIN (the GHL lead came first): never Existing Patient, no box. Treatment Started with the
            # value of the visits SINCE THE LEAD; else Appointment Booked if they had an appointment since the lead.
            cur = st["card"].get("pipelineStageId")
            since_lead = lead_since.get(st["pat"]) or FROM
            st["value"] = v_lead
            st["untick"] = bool(BOX) and bool(field_value(st["card"], f_box))
            booked_since = any(a.get("AptDateTime", "")[:10] >= since_lead for a in st.get("appts") or [])
            if cur == S_TREAT:
                if v_lead > 0 and not float(st["card"].get("monetaryValue") or 0):
                    st["do"] = "marketing win in Treatment Started: value since the lead written"
                else:
                    st["do"] = "marketing win in Treatment Started: left (value kept)"
                    st["date_only"] = st["untick"]
            elif v_lead > 0 and S_TREAT:
                st["do"], st["target"] = "move card", S_TREAT
            elif booked_since and cur != S_BOOKED:
                st["do"], st["target"] = "move card", S_BOOKED
            else:
                st["do"] = "marketing win, " + ("already Booked" if booked_since else "no appointment since the lead") \
                    + ": left"
                st["date_only"] = st["untick"]
            st["card_date"] = None             # a lead's card keeps its own date
            continue
        if st["do"] in ("new contact + card", "new card"):
            st["stage"] = S_TREAT if (v > 0 and S_TREAT) else S_EXIST
            fv = firsts.get(st["pat"])
            st["created_from_first"] = bool(fv and st.get("created") and fv < st["created"][:10])
        elif st["do"] == "has a card":
            cur = st["card"].get("pipelineStageId")
            if cur == S_TREAT:
                if is_win(st) or round(float(st["card"].get("monetaryValue") or 0), 2) == v_all or v_all <= 0:
                    st["do"] = "card in Treatment Started: left (value kept)"
                else:
                    st["do"] = "existing patient in Treatment Started: value -> total since the first appointment"
            elif cur == S_EXIST and not (v > 0 and S_TREAT and made_by_import(st)):
                st["do"] = "card already in Existing Patient: left (stays there, value kept)"
            elif v > 0 and S_TREAT:
                st["do"], st["target"] = "move card", S_TREAT
            elif is_win(st):
                st["do"] = "no value, a marketing win's card (the sync handles it): left"
            else:
                st["do"], st["target"] = "move card", S_EXIST
            # a card an import / the sync made (dated after the first appointment) gets the first appointment as its
            # custom creation date; a GHL lead's card (the sync's "new" patients, marketing wins) keeps its own date
            made = day_of(st["card"].get("createdAt") or "")
            fv = firsts.get(st["pat"])
            st["card_date"] = fv if (f_card_date and fv and made and fv < made and not is_win(st)) else None
            # the clinic's own patient (not a marketing win): the "Existing Patient" box is ticked
            ends_in = st.get("target") or cur        # the column the card ends up in
            st["tick"] = bool(BOX) and ends_in == S_EXIST and not is_win(st) and not field_value(st["card"], f_box)
            if st["tick"] and st["do"] != "move card" and not st["do"].startswith("existing patient in Treatment"):
                st["date_only"] = True       # a card left in place: written for the box (and the date if empty)
            if st["card_date"] and st["do"] != "move card":
                # a card left where it is still gets the date, but only when the field is empty (a date the team
                # typed in by hand is kept)
                if st["card_date"] and not field_value(st["card"], f_card_date):
                    st["date_only"] = True
                else:
                    st["card_date"] = None   # the field already holds a date: kept

    for st in plan:
        tally[st["do"]] += 1
    names = {S_BOOKED: "Appointment Booked", S_TREAT: "Treatment Started", S_EXIST: "Existing Patient"}
    print()
    for k, n in tally.most_common():
        print(f"  {n:5}  {k}")
    for k, n in tally_found.items():
        print(f"  ({n} of them: {k})")
    to_ep = [st for st in plan if st["do"] == "move card" and st.get("target") == S_EXIST]
    if to_ep:
        print(f"  cards moving INTO Existing Patient (no 2026 value), contacts to check: "
              + ", ".join(st["cid"] for st in to_ep[:20]))
    moves = Counter(names.get(st.get("target"), "?") for st in plan if st["do"] == "move card")
    if moves:
        print("  cards moving to: " + ", ".join(f"{k} {n}" for k, n in moves.items()))
        ep = sum(1 for st in plan if st["do"] == "move card" and not st.get("win")
                 and st["card"].get("pipelineStageId") == S_EXIST)
        print(f"    of them {ep} from Existing Patient (cards our earlier import made, patient spent in 2026)")
    wins = [st for st in plan if st.get("win")]
    if wins:
        wm = Counter(names.get(st.get("target"), "left") for st in wins)
        wv = [st["value"] for st in wins if st.get("target") == S_TREAT]
        print(f"  MARKETING WINS (the GHL lead came first): {len(wins)} card(s): "
              + ", ".join(f"{k} {n}" for k, n in wm.items())
              + (f"; Treatment Started values since the lead: total {sum(wv):,.2f}" if wv else ""))
    news = Counter(names.get(st.get("stage"), "?") for st in plan if st["do"] in ("new contact + card", "new card"))
    if news:
        print("  new cards in: " + ", ".join(f"{k} {n}" for k, n in news.items()))
    tv = [st["value"] for st in plan if (st["do"] == "move card" and st.get("target") == S_TREAT)
          or (st["do"] in ("new contact + card", "new card") and st.get("stage") == S_TREAT)]
    if tv:
        print(f"  Treatment Started values (total since the first appointment): {len(tv)} card(s), "
              f"total {sum(tv):,.2f}, largest {max(tv):,.2f}, median {sorted(tv)[len(tv) // 2]:,.2f}")
        ts = [st["spent"] for st in plan if (st["do"] == "move card" and st.get("target") == S_TREAT)
              or (st["do"] in ("new contact + card", "new card") and st.get("stage") == S_TREAT)]
        print(f"    (of which spent from {FROM}: {sum(ts):,.2f})")
    cd = sum(1 for st in plan if st["do"] == "move card" and st.get("card_date"))
    if cd:
        print(f"  of the cards moving, {cd} get the custom creation date (first appointment); lead cards don't")
    dn = sum(1 for st in plan if st.get("date_only") and st.get("card_date"))
    if dn:
        print(f"  {dn} card(s) left where they are get the custom creation date (first appointment), field was empty")
    tk = sum(1 for st in plan if st.get("tick")) + sum(1 for st in plan if st["do"] in ("new contact + card", "new card")
                                                       and st.get("stage") == S_EXIST)
    print(f"  'Existing Patient' box: " + (f"ticked on {tk} card(s) in the Existing Patient column (Treatment Started "
                                          f"cards and marketing wins aren't)" if BOX else "NO such field on cards"))
    nc = [st for st in plan if st["do"] == "new contact + card"]
    if nc:
        print(f"  of the {len(nc)} new contacts, {sum(1 for st in nc if st.get('created_from_first'))} get their first "
              f"appointment as Patient Created (Oryx's date is later: the day the records were moved into Oryx)")
    other = [st["cid"] for st in plan if st["do"] == "card only in another pipeline: left"]
    if other:
        print(f"  contacts whose card is in another pipeline (first 10): {', '.join(other[:10])}")

    for c in CHECK:
        sts = [st for st in plan if st.get("cid") == c]
        if not sts:
            print(f"  --check {c}: not acted on (no 2026 appointment, or not matched to a patient)")
        for st in sts:
            col = names.get(st.get("target") or st.get("stage"), "stays where it is")
            print(f"  --check {c}: {'MARKETING WIN, ' if st.get('win') else ''}{st['do']} -> {col}, value "
                  f"{st.get('value', 0):,.2f}, card source {(st.get('card') or {}).get('source') or '-'}")
    todo = [st for st in plan if st["do"] in ("new contact + card", "new card", "move card")
            or st["do"].startswith("existing patient in Treatment Started") or st.get("date_only")
            or st["do"] == "marketing win in Treatment Started: value since the lead written"]
    if LIMIT:
        todo = todo[:LIMIT]
        for st in todo:
            col = names.get(st.get("target") or st.get("stage"), "stays where it is")
            print(f"  --limit: contact {st.get('cid') or '(new)'}: {st['do']} -> {col}, value "
                  f"{st.get('value', 0):,.2f}")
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
            if s["do"] in ("new contact + card", "new card"):
                if g.search_opportunities_by_contact(s["cid"]):
                    done["skipped: has a card now"] += 1; continue
                fields = ([{"id": f_card_date, "field_value": firsts[s["pat"]]}]
                          if f_card_date and firsts.get(s["pat"]) else []) \
                    + (BOX if s["stage"] == S_EXIST else []) or None
                g.create_opportunity(contact_id=s["cid"], name=name,
                                     monetary_value=s["value"] if s["stage"] == S_TREAT else 0,
                                     source=src or f"{LABEL} Sync", custom_fields=fields, stage_id=s["stage"])
                try:
                    g.add_contact_tags(s["cid"], ["sync existing patient"])
                except Exception:
                    pass
                done[f"cards created ({names.get(s['stage'])})"] += 1
            elif s["do"] == "marketing win in Treatment Started: value since the lead written":
                kw = {"monetary_value": s["value"]}
                if s.get("untick"):
                    kw["custom_fields"] = [{"id": f_box, "field_value": []}]
                g.update_opportunity(s["card"]["id"], **kw)
                done["marketing wins' Treatment Started values written"] += 1
            elif s["do"].startswith("existing patient in Treatment Started"):
                kw = {"monetary_value": s["value"]}
                cf = ([{"id": f_card_date, "field_value": s["card_date"]}] if s.get("card_date") else []) \
                    + (BOX if s.get("tick") else [])
                if cf:
                    kw["custom_fields"] = cf
                g.update_opportunity(s["card"]["id"], **kw)
                done["existing patients' Treatment Started values updated"] += 1
            elif s.get("date_only"):
                cf = ([{"id": f_card_date, "field_value": s["card_date"]}] if s.get("card_date") else []) \
                    + (BOX if s.get("tick") else []) + ([{"id": f_box, "field_value": []}] if s.get("untick") else [])
                g.update_opportunity(s["card"]["id"], custom_fields=cf)
                done["card left in place: Existing Patient box / custom creation date written"] += 1
            elif s["do"] == "move card":
                card = s["card"]
                kw = {"stage_id": s["target"], "monetary_value": s["value"] if s["target"] == S_TREAT else 0}
                cf = ([{"id": f_card_date, "field_value": s["card_date"]}] if s.get("card_date") else []) \
                    + (BOX if s.get("tick") else []) + ([{"id": f_box, "field_value": []}] if s.get("untick") else [])
                if cf:
                    kw["custom_fields"] = cf
                g.update_opportunity(card["id"], **kw)
                done[f"cards moved to {names.get(s['target'])}"] += 1
        except Exception as e:
            done["failed"] += 1
            print(f"  FAILED patient #{i} ({s['do']}): {str(e)[:200]}")
        if i % 50 == 0:
            print(f"  ... {i}/{len(todo)}")
    # The patient source on every matched contact whose Source is empty or one of ours (rule: patient source on the
    # contact). A lead's own attribution is never replaced.
    for s in (todo if LIMIT else plan):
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