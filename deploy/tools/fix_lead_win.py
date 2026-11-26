"""After merging a GHL LEAD into the sync's contact for the same patient by hand: make it a marketing win. Render Shell.

    python tools/fix_lead_win.py mississauga CONTACT_ID                      DRY RUN: shows what it would do
    python tools/fix_lead_win.py mississauga CONTACT_ID --apply              does it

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
DATA = f"/var/data/{CID}"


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