"""Delete the contacts the contacts import created for Oryx records that are NOT patients: records the clinic
deactivated as a "Duplicate", and "(non-patient)" insurance subscribers / payers. Render Shell.

    python cleanup_nonpatients.py mississauga                      DRY RUN: counts + ids
    python cleanup_nonpatients.py mississauga --apply --limit 1    deletes ONE, to check
    python cleanup_nonpatients.py mississauga --apply              deletes them all

Only contacts the import CREATED (oryx_contacts_done.json, created in the last 7 days) without a card and not linked
by the sync are deleted. A call lead the import only NAMED after such a record is listed, never deleted. Only ids
are printed, no names.
"""
import json
import os
import subprocess
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
APPLY = "--apply" in sys.argv
LIMIT = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0

if os.environ.get("NONPAT_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/nonpat_data")
    env["NONPAT_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
import pms
from pms.oryx import client as oc
from ghl_client import GHLClient


NICK = [{"cindy", "cynthia"}, {"bob", "robert", "rob", "bobby"}, {"bill", "william", "will", "billy"},
        {"liz", "elizabeth", "beth", "lizzy", "betty", "eliza"}, {"kate", "katherine", "catherine", "kathy", "katie"},
        {"mike", "michael"}, {"jim", "james", "jimmy"}, {"joe", "joseph"}, {"tom", "thomas"}, {"dave", "david"},
        {"dan", "daniel", "danny"}, {"chris", "christopher", "christine", "christina"}, {"sam", "samuel", "samantha"},
        {"alex", "alexander", "alexandra"}, {"tony", "anthony"}, {"rick", "richard", "dick"}, {"ted", "edward", "ed"},
        {"peggy", "margaret", "maggie", "meg"}, {"sue", "susan", "suzanne"}, {"jen", "jennifer", "jenny"},
        {"pat", "patricia", "patrick"}, {"steve", "steven", "stephen"}, {"nick", "nicholas"}, {"matt", "matthew"},
        {"andy", "andrew"}, {"ben", "benjamin"}, {"greg", "gregory"}, {"ron", "ronald"}, {"don", "donald"}]


def same_first(a, b):
    a, b = str(a or "").strip().lower(), str(b or "").strip().lower()
    if not a or not b:
        return False
    if a == b or (min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a))):
        return True
    return any(a in grp and b in grp for grp in NICK)


def not_a_patient(f):
    """The same rule as import_oryx_contacts.py: a record deactivated as a "Duplicate", or a "(non-patient)"
    insurance subscriber / payer (isSubscriber, and no birth date)."""
    if str(f.get("reason") or "").strip().lower() == "duplicate":
        return "deactivated in Oryx as a duplicate"
    # insurance subscribers / payers ("(non-patient)") ARE imported: the clinic keeps them as contacts
    return ""

g = GHLClient()
DONE_FILE = f"/var/data/{CID}/oryx_contacts_done.json"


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


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   ' + ("WRITING" if APPLY else "DRY RUN"))
    od = pms.make_client()
    od._send = lambda method, path, **kw: oc.requests.request(method, od.base + path, timeout=300, **kw)
    rows = oc._rows(od._get(f"/api/dso/v1/report/patients/{getattr(config, 'ORYX_PATIENTS_SINCE', '2000-01-01')}",
                            {"json": "true"}))
    bad, details, names = {}, {}, {}
    for r in rows:
        if isinstance(r, dict):
            f = oc._flatten(r)
            pid = oc._pick(f, "patient") or oc._pick(f, "id")
            if pid is None:
                continue
            why = not_a_patient(f)
            if why:
                bad[str(pid)] = why
            ph = "".join(ch for ch in str(f.get("mobilePhone") or f.get("cellPhone") or f.get("homePhone")
                                           or f.get("workPhone") or "") if ch.isdigit())[-10:]
            em = str(oc._pick(f, "email") or "").strip().lower()
            details[str(pid)] = (ph, em)
            names[str(pid)] = (str(oc._pick(f, "first") or "").strip(), str(oc._pick(f, "last") or "").strip())
    print(f"{len(bad)} Oryx record(s) that are not patients: " +
          ", ".join(f"{n} {k}" for k, n in Counter(bad.values()).most_common()))
    done = json.load(open(DONE_FILE))
    cm = json.load(open(f"/var/data/{CID}/contact_map.json"))
    since = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()[:19]

    todo, t = [], Counter()
    for pat, cid in list(done.items()):
        if pat not in bad:
            continue
        r = call("GET", f"{g.base_url}/contacts/{cid}")
        c = (r.json().get("contact") or {}) if r is not None and r.status_code < 400 else {}
        if not c:
            t["contact already gone"] += 1; done.pop(pat, None); continue
        if str(c.get("dateAdded") or "")[:19] < since:
            t["an older call lead the import only NAMED after it: kept (check by hand)"] += 1
            print(f"    check by hand: contact {cid} was named after Oryx {pat} ({bad[pat]})"); continue
        if cid in cm:
            t["linked by the sync: kept"] += 1; continue
        r2 = call("GET", f"{g.base_url}/opportunities/search",
                  params={"location_id": config.GHL_LOCATION_ID, "contact_id": cid})
        cards = (r2.json().get("opportunities") or []) if r2 is not None and r2.status_code < 400 else None
        if cards is None or cards:
            t["has a card (or couldn't check): kept"] += 1; continue
        t[f"to delete: {bad[pat]}"] += 1
        todo.append((pat, cid))
    for k, n in t.most_common():
        print(f"  {n:5}  {k}")
    if LIMIT:
        todo = todo[:LIMIT]
    if not APPLY:
        print(f"\nWould delete {len(todo)} contact(s). Nothing was changed. Add --apply to do it.")
        return 0
    ok = 0
    for pat, cid in todo:
        r = call("DELETE", f"{g.base_url}/contacts/{cid}")
        if r is not None and r.status_code < 400:
            ok += 1
            done.pop(pat, None)
        else:
            print(f"  {cid}: not deleted ({getattr(r, 'status_code', '?')})")
    tmp = DONE_FILE + ".tmp"
    json.dump(done, open(tmp, "w"))
    os.replace(tmp, DONE_FILE)
    print(f"\nDeleted {ok} contact(s).")

    # The deleted records' phone / email is free again. It goes to ONE real patient of the family who has it in Oryx
    # and whose contact was made without it (GHL allows each phone / email once): first the patient who is the SAME
    # person as the removed record ("Cindy Abols" = non-patient "Cynthia Abols"), else the first patient record.
    # The other family members get a note saying whose contact has it now (their old note named the removed one).
    removed = [p for p, _ in todo if p not in done]
    contact_cache = {}

    def contact(cid):
        if cid not in contact_cache:
            r = call("GET", f"{g.base_url}/contacts/{cid}")
            contact_cache[cid] = (r.json().get("contact") or {}) if r is not None and r.status_code < 400 else {}
        return contact_cache[cid]

    moved = noted = 0
    for kind, idx in (("phone", 0), ("email", 1)):
        for value in sorted({details[p][idx] for p in removed if details.get(p, ("", ""))[idx]}):
            src = next(p for p in removed if details.get(p, ("", ""))[idx] == value)
            sf, sl = names.get(src, ("", ""))
            fam = [(pat, cid) for pat, cid in done.items()
                   if pat not in bad and details.get(pat, ("", ""))[idx] == value]
            if not fam:
                continue

            def rank(pc):
                f, l = names.get(pc[0], ("", ""))
                same = l.lower() == sl.lower() and same_first(f, sf)
                return (0 if same else 1, int(pc[0]) if pc[0].isdigit() else 0)
            fam.sort(key=rank)
            holder = next(((pat, cid) for pat, cid in fam if contact(cid) and not contact(cid).get(kind)), None)
            if not holder:
                continue
            put = {kind: ("+1" + value) if kind == "phone" else value}
            r = call("PUT", f"{g.base_url}/contacts/{holder[1]}", json=put)
            if r is None or r.status_code >= 400:
                continue
            moved += 1
            hname = " ".join(names.get(holder[0], ("", ""))).strip()
            call("POST", f"{g.base_url}/contacts/{holder[1]}/notes",
                 json={"body": f"The {kind} was on the contact of {sf} {sl} (an Oryx record that is not a patient / "
                               f"a duplicate), which was removed; it is on this contact now."})
            for pat, cid in fam:
                if cid != holder[1] and contact(cid) and not contact(cid).get(kind):
                    call("POST", f"{g.base_url}/contacts/{cid}/notes",
                         json={"body": f"Update: {sf} {sl}'s contact was removed (not a patient / a duplicate). "
                                       f"This {kind} is now on {hname}'s contact ({holder[1]})."})
                    noted += 1
    print(f"Gave the freed phone/email to {moved} family member contact(s); {noted} other family contact(s) got a "
          f"note saying whose contact has it now.")
    if LIMIT and ok:
        print(f"Contact {todo[0][1]} (Oryx {todo[0][0]}) is gone.")
    return 0


if __name__ == "__main__":
    sys.exit(main())