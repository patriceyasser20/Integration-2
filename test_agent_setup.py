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
check("...the install file has the server, the clinic, its token and both keys",
      f.get("clinic") == "od300001" and f.get("agent_token") == token and f.get("customer_key") == "LAKE-KEY"
      and f.get("developer_key") == "DEV-KEY" and f.get("server", "").startswith("https://"))
check("...the database user left for the program to make", f.get("database", {}).get("user") == ""
      and f.get("database_reads") == "fallback")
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
      and "online bookings wait" in o["health_note"])
import server_alerts  # noqa: E402


class C:
    problem, restarts = "", 0

    def running(self):
        return True


server_alerts._started[0] = time.time() - 3600
out = server_alerts.check({"od300001": C()}, ROOT)
check("the watchdog's alert 'its Profound Agent is offline' (no keys or patients in it)",
      "agent:od300001" in out and token not in str(out["agent:od300001"]) and "LAKE-KEY" not in str(out))
beat("od300001", {"route": "agent", "last_seen": time.time() - 60})
check("...not while it's heard from", "agent:od300001" not in server_alerts.check({"od300001": C()}, ROOT)
      and clinics.overview("od300001")["health_label"] == "Running")
beat("od300001", {"route": "cloud", "last_seen": time.time() - 99 * 60})
check("...nor when the route is Open Dental's cloud (nothing waits for it)",
      "agent:od300001" not in server_alerts.check({"od300001": C()}, ROOT)
      and clinics.overview("od300001")["health_label"] == "Running")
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
check("its install file has its own key", json.loads(unzip(r).get("agent.json", b"{}")).get("customer_key") == "REND-KEY")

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
      "<td>0.4.0</td>" in page and "Updating within the hour" in page)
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

print(f"\n{'AGENT SETUP TESTS PASSED' if not failed else f'{failed} FAILED'}")
sys.exit(1 if failed else 0)
