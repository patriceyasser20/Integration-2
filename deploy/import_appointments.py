"""ONE-TIME: bring the clinic's appointments from FROM to TO into GHL. Works for Oryx and Open Dental clinics.
Run on the Render Shell.

    python import_appointments.py mississauga                       DRY RUN: what would happen, nothing changed
    python import_appointments.py mississauga --apply --limit 3     does it for 3 patients, to check in GHL
    python import_appointments.py mississauga --apply               does it for all
    options: --from 2026-01-01 --to 2026-10-31 (defaults)
             --value-since 2015-01-01   count visits from that day in the value (default: --from, i.e. what the
                                        patient spent in 2026; their first appointment if that is later)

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
  2. the patient's VALUE: the total fees of every visit they came to (checked out / complete / arrived) from
     --value-since (default FROM: what they spent in 2026) up to TO.
  3. the contact's card (opportunity), never a second one:
     * in Treatment Started            -> left as it is (its value too)
     * any other column, value > 0     -> moved to Treatment Started with the value
     * value 0, in Existing Patient or Appointment Booked -> left
     * value 0, in a lead column       -> Appointment Booked, value 0
     * a card only in ANOTHER pipeline -> left alone and listed (a follow-up pipeline: check it by hand).
     * no card -> CREATED: value > 0 -> Treatment Started with the value; value 0 -> Existing Patient, $0. Named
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
FROM, TO = arg("--from", "2026-01-01"), arg("--to", "2026-10-31")
VALUE_SINCE = arg("--value-since", FROM)    # count visits from this day (default FROM: what they spent in 2026)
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


def oryx_values(od, hist, since):
    """Oryx: patient -> total fees of the visits they came to. The procedures report is read page by page and only
    the procedures of these visits are kept (the whole report since years back doesn't fit in memory)."""
    from pms.oryx import client as oc
    want = {}                      # procedure id -> (patient, the visit was checked out)
    for p, appts in hist.items():
        for a in appts:
            if came(a):
                for pid in a.get("ProcIds") or []:
                    want[str(pid)] = (p, oc.checked_out(a.get("OryxStatus")))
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
    for pid, (p, done) in want.items():
        st, total = found.get(pid, (None, None))
        if st is not None and oc._proc_counts(st, done):
            try:
                out[p] += float(total or 0)
            except (TypeError, ValueError):
                pass
    missing = sum(1 for pid in want if pid not in found)
    if missing:
        print(f"    note: {missing} procedure(s) of these visits weren't in Oryx's procedures report (not counted)")
    return {p: round(v, 2) for p, v in out.items()}


def value_total(od, appts):
    """Treatment Started value: the total fees of every appointment, from the patient's first one, they came to."""
    total = 0.0
    for a in appts:
        if came(a):
            for pr in od.get_procedures_for_appointment(a["AptNum"]) or []:
                try:
                    total += float(pr.get("ProcFee") or 0)
                except (TypeError, ValueError):
                    pass
    return round(total, 2)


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

    plan, tally = [], Counter()
    for i, (pat, pa) in enumerate(sorted(by_pat.items()), 1):
        if i % 250 == 0:
            print(f"    ... {i}/{len(by_pat)} patients looked at")
        rec = od.get_patient(pat) or {}
        rec = rec[0] if isinstance(rec, list) and rec else rec
        first, last = str(rec.get("FName") or "").strip(), str(rec.get("LName") or "").strip()
        phone = phone_of(rec.get("WirelessPhone") or rec.get("HmPhone"))
        email = email_of(rec.get("Email"))
        cid, contact = linked.get(pat), None
        if cid:
            try:
                contact = g.get_contact(cid) or None
            except Exception:
                contact = None
            if not contact:
                cid = None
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
    need = [s for s in plan if s["do"] in ("new contact + card", "new card")
            or (s["do"] == "has a card" and s["card"].get("pipelineStageId") != S_TREAT)]
    pats = {s["pat"] for s in need}
    print(f"\nFinding the first appointment of {len(pats)} patient(s) ...")
    firsts = first_appointments(od, pats) if pats else {}
    if firsts:
        yrs = Counter(d[:4] for d in firsts.values())
        print("  first appointment, by year: " + ", ".join(f"{y}: {n}" for y, n in sorted(yrs.items())))
    start = {p: max(firsts.get(p) or FROM, VALUE_SINCE or "") for p in pats}
    print(f"Reading their visits from {VALUE_SINCE} (or their first appointment if later), for the values ...")
    hist = history(od, start) if pats else {}
    if ORYX:
        values = oryx_values(od, hist, min(start.values())) if pats else {}
    else:
        values = {p: value_total(od, hist.get(p, [])) for p in pats}

    # The rule (from the instructor): a value -> Treatment Started with it; no value -> Existing Patient for the
    # clinic's own patients, Appointment Booked ($0) for a lead's card. Never backwards, never a second card.
    for st in plan:
        v = values.get(st["pat"], 0.0)
        st["value"] = v
        if st["do"] in ("new contact + card", "new card"):
            st["stage"] = S_TREAT if (v > 0 and S_TREAT) else S_EXIST
        elif st["do"] == "has a card":
            cur = st["card"].get("pipelineStageId")
            if cur == S_TREAT:
                st["do"] = "card in Treatment Started: left (value kept)"
            elif v > 0 and S_TREAT:
                st["do"], st["target"] = "move card", S_TREAT
            elif cur in (S_EXIST, S_BOOKED):
                st["do"] = "no value, card already in Existing Patient / Booked: left"
            else:
                st["do"], st["target"] = "move card", S_BOOKED
            # a card an import made (dated the import day) also gets the first appointment; a lead's card doesn't
            made = day_of(st["card"].get("createdAt") or "")
            fv = firsts.get(st["pat"])
            st["card_date"] = fv if (f_card_date and fv and made and fv < made) else None

    for st in plan:
        tally[st["do"]] += 1
    names = {S_BOOKED: "Appointment Booked", S_TREAT: "Treatment Started", S_EXIST: "Existing Patient"}
    print()
    for k, n in tally.most_common():
        print(f"  {n:5}  {k}")
    moves = Counter(names.get(st.get("target"), "?") for st in plan if st["do"] == "move card")
    if moves:
        print("  cards moving to: " + ", ".join(f"{k} {n}" for k, n in moves.items()))
    news = Counter(names.get(st.get("stage"), "?") for st in plan if st["do"] in ("new contact + card", "new card"))
    if news:
        print("  new cards in: " + ", ".join(f"{k} {n}" for k, n in news.items()))
    tv = [st["value"] for st in plan if (st["do"] == "move card" and st.get("target") == S_TREAT)
          or (st["do"] in ("new contact + card", "new card") and st.get("stage") == S_TREAT)]
    if tv:
        print(f"  Treatment Started values: {len(tv)} card(s), total {sum(tv):,.2f}, "
              f"largest {max(tv):,.2f}, median {sorted(tv)[len(tv) // 2]:,.2f}")
    cd = sum(1 for st in plan if st["do"] == "move card" and st.get("card_date"))
    if cd:
        print(f"  of the cards moving, {cd} get the custom creation date (first appointment); lead cards don't")
    other = [st["cid"] for st in plan if st["do"] == "card only in another pipeline: left"]
    if other:
        print(f"  contacts whose card is in another pipeline (first 10): {', '.join(other[:10])}")

    todo = [st for st in plan if st["do"] in ("new contact + card", "new card", "move card")]
    if LIMIT:
        todo = todo[:LIMIT]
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
                fields = [{"id": f_card_date, "field_value": firsts[s["pat"]]}] \
                    if f_card_date and firsts.get(s["pat"]) else None
                g.create_opportunity(contact_id=s["cid"], name=name,
                                     monetary_value=s["value"] if s["stage"] == S_TREAT else 0,
                                     source=src or f"{LABEL} Sync", custom_fields=fields, stage_id=s["stage"])
                try:
                    g.add_contact_tags(s["cid"], ["sync existing patient"])
                except Exception:
                    pass
                done[f"cards created ({names.get(s['stage'])})"] += 1
            elif s["do"] == "move card":
                card = s["card"]
                kw = {"stage_id": s["target"], "monetary_value": s["value"] if s["target"] == S_TREAT else 0}
                if s.get("card_date"):
                    kw["custom_fields"] = [{"id": f_card_date, "field_value": s["card_date"]}]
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