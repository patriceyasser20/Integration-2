"""The message with the countdown on the clinic's screen (agent/notice.py; the window itself is agent/screen/ProfoundNotice.cs).
ProfoundNotice.exe is a small stand-in script. No network, no Windows.   Run: python test_notice.py"""
import json
import logging
import os
import stat
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "agent"))
import notice  # noqa: E402
import profound_agent as pa  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


print("--- 1. the texts")
check("a day and a time as the front desk says them", notice.when_text("2026-12-24", "16:00") == "Thu Dec 24, 4:00 PM"
      and notice.when_text("2027-01-04", "09:05:00") == "Mon Jan 4, 9:05 AM" and notice.when_text("2027-01-04", "12:30") == "Mon Jan 4, 12:30 PM"
      and notice.when_text("2027-01-04", "00:10") == "Mon Jan 4, 12:10 AM")
code = open(os.path.join(HERE, "agent", "screen", "ProfoundNotice.cs"), encoding="utf-8").read()
check("the window never takes the keyboard from what somebody is typing", "0x08000000 /* NOACTIVATE */" in code
      and "ShowWithoutActivation { get { return true; } }" in code and "MA_NOACTIVATE" in code)
check("every card closes 10 seconds after the job ended, also a failure; not while it's counting", "const int StaysFor = 10;" in code
      and 's == "working" ? DateTime.MaxValue : DateTime.UtcNow.AddSeconds(StaysFor)' in code)
check("it's started with the rights of the person it's shown to", "CreateProcessAsUser(token, exe" in code and "WTSQueryUserToken" in code)
build = open(os.path.join(HERE, "agent", "build.cmd"), encoding="utf-8").read()
check("the build makes it and packs it in", 'call "%~dp0screen\\build.cmd"' in build and "screen\\ProfoundNotice.exe;." in build
      and "problem_help.py;." in build
      and "--hidden-import notice " in build)

if os.name == "nt":      # the stand-in is a Unix script; .\docker-tests runs the rest
    print("The rest is skipped on Windows (.\\docker-tests runs it).")
    print("ALL SCREEN MESSAGE CHECKS PASSED" if not failed else f"{failed} FAILED")
    sys.exit(1 if failed else 0)

tmp = tempfile.mkdtemp()
packed = os.path.join(tmp, "packed.exe")


def program(extra=""):
    with open(packed, "w") as f:
        f.write(f"#!{sys.executable}\nimport os, sys\nhere = os.path.dirname(os.path.abspath(sys.argv[0]))\n{extra}\n"
                "text = open(os.path.join(here, 'now', sys.argv[2] + '.txt'), encoding='utf-8').read()\n"
                "open(os.path.join(here, 'sent'), 'a', encoding='utf-8').write(sys.argv[2] + '\\n' + text + '\\n')\n")


program()
real_copy = notice.shutil.copyfile


def copy(a, b):
    real_copy(a, b)
    os.chmod(b, os.stat(b).st_mode | stat.S_IXUSR)


notice.shutil.copyfile = copy
APPT = {"AptNum": 5, "AptDateTime": "2026-12-24 18:00:00", "Op": 2, "PatNum": 9}
reads = []


def read(path):
    reads.append(path)
    return {"/operatories": [{"OperatoryNum": 1, "OpName": "Operatory 1"}, {"OperatoryNum": 2, "OpName": "Hygiene"}],
            "/appointments/5": APPT}.get(path)


LINK = "https://example.test/dashboard/opendental/od1/problems"


def fresh():
    folder = os.path.join(tempfile.mkdtemp(), "Profound Notice")
    return notice.Notices(folder, bundled=packed, read=read, times_file=os.path.join(tempfile.mkdtemp(), "t.json"),
                          link=LINK, help_file=os.path.join(HERE, "problem_help.py"))


def wait(n):
    n.line.submit(lambda: None).result(30)


def shown(n, note):
    with open(os.path.join(n.folder, "now", note["id"] + ".txt"), encoding="utf-8") as f:
        return dict(x.split("=", 1) for x in f.read().splitlines())


def sent(n):
    try:
        with open(os.path.join(n.folder, "sent"), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


BOOK = {"do": "new_patient", "first": "Zelda", "last": "Quimby", "phone": "2265550123", "email": "z@example.com", "birthdate": "1990-01-15",
        "date": "2026-12-24", "time": "16:00", "chair": 1, "prov": 3}

print("--- 2. a new booking")
n = fresh()
t0 = time.time()
note = n.begin(BOOK)
check("the job doesn't wait for it", time.time() - t0 < 0.2)
wait(n)
s = shown(n, note)
check("what, when, which chair", (s["state"], s["title"], s["line"]) == ("working", "New appointment", "Thu Dec 24, 4:00 PM, Operatory 1"))
check("a countdown from when the job began", abs(float(s["started"]) - t0) < 1 and s["seconds"] == str(notice.USUAL["new_patient"]))
check("shown to who is signed in", note["id"] in sent(n))
n.end(note, {"result": "done", "why": ""})
wait(n)
s = shown(n, note)
check("then it says it's there", (s["state"], s["title"]) == ("done", "Added to Open Dental") and s["line"].startswith("Thu Dec 24"))
everything = sent(n) + json.dumps(s) + note["id"]
check("never the patient's name, phone, email or birthdate", not any(x in everything for x in ("Zelda", "Quimby", "226555", "z@example", "1990")))

print("--- 3. a move and a cancellation")
note = n.begin({"do": "move", "apt": 5, "date": "2026-12-28", "time": "09:30", "chair": 1})
wait(n)
s = shown(n, note)
check("a move shows its new time", (s["title"], s["line"]) == ("Appointment moving", "Mon Dec 28, 9:30 AM, Operatory 1"))
note = n.begin({"do": "move", "apt": 5, "date": "2026-12-28", "time": "09:30"})
wait(n)
check("...in the chair it has when the job names none", shown(n, note)["line"] == "Mon Dec 28, 9:30 AM, Hygiene")
note = n.begin({"do": "break", "apt": 5, "type": "Cancelled"})
wait(n)
s = shown(n, note)
check("a cancellation shows the appointment as it was", (s["title"], s["line"]) == ("Cancellation", "Thu Dec 24, 6:00 PM, Hygiene"))
n.end(note, {"result": "already"})
wait(n)
check("...also when it was cancelled already", shown(n, note)["title"] == "Cancelled in Open Dental")
check("nothing for confirmations, contact details and procedures", all(n.begin({"do": d, "apt": 5, "pat": 9}) is None for d in ("confirm", "details", "procedures")))

print("--- 4. it doesn't work out")
note = n.begin(BOOK)
wait(n)
before = sent(n).count(note["id"])
n.end(note, {"result": "refused", "why": "the time is taken by another appointment"})
wait(n)
s = shown(n, note)
check("it says so, and why in a few plain words", s["state"] == "failed" and s["title"] == "Couldn't be added to Open Dental"
      and s["note"] == "That time isn't free in Open Dental for the whole appointment.")
check("...with a link to the clinic's Problems page", s["link"] == LINK)
check("...shown again if somebody had closed it", sent(n).count(note["id"]) == before + 1)
again = n.begin(BOOK)
wait(n)
check("tried again: the same message starts over, not a second one", again["id"] == note["id"] and shown(n, again)["state"] == "working"
      and shown(n, again)["run"] != s["run"])
n.end(again, {"result": "retry", "why": "x"})
wait(n)
check("Open Dental isn't ready: it's tried again, no alarm", shown(n, again)["state"] == "waiting")
note = n.begin({"do": "break", "apt": 5})
n.end(note, {"result": "unfinished", "why": "stopped"})
wait(n)
s = shown(n, note)
check("stopped halfway: somebody must look", s["title"].startswith("Not finished") and "halfway" in s["note"] and s["link"] == LINK)
check("no link while it goes on or once it's done", shown(n, again)["link"] == "")
leak = n._why("failed", "STOPPED: Edit Appointment isn't for Jane Doe on 12/24/2026 (it says \"Edit Appointment - Jane Doe\")")
check("a name in the program's own answer never gets on the screen", leak and "Jane" not in leak and "Doe" not in leak)
import problem_help  # noqa: E402
same = problem_help.explain({"kind": "failed", "text": "ghl_appt x: Open Dental on the clinic's computer: it can't be done as asked (the new time must be "
                             "on Open Dental's 10-minute steps)", "about": {"job": "ghl_appt"}})["why"]
check("the same words as on the Problems page", n._why("refused", "the new time must be on Open Dental's 10-minute steps") == same and "steps" in same)
long = [w for r in problem_help.REASONS for w in [r[1]] if len(w) > 190]
check(f"every reason is short enough for the card {long or ''}", not long)
n.help, n.help_file = None, "/nowhere"
check("without the explanations it still says something", n._why("failed", "x") == "It didn't go through.")

note = n.begin(BOOK)
wait(n)
n.end(note, {"result": "taken", "why": "4:00 PM in Operatory 1 isn't free for 20 minutes any more"})
wait(n)
s = shown(n, note)
check("the front desk took the time meanwhile: call the patient", s["state"] == "failed" and s["title"] == "Couldn't be added to Open Dental"
      and s["note"] == "That time was just taken in Open Dental. Call the patient to book another time." and s["link"] == LINK)
note = n.begin({"do": "break", "apt": 5, "type": "Cancelled", "because": "taken"})
wait(n)
going = shown(n, note)
n.end(note, {"result": "done"})
wait(n)
s = shown(n, note)
check("both were saved and the online one is taken off: red too, not 'Cancelled'", going["state"] == "working" and going["title"] == "Online booking coming off"
      and s["state"] == "failed" and s["title"] == "Online booking taken off the schedule" and s["note"] == notice.TAKEN)

print("--- 5. the countdown learns how long this computer takes")
n = fresh()
for sec in (20, 22, 90, 21, 20):
    n._remember("move", sec)
check("the usual time, not one odd one", n._usual("move") == 21 and n._usual("break") == notice.USUAL["break"])
for _ in range(20):
    n._remember("move", 10)
check("only the last few count", n._usual("move") == 10)
with open(n.times_file, "w") as f:
    f.write("{broken")
check("a damaged file is no problem", n._usual("move") == notice.USUAL["move"])

print("--- 6. it never gets in the way of a job")
heard = []


class Ear(logging.Handler):
    def emit(self, r):
        heard.append((r.levelno, r.getMessage()))


pa.log.addHandler(Ear())
pa.log.setLevel(logging.INFO)
n = notice.Notices("/proc/nowhere/Profound Notice", bundled=packed, read=read, times_file="/proc/nowhere/t")
note = n.begin(BOOK)
n.end(note, {"result": "done"})
wait(n)
check("a folder that can't be written: a line in the log, not a health problem", heard and all(lv < logging.WARNING for lv, _ in heard))


def dead(path):
    raise OSError("database gone")


n = fresh()
n.read = dead
note = n.begin({"do": "break", "apt": 5})
wait(n)
check("the database can't be read: shown without the time", shown(n, note)["line"] == "")
check("not packed (run from the project folder) or off Windows: nothing", notice.Notices("", packed).begin(BOOK) is None
      and notice.Notices(tmp, "").begin(BOOK) is None)
program("import time; time.sleep(3)")
n = fresh()
t0 = time.time()
note = n.begin(BOOK)
n.end(note, {"result": "done"})
check("a slow screen doesn't slow the job", time.time() - t0 < 0.2)
wait(n)
program()

print("--- 7. in the clinic program itself")
agent = pa.Agent({"server": "http://127.0.0.1:9", "clinic": "od1", "agent_token": "T", "database": {}})
agent.notices = n = fresh()
agent.hidden.enabled = lambda: True
seen = []


def job(f):
    n.line.submit(lambda: None).result(30)
    seen.append(shown(n, {"id": os.listdir(os.path.join(n.folder, "now"))[0][:-4]})["state"])
    return {"result": "done", "apt": 5, "pat": 9, "changed": True, "why": ""}


agent.hidden.job = job
r = agent.run_program_job({"id": 1, "json": dict(BOOK), "timeout": 60}, time.time())
wait(n)
files = os.listdir(os.path.join(n.folder, "now"))
check("on the screen while the job runs, and finished after it", seen == ["working"] and len(files) == 1
      and shown(n, {"id": files[0][:-4]})["state"] == "done")
check("the server's answer is the same as before", json.loads(r["text"]) == {"result": "done", "apt": 5, "pat": 9, "changed": True, "why": ""})
n.begin = lambda f: None
check("...also without a message", json.loads(agent.run_program_job({"id": 2, "json": dict(BOOK), "timeout": 60}, time.time())["text"])["result"] == "done")

check("the link is this clinic's own page", pa.Agent({"server": "https://s.test/", "clinic": "od1", "agent_token": "T", "database": {}}).notices.link
      == "https://s.test/dashboard/opendental/od1/problems")
check("...which the dashboard has", '@bp.route("/<system>/<cid>/problems")' in open(os.path.join(HERE, "dashboard", "app.py"), encoding="utf-8").read())

print("--- 8. tidy")
n = fresh()
note = n.begin(BOOK)
wait(n)
old = os.path.join(n.folder, "now", "a" * 16 + ".txt")
open(old, "w").close()
os.utime(old, (1, 1))
with open(packed, "a") as f:
    f.write("# newer\n")
n.ready = False
note = n.begin(BOOK)
wait(n)
check("old texts are removed", not os.path.exists(old) and os.path.exists(os.path.join(n.folder, "now", note["id"] + ".txt")))
check("a newer one comes with a newer clinic program", notice._same(packed, os.path.join(n.folder, notice.EXE)))
notice.remove(n.folder)
check("the uninstaller removes it, and only a folder of that name", not os.path.exists(n.folder) and (notice.remove(tmp) or os.path.isdir(tmp)))
check("the uninstaller asks for that", "notice.remove()" in open(os.path.join(HERE, "agent", "installer.py"), encoding="utf-8").read())
print("\n" + ("ALL SCREEN MESSAGE CHECKS PASSED" if not failed else f"{failed} FAILED"))
sys.exit(1 if failed else 0)
