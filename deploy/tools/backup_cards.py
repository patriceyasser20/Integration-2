"""BACKUP every card (opportunity) of the pipeline before an import, and put them back from it if needed. Render Shell.

    python tools/backup_cards.py mississauga                                  saves a backup (changes nothing in GHL)
    python tools/backup_cards.py mississauga --list                           lists the backups on the disk
    python tools/backup_cards.py mississauga --restore FILE                   DRY RUN: what would be put back
    python tools/backup_cards.py mississauga --restore FILE --apply --limit 1 puts ONE card back, to check it
    python tools/backup_cards.py mississauga --restore FILE --apply           puts every changed card back
    add --delete-new to ALSO delete the cards created after the backup (the import's new cards)

What is saved, per card: its column, status (open / won / lost / abandoned), value, name, contact, source, and the
two fields the imports write: "Opportunity Creation Date (Custom)" and the "Existing Patient" box. The backup is a
file on Render's disk: /var/data/<clinic>/backups/cards_<date>_<time>.json (it holds patient names: it stays on the
server, never put it in git or chat).

Restore puts back, on every card that still exists, whatever of those differs from the backup. It can't bring back a
card that was DELETED (GHL has no undelete), and it doesn't touch contacts (the contacts an import created are listed
by their "oryx import" tag in GHL). Only counts and ids are printed, no names.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import json
import os
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timezone

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
APPLY = "--apply" in sys.argv
LIMIT = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0
RESTORE = sys.argv[sys.argv.index("--restore") + 1] if "--restore" in sys.argv else ""
DELETE_NEW = "--delete-new" in sys.argv

if os.environ.get("BACKUP_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/backup_data")
    env["BACKUP_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
from ghl_client import GHLClient

g = GHLClient()
FOLDER = f"/var/data/{CID}/backups"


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


def all_cards():
    out, seen, page, extra = [], set(), 1, {}
    while True:
        params = {"location_id": config.GHL_LOCATION_ID, "pipeline_id": config.GHL_PIPELINE_ID, "limit": 100,
                  "status": "all"}
        params.update(extra or {"page": page})
        r = call("GET", f"{g.base_url}/opportunities/search", params=params)
        if r is None or r.status_code >= 400:
            raise SystemExit(f"Couldn't read the cards (HTTP {getattr(r, 'status_code', '?')}). Stopped, nothing saved.")
        data = r.json()
        rows = data.get("opportunities") or []
        new = [o for o in rows if o.get("id") not in seen]
        seen.update(o.get("id") for o in new)
        out += new
        if len(rows) < 100 or not new:
            return out
        meta = data.get("meta") or {}
        if meta.get("startAfterId"):
            extra = {"startAfter": meta.get("startAfter"), "startAfterId": meta["startAfterId"]}
        else:
            page += 1
        if len(out) % 1000 < 100:
            print(f"  ... {len(out)} cards read")


def tracked_fields():
    """(card date field id, Existing Patient box id) from the location's opportunity fields."""
    r = call("GET", f"{g.base_url}/locations/{config.GHL_LOCATION_ID}/customFields", params={"model": "opportunity"})
    date_id = box_id = ""
    for f in (r.json().get("customFields") or []) if r is not None and r.status_code < 400 else []:
        name = str(f.get("name", "")).lower()
        if "creation date" in name and not date_id:
            date_id = f.get("id")
        elif "existing patient" in name and not box_id:
            box_id = f.get("id")
    return date_id, box_id


def value_of(card, fid):
    for f in card.get("customFields") or []:
        if f.get("id") == fid:
            for k in ("fieldValueDate", "fieldValueArray", "fieldValueString", "fieldValue", "value"):
                if f.get(k) not in (None, "", []):
                    return f[k]
    return None


def snapshot(card, date_id, box_id):
    return {"id": card.get("id"), "name": card.get("name"), "contactId": card.get("contactId"),
            "stage": card.get("pipelineStageId"), "status": card.get("status"),
            "value": float(card.get("monetaryValue") or 0), "source": card.get("source"),
            "createdAt": card.get("createdAt"),
            "card_date": value_of(card, date_id) if date_id else None,
            "box": value_of(card, box_id) if box_id else None}


def norm_day(v):
    if v in (None, "", []):
        return ""
    if isinstance(v, (int, float)):           # milliseconds
        return datetime.fromtimestamp(v / 1000, timezone.utc).strftime("%Y-%m-%d")
    return str(v)[:10]


def norm_box(v):
    return bool(v not in (None, "", [], False))


def backup():
    date_id, box_id = tracked_fields()
    print("Reading every card of the pipeline ...")
    cards = all_cards()
    snap = {"clinic": CID, "location": config.GHL_LOCATION_ID, "pipeline": config.GHL_PIPELINE_ID,
            "taken_at": datetime.now(timezone.utc).isoformat(), "card_date_field": date_id, "box_field": box_id,
            "cards": [snapshot(c, date_id, box_id) for c in cards]}
    os.makedirs(FOLDER, exist_ok=True)
    path = f"{FOLDER}/cards_{datetime.now():%Y-%m-%d_%H%M}.json"
    tmp = path + ".tmp"
    json.dump(snap, open(tmp, "w"))
    os.replace(tmp, path)
    check = json.load(open(path))
    by_stage = Counter(c["stage"] for c in check["cards"])
    by_status = Counter(c["status"] for c in check["cards"])
    print(f"\nSaved {len(check['cards'])} card(s) to {path}")
    print("  by status: " + ", ".join(f"{k} {n}" for k, n in by_status.most_common()))
    print(f"  in {len(by_stage)} column(s); total value {sum(c['value'] for c in check['cards']):,.2f}")
    print(f"  fields saved too: card date {'yes' if date_id else 'NOT FOUND'}, Existing Patient box "
          f"{'yes' if box_id else 'NOT FOUND'}")
    print("\nTo put the cards back later:  python tools/backup_cards.py " + CID + " --restore " + path)
    return 0


def restore():
    snap = json.load(open(RESTORE))
    if snap.get("location") != config.GHL_LOCATION_ID or snap.get("pipeline") != config.GHL_PIPELINE_ID:
        print("This backup is of another clinic / pipeline. Stopped."); return 1
    date_id, box_id = snap.get("card_date_field"), snap.get("box_field")
    print(f"Backup of {snap['taken_at'][:16]} UTC: {len(snap['cards'])} card(s). Reading the cards as they are now ...")
    now = {c["id"]: c for c in all_cards()}
    todo, t = [], Counter()
    for old in snap["cards"]:
        cur = now.get(old["id"])
        if not cur:
            t["deleted since the backup (can't be brought back)"] += 1; continue
        body, what = {}, []
        if cur.get("pipelineStageId") != old["stage"]:
            body["pipelineId"], body["pipelineStageId"] = config.GHL_PIPELINE_ID, old["stage"]; what.append("column")
        if cur.get("status") != old["status"] and old["status"]:
            body["status"] = old["status"]; what.append("status")
        if round(float(cur.get("monetaryValue") or 0), 2) != round(old["value"], 2):
            body["monetaryValue"] = old["value"]; what.append("value")
        cf = []
        if date_id and norm_day(value_of(cur, date_id)) != norm_day(old["card_date"]):
            cf.append({"id": date_id, "field_value": norm_day(old["card_date"])}); what.append("card date")
        if box_id and norm_box(value_of(cur, box_id)) != norm_box(old["box"]):
            cf.append({"id": box_id, "field_value": old["box"] if norm_box(old["box"]) else []}); what.append("box")
        if cf:
            body["customFields"] = cf
        if not body:
            t["unchanged"] += 1; continue
        t["to put back: " + ", ".join(what)] += 1
        todo.append((old["id"], body))
    kept = {c["id"] for c in snap["cards"]}
    newer = [c for c in now.values() if c["id"] not in kept and str(c.get("createdAt") or "") > snap["taken_at"][:19]]
    for k, n in t.most_common():
        print(f"  {n:5}  {k}")
    print(f"  {len(newer)} card(s) created after the backup" + (" -> will be DELETED" if DELETE_NEW else
                                                                  " (left; add --delete-new to delete them)"))
    if LIMIT:
        todo, newer = todo[:LIMIT], newer[:LIMIT]
    if not APPLY:
        print(f"\nWould put back {len(todo)} card(s)" + (f" and delete {len(newer)}" if DELETE_NEW else "")
              + ". Nothing was changed. Add --apply to do it.")
        return 0
    ok = bad = 0
    for i, (oid, body) in enumerate(todo, 1):
        r = call("PUT", f"{g.base_url}/opportunities/{oid}", json=body)
        if r is not None and r.status_code < 400:
            ok += 1
        else:
            bad += 1
            if bad <= 10:
                print(f"  card {oid}: not put back ({getattr(r, 'status_code', '?')} {(getattr(r, 'text', '') or '')[:120]})")
        if i % 250 == 0:
            print(f"  ... {i}/{len(todo)}")
    gone = 0
    if DELETE_NEW:
        for c in newer:
            r = call("DELETE", f"{g.base_url}/opportunities/{c['id']}")
            gone += 1 if r is not None and r.status_code < 400 else 0
    print(f"\nPut back {ok} card(s), {bad} failed" + (f"; deleted {gone} new card(s)" if DELETE_NEW else "") + ".")
    if LIMIT and ok:
        print(f"Check card {todo[0][0]} in GHL, then run again without --limit.")
    return 0 if not bad else 1


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   pipeline {config.GHL_PIPELINE_ID}   '
          + ("RESTORE " + ("WRITING" if APPLY else "DRY RUN") if RESTORE else "LIST" if "--list" in sys.argv
             else "BACKUP"))
    if "--list" in sys.argv:
        for f in sorted(os.listdir(FOLDER)) if os.path.isdir(FOLDER) else []:
            print(f"  {FOLDER}/{f}   ({os.path.getsize(f'{FOLDER}/{f}') // 1024} KB)")
        return 0
    return restore() if RESTORE else backup()


if __name__ == "__main__":
    sys.exit(main())
