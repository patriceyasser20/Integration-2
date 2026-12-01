"""Tests for phase 3, steps 3 and 4: the encrypted vault and Connect GHL. No GHL, no Postgres (a local SQLite file
stands in for the database), no real clinic.

    python test_phase3.py
"""
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(VAULT_SQLITE=os.path.join(ROOT, "vault.db"), VAULT_KEY="", DATABASE_URL="",
                  DATA_ROOT=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"),
                  DASHBOARD_SECRET_KEY="x" * 40, DASHBOARD_INSECURE_COOKIES="1", DASHBOARD_CLINICS="welland",
                  GHL_APP_CLIENT_ID="", GHL_APP_CLIENT_SECRET="")

import vault  # noqa: E402

def _pg_worker(calls, i):
    """One separate process asking for a token while the stored one has run out."""
    class OneShot:
        def post(self, url, data=None, headers=None, timeout=None):
            with open(calls, "a") as f:
                f.write(data["refresh_token"] + "\n")
            time.sleep(0.3)
            return Resp(200, {"access_token": "NEW", "refresh_token": "PR1", "expires_in": 86399})
    ghl_oauth._CACHE.clear()
    assert ghl_oauth.access_token("pgtest", http=OneShot()) == "NEW"


# ── the vault ───────────────────────────────────────────────────────────────────────────────────────────────────
assert not vault.configured()
try:
    vault.put("welland", "x", 1)
    raise SystemExit("a missing key must stop it")
except vault.VaultError:
    pass
os.environ["VAULT_KEY"] = vault.make_key()
assert vault.configured()
vault.put("welland", "ghl_oauth", {"access_token": "SECRET-ACCESS-123", "n": 1})
assert vault.get("welland", "ghl_oauth") == {"access_token": "SECRET-ACCESS-123", "n": 1}
assert vault.get("welland", "nothing") is None and vault.get("aroma", "ghl_oauth") is None
raw = open(os.environ["VAULT_SQLITE"], "rb").read()
assert b"SECRET-ACCESS-123" not in raw                                   # only unreadable bytes in the database
assert [n for n, _ in vault.names("welland")] == ["ghl_oauth"]
good_key = os.environ["VAULT_KEY"]
os.environ["VAULT_KEY"] = vault.make_key()
try:
    vault.get("welland", "ghl_oauth")
    raise SystemExit("another key must not read it")
except vault.VaultError as e:
    assert "SECRET" not in str(e)
os.environ["VAULT_KEY"] = good_key
vault.delete("welland", "ghl_oauth")
assert vault.get("welland", "ghl_oauth") is None
print("ok  the vault: encrypted at rest, unreadable with another key, never in an error message")

# ── tokens: refreshed once, in one locked step ─────────────────────────────────────────────────────────────────
import ghl_oauth  # noqa: E402

os.environ.update(GHL_APP_CLIENT_ID="cid-1", GHL_APP_CLIENT_SECRET="csecret-1")


class Resp:
    def __init__(self, code, body):
        self.status_code, self.body = code, body

    def json(self):
        return self.body


class FakeGHL:
    """Plays GHL's token endpoint: each refresh token works once (like the real one)."""

    def __init__(self):
        self.calls, self.valid, self.n, self.lock = [], {"ref-0-fake-token"}, 0, threading.Lock()

    def post(self, url, data=None, headers=None, timeout=None):
        assert url == ghl_oauth.TOKEN_URL and data["client_secret"] == "csecret-1"
        with self.lock:
            self.calls.append(dict(data))
            time.sleep(0.05)
            if data["grant_type"] == "authorization_code":
                if data["code"] != "good-code":
                    return Resp(400, {"error": "invalid_grant", "error_description": "bad code"})
                self.n += 1
                self.valid.add(f"ref-{self.n}-fake-token")
                return Resp(200, {"access_token": f"acc-{self.n}-fake-token", "refresh_token": f"ref-{self.n}-fake-token", "expires_in": 86399,
                                  "locationId": self.location, "companyId": "co1", "userType": "Location"})
            rt = data["refresh_token"]
            if rt not in self.valid:
                return Resp(400, {"error": "invalid_grant", "error_description": "refresh token already used"})
            self.valid.discard(rt)
            self.n += 1
            self.valid.add(f"ref-{self.n}-fake-token")
            return Resp(200, {"access_token": f"acc-{self.n}-fake-token", "refresh_token": f"ref-{self.n}-fake-token", "expires_in": 86399})

    def get(self, url, headers=None, timeout=None):
        return Resp(200, {"location": {"name": "Welland Test Sub-account"}})


g = FakeGHL()
g.location = "LOC-WELLAND"
vault.put("welland", "ghl_oauth", {"access_token": "acc-0-fake-token", "refresh_token": "ref-0-fake-token", "expires_at": time.time() - 5,
                                   "location_id": "LOC-WELLAND"})
got = []
threads = [threading.Thread(target=lambda: got.append(ghl_oauth.access_token("welland", http=g))) for _ in range(5)]
[t.start() for t in threads]
[t.join() for t in threads]
refreshes = [c for c in g.calls if c["grant_type"] == "refresh_token"]
assert len(refreshes) == 1 and set(got) == {"acc-1-fake-token"}, (refreshes, got)    # 5 at once: ONE refresh, all get A1
assert vault.get("welland", "ghl_oauth")["refresh_token"] == "ref-1-fake-token"        # the new single-use token is kept
assert ghl_oauth.access_token("welland", http=g) == "acc-1-fake-token" and len(g.calls) == 1   # still fresh: no call at all
ghl_oauth._CACHE.clear()
r = vault.get("welland", "ghl_oauth")
vault.put("welland", "ghl_oauth", dict(r, expires_at=time.time() + 60))  # 1 minute left: refreshed ahead of time
assert ghl_oauth.access_token("welland", http=g) == "acc-2-fake-token"
ghl_oauth._CACHE.clear()
r = vault.get("welland", "ghl_oauth")
vault.put("welland", "ghl_oauth", dict(r, expires_at=0, refresh_token="R-used"))
try:
    ghl_oauth.access_token("welland", http=g)
    raise SystemExit("a used refresh token must fail")
except ghl_oauth.OAuthError as e:
    assert "connect GHL again" in str(e) and "csecret" not in str(e)
assert vault.get("welland", "ghl_oauth")["refresh_token"] == "R-used"   # a failed refresh changes nothing
try:
    ghl_oauth.access_token("aroma", http=g)
    raise SystemExit("not connected must fail")
except ghl_oauth.OAuthError as e:
    assert "isn't connected" in str(e)
vault.delete("welland", "ghl_oauth")
u = ghl_oauth.install_url("https://x.example/dashboard/connect/crm/callback", "st4te")
assert "version_id=cid" in u                                              # GHL: "noAppVersionIdFound" without it
assert "client_id=cid-1" in u and "state=st4te" in u and "contacts.write" in u.replace("+", " ").replace("%2F", "/")
print("ok  tokens: 5 calls at once make ONE refresh; refreshed 10 min early; a used refresh token fails safely")

# ── the dashboard: Connect GHL ─────────────────────────────────────────────────────────────────────────────────
from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import clinics, create_app, store  # noqa: E402

clinics.PROBE = lambda cid: {"system": "Open Dental", "system_key": "opendental", "value_mode": "fees",
                             "settings": {"GHL_LOCATION_ID": {"secret": False, "value": "LOC-WELLAND"}}}
os.makedirs(os.path.join(ROOT, "welland"), exist_ok=True)
store.add_user("boss@profoundmarketing.com", "profound_admin")
store.add_user("staff@profoundmarketing.com", "profound_staff")
users = json.load(open(os.path.join(ROOT, "dashboard", "users.json")))
for e in users:
    users[e].update(hash=generate_password_hash("pw-123456789"), must_change=False)
json.dump(users, open(os.path.join(ROOT, "dashboard", "users.json"), "w"))
app = create_app()
app.config["TESTING"] = True
real_post, real_get = ghl_oauth.requests_post if hasattr(ghl_oauth, "requests_post") else None, None
import requests  # noqa: E402
requests.post, requests.get = g.post, g.get                              # every GHL call in the routes -> the fake


def csrf_of(resp):
    m = re.search(r'name="csrf" value="([^"]+)"', resp.get_data(as_text=True))
    return m.group(1) if m else ""


def login(c, email):
    c.post("/dashboard/login", data={"email": email, "password": "pw-123456789", "csrf": csrf_of(c.get("/dashboard/login"))})


s = app.test_client()
login(s, "staff@profoundmarketing.com")
assert s.post("/dashboard/opendental/welland/connect/ghl", data={"csrf": csrf_of(s.get("/dashboard/overview"))}).status_code == 403
a = app.test_client()
login(a, "boss@profoundmarketing.com")
page = a.get("/dashboard/opendental/welland/config").get_data(as_text=True)
assert "Not connected" in page and "Connect GHL" in page
tok = csrf_of(a.get("/dashboard/opendental/welland/config"))
r = a.post("/dashboard/opendental/welland/connect/ghl", data={"csrf": tok, "action": "connect"})
assert r.status_code == 302 and r.headers["Location"].startswith(ghl_oauth.CHOOSE_URL)
state = re.search(r"state=([^&]+)", r.headers["Location"]).group(1)
assert a.get(f"/dashboard/connect/crm/callback?code=good-code&state=WRONG").status_code == 400   # forged / old link
assert vault.get("welland", "ghl_oauth") is None
r = a.post("/dashboard/opendental/welland/connect/ghl", data={"csrf": tok, "action": "connect"})
state = re.search(r"state=([^&]+)", r.headers["Location"]).group(1)
g.location = "LOC-SOMEONE-ELSE"                                          # the wrong sub-account picked in GHL
r = a.get(f"/dashboard/connect/crm/callback?code=good-code&state={state}")
assert r.status_code == 400 and "Nothing was saved" in r.get_data(as_text=True)
assert vault.get("welland", "ghl_oauth") is None
r = a.post("/dashboard/opendental/welland/connect/ghl", data={"csrf": tok, "action": "connect"})
state = re.search(r"state=([^&]+)", r.headers["Location"]).group(1)
g.location = "LOC-WELLAND"
r = a.get(f"/dashboard/connect/crm/callback?code=good-code&state={state}")
assert r.status_code == 200 and "Welland Test Sub-account" in r.get_data(as_text=True), r.get_data(as_text=True)[:400]
saved = vault.get("welland", "ghl_oauth")
assert saved["location_id"] == "LOC-WELLAND" and saved["connected_by"] == "boss@profoundmarketing.com"
assert a.get(f"/dashboard/connect/crm/callback?code=good-code&state={state}").status_code == 400   # used once only
page = a.get("/dashboard/opendental/welland/config").get_data(as_text=True)
assert "Connected to sub-account" in page and "LOC-WELLAND" in page and saved["access_token"] not in page
assert saved["refresh_token"] not in page
assert "still signs in with the older private token" in page and "WELLAND__CFG_GHL_AUTH" in page
json.dump({"wanted": "app", "using": "app", "error": None}, open(os.path.join(ROOT, "welland", "ghl_auth.json"), "w"))
assert "The sync signs in with this connection" in a.get("/dashboard/opendental/welland/config").get_data(as_text=True)
json.dump({"wanted": "app", "using": "private", "error": "the vault is down"},
          open(os.path.join(ROOT, "welland", "ghl_auth.json"), "w"))
assert "the vault is down" in a.get("/dashboard/opendental/welland/config").get_data(as_text=True)
acts = [e["action"] for e in store.read_audit()]
assert "connected GHL" in acts and "GHL connect failed" in acts
a.post("/dashboard/opendental/welland/connect/ghl", data={"csrf": tok, "action": "disconnect"})
assert vault.get("welland", "ghl_oauth") is None and "disconnected GHL" in [e["action"] for e in store.read_audit()]
print("ok  Connect GHL: Profound admin only, state checked once, the wrong sub-account refused, tokens never shown")

# ── optional: the same against a real Postgres, with SEPARATE processes refreshing at once ─────────────────────
PG = os.environ.get("TEST_DATABASE_URL", "")
if PG:
    import multiprocessing as mp
    os.environ.pop("VAULT_SQLITE", None)
    os.environ["DATABASE_URL"] = PG
    vault.put("pgtest", "x", {"v": "SECRET-PG"})
    assert vault.get("pgtest", "x") == {"v": "SECRET-PG"}
    import psycopg
    raw = psycopg.connect(PG).execute("SELECT value FROM connector.vault WHERE clinic='pgtest'").fetchone()[0]
    assert b"SECRET-PG" not in bytes(raw)
    calls = os.path.join(ROOT, "refresh_calls.txt")
    vault.put("pgtest", "ghl_oauth", {"access_token": "OLD", "refresh_token": "PR0", "expires_at": 0})
    procs = [mp.get_context("fork").Process(target=_pg_worker, args=(calls, i)) for i in range(6)]
    [p_.start() for p_ in procs]
    [p_.join(30) for p_ in procs]
    assert all(p_.exitcode == 0 for p_ in procs), [p_.exitcode for p_ in procs]
    assert len(open(calls).read().split()) == 1, open(calls).read()   # 6 processes: ONE refresh
    vault.delete("pgtest", "x"); vault.delete("pgtest", "ghl_oauth")
    print("ok  Postgres: encrypted at rest; 6 separate processes at once make ONE refresh (row lock)")

shutil.rmtree(ROOT, ignore_errors=True)
print("\nALL PHASE 3 (STEPS 3-4) TESTS PASSED")
