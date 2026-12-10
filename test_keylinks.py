"""Tests for the customer key link (Nov 23):  python test_keylinks.py
A Profound admin makes a 48-hour link on a dashboard clinic's Setup page; the clinic opens it without signing in and
sees its Open Dental customer key, a picture guide, the eConnector guide and "Test my key"."""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
if not os.path.exists(os.path.join(HERE, "launcher.py")):
    sys.path.insert(1, os.path.join(os.path.dirname(HERE), "ft2"))
ROOT = tempfile.mkdtemp()
os.environ.update(VAULT_SQLITE=os.path.join(ROOT, "vault.db"), DATABASE_URL="", DATA_ROOT=ROOT, DATA_DIR=ROOT,
                  DASHBOARD_DIR=os.path.join(ROOT, "dashboard"), DASHBOARD_SECRET_KEY="x" * 40,
                  DASHBOARD_INSECURE_COOKIES="1", DASHBOARD_CLINIC_ACCESS="1", CLINICS="welland",
                  DASHBOARD_NIGHTLY_SCAN="0", OPENDENTAL_DEVELOPER_KEY="DEVKEY")
os.environ.pop("DASHBOARD_CLINICS", None)
os.makedirs(os.path.join(ROOT, "dashboard"), exist_ok=True)

from dashboard import keylinks  # noqa: E402

# ── Task 1: the link itself ──
c = keylinks.make("od1", "boss@profound.ca")
assert len(c) >= 40 and keylinks.find(c) == "od1"
assert c not in open(os.path.join(ROOT, "dashboard", "key_links.json")).read()          # only its hash is kept
assert keylinks.find(c, now=time.time() + 48 * 3600 + 1) is None                       # 48 hours
st = keylinks.state("od1")
assert st["live"] and st["made_by"] == "boss@profound.ca" and abs(st["expires"] - st["made"] - 48 * 3600) < 2
c2 = keylinks.make("od1", "boss@profound.ca")
assert keylinks.find(c) is None and keylinks.find(c2) == "od1"                          # a new link replaces the old
assert keylinks.cancel("od1") and keylinks.find(c2) is None and not keylinks.state("od1")["live"]
for bad in ("", "x" * 5000, "../../etc", None, "é✓"):
    assert keylinks.find(bad) is None
t0 = 1_000_000.0
assert all(keylinks.allow_test("od1", now=t0) for _ in range(5)) and not keylinks.allow_test("od1", now=t0)
assert keylinks.allow_test("od1", now=t0 + 61)
c3 = keylinks.make("od1", "boss@profound.ca")
keylinks.mark_opened("od1")
keylinks.record_test("od1", True, "Connected to X.")
st = keylinks.state("od1")
assert st["opened"] and st["tested"] and st["test_ok"] is True and st["test_msg"] == "Connected to X."
assert keylinks.state("nobody") is None
print("ok  links: 48 hours, only the hash kept, a new one replaces the old, cancel, odd codes, 5 tests a minute")

# ── Task 2: testing a key with Open Dental (no network: a stand-in) ──
import requests  # noqa: E402

from dashboard import odkey  # noqa: E402

sent = []


class R:
    def __init__(self, code, body="", js=None):
        self.status_code, self.text, self._js = code, body, js

    def json(self):
        if self._js is None:
            raise ValueError("no json")
        return self._js


def fake(resp):
    def get(url, headers=None, params=None, timeout=None):
        sent.append((url, headers, params, timeout))
        if isinstance(resp, Exception):
            raise resp
        return resp
    return type("Rq", (), {"get": staticmethod(get), "RequestException": requests.RequestException})


odkey.requests = fake(R(200, js=[{"PrefName": "PracticeTitle", "ValueString": "Smiles Oakville"}]))
assert odkey.check("DEV", "CUST") == (True, "Connected to Smiles Oakville.")
assert sent[-1][1]["Authorization"] == "ODFHIR DEV/CUST" and sent[-1][0].startswith("https://api.opendental.com/api/v1/")
odkey.requests = fake(R(200, js=[]))
assert odkey.check("DEV", "CUST") == (True, "Connected.")
odkey.requests = fake(R(401, "unauthorized"))
ok, msg = odkey.check("DEV", "CUST")
assert not ok and "doesn't know this key yet" in msg and "Enabled" in msg
odkey.requests = fake(R(400, "eConnector is not running"))
ok, msg = odkey.check("DEV", "CUST")
assert not ok and "eConnector isn't answering" in msg
odkey.requests = fake(requests.Timeout("slow"))
assert odkey.check("DEV", "CUST") == (False, "Open Dental didn't answer: try again in a minute.")
odkey.requests = fake(R(500, "boom"))
ok, msg = odkey.check("DEV", "CUST")
assert not ok and "HTTP 500" in msg
assert odkey.check("", "CUST")[0] is False                                              # no developer key: no call
print("ok  Test my key: connected / key not added / eConnector down / no answer / other error, in plain words")

# ── Task 3: the Setup card, the clinic's page, the expired page ──
import html  # noqa: E402
import re  # noqa: E402

import vault  # noqa: E402

os.environ["VAULT_KEY"] = vault.make_key()
import launcher  # noqa: E402
import clinic_registry  # noqa: E402

clinic_registry.install(launcher, os.environ)
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import app as dash_app, clinics, create_app, store  # noqa: E402

KEY = "CustKey-Abc123xyz"
NS = clinic_registry.add("newsmile", "New Smile", "opendental", {}, {"OPENDENTAL_CUSTOMER_KEY": KEY}, "test")
NS2 = clinic_registry.add("second", "Second Smile", "opendental", {}, {"OPENDENTAL_CUSTOMER_KEY": "Key-Two-222"}, "test")
NO = clinic_registry.add("nokey", "No Key Dental", "opendental", {}, {"OPENDENTAL_CUSTOMER_KEY": "tmp"}, "test")
vault.put(NO, clinic_registry.SECRET, dict(vault.get(NO, clinic_registry.SECRET) or {}, OPENDENTAL_CUSTOMER_KEY=""))
clinics.PROBE = lambda cid: {"system": "Open Dental", "system_key": "opendental", "settings": {}}
dash_app._ghl_status = lambda cid: {"connected": False, "ready": True}
for email, role, cl in [("boss@profound.ca", "profound_admin", None), ("staff@profound.ca", "profound_staff", None),
                        ("admin@ns.ca", "clinic_admin", NS), ("desk@ns.ca", "clinic_viewer", NS)]:
    store.add_user(email, role, cl)
uf = os.path.join(ROOT, "dashboard", "users.json")
u = json.load(open(uf))
for e in u:
    u[e].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(u, open(uf, "w"))
app = create_app()


def tok_of(page):
    m = re.search(r'name="csrf" value="([^"]+)"', page)
    return m.group(1) if m else ""


def login(email):
    cl = app.test_client()
    cl.post("/dashboard/login", data={"email": email, "password": "pw-123456789",
                                      "csrf": tok_of(cl.get("/dashboard/login").get_data(as_text=True))})
    return cl


b = login("boss@profound.ca")
S = f"/dashboard/clinics/{NS}/setup"
page = b.get(S).get_data(as_text=True)
assert "Make a link for the clinic" in page, page[:500]
assert "Make a link for the clinic" not in b.get(f"/dashboard/clinics/{NO}/setup").get_data(as_text=True)   # no key
tok = tok_of(page)
for who in ("admin@ns.ca", "desk@ns.ca", "staff@profound.ca"):                     # only Profound admins
    w = login(who)
    r = w.post(f"/dashboard/clinics/{NS}/key-link", data={"csrf": tok_of(w.get("/dashboard/overview").get_data(as_text=True))})
    assert r.status_code == 403, (who, r.status_code)
assert keylinks.state(NS) is None
r = b.post(f"/dashboard/clinics/{NS}/key-link", data={"csrf": tok}, follow_redirects=True).get_data(as_text=True)
m = re.search(r"/dashboard/key/([A-Za-z0-9_\-]{40,})", r)
assert m and "Link made: copy it now" in r, r[:800]
code = m.group(1)
assert code not in b.get(S).get_data(as_text=True)                                   # shown once only
assert "Works until in 47 h" in re.sub(r"<[^>]+>", "", b.get(S).get_data(as_text=True))                      # the time left, not "just now"
from dashboard import ui  # noqa: E402
assert [ui.until_text(time.time() + d) for d in (30, 1830, 48 * 3600 - 5)] == ["in a moment", "in 30 min", "in 47 h"]
assert "made a key link" in [e["action"] for e in store.read_audit()]

# the clinic opens it, without signing in
anon = app.test_client()
g = anon.get(f"/dashboard/key/{code}")
gp = g.get_data(as_text=True)
assert g.status_code == 200 and KEY in gp
for words in ("Setup", "Advanced Setup", "API", "Add Key", "Enabled", "eConnector Service", "Service Manager", "Ack",
              "Test my key", 'name="robots" content="noindex"', "New Smile"):
    assert words in gp, words
assert g.headers.get("X-Robots-Tag") == "noindex, nofollow" and g.headers.get("Referrer-Policy") == "no-referrer"
for pic in re.findall(r'src="(/dashboard/static/keyguide/[^"]+\.svg(?:\?v=[0-9a-f]{10})?)"', gp) or ["none"]:
    assert anon.get(pic).status_code == 200, pic
assert len(set(re.findall(r'src="(/dashboard/static/keyguide/[^"]+\.svg(?:\?v=[0-9a-f]{10})?)"', gp))) == 10
assert "key link opened" in [e["action"] for e in store.read_audit()] and keylinks.state(NS)["opened"]
assert "Opened" in b.get(S).get_data(as_text=True)

# the key changed after the link was made: the page shows the key saved now
vault.put(NS, clinic_registry.SECRET, dict(vault.get(NS, clinic_registry.SECRET) or {}, OPENDENTAL_CUSTOMER_KEY="NewKey-999"))
clinic_registry.merge_into(os.environ)
gp = anon.get(f"/dashboard/key/{code}").get_data(as_text=True)
assert "NewKey-999" in gp and KEY not in gp

# Test my key (Open Dental stood in)
from dashboard import odkey  # noqa: E402
asked = []
odkey.check = lambda dev, cust: asked.append((dev, cust)) or (True, "Connected to New Smile Dental.")
keylinks._tries.clear()
r = anon.post(f"/dashboard/key/{code}/test", data={"csrf": tok_of(gp)}).get_data(as_text=True)
assert "Connected to New Smile Dental." in html.unescape(r) and asked[-1] == ("DEVKEY", "NewKey-999")
assert any(e["action"] == "key tested" and "ok" in e.get("detail", "") for e in store.read_audit())
assert "Connected to New Smile Dental." in html.unescape(b.get(S).get_data(as_text=True))
for _ in range(4):
    anon.post(f"/dashboard/key/{code}/test", data={"csrf": tok_of(gp)})
assert "Too many tries" in anon.post(f"/dashboard/key/{code}/test", data={"csrf": tok_of(gp)}).get_data(as_text=True)

# the key is never kept anywhere else
assert "NewKey-999" not in open(os.path.join(ROOT, "dashboard", "audit.jsonl")).read()
assert "NewKey-999" not in open(os.path.join(ROOT, "dashboard", "key_links.json")).read()

# expired, cancelled, unknown, removed clinic: the same 404 page, never the key
for bad in ("x" * 43, "short", "%2e%2e"):
    r = anon.get(f"/dashboard/key/{bad}")
    assert r.status_code == 404 and "has expired" in r.get_data(as_text=True), bad
r = anon.get("/dashboard/key/../../x")                                                # not even this page: a plain 404
assert r.status_code == 404 and "NewKey-999" not in r.get_data(as_text=True)
real_time = time.time
time.time = lambda: real_time() + 48 * 3600 + 5
r = anon.get(f"/dashboard/key/{code}")
time.time = real_time
assert r.status_code == 404 and "NewKey-999" not in r.get_data(as_text=True)
code2 = keylinks.make(NS, "boss@profound.ca")
assert anon.get(f"/dashboard/key/{code}").status_code == 404                          # replaced by the new one
r = b.post(f"/dashboard/clinics/{NS}/key-link/cancel", data={"csrf": tok}, follow_redirects=True)
assert anon.get(f"/dashboard/key/{code2}").status_code == 404
assert "cancelled a key link" in [e["action"] for e in store.read_audit()]
code3 = keylinks.make(NS, "boss@profound.ca")
vault.update(*clinic_registry.REG, lambda reg: {k: v for k, v in reg.items() if k != NS})   # clinic removed
r = anon.get(f"/dashboard/key/{code3}")
assert r.status_code == 404 and "has expired" in r.get_data(as_text=True)
# ── final review fixes ──
# odd answers from Open Dental never break the public page
odkey_real = __import__("importlib").reload(odkey)
odkey_real.requests = fake(R(200, js=["x", None]))
assert odkey_real.check("DEV", "CUST") == (True, "Connected.")
odkey_real.requests = fake(R(200, js=None))
assert odkey_real.check("DEV", "CUST") == (True, "Connected.")
odkey_real.requests = fake(UnicodeEncodeError("latin-1", "é", 0, 1, "bad"))
assert odkey_real.check("DEV", "CUSTé")[0] is False
# a hand-edited / corrupt entry: treated as expired, never an error
cx = keylinks.make("corrupt", "boss@profound.ca")
d = json.load(open(os.path.join(ROOT, "dashboard", "key_links.json")))
d["corrupt"]["expires"] = "soon"
json.dump(d, open(os.path.join(ROOT, "dashboard", "key_links.json"), "w"))
assert keylinks.find(cx) is None and keylinks.state("corrupt")["live"] is False
# cancel: Profound admins only
code5 = keylinks.make(NS2, "boss@profound.ca")
for who in ("admin@ns.ca", "desk@ns.ca", "staff@profound.ca"):
    w = login(who)
    r = w.post(f"/dashboard/clinics/{NS2}/key-link/cancel", data={"csrf": tok_of(w.get("/dashboard/overview").get_data(as_text=True))})
    assert r.status_code == 403, (who, r.status_code)
assert keylinks.find(code5) == NS2
# the made link is shown in the answer itself, never kept in the (readable) session cookie
r = b.post(f"/dashboard/clinics/{NS2}/key-link", data={"csrf": tok})
body = r.get_data(as_text=True)
m = re.search(r"/dashboard/key/([A-Za-z0-9_\-]{40,})", body)
assert r.status_code == 200 and m and "Link made: copy it now" in body
with b.session_transaction() as sess:
    assert m.group(1) not in json.dumps(dict(sess), default=str)
code6 = m.group(1)
# opened: recorded and audited once, not on every view (link previews, reloads)
before = [e["action"] for e in store.read_audit()].count("key link opened")
for _ in range(3):
    assert anon.get(f"/dashboard/key/{code6}").status_code == 200
assert [e["action"] for e in store.read_audit()].count("key link opened") == before + 1
# opening the test address directly (a reload, a bookmark) goes back to the page
r = anon.get(f"/dashboard/key/{code6}/test")
assert r.status_code in (302, 303) and r.headers["Location"].endswith(f"/dashboard/key/{code6}")
gp6 = anon.get(f"/dashboard/key/{code6}").get_data(as_text=True)
assert "Profound's dashboard shows" in gp6 and re.search(r"(EST|EDT|ET|UTC)", gp6)
# removing the clinic cancels its link at once
dash_app.golive.od_events = lambda *a, **k: {}
r = b.post(f"/dashboard/clinics/{NS2}/remove", data={"csrf": tok, "confirm": NS2})
assert r.status_code == 200 and keylinks.find(code6) is None, r.status_code
print("ok  review fixes: odd Open Dental answers, corrupt entries, cancel rights, link not in the cookie, one 'opened',")
print("    the test address reloads to the page, removing a clinic cancels its link")
print("ok  Setup card (Profound admins only, link shown once), clinic page (key, steps, eConnector, pictures, test),")
print("    expired / cancelled / unknown / removed clinic: the same 404, the key never stored or logged")

shutil.rmtree(ROOT, ignore_errors=True)
print("\nALL KEY LINK TESTS PASSED")
