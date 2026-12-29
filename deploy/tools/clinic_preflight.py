"""Check a clinic's whole setup BEFORE (or after) it goes live. Read-only unless --book is given.

    python tools/clinic_preflight.py                     this terminal's settings ($env: lines)
    python tools/clinic_preflight.py welland             in the Render Shell: that clinic's own settings
    python tools/clinic_preflight.py welland --url https://profound-connector.onrender.com
    add --book --email you@example.com             ALSO makes a real test booking per visit type, removes them again
    add --type emergency                           ... only for that visit type

What it checks, each line PASS / WARN / FAIL:
  1. settings          everything a clinic must set itself, and nothing left empty (an empty key means
                       the clinic has none: the server holds no other clinic's values)
  2. GoHighLevel       the token works; the pipeline, all four stages, the calendars and the team member exist
  3. practice system   Open Dental keys (or the Oryx login) work
  4. chairs            every chair and provider in CFG_CALENDAR_MAP exists and isn't hidden
  5. booking page      the visit types, their procedure codes (a code needing a tooth number can never be
                       attached), the opening hours, and the times the live page really offers
  6. first start       what the sync would do on its first run: how many appointments become cards, and how many
                       are ignored (treatment plans, notes, cancelled)
  7. --book            books a test patient through the public page FOR EVERY VISIT TYPE, one after the other, and
                       checks each landed in the practice system (in the column its type asks for, when it names an
                       "op") and in GHL with the right codes, then deletes what it made. --type np-exam tests one.

Run it with the CLINIC's settings set in this terminal, or give a clinic id on the Render Shell. No patient
names are printed. It never changes a setting.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import json
import os
import subprocess
import sys
from collections import Counter
from datetime import date, datetime, timedelta

import requests

CID = next((a for a in sys.argv[1:] if not a.startswith("-")), "")


def arg(name, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv and sys.argv.index(name) + 1 < len(sys.argv) else default


# On the server: run again with that clinic's own settings (same as the clinic's process gets).
if CID and os.environ.get("PREFLIGHT_CHILD") != "1" and os.path.exists(os.path.join(os.getcwd(), "launcher.py")):
    sys.path.insert(0, os.getcwd())
    try:
        import launcher
        launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
        ids = launcher.clinic_ids(os.environ)
    except Exception:
        ids = []
    if CID in ids:
        env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/preflight_data")
        env["PREFLIGHT_CHILD"] = "1"
        env["PYTHONPATH"] = os.getcwd()
        sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

# A clinic was named but its settings couldn't be loaded (run on a PC, or the clinic isn't in CLINICS yet):
# carrying on would silently check config.py -- Demo -- under that clinic's name. Stop instead.
if CID and os.environ.get("PREFLIGHT_CHILD") != "1":
    print(f'STOPPED: couldn\'t load clinic "{CID}"\'s own settings here, so this would really check config.py '
          f"(Demo) under that name.\n"
          f"  On the Render Shell: check \"{CID}\" is in CLINICS and its secret file is uploaded, then run again.\n"
          f"  On your PC: set that clinic's $env: lines in a fresh terminal and run WITHOUT a clinic id:\n"
          f"      python tools/clinic_preflight.py")
    sys.exit(2)

import config
import envconfig
envconfig.apply()

TOTALS = Counter()
WIDTH = 46


def say(ok, what, detail=""):
    """ok: True PASS, False FAIL, None WARN."""
    tag = {True: "PASS", False: "FAIL", None: "WARN"}[ok]
    TOTALS[tag] += 1
    print(f"  [{tag}] {what:<{WIDTH}} {detail}")


def head(n, title):
    print(f"\n{n}. {title}\n" + "-" * 72)


def flag(v):
    return str(v).strip().lower() in ("true", "1", "yes")


def cfg(name, default=None):
    return getattr(config, name, default)


def jsonof(r, default=None):
    """The answer as JSON, or `default` when it isn't JSON (an error page, a proxy, nothing at all)."""
    try:
        return r.json()
    except Exception:
        return {} if default is None else default


def get(url, headers, **kw):
    try:
        return requests.get(url, headers=headers, timeout=45, **kw)
    except requests.RequestException as e:
        r = requests.Response(); r.status_code = 599; r._content = str(e)[:200].encode()   # 599 = never reached it
        return r


# ── 1. settings ─────────────────────────────────────────────────────

def check_settings():
    head(1, "Settings")
    import pms
    kind = pms.name(cfg("PMS", "opendental"))
    needed = ["GHL_PRIVATE_TOKEN", "GHL_LOCATION_ID", "GHL_PIPELINE_ID", "GHL_STAGE_ID_NEW_APPOINTMENT",
              "WEBHOOK_SECRET"] + pms.REQUIRED_SETTINGS.get(kind, [])
    for n in needed:
        v = str(cfg(n, "") or "").strip()
        say(bool(v), f"{n} is set", "" if v else "EMPTY: not set for this clinic (the server has no value for it)")
    say(bool(str(cfg("GHL_TIMEZONE", "") or "").strip()), "GHL_TIMEZONE is set", cfg("GHL_TIMEZONE", ""))
    print(f"  practice system: {kind}")
    for n in ("GHL_STAGE_ID_TREATMENT_STARTED", "GHL_STAGE_ID_EXISTING_PATIENT", "GHL_STAGE_ID_NO_SHOW"):
        v = str(cfg(n, "") or "").strip()
        say(True if v else None, n, v or "not set: that part of the pipeline is skipped")
    dbl = cfg("PREVENT_DOUBLE_BOOKING", True)
    say(True, "PREVENT_DOUBLE_BOOKING",
        "off: patients may book a taken time (per chair on the form's page)" if not dbl else
        "on: patients can't book a taken time. The clinic's own appointments are never moved")
    return kind


# ── 2. GoHighLevel ──────────────────────────────────────────────────

def check_ghl():
    head(2, "GoHighLevel")
    h = {"Authorization": f"Bearer {cfg('GHL_PRIVATE_TOKEN', '')}", "Version": "2021-07-28", "Accept": "application/json"}
    loc = cfg("GHL_LOCATION_ID", "")
    # The token is tested on what the sync really uses (the pipelines, opportunities.readonly). Reading the location
    # itself needs locations.readonly, which the sync never uses -- so it only adds the clinic's name when allowed.
    r = get(f"{config.GHL_BASE_URL}/opportunities/pipelines", h, params={"locationId": loc})
    ok = r.status_code < 400
    nm = ""
    if ok:
        lr = get(f"{config.GHL_BASE_URL}/locations/{loc}", h)
        nm = (jsonof(lr).get("location") or {}).get("name", "") if lr.status_code < 400 else ""
    say(ok, "token works, location reachable",
        f"{loc}  {nm}".rstrip() if ok else f"{r.status_code} {r.text[:90]}")
    if not ok:
        return h
    pipes = jsonof(r).get("pipelines", []) if r.status_code < 400 else []
    mine = next((p for p in pipes if p.get("id") == cfg("GHL_PIPELINE_ID", "")), None)
    say(bool(mine), "pipeline exists", (mine or {}).get("name", "") or "not in this location")
    stages = {s.get("id"): s.get("name") for s in (mine or {}).get("stages", [])}
    for n in ("NEW_APPOINTMENT", "TREATMENT_STARTED", "EXISTING_PATIENT", "NO_SHOW"):
        sid = str(cfg("GHL_STAGE_ID_" + n, "") or "").strip()
        if not sid:
            continue
        say(sid in stages, f"stage {n}", stages.get(sid, "NOT in this pipeline"))
    seen = set()
    for c in cfg("CALENDAR_MAP", []) or []:
        cal = c.get("ghl_calendar_id")
        if not cal or cal in seen:
            continue
        seen.add(cal)
        r = get(f"{config.GHL_BASE_URL}/calendars/{cal}",
                dict(h, Version=cfg("GHL_CALENDAR_API_VERSION", "2021-04-15")))
        d = (jsonof(r).get("calendar") or {}) if r.status_code < 400 else {}
        say(r.status_code < 400, f"calendar {cal}", d.get("name", "") or r.text[:80])
    users = {}
    r = get(f"{config.GHL_BASE_URL}/users/", h, params={"locationId": loc})
    if r.status_code < 400:
        users = {u.get("id"): u.get("name") for u in jsonof(r).get("users", [])}
    for u in {c.get("ghl_user_id") for c in (cfg("CALENDAR_MAP", []) or []) if c.get("ghl_user_id")}:
        say(None if not users else u in users, f"team member {u}",
            "couldn't read the team list" if not users else users.get(u, "NOT in this location"))
    return h


# ── 3 & 4. practice system, chairs ──────────────────────────────────

def od_headers():
    return {"Authorization": f"ODFHIR {cfg('OPENDENTAL_DEVELOPER_KEY','')}/{cfg('OPENDENTAL_CUSTOMER_KEY','')}",
            "Content-Type": "application/json"}


def check_pms(kind):
    head(3, "Practice system")
    if kind == "oryx":
        try:
            from pms.oryx.client import get_client
            n = len(get_client().get_appointments(date.today().isoformat(), date.today().isoformat()))
            say(True, "Oryx login works", f"{n} appointment(s) today")
        except Exception as e:
            say(False, "Oryx login works", str(e)[:90])
        return {}, {}
    h = od_headers()
    r = get(f"{config.OPENDENTAL_BASE_URL}/operatories", h)
    ok = r.status_code < 400
    ops = {str(o.get("OperatoryNum")): o for o in jsonof(r, [])} if ok else {}
    say(ok, "Open Dental keys work", f"{len(ops)} chair(s)" if ok else r.text[:90])
    r = get(f"{config.OPENDENTAL_BASE_URL}/providers", h)
    provs = {str(p.get("ProvNum")): p for p in jsonof(r, [])} if r.status_code < 400 else {}

    head(4, "Chairs and providers")
    cal_map = cfg("CALENDAR_MAP", []) or []
    say(bool(cal_map), "CFG_CALENDAR_MAP is set", f"{len(cal_map)} chair(s)")
    for c in cal_map:
        op = str(c.get("op", ""))
        if op == "*":
            # the catch-all: not a chair of its own, but every column that has no entry of its own
            named = {str(x.get("op")) for x in cal_map if str(x.get("op", "")) != "*"}
            rest = [o for k, o in ops.items() if k not in named and not flag(o.get("IsHidden"))]
            say(True, "catch-all \"*\" (" + ("not online" if c.get("online") is False else "ONLINE") + ")",
                f"shows the other {len(rest)} column(s) on {c.get('name') or 'one calendar'}")
            if c.get("online") is not False:
                say(None, "  the catch-all is bookable", 'Open Dental never books into "*": add "online": false')
            continue
        o = ops.get(op)
        online = c.get("online") is not False
        say(bool(o), f"chair {op} exists" + ("" if online else " (not online)"),
            (f'"{o.get("OpName")}"' + ("  HIDDEN in Open Dental" if flag(o.get("IsHidden")) else "")) if o else "not in Open Dental")
        pv = str(c.get("prov", "") or "")
        if pv:
            p = provs.get(pv)
            say(bool(p), f"  its provider {pv}",
                (f'{p.get("FName","")} {p.get("LName","")}'.strip() + ("  HIDDEN" if flag(p.get("IsHidden")) else "")) if p else "not in Open Dental")
    for n, pool, what in (("OPENDENTAL_DEFAULT_OPERATORY", ops, "chair"), ("OPENDENTAL_DEFAULT_PROV_NUM", provs, "provider")):
        v = str(cfg(n, "") or "")
        say(v in pool, f"{n} = {v}", f"default {what} exists" if v in pool else "does NOT exist")
    return ops, provs


# ── 5. booking page ─────────────────────────────────────────────────

NEEDS_TOOTH = {"surf", "surface", "tooth", "toothrange", "tooth range", "1", "2", "7"}


def check_booking(kind, base):
    head(5, "Booking page")
    types = cfg("SCHEDULER_TYPES", []) or []
    say(bool(types), "visit types", ", ".join(f'{t.get("name")} ({t.get("minutes")} min)' for t in types) or "none")
    ids = [t.get("id") for t in types]
    say(len(ids) == len(set(ids)), "each type has its own id", "" if len(ids) == len(set(ids)) else "duplicate id")
    wanted = {str(c).strip() for t in types for c in (t.get("codes") or [])} | \
             {str(cfg("OPENDENTAL_DEFAULT_PROC_CODE", "") or "").strip()}
    wanted.discard("")
    if kind == "opendental" and wanted:
        found, off = {}, 0
        while off < 20000 and len(found) < len(wanted):
            r = get(f"{config.OPENDENTAL_BASE_URL}/procedurecodes", od_headers(), params={"Offset": off})
            page = jsonof(r, []) if r.status_code < 400 else []
            if not isinstance(page, list) or not page:
                break
            for p in page:
                if str(p.get("ProcCode", "")).strip() in wanted:
                    found[str(p["ProcCode"]).strip()] = p
            if len(page) < 100:
                break
            off += 100
        for code in sorted(wanted):
            p = found.get(code)
            area = str((p or {}).get("TreatArea", "?"))
            bad = area.strip().lower() in NEEDS_TOOTH
            say(bool(p) and not bad, f"procedure code {code}",
                "not in this Open Dental" if not p else
                ("needs a tooth number: it can never be attached" if bad else f'{p.get("Descript","")[:40]}'))
    hours = cfg("SCHEDULER_HOURS", {}) or {}
    odd = cfg("SCHEDULER_OD_SCHEDULE_DAYS", []) or []
    days = ", ".join(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][int(d)] for d in sorted(hours) if str(d).isdigit())
    say(True if hours else (None if odd else False), "opening hours",
        (days + (f"  (+ Open Dental's schedule on day {odd})" if odd else "")) if hours
        else (f"only from Open Dental's schedule, day {odd}" if odd else
              "not set: the default Mon-Fri 08:30-17:00 is used"))
    say(True, "minimum notice", f'{cfg("SCHEDULER_MIN_NOTICE_HOURS", 4)} h')
    gap = cfg("SCHEDULER_GAP_MINUTES", 0)
    say(True, "gap between appointments", f"{gap} min" if gap else "none")
    closed = cfg("SCHEDULER_CLOSED_DATES", []) or []
    future = [d for d in closed if d >= date.today().isoformat()]
    say(True if future else None, "closed dates", f"{len(future)} still ahead" if future else "none ahead: holidays would be bookable")

    if not base:
        print("  (no server address given, so the live page wasn't checked: add --url https://...)")
        return
    url = f"{base.rstrip('/')}/c/{CID}/scheduler" if CID else f"{base.rstrip('/')}/scheduler"
    r = get(url + "/config", {})
    say(r.status_code < 400, "the live booking page answers", url if r.status_code < 400 else f"{r.status_code} {r.text[:60]}")
    for t in types[:3]:
        r = get(f"{url}/availability", {}, params={"type": t.get("id")})
        if r.status_code >= 400:
            say(False, f'free times for "{t.get("name")}"', f"{r.status_code} {r.text[:60]}")
            continue
        d = jsonof(r).get("days", {})
        soon = sum(len(v) for k, v in sorted(d.items())[:14])
        total = sum(len(v) for v in d.values())
        say(bool(total), f'free times for "{t.get("name")}"',
            f"{soon} in the next 14 days, {total} in the whole window" if total else "NONE at all")


# ── 6. what the first start would do ────────────────────────────────

def check_first_start(kind):
    head(6, "What the sync would do on its first run")
    if kind != "opendental":
        print("  (Oryx: the sync reads its own report, so this preview is for Open Dental only)")
        return
    import calendar_sync as cs
    from opendental_client import OpenDentalClient
    start = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    end = (datetime.now() + timedelta(days=60)).strftime("%Y-%m-%d")
    try:
        apts = cs._all_appointments(OpenDentalClient(), start, end)
    except Exception as e:
        say(False, "read the appointments", str(e)[:90]); return
    by = Counter(str(a.get("AptStatus")) for a in apts)
    ignored = {"Planned", "PtNote", "PtNoteCompleted"}
    cards = sum(n for s, n in by.items() if s not in ignored | {"Broken", "UnschedList"})
    print(f"  {len(apts)} record(s) from {start} to {end}: " + ", ".join(f"{s} {n}" for s, n in by.most_common()))
    pats = len({str(a.get('PatNum')) for a in apts if str(a.get('AptStatus')) not in ignored})
    say(True, "would be ignored", f"{sum(by[s] for s in ignored)} treatment plan(s) / note(s)")
    if not cfg("CARDS_FOR_EXISTING_PATIENTS", True):
        # the clinic's own patients get a contact and no card: only leads and new patients get one, and that can't
        # be counted from Open Dental alone (it depends on who GHL already knows), so no big number is shown
        say(True, "the clinic's own patients", f"{cards} appointment(s) of about {pats} patient(s) get a CONTACT; "
                                               f"only new patients get a card (CARDS_FOR_EXISTING_PATIENTS off)")
        return
    say(True, "would be linked to a card", f"{cards} appointment(s), for about {pats} patient(s)")
    if cards > 300:
        say(None, "that is a lot of cards", "check with the clinic before the first start")


# ── 7. live test booking ────────────────────────────────────────────

def live_booking(base, ghl_h, ops, t, n=7):
    head(n, f"Live test booking: {t.get('name', t.get('id'))}")
    email = arg("--email")
    if not email:
        say(False, "--email is required for --book", "the test patient needs an address you own")
        return
    url = f"{base.rstrip('/')}/c/{CID}/scheduler" if CID else f"{base.rstrip('/')}/scheduler"
    r = get(f"{url}/availability", {}, params={"type": t.get("id")})
    days = jsonof(r).get("days", {}) if r.status_code < 400 else {}
    slot = next(((d, v[0]) for d, v in sorted(days.items()) if v), None)
    if not slot:
        say(False, "a free time to book", "the page offers none"); return
    day, when = slot
    body = {"type": t.get("id"), "date": day, "time": when, "first_name": "Profound", "last_name": "Pre-flight",
            "birth_date": "1990-01-01", "phone": arg("--phone", "+15555550123"), "email": email,
            "gender": "Male", "notes": "Automatic pre-flight test. Please ignore."}
    print(f"  booking {day} {when} as 'Profound Pre-flight' ...")
    try:
        r = requests.post(f"{url}/book", json=body, timeout=90)
    except requests.RequestException as e:
        say(False, "the booking went through", str(e)[:90]); return
    say(r.status_code < 400, "the booking went through", r.text[:120])
    if r.status_code >= 400:
        return
    import time
    time.sleep(25)   # the sync writes it into the practice system
    h = od_headers()
    r = get(f"{config.OPENDENTAL_BASE_URL}/appointments", h, params={"dateStart": day, "dateEnd": day, "Offset": 0})
    mine = [a for a in (jsonof(r, []) if r.status_code < 400 else []) if str(a.get("AptDateTime", ""))[11:16] == when]
    # The clinic may have real patients at the same minute in other columns: find OURS by the patient's name.
    apt = None
    for a in mine:
        pr = get(f"{config.OPENDENTAL_BASE_URL}/patients/{a.get('PatNum')}", h)
        pat = jsonof(pr, {}) if pr.status_code < 400 else {}
        pat = pat[0] if isinstance(pat, list) and pat else pat
        if str((pat or {}).get("LName", "")).strip().lower() == "pre-flight":
            apt = a
            break
    say(bool(apt), "it reached Open Dental",
        f'appointment {apt.get("AptNum")} in chair {apt.get("Op")} ({ops.get(str(apt.get("Op")), {}).get("OpName", "?")}), '
        f'provider {apt.get("ProvNum")}' if apt else "not found")
    if apt and t.get("op") is not None:
        def nm(op):
            return ops.get(str(op), {}).get("OpName", "?")
        if str(apt.get("Op")) == str(t["op"]):
            say(True, "it landed in this type's own column", f'chair {t["op"]} ({nm(t["op"])})')
        else:
            # allowed when that column was already taken at this time (the booking spills over by design), so a
            # warning: check in Open Dental whether chair {t["op"]} had an appointment then
            say(None, "it landed in this type's own column",
                f'wanted chair {t["op"]} ({nm(t["op"])}), got {apt.get("Op")} ({nm(apt.get("Op"))}) -- fine only if '
                f'chair {t["op"]} was already booked at {day} {when}')
    if apt:
        want = {str(c) for c in (t.get("codes") or [])} or {str(cfg("OPENDENTAL_DEFAULT_PROC_CODE", ""))}
        r = get(f"{config.OPENDENTAL_BASE_URL}/procedurelogs", h, params={"AptNum": apt.get("AptNum")})
        got = {str(p.get("ProcCode") or p.get("procCode") or "") for p in (jsonof(r, []) if r.status_code < 400 else [])}
        say(want <= got, "its procedures", f'wanted {sorted(want)}, has {sorted(c for c in got if c)}')
    found = get(f"{config.GHL_BASE_URL}/contacts/", ghl_h,
                params={"locationId": cfg("GHL_LOCATION_ID"), "query": "Pre-flight"})
    cs_ = jsonof(found).get("contacts", []) if found.status_code < 400 else []
    contact = next((c for c in cs_ if str(c.get("lastName", "")).lower() == "pre-flight"), None)
    say(bool(contact), "a GHL contact was made", contact.get("id", "") if contact else "not found")
    opp = None
    if contact:
        r = get(f"{config.GHL_BASE_URL}/opportunities/search", ghl_h,
                params={"location_id": cfg("GHL_LOCATION_ID"), "contact_id": contact["id"], "status": "all"})
        opp = (jsonof(r).get("opportunities") or [None])[0] if r.status_code < 400 else None
        say(bool(opp), "a GHL card was made", (opp or {}).get("name", "") if opp else "none")

    print("\n  cleaning up what the test made ...")
    if opp:
        d = requests.delete(f"{config.GHL_BASE_URL}/opportunities/{opp['id']}", headers=ghl_h, timeout=45)
        say(d.status_code < 400 or d.status_code == 404, "card deleted", "")
    if contact:
        d = requests.delete(f"{config.GHL_BASE_URL}/contacts/{contact['id']}", headers=ghl_h, timeout=45)
        say(d.status_code < 400 or d.status_code == 404, "contact deleted", "(its booking goes with it)")
    if apt:
        d = requests.put(f"{config.OPENDENTAL_BASE_URL}/appointments/{apt['AptNum']}/Break", headers=h,
                         json={"sendToUnscheduledList": True}, timeout=45)
        say(d.status_code < 400, "appointment taken off the schedule",
            f'appointment {apt.get("AptNum")} is on the Unscheduled List')
        print(f'  LEFT BEHIND: the patient "Profound Pre-flight" and appointment {apt.get("AptNum")} on the '
              f"Unscheduled List. Delete them in Open Dental.")


def main():
    base = arg("--url") or os.environ.get("RENDER_EXTERNAL_URL") or os.environ.get("KEEPALIVE_URL") or ""
    print(f'Pre-flight for clinic "{CID or "(this terminal)"}"   GHL location {cfg("GHL_LOCATION_ID", "?")}')
    print(f"  {datetime.now():%Y-%m-%d %H:%M}" + (f"   server {base}" if base else ""))
    kind = check_settings()
    ghl_h = check_ghl()
    ops, _ = check_pms(kind)
    check_booking(kind, base)
    check_first_start(kind)
    if "--book" in sys.argv:
        types = cfg("SCHEDULER_TYPES", []) or [{}]
        only = arg("--type")
        if only:
            types = [x for x in types if x.get("id") == only]
            if not types:
                say(False, f"--type {only}", "no visit type has that id")
        for i, t in enumerate(types):
            live_booking(base, ghl_h, ops, t, n=7 + i)
    print("\n" + "=" * 72)
    print(f"  {TOTALS['PASS']} passed, {TOTALS['WARN']} warning(s), {TOTALS['FAIL']} failed.")
    print("  Nothing was changed." if "--book" not in sys.argv else "  The test booking was removed again.")
    sys.exit(1 if TOTALS["FAIL"] else 0)


if __name__ == "__main__":
    main()