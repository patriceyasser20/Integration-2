"""
Template for config.py -- safe to commit. It contains NO real keys.

Setup:  copy this file to config.py and fill in the values (or set the
environment variables). config.py is listed in .gitignore and must never
be committed or shared.
"""

import os

# ── Open Dental API ──────────────────────────────────────────────
OPENDENTAL_BASE_URL = "https://api.opendental.com/api/v1"
OPENDENTAL_DEVELOPER_KEY = os.environ.get("OPENDENTAL_DEVELOPER_KEY", "")
OPENDENTAL_CUSTOMER_KEY = os.environ.get("OPENDENTAL_CUSTOMER_KEY", "")

# ── GoHighLevel API (v2) ─────────────────────────────────────────
GHL_BASE_URL = "https://services.leadconnectorhq.com"
GHL_PRIVATE_TOKEN = os.environ.get("GHL_PRIVATE_TOKEN", "")
GHL_API_VERSION = "2021-07-28"
GHL_LOCATION_ID = os.environ.get("GHL_LOCATION_ID", "")

# ── Pipeline mapping ─────────────────────────────────────────────
GHL_PIPELINE_ID = os.environ.get("GHL_PIPELINE_ID", "")
GHL_STAGE_ID_NEW_APPOINTMENT = os.environ.get("GHL_STAGE_ID_NEW_APPOINTMENT", "")

# ── Webhook server ───────────────────────────────────────────────
# Long random string, also placed in the GHL workflow URL (?secret=...)
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET", "")

# ── Sync behavior ────────────────────────────────────────────────
POLL_INTERVAL_SECONDS = 300           # only used by the old manual scripts
STATE_FILE = "sync_state.json"

# ── GHL -> Open Dental ───────────────────────────────────────────
GHL_SYNC_TAG = os.environ.get("GHL_SYNC_TAG", "Sync to Open Dental")
GHL_CUSTOM_FIELD_APPT_DATETIME = os.environ.get("GHL_CUSTOM_FIELD_APPT_DATETIME", "appointment_date_time")
GHL_CUSTOM_FIELD_PROCEDURES = os.environ.get("GHL_CUSTOM_FIELD_PROCEDURES", "procedures")

# "Existing Patient" checkbox on GHL opportunities (key without the "opportunity." prefix)
GHL_CUSTOM_FIELD_EXISTING_PATIENT = os.environ.get("GHL_CUSTOM_FIELD_EXISTING_PATIENT", "existing_patient")
GHL_EXISTING_PATIENT_LABEL = "Existing Patient"   # the checkbox option's label

OPENDENTAL_DEFAULT_PROV_NUM = int(os.environ.get("OPENDENTAL_DEFAULT_PROV_NUM", "1"))
OPENDENTAL_DEFAULT_OPERATORY = int(os.environ.get("OPENDENTAL_DEFAULT_OPERATORY", "1"))
OPENDENTAL_DEFAULT_PROC_CODE = os.environ.get("OPENDENTAL_DEFAULT_PROC_CODE", "T1356")
# OPENDENTAL_DEFAULT_APPT_PATTERN = "//XXXXXXXX//"   # 12 chars x 5 min = 60 min

# What happens when an opportunity is lost/abandoned/deleted in GHL:
# True = appointment goes to Open Dental's Unscheduled List, False = marked broken on the schedule.
OPENDENTAL_BREAK_SEND_TO_UNSCHEDULED = True

# When an appointment is deleted in Open Dental: delete the GHL opportunity (True)
# or just mark it abandoned (False).
DELETE_OPPORTUNITY_WHEN_APPOINTMENT_DELETED = True