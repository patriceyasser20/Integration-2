"""Tests for dashboard/odsubs.py against a stand-in Open Dental API (no network):  python test_odsubs.py"""
import io
import json
import os
import sys
import types
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.modules["envconfig"] = types.SimpleNamespace(apply=lambda: None)
sys.modules["config"] = types.SimpleNamespace(OPENDENTAL_DEVELOPER_KEY="DEV", OPENDENTAL_CUSTOMER_KEY="CUST",
                                              OPENDENTAL_BASE_URL="https://od.test/api/v1")
SUBS = [{"SubscriptionNum": 4, "WatchTable": "Appointment", "PollingSeconds": 10,
         "EndPointUrl": "https://profound-connector.onrender.com/c/demo/opendental/appointments/"},
        {"SubscriptionNum": 6, "WatchTable": "Appointment", "PollingSeconds": 10,           # Demo: still runs here
         "EndPointUrl": "https://profound-connector.onrender.com/c/od897308/opendental/appointments/"},
        {"SubscriptionNum": 7, "WatchTable": "Appointment", "PollingSeconds": 10,           # no clinic in the address
         "EndPointUrl": "https://profound-connector.onrender.com/opendental/appointments/"},
        {"SubscriptionNum": 5, "WatchTable": "Appointment", "PollingSeconds": 5,
         "EndPointUrl": "https://someone-else.example/hook/"}]
CALLS = []
LOGS = []          # Open Dental's securitylogs of OUR API calls: CompName = the clinic's eConnector computer


class R:
    def __init__(self, code, body=None):
        self.status_code, self.body, self.text = code, body, json.dumps(body)

    def json(self):
        return self.body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


def get(url, headers, timeout):
    assert headers["Authorization"] == "ODFHIR DEV/CUST"
    if url.endswith("/securitylogs"):
        return R(200, [dict(x) for x in LOGS])
    return R(200, [dict(s) for s in SUBS])


def put(url, headers, json, timeout):
    num = int(url.rsplit("/", 1)[1])
    CALLS.append(("put", num, json))
    for s in SUBS:
        if s["SubscriptionNum"] == num:
            s.update(json)
    return R(200, {})


def post(url, headers, json, timeout):
    CALLS.append(("post", json))
    SUBS.append(dict(json, SubscriptionNum=10 + len(SUBS)))
    return R(201, {})


def delete(url, headers, timeout):
    num = int(url.rsplit("/", 1)[1])
    CALLS.append(("delete", num))
    SUBS[:] = [s for s in SUBS if s["SubscriptionNum"] != num]
    return R(200, {})


sys.modules["requests"] = types.SimpleNamespace(get=get, post=post, delete=delete, put=put)
from dashboard import odsubs  # noqa: E402

BASE = "https://profound-connector.onrender.com"


def run(action, live="od714653,od897308,welland"):
    sys.argv = ["odsubs", action, BASE, "od714653"] + ([live] if live is not None else [])
    buf = io.StringIO()
    with redirect_stdout(buf):
        odsubs.main()
    out = buf.getvalue()
    assert "CUST" not in out and "DEV" not in out                 # never prints keys
    return json.loads(out)


kinds = lambda r: sorted(x["kind"] for x in r["rows"])
r = run("list")
assert not r["ok"] and CALLS == [] and kinds(r) == ["a removed clinic (old address)", "another clinic on this server",
                                                     "another server", "this server, no clinic in the address"]
r = run("add")
assert r["ok"] and [c[1]["WatchTable"] for c in CALLS] == ["Appointment", "AppointmentDeleted"]
assert CALLS[0][1] == {"WatchTable": "Appointment", "PollingSeconds": 10,
                       "EndPointUrl": f"{BASE}/c/od714653/opendental/appointments/"}
assert CALLS[1][1]["EndPointUrl"] == f"{BASE}/c/od714653/opendental/deleted/"
run("add")
assert len(CALLS) == 2                                            # already there: nothing added twice
assert "error" in run("clean", live=None) and "error" in run("clean", live="")        # no list: nothing cleaned
assert "error" in run("clean", live="welland") and len(CALLS) == 2                    # incomplete list: nothing
r = run("clean")
assert CALLS[-1] == ("delete", 4) and len(CALLS) == 3             # ONLY the removed clinic's address
assert kinds(r) == ["another clinic on this server", "another server", "this clinic", "this clinic",
                    "this server, no clinic in the address"]      # Demo (still running here) is kept
r = run("drop")
assert len(CALLS[3:]) == 2 and all(c[0] == "delete" for c in CALLS[3:]) and not r["ok"]  # a removed clinic: only its own two addresses
assert kinds(r) == ["another clinic on this server", "another server", "this server, no clinic in the address"]

# ── only ONE computer sends the changes (Workstation): without it every computer with Open Dental open sends a copy ──
cfg = sys.modules["config"]
mine = lambda: [s for s in SUBS if "/c/od714653/" in s["EndPointUrl"]]
LOGS[:] = [{"CompName": "WDC-SRV1", "LogSource": "API"}] * 2 + [{"CompName": "FRONT-1", "LogSource": "OpenDental"}]
n = len(CALLS)
r = run("add")                                                    # found: the computer our API calls went through
assert r["ok"] and (r["workstation"], r["workstation_from"]) == ("WDC-SRV1", "found"), r
assert [c[1].get("Workstation") for c in CALLS[n:] if c[0] == "post"] == ["WDC-SRV1", "WDC-SRV1"]
assert all(x["workstation"] == "WDC-SRV1" for x in r["rows"] if x["kind"] == "this clinic"), r["rows"]
for s in mine():
    s["Workstation"] = ""                                         # made before this version: blank
n = len(CALLS)
run("add")
assert sorted(c[1] for c in CALLS[n:] if c[0] == "put") == sorted(s["SubscriptionNum"] for s in mine())
assert all(c[2] == {"Workstation": "WDC-SRV1"} for c in CALLS[n:] if c[0] == "put") and len(CALLS[n:]) == 2
n = len(CALLS); run("add"); assert len(CALLS) == n                # already right: nothing sent
cfg.OPENDENTAL_WORKSTATION = "SRV"                                # the clinic's setting wins over what was found
r = run("add")
assert r["workstation_from"] == "setting" and all(s["Workstation"] == "SRV" for s in mine())
del cfg.OPENDENTAL_WORKSTATION
LOGS[:] = []                                                      # nothing to go on: what is there is never blanked
n = len(CALLS)
r = run("add")
assert r["workstation"] == "" and len(CALLS) == n and all(s["Workstation"] == "SRV" for s in mine())
print("ok  Open Dental events: one computer sends them (setting, else the eConnector computer found in Open Dental's "
      "API log); blank ones are updated; never blanked")
print("ok  Open Dental events: added once; only a REMOVED clinic's old address is cleaned (never a running clinic's,"
      " never without the full list); a removed clinic drops its own")
print("\nALL OPEN DENTAL EVENTS TESTS PASSED")
