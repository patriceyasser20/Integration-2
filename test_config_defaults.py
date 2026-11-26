"""Offline check: the SERVER's settings come from config_defaults.py, never from your own config.py.
Run: python test_config_defaults.py

1. prepare_deploy.py builds deploy/config.py from config_defaults.py: a local config.py with "every 1 minute", Demo's
   ids and a key never reaches the server; the server's behaviour defaults are exactly what the clinics run today.
2. Every per-clinic setting is read from the host under BOTH spellings (GHL_STAGE_ID_NO_SHOW or CFG_...): a plain
   GHL_TIMEZONE used to be ignored on the server.
3. Nothing set: no Demo id is used as a fallback (empty: that part is skipped, with the launcher's warning).
4. No setting the server had before is lost.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
DEMO_IDS = ["HbEcv6yEQtfVJEqIf7rJ", "jP4RghpAO5NLpTaNLOZ3", "bbc64859-56a1-4ca6-bf2", "94d7e7d3-5ee1-4257-8474",
            "731f8f5d-8508-40e7-a732", "654e0391-56da-49a2-9d1b", "rYRvUpM8KrgkblcUbbdT", "PPgz8L4iFk4SEAe3BQPp"]
CLEAN = {k: v for k, v in os.environ.items()
         if not k.startswith("CFG_") and not k.startswith(("GHL_", "OPENDENTAL_", "WEBHOOK_", "CALENDAR_MAP"))}


def settings(folder, env=None, code=""):
    """The config the program would see in `folder` (after envconfig), as JSON."""
    prog = ("import sys; sys.path.insert(0, '.'); import json, config, envconfig; envconfig.apply(); " + code +
            "print(json.dumps({k: v for k, v in vars(config).items() if k.isupper()}, default=list))")
    r = subprocess.run([sys.executable, "-I", "-c", prog], capture_output=True, text=True, cwd=folder,
                       env=dict(CLEAN, PYTHONPATH=folder, **(env or {})))
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


print("--- 1. the server's config.py is built from config_defaults.py, not from your own config.py")
work = tempfile.mkdtemp()
for f in os.listdir(HERE):
    if f.endswith((".py", ".js", ".md")) and not f.startswith("test_"):
        shutil.copy(os.path.join(HERE, f), work)
for d in ("pms", "dashboard"):
    shutil.copytree(os.path.join(HERE, d), os.path.join(work, d), ignore=shutil.ignore_patterns("__pycache__"))
with open(os.path.join(work, "config.py"), "w") as f:          # a local config.py like yours: Demo + testing values
    f.write('import os\nPAYMENT_CHECK_MINUTES = 1\nVALUE_MODE = "payments"\nGHL_LOCATION_ID = "HbEcv6yEQtfVJEqIf7rJ"\n'
            'GHL_STAGE_ID_NO_SHOW = "654e0391-56da-49a2-9d1bxxxxx"\nCALENDAR_MAP = [{"ghl_calendar_id": '
            '"rYRvUpM8KrgkblcUbbdT", "op": 1}]\nGHL_PRIVATE_TOKEN = "pit-0123456789abcdef"\n')
r = subprocess.run([sys.executable, os.path.join(work, "prepare_deploy.py")], capture_output=True, text=True, cwd=work)
assert r.returncode == 0, r.stdout + r.stderr
dep = os.path.join(work, "deploy")
body = open(os.path.join(dep, "config.py"), encoding="utf-8").read()
assert "pit-0123456789abcdef" not in body, "a key from your config.py"
assert not [x for x in DEMO_IDS if x in body], [x for x in DEMO_IDS if x in body]
s = settings(dep)
assert s["PAYMENT_CHECK_MINUTES"] == 15, s["PAYMENT_CHECK_MINUTES"]
assert s["VALUE_MODE"] == "fees" and s["BLOCK_DETAIL"] == "full" and s["OPENDENTAL_CONFIRMED_DEFNUMS"] == {}
assert s["NON_BLOCKING_APT_STATUSES"] == ["Broken", "UnschedList", "Planned"]
assert s["GHL_TIMEZONE"] == "America/Toronto" and s["GHL_TIMEZONE_OFFSET"] == "+00:00"
assert (s["OPENDENTAL_DEFAULT_PROV_NUM"], s["OPENDENTAL_DEFAULT_OPERATORY"], s["OPENDENTAL_DEFAULT_PROC_CODE"]) == (1, 1, "T1356")
assert s["OPENDENTAL_BASE_URL"] == "https://api.opendental.com/api/v1"
assert s["GHL_BASE_URL"] == "https://services.leadconnectorhq.com" and s["GHL_API_VERSION"] == "2021-07-28"
assert s["GHL_CALENDAR_API_VERSION"] == "2021-04-15"
print("    ... and your own config.py is left alone")
assert "PAYMENT_CHECK_MINUTES = 1" in open(os.path.join(work, "config.py")).read()

print("--- 2. every per-clinic setting works under both spellings")
plain = settings(dep, {"GHL_TIMEZONE": "America/Chicago", "GHL_STAGE_ID_NO_SHOW": "NS1",
                       "GHL_STAGE_ID_EXISTING_PATIENT": "EP1", "GHL_STAGE_ID_TREATMENT_STARTED": "TS1",
                       "GHL_LOCATION_ID": "LOC1", "GHL_PIPELINE_ID": "PIPE1", "GHL_STAGE_ID_NEW_APPOINTMENT": "NA1",
                       "CALENDAR_MAP": '[{"ghl_calendar_id": "C1", "op": 3}]',
                       "SCHEDULER_CLINIC": '{"name": "Aroma Dental"}', "PAYMENT_CHECK_MINUTES": "30"})
assert plain["GHL_TIMEZONE"] == "America/Chicago", "a plain GHL_TIMEZONE used to be ignored"
assert (plain["GHL_STAGE_ID_NO_SHOW"], plain["GHL_STAGE_ID_EXISTING_PATIENT"], plain["GHL_STAGE_ID_TREATMENT_STARTED"]) == ("NS1", "EP1", "TS1")
assert (plain["GHL_LOCATION_ID"], plain["GHL_PIPELINE_ID"], plain["GHL_STAGE_ID_NEW_APPOINTMENT"]) == ("LOC1", "PIPE1", "NA1")
assert plain["CALENDAR_MAP"] == [{"ghl_calendar_id": "C1", "op": 3}] and plain["SCHEDULER_CLINIC"] == {"name": "Aroma Dental"}
assert plain["PAYMENT_CHECK_MINUTES"] == 30
cfg = settings(dep, {"CFG_GHL_TIMEZONE": "America/Chicago", "CFG_GHL_STAGE_ID_NO_SHOW": "NS2",
                     "CFG_CALENDAR_MAP": '[{"ghl_calendar_id": "C2", "op": 2}]'})
assert (cfg["GHL_TIMEZONE"], cfg["GHL_STAGE_ID_NO_SHOW"], cfg["CALENDAR_MAP"]) == ("America/Chicago", "NS2", [{"ghl_calendar_id": "C2", "op": 2}])
both = settings(dep, {"GHL_STAGE_ID_NO_SHOW": "plain", "CFG_GHL_STAGE_ID_NO_SHOW": "cfg"})
assert both["GHL_STAGE_ID_NO_SHOW"] == "cfg", "CFG_ wins, as it always did"
bad = settings(dep, {"CALENDAR_MAP": "not json", "PAYMENT_CHECK_MINUTES": "soon"})
assert bad["CALENDAR_MAP"] == [] and bad["PAYMENT_CHECK_MINUTES"] == 15, "a broken value falls back to the default"

print("--- 3. nothing set: no Demo id is used, those parts are simply not set")
assert s["GHL_LOCATION_ID"] == "" and s["GHL_PIPELINE_ID"] == "" and s["GHL_STAGE_ID_NEW_APPOINTMENT"] == ""
assert s["GHL_STAGE_ID_EXISTING_PATIENT"] == s["GHL_STAGE_ID_TREATMENT_STARTED"] == s["GHL_STAGE_ID_NO_SHOW"] == ""
assert s["CALENDAR_MAP"] == []
assert s["OPENDENTAL_CUSTOMER_KEY"] == "" and s["GHL_PRIVATE_TOKEN"] == "" and s["WEBHOOK_SECRET"] == ""
keys = settings(dep, {"OPENDENTAL_CUSTOMER_KEY": "ck", "GHL_PRIVATE_TOKEN": "tok", "WEBHOOK_SECRET": "sec",
                      "OPENDENTAL_DEVELOPER_KEY": "dk"})
assert (keys["OPENDENTAL_CUSTOMER_KEY"], keys["GHL_PRIVATE_TOKEN"], keys["WEBHOOK_SECRET"], keys["OPENDENTAL_DEVELOPER_KEY"]) == ("ck", "tok", "sec", "dk")

print("--- 4. no setting the server had before is lost")
BEFORE = ["OPENDENTAL_BASE_URL", "OPENDENTAL_DEVELOPER_KEY", "OPENDENTAL_CUSTOMER_KEY", "GHL_BASE_URL",
          "GHL_PRIVATE_TOKEN", "GHL_API_VERSION", "GHL_LOCATION_ID", "GHL_PIPELINE_ID", "GHL_STAGE_ID_NEW_APPOINTMENT",
          "POLL_INTERVAL_SECONDS", "STATE_FILE", "GHL_SYNC_TAG", "GHL_CUSTOM_FIELD_APPT_DATETIME",
          "GHL_CUSTOM_FIELD_PROCEDURES", "OPENDENTAL_DEFAULT_PROV_NUM", "OPENDENTAL_DEFAULT_OPERATORY",
          "OPENDENTAL_DEFAULT_PROC_CODE", "WEBHOOK_SECRET", "GHL_CUSTOM_FIELD_EXISTING_PATIENT",
          "GHL_EXISTING_PATIENT_LABEL", "CALENDAR_MAP", "GHL_TIMEZONE", "GHL_TIMEZONE_OFFSET",
          "GHL_CALENDAR_API_VERSION", "NON_BLOCKING_APT_STATUSES", "BLOCK_DETAIL", "GHL_STAGE_ID_EXISTING_PATIENT",
          "GHL_STAGE_ID_TREATMENT_STARTED", "PAYMENT_CHECK_MINUTES", "VALUE_MODE", "GHL_STAGE_ID_NO_SHOW",
          "OPENDENTAL_CONFIRMED_DEFNUMS"]
assert not [n for n in BEFORE if n not in s], [n for n in BEFORE if n not in s]
assert (s["POLL_INTERVAL_SECONDS"], s["STATE_FILE"], s["GHL_SYNC_TAG"]) == (300, "sync_state.json", "Sync to Open Dental")
assert (s["GHL_CUSTOM_FIELD_APPT_DATETIME"], s["GHL_CUSTOM_FIELD_PROCEDURES"]) == ("appointment_date_time", "procedures")
assert (s["GHL_CUSTOM_FIELD_EXISTING_PATIENT"], s["GHL_EXISTING_PATIENT_LABEL"]) == ("existing_patient", "Existing Patient")
shutil.rmtree(work, ignore_errors=True)

print("\nCONFIG DEFAULTS TESTS PASSED")
