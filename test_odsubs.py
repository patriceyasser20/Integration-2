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
    return R(200, [dict(s) for s in SUBS])


def post(url, headers, json, timeout):
    CALLS.append(("post", json))
    SUBS.append(dict(json, SubscriptionNum=10 + len(SUBS)))
    return R(201, {})


def delete(url, headers, timeout):
    num = int(url.rsplit("/", 1)[1])
    CALLS.append(("delete", num))
    SUBS[:] = [s for s in SUBS if s["SubscriptionNum"] != num]
    return R(200, {})


sys.modules["requests"] = types.SimpleNamespace(get=get, post=post, delete=delete)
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
print("ok  Open Dental events: added once; only a REMOVED clinic's old address is cleaned (never a running clinic's,"
      " never without the full list); a removed clinic drops its own")
print("\nALL OPEN DENTAL EVENTS TESTS PASSED")
