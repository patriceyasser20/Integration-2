"""Dashboard pages open faster (Dec 17, Patrice: "still the pages takes time to open like the setup page"):
python test_page_speed.py
On Render every stored-value read (vault.get) opened its own new database connection, and one Setup page read 43
times (40 of them the same clinic list); it also asked GHL for each chair calendar's team member email (up to 2
calls each, nothing shown any more) and for the pipelines on every open. Now: a value is read from the database once
per page (a write in between reads it again); the unused values aren't worked out; the pipelines are kept 5 minutes."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_dashboard_ux.py"), encoding="utf-8").read()
exec(src.split('print("--- holidays.py')[0])   # an Open Dental clinic (od100001) on the dashboard, admin signed in (a)
import vault  # noqa: E402
from flask import Flask  # noqa: E402

opened = []
_real_db = vault._DB.__init__


def _counting(self, *x, **k):
    opened.append(1)
    return _real_db(self, *x, **k)


vault._DB.__init__ = _counting

print("--- vault: one database read per value per page")
fl = Flask("t")
vault.put("zz", "v", {"n": 1})
with fl.test_request_context():
    opened.clear()
    first = vault.get("zz", "v")
    second = vault.get("zz", "v")
    check("the same value twice in one page: read from the database once", first == second == {"n": 1} and len(opened) == 1)
    first["n"] = 99
    check("changing what was read doesn't change what the next read gets", vault.get("zz", "v") == {"n": 1})
    vault.put("zz", "v", {"n": 2})
    check("a write in the same page: the next read gets the new value", vault.get("zz", "v") == {"n": 2})
    vault.update("zz", "v", lambda old: {"n": old["n"] + 1})
    check("...also after update()", vault.get("zz", "v") == {"n": 3})
    vault.delete("zz", "v")
    check("...and after delete()", vault.get("zz", "v") is None)
    vault.put("zz", "v", {"n": 4})
with fl.test_request_context():
    check("a value written by someone else shows on the next page", vault.get("zz", "v") == {"n": 4})
opened.clear()
vault.get("zz", "v")
vault.get("zz", "v")
check("outside a page (a clinic's own work, a background job): every read goes to the database, as before",
      len(opened) == 2)

print("--- the Setup page")
team_calls, pipe_calls = [], []
dcal.team_member_email = lambda *x, **k: team_calls.append(x) or "dr@x.ca"
real_get = dapp._ghl_get


def counting_get(cid, path, *x, **k):
    if path == "/opportunities/pipelines":
        pipe_calls.append(cid)
        return {"pipelines": [{"id": "P1", "name": "Main", "stages": [{"id": "S1", "name": "New", "position": 0}]}]}
    return real_get(cid, path, *x, **k)


dapp._ghl_get = counting_get
dapp._ghl_status = lambda cid: {"connected": True, "location_id": "LOC"}
dapp._PIPELINES.clear()
a.get("/dashboard/clinics/od100001/setup")
opened.clear()
team_calls.clear()
pipe_calls.clear()
r = a.get("/dashboard/clinics/od100001/setup")
check("it opens", r.status_code == 200 and "Booking rules" in r.get_data(as_text=True))
check(f"stored values: at most 8 database connections for the whole page (was 43; now {len(opened)})", len(opened) <= 8)
check("no GHL calls for each calendar's team member email (not shown on Setup any more)", team_calls == [])
check("the pipelines: kept 5 minutes (not asked again on the next open)", pipe_calls == [])
dapp._PIPELINES["od100001"] = (dapp._PIPELINES["od100001"][0] - 301, dapp._PIPELINES["od100001"][1])
a.get("/dashboard/clinics/od100001/setup")
check("...asked again after 5 minutes", pipe_calls == ["od100001"])
a.get("/dashboard/clinics/od100001/setup?refresh=1")
check("...and when the page is opened with Refresh", pipe_calls == ["od100001", "od100001"])
r = a.get("/dashboard/clinics/od100001/setup")
check("the Pipeline step still lists them", 'value="P1"' in r.get_data(as_text=True) or ">Main<" in r.get_data(as_text=True))
form_page = a.get(FP).get_data(as_text=True)
check("the form's page still shows each calendar's team member (where the booking emails are now)",
      "dr@x.ca" in form_page and team_calls != [])

print("\n" + ("all passed" if not failed else f"{failed} FAILED"))
sys.exit(1 if failed else 0)
