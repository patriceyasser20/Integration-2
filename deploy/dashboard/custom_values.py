"""(Dec 11) The booking email's CC / BCC lists, kept in the dashboard, written to the clinic's GHL custom values.

GHL's Workflows API isn't open to our clinics, so each clinic's booking-email workflow is built by hand in its GHL
(External Tracking Event "Online booking - ..." -> Internal Notification, To: Assigned user). Its Cc and Bcc fields
hold two custom values per calendar, which the server writes on every Save of the Booking alerts card:

    "Booking CC - <calendar>"    the calendar's CC list, comma-separated
    "Booking BCC - <calendar>"   its BCC list, then the Profound team, each address once
    "Booking To - <calendar>"    (Dec 11) its team member's email: the Internal Notification's To (Custom Email)

Made when missing, changed in place otherwise (found by name), never written when already right. GHL makes each
one's merge field from the name ({{custom_values.booking_cc__emergencies}}); the card shows it, to paste into the
workflow. Needs the app's locations/customValues permissions (Dec 11: a clinic connected before then has to click
Connect GHL once more).
"""
import requests

GHL_VERSION = "2021-07-28"


def _token(cid):
    from .calendars import _token as t
    return t(cid)


def location_id(cid):
    """The clinic's GHL sub-account (from its Connect GHL connection); "" when not connected."""
    try:
        from .app import _program
        oauth, vault = _program()
        if not (oauth.app_configured() and vault.configured()):
            return ""
        st = oauth.status(cid) or {}
        return str(st.get("location_id") or "") if st.get("connected") else ""
    except Exception:
        return ""


def names(cal_name):
    """(CC name, BCC name, To name) of a calendar's custom values."""
    n = " ".join(str(cal_name or "").split())[:80] or "calendar"
    return f"Booking CC - {n}", f"Booking BCC - {n}", f"Booking To - {n}"


def _field(cv):
    """GHL's merge field, written without its inner spaces ({{ custom_values.x }} -> {{custom_values.x}})."""
    k = str((cv or {}).get("fieldKey") or "").replace(" ", "")
    return k if k.startswith("{{") else (f"{{{{custom_values.{k}}}}}" if k else "")


def _why(r):
    try:
        b = r.json() or {}
        msg = b.get("message") if isinstance(b, dict) else ""
    except Exception:
        msg = ""
    if isinstance(msg, list):
        msg = "; ".join(str(x) for x in msg)
    hint = " Connect GHL again (Setup) so Profound's app gets the custom values permission." \
        if r.status_code in (401, 403) else ""
    return f"HTTP {r.status_code}{': ' + str(msg)[:150] if msg else ''}.{hint}"


def save_booking_values(cid, cals, cc, bcc, team, to=None):
    """Writes each calendar's two custom values. cals: [{"ghl_calendar_id", "name"}]; cc / bcc: {calendar id:
    [emails]}; team: the Profound team's emails (added to every BCC); to (Dec 11): {calendar id: its team member's
    email}, the workflow's To ("Booking To - <calendar>", To User Type "Custom Email"; not written when unknown). Returns {calendar id: {"cc": merge field,
    "bcc": merge field}}, or None when the clinic isn't connected to GHL (nothing written). RuntimeError with GHL's
    reason when GHL refuses."""
    loc = location_id(cid)
    if not loc:
        return None
    api, tok = _token(cid)
    head = {"Authorization": f"Bearer {tok}", "Version": GHL_VERSION, "Accept": "application/json"}
    url = f"{api}/locations/{loc}/customValues"
    r = requests.get(url, headers=head, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(_why(r))
    body = r.json() or {}
    have = {str(x.get("name") or ""): x for x in (body.get("customValues") or []) if isinstance(x, dict)}
    out = {}
    for cal in cals:
        k = cal["ghl_calendar_id"]
        cc_list = [x for x in dict.fromkeys(cc.get(k) or []) if x]
        bcc_list = [x for x in dict.fromkeys(list(bcc.get(k) or []) + list(team or [])) if x]
        keys = {}
        main = str((to or {}).get(k) or "").strip()
        todo = [("cc", names(cal["name"])[0], ", ".join(cc_list)), ("bcc", names(cal["name"])[1], ", ".join(bcc_list))]
        if main:
            todo.append(("to", names(cal["name"])[2], main))
        for which, name, value in todo:
            old = have.get(name)
            if old and str(old.get("value") or "") == value:
                keys[which] = _field(old)
                continue
            data = {"name": name, "value": value}
            if old and old.get("id"):
                r = requests.put(f"{url}/{old['id']}", json=data, headers=head, timeout=30)
            else:
                r = requests.post(url, json=data, headers=head, timeout=30)
            if r.status_code >= 400:
                raise RuntimeError(_why(r))
            got = r.json() or {}
            cv = got.get("customValue") or got
            have[name] = dict(old or {}, **{x: cv[x] for x in ("id", "fieldKey") if cv.get(x)}, name=name, value=value)
            keys[which] = _field(have[name])
        out[k] = keys
    return out
