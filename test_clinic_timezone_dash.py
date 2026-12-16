"""The clinic's time zone on the dashboard (Dec 16, Patrice: "add the timezone feature in dashboard"):
    python test_clinic_timezone_dash.py
Setup > Booking rules gets "Time zone" (US and Canada zones). Saved as the clinic's GHL_TIMEZONE, which is the whole
clinic's zone: the booking form's times, Open Dental <-> GHL appointment times, the daily jobs' "today". The save
restarts only that clinic (as every Setup save does). A Render variable for it (AROMA__CFG_GHL_TIMEZONE) still wins,
and the page says so. The daily jobs follow the clinic's zone too (they used to read only the shared GHL_TIMEZONE)."""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_od_screen.py"), encoding="utf-8").read()
exec(src.split("before = {k: st()[k]")[0])   # an Open Dental clinic (od100001) on the dashboard


def tz_saved():
    v = st().get("CFG_GHL_TIMEZONE")
    return json.loads(v) if v and v[:1] == '"' else v


def picked(page):
    m = re.search(r'<select name="tz"[^>]*>(.*?)</select>', page, re.S)
    if not m:
        return None
    s = re.search(r'<option value="([^"]*)"[^>]*selected', m.group(1))
    return s.group(1) if s else ""


print("--- Booking rules: Time zone")
page = a.get(base).get_data(as_text=True)
m = re.search(r'<select name="tz"[^>]*>(.*?)</select>', page, re.S)
check("the picker is there, with the US and Canada zones",
      m is not None and 'name="tz_shown" value="1"' in page and "Time zone" in page
      and all(f'value="{z}"' in (m.group(1) if m else "") for z in
              ("America/Toronto", "America/Chicago", "America/Denver", "America/Phoenix", "America/Los_Angeles",
               "America/Halifax", "America/Regina")))
check("nothing set for the clinic: Eastern (the shared default) is shown", picked(page) == "America/Toronto")
check("it says it's the whole clinic's zone, and that times on the form keep their numbers",
      "Open Dental" in page and "GHL" in page and "clock" in page)

rules = dict(c_name="Welland", open_0="1", from_0="09:00", to_0="17:00", step="30", notice="4", window="60",
             double_shown="1", tz_shown="1")
r = save(base, tz="America/Chicago", **rules)
check("Central: saved as the clinic's GHL_TIMEZONE", r.status_code == 200 and tz_saved() == "America/Chicago")
check("...the page says it restarted only this clinic (as every save)", "Saved" in r.get_data(as_text=True))
check("...and shows it picked", picked(a.get(base).get_data(as_text=True)) == "America/Chicago")
r = save(base, tz="Mars/Base", **rules)
check("a zone that isn't on the list: refused, nothing changed",
      r.status_code == 200 and "time zone" in r.get_data(as_text=True).lower() and tz_saved() == "America/Chicago")
r = save(base, **dict({k: v for k, v in rules.items() if k != "tz_shown"}, step="45"))
check("an older page without the picker: saved, and the zone is left as it was",
      st().get("CFG_SCHEDULER_STEP_MINUTES") == "45" and tz_saved() == "America/Chicago")
check("the activity log names it", __import__("dashboard.ui", fromlist=["x"]).setting_label("GHL_TIMEZONE") == "Time zone")

os.environ["OD100001__CFG_GHL_TIMEZONE"] = "America/Denver"   # a real Render variable (not put there by the registry)
clinic_registry._FROM_REGISTRY.discard("OD100001__CFG_GHL_TIMEZONE")
r = save(base, tz="America/Toronto", **rules)
body = r.get_data(as_text=True)
check("a Render variable for it: saved here, and the page says Render's one wins until removed",
      tz_saved() == "America/Toronto" and "Time zone" in body and "Render" in body)
del os.environ["OD100001__CFG_GHL_TIMEZONE"]
clinic_registry.merge_into(os.environ)

print("--- a zone not on the list but already in use (e.g. America/New_York) stays picked, not lost")
clinic_registry.update_settings("od100001", {"CFG_GHL_TIMEZONE": json.dumps("America/New_York")})
page = a.get(base).get_data(as_text=True)
check("shown and picked", picked(page) == "America/New_York")
r = save(base, tz="America/New_York", **rules)
check("saving it again is fine", r.status_code == 200 and tz_saved() == "America/New_York")

print("--- the daily jobs use the clinic's own zone (the shared GHL_TIMEZONE used to win)")
env = {k: v for k, v in os.environ.items() if not k.startswith(("CFG_", "GHL_"))}
env.update(GHL_TIMEZONE="America/Toronto", CFG_GHL_TIMEZONE=json.dumps("America/Chicago"), PYTHONPATH=HERE)
for mod in ("win_dates_job", "production_job", "cohort_job"):
    prog = ("import sys; sys.path.insert(0, '.'); import config, envconfig; envconfig.apply(); "
            "from datetime import datetime; from zoneinfo import ZoneInfo; import " + mod + " as m; "
            "n = m.now_local().replace(tzinfo=None); "
            "c = datetime.now(ZoneInfo('America/Chicago')).replace(tzinfo=None); "
            "print(abs((n - c).total_seconds()) < 120)")
    out = subprocess.run([sys.executable, "-c", prog], capture_output=True, text=True, cwd=HERE, env=env)
    check(f"{mod}: 'now' is the clinic's Central time, not the shared Eastern",
          out.stdout.strip().endswith("True") or print(out.stderr[-300:]))

print("\n" + ("all passed" if not failed else f"{failed} FAILED"))
sys.exit(1 if failed else 0)
