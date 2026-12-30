"""The clinic program's side of the Oryx window (agent/oryx_window.py), with a stand-in for ProfoundOryx.exe that speaks the
same lines.   python test_oryx_agent.py"""
import json
import logging
import os
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from agent import oryx_window as ow  # noqa: E402

failed = 0


def check(name, ok, more=""):
    global failed
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   {more}"))
    failed += 0 if ok else 1


tmp = tempfile.mkdtemp()
FAKE = os.path.join(tmp, "window.py")
with open(FAKE, "w", encoding="utf-8") as f:
    f.write('''import json, os, sys, time
D = os.path.dirname(os.path.abspath(__file__))
def has(n): return os.path.exists(os.path.join(D, n))
def say(t): sys.stdout.buffer.write((t + "\\n").encode("utf-8")); sys.stdout.buffer.flush()
open(os.path.join(D, "started"), "a").write(" ".join(sys.argv[1:]) + "\\n")
say("- state starting")
say("- state " + ("box" if has("nobody") else "in"))
for raw in sys.stdin:
    line = raw.strip()
    if line == "stop":
        open(os.path.join(D, "stopped"), "a").write("x"); say("- state out"); break
    n, _, q = line.partition(" ")
    open(os.path.join(D, "asked"), "a").write(q + "\\n")
    if has("die"): os.remove(os.path.join(D, "die")); sys.exit(3)
    if q == "day 2026-01-01": continue
    if q == "day 2026-01-02": say(n + " 401"); continue
    if q == "day 2026-01-03": say(n + " 502"); continue
    if q.startswith("day 2025-"): say(n + " " + (open(os.path.join(D, "code")).read() if has("code") else "200 []")); continue
    if q == "day 2026-01-04": say(n + " 200 {not json"); continue
    if q == "day 2026-01-05": say(n + " 200 {}"); continue
    if q == "day 2026-01-06": time.sleep(0.4)
    say("99999 200 [1]")
    say(n + " 200 " + json.dumps([{"id": 1, "q": q, "first": "Zo\\u00e9", "n": open(os.path.join(D, "n")).read() if has("n") else ""}], ensure_ascii=False))
''')
p = lambda n: os.path.join(tmp, n)
put = lambda n, t="": open(p(n), "w").write(t)
get = lambda n: open(p(n)).read() if os.path.exists(p(n)) else ""
said = []
h = logging.Handler(); h.emit = lambda r: said.append(r.getMessage()); ow.log.addHandler(h); ow.log.setLevel(logging.INFO)


def until(what, seconds=8):
    end = time.time() + seconds
    while time.time() < end:
        if what():
            return True
        time.sleep(0.02)
    return False


w = ow.OryxWindow("abc.myoryx.ca", command=[sys.executable, FAKE])
stop = threading.Event()
job = lambda path, **k: dict({"id": "5", "method": "GET", "path": path, "params": {}}, **k)
a = w.answer(job("/oryx/chairs"))
check("not started yet: an outage, never an empty list", a == {"id": "5", "error": "the Oryx window isn't running"}, a)
t = threading.Thread(target=w.keep_loop, args=(stop,), kwargs={"again": 0.2}, daemon=True); t.start()
check("it starts the window for this clinic's Oryx", until(lambda: w.state == "in") and get("started") == "serve --office abc.myoryx.ca\n", get("started"))

a = w.answer(job("/oryx/day/2026-12-29")); body = json.loads(a["text"])
check("a day's rows, names intact", a["status"] == 200 and body["rows"][0]["q"] == "day 2026-12-29" and body["rows"][0]["first"] == "Zo\u00e9", a)
again = w.answer(job("/oryx/day/2026-12-29", params={"mark": body["mark"]}))
check("nothing changed: only that is sent", json.loads(again["text"]) == {"same": True}, again)
put("n", "2")
changed = json.loads(w.answer(job("/oryx/day/2026-12-29", params={"mark": body["mark"]}))["text"])
check("something changed: the rows, with a new mark", changed.get("rows") and changed["mark"] != body["mark"], changed)
check("one patient, and the chairs", json.loads(w.answer(job("/oryx/patient/18474"))["text"])["rows"][0]["q"] == "patient 18474"
      and json.loads(w.answer(job("/oryx/chairs"))["text"])["rows"][0]["q"] == "chairs")

before = get("asked")
for path, method in (("/oryx/day/2026-12-29/../x", "GET"), ("/oryx/day/2026-12-29\n1 patient 5", "GET"), ("/oryx/patient/5 6", "GET"),
                     ("/oryx/day/2026-12-29", "POST"), ("/oryx/book", "POST"), ("/appointments", "GET"), ("/oryx/day/2026-12-29\n", "GET")):
    a = w.answer(job(path, method=method))
    check(f"refused: {method} {path!r}", a.get("status") == 501, a)
check("... and none of that reached the window", get("asked") == before)

a = w.answer(job("/oryx/day/2026-01-02"))
check("signed out just now: an outage", a.get("error") == ow.WHY["out"], a)
w.quiet_until, w.troubles = 0.0, 0
check("Oryx's own error, an answer that isn't JSON, one that isn't a list: an outage, never an empty day",
      all("error" in w.answer(job(f"/oryx/day/2026-01-0{n}")) for n in (3, 4, 5)))
print("--- Oryx in trouble (Dec 30, 3:23 AM: 500, then 503 for over a minute, then 410): it's left alone")
fresh = lambda: (setattr(w, "quiet_until", 0.0), setattr(w, "troubles", 0))
asked = lambda: get("asked").count("day 2025-")
ow.PAUSES = (0.4, 0.8)
for code, word in (("500", "500"), ("503", "503"), ("410", "410"), ("429", "429"), ("403", "403")):
    fresh(); put("code", code); n0 = asked()
    a = w.answer(job("/oryx/day/2025-01-01"))
    check(f"Oryx's {code} is told as Oryx's, not as our window starting", word in a.get("error", "") and "starting" not in a["error"] and "signs in again" not in a["error"], a)
    b = [w.answer(job(f"/oryx/day/2025-01-0{i}")) for i in range(2, 9)]
    check("... and nobody's question reaches Oryx for a while", asked() == n0 + 1 and all("error" in x for x in b), asked() - n0)
time.sleep(0.45); n0 = asked(); w.answer(job("/oryx/day/2025-01-01")); time.sleep(0.45); w.answer(job("/oryx/day/2025-01-01"))
check("asked once more after the pause; still wrong: a longer pause", asked() == n0 + 1, asked() - n0)
time.sleep(0.45); os.remove(p("code")); a = w.answer(job("/oryx/day/2025-01-01"))
check("it answers again: back to normal at once", a.get("status") == 200 and w.answer(job("/oryx/day/2025-01-02")).get("status") == 200, a)
put("code", "500"); n0 = asked()
ts = [threading.Thread(target=w.answer, args=(job(f"/oryx/day/2025-02-0{i}"),)) for i in range(1, 5)]
[x.start() for x in ts]; [x.join(5) for x in ts]
check("four at the same moment count as one trouble", w.troubles == 1, w.troubles)
w._heard("- state out"); w._heard("- state in"); check("signed in again: asked at once", w.quiet_until == 0.0)
os.remove(p("code")); fresh()
ow.PAUSES = (30, 60, 120, 300, 600)
a = w.answer(job("/oryx/day/2025-01-01")); check("(normal again)", a.get("status") == 200, a)
ow_wait, t0 = ow.WAIT_SECONDS, time.time()
try:
    w.ask("day 2026-01-01", wait=0.3); ok = False
except ow.NotReady as e:
    ok = "in time" in str(e)
fresh()
check("no answer: given up after its time", ok and time.time() - t0 < 2)
got = {}
ts = [threading.Thread(target=lambda d=d: got.__setitem__(d, json.loads(w.answer(job(f"/oryx/day/{d}"))["text"])["rows"][0]["q"]))
      for d in ("2026-01-06", "2026-02-01", "2026-02-02", "2026-02-03")]
[x.start() for x in ts]; [x.join(5) for x in ts]
check("several at once: everybody gets their own answer", got == {d: f"day {d}" for d in ("2026-01-06", "2026-02-01", "2026-02-02", "2026-02-03")}, got)

put("die"); t0 = time.time()
a = w.answer(job("/oryx/chairs"))
check("the window dies in the middle: answered at once, not after 40 seconds", "error" in a and time.time() - t0 < 5, a)
check("... and it's started again", until(lambda: w.state == "in" and get("started").count("serve") == 2), get("started"))
put("nobody"); put("die"); w.answer(job("/oryx/chairs"))
check("a person has to sign in: known", until(lambda: w.state == "box"), w.state)
a = w.answer(job("/oryx/chairs"))
check("... and said in plain words", a.get("error") == "Oryx needs a sign-in on the clinic's computer", a)
stop.set(); t.join(15)
check("the program stops: the window is asked to end, and does", not t.is_alive() and get("stopped") == "x" and w.state == "off", (w.state, get("stopped")))
check("nothing of a patient in the log", not any("Zo" in s or "first" in s for s in said), said)
print("--- as the Windows service")
box = os.path.join(tmp, "packed"); os.makedirs(box)
for f in ow.FILES:
    open(os.path.join(box, f), "w").write("one " + f)
bundled = lambda f: os.path.join(box, f) if os.path.exists(os.path.join(box, f)) else ""
place = os.path.join(tmp, "Program Files", "Profound Oryx")
sv = ow.OryxWindow("abc.myoryx.ca", folder=place, bundled=bundled, state_file=p("oryx.state"))
check("the service starts the part that finds the signed-in person's screen", sv.command == [os.path.join(place, "ProfoundOryx.exe"), "host", "--office", "abc.myoryx.ca"], sv.command)
sv.prepare()
check("its files are put in their own folder", sorted(os.listdir(place)) == sorted(ow.FILES) and open(os.path.join(place, ow.EXE)).read() == "one ProfoundOryx.exe")
open(os.path.join(box, ow.EXE), "w").write("two"); sv.prepare()
check("a newer program brings its newer window", open(os.path.join(place, ow.EXE)).read() == "two" and sorted(os.listdir(place)) == sorted(ow.FILES))
os.remove(os.path.join(box, "WebView2Loader.dll"))
check("a part is missing from the program: said, nothing is started half", sv.prepare() is False and sv.state == "off", sv.state)
for st in ("nobody", "runtime", "in"):
    sv._heard(f"- state {st}")
    check(f"its state is kept for the setup: {st}", sv.state == st and get("oryx.state").split(" ")[0] == st, get("oryx.state"))
sv._heard("- state something"); check("a state it doesn't know is ignored", sv.state == "in")
sv.state = "nobody"; check("nobody signed in to Windows: in plain words", "signed in to Windows" in sv.answer(job("/oryx/chairs"))["error"])
sv.state = "runtime"; check("no WebView2: in plain words", "WebView2" in sv.answer(job("/oryx/chairs"))["error"])
src_ = open(os.path.join(HERE, "agent", "profound_agent.py"), encoding="utf-8").read()
check("the installed program ends copies of itself that lost their service, before it reads anything", src_.index("end_copies(HERE)") < src_.index("agent = Agent(cfg)\n    if a.command == \"check\""))
ran_ = []
real_run, ow.subprocess.run = ow.subprocess.run, lambda cmd, **k: ran_.append(cmd)
ow.remove(place, users=[]); ow.subprocess.run = real_run
check("taken off: the sign-in on that computer is forgotten first, then the files go", ran_[0] == [os.path.join(place, "ProfoundOryx.exe"), "away"] and not os.path.exists(place), ran_)
ow.remove(tmp, users=[]); check("... never another folder", os.path.exists(tmp))
people = [os.path.join(tmp, "Users", n) for n in ("front", "doctor", "new")]
def saved(u): return os.path.join(u, "AppData", "Local", "Profound", "Oryx")
for u in people[:2]:
    os.makedirs(os.path.join(saved(u), "browser")); open(os.path.join(saved(u), "signin.dat"), "w").write("x"); open(os.path.join(saved(u), "browser", "Cookies"), "w").write("x")
    open(os.path.join(u, "AppData", "Local", "Profound", "other.txt"), "w").write("x")
os.makedirs(people[2])
def refused(cmd, **k):                                  # Windows gives a person who uninstalls no other person's rights
    ran_.append(cmd); raise OSError("refused")
ran_.clear(); ow.subprocess.run = refused
got = ow.remove(place, users=people, sleep=lambda s: None)
check("uninstalled by a person (Patrice, Dec 30: the sign-in stayed): every Windows user's Oryx sign-in is gone", got is True and not any(os.path.exists(saved(u)) for u in people))
check("... the window is ended first, or it would hold the files", any("taskkill" in c[0].lower() and "ProfoundOryx.exe" in c for c in ran_), ran_)
check("... nothing else of those users is touched", all(os.path.exists(os.path.join(u, "AppData", "Local", "Profound", "other.txt")) for u in people[:2]))
u = people[0]; os.makedirs(saved(u)); open(os.path.join(saved(u), "signin.dat"), "w").write("x"); real_rm, tries_ = ow.shutil.rmtree, []
def busy(path, *a, **k):                                # Edge's own part lets go of its files a moment later
    tries_.append(path)
    if len(tries_) > 2: real_rm(path, *a, **k)
ow.shutil.rmtree = busy; got = ow.remove(place, users=[u], sleep=lambda s: None)
check("files still in use for a moment: tried again", got is True and not os.path.exists(saved(u)), tries_)
os.makedirs(saved(u)); open(os.path.join(saved(u), "signin.dat"), "w").write("x"); ow.shutil.rmtree = lambda *a, **k: None
check("it can't be removed: said, never kept quiet", ow.remove(place, users=[u], sleep=lambda s: None) is False); ow.shutil.rmtree = real_rm
os.makedirs(os.path.join(tmp, "precious")); open(os.path.join(tmp, "precious", "keep"), "w").write("x"); real_rm(saved(u)); os.symlink(os.path.join(tmp, "precious"), saved(u))
ow.remove(place, users=[u], sleep=lambda s: None); check("a link put there by somebody isn't followed", os.path.exists(os.path.join(tmp, "precious", "keep")))
real_rm(os.path.join(u, "AppData")); os.makedirs(os.path.join(u, "AppData", "Local")); os.makedirs(os.path.join(tmp, "precious", "Oryx")); os.symlink(os.path.join(tmp, "precious"), os.path.join(u, "AppData", "Local", "Profound"))
ow.remove(place, users=[u], sleep=lambda s: None); check("... nor one a folder higher", os.path.exists(os.path.join(tmp, "precious", "Oryx")))
ow.subprocess.run = real_run

print("--- in the program itself")
from agent import health, profound_agent as pa  # noqa: E402
for n in ("nobody", "started", "stopped", "asked", "n"):
    if os.path.exists(p(n)):
        os.remove(p(n))
pa.HERE = tmp


class Http:
    """The server: hands out one round of jobs, keeps what it's told."""
    def __init__(self, jobs):
        self.jobs, self.results, self.told = jobs, [], []

    def answer(self, data):
        return type("R", (), {"status_code": 200, "headers": {}, "json": lambda s: data, "raise_for_status": lambda s: None})()

    def get(self, url, **k):
        if url.endswith("/agent/jobs"):
            jobs, self.jobs = self.jobs, []
            if not jobs:
                time.sleep(0.05)
            return self.answer({"jobs": jobs})
        return self.answer({})

    def post(self, url, **k):
        self.told.append((url.rsplit("/", 1)[1], k.get("json")))
        self.results += (k.get("json") or {}).get("results") or []
        return self.answer({})


cfg = dict(pa.DEFAULTS, server="http://x", clinic="ox1", agent_token="T", pms="oryx", office="abc.myoryx.ca", _path=p("agent.json"))
h2 = Http([])
a2 = pa.Agent(cfg, http=h2)
check("an Oryx clinic: no Open Dental reader", a2.oryx is not None and a2.reader is None)
a2.oryx.command = [sys.executable, FAKE, "serve", "--office", "abc.myoryx.ca"]
ran = threading.Thread(target=a2.run, daemon=True); ran.start()
check("the window is started with the program", until(lambda: a2.oryx.state == "in"))
h2.jobs = [job("/oryx/day/2026-12-29", id="a"), job("/appointments", id="b"), job("/profound/job", id="c", method="POST", json={"do": "book"})]
check("three questions, three answers", until(lambda: len(h2.results) == 3), h2.results)
r = {x["id"]: x for x in h2.results}
check("the day is answered", r["a"].get("status") == 200 and json.loads(r["a"]["text"])["rows"][0]["q"] == "day 2026-12-29", r["a"])
check("Open Dental's questions and whole jobs are refused: nothing is written into Oryx", r["b"].get("status") == 501 and r["c"].get("status") == 501, r)
check("ready: the server hears it, so it looks at once", until(lambda: ("back", {"why": "Oryx is ready"}) in h2.told, 30), h2.told)
check("Open Dental's change watcher isn't running", not any(t.name in ("watch", "opendental") for t in threading.enumerate()), [t.name for t in threading.enumerate()])
snap = a2.health.snapshot()
check("its health is about Oryx, not Open Dental", snap["oryx"] == "in" and not snap["opendental"] and snap["database"] == "off" and snap["bad_since"]["oryx"] is None
      and snap["bad_since"]["opendental"] is None, snap)
a2.oryx.state = "box"
check("signed out: known since when", a2.health.snapshot()["bad_since"]["oryx"] is not None)
a2.oryx.state = "in"; a2.stop.set(); ran.join(15)
check("the program stops: the window is closed with it", until(lambda: get("stopped") == "x"), get("stopped"))
od = pa.Agent(dict(cfg, pms="opendental"), http=Http([]))
check("an Open Dental clinic: no Oryx window, and its questions are refused there", od.oryx is None and "rows" not in str(od.run_job(job("/oryx/chairs"))))
json.dump({"server": "http://x", "clinic": "ox1", "agent_token": "T", "pms": "oryx"}, open(p("agent.json"), "w"))
try:
    pa.load_config(p("agent.json")); got = ""
except SystemExit as e:
    got = str(e)
check("an Oryx clinic's settings need its Oryx address", "office" in got, got)
src = open(os.path.join(HERE, "agent", "build.cmd"), encoding="utf-8").read()
check("the build knows the Oryx part", "--hidden-import oryx_window" in src)

print("--- the clinic's Oryx address is changed on the dashboard (Patrice, Dec 30): the installed program takes it over by itself")
json.dump({"server": "http://x", "clinic": "ox1", "agent_token": "T", "pms": "oryx", "office": "abc.myoryx.ca", "database": {"user": "keep"}}, open(p("agent.json"), "w"))
for n in ("nobody", "started", "stopped", "asked"):
    if os.path.exists(p(n)):
        os.remove(p(n))
h4 = Http([]); tells = {"office": "abc.myoryx.ca"}
h4.post = lambda url, **k: h4.answer(dict(tells) if url.endswith("/agent/health") else {})
a4 = pa.Agent(pa.load_config(p("agent.json")), http=h4)
a4.oryx.command = [sys.executable, FAKE, "serve", "--office", "abc.myoryx.ca"]
a4.health = health.Health(a4, version="x", folder=tempfile.mkdtemp())
w4 = threading.Thread(target=a4.oryx.keep_loop, args=(a4.stop,), daemon=True); w4.start(); until(lambda: a4.oryx.state == "in")
a4.health.send(); time.sleep(0.5)
check("the same address: nothing happens", get("started").count("serve") == 1)
for bad in ("evil.example", "abc.myoryx.ca.evil.com", "https://new.myoryx.ca", "", None, 5, "new.myoryx.ca --x"):
    tells["office"] = bad; a4.health.send()
time.sleep(0.5); check("anything that isn't an Oryx address is ignored", get("started").count("serve") == 1 and a4.cfg["office"] == "abc.myoryx.ca")
tells["office"] = "new.myoryx.ca"; t0 = time.time(); a4.health.send()
check("the window starts again with the new address, within seconds", until(lambda: get("started").endswith("serve --office new.myoryx.ca\n") and a4.oryx.state == "in", 12), get("started"))
kept = json.load(open(p("agent.json")))
check("... kept on the computer for the next start, the rest untouched", kept == {"server": "http://x", "clinic": "ox1", "agent_token": "T", "pms": "oryx", "office": "new.myoryx.ca", "database": {"user": "keep"}}, kept)
a4.health.send(); time.sleep(0.5); check("... once", get("started").count("serve") == 2, get("started"))
od4 = pa.Agent(dict(cfg, pms="opendental"), http=h4); od4.health = health.Health(od4, version="x", folder=tempfile.mkdtemp())
od4.hidden.state = lambda: "off"; od4.health.send()
check("an Open Dental computer ignores it", json.load(open(p("agent.json")))["office"] == "new.myoryx.ca" and od4.oryx is None)
a4.stop.set(); w4.join(15)

print("--- several computers at a clinic: each says who it is, and how Oryx is there")
h3 = Http([]); heard = []
real_get = h3.get
h3.get = lambda url, **k: (heard.append((url.rsplit("/", 1)[1], dict(k["headers"]))), real_get(url, **k))[1]
a3 = pa.Agent(cfg, http=h3)
mine = a3.agent_headers["X-Agent-Id"]
check("its own number, kept on the computer", len(mine) >= 16 and pa.Agent(cfg, http=Http([])).agent_headers["X-Agent-Id"] == mine and os.path.exists(p("computer.id")))
a3.oryx._set("box")
check("Oryx changes there: the server hears it at once, not at the next call", until(lambda: [x for x in heard if x[0] == "hello" and x[1]["X-Agent-Oryx"] == "box"]), heard)
check("an Open Dental computer says nothing of Oryx", "X-Agent-Oryx" not in pa.Agent(dict(cfg, pms="opendental"), http=Http([])).agent_headers)
print("--- Windows shuts down (Patrice, Dec 30: the page said there was no proper shutdown)")
pa.HERE, here_ = tempfile.mkdtemp(), pa.HERE
h5 = Http([]); order = []; post5 = h5.post
h5.post = lambda url, **k: (order.append("stopping" if "stopping" in json.dumps(k.get("json") or {}) else url.rsplit("/", 1)[1]), post5(url, **k))[1]
get5 = h5.get; h5.get = lambda url, **k: (order.append(url.rsplit("/", 1)[1]), get5(url, **k))[1]
a5 = pa.Agent(cfg, http=h5); a5.oryx.command = list(w.command) if hasattr(w, "command") else a5.oryx.command
def slow_window(stop):                                             # Edge takes its time to close
    stop.wait(); time.sleep(2); a5.oryx._set("off"); order.append("window closed")
a5.oryx.keep_loop = slow_window
r5 = threading.Thread(target=a5.run, daemon=True); r5.start()
state5 = lambda: json.load(open(os.path.join(pa.HERE, health.STATE_FILE))) if os.path.exists(os.path.join(pa.HERE, health.STATE_FILE)) else {}
until(lambda: state5().get("clean") is False); a5.oryx._set("in"); time.sleep(0.5); del order[:]
t0 = time.time(); got = pa.windows_ends(6, a5)
check("Windows' own 'shutting down' is heard, and it waits until the note is written, not longer", got is True and time.time() - t0 < 1.9 and state5().get("clean") is True, (got, time.time() - t0, state5()))
r5.join(10)
check("the server hears it before the window is closed (the next computer takes over at once)", "stopping" in order and order.index("stopping") < order.index("window closed"), order)
check("... and nothing after it: a closing window would sound like a computer that's on again", not [x for x in order[order.index("stopping") + 1:] if x != "window closed"], order)
check("somebody signs out of Windows: the service goes on", pa.windows_ends(5, a5) is False and pa.windows_ends(0, a5) is False)
pa.HERE = here_
print("ALL ORYX AGENT TESTS PASSED" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
