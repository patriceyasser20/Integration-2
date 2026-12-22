"""The Profound Agent set up from the dashboard (Dec 15): its token and route are made here and kept encrypted (the
Supabase vault), never typed on Render; a ready agent.json downloads (recorded); the Agent tab shows online / last
seen from the clinic's heartbeat; the Overview turns amber and an email goes out when the agent is offline.
    python test_agent_setup.py"""
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_clinic_form.py"), encoding="utf-8").read()
exec(src.split("# the rest of this test uses fixed ids")[0])   # dashboard, an admin signed in (a), staff (s)
os.environ["CLINICS"] = "demo,rend"
os.environ["REND__OPENDENTAL_CUSTOMER_KEY"] = "REND-KEY"
os.environ["OPENDENTAL_DEVELOPER_KEY"] = "DEV-KEY"
clinic_registry.merge_into(os.environ)
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


TECH = ("token", "route", "agent.json", "render", "__", "setup-database", "profoundagent", "api", "0.2.2",
        "cfg_", "variable", "deploy", "vault", "supabase", "json")


def plain(page, when):
    """The Clinic computer tab, for a non-technical admin: none of the technical words in what they read."""
    body = page.split('<p class="crumbs">', 1)[-1]
    body = re.sub(r"<script.*?</script>|<style.*?</style>", "", body, flags=re.S)
    body = re.sub(r'<(input|form|button)[^>]*>', "", body)             # field names / values aren't read
    text = re.sub(r"<[^>]+>", " ", body).lower()
    found = [w for w in TECH if w in text]
    check(f"plain words only ({when})", not found or print("   found:", found))


def post(client, url, **data):
    return client.post(url, data=dict(data, csrf=csrf_of(client.get(url))))


def beat(cid, agent, at=None):
    d = os.path.join(ROOT, cid)
    os.makedirs(d, exist_ok=True)
    hb = {"at": time.time() if at is None else at, "pms": "Open Dental", "queued": 0, "pms_down_since": None}
    if agent:
        hb["agent"] = agent
    json.dump(hb, open(os.path.join(d, "heartbeat.json"), "w"))


clinic_registry.add("od300001", "Lakeside Dental", "opendental", {}, {"OPENDENTAL_CUSTOMER_KEY": "LAKE-KEY"}, "t")
restarted = []
clinic_registry.apply = lambda cid: restarted.append(cid) or (True, "")
PAGE = "/dashboard/opendental/od300001/agent"

print("--- 1. a new clinic: no agent yet, nothing changes")
html_ = a.get(PAGE).get_data(as_text=True)
check("the Clinic computer tab opens for a Profound admin, 'Not set up', Open Dental's online service",
      "Not set up" in html_ and "Start the setup" in html_ and ">Clinic computer<" in html_)
plain(html_, "not set up")
check("...not for Profound staff", s.get(PAGE).status_code == 403)
check("...and the clinic's route is cloud", clinic_registry.agent_settings("od300001")["route"] == "cloud")

print("--- 2. make the token: kept encrypted, in Supabase, the route unchanged")
r = post(a, PAGE, action="prepare")
token = clinic_registry.agent_token("od300001")
stored = vault.get("od300001", clinic_registry.SECRET) or {}
check("a long random token is made", len(token) >= 40 and stored.get("AGENT_TOKEN") == token)
check("...in the encrypted store, the database holding unreadable bytes only",
      token.encode() not in open(os.environ["VAULT_SQLITE"], "rb").read())
check("...the clinic's program gets it (OD300001__AGENT_TOKEN), the route still cloud",
      os.environ.get("OD300001__AGENT_TOKEN") == token and clinic_registry.agent_settings("od300001")["route"] == "cloud")
check("...the clinic restarted to use it", restarted == ["od300001"])
check("...the token never shown on the page", token not in r.get_data(as_text=True))
plain(r.get_data(as_text=True), "set up")
post(a, PAGE, action="prepare")
check("a second click keeps the same token", clinic_registry.agent_token("od300001") == token)

print("--- 3. one zip with both files: the newest program and the install file, recorded")
import io, zipfile, agent_release  # noqa: E401,E402
r = post(a, PAGE, action="download")
check("no program on the server yet: it says to upload it first (plain words)",
      "upload it first on the Clinic program page" in html.unescape(r.get_data(as_text=True)))
PROGRAM = b"MZ" + os.urandom(1_050_000)
agent_release.save(agent_release.folder(clinics.DATA_ROOT), "ProfoundAgent-0.4.2.exe", io.BytesIO(PROGRAM), "t")


def unzip(resp):
    try:
        z = zipfile.ZipFile(io.BytesIO(resp.data))
        return {n: z.read(n) for n in z.namelist()}
    except zipfile.BadZipFile:
        return {}


r = post(a, PAGE, action="download")
files = unzip(r)
f = json.loads(files.get("agent.json", b"{}"))
check("downloads as one zip named for the clinic", r.status_code == 200
      and "Profound setup OD300001.zip" in r.headers.get("Content-Disposition", ""))
check("...with the program, the install file and the clinic's guide, side by side",
      sorted(files) == ["How to install.pdf", "ProfoundAgent.exe", "agent.json"] and files["ProfoundAgent.exe"] == PROGRAM
      and files["How to install.pdf"].startswith(b"%PDF"))
check("...the install file has the server, the clinic, its token, and no Open Dental key at all (Dec 22: nothing there needs one)",
      f.get("clinic") == "od300001" and f.get("agent_token") == token and "customer_key" not in f
      and "developer_key" not in f and "opendental" not in f and f.get("server", "").startswith("https://"))
check("...the database user left for the program to make", f.get("database", {}).get("user") == "")
check("...the download is in the Activity log",
      "downloaded the clinic computer's install files" in open(os.path.join(ROOT, "dashboard", "audit.jsonl")).read())
check("...never without the page's security code",
      a.post(PAGE, data={"action": "download"}).status_code in (400, 403))
page = a.get(PAGE).get_data(as_text=True)
check("the page says how to install it: Extract All, double-click, Done", "Extract All" in page
      and "Run anyway" in page and "Download the install files" in page)
print("--- 4. the route: the agent only once it's online")
r = post(a, PAGE, action="route", route="agent")
check("'the clinic's computer' refused while it never connected", "isn't connected yet" in html.unescape(r.get_data(as_text=True))
      and clinic_registry.agent_settings("od300001")["route"] == "cloud")
beat("od300001", {"route": "cloud", "last_seen": time.time() - 15, "version": "0.2.2", "computer": "FRONTDESK-PC"})
html_ = a.get(PAGE).get_data(as_text=True)
check("the tab shows it Connected and the computer's name", "Connected" in html_ and "FRONTDESK-PC" in html_)
plain(html_, "connected")
restarted.clear()
post(a, PAGE, action="route", route="agent")
check("now switched: kept in the clinic's settings (CFG_OPENDENTAL_ROUTE), restarted",
      clinic_registry.agent_settings("od300001")["route"] == "agent"
      and os.environ.get("OD300001__CFG_OPENDENTAL_ROUTE") == "agent" and restarted == ["od300001"])
post(a, PAGE, action="route", route="nonsense")
check("an unknown route is refused", clinic_registry.agent_settings("od300001")["route"] == "agent")

print("--- 5. the agent goes offline: Overview amber, an email")
beat("od300001", {"route": "agent", "last_seen": time.time() - 20 * 60, "version": "0.2.2", "computer": "FRONTDESK-PC"})
o = clinics.overview("od300001")
check("Overview: 'Computer offline', and why it matters", o["health_label"] == "Computer offline"
      and "Online bookings still go through" in o["health_note"])
import server_alerts  # noqa: E402


class C:
    problem, restarts = "", 0

    def running(self):
        return True


server_alerts._started[0] = time.time() - 3600
out = server_alerts.check({"od300001": C()}, ROOT)
check("no email when the clinic's computer is off (Dec 20: shut down = the clinic is closed)",
      not [k for k in out if k.startswith("agent:")])
hb = json.load(open(os.path.join(ROOT, "od300001", "heartbeat.json")))
hb["pms_down_since"] = time.time() - 60 * 60
json.dump(hb, open(os.path.join(ROOT, "od300001", "heartbeat.json"), "w"))
check("...nor 'Open Dental isn't answering' because of it", "pms:od300001" not in server_alerts.check({"od300001": C()}, ROOT))
beat("od300001", {"route": "agent", "last_seen": time.time() - 30})
hb = json.load(open(os.path.join(ROOT, "od300001", "heartbeat.json")))
hb["pms_down_since"] = time.time() - 60 * 60
json.dump(hb, open(os.path.join(ROOT, "od300001", "heartbeat.json"), "w"))
check("...but with the computer on and Open Dental not answering: the email still goes",
      "pms:od300001" in server_alerts.check({"od300001": C()}, ROOT))
beat("od300001", {"route": "agent", "last_seen": time.time() - 60})
check("...and the Overview no longer says offline while it's heard from",
      clinics.overview("od300001")["health_label"] != "Computer offline")
beat("od300001", None)
check("a clinic without an agent: no agent line at all", clinics.agent_status("od300001") is None)

print("--- 6. a new token: confirm by typing the id")
post(a, PAGE, action="new_token", confirm="nope")
check("a wrong id: nothing changes", clinic_registry.agent_token("od300001") == token)
post(a, PAGE, action="new_token", confirm="OD300001")
check("the right id: a different token", clinic_registry.agent_token("od300001") not in ("", token))

print("--- 7. a clinic set up on Render (the pilot's token typed there)")
os.environ["REND__AGENT_TOKEN"] = "PILOT-TOKEN-1234567890"
os.environ["REND__CFG_OPENDENTAL_ROUTE"] = "agent"
RP = "/dashboard/opendental/rend/agent"
html_ = a.get(RP).get_data(as_text=True)
check("no 'old way' button (Dec 15: not needed)", "Set up the old way" not in html_ and "Move it here" not in html_)
plain(html_, "set up on Render")
r = post(a, RP, action="prepare")
check("'Keep it in the dashboard': the SAME token copied into the encrypted store (the agent keeps working)",
      (vault.get("rend", clinic_registry.KEYS) or {}).get("AGENT_TOKEN") == "PILOT-TOKEN-1234567890"
      and "next restart" in r.get_data(as_text=True))
plain(r.get_data(as_text=True), "after moving")
check("...and the route Render sets (agent) copied too, so deleting it there doesn't go back to the cloud",
      (vault.get("rend", clinic_registry.KEYS) or {}).get("OPENDENTAL_ROUTE") == "agent")
check("...the route can't be changed here while Render sets it",
      "ask Profound's developer" in html.unescape(post(a, RP, action="route", route="cloud").get_data(as_text=True)))
del os.environ["REND__AGENT_TOKEN"], os.environ["REND__CFG_OPENDENTAL_ROUTE"]
clinic_registry.merge_into(os.environ)
check("the Render variables deleted: the clinic gets the token AND the route from the store",
      os.environ.get("REND__AGENT_TOKEN") == "PILOT-TOKEN-1234567890"
      and os.environ.get("REND__CFG_OPENDENTAL_ROUTE") == "agent"
      and clinic_registry.agent_settings("rend")["token_from"] == "dashboard")
beat("rend", {"route": "cloud", "last_seen": time.time() - 5})
post(a, RP, action="route", route="agent_then_cloud")
check("...and its route is changed here now", clinic_registry.agent_settings("rend")["route"] == "agent_then_cloud"
      and (vault.get("rend", clinic_registry.KEYS) or {}).get("OPENDENTAL_ROUTE") == "agent_then_cloud")
r = post(a, RP, action="download")
rf = json.loads(unzip(r).get("agent.json", b"{}"))
check("its install file has its own token and no Open Dental key", rf.get("agent_token") == clinic_registry.agent_token("rend") and "REND-KEY" not in json.dumps(rf))

print("--- 9. the Clinic program page: a new version for every clinic computer (Profound admin only)")
import io  # noqa: E402
CP = "/dashboard/clinic-program"
check("staff can't open it", s.get(CP).status_code == 403)
html_ = a.get(CP).get_data(as_text=True)
check("in the Admin menu, plain words, the version clinics get", "Clinic program" in html_ and "0.4.2" in html_)
prog = b"MZ" + os.urandom(1_100_000)
r = a.post(CP, data={"csrf": csrf_of(a.get(CP)), "program": (io.BytesIO(prog), "ProfoundAgent-0.9.0.exe")},
           content_type="multipart/form-data")
check("after the upload the page is opened again (a reload doesn't send the file twice)",
      r.status_code == 302 and r.headers["Location"].endswith(CP))
page = a.get(CP).get_data(as_text=True)
check("uploaded: ready, every clinic computer takes it by itself", "Version 0.9.0 is ready" in page
      and "within an hour" in page)
beat("rend", {"route": "agent", "last_seen": time.time() - 5, "version": "0.4.0"})
page = a.get(CP).get_data(as_text=True)
check("...each clinic computer listed with its version, 'Updating within the hour'",
      "0.4.0" in page and "Waiting for the computer to start" in page and 'class="cp-track waiting"' in page)
def up_row():
    return [x for x in a.get(CP + "?status=1").get_json()["rows"] if x["id"] == "rend"][0]


uf = os.path.join(ROOT, "rend", "agent_update.json")
json.dump({"stage": "downloading", "percent": 50, "version": "0.9.0", "at": time.time()}, open(uf, "w"))
r1 = up_row()
json.dump({"stage": "checking", "version": "0.9.0", "at": time.time()}, open(uf, "w"))
r2 = up_row()
json.dump({"stage": "restarting", "version": "0.9.0", "at": time.time()}, open(uf, "w"))
r3 = up_row()
check("Dec 20: the progress line follows the computer: downloading 50%, checking, starting the new version",
      r1["state"] == "downloading" and "50%" in r1["text"] and r1["pct"] == 45 and r2["state"] == "checking"
      and r3["state"] == "restarting" and r1["pct"] < r2["pct"] < r3["pct"])
json.dump({"stage": "failed", "reason": "the download was damaged", "version": "0.9.0", "at": time.time()}, open(uf, "w"))
check("...or why it didn't update", up_row()["state"] == "failed" and "damaged" in up_row()["text"])
json.dump({"stage": "restarting", "version": "0.9.0", "at": time.time() - 600}, open(uf, "w"))
beat("rend", {"route": "agent", "last_seen": time.time() - 600, "version": "0.4.0"})
check("...the new version never came back: someone needs to check the computer", up_row()["state"] == "stuck")
beat("rend", {"route": "agent", "last_seen": time.time() - 5, "version": "0.9.0"})
check("...back on the new version: up to date", up_row()["state"] == "done" and up_row()["pct"] == 100)
os.remove(uf)
beat("rend", {"route": "agent", "last_seen": time.time() - 5, "version": "0.4.0"})
check("...recorded in the Activity log", "uploaded a new clinic computer program" in
      open(os.path.join(ROOT, "dashboard", "audit.jsonl")).read())
r = a.post(CP, data={"csrf": csrf_of(a.get(CP)), "program": (io.BytesIO(prog), "ProfoundAgent-0.8.0.exe")},
           content_type="multipart/form-data")
check("an older one is refused, in plain words", "Not uploaded" in html.unescape(r.get_data(as_text=True)))
r = a.post(CP, data={"csrf": csrf_of(a.get(CP)), "program": (io.BytesIO(prog), "ProfoundAgent-0.9.5.exe")},
           content_type="multipart/form-data", headers={"X-Requested-With": "fetch"})
check("sent by the progress bar: a short 'done' answer; the page then shows it ready",
      r.status_code == 200 and r.get_json() == {"ok": True} and "Version 0.9.5 is ready" in a.get(CP).get_data(as_text=True))
r = a.post(CP, data={"csrf": csrf_of(a.get(CP)), "program": (io.BytesIO(prog), "ProfoundAgent-0.1.0.exe")},
           content_type="multipart/form-data", headers={"X-Requested-With": "fetch"})
check("...or why not, in plain words", r.status_code == 400 and "isn't newer" in r.get_json()["error"])
page = a.get(CP).get_data(as_text=True)
check("the page has the progress bar (hidden until an upload starts)", 'id="upbar"' in page and "data-upload" in page)
import shutil, subprocess  # noqa: E401,E402
if shutil.which("node"):
    js = open(os.path.join(HERE, "dashboard", "static", "ui.js"), encoding="utf-8").read()
    js = js[js.index("// Clinic program page (Dec 15)"):]
    harness = r"""
var handler, el = {}, xhrs = [], went = null;
function mk(id){ return el[id] = {id: id, hidden: true, style: {}, textContent: "", attrs: {},
  setAttribute: function(k, v){ this.attrs[k] = v; }, querySelector: function(){ return el.meter; }}; }
["upbox", "upbar", "uptext", "uperr"].forEach(mk); el.meter = mk("meter");
var btn = {disabled: false};
var form = {hasAttribute: function(n){ return n === "data-upload"; }, getAttribute: function(){ return "/dashboard/clinic-program"; },
  querySelector: function(q){ return q.indexOf("file") >= 0 ? {files: [{name: "ProfoundAgent-1.0.0.exe"}]} : btn; }};
var document = {addEventListener: function(t, f){ if (t === "submit") handler = f; }, getElementById: function(id){ return el[id]; }};
var window = {XMLHttpRequest: 1, FormData: 1, location: {pathname: "/x", set href(v){ went = v; }}};
function FormData(f){}
function XMLHttpRequest(){ this.l = {}; this.upload = {l: {}, addEventListener: function(t, f){ this.l[t] = f; }}; this.headers = {}; xhrs.push(this); }
XMLHttpRequest.prototype.addEventListener = function(t, f){ this.l[t] = f; };
XMLHttpRequest.prototype.open = function(m, u){ this.url = u; };
XMLHttpRequest.prototype.setRequestHeader = function(k, v){ this.headers[k] = v; };
XMLHttpRequest.prototype.send = function(){};
var realNow = Date.now, t0 = realNow(), tick = 0; Date.now = function(){ return t0 + (tick++) * 10000; };
""" + js + r"""
var prevented = false;
handler({target: form, preventDefault: function(){ prevented = true; }});
var x = xhrs[0];
var start = 0;
x.upload.l.progress({lengthComputable: true, loaded: 5 * 1048576, total: 20 * 1048576});
var mid = el.uptext.textContent, w = el.upbar.style.width;
x.upload.l.load();
var checking = el.uptext.textContent;
x.status = 200; x.responseText = '{"ok": true}'; x.l.load();
var okWent = went;
handler({target: form, preventDefault: function(){}});
var y = xhrs[1]; y.status = 400; y.responseText = '{"error": "Not uploaded: version 1.0.0 is not newer."}'; y.l.load();
console.log(JSON.stringify({prevented: prevented, mid: mid, w: w, checking: checking, okWent: okWent,
  err: el.uperr.textContent, errShown: !el.uperr.hidden, hdr: x.headers["X-Requested-With"], btn: btn.disabled}));
"""
    out = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
    res = json.loads(out.stdout.strip().splitlines()[-1]) if out.returncode == 0 else {}
    if out.returncode != 0:
        print(out.stderr[:500])
    check("the upload is sent in the background, not as a page load", res.get("prevented") and res.get("hdr") == "fetch")
    check("progress in plain words: percent, MB and the time left",
          res.get("mid", "").startswith("Uploading: 25% (5.0 of 20.0 MB)") and "about 30 seconds left" in res.get("mid", "")
          and res.get("w") == "25%")
    check("...then 'Checking the file', then the page opens again", res.get("checking", "").startswith("Uploaded. Checking")
          and res.get("okWent") == "/dashboard/clinic-program")
    check("...or the reason it wasn't taken, and Upload can be clicked again", res.get("errShown")
          and "not newer" in res.get("err", "") and res.get("btn") is False)
check("never without the page's security code", a.post(CP, data={"program": (io.BytesIO(prog), "ProfoundAgent-1.0.0.exe")},
                                                       content_type="multipart/form-data").status_code in (400, 403))

print("--- 10. Dec 20: what happened to the clinic's computer, and its checks, in plain words")
now = time.time()
folder = os.path.join(ROOT, "od300001")
json.dump([{"kind": "installed", "at": now - 5 * 86400},
           {"kind": "shutdown", "at": now - 3600, "from": now - 15 * 3600, "to": now - 3700},
           {"kind": "power_lost", "at": now - 1800, "from": now - 2400, "to": now - 1900},
           {"kind": "asleep", "at": now - 900, "from": now - 1500, "to": now - 1000},
           {"kind": "no_internet", "at": now - 600, "from": now - 1200, "to": now - 700}],
          open(os.path.join(folder, "agent_events.json"), "w"))
hl = {"opendental": "signin", "database": "ok", "disk_free_gb": 1.5, "disk_free_pct": 3.0, "memory_free_pct": 35.0,
      "restart_pending": True, "clock_off": 30, "bad_since": {"opendental": now - 1200, "disk": now - 60}}
beat("od300001", {"route": "agent", "last_seen": now - 20, "version": "0.5.0", "computer": "FRONT-PC", "health": hl})
html_ = a.get(PAGE).get_data(as_text=True)
check("'What happened', newest first, in plain words, with how long each lasted",
      "No internet" in html_ and "The computer was asleep" in html_ and "Lost power or crashed" in html_
      and "Shut down properly" in html_ and "after 13 h" in html_ and "Back online at" in html_
      and html_.index("No internet") < html_.index("Shut down properly"))
check("'How the sync is doing': writing into Open Dental stopped, the computer's own trouble only when wrong",
      "How the sync is doing" in html_ and "Writing into Open Dental" in html_
      and "sign-in needs attention" in html_ and "1.5 GB free (almost full)" in html_
      and "Windows restart waiting" in html_ and "Memory" not in html_ and "Last change synced" in html_
      and "Online bookings waiting" in html_)
plain(html_, "with checks and what happened")
json.dump(json.load(open(os.path.join(folder, "agent_events.json"))) + [{"kind": "stopping", "at": now - 200}],
          open(os.path.join(folder, "agent_events.json"), "w"))
beat("od300001", {"route": "agent", "last_seen": now - 400, "health": hl})
o = clinics.overview("od300001")
check("switched off at the end of the day: the Overview says it shut down properly (the clinic is probably closed)",
      o["health_label"] == "Computer offline" and "Shut down properly at" in o["health_note"])
check("...the tab says why too", "Shut down properly at" in a.get(PAGE).get_data(as_text=True))
json.dump(hl, open(os.path.join(folder, "agent_health.json"), "w"))
beat("od300001", {"route": "agent", "last_seen": now - 400})        # a server restart: nothing in its memory
check("a server restart while the computer is off: the last checks are still shown",
      "Writing into Open Dental" in a.get(PAGE).get_data(as_text=True))
os.remove(os.path.join(folder, "agent_health.json"))
json.dump([{"kind": "installed", "at": now - 86400}], open(os.path.join(folder, "agent_events.json"), "w"))
check("silent without a goodbye: it may have lost power or its internet, or be asleep",
      "without a proper shutdown" in clinics.overview("od300001")["health_note"])
plain(a.get(PAGE).get_data(as_text=True), "offline")

print("--- 11. daytime alerts only (never for a normal shutdown)")
beat("od300001", {"route": "agent", "last_seen": time.time() - 20, "health": dict(hl, clock_off=900)})
out = server_alerts.check({"od300001": C()}, ROOT)
check("Open Dental not signed in for 20 minutes: an email", "computer:od300001:opendental" in out)
check("...disk almost full only 1 minute ago: not yet (10 minutes)", "computer:od300001:disk" not in out)
check("...the clock 15 minutes off: an email", "computer:od300001:clock" in out)
beat("od300001", {"route": "agent", "last_seen": time.time() - 3600, "health": hl})
check("the computer off: no computer emails at all", not [k for k in server_alerts.check({"od300001": C()}, ROOT)
                                                      if k.startswith("computer:")])

print("--- 12. 'Send details to Profound'")
beat("od300001", {"route": "agent", "last_seen": time.time() - 20, "health": hl})
r = post(a, PAGE, action="details")
check("the page comes back at that section, not at its top", 'action="#agent-details"' in r.get_data(as_text=True)
      and "?received=" in open(os.path.join(HERE, "dashboard", "static", "progress.js")).read())
check("asked: the computer is told at its next report", os.path.exists(os.path.join(folder, "agent_details_wanted"))
      and "within a minute" in html.unescape(r.get_data(as_text=True)))
check("...the button says it's waiting, with a progress line", "Asked, waiting for the computer" in a.get(PAGE).get_data(
    as_text=True) and 'id="dt-track"' in a.get(PAGE).get_data(as_text=True))
check("...its script is a file (the dashboard blocks scripts written inside a page)",
      "<script>" not in a.get(PAGE).get_data(as_text=True) and "progress.js" in a.get(PAGE).get_data(as_text=True)
      and "<script>" not in a.get(CP).get_data(as_text=True)
      and "dt-track" in open(os.path.join(HERE, "dashboard", "static", "progress.js")).read())
stat = a.get(PAGE + "?details=status").get_json()
check("...the page can ask whether they arrived", stat["waiting"] is True and stat["asked_at"] > 0)
json.dump({"at": time.time(), "computer": "FRONT-PC", "settings": {"version": "0.5.0"}, "log": ["10:00 INFO started"]},
          open(os.path.join(folder, "agent_details.json"), "w"))
os.remove(os.path.join(folder, "agent_details_wanted"))
stat = a.get(PAGE + "?details=status").get_json()
check("...arrived: the page sees it", stat["waiting"] is False and stat["received_at"] > 0)
r = post(a, PAGE, action="details_file")
check("received: downloads as a text file (not shown on the page)", r.status_code == 200
      and "Clinic computer details" in r.get_data(as_text=True) and "10:00 INFO started" in r.get_data(as_text=True)
      and "attachment" in r.headers.get("Content-Disposition", ""))
plain(a.get(PAGE).get_data(as_text=True), "with details received")
check("Profound staff can't ask for them", s.post(PAGE, data={"action": "details"}).status_code in (400, 403))

print("--- 13. Dec 20: no choice on the page; once the computer connects, the sync uses it only")
import clinic_registry  # noqa: E402
page = a.get(PAGE).get_data(as_text=True)
check("the page has no choice of how the sync works", 'name="route"' not in page and "can be chosen" not in page)
reg_before = clinic_registry.agent_settings("od300001")["route"]
clinic_registry.set_agent_route("od300001", "agent_then_cloud", "test")
beat("od300001", {"route": "agent_then_cloud", "last_seen": time.time() - 3600})
check("the computer off: nothing changes", clinic_registry.use_connected_computers(["od300001"], ROOT) == []
      and clinic_registry.agent_settings("od300001")["route"] == "agent_then_cloud")
beat("od300001", {"route": "agent_then_cloud", "last_seen": time.time() - 20})
check("connected: switched to the clinic's computer only",
      clinic_registry.use_connected_computers(["od300001"], ROOT) == ["od300001"]
      and clinic_registry.agent_settings("od300001")["route"] == "agent")
check("...once", clinic_registry.use_connected_computers(["od300001"], ROOT) == [])
check("the watchdog does it every minute", "use_connected_computers" in open(os.path.join(HERE, "server_alerts.py")).read())

print("--- 8. the clinic's heartbeat carries the agent (only with a token)")
import webhook_server as ws  # noqa: E402
from pms.opendental import relay  # noqa: E402
import config  # noqa: E402
config.AGENT_TOKEN, config.OPENDENTAL_ROUTE = "", "cloud"
check("no token: nothing about an agent", ws._agent_beat() is None or not ws.PMS.has_pms)
config.AGENT_TOKEN, config.OPENDENTAL_ROUTE = "T", "agent"
relay.seen("0.2.2", "PC-1")
b = ws._agent_beat()
check("with a token: route, last seen, version, computer", (not ws.PMS.has_pms) or (
    b and b["route"] == "agent" and b["version"] == "0.2.2" and b["computer"] == "PC-1"
    and time.time() - b["last_seen"] < 5))

print("--- 14. Dec 22: a clinic with no Open Dental key at all")
NEW = "od300099"
clinic_registry.add(NEW, "Keyless Dental", "opendental", {}, {}, "t")


def words(url):
    t = a.get(url).get_data(as_text=True).split('<p class="crumbs">', 1)[-1]
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"<script.*?</script>|<style.*?</style>", "", t, flags=re.S))))


SETUP = f"/dashboard/clinics/{NEW}/setup"
w = words(SETUP)
check("Setup, step 1: its computer isn't connected yet, with the way to set it up; no customer key, no key link",
      "The clinic's computer isn't connected yet" in w and "Set up the clinic's computer" in w
      and "ustomer key" not in w and "No Open Dental key is needed" in w)
check("...and that's what is still missing before it can start", "Connect the clinic's computer" in w)
check("...no 'Open Dental login' on its page (there's no login); a clinic with a key keeps it",
      "id=\"pmslogin\"" not in a.get(SETUP).get_data(as_text=True) + a.get(f"/dashboard/opendental/{NEW}/agent").get_data(as_text=True)
      and "id=\"pmslogin\"" in a.get("/dashboard/clinics/od300001/setup").get_data(as_text=True))
w = words(f"/dashboard/opendental/{NEW}/agent")
check("its Clinic computer tab is ready for the download at once", "Start the setup" not in w and "ownload" in w)
beat(NEW, {"route": "agent", "last_seen": time.time(), "version": "0.6.5", "computer": "FRONT-1"})
hb = json.load(open(os.path.join(ROOT, NEW, "heartbeat.json")))
json.dump(dict(hb, setup=True), open(os.path.join(ROOT, NEW, "heartbeat.json"), "w"))
w = words(SETUP)
check("once its computer is connected: said, with its name, and no longer missing",
      "The clinic's computer is connected (FRONT-1)" in w and "Connect the clinic's computer" not in w)
row = clinics.overview(NEW)
check("...the clinic itself isn't called running before it starts", "Setting up" in json.dumps(row, default=str) and row.get("health_label") != "Running")
clinic_registry._mark_stopped(NEW, True)
check("...and one stopped from the dashboard says Stopped, not 'Setting up'", clinics.overview(NEW)["health_label"] == "Stopped")
clinic_registry._mark_stopped(NEW, False)

print(f"\n{'AGENT SETUP TESTS PASSED' if not failed else f'{failed} FAILED'}")
sys.exit(1 if failed else 0)
