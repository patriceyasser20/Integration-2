"""Chairs for online booking, for clinics ADDED FROM THE DASHBOARD only (the clinics set up on Render keep their
calendars as they are). The clinic ticks which Open Dental chairs people can book online; for each ticked chair
that has no GHL calendar yet, the dashboard creates one in the clinic's GHL sub-account (through Profound's GHL app)
and links it to the chair in the clinic's CALENDAR_MAP:

    {"op": <chair>, "name": <chair name>, "prov": <provider>, "ghl_calendar_id": <new>, "ghl_user_id": <member>}

Unticking a linked chair only sets "online": false (its appointments still show as busy in GHL); nothing is ever
deleted in GHL. The sync uses the new map after its next restart (Manual Deploy).
"""
import json
import threading

import requests

_LOCK = threading.Lock()
GHL_VERSION = "2021-04-15"          # GHL's calendars API version


def _token(cid):
    from .app import _program
    oauth, _ = _program()
    return oauth.API, oauth.access_token(cid)


def ghl_users(cid, location_id):
    """[{id, name}] of the sub-account's users (the calendar's team member)."""
    api, tok = _token(cid)
    r = requests.get(f"{api}/users/", params={"locationId": location_id}, timeout=30,
                     headers={"Authorization": f"Bearer {tok}", "Version": "2021-07-28", "Accept": "application/json"})
    if r.status_code >= 400:
        raise RuntimeError(f"GHL answered HTTP {r.status_code} for the users")
    out = []
    for u in (r.json() or {}).get("users") or []:
        if u.get("deleted"):
            continue
        name = u.get("name") or " ".join(x for x in (u.get("firstName"), u.get("lastName")) if x) or u.get("email") or u["id"]
        out.append({"id": u["id"], "name": str(name)})
    return sorted(out, key=lambda x: x["name"].lower())


def create_calendar(cid, location_id, name, user_id, description=None):
    """Makes one GHL calendar with the clinic's team member; returns its id."""
    api, tok = _token(cid)
    body = {"locationId": location_id, "name": name[:100], "calendarType": "round_robin",
            "description": description or ("Made by the Profound dashboard for online booking. The sync keeps it in "
                                           "step with this chair in Open Dental."),
            "teamMembers": [{"userId": user_id, "priority": 0.5, "isPrimary": True}],
            "slotDuration": 30, "slotDurationUnit": "mins", "autoConfirm": True}
    r = requests.post(f"{api}/calendars/", json=body, timeout=30,
                      headers={"Authorization": f"Bearer {tok}", "Version": GHL_VERSION, "Accept": "application/json"})
    if r.status_code >= 400:
        try:
            why = (r.json() or {}).get("message") or ""
        except ValueError:
            why = ""
        raise RuntimeError(f"GHL didn't create the calendar \"{name}\" (HTTP {r.status_code}{': ' + str(why)[:150] if why else ''})")
    data = r.json() or {}
    cal = data.get("calendar") or data
    if not cal.get("id"):
        raise RuntimeError(f"GHL didn't return an id for the calendar \"{name}\"")
    return cal["id"]


def own_map(cid):
    """The clinic's OWN calendar list, as saved by the dashboard (None when it has none yet: the sync then still
    uses config.py's built-in list, which is Demo Dental's, never this clinic's)."""
    import clinic_registry
    raw = ((clinic_registry.get(cid) or {}).get("settings") or {}).get("CFG_CALENDAR_MAP")
    if raw in (None, ""):
        return None
    try:
        v = json.loads(raw)
    except ValueError:
        return None
    return [dict(x) for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def current_map(cid):
    return own_map(cid) or []


def rows(cid, chairs):
    """One row per (visible) Open Dental chair: linked calendar, online or not, provider."""
    by_op = {str(x.get("op")): x for x in current_map(cid) if "op" in x}
    out = []
    for ch in chairs.get("chairs") or []:
        e = by_op.get(ch["num"])
        if ch.get("hidden") and not e:
            continue
        out.append({"num": ch["num"], "name": ch["name"], "linked": bool(e and e.get("ghl_calendar_id")),
                    "cal_id": (e or {}).get("ghl_calendar_id") or "",
                    "online": bool(e) and e.get("online") is not False,
                    "prov": str(e.get("prov")) if e and e.get("prov") not in (None, "") else ch.get("prov", "")})
    return out


def save(cid, c, chairs, form, location_id, who):
    """Applies the ticks. Returns (new map, [names of calendars made], error or "")."""
    with _LOCK:
        cmap = current_map(cid)
        by_op = {str(x.get("op")): x for x in cmap if "op" in x}
        made, error = [], ""
        user = form.get("ghl_user", "").strip()
        provs = {p["num"] for p in chairs.get("providers") or []}
        for r in rows(cid, chairs):
            on = bool(form.get(f"online_{r['num']}"))
            prov = form.get(f"prov_{r['num']}", "").strip()
            if prov and provs and prov not in provs:
                return cmap, made, f"{r['name']}: unknown provider"
            e = by_op.get(r["num"])
            if e:
                if on:
                    e.pop("online", None)
                else:
                    e["online"] = False
                if prov:
                    e["prov"] = int(prov) if prov.isdigit() else prov
                continue
            if not on:
                continue
            if not user:
                return cmap, made, "pick the GHL user the new calendars belong to"
            try:
                cal_id = create_calendar(cid, location_id, r["name"], user)
            except Exception as ex:
                error = str(ex)[:250]
                break                                   # what was already made is still saved below
            entry = {"op": int(r["num"]) if r["num"].isdigit() else r["num"], "name": r["name"],
                     "ghl_calendar_id": cal_id, "ghl_user_id": user}
            if prov:
                entry["prov"] = int(prov) if prov.isdigit() else prov
            cmap.append(entry)
            by_op[r["num"]] = entry
            made.append(r["name"])
        import clinic_registry
        clinic_registry.update_settings(cid, {"CFG_CALENDAR_MAP": json.dumps(cmap, separators=(",", ":"))})
        return cmap, made, error


# ── booking-only clinics (no practice system): the form's hours, also set on the GHL booking calendar ─────────

def open_hours(hours):
    """SCHEDULER_HOURS ({"0": [["13:00", "17:00"]], ...}, 0 = Monday) -> GHL's openHours (daysOfTheWeek: 0 = Sunday).
    A closed day is simply not listed."""
    out = []
    for d in sorted(hours, key=int):
        spans = [{"openHour": int(a[:2]), "openMinute": int(a[3:5]), "closeHour": int(b[:2]), "closeMinute": int(b[3:5])}
                 for a, b in hours[d] or []]
        if spans:
            out.append({"daysOfTheWeek": [(int(d) + 1) % 7], "hours": spans})
    return out


def set_open_hours(cid, calendar_id, hours):
    """Sets the GHL calendar's open hours to the booking form's hours. Raises RuntimeError with GHL's reason."""
    api, tok = _token(cid)
    r = requests.put(f"{api}/calendars/{calendar_id}", json={"openHours": open_hours(hours)}, timeout=30,
                     headers={"Authorization": f"Bearer {tok}", "Version": GHL_VERSION, "Accept": "application/json"})
    if r.status_code >= 400:
        try:
            why = (r.json() or {}).get("message") or ""
        except ValueError:
            why = ""
        raise RuntimeError(f"HTTP {r.status_code}{': ' + str(why)[:150] if why else ''}")


# ── Booking alerts: the calendar's own notification (Dec 3: instead of a GHL workflow) ──────────────────────────
EMAIL = __import__("re").compile(r"^[^@\s,;]{1,64}@[^@\s,;]+\.[A-Za-z]{2,}$")
MAX_ALERT_EMAILS = 10


def parse_emails(text):
    """([emails], None) or (None, the reason): typed with commas, semicolons, spaces or one per line; each once."""
    out = []
    for e in __import__("re").split(r"[\s,;]+", str(text or "")):
        e = e.strip().lower()
        if not e:
            continue
        if not EMAIL.match(e):
            return None, f"\"{e[:60]}\" isn't an email address."
        if e not in out:
            out.append(e)
    if len(out) > MAX_ALERT_EMAILS:
        return None, f"{MAX_ALERT_EMAILS} emails at most for one calendar."
    return out, None


def _why(r):
    try:
        why = (r.json() or {}).get("message") or ""
    except (ValueError, AttributeError):
        why = ""
    return f"HTTP {r.status_code}{': ' + str(why)[:150] if why else ''}"


# (Dec 11) The patient's "Appointment confirmed" email (GHL fills the {{...}} for each booking)
PATIENT_SUBJECT = "Your appointment at {{location.name}} is confirmed"
PATIENT_BODY = (
    "<p>Hi {{contact.first_name}},</p>"
    "<p>Thank you for booking with {{location.name}}. Here are the details of your appointment:</p>"
    "<p><b>Appointment:</b> {{appointment.title}}<br>"
    "<b>Date and time:</b> {{appointment.start_time}}<br>"
    "<b>Address:</b> {{location.full_address}}<br>"
    "<b>Phone:</b> {{location.phone}}</p>"
    "<p>If you need to change or cancel it, please call us.</p>"
    "<p>See you soon,<br>{{location.name}}</p>")


def set_booking_alerts(cid, calendar_id, emails, patient=None, profound_sends=False):
    """The calendar's alert when a booking is made (GHL's "Appointment booked", unconfirmed and confirmed), by email: to its team member (GHL's "assigned user") and, when
    given, to these extra emails. Updates GHL's own notification settings for that calendar (one per kind, so an
    existing one is changed, never doubled). patient (Dec 4): True / False switches on / off GHL's "Appointment
    confirmed" email to the patient (the contact; what the form books, in GHL's own words unless the clinic changes
    them in GHL); None leaves it as it is. The patient's other notifications are always left as they are.
    RuntimeError with GHL's reason when GHL refuses."""
    api, tok = _token(cid)
    head = {"Authorization": f"Bearer {tok}", "Version": GHL_VERSION, "Accept": "application/json"}
    url = f"{api}/calendars/{calendar_id}/notifications"
    r = requests.get(url, headers=head, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(_why(r))
    data = r.json()
    have = data if isinstance(data, list) else (data or {}).get("notifications") or []
    # GHL has two "Appointment booked" notifications: unconfirmed ("booked") and confirmed ("confirmation"). The
    # booking form books confirmed appointments, so both are set (Dec 3: "booked" alone stayed silent)
    want = []
    for kind in ("booked", "confirmation"):   # profound_sends (Dec 7): the Profound server sends the one email To /
        # CC / BCC, so GHL's own to the team member and to the CC list are switched off (nobody gets it twice)
        want += [{"receiverType": "assignedUser", "channel": "email", "notificationType": kind, "isActive": not profound_sends},
                 {"receiverType": "emails", "channel": "email", "notificationType": kind,
                  "isActive": bool(emails) and not profound_sends, "additionalEmailIds": list(emails)}]
    if patient is not None:
        mine = {"receiverType": "contact", "channel": "email", "notificationType": "confirmation",
                "isActive": bool(patient)}
        if patient:   # (Dec 11, Patrice) the patient's email has their appointment's details
            mine.update(subject=PATIENT_SUBJECT, body=PATIENT_BODY)
        want.append(mine)
    new = []
    for w in want:
        old = next((x for x in have if isinstance(x, dict) and not x.get("deleted") and x.get("_id")
                    and all(x.get(k) == w[k] for k in ("receiverType", "channel", "notificationType"))), None)
        if old:
            r = requests.put(f"{url}/{old['_id']}", json=w, headers=head, timeout=30)
            if r.status_code >= 400:
                raise RuntimeError(_why(r))
        elif w["isActive"]:
            new.append(w)
    if new:
        r = requests.post(url, json=new, headers=head, timeout=30)
        if r.status_code >= 400:
            raise RuntimeError(_why(r))


_DEFAULT_EMAILS = {}   # (cid, calendar id, user id) -> (time read, email)


def team_member_email(cid, calendar_id, user_id=None):
    """Dec 7: the calendar's default booking alert address: its team member's email in GHL (lower-case), "" when GHL
    can't say. A form's calendar knows its team member (user_id); a chair's calendar is asked for its primary one.
    Read at most every 10 minutes; never raises (the card just says it couldn't be read)."""
    import time as _t
    key = (cid, calendar_id, user_id or "")
    hit = _DEFAULT_EMAILS.get(key)
    if hit and _t.time() - hit[0] < 600:
        return hit[1]
    email = ""
    try:
        api, tok = _token(cid)
        uid = user_id
        if not uid:
            r = requests.get(f"{api}/calendars/{calendar_id}", timeout=20,
                             headers={"Authorization": f"Bearer {tok}", "Version": GHL_VERSION, "Accept": "application/json"})
            cal = ((r.json() or {}).get("calendar") or {}) if r.status_code < 400 else {}
            team = [m for m in cal.get("teamMembers") or [] if isinstance(m, dict) and m.get("userId")]
            uid = next((m["userId"] for m in team if m.get("isPrimary")), team[0]["userId"] if team else "")
        if uid:
            r = requests.get(f"{api}/users/{uid}", timeout=20,
                             headers={"Authorization": f"Bearer {tok}", "Version": "2021-07-28", "Accept": "application/json"})
            if r.status_code < 400:
                email = str((r.json() or {}).get("email") or "").strip().lower()
    except Exception:
        email = ""
    _DEFAULT_EMAILS[key] = (_t.time(), email)
    return email
