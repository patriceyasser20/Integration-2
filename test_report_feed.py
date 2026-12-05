"""Tests for the read-only report feed (dashboard/feed.py) that Profound's agency dashboard reads (no network).

    python test_report_feed.py
"""
import json
import os
import tempfile
from datetime import date

ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"),
                  DASHBOARD_SECRET_KEY="f" * 40, DASHBOARD_INSECURE_COOKIES="1",
                  DASHBOARD_CLINICS="mississauga,welland,booking")
os.environ.pop("REPORT_FEED_KEY", None)
KEY = "k" * 30
os.environ["MISSISSAUGA__REPORT_FEED_KEY"] = KEY

from dashboard import clinics, create_app, feed  # noqa: E402

PROBES = {
    "mississauga": {"system": "Oryx", "system_key": "oryx", "value_mode": "fees",
                    "settings": {"INTEGRATION_START": {"secret": False, "value": "2026-09-01"}}},
    "welland": {"system": "Open Dental", "system_key": "opendental", "value_mode": "fees", "settings": {}},
    "booking": {"system": "Booking-only", "system_key": "ghl_only", "settings": {}},
}
clinics.PROBE = lambda cid: json.loads(json.dumps(PROBES[cid]))
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def write(cid, name, data):
    os.makedirs(os.path.join(ROOT, cid), exist_ok=True)
    with open(os.path.join(ROOT, cid, name), "w") as f:
        json.dump(data, f)


write("mississauga", "contact_map.json", {
    "C1": {"status": "new", "pat_num": 1, "since": "2026-09-03", "name": "Jane Patient"},
    "C3": {"status": "existing", "pat_num": 3}})
write("mississauga", "apt_map.json", {
    "10": {"contact_id": "C1", "datetime": "2026-09-10 09:00:00", "arrived": True, "fee": 200.0, "name": "Jane Patient"}})
write("mississauga", "production.json", {
    "version": 2, "updated": "2026-11-28T19:55:00",
    "days": {"2026-11-03": {"count": 20, "total": 3000.5}, "2026-11-04": {"count": 10, "total": 1000.25},
             "2026-10-08": {"count": 5, "total": 500.0}}})

client = create_app().test_client()

print("--- 1. the key decides")
check("no key: 403", client.get("/dashboard/feed/mississauga").status_code == 403)
check("wrong key: 403", client.get("/dashboard/feed/mississauga", headers={"Authorization": "Bearer nope"}).status_code == 403)
check("a clinic without its own key (and no shared key): 404, the feed is off",
      client.get("/dashboard/feed/welland", headers={"Authorization": "Bearer " + KEY}).status_code == 404)
check("an unknown clinic: 404", client.get("/dashboard/feed/nobody", headers={"Authorization": "Bearer " + KEY}).status_code == 404)
check("a short key never turns the feed on", feed.allowed("welland", "Bearer x") is None)
os.environ["REPORT_FEED_KEY"] = "s" * 30
check("the shared key turns it on for a clinic with no key of its own", feed.allowed("welland", "Bearer " + "s" * 30) is True)
check("... but a clinic's own key wins over the shared one", feed.allowed("mississauga", "Bearer " + "s" * 30) is False)
os.environ.pop("REPORT_FEED_KEY")

print("--- 2. what it answers")
r = client.get("/dashboard/feed/mississauga", headers={"Authorization": "Bearer " + KEY})
check("right key: 200 JSON, not cached", r.status_code == 200 and r.headers.get("Cache-Control") == "no-store")
d = r.get_json()
check("production by month adds up the days", d["production"]["months"]["2026-11"] == {"count": 30, "total": 4000.75}
      and d["production"]["months"]["2026-10"]["total"] == 500.0 and d["production"]["updated"] == "2026-11-28T19:55:00")
check("marketing results come with it", d["results"]["total_wins"] == 1 and d["results"]["total_value"] == 200.0)
check("appointments by week come with it", isinstance(d["appointments"]["weeks"], list) and "totals" in d["appointments"])
check("the integration start is given", d["integration_start"] == "2026-09-01")
check("no patient names, contact ids or keys in it", "Jane" not in r.get_data(as_text=True) and "C1" not in r.get_data(as_text=True)
      and KEY not in r.get_data(as_text=True))

print("--- 2a. the marketing wins broken down by month: source, already a patient, how far they got")
os.makedirs(os.path.join(ROOT, "dashboard", "sources"), exist_ok=True)
with open(os.path.join(ROOT, "dashboard", "sources", "mississauga.json"), "w") as f:
    json.dump({"sources": {"C1": "Facebook Lead Form"}, "channels": {"C1": "Meta / Social"}}, f)
w = client.get("/dashboard/feed/mississauga", headers={"Authorization": "Bearer " + KEY}).get_json()["wins"]["months"]
sep = w.get("2026-09") or {}
check("September: 1 win, came in, its visit's fee", sep.get("wins") == 1 and sep.get("came") == 1 and sep.get("value") == 200.0)
check("... grouped by its GHL source", list(sep.get("by_source", {})) == ["Facebook / Instagram / social"]
      and sep["by_source"]["Facebook / Instagram / social"]["came"] == 1 and sep.get("raw") == [["Facebook Lead Form", 1]])
check("still no names or contact ids", "C1" not in json.dumps(w) and "Jane" not in json.dumps(w))
check("... and by its first-click channel", list(sep.get("by_channel", {})) == ["Meta / Social"]
      and sep["by_channel"]["Meta / Social"]["value"] == 200.0)

print("--- 2a+. the first-click channel of a GHL contact")
from dashboard import sources as srcmod
ch = srcmod.channel_of
check("a Google Ads click (gclid) or Paid Search", ch({"attributionSource": {"gclid": "x", "sessionSource": "Organic Search"}}) == "Google Ads"
      and ch({"attributionSource": {"sessionSource": "Paid Search"}}) == "Google Ads")
check("Meta: fbclid, a Facebook ad source or Paid Social", ch({"attributionSource": {"fbclid": "y"}}) == "Meta / Social"
      and ch({"attributions": [{"isFirst": True, "utmSessionSource": "Paid Social"}]}) == "Meta / Social")
check("the first click counts, not a later one", ch({"attributions": [{"sessionSource": "Paid Search"}, {"isFirst": True, "sessionSource": "Organic Search"}]}) == "Organic Search")
check("Business Profile link (utm gmb), organic, direct, referral",
      ch({"attributionSource": {"utmSource": "gmb", "sessionSource": "Organic Search"}}) == "Google Business"
      and ch({"attributionSource": {"sessionSource": "Direct traffic"}}) == "Direct" and ch({"attributionSource": {"sessionSource": "Referral"}}) == "Referral")
check("a Google Ads call tag on a call with no click", ch({"tags": ["call source: google ads extension"]}) == "Google Ads")
check("nothing to go on: Not tracked", ch({"source": "Appointment Form"}) == "Not tracked")
check("every call tag names its channel", [ch({"tags": [t]}) for t in ("website call: gmb marketing", "call source: meta phone",
      "call source: website paid search", "call source: website paid social", "call source: website organic search",
      "call source: website direct traffic", "call source: website direct referral", "call source: email phone", "recall due: 6 months")]
      == ["Google Business", "Meta / Social", "Google Ads", "Meta / Social", "Organic Search", "Direct", "Referral", "Not tracked", "Not tracked"])
check("a tracked click wins over the call tag", ch({"attributionSource": {"sessionSource": "Organic Search"}, "tags": ["call source: google ads extension"]}) == "Organic Search")
check("the number a contact called names its channel", srcmod.channel_of_text("GMB Marketing") == "Google Business"
      and srcmod.channel_of_text("Google Ads Extension (New)") == "Google Ads" and srcmod.channel_of_text("META Phone") == "Meta / Social"
      and srcmod.channel_of_text("Email Phone Number") is None)

print("--- 2b. patient value by acquisition month (cohorts.json) comes with it, when saved")
check("no cohorts.json yet: no cohorts in the answer", "cohorts" not in d)
write("mississauga", "cohorts.json", {"version": 1, "updated": "2026-12-05T05:00:00", "since": "2025-01", "basis": "net",
                                      "months": {"2026-11": {"total": 10.0, "new": {"marketing": 1.0, "other": 2.0},
                                                             "earlier": {"marketing": 3.0, "other": 4.0}, "existing": 0.0}},
                                      "cohorts": {"2026-11": {"patients": {"marketing": 1, "other": 2}, "production": {}}}})
d = client.get("/dashboard/feed/mississauga", headers={"Authorization": "Bearer " + KEY}).get_json()
check("cohorts in the answer", d["cohorts"]["months"]["2026-11"]["new"]["other"] == 2.0 and d["cohorts"]["since"] == "2025-01")

print("--- 3. a booking-only clinic has nothing synced to report")
os.environ["BOOKING__REPORT_FEED_KEY"] = KEY
b = client.get("/dashboard/feed/booking", headers={"Authorization": "Bearer " + KEY}).get_json()
check("booking-only: no production, results or appointments", b["production"] is None and b["results"] is None and b["appointments"] is None)

print()
print("ALL PASSED" if not failed else f"{failed} FAILED")
raise SystemExit(1 if failed else 0)
