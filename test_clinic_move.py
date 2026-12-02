"""Moving a Render clinic (Secret File + <ID>__ variables) into the dashboard without changing what it does.
A temp vault and settings folder; nothing real touched. No setting value is ever printed.

    python test_clinic_move.py

Spec: docs/superpowers/specs/2026-12-02-move-render-clinics-design.md
Plan: docs/superpowers/plans/2026-12-02-move-render-clinics.md
"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
SECRETS = os.path.join(ROOT, "secrets")
os.makedirs(SECRETS)
os.environ.update(VAULT_SQLITE=os.path.join(ROOT, "vault.db"), DATABASE_URL="", CLINIC_SETTINGS_DIR=SECRETS)
import vault  # noqa: E402

os.environ["VAULT_KEY"] = vault.make_key()
import clinic_registry  # noqa: E402
import clinic_move  # noqa: E402
import launcher  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


SECRET_VALUES = ["ck-welland-SECRET", "pt-welland-SECRET", "wh-welland-SECRET", "ox-pass-SECRET", "ox-user-SECRET",
                 "dev-key-SHARED", "ck-from-store-SECRET"]
json.dump({"GHL_LOCATION_ID": "LOC-W", "CFG_GHL_PIPELINE_ID": "PIPE-W", "CFG_SCHEDULER_HOURS": {"0": [["09:00", "17:00"]]},
           "CFG_SCHEDULER_CLINIC": {"name": "Welland Dental", "phone": "905"}, "CFG_PREVENT_DOUBLE_BOOKING": False,
           "WEBHOOK_SECRET": "wh-welland-SECRET", "CFG_SCHEDULER_STEP_MINUTES": 30},
          open(os.path.join(SECRETS, "clinic_welland.json"), "w"))
json.dump({"CFG_PMS": "oryx", "CFG_ORYX_OFFICE": "OFF-1", "CFG_ORYX_PASSWORD": "ox-pass-SECRET",
           "GHL_LOCATION_ID": "LOC-M"}, open(os.path.join(SECRETS, "clinic_mississauga.json"), "w"))


def boot_env():
    """The server's environment at a start: Render's variables, then the dashboard's clinics merged in."""
    env = {"CLINICS": "welland,mississauga,aroma", "OPENDENTAL_DEVELOPER_KEY": "dev-key-SHARED",
           "GHL_TIMEZONE": "America/Toronto", "CLINIC_SETTINGS_DIR": SECRETS,
           "WELLAND__GHL_PRIVATE_TOKEN": "pt-welland-SECRET",
           "WELLAND__CFG_SCHEDULER_STEP_MINUTES": "60",           # a Render variable wins over the file's 30
           "MISSISSAUGA__CFG_ORYX_USERNAME": "ox-user-SECRET",
           "AROMA__GHL_LOCATION_ID": "LOC-A"}                      # another clinic's: never Welland's
    env.update(RENDER_EXTRA)
    clinic_registry.merge_into(env)
    return env


RENDER_EXTRA = {}
vault.put("welland", clinic_registry.KEYS, {"OPENDENTAL_CUSTOMER_KEY": "ck-from-store-SECRET"})  # "move keys" earlier
vault.put("welland", "ghl_oauth", {"connected": "yes"})


def child(cid, env):
    return launcher.child_environment(cid, launcher.clinic_ids(env), env, 0, "/tmp/x")


env0 = boot_env()
before = child("welland", env0)

print("--- preview (read-only)")
pv = clinic_move.preview("welland", env0)
rows = {r["name"]: r for r in pv["rows"]}
check("every setting of its own, with where it comes from",
      pv["problems"] == [] and rows["GHL_LOCATION_ID"]["source"] == "Secret File"
      and rows["GHL_PRIVATE_TOKEN"]["source"] == "Render variable"
      and rows["CFG_SCHEDULER_STEP_MINUTES"]["source"] == "Render variable"
      and rows["OPENDENTAL_CUSTOMER_KEY"]["source"] == "encrypted store")
check("keys are marked secret, the rest plain",
      rows["GHL_PRIVATE_TOKEN"]["secret"] and rows["WEBHOOK_SECRET"]["secret"] and rows["OPENDENTAL_CUSTOMER_KEY"]["secret"]
      and not rows["GHL_LOCATION_ID"]["secret"] and not rows["CFG_SCHEDULER_HOURS"]["secret"])
check("shared settings and other clinics' settings aren't Welland's",
      "OPENDENTAL_DEVELOPER_KEY" not in rows and "GHL_TIMEZONE" not in rows and rows["GHL_LOCATION_ID"]["source"] != "Render variable")
check("no value anywhere in the preview", not any(v in json.dumps(pv) for v in SECRET_VALUES + ["LOC-W", "PIPE-W"]))
check("a clinic that isn't on Render: refused", clinic_move.preview("nope", env0)["problems"] != [])
check("the secret test", clinic_move.is_secret("ORYX_USERNAME") and clinic_move.is_secret("CFG_ORYX_PASSWORD")
      and clinic_move.is_secret("OPENDENTAL_CUSTOMER_KEY") and not clinic_move.is_secret("CFG_SCHEDULER_HOURS")
      and not clinic_move.is_secret("CFG_GHL_TAG_LEAD"))

print("--- move")
why = clinic_move.move("welland", "boss@profound", env0)
e = clinic_registry.get("welland") or {}
st = e.get("settings") or {}
sec = vault.get("welland", clinic_registry.SECRET) or {}
check("moved: an Open Dental clinic, its booking-form name, who and when",
      why == "" and e.get("pms") == "opendental" and e.get("name") == "Welland Dental"
      and (e.get("moved_from_render") or {}).get("by") == "boss@profound")
check("plain settings exactly as written (the Render variable's value where it wins)",
      st.get("GHL_LOCATION_ID") == "LOC-W" and st.get("CFG_SCHEDULER_STEP_MINUTES") == "60"
      and json.loads(st["CFG_SCHEDULER_HOURS"]) == {"0": [["09:00", "17:00"]]}
      and st.get("CFG_PREVENT_DOUBLE_BOOKING") == "false")
check("secrets only in the encrypted settings, never the plain ones; the webhook secret unchanged",
      sec.get("GHL_PRIVATE_TOKEN") == "pt-welland-SECRET" and sec.get("WEBHOOK_SECRET") == "wh-welland-SECRET"
      and sec.get("OPENDENTAL_CUSTOMER_KEY") == "ck-from-store-SECRET"
      and not any(clinic_move.is_secret(k) for k in st))
check("nothing added: no GHL_AUTH, GHL_EVENTS, CALENDAR_MAP, INTEGRATION_START, PMS default",
      not {"CFG_GHL_AUTH", "CFG_GHL_EVENTS", "CFG_CALENDAR_MAP", "CFG_INTEGRATION_START", "CFG_PMS"} & set(st))
check("moving it again: refused", clinic_move.move("welland", "boss@profound", env0) != "")

env1 = boot_env()
check("right after the move (Render still there): the clinic starts with exactly the same settings",
      child("welland", env1) == before)
check("nothing differs between the dashboard and what it uses", clinic_move.differences("welland", env1) == [])
left = clinic_move.leftovers("welland", env1)
check("what's still on Render: its Secret File and its variables",
      left["file"] and left["file"].endswith("clinic_welland.json")
      and sorted(left["variables"]) == ["WELLAND__CFG_SCHEDULER_STEP_MINUTES", "WELLAND__GHL_PRIVATE_TOKEN"])

print("--- undo (before the Render lines are deleted)")
check("undo: the dashboard copy is gone, its GHL connection kept",
      clinic_move.undo("welland", "boss@profound", env1) == "" and clinic_registry.get("welland") is None
      and vault.get("welland", clinic_registry.SECRET) in (None, {}) and vault.get("welland", "ghl_oauth"))
check("after undo: still exactly the same settings", child("welland", boot_env()) == before)
clinic_move.move("welland", "boss@profound", boot_env())

print("--- the Render lines deleted (by Patrice), then a restart")
os.rename(os.path.join(SECRETS, "clinic_welland.json"), os.path.join(ROOT, "clinic_welland.backup.json"))
env2 = {k: v for k, v in boot_env().items() if not k.startswith("WELLAND__")}
env2 = {k: v for k, v in env2.items()}
clinic_registry._FROM_REGISTRY.clear()
clinic_registry.merge_into(env2)
check("from the dashboard alone: exactly the same settings as on Render", child("welland", env2) == before)
check("nothing left on Render", clinic_move.leftovers("welland", env2) == {"file": None, "variables": []})
check("undo is refused once the Render lines are gone (the backup is the way back)",
      clinic_move.undo("welland", "boss@profound", env2) != "" and clinic_registry.get("welland"))

print("--- an Oryx clinic")
envm = boot_env()
bm = child("mississauga", envm)
check("moved as an Oryx clinic, its login secret", clinic_move.move("mississauga", "boss@profound", envm) == ""
      and clinic_registry.get("mississauga")["pms"] == "oryx"
      and vault.get("mississauga", clinic_registry.SECRET).get("CFG_ORYX_PASSWORD") == "ox-pass-SECRET"
      and vault.get("mississauga", clinic_registry.SECRET).get("CFG_ORYX_USERNAME") == "ox-user-SECRET"
      and clinic_registry.get("mississauga")["settings"].get("CFG_ORYX_OFFICE") == "OFF-1")
check("and it starts with the same settings", child("mississauga", boot_env()) == bm)
open(os.path.join(SECRETS, "clinic_aroma.json"), "w").write("{ not json")
check("an unreadable Secret File: refused, with the reason",
      any("JSON" in p for p in clinic_move.preview("aroma", boot_env())["problems"])
      and clinic_move.move("aroma", "boss@profound", boot_env()) != "")

import prepare_deploy  # noqa: E402
check("clinic_move.py goes to Render with the program", "clinic_move.py" in prepare_deploy.PROGRAM_FILES)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("all passed")
