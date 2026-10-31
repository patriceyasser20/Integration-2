"""Offline check of the deployment helpers.  Run: python test_deploy.py"""
import os, sys, shutil, subprocess, tempfile, importlib
import config

print("--- 1. CFG_ variables override config.py, values are read as JSON when possible")
import envconfig
done = envconfig.apply({"CFG_PMS": "oryx", "CFG_SCHEDULER_MIN_NOTICE_HOURS": "0", "CFG_SCHEDULER_ALERT_EMAILS": '["a@b.com"]',
                        "CFG_SCHEDULER_HOURS": '{"0": [["08:30", "17:00"]], "5": [["09:00", "13:00"]]}',
                        "CFG_CALENDAR_MAP": '[{"ghl_calendar_id": "abc", "op": 1, "prov": 1}]', "CFG_ORYX_OFFICE": "demo", "CFG_": "x", "OTHER": "1"})
assert sorted(done) == ["CALENDAR_MAP", "ORYX_OFFICE", "PMS", "SCHEDULER_ALERT_EMAILS", "SCHEDULER_HOURS", "SCHEDULER_MIN_NOTICE_HOURS"], done
assert config.PMS == "oryx" and config.SCHEDULER_MIN_NOTICE_HOURS == 0 and config.SCHEDULER_ALERT_EMAILS == ["a@b.com"]
assert config.SCHEDULER_HOURS == {0: [("08:30", "17:00")], 5: [("09:00", "13:00")]}, config.SCHEDULER_HOURS
assert config.CALENDAR_MAP[0]["ghl_calendar_id"] == "abc" and config.ORYX_OFFICE == "demo"

print("--- 2. prepare_deploy.py makes a copy with no secrets in it")
here = os.path.dirname(os.path.abspath(__file__))
work = tempfile.mkdtemp()
for f in os.listdir(here):
    if f.endswith((".py", ".js")):
        shutil.copy(os.path.join(here, f), work)
shutil.copytree(os.path.join(here, "pms"), os.path.join(work, "pms"), ignore=shutil.ignore_patterns("__pycache__"))
secrets = [v for v in (os.environ.get("OPENDENTAL_DEVELOPER_KEY") or config.__dict__.get("OPENDENTAL_DEVELOPER_KEY"),
                       config.__dict__.get("OPENDENTAL_CUSTOMER_KEY"), config.__dict__.get("GHL_PRIVATE_TOKEN"),
                       config.__dict__.get("WEBHOOK_SECRET")) if v and len(str(v)) > 5]
out = subprocess.run([sys.executable, os.path.join(work, "prepare_deploy.py")], capture_output=True, text=True, cwd=work)
assert out.returncode == 0, out.stdout + out.stderr
dep = os.path.join(work, "deploy")
for name in os.listdir(dep):
    p = os.path.join(dep, name)
    if os.path.isfile(p):
        body = open(p, encoding="utf-8", errors="ignore").read()
        for s in secrets:
            assert str(s) not in body, f"a secret is in deploy/{name}"
assert "tests" not in os.listdir(dep) and not any(n.startswith("test_") or n.endswith(".json") for n in os.listdir(dep)), os.listdir(dep)
for must in ("requirements.txt", ".gitignore", "webhook_server.py", "config.py", "scheduler_widget.js", "envconfig.py", "launcher.py"):
    assert must in os.listdir(dep), must
assert "tzdata" in open(os.path.join(dep, "requirements.txt")).read()
for s in secrets:
    assert str(s) not in out.stdout, "the script must never print a secret"

print("--- 3. the safe copy still starts: it imports, and secrets come from the environment")
env = dict(os.environ, OPENDENTAL_CUSTOMER_KEY="from-env", GHL_PRIVATE_TOKEN="tok", WEBHOOK_SECRET="sec")
r = subprocess.run([sys.executable, "-c", "import config, envconfig; envconfig.apply(); import webhook_server; "
                    "print(config.OPENDENTAL_CUSTOMER_KEY, config.WEBHOOK_SECRET, webhook_server.WEBHOOK_SECRET)"],
                   capture_output=True, text=True, cwd=dep, env=env)
assert r.returncode == 0 and r.stdout.split()[-3:] == ["from-env", "sec", "sec"], r.stdout + r.stderr

print("--- 3b. without the Oryx and clinic-alert files the program still starts and the checks pass")
assert os.path.isfile(os.path.join(dep, "pms", "opendental", "client.py")) and os.path.isfile(os.path.join(dep, "pms", "oryx", "sync.py")), "the adapters are deployed"
for f in ("oryx_client.py", "oryx_sync.py", "oryx_probe.py", "clinic_notify.py"):
    p_ = os.path.join(dep, f)
    if os.path.exists(p_): os.remove(p_)
shutil.rmtree(os.path.join(dep, "pms", "oryx"))   # an Open Dental-only copy still starts
r = subprocess.run([sys.executable, "-c", "import config, envconfig; envconfig.apply(); import webhook_server, scheduler; print('ok')"],
                   capture_output=True, text=True, cwd=dep, env=env)
assert r.returncode == 0 and r.stdout.strip().endswith("ok"), r.stdout + r.stderr

print("--- 4. a half-written secret line (multi-line) is still removed")
import prepare_deploy
src = 'import os\nGHL_PRIVATE_TOKEN = os.environ.get(\n    "GHL_PRIVATE_TOKEN",\n    "pit-123456789")\nX = 1\n'
safe = prepare_deploy.strip_secrets(src)
assert "pit-123456789" not in safe and safe.endswith("X = 1\n") and not prepare_deploy.leaked(safe), safe
assert prepare_deploy.leaked('WEBHOOK_SECRET = "abc12345"')
print("--- 5. the keep-alive timer opens the server's own /health address, and can be switched off")
import http.server, threading as _th, time as _t, os as _os
import webhook_server, config as _cfg
_hits = []
class _H(http.server.BaseHTTPRequestHandler):
    def do_GET(self): _hits.append(self.path); self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a): pass
_srv = http.server.HTTPServer(("127.0.0.1", 0), _H); _th.Thread(target=_srv.serve_forever, daemon=True).start()
_cfg.KEEPALIVE_URL = f"http://127.0.0.1:{_srv.server_port}/"
_cfg.KEEPALIVE_MINUTES = 0.01          # 0.6 s for the test
assert webhook_server.start_keepalive() is not None
_t.sleep(1.8); assert _hits and set(_hits) == {"/health"}, _hits
_cfg.KEEPALIVE_MINUTES = 0; assert webhook_server.start_keepalive() is None, "0 = off"
_cfg.KEEPALIVE_MINUTES = 10; _cfg.KEEPALIVE_URL = ""; _os.environ.pop("RENDER_EXTERNAL_URL", None)
assert webhook_server.start_keepalive() is None, "no address known (running on your own computer) = off"
_os.environ["RENDER_EXTERNAL_URL"] = "https://x.onrender.com"; assert webhook_server.start_keepalive() is not None, "Render sets this itself"

print("--- a secret kept in a comment, set twice, or indented is removed too")
import prepare_deploy as _pd
_t = ('GHL_PRIVATE_TOKEN = os.environ.get("GHL_PRIVATE_TOKEN", "pit-old-1234567890")\n# old: pit-old-1234567890\n'
      'if True:\n    WEBHOOK_SECRET = "abcdefghijk123"\nGHL_PRIVATE_TOKEN = "pit-new-0987654321"\nPMS = "oryx"\n')
_o = _pd.strip_secrets(_t)
assert "pit-old" not in _o and "pit-new" not in _o and "abcdefghijk" not in _o and not _pd.leaked(_o), _o
assert 'PMS = "oryx"' in _o and '    WEBHOOK_SECRET = os.environ.get' in _o
print("\nDEPLOY TESTS PASSED")
