"""
The practice management systems (PMS) the sync can work with, one folder each:

    pms/opendental/   two-way: Open Dental sends events, bookings are written into it
    pms/oryx/         Oryx is read every few seconds (through the clinic's computer); bookings stay in GHL, except the test
                      patients' with ORYX_WRITES (pms/oryx/bookings.py)
    pms/ghl_only/     no practice system: booking form + GHL calendar only (a "booking-only" clinic)

Which one a clinic uses is config.PMS ("opendental" by default; CFG_PMS=oryx for an Oryx clinic). See pms/base.py
for what an adapter must provide and how to add another PMS.
"""

import importlib

ADAPTERS = {"opendental": "pms.opendental", "oryx": "pms.oryx", "ghl_only": "pms.ghl_only"}

# Settings a clinic must give ITSELF (never shared with other clinics) for its PMS. Kept here, as plain names, so the
# multi-clinic front door can check them without loading any PMS code.
REQUIRED_SETTINGS = {
    "opendental": ["OPENDENTAL_CUSTOMER_KEY"],     # or AGENT_TOKEN: the clinic's computer, no Open Dental key (ENOUGH)
    "oryx": ["ORYX_OFFICE", "ORYX_USERNAME", "ORYX_PASSWORD"],
    "ghl_only": [],                       # no practice system: no keys
}

# With this one of its own, a clinic needs none of the above (Dec 22): its computer runs the Profound program
# (pms/opendental/relay.py), which reads and writes Open Dental there without any Open Dental key, or reads Oryx there without its API (Dec 30:
# pms/oryx/window.py; the server then holds no Oryx sign-in at all).
ENOUGH = {"opendental": "AGENT_TOKEN", "oryx": "AGENT_TOKEN"}


# Other ways people write the same system (case, spaces, "_" and "-" are ignored).
ALIASES = {"od": "opendental", "opendentalsoftware": "opendental", "oryxdental": "oryx",
           "ghlonly": "ghl_only", "nopms": "ghl_only", "nopracticesystem": "ghl_only", "bookingonly": "ghl_only"}


def name(value=None):
    """The PMS name, from config.PMS unless given: "opendental" (also "Open Dental", "open_dental", "OD", empty or
    null) or "oryx". An unknown name is returned as it is, so the caller can say which one it didn't recognise."""
    if value is None:
        import config
        value = getattr(config, "PMS", "opendental")
    raw = str(value or "").strip().strip('"').strip()
    key = "".join(ch for ch in raw.lower() if ch.isalnum())
    if key in ("", "none", "null"):
        return "opendental"
    key = ALIASES.get(key, key)
    return key if key in ADAPTERS else raw.lower()


def adapter(value=None):
    n = name(value)
    if n not in ADAPTERS:
        raise ValueError(f"Unknown PMS '{n}'. Known: {', '.join(sorted(ADAPTERS))} (set CFG_PMS to one of these).")
    return importlib.import_module(ADAPTERS[n])


def capabilities(value=None):
    return adapter(value).CAPABILITIES


def make_client(value=None):
    return adapter(value).make_client()


def start(ghl, value=None):
    """Background work for a polled PMS (Oryx). Returns its client, or None when the PMS needs none."""
    a = adapter(value)
    return a.start(ghl) if hasattr(a, "start") else None


def writing(value=None):
    """A PMS that takes only some bookings (Oryx for now, pms/oryx/bookings.py): what decides which, else None. For a PMS that takes
    all of them or none see capabilities().writes_appointments."""
    try:
        a = adapter(value)
    except Exception:
        return None
    return a.writing() if hasattr(a, "writing") else None


def nudge(value=None):
    """Something changed or someone is looking: a polled PMS checks right now. Harmless for the others."""
    try:
        a = adapter(value)
    except Exception:
        return
    if hasattr(a, "nudge"):
        a.nudge()
