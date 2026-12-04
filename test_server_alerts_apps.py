"""Crashes that email the owner (server_alerts.py, Dec 4):  python test_server_alerts_apps.py
A crash (HTTP 500) in the dashboard is emailed (in the background); one in a clinic is written to server_errors.json
in its folder for the front door's watchdog. Never the error's text (it can hold a patient's name)."""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_nav.py"), encoding="utf-8").read().split("# ── clinic tabs ──")[0]
exec(src)                                   # the sample dashboard of test_nav (boss b: Profound admin)
from dashboard import app as appmod  # noqa: E402
import server_alerts  # noqa: E402

told = []
server_alerts.event_in_background = lambda key, title, text: told.append((key, title, text))
app.config["PROPAGATE_EXCEPTIONS"] = False
real = appmod.clinics.overview


def crash(*a, **k):
    raise KeyError("Jane Doe")


appmod.clinics.overview = crash
r = b.get("/dashboard/overview")
appmod.clinics.overview = real
assert r.status_code == 500 and len(told) == 1, (r.status_code, told)
key, title, text = told[0]
assert title == "dashboard: a crash (KeyError)" and "/dashboard/overview" in text and "test_server_alerts_apps.py" in text
assert "Jane" not in key + title + text
r = b.get("/dashboard/overview")
assert r.status_code == 200 and len(told) == 1                       # a normal page: nothing
r = b.get("/dashboard/nope/x/y")
assert r.status_code == 404 and len(told) == 1                       # not found isn't a crash
print("ok  a dashboard crash: emailed (the page and the place, not the error's text); 404s aren't")

folder = tempfile.mkdtemp()
os.chdir(folder)                                                      # a clinic process works in its own folder
import webhook_server  # noqa: E402
wapp = webhook_server.app
wapp.config["PROPAGATE_EXCEPTIONS"] = False
wapp.add_url_rule("/boom-test", "boom_test", lambda: crash())
wc = wapp.test_client()
r = wc.get("/boom-test", headers={"Accept": "application/json"})
assert r.status_code == 500
items = json.load(open(os.path.join(folder, "server_errors.json")))
assert len(items) == 1 and items[0]["path"] == "/boom-test" and items[0]["type"] == "KeyError", items
assert "test_server_alerts_apps.py" in items[0]["where"] and "Jane" not in json.dumps(items)
for _ in range(60):
    wc.get("/boom-test", headers={"Accept": "application/json"})
assert len(json.load(open(os.path.join(folder, "server_errors.json")))) == 50
r = wc.get("/no-such-page", headers={"Accept": "application/json"})
assert r.status_code == 404 and len(json.load(open(os.path.join(folder, "server_errors.json")))) == 50
print("ok  a clinic crash: recorded in its folder for the watchdog (the last 50, no error text); 404s aren't")
print("\nALL SERVER ALERT (APPS) TESTS PASSED")
