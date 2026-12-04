"""Email alerts for the server's owner (server_alerts.py, Dec 4):  python test_server_alerts.py
A watchdog in the front door emails ALERT_EMAIL_TO when something needs fixing now; once, repeated at most every
6 hours while it lasts, then "Fixed". No patient details, no secrets in the emails."""
import json
import os
import shutil
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ["DATA_ROOT"] = ROOT
os.environ["RENDER_EXTERNAL_URL"] = "https://pc.example.com"
import server_alerts as sa  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    if not ok:
        failed += 1


sent = []


class FakeSMTP:
    def __init__(self, host, port, timeout=None):
        self.host, self.port = host, port
        if FakeSMTP.refuse:
            raise OSError("Network is unreachable")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self):
        self.tls = True

    def login(self, user, pw):
        self.who = (user, pw)

    def send_message(self, msg):
        sent.append({"to": msg["To"], "from": msg["From"], "subject": msg["Subject"], "body": msg.get_content(),
                     "server": (self.host, self.port), "tls": getattr(self, "tls", False), "login": self.who})


FakeSMTP.refuse = False
sa.smtplib.SMTP = FakeSMTP
ENV = {"ALERT_EMAIL_TO": "me@x.com, me2@x.com", "ALERT_SMTP_USER": "bot@gmail.com",
       "ALERT_SMTP_PASSWORD": "abcd efgh ijkl mnop"}

print("--- settings and sending")
for k in ENV:
    os.environ.pop(k, None)
check("not set up: nothing is sent", not sa.configured() and sa.send("x", "y") is False and sent == [])
os.environ.update(ENV)
check("set up: Gmail by default (587, STARTTLS), the app password's spaces dropped, to every address",
      sa.configured() and sa.send("Hello", "Body") and sent[-1]["server"] == ("smtp.gmail.com", 587)
      and sent[-1]["tls"] and sent[-1]["login"] == ("bot@gmail.com", "abcdefghijklmnop")
      and sent[-1]["to"] == "me@x.com, me2@x.com" and sent[-1]["subject"] == "[Profound Connector] Hello")
FakeSMTP.refuse = True
check("the mail server unreachable: False, never an error", sa.send("x", "y") is False)
FakeSMTP.refuse = False
sent.clear()

print("--- a problem: once, again every 6 h, then Fixed")
T = 1_800_000_000.0
check("new: emailed", sa.problem("ghl:demo", "demo: GHL connection broken", "why", T) == "sent" and len(sent) == 1
      and sent[0]["subject"] == "[Profound Connector] demo: GHL connection broken"
      and "https://pc.example.com/dashboard" in sent[0]["body"] and "No patient details" in sent[0]["body"])
check("still going an hour later: not again", sa.problem("ghl:demo", "t", "why", T + 3600) == "quiet" and len(sent) == 1)
check("6 hours later: once more, 'Still:'", sa.problem("ghl:demo", "demo: GHL connection broken", "why", T + 6 * 3600 + 1)
      == "sent" and sent[-1]["subject"].endswith("Still: demo: GHL connection broken") and "since" in sent[-1]["body"])
check("over: one 'Fixed' email; nothing more", sa.fixed("ghl:demo", T + 7 * 3600) and sent[-1]["subject"].endswith(
    "Fixed: demo: GHL connection broken") and not sa.fixed("ghl:demo") and "ghl:demo" not in sa.active())
os.environ["ALERT_REPEAT_HOURS"] = "1"
sent.clear()
sa.problem("k", "t", "x", T)
check("ALERT_REPEAT_HOURS changes the repeat", sa.problem("k", "t", "x", T + 3601) == "sent" and len(sent) == 2)
sa.fixed("k")
os.environ.pop("ALERT_REPEAT_HOURS")
sent.clear()
sa.problem("e", "a crash", "x", T, kind="event")
check("a one-off (a crash): never 'Fixed'", sa.fixed("e", T + 10) and len(sent) == 1)
check("the state is kept on the disk (a restart doesn't email again)",
      os.path.exists(os.path.join(ROOT, "server_alerts.json")))


def boom():
    raise KeyError("Jane Doe")


try:
    boom()
except KeyError as ex:
    w = sa.where_from(ex)
check("where a crash happened: our file and line, never the error's text", w.startswith("test_server_alerts.py:")
      and "boom" in w and "Jane" not in w)

print("--- the watchdog's checks")


class C:
    def __init__(self, problem="", restarts=0, running=True):
        self.problem, self.restarts, self._run = problem, restarts, running

    def running(self):
        return self._run


def folder(cid, **files):
    os.makedirs(os.path.join(ROOT, cid), exist_ok=True)
    for name, data in files.items():
        with open(os.path.join(ROOT, cid, name.replace("_json", ".json")), "w") as f:
            json.dump(data, f)


NOW = time.time()
sa._started[0] = NOW - 3600
folder("ok", heartbeat_json={"at": NOW - 30, "pms": "Open Dental", "queued": 0, "pms_down_since": None})
check("all well: nothing", sa.check({"ok": C()}, ROOT, NOW, audit=[], disk=(100, 50)) == {})
w = sa.check({"ns": C(problem="GHL_PRIVATE_TOKEN is missing")}, ROOT, NOW)
check("a clinic not started: why", "stopped:ns" in w and "GHL_PRIVATE_TOKEN is missing" in w["stopped:ns"][1])
folder("cr", heartbeat_json={"at": NOW})
cr = C(restarts=1)
sa.check({"cr": cr}, ROOT, NOW - 600)
cr.restarts = 4
check("3 restarts within 15 minutes: keeps crashing", "crash:cr" in sa.check({"cr": cr}, ROOT, NOW))
check("... and no more restarts for 15 minutes: over", "crash:cr" not in sa.check({"cr": cr}, ROOT, NOW + 16 * 60))
folder("si", heartbeat_json={"at": NOW - 31 * 60})
check("no heartbeat for 30+ minutes: quiet", "silent:si" in sa.check({"si": C()}, ROOT, NOW))
check("... not while it's stopped on purpose (not running)", "silent:si" not in sa.check({"si": C(running=False)}, ROOT, NOW))
sa._started[0] = NOW - 60
check("... nor in the server's first 30 minutes", "silent:si" not in sa.check({"si": C()}, ROOT, NOW))
sa._started[0] = NOW - 3600
folder("pm", heartbeat_json={"at": NOW, "pms": "Oryx", "pms_down_since": NOW - 16 * 60})
w = sa.check({"pm": C()}, ROOT, NOW)
check("the practice system down 15+ minutes: named", "pms:pm" in w and w["pms:pm"][0] == "pm: Oryx isn't answering")
folder("pm2", heartbeat_json={"at": NOW, "pms": "Oryx", "pms_down_since": NOW - 5 * 60})
check("... not for a short blip", sa.check({"pm2": C()}, ROOT, NOW) == {})
folder("q", heartbeat_json={"at": NOW, "queued": 250})
check("a queue stuck above 200: unusual", "queue:q" in sa.check({"q": C()}, ROOT, NOW))
folder("g", heartbeat_json={"at": NOW}, ghl_auth_json={"wanted": "app", "using": "none", "error": "invalid_grant"})
w = sa.check({"g": C()}, ROOT, NOW)
check("GHL sign-in broken: with GHL's reason", "ghl:g" in w and "invalid_grant" in w["ghl:g"][1])
recent = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(NOW - 600))
old = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(NOW - 7200))
folder("f", heartbeat_json={"at": NOW}, problems_json={
    "a": {"kind": "failed", "last": recent, "name": "Jane Doe"}, "b": {"kind": "failed", "last": recent},
    "c": {"kind": "failed", "last": recent}, "d": {"kind": "failed", "last": old},
    "e": {"kind": "no_details", "last": recent}})
w = sa.check({"f": C()}, ROOT, NOW)
check("3 failed changes in the last hour: emailed, without the patients' names", "failed:f" in w
      and "3 changes" in w["failed:f"][1] and "Jane" not in json.dumps(w))
folder("f2", heartbeat_json={"at": NOW}, problems_json={
    "a": {"kind": "failed", "last": recent}, "b": {"kind": "failed", "last": recent}})
check("... 2 aren't enough (a retry can fail now and then)", "failed:f2" not in sa.check({"f2": C()}, ROOT, NOW))
check("the disk 90% full: unusual", "disk" in sa.check({}, ROOT, NOW, disk=(100, 91)) and
      "disk" not in sa.check({}, ROOT, NOW, disk=(100, 80)))
iso = lambda t: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))  # noqa: E731
bad = [{"at": iso(NOW - 60), "action": "sign-in failed", "who": f"u{i % 3}@x.com"} for i in range(10)]
w = sa.check({}, ROOT, NOW, audit=bad)
check("10 wrong passwords in 15 minutes: unusual (how many accounts)", "signins" in w and "3 account" in w["signins"][1])
check("... not 9, nor old ones", "signins" not in sa.check({}, ROOT, NOW, audit=bad[:9]) and "signins" not in sa.check(
    {}, ROOT, NOW, audit=[dict(b, at=iso(NOW - 3600)) for b in bad]))

print("--- one look (tick)")
for k in list(sa.active()):
    sa.fixed(k)
sent.clear()
sa._started[0] = time.time() - 10
check("the first 5 minutes after a start (a deploy): silent", sa.tick({"g": C()}, ROOT) == {} and not sent)
sa._started[0] = NOW - 3600
sa.tick({"g": C(), "ok": C()}, ROOT, NOW)
check("a problem: emailed once", [s["subject"] for s in sent] == ["[Profound Connector] g: GHL connection broken"])
sa.tick({"g": C(), "ok": C()}, ROOT, NOW + 60)
check("next minute: nothing new", len(sent) == 1)
folder("g", ghl_auth_json={"wanted": "app", "using": "app"})
sa.tick({"g": C(), "ok": C()}, ROOT, NOW + 120)
check("fixed: 'Fixed' email", sent[-1]["subject"] == "[Profound Connector] Fixed: g: GHL connection broken")
sent.clear()
folder("ok", server_errors_json=[{"at": "2026-12-04 05:00:00", "path": "/scheduler/book", "type": "KeyError",
                                  "where": "scheduler.py:10 in book"}])
sa.tick({"ok": C()}, ROOT, NOW + 180)
check("crashes already there at the first look: not emailed (only new ones)", not sent)
folder("ok", server_errors_json=[{"at": "2026-12-04 05:00:00", "path": "/scheduler/book", "type": "KeyError",
                                  "where": "scheduler.py:10 in book"},
                                 {"at": "2026-12-04 06:00:00", "path": "/c/ok/ghl", "type": "ValueError",
                                  "where": "handlers.py:99 in x"}])
sa.tick({"ok": C()}, ROOT, NOW + 240)
check("a new crash in a clinic: emailed with the page and the place", len(sent) == 1
      and "ok: a crash (ValueError)" in sent[0]["subject"] and "/c/ok/ghl" in sent[0]["body"]
      and "handlers.py:99" in sent[0]["body"])

print("--- the clinics' side")
import pms_health  # noqa: E402
pms_health.ok()
pms_health.failed(100.0)
pms_health.failed(200.0)
check("the practice system's first failed look is kept; ok() clears it", pms_health.down_since() == 100.0
      and (pms_health.ok() or pms_health.down_since() is None))
import launcher  # noqa: E402
env = launcher.child_environment("demo", ["demo"], dict(ENV, CLINICS="demo", DEMO__GHL_PRIVATE_TOKEN="t",
                                                        ALERT_SMTP_HOST="h"), 9000, ROOT)
check("the alert mailbox never reaches a clinic's process", not any(k.startswith("ALERT_") for k in env))
src = open(os.path.join(HERE, "webhook_server.py"), encoding="utf-8").read()
check("the heartbeat says since when the practice system is down", '"pms_down_since": pms_health.down_since()' in src)
check("od_outage and the Oryx loop report it", "pms_health.failed()" in open(os.path.join(HERE, "od_outage.py")).read()
      and "pms_health.failed()" in open(os.path.join(HERE, "pms", "oryx", "sync.py")).read()
      and "pms_health.ok()" in open(os.path.join(HERE, "pms", "oryx", "sync.py")).read())
check("the front door starts the watchdog", "server_alerts.start(clinics" in open(os.path.join(HERE, "launcher.py")).read())

shutil.rmtree(ROOT, ignore_errors=True)
if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL SERVER ALERT TESTS PASSED")
