"""Small display helpers shared by every dashboard page (Jinja filters):

    {{ ts|ago }}        "2 min ago", the full time in the clinics' zone on hover. ts: epoch seconds, or a
                        "YYYY-MM-DD HH:MM[:SS]" string written by the server (its own clock, UTC on Render)
    {{ v|money }}       C$1.0M / C$12.3K / C$950, the exact amount on hover
    {{ v|num }}         12,345 (123K above 100,000), the exact number on hover

The values come from the sync's own files; everything returned is escaped before it's marked safe.
"""
import os
import re
import time
from datetime import datetime, timezone

from markupsafe import Markup, escape


def _tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(os.environ.get("DASHBOARD_TIMEZONE") or os.environ.get("GHL_TIMEZONE") or "America/Toronto")
    except Exception:
        return timezone.utc


def to_epoch(v):
    """Epoch seconds from a number or a server-written "YYYY-MM-DD HH:MM[:SS]" (read as the server's own clock)."""
    if v in (None, ""):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace("T", " ").rstrip("Z")
    for fmt, n in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d %H:%M", 16), ("%Y-%m-%d", 10)):
        try:
            return datetime.strptime(s[:n], fmt).timestamp()
        except ValueError:
            continue
    return None


def relative(ts, now=None):
    """'just now', '2 min ago', '3 h ago', 'yesterday', '5 days ago', or the date for older ones."""
    now = time.time() if now is None else now
    d = now - ts
    if d < 0:
        d = 0
    if d < 60:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    if d < 2 * 86400:
        return "yesterday"
    if d < 30 * 86400:
        return f"{int(d // 86400)} days ago"
    return datetime.fromtimestamp(ts, _tz()).strftime("%b %d, %Y")


def ago(v, empty="–"):
    ts = to_epoch(v)
    if ts is None:
        return Markup(escape(v if v not in (None, "") else empty))
    full = datetime.fromtimestamp(ts, _tz()).strftime("%Y-%m-%d %H:%M")
    return Markup(f'<time title="{escape(full)}" datetime="{escape(full)}">{escape(relative(ts))}</time>')


def until_text(ts, now=None):
    """A time still ahead: 'in a moment', 'in 30 min', 'in 47 h', or the date."""
    now = time.time() if now is None else now
    d = max(0, float(ts) - now)
    if d < 60:
        return "in a moment"
    if d < 3600:
        return f"in {int(d // 60)} min"
    if d < 72 * 3600:
        return f"in {int(d // 3600)} h"
    return "on " + datetime.fromtimestamp(ts, _tz()).strftime("%b %d")


def until(v, empty="–"):
    ts = to_epoch(v)
    if ts is None:
        return Markup(escape(empty))
    full = datetime.fromtimestamp(ts, _tz()).strftime("%Y-%m-%d %H:%M")
    return Markup(f'<time title="{escape(full)}">{escape(until_text(ts))}</time>')


def date_time(ts):
    """'Nov 25, 1:47 PM EST' in the clinics' time zone."""
    return datetime.fromtimestamp(float(ts), _tz()).strftime("%b %d, %I:%M %p %Z").replace(" 0", " ")


def short_money(v):
    v = float(v or 0)
    a = abs(v)
    if a >= 1_000_000:
        s = f"{v / 1_000_000:.1f}M"
    elif a >= 10_000:
        s = f"{v / 1_000:.1f}K"
    else:
        s = f"{v:,.0f}"
    return "C$" + s


def money(v, empty="–"):
    if v is None:
        return Markup(escape(empty))
    return Markup(f'<span title="C${float(v):,.2f}">{escape(short_money(v))}</span>')


def num(v, empty="–"):
    if v is None:
        return Markup(escape(empty))
    n = int(v)
    if abs(n) >= 100_000:
        return Markup(f'<span title="{n:,}">{n / 1000:.0f}K</span>')
    return Markup(f"{n:,}")


# ── setting names in plain words ({{ name|label }}): the pages never show a setting's code name ──
SETTING_LABELS = {
    "PMS": "Practice system",
    "OPENDENTAL_BASE_URL": "Open Dental address", "OPENDENTAL_DEVELOPER_KEY": "Open Dental developer key (Profound's)",
    "OPENDENTAL_CUSTOMER_KEY": "Open Dental customer key (this clinic's)",
    "OPENDENTAL_WORKSTATION": "Open Dental: the computer that sends its changes (found by itself when empty)",
    "OPENDENTAL_DEFAULT_PROV_NUM": "Default provider for bookings made in GHL",
    "OPENDENTAL_DEFAULT_OPERATORY": "Default chair for bookings made in GHL",
    "OPENDENTAL_DEFAULT_PROC_CODE": "Default procedure code", "OPENDENTAL_DEFAULT_APPT_PATTERN": "Default appointment length",
    "OPENDENTAL_CONFIRMED_DEFNUMS": "Open Dental statuses that mean confirmed",
    "OPENDENTAL_BREAK_SEND_TO_UNSCHEDULED": "Broken appointments go to the Unscheduled list",
    "OPENDENTAL_PAYMENT_TIMEOUT": "Payment check time limit",
    "TREATMENT_CONFIRMED_DEFNUM": "Open Dental status that means treatment is confirmed",
    "TREATMENT_CONFIRMED_VALUE": "Treatment confirmed: value",
    "ORYX_OFFICE": "Oryx office", "ORYX_USERNAME": "Oryx user name", "ORYX_PASSWORD": "Oryx password",
    "ORYX_DOMAIN": "Oryx address", "ORYX_PATIENTS_SINCE": "Oryx: patients since",
    "ORYX_PROC_LOOKBACK_DAYS": "Oryx: look back for procedures (days)", "ORYX_REAL_CHAIRS": "Oryx: real chairs",
    "ORYX_CHAIR_FROM_SCHEDULE": "Oryx: chair taken from the schedule", "ORYX_FIELDS": "Oryx: fields read",
    "ORYX_PIPELINE": "Oryx: pipeline", "ORYX_DIRECTORY_HOURS": "Oryx: refresh the patient list every (hours)",
    "ORYX_DIRECTORY_RETRY_SECONDS": "Oryx: retry the patient list after (seconds)",
    "GHL_BASE_URL": "GHL address", "GHL_API_VERSION": "GHL version", "GHL_CALENDAR_API_VERSION": "GHL calendar version",
    "GHL_PRIVATE_TOKEN": "GHL private token (the older way to connect)", "GHL_AUTH": "How the sync connects to GHL",
    "GHL_EVENTS": "How GHL tells the sync about changes", "GHL_LOCATION_ID": "GHL sub-account",
    "GHL_PIPELINE_ID": "GHL pipeline", "GHL_FOLLOWUP_PIPELINE_IDS": "Follow-up pipelines",
    "GHL_TIMEZONE": "Time zone", "GHL_TIMEZONE_OFFSET": "Time zone offset",
    "GHL_SYNC_TAG": "Tag that sends a card to Open Dental", "GHL_TAG_LEAD": "Tag for leads",
    "GHL_TAG_NEW_PATIENT": "Tag for new patients", "GHL_TAG_EXISTING_PATIENT": "Tag for existing patients",
    "GHL_EXISTING_PATIENT_LABEL": "Name used for existing patients",
    "GHL_CUSTOM_FIELD_APPT_DATETIME": "Custom field: appointment date and time",
    "GHL_CUSTOM_FIELD_APPT_DAY": "Custom field: appointment day",
    "GHL_CUSTOM_FIELD_CREATION_DATE": "Custom field: date created", "GHL_CUSTOM_FIELD_PROCEDURES": "Custom field: procedures",
    "GHL_STAGE_ID_NEW_APPOINTMENT": "Column: Appointment Booked",
    "INTEGRATION_START": "Integration start date", "VALUE_MODE": "How treatment value is counted",
    "LEAD_FIRST_IS_WIN": "A lead before the first visit counts as a marketing win",
    "CARDS_FOR_EXISTING_PATIENTS": "Cards for existing patients", "CARD_SOURCE_FROM_PMS": "Card source from the practice system",
    "PAYMENT_CHECK_MINUTES": "Check payments every (minutes)", "POLL_INTERVAL_SECONDS": "Check for changes every (seconds)",
    "NON_BLOCKING_APT_STATUSES": "Appointment statuses that don't block the time",
    "FAMILY_CHECK_TAG": "Tag for a phone or email shared with another contact",
    "CALENDAR_MAP": "Chairs and their GHL calendars", "PREVENT_DOUBLE_BOOKING": "Prevent double booking",
    "CLEAN_STRAY_BLOCKS": "Remove leftover busy times", "BLOCK_DETAIL": "Busy times: details shown",
    "BLOCK_SHOW_OPERATORY": "Busy times: show the chair", "BLOCK_SHOW_PROVIDER": "Busy times: show the provider",
    "DELETE_OPPORTUNITY_WHEN_APPOINTMENT_DELETED": "Delete the card when the appointment is deleted",
    "NOSHOW_IF_BROKEN_AFTER_START": "No Show when broken after its start time",
    "KEEPALIVE_MINUTES": "Keep-awake check every (minutes)", "KEEPALIVE_URL": "Keep-awake address",
    "WEBHOOK_SECRET": "Webhook password", "STATE_FILE": "Sync progress file",
    "SCHEDULER_TYPES": "Booking form: visit types", "SCHEDULER_HOURS": "Booking form: opening hours",
    "SCHEDULER_CLOSED_DATES": "Booking form: closed dates", "SCHEDULER_STEP_MINUTES": "Booking form: start times every",
    "SCHEDULER_MIN_NOTICE_HOURS": "Booking form: minimum notice", "SCHEDULER_WINDOW_DAYS": "Booking form: days ahead",
    "SCHEDULER_CLINIC": "Booking form: clinic details", "SCHEDULER_ALERT_EMAILS": "Booking form: alert emails",
    "SCHEDULER_GAP_MINUTES": "Booking form: gap between appointments",
    "PREVENT_DOUBLE_BOOKING": "Double booking not allowed",
    "DOUBLE_BOOK_OPS": "Chairs that allow double booking",
    "DOUBLE_BOOK_CHAIRS": "Chairs whose double booking was chosen",
    "ONLINE_FREE_OPS": "Chairs where patients only see free times", "SCHEDULER_HOLIDAYS": "Holidays",
}
_PREFIXES = (("GHL_STAGE_ID_", "Column: "), ("GHL_CUSTOM_FIELD_", "Custom field: "), ("GHL_TAG_", "Tag: "),
             ("SCHEDULER_", "Booking form: "), ("OPENDENTAL_", "Open Dental: "), ("ORYX_", "Oryx: "), ("GHL_", "GHL: "))
_SMALL = {"id": "ID", "ids": "IDs", "url": "address", "apt": "appointment", "op": "chair", "ghl": "GHL", "od": "Open Dental"}


def setting_label(name):
    """A setting's code name (GHL_STAGE_ID_NO_SHOW, WELLAND__CFG_X) in plain words; anything else unchanged."""
    n = str(name or "")
    if "__CFG_" in n:
        n = n.split("__CFG_", 1)[1]
    elif n.startswith("CFG_"):
        n = n[4:]
    if n in SETTING_LABELS:
        return SETTING_LABELS[n]
    if not re.fullmatch(r"[A-Z][A-Z0-9]*(_[A-Z0-9]+)+", n):
        return str(name)
    head = ""
    for pre, words in _PREFIXES:
        if n.startswith(pre):
            head, n = words, n[len(pre):]
            break
    parts = [_SMALL.get(w.lower(), w.lower()) for w in n.split("_") if w]
    text = " ".join(parts)
    if head == "Column: ":
        text = text.title()
    return head + (text[:1].upper() + text[1:] if not head else text)


EVENT_LABELS = {
    "OpportunityCreate": "Card created", "OpportunityUpdate": "Card changed", "OpportunityDelete": "Card deleted",
    "OpportunityStageUpdate": "Card moved to another column", "OpportunityStatusUpdate": "Card status changed",
    "OpportunityMonetaryValueUpdate": "Card value changed", "OpportunityAssignedToUpdate": "Card given to someone",
    "ContactCreate": "Contact created", "ContactUpdate": "Contact changed", "ContactDelete": "Contact deleted",
    "ContactTagUpdate": "Contact tags changed", "ContactDndUpdate": "Contact do-not-disturb changed",
    "AppointmentCreate": "Appointment created", "AppointmentUpdate": "Appointment changed",
    "AppointmentDelete": "Appointment deleted",
}


def event_label(name):
    """A GHL event type (OpportunityStageUpdate) in plain words."""
    n = str(name or "")
    if n in EVENT_LABELS:
        return EVENT_LABELS[n]
    words = re.sub(r"(?<!^)(?=[A-Z])", " ", n).lower().replace("opportunity", "card")
    return words[:1].upper() + words[1:] if words else n


def nice_date(iso):
    """2026-12-24 -> "Thu, Dec 24, 2026" (Dec 17: the closed-day chips); anything else as it is."""
    try:
        from datetime import date
        d = date.fromisoformat(str(iso))
        return f"{d:%a}, {d:%b} {d.day}, {d.year}"
    except ValueError:
        return str(iso)


def register(bp):
    for name, fn in (("ago", ago), ("money", money), ("num", num), ("label", setting_label), ("event", event_label),
                     ("until", until), ("nice_date", nice_date)):
        bp.add_app_template_filter(fn, name)
