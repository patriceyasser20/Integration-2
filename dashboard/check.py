"""Run INSIDE one clinic's environment (like probe.py): a READ-ONLY check that the clinic's practice system and GHL
can really be read with its settings, before the clinic is started. Prints one JSON object:

    {"items": [{"what": ..., "ok": true/false, "detail": ...}, ...]}

Only ids, dates and counts are printed: never a patient's or contact's name, phone or email. Nothing is written.
    python -m dashboard.check
"""
import json
import sys
from datetime import date, timedelta

ITEMS = []


def item(what, ok, detail):
    ITEMS.append({"what": what, "ok": bool(ok), "detail": str(detail)[:300]})


def why(e):
    """A short, useful reason (status codes made human)."""
    s = str(e)
    r = getattr(e, "response", None)
    code = getattr(r, "status_code", None)
    if code in (401, 403):
        return f"refused (HTTP {code}): the key or login isn't accepted"
    if code == 404:
        return "not found (HTTP 404)"
    if code:
        return f"HTTP {code}: {s[:150]}"
    if "timed out" in s.lower() or "timeout" in s.lower():
        return "no answer in time (the office's server may be off or offline)"
    return s[:200]


def check_pms(config):
    import pms
    if not pms.capabilities().has_pms:
        item("Practice system", True, "none: booking only (bookings stay in GHL)")
        return
    label = pms.capabilities().label
    try:
        client = pms.make_client()
    except Exception as e:
        item(f"{label}: sign in", False, why(e))
        return
    today = date.today()
    try:
        rows = client.get_appointments(date_start=(today - timedelta(days=30)).isoformat(),
                                       date_end=(today + timedelta(days=30)).isoformat())
        rows = rows if isinstance(rows, list) else []
    except Exception as e:
        hint = ""
        from pms.opendental import relay
        if label.lower() == "open dental" and relay.route() != "cloud":
            item(f"{label}: read appointments", False, "the clinic's computer isn't connected, or Open Dental's data can't be "
                 "read there: see the Clinic computer tab")
            return
        code = getattr(getattr(e, "response", None), "status_code", None)
        if label.lower() == "open dental" and code in (401, 403):
            hint = " - check that the customer key is entered at the clinic: Setup > Advanced Setup > API"
        item(f"{label}: read appointments", False, why(e) + hint)
        return
    if rows:
        a = rows[0]
        item(f"{label}: read appointments", True,
             f"{len(rows)} appointment(s) in the 30 days around today, e.g. #{a.get('AptNum')} on "
             f"{str(a.get('AptDateTime') or '')[:10]}")
    else:
        item(f"{label}: read appointments", True, "signed in; no appointments in the 30 days around today")


def no_calendar_item(has_pms):
    """The calendars line when none is linked: fine for a synced clinic (chairs come later), but a booking-only
    clinic's form has nowhere to book without one."""
    if has_pms:
        return {"what": "GHL: calendars", "ok": True, "detail": "none linked yet (Online booking > Chairs for online booking)"}
    return {"what": "GHL: calendars", "ok": False,
            "detail": "no booking form yet: add one on the Online booking tab (each service picks its GHL calendar)"}


def check_ghl(config):
    import requests
    try:
        from ghl_client import GHLClient
        g = GHLClient()
    except Exception as e:
        item("GHL: sign in", False, why(e))
        return
    base, loc = config.GHL_BASE_URL, str(config.GHL_LOCATION_ID)

    def get(path, **params):
        r = requests.get(f"{base}{path}", headers=g.headers, params=params or None, timeout=30)
        r.raise_for_status()
        return r.json()
    try:
        get(f"/locations/{loc}")
        item("GHL: sub-account", True, f"{loc} can be read")
    except Exception as e:
        item("GHL: sub-account", False, why(e))
        return
    try:
        d = get("/contacts/", locationId=loc, limit=1)
        total = (d.get("meta") or {}).get("total")
        item("GHL: contacts", True, f"readable ({total} contact(s))" if total is not None else "readable")
    except Exception as e:
        item("GHL: contacts", False, why(e))
    try:
        pls = get("/opportunities/pipelines", locationId=loc).get("pipelines") or []
        p = next((x for x in pls if x.get("id") == getattr(config, "GHL_PIPELINE_ID", "")), None)
        if not p:
            item("GHL: pipeline", False, "the chosen pipeline isn't in this sub-account: pick it again (step 3)")
        else:
            have = {s.get("id") for s in p.get("stages") or []}
            bad = [n for n in ("GHL_STAGE_ID_NEW_APPOINTMENT", "GHL_STAGE_ID_TREATMENT_STARTED",
                               "GHL_STAGE_ID_EXISTING_PATIENT", "GHL_STAGE_ID_NO_SHOW")
                   if getattr(config, n, "") and getattr(config, n) not in have]
            item("GHL: pipeline", not bad, f"\"{p.get('name')}\", {len(have)} columns"
                 if not bad else "these columns aren't in the pipeline any more: " +
                 ", ".join(b.replace("GHL_STAGE_ID_", "").replace("_", " ").lower() for b in bad))
    except Exception as e:
        item("GHL: pipeline", False, why(e))
    cmap = [c for c in (getattr(config, "CALENDAR_MAP", []) or []) if isinstance(c, dict) and c.get("ghl_calendar_id")]
    if not cmap:
        import pms
        ITEMS.append(no_calendar_item(pms.capabilities().has_pms))
    else:
        gone = []
        for c in cmap:
            try:
                get(f"/calendars/{c['ghl_calendar_id']}")
            except Exception:
                gone.append(str(c.get("name") or c.get("op") or c["ghl_calendar_id"]))
        item("GHL: calendars", not gone, f"{len(cmap)} linked, all found" if not gone else
             "can't be read (deleted in GHL?): " + ", ".join(gone[:6]))


def main():
    try:
        import envconfig
        envconfig.apply()
        import config
    except Exception as e:
        item("Settings", False, why(e))
        print(json.dumps({"items": ITEMS}))
        return 0
    for step in (check_pms, check_ghl):
        try:
            step(config)
        except Exception as e:
            item(step.__name__.replace("check_", "").upper(), False, why(e))
    print(json.dumps({"items": ITEMS}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
