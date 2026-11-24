"""Tests for ghl_auth.py: which token the sync signs in to GHL with. No GHL, no Postgres (SQLite stands in).

    python test_ghl_auth.py
"""
import json
import os
import sys
import tempfile
import time
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.chdir(ROOT)                                     # like a clinic's own folder
os.environ.update(CLINIC_ID="demo", VAULT_SQLITE=os.path.join(ROOT, "v.db"), DATABASE_URL="",
                  GHL_APP_CLIENT_ID="app1-x", GHL_APP_CLIENT_SECRET="s")
config = types.SimpleNamespace(GHL_PRIVATE_TOKEN="PRIVATE-TOKEN", GHL_AUTH="")
sys.modules["config"] = config

import vault  # noqa: E402

os.environ["VAULT_KEY"] = vault.make_key()
import ghl_auth  # noqa: E402
import ghl_oauth  # noqa: E402

logs = []
ghl_auth.log = logs.append


def state():
    return json.load(open("ghl_auth.json"))


# default: the private token, exactly as before
h = ghl_auth.attach({"Version": "v"})
assert h["Authorization"] == "Bearer PRIVATE-TOKEN" and ghl_auth._HEADERS == [] and not logs
assert state()["using"] == "private" and state()["wanted"] == "private"

# app wanted but not connected: the private token, one WARNING, the dashboard told why
config.GHL_AUTH = "app"
h = ghl_auth.attach({})
assert h["Authorization"] == "Bearer PRIVATE-TOKEN"
assert len(logs) == 1 and "WARNING" in logs[0] and "private token" in logs[0]
assert state()["using"] == "private" and state()["wanted"] == "app" and "isn't connected" in state()["error"]
ghl_auth.current()
assert len(logs) == 1                                          # the same problem again: not logged every minute

# connected: the app token, and every client's headers follow a renewal
vault.put("demo", "ghl_oauth", {"access_token": "APP-1", "refresh_token": "R", "expires_at": time.time() + 86000})
ghl_oauth._CACHE.clear()
assert ghl_auth.current() == ("APP-1", "app") and "using the Connect GHL token" in logs[-1]
assert state()["using"] == "app" and state()["error"] is None
h2 = ghl_auth.attach({})
assert h2["Authorization"] == "Bearer APP-1"
vault.put("demo", "ghl_oauth", {"access_token": "APP-2", "refresh_token": "R", "expires_at": time.time() + 86000})
ghl_oauth._CACHE.clear()
tok, _ = ghl_auth.current()
ghl_auth._apply(tok)                                           # what the minute check does
assert h["Authorization"] == "Bearer APP-2" and h2["Authorization"] == "Bearer APP-2"
assert "APP-" not in open("ghl_auth.json").read()              # the token itself is never written to the file

# the vault breaks (wrong key): back to the private token, the sync keeps going
os.environ["VAULT_KEY"] = vault.make_key()
ghl_oauth._CACHE.clear()
assert ghl_auth.current() == ("PRIVATE-TOKEN", "private") and "WARNING" in logs[-1]
assert ghl_auth.has_credentials()
config.GHL_PRIVATE_TOKEN = ""
assert not ghl_auth.has_credentials()                          # nothing at all: GHLClient refuses to start, as before
config.GHL_PRIVATE_TOKEN = "SOMEONE-ELSES-DEFAULT"                # config.py's default, another clinic's
os.environ["CLINIC_CHILD"] = "1"
assert ghl_auth._private() == ""                                       # a clinic with no token of its own: none
os.environ["GHL_PRIVATE_TOKEN"] = "OWN"
assert ghl_auth._private() == "OWN"
del os.environ["CLINIC_CHILD"], os.environ["GHL_PRIVATE_TOKEN"]

# the private token was removed (app only) and the app connection fails: said plainly, no "private token meanwhile"
os.environ["CLINIC_CHILD"] = "1"
assert ghl_auth.current() == ("", "none")
assert "no private token" in logs[-1] and "Connect GHL again" in logs[-1] and "meanwhile" not in logs[-1], logs[-1]
assert state()["using"] == "none" and state()["wanted"] == "app"
del os.environ["CLINIC_CHILD"]
print("ok  GHL sign-in: private by default; app when connected; back to private (with one warning) when it fails")
print("\nALL GHL SIGN-IN TESTS PASSED")
