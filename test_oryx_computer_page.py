"""An Oryx clinic's computer on the dashboard (Dec 30): added with its Oryx address only, the install files, whether Oryx is signed
in there, and the alert emails.   python test_oryx_computer_page.py"""
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_agent_setup.py"), encoding="utf-8").read()
exec(src.split('clinic_registry.add("od300001"')[0])      # dashboard, an admin signed in (a), staff (s), check, plain, post, beat
import io  # noqa: E402
import zipfile  # noqa: E402
import agent_release  # noqa: E402
import launcher  # noqa: E402
import server_alerts  # noqa: E402
from pms.opendental import relay  # noqa: E402

restarted = []
clinic_registry.apply = lambda cid: restarted.append(cid) or (True, "")
text = lambda page: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<(script|style).*?</\1>", "", page, flags=re.S)))

print("--- adding an Oryx clinic")
form = a.get("/dashboard/clinics/new?pms=oryx").get_data(as_text=True)
check("only its Oryx address is asked, no user name or password", 'name="ORYX_OFFICE"' in form and "ORYX_USERNAME" not in form and "ORYX_PASSWORD" not in form)


def add(name, office):
    page = a.get("/dashboard/clinics/new").get_data(as_text=True)
    return a.post("/dashboard/clinics/new", data={"csrf": re.search(r'name="csrf" value="([^"]+)"', page).group(1),
                                                  "once": re.search(r'name="once" value="([^"]+)"', page).group(1), "name": name, "pms": "oryx", "ORYX_OFFICE": office})


for bad in ("", "abc", "https://evil.example/abc.myoryx.ca", "abc.myoryx.ca.evil.com"):
    r = add("Bad One", bad)
    check(f"refused: {bad!r}", r.status_code == 200 and "Oryx address" in r.get_data(as_text=True))
r = add("Lake Oryx", "https://LakeOryx.myoryx.ca/kois/index.html#/schedule")
CID = next(c for c, e in clinic_registry.clinics().items() if e.get("name") == "Lake Oryx")
own = launcher.split_environment(CID, launcher.clinic_ids(os.environ), os.environ)[1]
check("added: its address, and a token of its own; no Oryx sign-in", r.status_code == 302 and clinic_registry.effective(CID, "ORYX_OFFICE") == "lakeoryx.myoryx.ca"
      and len(clinic_registry.agent_token(CID)) > 30 and not [k for k in own if "ORYX_USER" in k or "ORYX_PASS" in k])
check("nothing of Oryx is missing", not [m for m in launcher.missing_settings(own) if "ORYX" in m])
setup = a.get(f"/dashboard/clinics/{CID}/setup").get_data(as_text=True)
check("Setup: leads to the clinic's computer, no Oryx login card", "Set up the clinic's computer" in setup.replace("&#39;", "'") and 'id="pmslogin"' not in setup
      and "Connect the clinic's computer" in setup.replace("&#39;", "'") and "Open Dental" not in text(setup.split('id="setup-steps"')[1].split("2. ")[0]))

print("--- its Clinic computer page")
PAGE = f"/dashboard/oryx/{CID}/agent"
p = a.get(PAGE).get_data(as_text=True)
check("it's there, and in the clinic's menu", "Not installed yet" in p and PAGE in setup)
check("no word about Open Dental", "Open Dental" not in text(p.split('id="agent-status"')[1]) and "Open Dental" not in text(p.split('class="sub"')[1].split("</p>")[0]))
check("says what to sign in with, in the setup's own words", "Oryx username and password" in p and "All set" in p and "small box" not in p)
plain(p, "not installed yet")
rel_dir = agent_release.folder(clinics.DATA_ROOT)
agent_release.save(rel_dir, "ProfoundAgent-0.7.6.exe", io.BytesIO(b"MZ" + b"x" * 1100000), "t")
r = post(a, PAGE, action="download")
check("a program that doesn't know Oryx yet isn't given out", r.mimetype == "text/html" and "0.7.9" in r.get_data(as_text=True))
agent_release.save(rel_dir, "ProfoundAgent-0.7.9.exe", io.BytesIO(b"MZ" + b"y" * 1100000), "t")
r = post(a, PAGE, action="download")
z = zipfile.ZipFile(io.BytesIO(r.get_data()))
f = json.loads(z.read("agent.json"))
check("the install files: the program, and a file for Oryx", sorted(z.namelist()) == ["ProfoundAgent.exe", "agent.json"] and f["pms"] == "oryx" and f["office"] == "lakeoryx.myoryx.ca"
      and f["agent_token"] == clinic_registry.agent_token(CID) and f["clinic"] == CID and "database" not in f)
check("staff without the right can't", s.get(PAGE).status_code in (302, 403))
r = post(a, PAGE, action="office", office="nonsense"); check("a wrong address isn't saved", "Oryx address" in r.get_data(as_text=True) and clinic_registry.effective(CID, "ORYX_OFFICE") == "lakeoryx.myoryx.ca")
r = post(a, PAGE, action="office", office="https://lake2.myoryx.ca/"); check("the address can be corrected", clinic_registry.effective(CID, "ORYX_OFFICE") == "lake2.myoryx.ca" and "by themselves" in text(r.get_data(as_text=True)))
check("... nobody is told to download or install anything again", "download the install files again" not in text(r.get_data(as_text=True)).lower())
connected = []
real_connect, clinic_registry.connect = clinic_registry.connect, lambda cid: connected.append(cid) or True
post(a, PAGE, action="office", office="lake2.myoryx.ca"); clinic_registry.connect = real_connect
check("a clinic that isn't started: its computers hear it too", connected == [CID])


def show(state, seen=0, **more):
    clinics._cache.pop(CID, None)
    now = time.time()
    beat(CID, {"route": "agent", "last_seen": now - seen, "version": "0.7.8", "computer": "FRONT", "health": dict({"oryx": state, "opendental": "", "database": "off"}, **more)})
    return a.get(PAGE).get_data(as_text=True)


print("--- what it says about Oryx")
p = show("in"); check("signed in", "Connected" in p and "Reading Oryx" in p and "Working" in p and "Open Dental" not in text(p.split('id="agent-status"')[1]))
plain(p, "connected")
p = show("box"); check("somebody has to sign in: said at the top, with where", "sign in to Oryx" in p.split('id="agent-checks"')[0] and "bottom right" in p.split('id="agent-checks"')[0])
p = show("nobody"); check("nobody is signed in to Windows", "signed in to Windows" in p.split('id="agent-checks"')[0])
p = show("runtime"); check("the missing part of Windows", "WebView2" in p.split('id="agent-checks"')[0])
p = show("in", seen=9999); check("off", "Not connected" in p)
check("Setup knows it too", "The clinic's computer is off" in a.get(f"/dashboard/clinics/{CID}/setup").get_data(as_text=True).replace("&#39;", "'"))

print("--- several computers")
now = time.time()
pcs = [{"name": "FRONT", "charge": True, "on": True, "oryx": "in", "last_seen": now, "version": "0.7.9"}, {"name": "OFFICE", "charge": False, "on": True, "oryx": "in", "last_seen": now, "version": "0.7.9"},
       {"name": "ROOM 3", "charge": False, "on": True, "oryx": "box", "last_seen": now, "version": "0.7.9"}, {"name": "ROOM 4", "charge": False, "on": False, "oryx": "", "last_seen": now - 7200, "version": "0.7.9"}]


def with_pcs(rows):
    clinics._cache.pop(CID, None)
    beat(CID, {"route": "agent", "last_seen": now, "version": "0.7.9", "computer": "FRONT", "computers": rows, "health": {"oryx": "in", "opendental": "", "database": "off"}})
    return a.get(PAGE).get_data(as_text=True)


json.dump([{"kind": "power_lost", "at": now - 500, "from": now - 900, "to": now - 500, "computer": "FRONT"}, {"kind": "installed", "at": now - 100, "computer": "OFFICE"}],
          open(os.path.join(ROOT, CID, "agent_events.json"), "w"))
p = with_pcs(pcs); lst = text(p.split('id="agent-computers"')[1].split("</section>")[0])
check("all are listed: in charge, ready, needs a sign-in, off", bool(re.search(r"FRONT.*In charge.*OFFICE.*Ready.*ROOM 3.*Needs a sign-in.*ROOM 4.*Off.*2 h ago", lst)) or print("   ", lst))
check("what happened says on which computer", "FRONT" in p.split('id="agent-events"')[1] and "OFFICE" in p.split('id="agent-events"')[1])
plain(p, "several computers")
check("the setup says: on every computer", "every computer" in text(p).lower())
p1 = with_pcs(pcs[:1]); one_ = text(p1.split('id="agent-computers"')[1].split("</section>")[0]) if 'id="agent-computers"' in p1 else ""
check("one computer: listed too, so it's clear which one is in charge (Patrice, Dec 30)", "FRONT" in one_ and "In charge" in one_ and "only one so far" in one_) or print("   ", one_)
check("several: not that sentence", "only one so far" not in lst)
check("none yet: no list", 'id="agent-computers"' not in with_pcs([]))
os.remove(os.path.join(ROOT, CID, "agent_events.json"))

print("--- a clinic from before, with an Oryx sign-in kept here")
clinic_registry.add("ox200009", "Old Oryx", "oryx", {"ORYX_OFFICE": "old.myoryx.ca"}, {"ORYX_USERNAME": "u", "ORYX_PASSWORD": "p"}, "t")
check("no token until its setup is started", not clinic_registry.agent_token("ox200009") and 'id="pmslogin"' in a.get("/dashboard/clinics/ox200009/setup").get_data(as_text=True))
OLD = "/dashboard/oryx/ox200009/agent"
p = a.get(OLD).get_data(as_text=True)
check("its page: not set up, and that Oryx isn't read", "Not set up" in p and "isn't read" in p.replace("&#39;", "'") and "online service" not in p)
post(a, OLD, action="prepare")
check("Start the setup makes its token", len(clinic_registry.agent_token("ox200009")) > 30 and clinic_registry.agent_settings("ox200009")["route"] == "agent")
check("... and its old sign-in isn't shown or asked any more", 'id="pmslogin"' not in a.get("/dashboard/clinics/ox200009/setup").get_data(as_text=True))
check("a program connected: nothing is switched or restarted for Oryx", (beat("ox200009", {"route": "agent", "last_seen": time.time()}), restarted.clear(),
      clinic_registry.use_connected_computers(["ox200009"], ROOT))[2] == [] and restarted == [])

print("--- while the clinic isn't started, its computer can connect")
started = []
launcher.SERVING[0] = True
real_clinic = launcher.Clinic
launcher.Clinic = lambda cid, port, env: started.append((cid, env.get("CONNECT_ONLY"))) or type("C", (), {"start": lambda s: None, "problem": "", "proc": None, "stop": lambda s: None})()
check("an Oryx clinic's too", clinic_registry.connect(CID) is True and started == [(CID, "1")])
launcher.Clinic = real_clinic; launcher.CONNECTING.clear(); launcher.SERVING[0] = False

print("--- the server")
import config  # noqa: E402
config.AGENT_TOKEN, was = "T", getattr(config, "PMS", "opendental")
config.PMS = "oryx"
check("Oryx only ever goes through the clinic's computer", relay.route() == "agent" and not relay.program_writes())
config.AGENT_TOKEN = ""; check("... or nowhere", relay.route() == "cloud")
import webhook_server as wsv  # noqa: E402
config.AGENT_TOKEN = "T"; relay._reset_for_tests()
cl = wsv.app.test_client()
H = lambda who, oryx: {"X-Agent-Token": "T", "X-Agent-Id": who, "X-Agent-Computer": who.upper(), "X-Agent-Oryx": oryx, "X-Agent-Version": "0.7.9"}
os.chdir(__import__("tempfile").mkdtemp())
cl.get("/agent/hello", headers=H("one", "in")); cl.get("/agent/hello", headers=H("two", "in"))
open("agent_details_wanted", "w").write("1")
r1 = cl.post("/agent/health", json={"snapshot": {"oryx": "in", "disk_free_gb": 11}}, headers=H("one", "in")).get_json()
r2 = cl.post("/agent/health", json={"snapshot": {"oryx": "in", "disk_free_gb": 22}}, headers=H("two", "in")).get_json()
check("only the one in charge is asked for its details, and its checks are kept", r1["send_details"] is True and r2["send_details"] is False and json.load(open("agent_health.json"))["disk_free_gb"] == 11)
config.ORYX_OFFICE = "https://Lake3.myoryx.ca/kois/"
check("every computer is told the clinic's address with its next report", all(cl.post("/agent/health", json={}, headers=H(w, "in")).get_json().get("office") == "lake3.myoryx.ca" for w in ("one", "two")))
config.ORYX_OFFICE = "lake3"; check("... never an incomplete one", not cl.post("/agent/health", json={}, headers=H("one", "in")).get_json().get("office"))
cl.get("/agent/hello", headers=H("one", "off"))
b = wsv._agent_beat()
check("one shuts down: the other is in charge right away, and the dashboard gets both", [(x["name"], x["charge"]) for x in b["computers"]] == [("ONE", False), ("TWO", True)] and b["computer"] == "TWO")
config.PMS = was
ws = open(os.path.join(HERE, "webhook_server.py"), encoding="utf-8").read()
check("the computer's Oryx state is passed on to the dashboard", '"oryx"' in ws[ws.index("def _agent_beat"):ws.index("_beat_now")])

print("--- the emails to Profound")


def alerts(state=None, seen=0, down=None, since=3600):
    now = time.time()
    h = {"oryx": state, "opendental": "", "database": "off", "bad_since": {"oryx": now - since if state != "in" else None}}
    json.dump({"at": now, "pms": "Oryx", "queued": 0, "pms_down_since": now - down if down else None,
               "agent": {"route": "agent", "last_seen": now - seen, "health": h}}, open(os.path.join(ROOT, CID, "heartbeat.json"), "w"))
    c = type("C", (), {"running": lambda s: True, "problem": ""})()
    return server_alerts.check({CID: c}, ROOT, now)


got = alerts("box", down=7200)
check("somebody has to sign in: one email, not two", list(got) == [f"computer:{CID}:oryx"] and "sign in to Oryx" in str(got))
check("just now: not yet", alerts("box", since=60) == {})
check("nobody signed in to Windows, or the computer off: the clinic is closed, no email", alerts("nobody", down=7200) == {} and alerts("in", seen=9999, down=7200) == {})
got = alerts("in", down=7200)
check("Oryx itself doesn't answer: said, without the old advice about a password here", list(got) == [f"pms:{CID}"] and "password" not in str(got))
print("--- Admin > Clinic program (Patrice, Dec 30: Mississauga wasn't in the list)")
show("in"); cp = a.get("/dashboard/clinic-program").get_data(as_text=True)
check("an Oryx clinic's computer is listed there too, with its update", f'data-row="{CID}"' in cp and "Lake Oryx" in cp)
check("... and followed while it updates", CID in [r["id"] for r in a.get("/dashboard/clinic-program?status=1").get_json()["rows"]])
check("the page no longer says it's only for Open Dental", "Open Dental" not in text(cp.split('class="sub"')[1].split("</p>")[0]))
print("ALL ORYX COMPUTER PAGE TESTS PASSED" if not failed else f"{failed} FAILED")
sys.stdout.flush(); os._exit(1 if failed else 0)
