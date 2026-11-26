"""One-time backfill of "custom creation date" (the opportunity field named "... Creation Date ...") on cards that
came from our import. Run on the Render Shell.

    python fill_creation_date.py mississauga                      DRY RUN, nothing is changed
    python fill_creation_date.py mississauga --apply --limit 1    writes ONE card, to check it in GHL
    python fill_creation_date.py mississauga --apply              writes them all
    python fill_creation_date.py mississauga --tag "oryx import"      ONLY the cards whose contact has this tag (the
                                                                       contacts imported from Oryx): each gets its
                                                                       patient's first appointment. Add --apply to write.
    python fill_creation_date.py mississauga --apply --clear-leads     also EMPTIES the field on cards of leads who
                                                                       became patients (the field isn't used for them)
    python fill_creation_date.py mississauga --apply --clear-leads --clear-unlinked
                                                                       ... and on cards not linked to any patient

Why: a card our import made shows the IMPORT day as "Created on", which is wrong for reporting. Its real start is
the patient's FIRST appointment at the clinic. A card a lead made in GHL (form, call, ad) is already dated right.

The rule, per card in the pipeline:
  * its contact isn't linked to a patient (contact_map.json)          -> a GHL-only lead: left alone
  * the patient's first appointment is BEFORE the card was created    -> our import: the field gets that day
  * the first appointment is on/after the day the card was created    -> a lead who became a patient: left alone
First appointment:
  * Open Dental: the patient's "First Visit" date (DateFirstVisit);
  * Oryx: the earliest appointment in Oryx's appointments report that wasn't cancelled / no show; if Oryx has no
    appointment for them at all, the day the patient was created in Oryx.
The field is only written when it is empty or holds another day; the counts say which.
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
LIMIT = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0
TAG = sys.argv[sys.argv.index("--tag") + 1].strip().lower() if "--tag" in sys.argv else ""
CLEAR_LEADS = "--clear-leads" in sys.argv          # empty the field on cards of leads who became patients
CLEAR_UNLINKED = "--clear-unlinked" in sys.argv    # ... and on cards not linked to any patient

if os.environ.get("CDATE_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/cdate_data")
    env["CDATE_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
import pms
from ghl_client import GHLClient

g = GHLClient()
LABEL = pms.capabilities().label
EMPTY = ("", "0001-01-01", "0000-00-00", "None", "null")


def tz():
    name = getattr(config, "GHL_TIMEZONE", "") or os.environ.get("GHL_TIMEZONE", "")
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return timezone.utc


TZ = tz()


def call(method, url, **kw):
    r = None
    for attempt in range(6):
        r = requests.request(method, url, headers=g.headers, timeout=45, **kw)
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(8 * (attempt + 1)); continue
        time.sleep(0.12)
        return r
    return r


def all_cards():
    out, seen, page, after, after_id = [], set(), 1, None, None
    while True:
        params = {"location_id": config.GHL_LOCATION_ID, "pipeline_id": config.GHL_PIPELINE_ID, "limit": 100}
        if after_id:
            params.update(startAfter=after, startAfterId=after_id)
        else:
            params["page"] = page
        r = call("GET", f"{g.base_url}/opportunities/search", params=params)
        if r.status_code >= 400:
            print(f"  couldn't list cards: HTTP {r.status_code} {r.text[:200]}"); break
        data = r.json()
        rows = data.get("opportunities") or []
        new = [o for o in rows if o.get("id") not in seen]
        seen.update(o["id"] for o in new)
        out += new
        if len(rows) < 100 or not new:
            break
        meta = data.get("meta") or {}
        if meta.get("startAfterId"):
            after, after_id = meta.get("startAfter"), meta.get("startAfterId")
        else:
            page += 1
    return out


def field_id():
    defs = g.get_custom_field_defs("opportunity")
    want = str(getattr(config, "GHL_CUSTOM_FIELD_CREATION_DATE", "") or "").split(".", 1)[-1].strip()
    if want:
        return (defs.get(want) or {}).get("id")
    for f in defs.values():
        if "creation date" in str(f.get("name", "")).lower():
            return f.get("id")
    return None


def field_day(card, fid):
    """The field's current day, "" when empty. GHL keeps a date field as midnight UTC: read it in UTC."""
    for f in card.get("customFields") or []:
        if f.get("id") != fid:
            continue
        for k in ("fieldValueDate", "fieldValue", "value", "fieldValueString"):
            v = f.get(k)
            if v in (None, "", []):
                continue
            if isinstance(v, (int, float)) or str(v).isdigit():
                return datetime.fromtimestamp(int(v) / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
            m = re.match(r"\d{4}-\d{2}-\d{2}", str(v).strip())
            return m.group(0) if m else ""
    return ""


def card_day(card):
    raw = card.get("createdAt") or card.get("dateAdded") or ""
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(TZ).strftime("%Y-%m-%d")


# ── first appointment per patient ──────────────────────────────────

def firsts_opendental(od, pats):
    out = {}
    for i, p in enumerate(sorted(pats), 1):
        if i % 100 == 0:
            print(f"    ... {i}/{len(pats)} patients read")
        for attempt in range(4):
            try:
                rec = od.get_patient(p)
                break
            except Exception:
                time.sleep(4 * (attempt + 1)); rec = None
        rec = rec[0] if isinstance(rec, list) and rec else (rec or {})
        for k in ("DateFirstVisit", "dateFirstVisit"):
            v = str(rec.get(k) or "")[:10]
            if v and v not in EMPTY:
                out[p] = v
                break
    return out


def firsts_oryx(od, pats):
    """Earliest real appointment per patient, read year by year from Oryx's appointments report."""
    from pms.oryx import client as oc
    out, start = {}, int(str(getattr(config, "ORYX_PATIENTS_SINCE", "2000-01-01"))[:4])
    this_year = datetime.now().year
    for year in range(start, this_year + 1):
        rows, page = [], 1
        while True:
            try:
                got = oc._rows(od._get(f"/api/dso/v2/report/appointments/{year}-01-01/{year}-12-31",
                                       {"json": "true", "page": page}))
            except Exception as e:
                print(f"    {year}: couldn't read ({str(e)[:120]})"); got = []
            rows += got
            if len(got) < 100000:
                break
            page += 1
        n = 0
        for r in rows:
            if not isinstance(r, dict):
                continue
            r = oc._flatten(r)
            pid = oc._pick(r, "patient")
            if pid is None or str(pid) not in pats or oc._status(oc._pick(r, "status")) in ("Broken", "UnschedList"):
                continue
            d = oc._part(r.get("date"), "year", "month", "day")
            day = f"{d[0]:04d}-{d[1]:02d}-{d[2]:02d}" if d else None
            if day and (str(pid) not in out or day < out[str(pid)]):
                out[str(pid)] = day
                n += 1
        if rows:
            print(f"    {year}: {len(rows)} appointment(s) read")
    # no appointment at all in Oryx: the day the patient was created there
    missing = pats - set(out)
    if missing:
        try:
            for r in oc._rows(od._get(f"/api/dso/v1/report/patients/{getattr(config, 'ORYX_PATIENTS_SINCE', '2000-01-01')}",
                                      {"json": "true"})):
                r = oc._flatten(r) if isinstance(r, dict) else {}
                pid = str(oc._pick(r, "patient") or oc._pick(r, "id") or "")
                created = str(r.get("created") or "")[:10]
                if pid in missing and re.match(r"\d{4}-\d{2}-\d{2}", created):
                    out[pid] = created
        except Exception as e:
            print(f"    couldn't read the patients report ({str(e)[:120]})")
    return out


def main():
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   {LABEL}   time zone {TZ}   '
          + ("WRITING" if APPLY else "DRY RUN"))
    fid = field_id()
    if not fid:
        print('No opportunity field with "creation date" in its name here. Nothing to do.')
        return 0
    print(f"Field id {fid}")
    cm = json.load(open(f"/var/data/{CID}/contact_map.json"))
    pat_of = {cid: str(v["pat_num"]) for cid, v in cm.items() if isinstance(v, dict) and v.get("pat_num")}
    cards = all_cards()
    print(f"{len(cards)} card(s) in the pipeline, {len(pat_of)} contact(s) linked to a patient.")
    if TAG:
        return run_tag(fid, cards, pat_of)

    linked = [(c, pat_of[c.get("contactId") or (c.get("contact") or {}).get("id")]) for c in cards
              if (c.get("contactId") or (c.get("contact") or {}).get("id")) in pat_of]
    pats = {p for _, p in linked}
    print(f"{len(linked)} card(s) belong to a linked patient. Finding {len(pats)} patient(s)' first appointment ...")
    od = pms.make_client()
    first = firsts_oryx(od, pats) if hasattr(od, "_refresh_directory") else firsts_opendental(od, pats)

    tally, todo, other, leadfix = Counter(), [], [], []
    tally["GHL-only lead (not linked): left alone"] = len(cards) - len(linked)
    for c, p in linked:
        made, fv, have = card_day(c), first.get(p), field_day(c, fid)
        if not fv or not made:
            tally["no first appointment found: left alone"] += 1
        elif fv >= made:
            tally["lead who became a patient (first visit on/after the card): left alone"] += 1
            if have:
                leadfix.append((c["id"], have, made))
        elif have == fv:
            tally["already right"] += 1
        else:
            tally["empty -> will be filled" if not have else "holds another day -> will be corrected"] += 1
            todo.append((c["id"], fv))
            if have:
                other.append((c["id"], have, fv, made))
    for k, n in tally.most_common():
        print(f"  {n:5}  {k}")

    # Cards NOT linked to a patient, by the day they were created: a day with very many is a bulk import
    ids_linked = {c["id"] for c, _ in linked}
    unlinked = []
    for c in cards:
        if c["id"] in ids_linked:
            continue
        have = field_day(c, fid)
        if have:
            unlinked.append((c["id"], have, card_day(c)))
    for label, rows, flag, on in (("cards of LEADS who became patients", leadfix, "--clear-leads", CLEAR_LEADS),
                                  ("cards NOT linked to any patient", unlinked, "--clear-unlinked", CLEAR_UNLINKED)):
        if not rows:
            continue
        print(f"\n  {label} that have a day in the field: {len(rows)}")
        for oid, h, made in rows[:6]:
            print(f"    {oid}   has {h}   card created {made}")
        if on:
            todo += [(oid, None) for oid, h, made in rows]
            print(f"  {flag}: the field will be EMPTIED on these.")
        else:
            print(f"  Left alone. Add {flag} to empty the field on them.")

    if other:
        seen = Counter(h for _, h, _, _ in other)
        print(f"\n  Cards that will be CORRECTED: their current value, most common first: "
              + ", ".join(f"{d} ({n})" for d, n in seen.most_common(8)))
        print("  A few of them (card, has now, first appointment, card created):")
        for oid, h, fv, made in other[:8]:
            print(f"    {oid}   has {h}   first appointment {fv}   card created {made}")
    years = Counter(d[:4] for _, d in todo if d)
    if years:
        print("  first appointment of the cards to write, by year: "
              + ", ".join(f"{y}: {n}" for y, n in sorted(years.items())))

    return write_all(fid, todo)


def write_all(fid, todo):
    if LIMIT:
        todo = todo[:LIMIT]
    if not APPLY:
        print(f"\nWould write {len(todo)} card(s). Nothing was changed. Add --apply to write.")
        return 0
    ok = failed = 0
    for i, (oid, day) in enumerate(todo, 1):
        r = call("PUT", f"{g.base_url}/opportunities/{oid}",
                 json={"customFields": [{"id": fid, "field_value": day if day else ""}]})
        if r is not None and r.status_code < 400:
            ok += 1
        else:
            failed += 1
            print(f"  FAILED {oid}: {getattr(r, 'status_code', '?')} {(getattr(r, 'text', '') or '')[:200]}")
        if i % 100 == 0:
            print(f"  ... {i}/{len(todo)}")
    print(f"\nWrote {ok} card(s), {failed} failed.")
    if LIMIT and ok:
        print(f"Open card {todo[0][0]} in GHL: the field should show {todo[0][1] or 'nothing (empty)'}. "
              f"Then run again without --limit.")
    return 0 if not failed else 1


# ── --tag: the contacts imported from the practice system ───────────

def digits(v):
    d = "".join(ch for ch in str(v or "") if ch.isdigit())
    return d[-10:]


def squash(v):
    return "".join(ch for ch in str(v or "").lower() if ch.isalpha())


def contact_of(card, cache):
    """The card's contact with its tags, phone and email (from the card when GHL includes it, else looked up)."""
    c = card.get("contact") or {}
    cid = card.get("contactId") or c.get("id")
    if c.get("tags") is not None and (c.get("email") or c.get("phone") or c.get("name")):
        return cid, c
    if cid not in cache:
        try:
            cache[cid] = g.get_contact(cid) or {}
        except Exception:
            cache[cid] = {}
        time.sleep(0.12)
    return cid, cache[cid]


def run_tag(fid, cards, pat_of):
    od = pms.make_client()
    cache, tagged = {}, []
    print(f'Looking for cards whose contact has the tag "{TAG}" ...')
    for i, card in enumerate(cards, 1):
        if i % 500 == 0:
            print(f"    ... {i}/{len(cards)} cards looked at")
        cid, c = contact_of(card, cache)
        if TAG in [str(t).strip().lower() for t in (c.get("tags") or [])]:
            tagged.append((card, cid, c))
    print(f"{len(tagged)} card(s) have a contact tagged \"{TAG}\".")
    if not tagged:
        return 0

    # Which patient is each contact? The sync's own link first, else the practice system's patient list:
    # same email or same phone, AND the same name (a family shares phones and emails).
    by_email, by_phone = {}, {}
    if hasattr(od, "_refresh_directory"):
        od._refresh_directory(force=True)
        for pid, p in od._directory.items():
            if p.get("Email"):
                by_email.setdefault(p["Email"].strip().lower(), []).append(pid)
            for ph in (p.get("WirelessPhone"), p.get("HmPhone")):
                if digits(ph):
                    by_phone.setdefault(digits(ph), []).append(pid)
        names = {pid: squash(p.get("FName")) + squash(p.get("LName")) for pid, p in od._directory.items()}
    else:
        names = {}
    tally, pick = Counter(), []
    for card, cid, c in tagged:
        if cid in pat_of:
            pick.append((card, pat_of[cid])); tally["linked by the sync"] += 1; continue
        cands = set(by_email.get(str(c.get("email") or "").strip().lower(), [])) | set(by_phone.get(digits(c.get("phone")), []))
        full = squash(c.get("firstName")) + squash(c.get("lastName")) or squash(c.get("name") or c.get("contactName"))
        same = [p for p in cands if names.get(p) and names[p] == full]
        if len(same) == 1:
            pick.append((card, same[0])); tally["found in the patient list (email/phone + name)"] += 1
        elif len(cands) == 1 and not full:
            pick.append((card, next(iter(cands)))); tally["found in the patient list (email/phone, contact has no name)"] += 1
        else:
            tally["NOT found as a patient (left alone)" if not same else "several patients match (left alone)"] += 1
    for k, n in tally.most_common():
        print(f"  {n:5}  {k}")

    pats = {p for _, p in pick}
    print(f"Finding {len(pats)} patient(s)' first appointment ...")
    first = firsts_oryx(od, pats) if hasattr(od, "_refresh_directory") else firsts_opendental(od, pats)
    todo, t2, odd = [], Counter(), []
    for card, p in pick:
        fv, have, made = first.get(p), field_day(card, fid), card_day(card)
        if not fv:
            t2["no appointment found (left alone)"] += 1
        elif have == fv:
            t2["already right"] += 1
        else:
            t2["empty -> will be filled" if not have else "holds another day -> will be corrected"] += 1
            todo.append((card["id"], fv))
            if made and fv > made:
                odd.append((card["id"], fv, made))
    print()
    for k, n in t2.most_common():
        print(f"  {n:5}  {k}")
    years = Counter(d[:4] for _, d in todo)
    if years:
        print("  first appointment of the cards to write, by year: "
              + ", ".join(f"{y}: {n}" for y, n in sorted(years.items())))
    if odd:
        print(f"  note: {len(odd)} of them had their first appointment AFTER the card was made, e.g. "
              + ", ".join(f"{o} ({fv}, card {m})" for o, fv, m in odd[:3]))
    return write_all(fid, todo)

if __name__ == "__main__":
    sys.exit(main())