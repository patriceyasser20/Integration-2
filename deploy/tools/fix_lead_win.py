"""After merging a GHL LEAD into the sync's contact for the same patient by hand: make it a marketing win. Render Shell.

    python tools/fix_lead_win.py mississauga CONTACT_ID                      DRY RUN: shows what it would do
    python tools/fix_lead_win.py mississauga CONTACT_ID --apply              does it

Also (Dec 6) when the LEAD's card is the contact's only card and the sync put it in the Existing Patient column (the
lead came before the "lead first is a win" rule, or the patient was found first): the card goes to Treatment Started
with the value of the visits completed since the lead (else Appointment Booked, else No Show), the box is cleared and
the contact becomes a marketing win since the lead's day. Same dry run / --apply.

The merged contact then has TWO cards: the lead's own card (made by GHL: a form, a call, an ad - its source and
creation date are the marketing attribution) and the sync's "Appointment - ..." card. This:
  * keeps the LEAD's card with its OWN column, value, name and status (nothing of it is overwritten); it only
    clears the "Existing Patient" box and fills appointment fields the lead's card doesn't have yet,
  * refuses (changes nothing) if the sync's card has a value or isn't open,
  * points the sync's notes (apt_map.json) at the lead's card, so the appointment keeps updating it,
  * deletes the sync's "Appointment - ..." card,
  * marks the contact as a marketing win in the sync's notes (contact_map.json: status "new", lead_first, since =
    the day the lead's card was made) and swaps the "existing patient" tag for the "new patient" tag.
So when the appointment is complete, the card goes to Treatment Started with the value since the lead, not to
Existing Patient. Only ids are printed, no names.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import json
import os
import subprocess
import sys
import time

ARGS = [a for a in sys.argv[1:] if not a.startswith("-")]
CID = ARGS[0] if ARGS else ""
CONTACT = ARGS[1] if len(ARGS) > 1 else ""
APPLY = "--apply" in sys.argv

if os.environ.get("LEADWIN_CHILD") != "1":
    if not (CID and CONTACT):
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/leadwin_data")
    env["LEADWIN_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
from ghl_client import GHLClient

g = GHLClient()
DATA = os.environ.get("LEADWIN_DATA") or f"/var/data/{CID}"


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


def ok(r):
    return r is not None and r.status_code < 400


def field(model, *words):
    r = call("GET", f"{g.base_url}/locations/{config.GHL_LOCATION_ID}/customFields", params={"model": model})
    for f in (r.json().get("customFields") or []) if ok(r) else []:
        if all(w in str(f.get("name", "")).lower() for w in words):
            return f.get("id")
    return None


def get_card(oid):
    r = call("GET", f"{g.base_url}/opportunities/{oid}")
    if not ok(r):
        raise SystemExit(f"Couldn't read card {oid} (HTTP {getattr(r, 'status_code', '?')}). Stopped.")
    d = r.json()
    return d.get("opportunity", d)


def value_of(cf):
    for k in ("fieldValue", "fieldValueString", "fieldValueArray", "fieldValueNumber", "fieldValueDate",
              "fieldValueBoolean", "field_value", "value"):
        if k in cf and cf[k] not in (None, "", []):
            return cf[k]
    return None


def save(path, data):
    tmp = path + ".tmp"
    json.dump(data, open(tmp, "w"), indent=2)
    os.replace(tmp, path)


def visits_since(pat, since):
    """(value of the visits completed since the lead, an appointment from today on, a broken one since the lead),
    from the practice system, the way the sync counts a visit (Complete, or the 'arrived' confirmation)."""
    import pms
    from datetime import date, timedelta
    od = pms.make_client()
    today, end = date.today().isoformat(), (date.today() + timedelta(days=400)).isoformat()
    want = str(getattr(config, "TREATMENT_CONFIRMED_VALUE", "Arrived")).strip().lower()
    apts, offset = [], 0
    while True:
        try:
            page = od.get_appointments(date_start=since, date_end=end, offset=offset, pat_num=int(pat))
        except TypeError:
            page = od.get_appointments(date_start=since, date_end=end, offset=offset)
        page = page if isinstance(page, list) else []
        apts += [a for a in page if str(a.get("PatNum")) == str(pat)]
        if len(page) < 100:
            break
        offset += 100
    value, upcoming, broken = 0.0, False, False
    for a in apts:
        st, when = a.get("AptStatus"), str(a.get("AptDateTime") or "")[:10]
        if st in ("Broken", "UnschedList"):
            broken = broken or st == "Broken"
            continue
        arrived = want in [str(v).strip().lower() for k, v in a.items() if str(k).lower() == "confirmed"]
        if st == "Complete" or arrived:
            value += sum(float(x.get("ProcFee") or 0) for x in od.get_procedures_for_appointment(a.get("AptNum")) or [])
        elif when >= today and st not in ("Planned",):
            upcoming = True
    return round(value, 2), upcoming, broken


def lead_card_only(card_id):
    """(Dec 6) The lead's card is the contact's only card, and the sync put it in the Existing Patient column (the
    lead came before the 'lead first is a win' rule, or the patient was found first): a marketing win since the lead.
    The card goes where its visits put it: Treatment Started with the value of the visits completed since the lead,
    else Appointment Booked (an appointment to come), else No Show (broken). The sync carries on from there."""
    lead = get_card(card_id)
    since = str(lead.get("createdAt") or lead.get("dateAdded") or "")[:10]
    cm = json.load(open(f"{DATA}/contact_map.json"))
    entry = cm.get(CONTACT) or {}
    ex = getattr(config, "GHL_STAGE_ID_EXISTING_PATIENT", "")
    print(f"  the lead's card {lead['id']}  (made {since}, source: {lead.get('source') or '-'}, status "
          f"{lead.get('status')}), no sync card")
    if str(lead.get("status") or "open") != "open":
        print("The lead's card isn't open. Nothing changed - send me this."); return 1
    if not ex or lead.get("pipelineStageId") != ex:
        print("The lead's card isn't in the Existing Patient column. Nothing changed - send me this."); return 1
    if not entry.get("pat_num") or entry.get("status") != "existing":
        print(f"The sync doesn't have this contact as an existing patient (status {entry.get('status') or '-'}). "
              f"Nothing changed - send me this."); return 1
    value, upcoming, broken = visits_since(entry["pat_num"], since)
    if value > 0:
        stage, label = config.GHL_STAGE_ID_TREATMENT_STARTED, f"Treatment Started, value {value:,.2f}"
    elif upcoming:
        stage, label = config.GHL_STAGE_ID_NEW_APPOINTMENT, "Appointment Booked"
    elif broken and getattr(config, "GHL_STAGE_ID_NO_SHOW", ""):
        stage, label = config.GHL_STAGE_ID_NO_SHOW, "No Show"
    else:
        print("No visit, appointment or broken appointment since the lead: no column to put it in. Nothing "
              "changed - send me this."); return 1
    tag_new = getattr(config, "GHL_TAG_NEW_PATIENT", "od new patient")
    tag_old = getattr(config, "GHL_TAG_EXISTING_PATIENT", "od existing patient")
    print(f"  the card: Existing Patient -> {label}; the 'Existing Patient' box cleared")
    print(f"  sync's notes: contact status existing -> new (marketing win since {since}); patient {entry['pat_num']}")
    print(f"  tags: + '{tag_new}', - '{tag_old}'")
    if not APPLY:
        print("\nNothing was changed. Add --apply to do it.")
        return 0
    body = {"pipelineId": config.GHL_PIPELINE_ID, "pipelineStageId": stage}
    f_box = field("opportunity", "existing patient")
    if f_box:
        body["customFields"] = [{"id": f_box, "field_value": []}]
    if value > 0:
        body["monetaryValue"] = value
    r = call("PUT", f"{g.base_url}/opportunities/{lead['id']}", json=body)
    if not ok(r):
        print(f"Couldn't update the lead's card (HTTP {getattr(r, 'status_code', '?')}): {getattr(r, 'text', '')}"
              f"\nNothing else was changed.")
        return 1
    print("  lead's card moved")
    cm = json.load(open(f"{DATA}/contact_map.json"))      # re-read: the sync may have written meanwhile
    e = cm.get(CONTACT) or entry
    e.update({"status": "new", "lead_first": True, "since": since})
    cm[CONTACT] = e
    save(f"{DATA}/contact_map.json", cm)
    call("POST", f"{g.base_url}/contacts/{CONTACT}/tags", json={"tags": [tag_new]})
    call("DELETE", f"{g.base_url}/contacts/{CONTACT}/tags", json={"tags": [tag_old]})
    print(f"  contact marked as a marketing win since {since}; tags swapped")
    print("\nDone. The sync carries on with this card at the patient's next appointment change.")
    return 0


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   contact {CONTACT}   '
          + ("WRITING" if APPLY else "DRY RUN"))
    r = call("GET", f"{g.base_url}/contacts/{CONTACT}")
    contact = (r.json().get("contact") or {}) if ok(r) else {}
    if not contact:
        print("That contact isn't in GHL. Stopped."); return 1
    r = call("GET", f"{g.base_url}/opportunities/search",
             params={"location_id": config.GHL_LOCATION_ID, "contact_id": CONTACT,
                     "pipeline_id": config.GHL_PIPELINE_ID})
    cards = (r.json().get("opportunities") or []) if ok(r) else None
    if cards is None:
        print("Couldn't read the contact's cards. Stopped."); return 1
    sync_cards = [c for c in cards if str(c.get("name") or "").lower().startswith("appointment -")]
    lead_cards = [c for c in cards if c not in sync_cards]
    print(f"{len(cards)} card(s) in the pipeline: {len(lead_cards)} lead card(s), {len(sync_cards)} sync card(s).")
    if len(lead_cards) == 1 and not sync_cards:
        return lead_card_only(lead_cards[0]["id"])
    if len(lead_cards) != 1 or len(sync_cards) != 1:
        print("Expected exactly ONE lead card and ONE 'Appointment - ...' card. Nothing changed - send me this.")
        return 1
    lead, appt = get_card(lead_cards[0]["id"]), get_card(sync_cards[0]["id"])
    since = str(lead.get("createdAt") or lead.get("dateAdded") or "")[:10]

    f_box = field("opportunity", "existing patient")
    fields = []
    for cf in appt.get("customFields") or []:
        v = value_of(cf)
        if cf.get("id") and cf["id"] != f_box and v is not None:
            fields.append({"id": cf["id"], "field_value": v})
    if f_box:
        fields.append({"id": f_box, "field_value": []})

    cm = json.load(open(f"{DATA}/contact_map.json"))
    am = json.load(open(f"{DATA}/apt_map.json"))
    entry = cm.get(CONTACT) or {}
    apts = [k for k, e in am.items() if isinstance(e, dict) and e.get("opp_id") == appt["id"]]
    tag_new = getattr(config, "GHL_TAG_NEW_PATIENT", "od new patient")
    tag_old = getattr(config, "GHL_TAG_EXISTING_PATIENT", "od existing patient")

    print(f"  keep the lead's card   {lead['id']}  (made {since}, source: {lead.get('source') or '-'}, "
          f"status {lead.get('status')})")
    print(f"  delete the sync's card {appt['id']}  (status {appt.get('status')}, value {appt.get('monetaryValue')})")
    print(f"  the lead's card keeps its OWN column, value ({lead.get('monetaryValue') or 0}), name and status; only "
          f"the 'Existing Patient' box is cleared and {len(fields) - (1 if f_box else 0)} empty appointment field(s) "
          f"are filled")
    print(f"  sync's notes: {len(apts)} appointment(s) re-pointed to the lead's card; contact status "
          f"{entry.get('status') or '-'} -> new (marketing win since {since}); Oryx patient {entry.get('pat_num')}")
    print(f"  tags: + '{tag_new}', - '{tag_old}'")
    if float(appt.get("monetaryValue") or 0) > 0 or str(appt.get("status") or "open") != "open":
        print("The sync's card has a value or isn't open: NOT deleting it. Nothing changed - send me this.")
        return 1
    if not entry.get("pat_num"):
        print("The sync doesn't have this contact linked to a patient (contact_map.json). Nothing changed - send me "
              "this.")
        return 1
    if not APPLY:
        print("\nNothing was changed. Add --apply to do it.")
        return 0

    # The lead's card keeps its own column, value, name and status: only fields it doesn't have yet are added.
    have = {cf.get("id") for cf in lead.get("customFields") or [] if value_of(cf) is not None}
    body = {"customFields": [f for f in fields if f["id"] not in have or f["id"] == f_box]}
    r = call("PUT", f"{g.base_url}/opportunities/{lead['id']}", json=body)
    if not ok(r):
        print(f"Couldn't update the lead's card (HTTP {getattr(r, 'status_code', '?')}): {getattr(r, 'text', '')}"
              f"\nNothing else was changed.")
        return 1
    print("  lead's card updated")
    for k in apts:
        am[k]["opp_id"] = lead["id"]
        am[k]["contact_id"] = CONTACT
    save(f"{DATA}/apt_map.json", am)
    print("  sync's notes point at the lead's card")
    r = call("DELETE", f"{g.base_url}/opportunities/{appt['id']}")
    print("  sync's card deleted" if ok(r) else f"  sync's card NOT deleted ({getattr(r, 'status_code', '?')}): "
                                                 f"delete it by hand in GHL")
    cm = json.load(open(f"{DATA}/contact_map.json"))      # re-read: the sync may have written meanwhile
    e = cm.get(CONTACT) or entry
    e.update({"status": "new", "lead_first": True, "since": since})
    cm[CONTACT] = e
    save(f"{DATA}/contact_map.json", cm)
    call("POST", f"{g.base_url}/contacts/{CONTACT}/tags", json={"tags": [tag_new]})
    call("DELETE", f"{g.base_url}/contacts/{CONTACT}/tags", json={"tags": [tag_old]})
    print(f"  contact marked as a marketing win since {since}; tags swapped")
    print("\nDone. In GHL the contact should have ONE card (the lead's, now named 'Appointment - ...').")
    return 0


if __name__ == "__main__":
    sys.exit(main())