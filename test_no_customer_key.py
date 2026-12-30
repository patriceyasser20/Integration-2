"""A new Open Dental clinic needs no Open Dental key (Dec 22):  python test_no_customer_key.py
The clinic is added with its name only. Its computer (the Profound program, with the token from its install file) can
connect BEFORE the clinic starts, so the connection check reads Open Dental through it; then the clinic starts and the
same computer goes on. Real processes, real addresses on this computer; GHL and Open Dental's cloud are never reached."""
import json
import os
import shutil
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "agent"))
ROOT = tempfile.mkdtemp()
# The server's own settings (config_defaults.py, what prepare_deploy.py turns into its config.py), also in the programs
# started below: your config.py is only for your computer and may lack a newer setting such as AGENT_TOKEN.
SITE = os.path.join(ROOT, "site")
os.makedirs(SITE)
with open(os.path.join(SITE, "sitecustomize.py"), "w") as f:
    f.write(f"import sys\nsys.path.insert(0, {HERE!r})\nimport config_defaults\nsys.modules['config'] = config_defaults\n")
os.environ["PYTHONPATH"] = SITE
import config_defaults  # noqa: E402

sys.modules["config"] = config_defaults
import launcher  # noqa: E402

PORT = launcher.free_port()
os.environ.update(VAULT_SQLITE=os.path.join(ROOT, "vault.db"), DATABASE_URL="", DATA_ROOT=ROOT, DATA_DIR=ROOT,
                  PORT=str(PORT), CLINICS="", CFG_GHL_BASE_URL="http://127.0.0.1:9", CFG_OPENDENTAL_BASE_URL="http://127.0.0.1:9",
                  CFG_OPENDENTAL_DEVELOPER_KEY="", NO_PROXY="*", no_proxy="*")
for k in ("OPENDENTAL_CUSTOMER_KEY", "OPENDENTAL_DEVELOPER_KEY", "WEBHOOK_SECRET", "GHL_PRIVATE_TOKEN"):
    os.environ.pop(k, None)
import vault  # noqa: E402

os.environ["VAULT_KEY"] = vault.make_key()
import requests  # noqa: E402

import clinic_registry as reg  # noqa: E402
import profound_agent as pa  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name, flush=True)
    failed += 0 if ok else 1


def until(test, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if test():
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


BASE = f"http://127.0.0.1:{PORT}"


def ask(cid, path, method="GET", token=None, **kw):
    h = dict(kw.pop("headers", {}), **({"X-Agent-Token": token} if token else {}))
    return requests.request(method, f"{BASE}/c/{cid}{path}", headers=h, timeout=30, **kw)


print("--- 1. what a clinic needs")
need = {"CFG_PMS": "opendental", "CFG_GHL_AUTH": "app", "GHL_LOCATION_ID": "L", "GHL_PIPELINE_ID": "P",
        "GHL_STAGE_ID_NEW_APPOINTMENT": "S", "WEBHOOK_SECRET": "W"}
check("without a key and without its computer's token: not enough", launcher.missing_settings(need) == ["OPENDENTAL_CUSTOMER_KEY"])
check("with its computer's token: enough", launcher.missing_settings(dict(need, AGENT_TOKEN="T")) == [])
check("with a key, as before: enough", launcher.missing_settings(dict(need, OPENDENTAL_CUSTOMER_KEY="K")) == [])
check("Oryx: with the Profound program no sign-in is kept here (Dec 30); without it, it is", launcher.missing_settings(dict(need, CFG_PMS="oryx", AGENT_TOKEN="T")) == []
      and "ORYX_PASSWORD" in launcher.missing_settings(dict(need, CFG_PMS="oryx")))

print("--- 2. added with its name only")
CID = reg.add("od1", "Lake Dental", "opendental", {}, {}, "t")
TOKEN = reg.agent_token(CID)
check("it has its computer's token right away, and its computer is the only way to Open Dental",
      len(TOKEN) > 30 and reg.settings_of(CID)["CFG_OPENDENTAL_ROUTE"] == "agent" and not reg.needs_key(CID))
check("a clinic added with a key stays as it was",
      not reg.agent_token(reg.add("od2", "Key Dental", "opendental", {}, {"OPENDENTAL_CUSTOMER_KEY": "K"}, "t"))
      and reg.needs_key("od2"))
check("outside the server nothing is started", reg.connect(CID) is False and not launcher.CONNECTING)

print("--- 3. its computer connects before the clinic starts")
from waitress import serve  # noqa: E402

threading.Thread(target=lambda: serve(launcher.app, host="127.0.0.1", port=PORT, threads=16, _quiet=True), daemon=True).start()
launcher.SERVING[0] = True
reg.connect_all()                                    # what a deploy does
check("only the clinic with a token gets it", list(launcher.CONNECTING) == [CID])
check("the program on its computer is accepted", until(lambda: ask(CID, "/agent/hello", token=TOKEN).status_code == 200))
check("...a wrong token isn't", ask(CID, "/agent/hello", token="nope").status_code == 401 and ask(CID, "/agent/hello").status_code == 401)
for path in ("/ghl", "/pipeline-changed", "/scheduler/slots", "/scheduler", "/"):
    check(f"nothing else answers there: {path}", ask(CID, path, "POST").status_code == 503 and ask(CID, path).status_code == 503)
check("a change in Open Dental from its computer: accepted, nothing synced yet",
      ask(CID, "/opendental", "POST", TOKEN, json=[{"AptNum": 1}]).json() == {"ok": True})
check("...from anyone else: no", ask(CID, "/opendental", "POST", json=[{"AptNum": 1}]).status_code == 503)


class Reader:
    asked = []

    def answer(self, method, path, params, body):
        self.asked.append((method, path))
        day = time.strftime("%Y-%m-%d")
        return 200, ([{"AptNum": 41, "PatNum": 7, "AptDateTime": f"{day} 10:00:00", "AptStatus": "Scheduled", "Pattern": "//XX//"}]
                     if path.startswith("/appointments") else [])


CFG = dict(pa.DEFAULTS, server=BASE, clinic=CID, agent_token=TOKEN, _path="t")
check("the program's settings need no Open Dental key", "customer_key" not in pa.REQUIRED and "customer_key" not in pa.DEFAULTS)
agent = pa.Agent(CFG)
agent.agent_headers["X-Agent-Computer"] = "FRONT-DESK"
agent.reader = Reader()


def poll():
    while not agent.stop.is_set():
        try:
            agent.jobs_once(wait=1)
        except Exception:
            time.sleep(0.2)


from dashboard import golive  # noqa: E402

real_env = golive._env
golive._env = lambda cid: dict(real_env(cid), PYTHONPATH=SITE + os.pathsep + HERE)

res = golive.run_check(CID)
line = next((i for i in res if "Open Dental" in i["what"]), {})
check("the connection check with its computer off: said plainly, no word about a key",
      line.get("ok") is False and "computer isn't connected" in line.get("detail", "") and "key" not in line.get("detail", ""))
threading.Thread(target=poll, daemon=True).start()
res = golive.run_check(CID)
line = next((i for i in res if "Open Dental" in i["what"]), {})
check("the connection check reads Open Dental through its computer, before the clinic starts",
      line.get("ok") is True and "1 appointment(s)" in line.get("detail", "") and bool(Reader.asked))
beat = os.path.join(ROOT, CID, "heartbeat.json")
check("the dashboard can tell it's being set up, not running", until(lambda: json.load(open(beat)).get("setup") is True))
check("setting up Open Dental's own event sending is skipped", golive.od_events(CID, "register", BASE).get("own_computer") is True)

print("--- 4. a new token: the old one stops working")
OLD, before = TOKEN, launcher.CONNECTING[CID]
reg.new_agent_token(CID, "t")
TOKEN = reg.agent_token(CID)
check("connected again with the new one only", TOKEN != OLD and launcher.CONNECTING[CID] is not before
      and until(lambda: ask(CID, "/agent/hello", token=TOKEN).status_code == 200) and ask(CID, "/agent/hello", token=OLD).status_code == 401)
agent.agent_headers["X-Agent-Token"] = TOKEN

from dashboard import clinics as dcl  # noqa: E402
dcl.DATA_ROOT = ROOT


def shown():
    return dcl.agent_status(CID) or {}


def never_lost(what, seconds=12):
    """Dec 27 (Patrice: the page said "isn't connected yet" on a connected clinic): asked all the time around a start."""
    lost, end = [], time.time() + seconds
    while time.time() < end:
        st = shown()
        if not st.get("online") or st.get("computer") != "FRONT-DESK":
            lost.append((round(end - time.time(), 1), st.get("online"), st.get("computer")))
        time.sleep(0.1)
    check(what, not lost or print(len(lost), lost[:2]))


def hello():
    return ask(CID, "/agent/hello", token=TOKEN, headers={"X-Agent-Version": "0.7.6", "X-Agent-Computer": "FRONT-DESK"})


print("--- 4b. Dec 27: the pages say Connected as soon as the computer is, and keep saying it")
hello()
check("the computer says hello: shown as Connected within seconds, not at the next minute",
      until(lambda: shown().get("online") and shown().get("computer") == "FRONT-DESK", 5))

print("--- 5. started: the same computer goes on, with the whole program")
n = len(Reader.asked)
setup_proc = launcher.CONNECTING[CID].proc
reg.update_settings(CID, {"GHL_LOCATION_ID": "L", "GHL_PIPELINE_ID": "P", "GHL_STAGE_ID_NEW_APPOINTMENT": "S"})
why = reg.start(CID)
check("it starts without any Open Dental key" + (f" ({why})" if why else ""), why == "" and reg.running(CID))
never_lost("...the pages keep saying Connected while it starts (they said 'isn't connected yet' for a minute)")
check("...the small one was ended first", CID not in launcher.CONNECTING and setup_proc.poll() is not None)
check("...its computer is accepted", until(lambda: ask(CID, "/agent/hello", token=TOKEN).status_code == 200))
check("...the rest of the program answers now", ask(CID, "/ghl", "POST").status_code != 503)
check("...a change from its computer (token, no key) is taken", ask(CID, "/opendental", "POST", TOKEN, json=[]).status_code == 200)
check("...without the token it's refused", ask(CID, "/opendental", "POST", json=[]).status_code == 401)
check("...an empty key doesn't let anyone in",
      all(ask(CID, "/opendental", "POST", json=[], headers={"Authorization": a}).status_code == 401 for a in ("", "ODFHIR ", "ODFHIR /", "ODFHIR")))
check("...the sync reads through its computer", until(lambda: len(Reader.asked) > n, 20))

print("--- 5b. a Save on Setup restarts the clinic")
check("restarted", reg.apply(CID) == (True, ""))
never_lost("...still Connected after a Save")

print("--- 5c. a new token: the computer with the old one isn't called connected")
reg.new_agent_token(CID, "t")
reg.apply(CID)
time.sleep(4)
check("new install files made: not shown as Connected until the computer has them",
      not shown().get("online") and not shown().get("last_seen") or print(shown()))
TOKEN = reg.agent_token(CID)
agent.agent_headers["X-Agent-Token"] = TOKEN
hello()
check("...and Connected once it has them", until(lambda: shown().get("online"), 5))

print("--- 6. stopped and removed")
run_proc = launcher.CLINICS[CID].proc
check("stopped: its computer can still connect, nothing else answers", reg.stop(CID) == "" and CID in launcher.CONNECTING
      and until(lambda: ask(CID, "/agent/hello", token=TOKEN).status_code == 200) and ask(CID, "/ghl", "POST").status_code == 503)
last = launcher.CONNECTING[CID].proc
reg.remove(CID)
check("removed: nothing left running", CID not in launcher.CONNECTING and until(lambda: last.poll() is not None and run_proc.poll() is not None, 10)
      and ask(CID, "/agent/hello", token=TOKEN).status_code == 404)

agent.stop.set()
launcher.stop_all()
shutil.rmtree(ROOT, ignore_errors=True)
print(f"\n{'ALL NO-CUSTOMER-KEY TESTS PASSED' if not failed else str(failed) + ' FAILED'}", flush=True)
os._exit(1 if failed else 0)
