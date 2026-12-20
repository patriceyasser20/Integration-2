"""The clinic computer's health (Dec 20: "if something happened to the computer, we can identify it from our side"):
what happened while it was off (shut down properly, lost power, crashed, asleep, no internet), the checks (Open
Dental's API Service, its data, disk, memory, a Windows restart waiting, the clock), the server keeping them, and the
"Send details to Profound" details without passwords or patient details.
    python test_agent_health.py"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "agent"))
import health  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class Probe:
    def __init__(self):
        self.boot, self.unexpected, self.api, self.free = 1_700_000_000.0, False, "RUNNING", (120.0, 60.0)
        self.restart = False

    def boot_time(self):
        return self.boot

    def unexpected_shutdowns(self, since):
        return self.unexpected

    def service_state(self, name):
        return self.api

    def disk(self):
        return self.free

    def memory_free_pct(self):
        return 40.0

    def restart_pending(self):
        return self.restart

    def windows(self):
        return "Windows-11"


class R:
    def __init__(self, code=200, body=None):
        self.status_code, self._b = code, body or {}

    def json(self):
        return self._b


class Http:
    def __init__(self):
        self.posts, self.up, self.want_details = [], True, False

    def post(self, url, json=None, headers=None, timeout=None):
        if not self.up:
            raise OSError("no internet")
        self.posts.append((url, json))
        return R(200, {"ok": True, "send_details": self.want_details and url.endswith("/agent/health")})


class Reader:
    def __init__(self):
        self.ok = True

    def now(self):
        if not self.ok:
            raise RuntimeError("Can't connect to MySQL server on '127.0.0.1'")
        return "2026-12-20 10:00:00"


class Agent:
    def __init__(self):
        self.http, self.server, self.reader = Http(), "https://srv.test/c/od1", Reader()
        self.agent_headers = {"X-Agent-Token": "TOKEN-SECRET", "X-Agent-Computer": "FRONT-PC"}
        self.cfg = {"clinic": "od1", "server": "https://srv.test", "agent_token": "TOKEN-SECRET",
                    "customer_key": "CUST-KEY", "developer_key": "DEV-KEY", "opendental": "http://127.0.0.1:30223",
                    "database": {"host": "127.0.0.1", "name": "opendental", "user": "profound_ro",
                                 "password": "DB-PASS"}}
        self.api_ok_at, self.api_error = None, ""


def fresh(folder=None, probe=None, clock=None):
    folder = folder or tempfile.mkdtemp()
    clock = clock or Clock()
    return health.Health(Agent(), probe or Probe(), folder, "0.5.0", clock), folder, clock


def kinds(h):
    return [e["kind"] for e in h.events]


print("--- 1. what happened while it was off, worked out at the next start")
h, folder, clock = fresh()
h.on_start()
check("the first start: 'installed'", kinds(h) == ["installed"])

h, folder, clock = fresh()
h.on_start()
h.events.clear()
clock.t += 3600
h.goodbye()                                                       # Windows shuts down at the end of the day
check("a proper stop is written to disk first, then told to the server ('stopping')",
      json.load(open(os.path.join(folder, health.STATE_FILE)))["clean"] is True
      and any(j and j.get("events", [{}])[-1].get("kind") == "stopping" for _u, j in h.agent.http.posts))
clock.t += 14 * 3600
p = Probe()
p.boot = clock.t - 120                                            # Windows started again this morning
h2, _f, _c = fresh(folder, p, clock)
h2.on_start()
check("...the next morning: 'shut down properly', from when it stopped to when Windows started",
      h2.events[-1]["kind"] == "shutdown" and h2.events[-1]["from"] == clock.t - 14 * 3600
      and h2.events[-1]["to"] == p.boot)

h3, folder, clock = fresh()
h3.on_start()
clock.t += 600
h3.goodbye()                                                      # an update, the computer stays on
clock.t += 20
h4, _f, _c = fresh(folder, Probe(), clock)                        # boot long ago: no restart
h4.on_start()
check("a stop without a restart (an update, someone stopped it): 'the program was stopped'",
      h4.events[-1]["kind"] == "program_stopped")

h5, folder, clock = fresh()
h5.on_start()
clock.t += 300
h5.tick()                                                         # alive at this time ...
alive = clock.t
clock.t += 7200                                                   # ... then nothing (no goodbye)
p = Probe()
p.boot, p.unexpected = clock.t - 60, True
h6, _f, _c = fresh(folder, p, clock)
h6.on_start()
check("no proper stop, and Windows recorded an unexpected shutdown: 'lost power or crashed', from its last sign of life",
      h6.events[-1]["kind"] == "power_lost" and h6.events[-1]["from"] == alive)
p.unexpected = False
h7, folder7, clock7 = fresh(probe=Probe())
h7.on_start()
clock7.t += 7200
p7 = Probe()
p7.boot = clock7.t - 30
h8, _f, _c = fresh(folder7, p7, clock7)
h8.on_start()
check("no proper stop, restarted, nothing recorded: 'restarted without a proper shutdown'",
      h8.events[-1]["kind"] == "restart_unclean")
h9, folder9, clock9 = fresh()
h9.on_start()
clock9.t += 100
h10, _f, _c = fresh(folder9, Probe(), clock9)                     # no restart, no goodbye
h10.on_start()
check("no proper stop and no restart: 'the program stopped by itself'", h10.events[-1]["kind"] == "program_crashed")

h11, folder11, clock11 = fresh()
open(os.path.join(folder11, "ProfoundAgent.old.exe"), "w").write("x")
h11.on_start()
check("a computer that had the program before these reports: 'updated', not 'installed'", kinds(h11) == ["updated"])
clock11.t += 60
h11.goodbye()
clock11.t += 15
h12 = health.Health(Agent(), Probe(), folder11, "0.5.1", clock11)
h12.on_start()
check("a stop and a start on a newer program, no restart: 'updated'", h12.events[-1]["kind"] == "updated")

print("--- 2. asleep, no internet")
h, folder, clock = fresh()
h.on_start()
clock.t += 30
h.tick()
clock.t += 3 * 3600                                               # the computer slept
h.tick()
check("a long gap between two checks: 'asleep', from .. to", h.events[-1]["kind"] == "asleep"
      and h.events[-1]["to"] - h.events[-1]["from"] == 3 * 3600)
h.net_failed()
clock.t += 600
h.net_ok()
check("Profound's server unreachable for 10 minutes: 'no internet', from .. to", h.events[-1]["kind"] == "no_internet")
h.net_failed()
clock.t += 30
h.net_ok()
check("...a 30-second blip isn't reported", h.events[-1]["kind"] == "no_internet" and len(
    [e for e in h.events if e["kind"] == "no_internet"]) == 1)

print("--- 3. nothing is lost while there's no internet")
h.agent.http.up = False
try:
    h.send()
except OSError:
    pass
check("the events wait in a file next to the program", len(json.load(open(os.path.join(folder, health.OUTBOX_FILE)))) >= 3)
h.agent.http.up = True
h.send()
sent = h.agent.http.posts[-1][1]
check("...and go to the server once it answers, then the file is emptied",
      [e["kind"] for e in sent["events"]] == ["installed", "asleep", "no_internet"]
      and json.load(open(os.path.join(folder, health.OUTBOX_FILE))) == [])

print("--- 4. the checks")
snap = sent["snapshot"]
check("Open Dental's API Service, its data, disk, memory, a Windows restart waiting, the clock",
      snap["api_service"] == "RUNNING" and snap["database"] == "ok" and snap["disk_free_gb"] == 120.0
      and snap["memory_free_pct"] == 40.0 and snap["restart_pending"] is False and snap["clock"] == clock.t)
h.probe.api, h.agent.reader.ok, h.probe.free = "STOPPED", False, (1.2, 0.8)
t0 = clock.t
s1 = h.snapshot()
clock.t += 900
s2 = h.snapshot()
check("a check going wrong keeps the time it started (so the server alerts after 10 minutes, not at once)",
      s1["bad_since"]["api_service"] == t0 and s2["bad_since"]["api_service"] == t0
      and s2["bad_since"]["database"] == t0 and s2["bad_since"]["disk"] == t0)
h.probe.api = "RUNNING"
check("...and forgets it once it's right again", h.snapshot()["bad_since"]["api_service"] is None)
check("the database trouble is noted, cut short", any("couldn't be read" in e["text"] for e in s2["errors"]))

print("--- 5. 'Send details to Profound': the log and settings, without keys, passwords or patient details")
with open(os.path.join(folder, "agent.log"), "w") as f:
    f.write("2026-12-20 10:00 INFO job 5: GET /patients?Email=jane.doe@example.com&Phone=4165550199 -> 200\n"
            "2026-12-20 10:01 WARNING Lead check failed for (416) 555-0199 jane.doe@example.com\n")
h.agent.http.want_details = True
h.send()
url, det = h.agent.http.posts[-1]
text = json.dumps(det)
check("asked by the server: the details are sent", url.endswith("/agent/details") and det["log"])
check("...no keys or passwords", not any(x in text for x in ("TOKEN-SECRET", "CUST-KEY", "DEV-KEY", "DB-PASS"))
      and det["settings"]["database"]["password_set"] is True)
check("...no emails or phone numbers from the log", "jane.doe" not in text and "4165550199" not in text
      and "555-0199" not in text)
import threading  # noqa: E402
h.agent.update_now = threading.Event()
h.agent.http.want_details = False
orig = h.agent.http.post
h.agent.http.post = lambda url, json=None, headers=None, timeout=None: R(200, {"ok": True, "update": True})
h.send()
h.agent.http.post = orig
check("the server says a newer program is waiting: the program takes it now, not within the hour",
      h.agent.update_now.is_set())
check("scrub keeps the rest readable", health.scrub("Lead check failed for (416) 555-0199 x@y.com: 400")
      == "Lead check failed for [number] [email]: 400")

print("--- 6. the server keeps them (clinic process)")
os.chdir(tempfile.mkdtemp())
import config  # noqa: E402
import webhook_server as ws  # noqa: E402
from pms.opendental import relay  # noqa: E402
config.AGENT_TOKEN = "T"
c = ws.app.test_client()
H = {"X-Agent-Token": "T", "X-Agent-Computer": "FRONT-PC", "X-Agent-Version": "0.5.0"}
check("without the agent's token: refused", c.post("/agent/health", json={}).status_code == 401
      and c.post("/agent/details", json={}).status_code == 401)
r = c.post("/agent/health", headers=H, json={"snapshot": dict(snap, clock=__import__("time").time() + 600),
                                              "events": [{"kind": "shutdown", "at": 1, "from": 1, "to": 2}]})
check("a report: kept, the events in the clinic's folder", r.status_code == 200
      and json.load(open(ws.AGENT_EVENTS))[-1]["kind"] == "shutdown")
check("...the snapshot goes into the heartbeat (with the clock compared to the server's)",
      ws._agent_beat()["health"]["api_service"] == "RUNNING" and 590 < ws._agent_beat()["health"]["clock_off"] < 610)
check("...the computer counts as heard from", relay.agent_online())
check("...and the checks are kept on disk (shown after a server restart)",
      json.load(open("agent_health.json"))["api_service"] == "RUNNING")
open(ws.AGENT_DETAILS_WANTED, "w").write("1")
check("the dashboard asked for details: the answer says so", c.post("/agent/health", headers=H, json={}).get_json()
      ["send_details"] is True)
c.post("/agent/details", headers=H, json={"settings": {"version": "0.5.0"}, "log": ["a line"]})
check("...the details are kept and the request cleared", json.load(open(ws.AGENT_DETAILS))["log"] == ["a line"]
      and not os.path.exists(ws.AGENT_DETAILS_WANTED))

release = tempfile.mkdtemp()
import agent_release  # noqa: E402
agent_release.for_clinic = lambda: release
open(os.path.join(release, "ProfoundAgent.exe"), "wb").write(b"MZ" + b"x" * 100)
json.dump({"version": "0.6.0", "sha256": "ab", "size": 102}, open(os.path.join(release, "release.json"), "w"))
if agent_release.info(release):
    check("the health answer says a newer program is waiting (computer on 0.5.0, server has 0.6.0)",
          c.post("/agent/health", headers=H, json={}).get_json()["update"] is True)
    check("...not when it's already on it", c.post("/agent/health", headers=dict(H, **{"X-Agent-Version": "0.6.0"}),
                                                  json={}).get_json()["update"] is False)
r = c.post("/agent/update/progress", headers=dict(H, **{"X-Agent-Version": "0.5.0"}),
           json={"stage": "downloading", "percent": 40, "version": "0.6.0"})
check("the computer's update steps are kept for the dashboard", r.status_code == 200
      and json.load(open(ws.AGENT_UPDATE))["percent"] == 40)
check("...an unknown step refused", c.post("/agent/update/progress", headers=H, json={"stage": "x"}).status_code == 400)
c.post("/agent/update/progress", headers=H, json={"stage": "restarting", "version": "0.6.0"})
c.post("/agent/health", headers=dict(H, **{"X-Agent-Version": "0.6.0"}), json={})
check("...the new version's first report finishes it", json.load(open(ws.AGENT_UPDATE))["stage"] == "done")

print(f"\n{'AGENT HEALTH TESTS PASSED' if not failed else f'{failed} FAILED'}")
sys.exit(1 if failed else 0)
