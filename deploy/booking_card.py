"""The card (opportunity) for a booking at a booking-only clinic (no practice system, pms/ghl_only): every booking --
on the online form or straight in the GHL calendar -- gets the contact's card in the clinic's pipeline, in
"Appointment Booked". An open card the contact already has in that pipeline is reused (wherever it is), never
duplicated. Never raises: a booking never fails because of its card. See
docs/superpowers/specs/2026-12-01-booking-only-clinics-design.md."""
import threading
import time
from datetime import datetime

import config

# Cards made in the last RECENT_SECONDS, by contact: GHL's search can take a moment to list a new card, and a form
# booking is followed by GHL's own webhook for the same booking. One card at a time, so the two never race.
RECENT_SECONDS = 600
_recent = {}
_lock = threading.Lock()


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def ensure_card(ghl, contact_id, name):
    """The id of the contact's open card in config.GHL_PIPELINE_ID (reused), or of a new one in
    GHL_STAGE_ID_NEW_APPOINTMENT. None when there's no contact, no pipeline/stage set, or GHL refused (logged)."""
    if not contact_id:
        return None
    pipeline = getattr(config, "GHL_PIPELINE_ID", "") or ""
    stage = getattr(config, "GHL_STAGE_ID_NEW_APPOINTMENT", "") or ""
    if not pipeline or not stage:
        log("Booking card: no pipeline / Appointment Booked stage set for this clinic, so no card was made.")
        return None
    with _lock:
        made = _recent.get(contact_id)
        if made and time.time() - made[1] < RECENT_SECONDS:
            return made[0]
        card = _find_or_make(ghl, contact_id, name, pipeline, stage)
        if card:
            _recent[contact_id] = (card, time.time())
        return card


def _find_or_make(ghl, contact_id, name, pipeline, stage):
    try:
        for o in ghl.search_opportunities_by_contact(contact_id, pipeline) or []:
            if str(o.get("status") or "open").lower() == "open" and o.get("id"):
                return o["id"]
        made = ghl.create_opportunity(contact_id, str(name or "").strip() or "Online booking",
                                      stage_id=stage, source="Online booking") or {}
        made = made.get("opportunity") or made
        log(f"Booking card: card {made.get('id')} made in Appointment Booked for contact {contact_id}.")
        return made.get("id")
    except Exception as e:
        log(f"Booking card: couldn't make the card for contact {contact_id} ({str(e)[:150]}); the booking stands.")
        return None


def card_for_event(ghl, event_id):
    """The card for a booking made straight in the GHL calendar (GHL's webhook sends its event id). Cancelled
    bookings and staff blocked slots (no contact) get none. Same rules as ensure_card; never raises."""
    try:
        ev = ghl.get_calendar_appointment(event_id) or {}
    except Exception as e:
        log(f"Booking card: couldn't read GHL calendar event {event_id} ({str(e)[:150]}); no card.")
        return None
    contact_id = ev.get("contactId")
    status = str(ev.get("appointmentStatus") or ev.get("status") or "").lower()
    if not contact_id or status in ("cancelled", "canceled", "invalid"):
        return None
    name = ev.get("title") or ""
    try:
        c = ghl.get_contact(contact_id) or {}
        name = f"{c.get('firstName') or ''} {c.get('lastName') or ''}".strip() or c.get("name") or name
    except Exception:
        pass   # the event's title will do
    return ensure_card(ghl, contact_id, name)


# ── the dashboard's Bookings list (booking-only clinics): bookings.json in the clinic's own folder ─────────────
BOOKINGS_FILE = "bookings.json"
MAX_BOOKINGS = 500


def record(start, type_name, name, form_name=""):
    """Adds one online booking to the list: its time, visit type and the patient's name (nothing else). Keeps the
    latest MAX_BOOKINGS. Never raises: the booking stands either way."""
    import json
    import os
    try:
        with _lock:
            try:
                with open(BOOKINGS_FILE) as f:
                    rows = json.load(f)
            except (OSError, ValueError):
                rows = []
            rows = rows if isinstance(rows, list) else []
            rows.append({"when": start.strftime("%Y-%m-%dT%H:%M"), "type": str(type_name or "")[:60],
                         "name": str(name or "")[:80], "at": datetime.now().strftime("%Y-%m-%d %H:%M")})
            if form_name:   # which booking form (booking-only clinics with several forms)
                rows[-1]["form"] = str(form_name)[:60]
            with open(BOOKINGS_FILE + ".tmp", "w") as f:
                json.dump(rows[-MAX_BOOKINGS:], f)
            os.replace(BOOKINGS_FILE + ".tmp", BOOKINGS_FILE)
    except Exception as e:
        log(f"Bookings list: couldn't add the booking ({str(e)[:150]}); the booking stands.")
