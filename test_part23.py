"""GHL's webhook key rotation (Dec 21, 2026), alerts for refused events, 16 request threads (Dec 4, part 23):
    python test_part23.py
GHL signs its app events with a new Ed25519 key from Dec 21. Until then it still uses the old one, so the server
accepts either: GHL_WEBHOOK_PUBLIC_KEY (the one in use) and GHL_WEBHOOK_PUBLIC_KEY_2 (the next one). Events GHL sends
that are refused for their signature (5+ in an hour) email the owner (server_alerts.py). Each clinic's process
answers 16 requests at a time (was waitress's default 4)."""
import base64
import json
import os
import re
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", CLINICS="demo", DEMO__GHL_LOCATION_ID="LOC-DEMO",
                  GHL_WEBHOOK_PUBLIC_KEY="", GHL_WEBHOOK_PUBLIC_KEY_2="")
os.environ.pop("DASHBOARD_CLINICS", None)

from cryptography.hazmat.primitives import serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: E402
from flask import Flask  # noqa: E402

from dashboard import events, register  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        failed += 1


app = Flask(__name__)
register(app)
c = app.test_client()
old, new, other = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()


def pem(k):
    return k.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def bare(k):    # the key as GHL's email shows it: the base64 alone, no BEGIN/END lines
    return "".join(pem(k).strip().splitlines()[1:-1])


def post(k, wid):
    body = json.dumps({"type": "ContactUpdate", "locationId": "LOC-DEMO", "webhookId": wid}).encode()
    return c.post("/events/crm", data=body, headers={"X-GHL-Signature": base64.b64encode(k.sign(body)).decode()},
                  content_type="application/json").status_code


print("--- either key, during the switch")
os.environ["GHL_WEBHOOK_PUBLIC_KEY"] = pem(old)
check("only the key in use: its events pass, the new key's are refused", post(old, "a1") == 200 and post(new, "a2") == 401)
os.environ["GHL_WEBHOOK_PUBLIC_KEY_2"] = bare(new)
check("the next key added (as GHL's email shows it): both pass, a stranger's still refused",
      post(old, "a3") == 200 and post(new, "a4") == 200 and post(other, "a5") == 401)
os.environ["GHL_WEBHOOK_PUBLIC_KEY"], os.environ["GHL_WEBHOOK_PUBLIC_KEY_2"] = pem(new), ""
check("after the 21st (the new key moved over, _2 emptied): only the new key", post(new, "a6") == 200
      and post(old, "a7") == 401)
os.environ["GHL_WEBHOOK_PUBLIC_KEY"] = pem(old) + "\n" + pem(new)
check("two keys pasted in one setting: both work too", post(old, "a8") == 200 and post(new, "a9") == 200)
os.environ["GHL_WEBHOOK_PUBLIC_KEY"] = "not a key"
os.environ["GHL_WEBHOOK_PUBLIC_KEY_2"] = pem(new)
check("a broken key doesn't stop the good one", post(new, "a10") == 200 and post(old, "a11") == 401)
os.environ["GHL_WEBHOOK_PUBLIC_KEY"] = os.environ["GHL_WEBHOOK_PUBLIC_KEY_2"] = ""
check("no key at all: as before, accepted unchecked", post(other, "a12") == 200)

print("--- refused events are counted for the alert email")
events._REFUSED.clear()
os.environ["GHL_WEBHOOK_PUBLIC_KEY"] = pem(old)
for i in range(5):
    post(new, f"r{i}")
check("each refused event counted (when)", events.refused_since(time.time() - 3600) == 5)
check("... older ones don't count", events.refused_since(time.time() + 1) == 0)
import server_alerts as sa  # noqa: E402
sa._started[0] = time.time() - 3600
w = sa.check({}, ROOT, refused=5)
check("5 in an hour: the owner is emailed (what to check)", "ghl_signature" in w and "GHL_WEBHOOK_PUBLIC_KEY" in
      w["ghl_signature"][1] and "5" in w["ghl_signature"][1])
check("4: not (a stray one isn't worth an email)", "ghl_signature" not in sa.check({}, ROOT, refused=4))
seen = []
real = sa.problem
sa.problem = lambda key, title, text, now=None, kind="problem": seen.append(key)
sa._started[0] = time.time() - 3600
sa.tick({}, ROOT)
sa.problem = real
check("the watchdog's look counts them itself (this hour's refused events)", "ghl_signature" in seen)

print("--- 16 request threads per clinic")
src = open(os.path.join(HERE, "webhook_server.py"), encoding="utf-8").read()
check("each clinic's process answers 16 requests at a time",
      re.search(r'serve\(app, host="0\.0\.0\.0", port=port, threads=16\)', src) is not None)

shutil.rmtree(ROOT, ignore_errors=True)
if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 23 TESTS PASSED")
