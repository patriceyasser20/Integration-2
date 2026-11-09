"""Put the cards of the 17 contacts merged today (find_split_contacts.py) back where the clinic's card was. Render Shell.

    python restore_merged_cards.py mississauga                      DRY RUN: shows each card and where it would go
    python restore_merged_cards.py mississauga --apply --limit 1    moves ONE card, to check it in GHL
    python restore_merged_cards.py mississauga --apply              moves them all

Why: the merge kept the WEBSITE contact's card (in a lead column) and deleted the clinic's card (in Existing Patient /
Appointment Booked / Treatment Started). The deleted card can't be read back, so its column is rebuilt with the
sync's own rule, from what the sync knows about the patient (contact_map.json):
  * "existing" patient (the clinic had them before GHL) -> Existing Patient, "Existing Patient" box ticked, $0
  * "new" patient (became a patient through GHL)         -> Treatment Started if the card has a value, else
                                                            Appointment Booked
Only a card that sits in a LEAD column (left of Appointment Booked) is moved; any other card is left as it is.
Nothing is deleted. Only ids are printed, no names.
"""
import json
import os
import subprocess
import sys
import time
from collections import Counter

MERGED = ["h0CFyxdENavB9VpG7880", "IApNwdaqIJuoOIV06HLY", "Q0RLo5lsCoU4fTJVA8wB", "1ryOJGmTqVrAw0Wal2oo",
          "Emkm7dqeKXF9vugpSnSc", "v9UvMmBJ0TbSAA4tyhiS", "NbYPY4tCLtlnnREyXO2T", "rCscZZibeVnaTDL1RFF5",
          "80hT6KO4jLV4G3O9t7nq", "Q4BS4pnYCVcfouNWnKic", "UL5N3rjftf96RKRSyoIg", "0uZNv4XkGzBJvxKmKYO0",
          "apnClOVafyocqOhjJDd2", "Q1DbCwjrKKCT0piGCW1D", "ruZBatxY97WwJgOItBWw", "LnBMdCrAIcUMFJMLdvyf",
          "PqRV5vimIFU8l1G5ZV9Y"]

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
APPLY = "--apply" in sys.argv
LIMIT = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0

if os.environ.get("RESTORE_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/restore_data")
    env["RESTORE_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
from ghl_client import GHLClient

g = GHLClient()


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


def stage_names():
    r = call("GET", f"{g.base_url}/opportunities/pipelines", params={"locationId": config.GHL_LOCATION_ID})
    for p in (r.json().get("pipelines") or []) if r is not None and r.status_code < 400 else []:
        if p.get("id") == config.GHL_PIPELINE_ID:
            return [(s["id"], s.get("name", "?")) for s in p.get("stages") or []]
    return []


def existing_box():
    r = call("GET", f"{g.base_url}/locations/{config.GHL_LOCATION_ID}/customFields", params={"model": "opportunity"})
    for f in (r.json().get("customFields") or []) if r is not None and r.status_code < 400 else []:
        if "existing patient" in str(f.get("name", "")).lower():
            return f.get("id")
    return None


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   ' + ("WRITING" if APPLY else "DRY RUN"))
    stages = stage_names()
    order = [s for s, _ in stages]
    name = dict(stages)
    S_BOOKED = config.GHL_STAGE_ID_NEW_APPOINTMENT
    S_TREAT = getattr(config, "GHL_STAGE_ID_TREATMENT_STARTED", "")
    S_EXIST = config.GHL_STAGE_ID_EXISTING_PATIENT
    if not (order and S_BOOKED in order and S_EXIST and S_TREAT):
        print("Couldn't read the pipeline's columns / this clinic's stage settings. Stopped."); return 1
    box = existing_box()
    label = getattr(config, "GHL_EXISTING_PATIENT_LABEL", "Existing Patient")
    cm = json.load(open(f"/var/data/{CID}/contact_map.json"))

    todo, t = [], Counter()
    for cid in MERGED:
        r = call("GET", f"{g.base_url}/opportunities/search",
                 params={"location_id": config.GHL_LOCATION_ID, "contact_id": cid, "pipeline_id": config.GHL_PIPELINE_ID})
        cards = (r.json().get("opportunities") or []) if r is not None and r.status_code < 400 else []
        if not cards:
            t["no card in this pipeline: left"] += 1
            print(f"  {cid}: no card in this pipeline"); continue
        c = cards[0]
        cur = c.get("pipelineStageId")
        status = (cm.get(cid) or {}).get("status") or "?"
        if cur not in order or order.index(cur) >= order.index(S_BOOKED):
            t["card not in a lead column: left"] += 1
            print(f"  {cid}: card {c['id']} in {name.get(cur, '?')} -> left ({status})"); continue
        value = float(c.get("monetaryValue") or 0)
        if status == "existing":
            target = S_EXIST
        elif status == "new":
            target = S_TREAT if value > 0 else S_BOOKED
        else:
            t["the sync doesn't know this patient's status: left"] += 1
            print(f"  {cid}: card {c['id']} in {name.get(cur, '?')} -> left (status unknown)"); continue
        t[f"to move to {name.get(target, '?')}"] += 1
        print(f"  {cid}: card {c['id']} in {name.get(cur, '?')} -> {name.get(target, '?')} ({status}, value {value:g})")
        todo.append((c["id"], target, status))
    print()
    for k, n in t.most_common():
        print(f"  {n:3}  {k}")
    if LIMIT:
        todo = todo[:LIMIT]
    if not APPLY:
        print(f"\nWould move {len(todo)} card(s). Nothing was changed. Add --apply to do it.")
        return 0
    ok = 0
    for oid, target, status in todo:
        body = {"pipelineId": config.GHL_PIPELINE_ID, "pipelineStageId": target}
        if target == S_EXIST:
            body["monetaryValue"] = 0
            if box:
                body["customFields"] = [{"id": box, "field_value": [label]}]
        r = call("PUT", f"{g.base_url}/opportunities/{oid}", json=body)
        if r is not None and r.status_code < 400:
            ok += 1
        else:
            print(f"  card {oid}: not moved ({getattr(r, 'status_code', '?')} {(getattr(r, 'text', '') or '')[:150]})")
    print(f"\nMoved {ok} card(s).")
    if LIMIT and ok:
        print(f"Check card {todo[0][0]} in GHL, then run again without --limit.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
