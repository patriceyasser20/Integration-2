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
pretty = json.dumps(json.loads(ev("ContactUpdate", "LOC-WELLAND", "w5")), indent=2).encode()   # sent with spaces,
compact = json.dumps(json.loads(pretty), separators=(",", ":")).encode()                       # signed compact
assert c.post("/events/crm", data=pretty, headers={"X-GHL-Signature": base64.b64encode(priv.sign(compact)).decode()},
              content_type="application/json").status_code == 200
d = load()
assert d["welland"]["counts"] == {"ContactUpdate": 2} and d["welland"]["last"][0]["checked"] == "signature OK"
body = ev("AppointmentCreate", "LOC-NOBODY", "w4")
c.post("/events/crm", data=body, headers={"X-GHL-Signature": base64.b64encode(priv.sign(body)).decode()},
       content_type="application/json")
assert load()["(unknown location)"]["counts"] == {"AppointmentCreate": 1}
assert c.get("/events/crm").status_code == 405
# ── passing events on to a clinic that switched it on (GHL_EVENTS = app), with the workflows' filters ──────────
import threading  # noqa: E402
import time  # noqa: E402
import types  # noqa: E402
from http.server import BaseHTTPRequestHandler, HTTPServer  # noqa: E402

import launcher  # noqa: E402

got = []


class FakeClinic(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        got.append((self.path, json.loads(body)))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *a):
        pass


srv = HTTPServer(("127.0.0.1", 0), FakeClinic)
threading.Thread(target=srv.serve_forever, daemon=True).start()
launcher.CLINICS["demo"] = types.SimpleNamespace(port=srv.server_port)
os.environ.update(DEMO__WEBHOOK_SECRET="demo-secret")


def send(kind, wid, **fields):
    body = json.dumps(dict({"type": kind, "locationId": "LOC-DEMO", "webhookId": wid}, **fields)).encode()
    return c.post("/events/crm", data=body, content_type="application/json",
                  headers={"X-GHL-Signature": base64.b64encode(priv.sign(body)).decode()})


send("OpportunityStageUpdate", "f0", id="OPP-0", contactId="CON-0")
time.sleep(0.5)
assert got == []                                                     # switch off: observe only
os.environ["DEMO__CFG_GHL_EVENTS"] = "app"
send("OpportunityStageUpdate", "f1", id="OPP-1", contactId="CON-1")
send("OpportunityDelete", "f2", id="OPP-2")                          # not passed on (the workflows didn't)
send("ContactUpdate", "f3", id="CON-3", tags=["vip"])                # no sync tag: not passed on
send("ContactUpdate", "f4", id="CON-4", tags=["Sync to Open Dental"])
send("AppointmentCreate", "f5", appointment={"id": "APT-5", "contactId": "CON-5", "title": "Cleaning"})
send("AppointmentCreate", "f6", appointment={"id": "APT-6", "title": "Busy (Open Dental)"})   # a block: no patient
send("AppointmentUpdate", "f7", appointment={"id": "APT-7", "contactId": "CON-7"})
body = json.dumps({"type": "OpportunityCreate", "locationId": "LOC-DEMO", "webhookId": "f8", "id": "OPP-8"}).encode()
c.post("/events/crm", data=body, content_type="application/json")   # unsigned: refused, never passed on
for _ in range(40):
    if len(got) >= 4:
        break
    time.sleep(0.1)
time.sleep(0.3)
paths = {p_ for p_, _ in got}
assert paths == {"/ghl?secret=demo-secret"}, paths
sent = sorted(json.dumps(b, sort_keys=True) for _, b in got)
assert sent == sorted(json.dumps(x, sort_keys=True) for x in [
    {"opportunity_id": "OPP-1", "contact_id": "CON-1"}, {"contact_id": "CON-4"},
    {"appointment_id": "APT-5", "contact_id": "CON-5"}, {"appointment_id": "APT-7", "contact_id": "CON-7"}]), sent
assert load()["demo"]["forwarded"] == 4
srv.shutdown()
print("ok  passed on only when switched on, only signed events, with the workflows' filters")
shutil.rmtree(ROOT, ignore_errors=True)
print("ok  GHL app events: signature checked, matched to the clinic by location, counted once, no personal data kept")
print("\nALL APP EVENTS TESTS PASSED")
