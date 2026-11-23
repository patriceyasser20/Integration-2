"""Test my key: asks Open Dental one small thing (the practice's name) with Profound's developer key and the clinic's
customer key, and says in plain words whether it worked. Keys are never logged or returned."""
import requests

URL = "https://api.opendental.com/api/v1/preferences"

NOT_ADDED = ("Open Dental doesn't know this key yet: check steps 3 and 4 (Add Key, then Save) and that Enabled is "
             "ticked.")
NO_ECONNECTOR = ("Open Dental can't reach your office: the eConnector isn't answering. See \"Keep the eConnector "
                 "running\" below.")
NO_ANSWER = "Open Dental didn't answer: try again in a minute."


def check(dev_key, cust_key):
    """(ok, message)."""
    if not dev_key or not cust_key:
        return False, "Profound's side isn't set up for this test yet: tell Profound."
    try:
        r = requests.get(URL, headers={"Authorization": f"ODFHIR {dev_key}/{cust_key}"},
                         params={"PrefName": "PracticeTitle"}, timeout=20)
    except Exception:          # no answer, or a key that can't even be sent (odd characters): never an error page
        return False, NO_ANSWER
    if r.status_code == 200:
        try:
            rows = r.json()
        except ValueError:
            rows = None
        row = rows[0] if isinstance(rows, list) and rows else rows
        title = str(row.get("ValueString") or "").strip()[:80] if isinstance(row, dict) else ""
        return True, f"Connected to {title}." if title else "Connected."
    if r.status_code in (401, 403):
        return False, NOT_ADDED
    if r.status_code == 400 or "econnector" in (r.text or "").lower():
        return False, NO_ECONNECTOR
    return False, f"Open Dental answered with an error (HTTP {r.status_code}). Try again, or tell Profound."
