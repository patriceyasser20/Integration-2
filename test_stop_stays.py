"""A clinic stopped from the dashboard stays stopped after a deploy (Dec 17, Patrice: "when i stop a clinic in the
dashboard, it keeps running again when i redeploy"):  python test_stop_stays.py
Stop saves "stopped" on the clinic's entry; a server start (deploy) skips it; Start clears it."""
import os
import shutil
import sys
import tempfile
import types

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(VAULT_SQLITE=os.path.join(ROOT, "vault.db"), DATABASE_URL="", DATA_ROOT=ROOT, DATA_DIR=ROOT,
                  CLINICS="demo", DEMO__GHL_PRIVATE_TOKEN="pt", DEMO__GHL_LOCATION_ID="LOC-DEMO",
                  DEMO__GHL_PIPELINE_ID="P", DEMO__GHL_STAGE_ID_NEW_APPOINTMENT="S", DEMO__WEBHOOK_SECRET="w",
                  DEMO__OPENDENTAL_CUSTOMER_KEY="k")
os.environ.pop("DASHBOARD_SECRET_KEY", None)
import vault  # noqa: E402

os.environ["VAULT_KEY"] = vault.make_key()
import launcher  # noqa: E402

launcher.CHILD_CMD = [sys.executable, "-c", "import time; time.sleep(60)"]   # stands in for one clinic's program
import clinic_registry  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


SETTINGS = {"CFG_PMS": "opendental", "CFG_GHL_AUTH": "app", "GHL_LOCATION_ID": "LOC-1", "GHL_PIPELINE_ID": "P",
            "GHL_STAGE_ID_NEW_APPOINTMENT": "S"}
for cid in ("smile", "bright"):
    clinic_registry.add(cid, cid.title(), "opendental", dict(SETTINGS), {"OPENDENTAL_CUSTOMER_KEY": "K", "WEBHOOK_SECRET": "w"},
                        "t@x")


def deploy():
    """A fresh server start: what Render does on a deploy (launcher.main, without listening)."""
    launcher.stop_all()
    launcher.CLINICS.clear()
    for k in [k for k in os.environ if k.startswith(("SMILE__", "BRIGHT__"))]:
        os.environ.pop(k)
    os.environ["CLINICS"] = "demo"
    sys.modules["waitress"] = types.SimpleNamespace(serve=lambda *a, **k: None)
    launcher.start_keepalive = lambda environ: None
    launcher.start_dashboard = lambda *a, **k: None
    sys.modules["server_alerts"] = types.SimpleNamespace(start=lambda *a, **k: None)
    launcher.main(dict(os.environ))
    return set(launcher.CLINICS)


check("a deploy starts every dashboard clinic (nothing stopped yet)", {"smile", "bright"} <= deploy())
check("...none marked stopped", not clinic_registry.stopped("smile") and not clinic_registry.stopped("bright"))
check("Stop: stopped now", clinic_registry.stop("smile") == "" and "smile" not in launcher.CLINICS)
check("...and saved as stopped (only that clinic)", clinic_registry.stopped("smile") and not clinic_registry.stopped("bright"))
up = deploy()
check("a deploy: the stopped clinic stays stopped; the others start", "smile" not in up and {"bright", "demo"} <= up)
check("...it's still a clinic (its settings still there, Start can find it)", "smile" in os.environ["CLINICS"].split(",")
      and clinic_registry.get("smile") is not None and not clinic_registry.running("smile"))
check("...a Save doesn't start it either", clinic_registry.apply("smile") == (False, ""))
check("Start: runs again", clinic_registry.start("smile") == "" and "smile" in launcher.CLINICS)
check("...no longer marked stopped", not clinic_registry.stopped("smile"))
check("the next deploy starts it", "smile" in deploy())
clinic_registry.stop("bright")
clinic_registry.stop("smile")
check("every dashboard clinic stopped: the server still starts (the Render clinic and the dashboard run)",
      deploy() == {"demo"})
os.environ["CLINICS"] = ""
launcher.stop_all()
launcher.CLINICS.clear()
for k in [k for k in os.environ if k.startswith(("SMILE__", "BRIGHT__"))]:
    os.environ.pop(k)
sys.exit_called = []
real_exit = sys.exit
sys.exit = lambda code=0: sys.exit_called.append(code)
launcher.main({k: v for k, v in os.environ.items() if not k.startswith("DEMO__")} | {"CLINICS": ""})
sys.exit = real_exit
check("only stopped clinics, none set on Render: the server still starts (the dashboard, to Start them)",
      sys.exit_called == [] and launcher.CLINICS == {})
check("removing a stopped clinic still works", clinic_registry.remove("bright") == "" and clinic_registry.get("bright") is None)
launcher.stop_all()
src = open(os.path.join(HERE, "dashboard", "app.py"), encoding="utf-8").read()
nav = open(os.path.join(HERE, "dashboard", "templates", "_clinic_nav.html"), encoding="utf-8").read()
check("the dashboard says it stays stopped after a deploy (not 'until the next deploy')",
      "until the next deploy" not in src and "The next deploy starts it again" not in nav
      and "stays stopped, also after a deploy" in src and "stays off, also after a deploy" in nav)
shutil.rmtree(ROOT, ignore_errors=True)
print("\n" + ("all passed" if not failed else f"{failed} FAILED"))
sys.exit(1 if failed else 0)
