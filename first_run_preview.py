"""READ-ONLY: exactly what a clinic's FIRST start will do, in both directions, before it is switched on.

    python first_run_preview.py aroma          on the Render Shell (the clinic doesn't need to be in CLINICS yet)

It makes the same calls the startup catch-up makes (handlers.catch_up, then calendar_sync.catch_up) and the same
decisions, but writes nothing anywhere. It counts:

  A. what the startup actually reads (one page of appointments, one page of cards) and what it leaves for later
  B. Open Dental -> GHL: contacts created, contacts updated (and whose phone / email would change), cards linked
     and moved, and the clinic's own patients who get a contact but no card
  C. the GHL calendar busy-blocks it creates, per calendar, and any old blocks it would remove
  D. the cards ALREADY in the clinic's pipeline: which it marks "existing" and moves to Existing Patient -- and how
     many of those look like real marketing wins (their first visit came AFTER their card was made)
  E. GHL -> Open Dental: every appointment it would WRITE into the clinic's Open Dental
  F. the tags it adds to contacts (a GHL workflow triggered by a tag, or by "contact created", runs for each)

No patient names are printed: counts, ids and dates only. Takes a few minutes (it asks GHL once per patient).
"""
import json
import os
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""

if os.environ.get("PREVIEW_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/preview_data")   # never the clinic's own disk
    env["PREVIEW_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import clinic_time
import config
import envconfig
envconfig.apply()
import calendar_sync as cs
import handlers
import reverse_sync as rs
from ghl_client import GHLClient
from opendental_client import OpenDentalClient

ghl = GHLClient()
od = OpenDentalClient()
EMPTY = ("", "0001-01-01", "0000-00-00", "None", "null")


def slow(fn, *a, **kw):
    """A read, retried when GHL or Open Dental says 'slow down'."""
    for attempt in range(6):
        try:
            out = fn(*a, **kw)
            time.sleep(0.12)
            return out
        except requests.HTTPError as e:
            code = getattr(e.response, "status_code", 0)
            if code == 429 or code >= 500:
                time.sleep(6 * (attempt + 1)); continue
            raise
        except RuntimeError as e:   # Open Dental's client raises this for 429
            if "rate-limited" in str(e):
                time.sleep(6 * (attempt + 1)); continue
            raise
    return fn(*a, **kw)


def digits(p):
    d = "".join(c for c in str(p or "") if c.isdigit())
    return d[-10:]


def line(n, text):
    print(f"  {n:>6}  {text}")


def section(t):
    print(f"\n{t}\n" + "-" * 78)


def main():
    loc = config.GHL_LOCATION_ID
    print(f'First-run preview for "{CID}"   GHL location {loc}   timezone {getattr(config, "GHL_TIMEZONE", "?")}')
    print(f"  CARDS_FOR_EXISTING_PATIENTS = {handlers.cards_for_existing()}   "
          f"PREVENT_DOUBLE_BOOKING = {getattr(config, 'PREVENT_DOUBLE_BOOKING', True)}")
    print("  Nothing is changed anywhere.")

    # ── A. what the startup reads ────────────────────────────────────
    section("A. What the first start reads")
    h_start = (clinic_time.today() - timedelta(days=1)).isoformat()         # handlers.catch_up, exactly
    h_end = (clinic_time.today() + timedelta(days=60)).isoformat()
    first = slow(od.get_appointments, date_start=h_start, date_end=h_end)        # the ONE call the startup makes
    first = first if isinstance(first, list) else []
    everything = cs._all_appointments(od, h_start, h_end)
    line(len(first), f"appointments the startup reads ({h_start} to {h_end}, one page)")
    line(len(everything), "appointments that really exist in that window")
    left = [a for a in everything if str(a.get("AptNum")) not in {str(x.get("AptNum")) for x in first}]
    if left:
        print(f"         -> {len(left)} are NOT read at startup. Each is picked up only when it changes in Open Dental")
        print(f"            (an edit, a confirmation, an arrival) -- an untouched one stays unsynced.")
    opps_first = slow(ghl.get_opportunities, pipeline_id=config.GHL_PIPELINE_ID)  # the ONE call the startup makes
    total_opps, page = 0, 1
    while True:
        r = requests.get(f"{config.GHL_BASE_URL}/opportunities/search", headers=ghl.headers, timeout=45,
                         params={"location_id": loc, "pipeline_id": config.GHL_PIPELINE_ID, "limit": 100, "page": page})
        rows = r.json().get("opportunities", []) if r.status_code < 400 else []
        total_opps += len(rows)
        if len(rows) < 100:
            break
        page += 1; time.sleep(0.15)
    line(len(opps_first), "cards in the pipeline the startup reads (one page)")
    line(total_opps, "cards that really are in the pipeline")

    # ── B. Open Dental -> GHL: contacts and cards ────────────────────
    section("B. Open Dental -> GHL: contacts and cards (the appointments the startup reads)")
    by_status = Counter(str(a.get("AptStatus")) for a in first)
    print("  by status: " + ", ".join(f"{s} {n}" for s, n in by_status.most_common()))
    work = [a for a in first if a.get("AptStatus") not in handlers.IGNORED_APT_STATUSES
            and a.get("AptStatus") not in handlers.CANCELLED_APT_STATUSES]
    line(sum(by_status[s] for s in handlers.IGNORED_APT_STATUSES), "ignored: treatment plans and notes")
    line(sum(by_status[s] for s in handlers.CANCELLED_APT_STATUSES), "ignored: cancelled / unscheduled")
    order = handlers._stage_order(ghl)
    names = {}
    for p in slow(lambda: requests.get(f"{config.GHL_BASE_URL}/opportunities/pipelines", headers=ghl.headers,
                                       params={"locationId": loc}, timeout=45).json()).get("pipelines", []):
        for s in p.get("stages", []):
            names[s["id"]] = s.get("name")
    new_contacts, upd_contacts, no_card, linked, moved, new_cards = set(), set(), set(), set(), Counter(), set()
    moved_cards = {}
    phone_change, email_change, tags_added = 0, 0, Counter()
    seen_pat = {}
    decided = {}   # contact id -> status decided in B; the real startup does B BEFORE D, and D keeps these
    print(f"  checking {len(work)} appointment(s) against GHL ...")
    for i, a in enumerate(work, 1):
        pat = str(a.get("PatNum"))
        if pat in seen_pat:
            continue
        p = slow(od.get_patient, pat)
        p = p[0] if isinstance(p, list) and p else p
        first_n, last_n = p.get("FName", ""), p.get("LName", "")
        phone = str(p.get("WirelessPhone") or p.get("HmPhone") or "").strip()
        email = str(p.get("Email") or "").strip()
        found = slow(ghl._same_person_contact, first_n, last_n, phone, email)
        c = (found or {}).get("contact") if found else None
        if not c:
            new_contacts.add(pat)
            seen_pat[pat] = "existing"
            (new_cards if handlers.cards_for_existing() else no_card).add(pat)
            tags_added[getattr(od, "PATIENT_TAG", "Open Dental Patient")] += 1
            tags_added[handlers._status_tag("existing")] += 1
            continue
        cid = c["id"]
        upd_contacts.add(cid)
        if email and str(c.get("email") or "").strip().lower() != email.lower():
            email_change += 1
        if phone and digits(c.get("phone")) != digits(phone):
            phone_change += 1
        full = slow(ghl.get_contact, cid)
        tagged = handlers._merge_status(None, handlers._tagged_statuses(full.get("tags")))
        cards = slow(ghl.search_opportunities_by_contact, cid, config.GHL_PIPELINE_ID)
        card = cards[0] if cards else None
        if tagged in ("new", "existing"):
            status = tagged
        else:
            status = "new" if (tagged == "lead" or card) else "existing"
        seen_pat[pat] = status
        decided[cid] = status
        if status not in handlers._tagged_statuses(full.get("tags")):
            tags_added[handlers._status_tag(status)] += 1
        if status == "existing" and not card and not handlers.cards_for_existing():
            no_card.add(pat)
            continue
        if not card:
            new_cards.add(pat)   # a new patient (or, with the setting on, anyone) with no card yet gets one made
            continue
        if card:
            linked.add(card["id"])
            stage = card.get("pipelineStageId")
            if handlers._in_lead_stage(ghl, card):
                # per CARD: two patients sharing one contact (a family) would otherwise count one card twice
                moved_cards[card["id"]] = (f'{names.get(stage, stage)} -> '
                                           f'{names.get(config.GHL_STAGE_ID_NEW_APPOINTMENT, "Appointment Booked")}',
                                           str(card.get("status") or "open").lower())
        if i % 50 == 0:
            print(f"    ... {i}/{len(work)}")
    pats = len(seen_pat)
    line(pats, "patients behind those appointments")
    line(len(new_contacts), "NEW GHL contacts created")
    line(len(upd_contacts), "existing GHL contacts updated (name, phone, email and tags written again)")
    if upd_contacts:
        line(phone_change, "  ... of which the GHL phone would be REPLACED by Open Dental's")
        line(email_change, "  ... of which the GHL email would be REPLACED by Open Dental's")
    line(len(no_card), "the clinic's own patients: contact only, NO card")
    line(len(linked), "existing GHL cards linked to their appointment")
    for what, n in Counter(w for w, _ in moved_cards.values()).most_common():
        line(n, f"  card moved {what}")
    for oid, (what, st) in moved_cards.items():
        print(f"            card {oid}  status {st}" + ("   <- NOT open: hidden on a board filtered to open cards"
                                                       if st != "open" else ""))
    line(len(new_cards), "NEW cards created")

    # ── C. calendar blocks ───────────────────────────────────────────
    section("C. GHL calendar busy-blocks")
    c_start = cs._now_local().strftime("%Y-%m-%d")                                   # calendar_sync.catch_up, exactly
    c_end = (cs._now_local() + timedelta(days=60)).strftime("%Y-%m-%d")
    cal_first = slow(od.get_appointments, date_start=c_start, date_end=c_end)
    cal_first = cal_first if isinstance(cal_first, list) else []
    per = Counter()
    for a in cal_first:
        if a.get("AptStatus") in getattr(config, "NON_BLOCKING_APT_STATUSES", ()):
            continue
        cal = cs.calendar_for_op(a.get("Op"))
        per[(cal or {}).get("name") or "(no calendar: not shown)"] += 1
    line(len(cal_first), f"appointments the calendar catch-up reads ({c_start} to {c_end}, one page)")
    for nm, n in per.most_common():
        line(n, f"blocks on: {nm}")
    now = datetime.now(timezone.utc)
    lo, hi = (now - timedelta(hours=12)).timestamp() * 1000, (now + timedelta(days=60)).timestamp() * 1000
    events, seen = [], set()
    for cal in config.CALENDAR_MAP:
        for ev in cs._events_for(ghl, cal, lo, hi):
            if ev.get("id") and ev["id"] not in seen:
                seen.add(ev["id"]); events.append(ev)
    old_blocks = [e for e in events if str(e.get("title", "")).startswith(cs.BLOCK_TITLE) and not e.get("contactId")]
    line(len(old_blocks), "old 'Busy (Open Dental)' blocks already there (removed as leftovers if no appointment owns them)")

    # ── D. cards already in the pipeline ─────────────────────────────
    section("D. Cards already in the pipeline (the page the startup reads)")
    to_exist, to_lead, at_risk, unknown_fv, already = 0, 0, [], 0, 0
    in_b = Counter()
    for o in opps_first:
        cid = o.get("contactId") or (o.get("contact") or {}).get("id")
        if not cid:
            continue
        if cid in decided:   # already classified by its appointment in B: D leaves it as it is
            in_b[decided[cid]] += 1
            continue
        ct = slow(ghl.get_contact, cid)
        restored = handlers._merge_status(None, handlers._tagged_statuses(ct.get("tags")))
        if restored:
            already += 1
            continue
        pt = slow(od.find_patient_by_phone_or_email, phone=ct.get("phone", ""), email=ct.get("email", ""),
                  first_name=ct.get("firstName", ""), last_name=ct.get("lastName", ""))
        if not pt:
            to_lead += 1
            continue
        to_exist += 1
        full = slow(od.get_patient, pt.get("PatNum"))
        full = full[0] if isinstance(full, list) and full else full
        fv = str((full or {}).get("DateFirstVisit") or "")[:10]
        made = str(o.get("createdAt") or "")[:10]
        if fv in EMPTY:
            unknown_fv += 1
        elif made and fv >= made:
            at_risk.append((o.get("id"), made, fv, names.get(o.get("pipelineStageId"), "?"),
                            handlers._in_lead_stage(ghl, o)))
    for st, n in in_b.most_common():
        line(n, f"already decided in B (they have an appointment): stay '{st}'")
    line(already, "already carry a status tag: left as they are")
    line(to_lead, "contact NOT in Open Dental -> recorded as a lead (tag added, nothing created in Open Dental)")
    line(to_exist, "contact IS in Open Dental -> marked 'existing' (box ticked; moved to Existing Patient if in a lead column)")
    if to_exist:
        line(len(at_risk), "  ... of which their FIRST VISIT came on/after the card was made: probably REAL marketing wins")
        line(unknown_fv, "  ... of which Open Dental has no first-visit date: can't tell")
        for oid, made, fv, st, lead in at_risk[:15]:
            print(f"          card {oid}  made {made}  first visit {fv}  now in '{st}'"
                  + ("  -> WOULD MOVE to Existing Patient" if lead else "  (stays: not in a lead column)"))

    # ── E. GHL -> Open Dental ────────────────────────────────────────
    section("E. GHL -> Open Dental: appointments it would WRITE into Open Dental")
    by_cal = Counter()
    for ev in events:
        if (not ev.get("contactId") or str(ev.get("title", "")).startswith(cs.BLOCK_TITLE)
                or cs._event_status(ev) in ("cancelled", "canceled", "invalid", "noshow")):
            continue
        cal = cs.calendar_by_id(ev.get("calendarId"))
        if not cal:
            by_cal["(a calendar not in CALENDAR_MAP: ignored)"] += 1
        elif str(cal.get("op")) == cs.ANY_CHAIR:
            by_cal[f'{cal.get("name")}  !! display-only calendar: cannot be written to Open Dental'] += 1
        else:
            by_cal[f'{cal.get("name")}  -> booked in Open Dental chair {cal.get("op")}'] += 1
    if not by_cal:
        line(0, "GHL calendar bookings waiting to go into Open Dental")
    for what, n in by_cal.most_common():
        line(n, f"GHL calendar booking(s) on {what}")
    field_ids = handlers.get_field_ids(ghl)
    tagged_book = 0
    for o in opps_first:
        cid = o.get("contactId") or (o.get("contact") or {}).get("id")
        if not cid:
            continue
        full_o = slow(ghl.get_opportunity, o["id"])
        ct = slow(ghl.get_contact, cid)
        if rs.has_sync_tag(full_o, ct) and rs.get_appt_datetime_raw(full_o, ct, field_ids):
            tagged_book += 1
    line(tagged_book, f"card(s) tagged '{config.GHL_SYNC_TAG}' with an Appointment Date Time -> booked in Open Dental")
    line(0, "appointments moved to the Unscheduled List (PREVENT_DOUBLE_BOOKING is off)"
         if not getattr(config, "PREVENT_DOUBLE_BOOKING", True) else
         "!! PREVENT_DOUBLE_BOOKING is ON: overlapping appointments WOULD be moved to the Unscheduled List")

    # ── F. tags ──────────────────────────────────────────────────────
    section("F. Tags added to contacts (each one can trigger a GHL workflow)")
    tags_added[handlers._status_tag("lead")] += to_lead
    tags_added[handlers._status_tag("existing")] += to_exist
    for t, n in tags_added.most_common():
        if t and n:
            line(n, f'contact(s) get the tag "{t}"')
    line(len(new_contacts), 'NEW contacts: a workflow on "Contact Created" runs for each')

    print("\n" + "=" * 78)
    print("  Nothing was changed. Check D and F with the clinic before switching it on.")


if __name__ == "__main__":
    main()