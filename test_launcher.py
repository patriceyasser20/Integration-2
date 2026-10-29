"""Offline check of the multi-clinic front door (launcher.py).  Run: python test_launcher.py"""
import os, socket, subprocess, sys, tempfile, time
import requests
import launcher as L

HERE = os.path.dirname(os.path.abspath(__file__))


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def wait_for(url, ok=lambda r: r.status_code == 200, seconds=40):
    end = time.time() + seconds
    while time.time() < end:
        try:
            r = requests.get(url, timeout=3)
            if ok(r):
                return r
        except requests.RequestException:
            pass
        time.sleep(0.3)
    raise AssertionError(f"{url} never answered")


GOOD = {"GHL_PRIVATE_TOKEN": "t", "GHL_LOCATION_ID": "loc", "GHL_PIPELINE_ID": "p", "GHL_STAGE_ID_NEW_APPOINTMENT": "s",
        "WEBHOOK_SECRET": "w", "OPENDENTAL_CUSTOMER_KEY": "k"}


def clinic_env(prefix, **over):
    d = dict(GOOD, **over)
    return {prefix + k: v for k, v in d.items()}


print("--- 1. the clinic list: order kept, repeats dropped, bad ids and clashing prefixes refused")
assert L.clinic_ids({"CLINICS": "Demo, smile  demo;north-york"}) == ["demo", "smile", "north-york"]
for bad in ("demo,../x", "a-b,a_b"):
    try:
        L.clinic_ids({"CLINICS": bad}); raise SystemError("should refuse " + bad)
    except ValueError:
        pass
assert L.env_prefix("north-york") == "NORTH_YORK__"

print("--- 2. each clinic gets only ITS own settings (prefix removed) plus the shared ones, never another clinic's")
env = {"CLINICS": "demo,smile", "OPENDENTAL_DEVELOPER_KEY": "dev", "PYTHON_VERSION": "3.12", "DATA_DIR": "/var/data",
       "PORT": "10000", "DEMO__GHL_PRIVATE_TOKEN": "demo-token", "DEMO__CFG_CALENDAR_MAP": "[1]",
       "SMILE__GHL_PRIVATE_TOKEN": "smile-token"}
shared, own = L.split_environment("demo", ["demo", "smile"], env)
assert own == {"GHL_PRIVATE_TOKEN": "demo-token", "CFG_CALENDAR_MAP": "[1]"}, own
assert "SMILE__GHL_PRIVATE_TOKEN" not in shared and "DEMO__GHL_PRIVATE_TOKEN" not in shared
ce = L.child_environment("smile", ["demo", "smile"], env, 9200, "/var/data")
assert ce["GHL_PRIVATE_TOKEN"] == "smile-token" and "CFG_CALENDAR_MAP" not in ce and ce["OPENDENTAL_DEVELOPER_KEY"] == "dev"
assert ce["DATA_DIR"] == os.path.join("/var/data", "smile") and ce["PORT"] == "9200" and ce["CFG_KEEPALIVE_MINUTES"] == "0"
assert "CLINICS" not in ce and ce["CLINIC_CHILD"] == "1" and not any(k.startswith(("DEMO__", "SMILE__")) for k in ce)

print("--- 2b. keys left EMPTY (a template not filled in yet) count as not set")
ce = L.child_environment("demo", ["demo"], {"DEMO__CFG_CALENDAR_MAP": "", "DEMO__GHL_TIMEZONE": "  ", "GHL_TIMEZONE": "",
                                            "DEMO__GHL_PRIVATE_TOKEN": "t"}, 9300, "/d")
assert "CFG_CALENDAR_MAP" not in ce and "GHL_TIMEZONE" not in ce and ce["GHL_PRIVATE_TOKEN"] == "t", ce
assert "GHL_LOCATION_ID" in L.missing_settings({"GHL_LOCATION_ID": ""})
import envconfig, config as _c
_before = getattr(_c, "CALENDAR_MAP", None)
assert "CALENDAR_MAP" not in envconfig.apply({"CFG_CALENDAR_MAP": ""}) and getattr(_c, "CALENDAR_MAP", None) == _before

print("--- 3. a clinic missing its own keys is not started (a SHARED token is not enough); Oryx needs no Open Dental key")
assert L.missing_settings(dict(GOOD)) == []
m = L.missing_settings({k: v for k, v in GOOD.items() if k != "GHL_LOCATION_ID"})
assert m == ["GHL_LOCATION_ID"], m
_oryx = dict({k: v for k, v in GOOD.items() if k != "OPENDENTAL_CUSTOMER_KEY"}, CFG_PMS="oryx")
assert L.missing_settings(_oryx) == ["ORYX_OFFICE", "ORYX_USERNAME", "ORYX_PASSWORD"], L.missing_settings(_oryx)
assert L.missing_settings(dict(_oryx, CFG_ORYX_OFFICE="smile", CFG_ORYX_USERNAME="api", CFG_ORYX_PASSWORD="p")) == []
assert L.missing_settings(dict(GOOD, CFG_PMS="Open Dental")) == [], "a forgiving spelling of Open Dental"
assert any("unknown practice system 'dentrix'" in m for m in L.missing_settings(dict(GOOD, CFG_PMS="Dentrix"))), "unknown -> not started, clearly"
assert L.missing_settings(dict({k: v for k, v in GOOD.items() if k != "GHL_LOCATION_ID"}, CFG_GHL_LOCATION_ID="x")) == []
cl = L.build_clinics({"CLINICS": "a,b", "GHL_PRIVATE_TOKEN": "shared!", **{"A__" + k: v for k, v in GOOD.items() if k != "GHL_PRIVATE_TOKEN"},
                      **clinic_env("B__")}, data_root="/tmp/x")
assert "GHL_PRIVATE_TOKEN" in cl["a"].problem and not cl["b"].problem, (cl["a"].problem, cl["b"].problem)

print("--- 4. the REAL program: python webhook_server.py with CLINICS runs one copy per clinic behind one port")
port = free_port()
data = tempfile.mkdtemp()
base_env = {k: v for k, v in os.environ.items() if not k.startswith(("CFG_", "DEMO__", "SMILE__", "BROKEN__"))}
for k in ("WEBHOOK_SECRET", "GHL_PRIVATE_TOKEN", "OPENDENTAL_CUSTOMER_KEY", "RENDER_EXTERNAL_URL", "KEEPALIVE_URL"):
    base_env.pop(k, None)
base_env.update({"CLINICS": "demo,smile,broken,orx", "PORT": str(port), "DATA_DIR": data, "PAYMENT_CHECK_MINUTES": "0",
                 "OPENDENTAL_BASE_URL": "http://127.0.0.1:9/none", "GHL_BASE_URL": "http://127.0.0.1:9/none",
                 **clinic_env("DEMO__", WEBHOOK_SECRET="demo-secret", OPENDENTAL_CUSTOMER_KEY="demo-od-key"),
                 **clinic_env("SMILE__", WEBHOOK_SECRET="smile-secret", OPENDENTAL_CUSTOMER_KEY="smile-od-key"),
                 "BROKEN__WEBHOOK_SECRET": "x",
                 **{"ORX__" + k: v for k, v in GOOD.items() if k not in ("OPENDENTAL_CUSTOMER_KEY", "WEBHOOK_SECRET")},
                 "ORX__WEBHOOK_SECRET": "orx-secret", "ORX__CFG_PMS": "oryx", "ORX__CFG_ORYX_OFFICE": "nowhere-test",
                 "ORX__CFG_ORYX_USERNAME": "api", "ORX__CFG_ORYX_PASSWORD": "orx-pass"})
proc = subprocess.Popen([sys.executable, os.path.join(HERE, "webhook_server.py")], env=base_env, cwd=data,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
try:
    B = f"http://127.0.0.1:{port}"
    wait_for(B + "/health")
    wait_for(B + "/health", ok=lambda r: r.json()["clinics"].get("demo") == "running" and r.json()["clinics"].get("smile") == "running")
    wait_for(B + "/c/demo/health"); wait_for(B + "/c/smile/health")
    h = requests.get(B + "/health").json()
    assert h["clinics"]["broken"] == "not started", h

    # each clinic only accepts ITS OWN secret and ITS OWN Open Dental key
    post = lambda path, **kw: requests.post(B + path, timeout=10, **kw)
    assert post("/c/demo/ghl?secret=demo-secret", json={"contact_id": "C1"}).status_code == 200
    assert post("/c/demo/ghl?secret=smile-secret", json={"contact_id": "C1"}).status_code == 401, "another clinic's secret"
    assert post("/c/smile/ghl?secret=smile-secret", json={"contact_id": "C1"}).status_code == 200
    assert post("/c/smile/ghl", headers={"X-Webhook-Secret": "smile-secret"}, json={"contact_id": "C1"}).status_code == 200, "header form"
    assert post("/c/demo/opendental", headers={"Authorization": "ODFHIR x/demo-od-key"}, json=[{"AptNum": 1}]).status_code == 200
    assert post("/c/demo/opendental", headers={"Authorization": "ODFHIR x/smile-od-key"}, json=[{"AptNum": 1}]).status_code == 401
    assert post("/c/smile/opendental", headers={"Authorization": "ODFHIR x/smile-od-key"}, json=[{"AptNum": 1}]).status_code == 200

    # old addresses (no /c/<id>) still reach the default clinic (the first one)
    assert post("/ghl?secret=demo-secret", json={"contact_id": "C1"}).status_code == 200
    assert post("/ghl?secret=smile-secret", json={"contact_id": "C1"}).status_code == 401

    # an Oryx clinic runs beside the Open Dental ones: read-only, polled, its own address for "look now"
    wait_for(B + "/c/orx/health")
    assert requests.post(B + "/c/orx/pms?secret=orx-secret", timeout=10).status_code == 200
    assert requests.post(B + "/c/orx/oryx?secret=orx-secret", timeout=10).status_code == 200, "the old /oryx address too"
    assert requests.post(B + "/c/orx/pms?secret=demo-secret", timeout=10).status_code == 401, "another clinic's secret"
    assert requests.post(B + "/c/demo/pms?secret=demo-secret", timeout=10).status_code == 404, "Open Dental sends its own events"
    assert post("/c/orx/ghl?secret=orx-secret", json={"appointment_id": "E1"}).status_code == 200
    # unknown clinic / clinic not set up
    assert requests.get(B + "/c/nobody/health").status_code == 404
    r = requests.get(B + "/c/broken/health"); assert r.status_code == 503 and "GHL_PRIVATE_TOKEN" in r.json()["error"], r.text

    # the booking widget of each clinic talks to that clinic: the page loads the widget from its own folder
    w = requests.get(B + "/c/smile/scheduler/widget.js"); assert w.status_code == 200 and "attachShadow" in w.text
    page = requests.get(B + "/c/smile/scheduler").text; assert 'src="scheduler/widget.js"' in page
    assert requests.get(B + "/c/smile/scheduler/config").status_code == 200

    # saved files are kept apart
    time.sleep(1)
    assert os.path.isdir(os.path.join(data, "demo")) and os.path.isdir(os.path.join(data, "smile"))
    assert not os.path.exists(os.path.join(data, "broken"))

    # a clinic that crashes is restarted on its own (this check needs Linux, like the host; skipped on Windows)
    if os.path.isdir("/proc"):
        import signal
        demo_pid = None
        for p in os.listdir("/proc"):
            if not p.isdigit() or int(p) == proc.pid:
                continue
            try:
                envtxt = open(f"/proc/{p}/environ", "rb").read().split(b"\0")
                if b"CLINIC_ID=demo" in envtxt and int(open(f"/proc/{p}/stat").read().split()[3]) == proc.pid:
                    demo_pid = int(p)
            except OSError:
                pass
        assert demo_pid, "demo's process not found"
        os.kill(demo_pid, signal.SIGKILL)
        assert requests.get(B + "/c/smile/health").status_code == 200, "smile is not affected"
        time.sleep(1)
        wait_for(B + "/c/demo/health")
        print("    (demo restarted on its own)")
    else:
        print("    (crash-restart check skipped: it needs Linux, which is what Render runs)")
finally:
    if os.name == "nt":
        # Windows has no "please stop" signal for the server: stop it and its clinic copies together
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    proc.terminate()
    try:
        out, _ = proc.communicate(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill(); out, _ = proc.communicate()
time.sleep(1)
assert "[demo]" in out and "[smile]" in out, "each clinic's log lines carry its id"
assert "[orx]" in out and "Practice system: Oryx (read-only" in out and "Practice system: Open Dental." in out, out[-3000:]
assert "orx-pass" not in out
assert "[broken] NOT STARTED" in out, out[-2000:]
for secret in ("demo-secret", "smile-secret", "demo-od-key", "smile-od-key"):
    assert secret not in out, "a secret was printed in the log: " + secret
try:
    requests.get(f"http://127.0.0.1:{L.INTERNAL_BASE_PORT}/health", timeout=2); raise SystemError("a clinic process outlived the server")
except requests.RequestException:
    pass

print("--- 5. a copy left over from a killed run never answers for the clinic, and dies by itself")
port = free_port(); data = tempfile.mkdtemp()
squatter = subprocess.Popen([sys.executable, "-m", "http.server", str(L.INTERNAL_BASE_PORT), "--bind", "127.0.0.1"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(1.5)
env5 = dict(base_env, CLINICS="demo", PORT=str(port), DATA_DIR=data)
proc = subprocess.Popen([sys.executable, os.path.join(HERE, "webhook_server.py")], env=env5, cwd=data,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
try:
    B = f"http://127.0.0.1:{port}"
    wait_for(B + "/c/demo/health", ok=lambda r: r.status_code == 200 and "queued" in r.text)
    assert requests.post(B + "/c/demo/ghl?secret=demo-secret", json={"contact_id": "C1"}, timeout=10).status_code == 200
finally:
    squatter.kill()
    proc.kill()          # killed hard, like Windows does: the clinic copy must notice and stop by itself
    out5, _ = proc.communicate()
time.sleep(5)
assert "is already taken by another program" in out5, out5[-1500:]
_alive = [p for p in range(9101, 9104) if L.port_in_use(p)]
assert not _alive, f"a clinic copy outlived the server on port(s) {_alive}"

print("--- 6. a clinic's settings can live in ONE secret file (clinic_<id>.json) instead of many variables")
import json as _json
sdir = tempfile.mkdtemp()
with open(os.path.join(sdir, "clinic_smile.json"), "w") as f:
    _json.dump(dict(GOOD, CFG_CALENDAR_MAP=[{"ghl_calendar_id": "c", "op": 1, "prov": 1, "online": False}],
                    CFG_BLOCK_SHOW_OPERATORY=False, PAYMENT_CHECK_MINUTES=0, WEBHOOK_SECRET="from-file"), f)
e6 = {"CLINICS": "demo,smile", "CLINIC_SETTINGS_DIR": sdir, **clinic_env("DEMO__"), "SMILE__WEBHOOK_SECRET": "from-env"}
cl = L.build_clinics(e6, data_root="/tmp/x")
assert not cl["smile"].problem, cl["smile"].problem
ce = cl["smile"].env
assert ce["GHL_PRIVATE_TOKEN"] == "t" and ce["WEBHOOK_SECRET"] == "from-env", "a variable wins over the file"
assert _json.loads(ce["CFG_CALENDAR_MAP"])[0]["online"] is False and ce["CFG_BLOCK_SHOW_OPERATORY"] == "false" and ce["PAYMENT_CHECK_MINUTES"] == "0"
assert "OPENDENTAL_CUSTOMER_KEY" not in cl["demo"].env or cl["demo"].env["OPENDENTAL_CUSTOMER_KEY"] == "k"
assert cl["demo"].env["GHL_PRIVATE_TOKEN"] == "t" and "CFG_CALENDAR_MAP" not in cl["demo"].env, "one clinic's file never reaches another"
with open(os.path.join(sdir, "clinic_demo.json"), "w") as f:
    f.write("{not json")
cl = L.build_clinics(e6, data_root="/tmp/x")
assert "can't be read as JSON" in cl["demo"].problem and not cl["smile"].problem, cl["demo"].problem
# the real program reads it the same way (CFG_ values from the file reach config.py)
os.remove(os.path.join(sdir, "clinic_demo.json"))
import envconfig, importlib, config as _c
envconfig.apply({k: v for k, v in L.build_clinics(e6, data_root="/tmp/x")["smile"].env.items() if k.startswith("CFG_")})
assert _c.CALENDAR_MAP[0]["online"] is False and _c.BLOCK_SHOW_OPERATORY is False

print("--- 7. DATA_DIR that can't be written (no disk mounted) -> the clinic still runs, with a loud warning")
port = free_port(); blocker = tempfile.mktemp(); open(blocker, "w").write("x")   # a FILE where the folder should be
env7 = dict(base_env, CLINICS="demo", PORT=str(port), DATA_DIR=os.path.join(blocker, "var", "data"))
proc = subprocess.Popen([sys.executable, os.path.join(HERE, "webhook_server.py")], env=env7, cwd=tempfile.mkdtemp(),
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
try:
    wait_for(f"http://127.0.0.1:{port}/c/demo/health", ok=lambda r: r.status_code == 200 and "queued" in r.text)
finally:
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    proc.terminate()
    out7, _ = proc.communicate(timeout=20)
assert "can't write to DATA_DIR" in out7 and "TEMPORARY folder" in out7, out7[-1500:]
assert "Traceback" not in out7, out7[-1500:]

print("\nLAUNCHER TESTS PASSED")
