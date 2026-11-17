"""Tests for dashboard/events.py: GHL app events in observe mode. No GHL; a key made here stands in for GHL's.

    python test_events.py
"""
import base64
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", CLINICS="demo,welland", DEMO__GHL_LOCATION_ID="LOC-DEMO",
                  WELLAND__GHL_LOCATION_ID="LOC-WELLAND", GHL_WEBHOOK_PUBLIC_KEY="")
os.environ.pop("DASHBOARD_CLINICS", None)

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from flask import Flask  # noqa: E402

from dashboard import register  # noqa: E402
from dashboard.events import load  # noqa: E402

app = Flask(__name__)
register(app)
c = app.test_client()


def ev(kind, loc, wid, **more):
    return json.dumps(dict({"type": kind, "locationId": loc, "id": "opp-1", "webhookId": wid,
                            "email": "secret.person@example.com", "contact": {"name": "Secret Person"}}, **more)).encode()


# no public key yet: counted as "not checked"
assert c.post("/events/crm", data=ev("OpportunityStageUpdate", "LOC-DEMO", "w1"), content_type="application/json").status_code == 200
assert c.post("/events/crm", data=ev("OpportunityStageUpdate", "LOC-DEMO", "w1"), content_type="application/json").get_json()["repeat"]
d = load()
assert d["demo"]["counts"] == {"OpportunityStageUpdate": 1} and d["demo"]["last"][0]["checked"].startswith("not checked")
assert "email" in d["demo"]["fields"]["OpportunityStageUpdate"] and "contact.name" in d["demo"]["fields"]["OpportunityStageUpdate"]
raw = open(os.path.join(ROOT, "dashboard", "app_events.json")).read()
assert "secret.person" not in raw and "Secret Person" not in raw          # field NAMES only, never values

# with GHL's public key: signed events pass, anything else is refused
priv = Ed25519PrivateKey.generate()
pem = priv.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
os.environ["GHL_WEBHOOK_PUBLIC_KEY"] = pem.decode()
body = ev("ContactUpdate", "LOC-WELLAND", "w2")
sig = base64.b64encode(priv.sign(body)).decode()
assert c.post("/events/crm", data=body, headers={"X-GHL-Signature": sig}, content_type="application/json").status_code == 200
assert c.post("/events/crm", data=body, content_type="application/json").status_code == 401            # unsigned
forged = ev("ContactUpdate", "LOC-WELLAND", "w3")
assert c.post("/events/crm", data=forged, headers={"X-GHL-Signature": sig}, content_type="application/json").status_code == 401
d = load()
assert d["welland"]["counts"] == {"ContactUpdate": 1} and d["welland"]["last"][0]["checked"] == "signature OK"
body = ev("AppointmentCreate", "LOC-NOBODY", "w4")
c.post("/events/crm", data=body, headers={"X-GHL-Signature": base64.b64encode(priv.sign(body)).decode()},
       content_type="application/json")
assert load()["(unknown location)"]["counts"] == {"AppointmentCreate": 1}
assert c.get("/events/crm").status_code == 405
shutil.rmtree(ROOT, ignore_errors=True)
print("ok  GHL app events: signature checked, matched to the clinic by location, counted once, no personal data kept")
print("\nALL APP EVENTS TESTS PASSED")
