"""
The SERVER's settings (Render): prepare_deploy.py turns this file into deploy/config.py.

Everything here is what every clinic gets unless it sets its own value. Your own config.py (not in git) is only for
running and testing on your computer: it never reaches the server any more.

How a clinic (or the whole server) changes a setting, on Render or in the clinic's settings file:
    CFG_<NAME>=<value>     any setting below (JSON when it is JSON: lists, numbers, true / false)
    <NAME>=<value>         the same, for the per-clinic settings marked "per clinic" (both spellings work; CFG_ wins)
Keys and passwords are never written here: they come only from the host.
"""

import json
import os


def _env(name, default):
    """The host's value for `name` (plain spelling; CFG_<name> is applied afterwards by envconfig and wins), read as
    JSON when the default is a list / dict / number. Not set, empty or unreadable: the default."""
    raw = os.environ.get(name, "")
    if not str(raw).strip():
        return default
    if isinstance(default, str):
        return raw
    try:
        value = json.loads(raw)
    except ValueError:
        return default
    return value if isinstance(value, type(default)) else default


# ── Keys: only ever from the host ───────────────────────────────────
OPENDENTAL_DEVELOPER_KEY = os.environ.get("OPENDENTAL_DEVELOPER_KEY", "")   # set on the host, never in the code
OPENDENTAL_CUSTOMER_KEY = os.environ.get("OPENDENTAL_CUSTOMER_KEY", "")   # set on the host, never in the code
GHL_PRIVATE_TOKEN = os.environ.get("GHL_PRIVATE_TOKEN", "")   # set on the host, never in the code
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")   # set on the host, never in the code

# ── Per clinic: no default on purpose ───────────────────────────────
# A clinic that doesn't set one of these never borrows another clinic's (Demo's) ids: the launcher refuses to start
# it without the first three, and warns about the stages and the calendar map (that part is then skipped / online
# booking stays off).
GHL_LOCATION_ID = _env("GHL_LOCATION_ID", "")
GHL_PIPELINE_ID = _env("GHL_PIPELINE_ID", "")
GHL_STAGE_ID_NEW_APPOINTMENT = _env("GHL_STAGE_ID_NEW_APPOINTMENT", "")
GHL_STAGE_ID_EXISTING_PATIENT = _env("GHL_STAGE_ID_EXISTING_PATIENT", "")
GHL_STAGE_ID_TREATMENT_STARTED = _env("GHL_STAGE_ID_TREATMENT_STARTED", "")
GHL_STAGE_ID_NO_SHOW = _env("GHL_STAGE_ID_NO_SHOW", "")
# one entry per GHL calendar: {"ghl_calendar_id": "...", "op": 1, "prov": 1} (see CLINICS.md)
CALENDAR_MAP = _env("CALENDAR_MAP", [])
SCHEDULER_CLINIC = _env("SCHEDULER_CLINIC", {})          # name, phone, email shown on the booking form

# ── Per clinic, with a default ──────────────────────────────────────
GHL_TIMEZONE = _env("GHL_TIMEZONE", "America/Toronto")   # a name: follows daylight saving (wins over the offset)
GHL_TIMEZONE_OFFSET = _env("GHL_TIMEZONE_OFFSET", "+00:00")
# what a GHL-made booking gets in Open Dental when nothing more specific is known (Demo uses these)
OPENDENTAL_DEFAULT_PROV_NUM = _env("OPENDENTAL_DEFAULT_PROV_NUM", 1)
OPENDENTAL_DEFAULT_OPERATORY = _env("OPENDENTAL_DEFAULT_OPERATORY", 1)
OPENDENTAL_DEFAULT_PROC_CODE = _env("OPENDENTAL_DEFAULT_PROC_CODE", "T1356")

# ── How the sync behaves (the same for every clinic unless it sets its own) ─────
PAYMENT_CHECK_MINUTES = _env("PAYMENT_CHECK_MINUTES", 15)   # leads, payments, missed bookings: re-checked this often
VALUE_MODE = _env("VALUE_MODE", "fees")                     # "payments" = a card's value is the cash collected
BLOCK_DETAIL = _env("BLOCK_DETAIL", "full")                 # "minimal" = just "Busy (Open Dental)" on the calendar
OPENDENTAL_CONFIRMED_DEFNUMS = _env("OPENDENTAL_CONFIRMED_DEFNUMS", {})
NON_BLOCKING_APT_STATUSES = ("Broken", "UnschedList", "Planned")   # these don't occupy the chair

# ── How the server reaches the clinic's Open Dental (pms/opendental/relay.py) ─────
# "cloud" (default): api.opendental.com, as always. "agent": through the Profound Agent on the clinic's computer to
# Open Dental's API Service there (no Open Dental cloud). "agent_then_cloud": the agent while online, else the cloud.
OPENDENTAL_ROUTE = _env("OPENDENTAL_ROUTE", "cloud")
AGENT_TOKEN = os.environ.get("AGENT_TOKEN", "")   # set on the host, never in the code

# ── Fixed: the same for everyone ────────────────────────────────────
OPENDENTAL_BASE_URL = "https://api.opendental.com/api/v1"
GHL_BASE_URL = "https://services.leadconnectorhq.com"
GHL_API_VERSION = "2021-07-28"
GHL_CALENDAR_API_VERSION = "2021-04-15"
GHL_SYNC_TAG = _env("GHL_SYNC_TAG", "Sync to Open Dental")
GHL_CUSTOM_FIELD_APPT_DATETIME = _env("GHL_CUSTOM_FIELD_APPT_DATETIME", "appointment_date_time")
GHL_CUSTOM_FIELD_PROCEDURES = _env("GHL_CUSTOM_FIELD_PROCEDURES", "procedures")
GHL_CUSTOM_FIELD_EXISTING_PATIENT = "existing_patient"
GHL_EXISTING_PATIENT_LABEL = "Existing Patient"
POLL_INTERVAL_SECONDS = 300
STATE_FILE = "sync_state.json"
