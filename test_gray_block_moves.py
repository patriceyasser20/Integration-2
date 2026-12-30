"""A gray "Busy (Open Dental)" time moved in GHL moves the real appointment in Open Dental (Patrice, Dec 30: "go with B").
    python test_gray_block_moves.py"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_calendar.py"), encoding="utf-8").read()
exec(src[:src.index("class GHL:")])
rest = src[src.index("class GHL:"):]
exec("import re\n" + rest[:re.search(r"\n(?=[a-z_]+ *[,=(]|print|def |assert )", rest).start()] if (re := __import__("re")) else "")
from datetime import datetime, timedelta  # noqa: E402
import clinic_time  # noqa: E402
import problems  # noqa: E402

problems.FILE = os.path.join(tmp, "problems.json")
failed, said = 0, []
cs.log = handlers.log = lambda t: said.append(str(t))


def check(name, ok, more=""):
    global failed
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   {more}"))
    failed += 0 if ok else 1


T = [1_000_000.0]
cs.time = type("Clock", (), {"time": staticmethod(lambda: T[0]), "sleep": staticmethod(lambda s: None)})
D = (clinic_time.today() + timedelta(days=3)).isoformat()
at = lambda hm: f"{D} {hm}:00"


class G(GHL):
    asked = 0

    def get_blocked_slots(self, cal, s, e, user_id=None):
        self.asked += 1
        return [{"id": k, "calendarId": v[0], "startTime": v[1], "endTime": v[2], "title": self.titles[k]} for k, v in self.blocks.items() if v[0] == cal]

    def drag(self, bid, hm, minutes=30, cal=None):
        c, _s, _e = self.blocks[bid]
        start = datetime.strptime(at(hm), "%Y-%m-%d %H:%M:%S")
        self.blocks[bid] = (cal or c, cs._iso(start), cs._iso(start + timedelta(minutes=minutes)))


def fresh(*rows, seen=True):
    """A clinic with these appointments (number, hh:mm, chair), each with its gray time; the last change of ours is long ago."""
    if os.path.exists(cs.BLOCKS_FILE):
        os.remove(cs.BLOCKS_FILE)
    od, g = OD(), G()
    for n, hm, op in rows:
        od.appts[n] = {"AptNum": n, "PatNum": n * 10, "AptDateTime": at(hm), "Op": op, "Pattern": "XXXXXX", "AptStatus": "Scheduled"}
        cs.od_block_event(n, od, g)
    cs._still.clear(); cs._still["began"] = True; cs._many[0] = False; cs._backed.clear()
    T[0] += 1000
    if seen:
        cs.moved_blocks(g)          # one look with everything in place
    g.asked = 0
    od.calls.clear(); g.calls.clear(); said.clear()
    return od, g, {n: cs._state()["od"][str(n)]["block_id"] for n, _h, _o in rows}


def look(g, od, twice=True):
    got = cs.moved_blocks(g)
    if twice:
        got += cs.moved_blocks(g)
    for n in got:
        cs.gray_block_event(n, od, g)
    return got


print("--- the usual case")
od, g, b = fresh((1, "09:00", 1), (2, "11:00", 2))
check("nothing moved: nothing happens", look(g, od) == [] and od.calls == [])
g.drag(b[1], "10:00")
check("one look isn't enough: it may still be dragged", cs.moved_blocks(g) == [])
g.drag(b[1], "10:30")
check("... it moved on meanwhile: not yet either", cs.moved_blocks(g) == [])
check("it stays there: now it counts", look(g, od, twice=False) == ["1"])
check("the real appointment is moved, once, and only that one", od.calls == [("move", 1, at("10:30"))] and od.appts[2]["AptDateTime"] == at("11:00"), od.calls)
cs.od_block_event(1, od, g)
check("Open Dental's echo: the gray time stays where it is", g.calls == [] and cs._local(g.blocks[b[1]][1]) == datetime.strptime(at("10:30"), "%Y-%m-%d %H:%M:%S"), g.calls)
check("... and it doesn't start again", look(g, od) == [] and len(od.calls) == 1)
T[0] += 1000; g.drag(b[1], "09:00"); look(g, od)
check("dragged back to where it was: moved back", od.appts[1]["AptDateTime"] == at("09:00"))

print("--- length and chair")
od, g, b = fresh((1, "09:00", 1))
g.drag(b[1], "09:00", minutes=60); look(g, od)
check("made longer in GHL: Open Dental gets the length", od.calls == [("resize", 1, at("09:00"), "X" * 12)], od.calls)
T[0] += 1000; g.drag(b[1], "09:00", minutes=60, cal="CAL2"); od.calls.clear(); look(g, od)
check("on another chair's calendar: Open Dental's chair follows", ("chair", 1, 2) in od.calls and od.appts[1]["Op"] == 2, od.calls)
g.calls.clear(); cs.od_block_event(1, od, g); check("... and the gray time isn't made again", not [c for c in g.calls if c[0] in ("block", "unblock")], g.calls)

print("--- it's never moved by mistake")
od, g, b = fresh((1, "09:00", 1))
od.appts[1]["AptDateTime"] = at("15:00"); cs.od_block_event(1, od, g)          # moved in Open Dental
g.blocks[b[1]] = ("CAL1",) + tuple(cs._iso(datetime.strptime(at(x), "%Y-%m-%d %H:%M:%S")) for x in ("09:00", "09:30"))    # GHL's list is still the old one
g.calls.clear(); check("GHL's list a moment behind after our own change: not taken for a drag, and nothing is sent", look(g, od) == [] and g.calls == [] and od.appts[1]["AptDateTime"] == at("15:00"))
od, g, b = fresh((1, "09:00", 1))
g.drag(b[1], "10:00"); cs.moved_blocks(g); got = cs.moved_blocks(g)
od.appts[1]["AptDateTime"] = at("16:00")                                        # the front desk moved it at the same moment
[cs.gray_block_event(n, od, g) for n in got]
check("changed in Open Dental meanwhile: Open Dental wins, the gray time goes there", od.calls == [] and od.appts[1]["AptDateTime"] == at("16:00")
      and cs._local(g.blocks[b[1]][1]) == datetime.strptime(at("16:00"), "%Y-%m-%d %H:%M:%S"), (od.calls, g.blocks))
rows = [(n, f"{8 + n:02d}:00", 1) for n in range(1, 8)]
od, g, b = fresh(*rows)
for n in range(1, 8):
    g.drag(b[n], f"{9 + n:02d}:00")
check("seven at once: that's no person, nothing is moved", look(g, od) == [] and od.calls == [] and look(g, od) == [])
check("... and it's said, once", len([x for x in said if "gray times" in x]) == 1, said)
for n in range(3, 8):
    g.drag(b[n], f"{8 + n:02d}:00")
check("two that are left are moved as always", sorted(look(g, od)) == ["1", "2"])
od, g, b = fresh((1, "09:00", 1))
st = cs._state(); st["shift"] = {"od": {"1": "UTC"}}; cs._save(cs.BLOCKS_FILE, st); g.drag(b[1], "10:00")
check("the clinic's time zone was just changed and is still being put right: nothing is moved", look(g, od) == [] and od.calls == [])
od, g, b = fresh((1, "09:00", 1))
od.appts[1]["AptStatus"] = "Broken"; g.drag(b[1], "10:00"); look(g, od)
check("cancelled in Open Dental meanwhile: not brought back, its gray time goes", od.calls == [] and b[1] not in g.blocks)
od, g, b = fresh((1, "09:00", 1))
del g.blocks[b[1]]; check("deleted in GHL: the appointment is left alone", look(g, od) == [] and od.calls == [])
config.GRAY_BLOCK_MOVES = False; od, g, b = fresh((1, "09:00", 1)); g.drag(b[1], "10:00")
check("can be switched off per clinic", look(g, od) == [] and g.asked == 0); del config.GRAY_BLOCK_MOVES

print("--- Open Dental can't take it")
od, g, b = fresh((1, "09:00", 1))
g.drag(b[1], "10:00"); works = od.update_appointment


def off(*a, **k): raise requests.ConnectionError("Open Dental (through the clinic's agent): the agent didn't pick up the request")


od.update_appointment = off; got = cs.moved_blocks(g) + cs.moved_blocks(g)
try:
    cs.gray_block_event(got[0], od, g); err = None
except requests.ConnectionError as e:
    err = e
check("the computer is off: it waits (the server's own waiting)", err is not None and got == ["1"])
od.get_procedures_for_appointment = lambda n: [{"ProcCode": "T9999", "descript": "Other"}]     # its label changes meanwhile
cs.od_block_event(1, od, g)
check("... the gray time stays where staff put it", cs._local(g.blocks[b[1]][1]).hour == 10 and look(g, od) == [])
od.update_appointment = works; cs.gray_block_event("1", od, g)
check("... and it's moved when the computer is back", od.appts[1]["AptDateTime"] == at("10:00"))
od, g, b = fresh((1, "09:00", 1)); g.drag(b[1], "10:00"); got = cs.moved_blocks(g) + cs.moved_blocks(g)
r = requests.Response(); r.status_code = 409


def no(*a, **k): raise requests.HTTPError("Open Dental on the clinic's computer: it can't be done as asked (it's complete)", response=r)


od.update_appointment = no
try:
    cs.gray_block_event("1", od, g); err = None
except requests.HTTPError as e:
    err = e
check("refused: not tried again and again", getattr(err, "final", False) is True)
cs.put_block_back("1", g)
check("... and the gray time jumps back", cs._local(g.blocks[b[1]][1]).hour == 9 and look(g, od) == [])

print("--- waiting, restarts, older drags")
at_ = lambda g, bid: cs._local(g.blocks[bid][1]).strftime("%Y-%m-%d %H:%M:%S")
od, g, b = fresh((1, "09:00", 1)); g.drag(b[1], "10:00"); cs.moved_blocks(g); cs.moved_blocks(g)
g.drag(b[1], "09:00"); cs.moved_blocks(g); cs.gray_block_event("1", od, g)
check("put back in GHL while it waited: nothing is moved", od.calls == [])
od, g, b = fresh((1, "09:00", 1)); g.drag(b[1], "10:00"); cs.moved_blocks(g); cs.moved_blocks(g); cs._still.clear()
check("the server restarted while it waited: taken up again, once", cs.moved_blocks(g) == ["1"] and cs.moved_blocks(g) == [])
od.appts[1]["AptDateTime"] = at("10:00"); g.calls.clear(); cs.gray_block_event("1", od, g)
check("it was in Open Dental already (the answer got lost): not moved twice", od.calls == [] and g.calls == [] and cs._state()["od"]["1"]["start"] == at("10:00"))
od, g, b = fresh((1, "09:00", 1), (2, "11:00", 1), seen=False); g.drag(b[1], "10:00")
check("dragged before this existed: no appointment moves, the gray time goes back", look(g, od) == [] and od.calls == [] and at_(g, b[1]) == at("09:00"), g.blocks)
check("... only that one was touched", [c[1] for c in g.calls] == [b[1]], g.calls)
cs.moved_blocks(g); g.drag(b[1], "10:00"); look(g, od); check("... and dragged again it does move", od.appts[1]["AptDateTime"] == at("10:00"))
od, g, b = fresh((1, "09:00", 1), seen=False); g.drag(b[1], "10:00"); cs.moved_blocks(g)
check("just put back, not seen there yet: the server looks again soon", at_(g, b[1]) == at("09:00") and cs.gray_pause() == 1)
g.drag(b[1], "10:00"); cs.moved_blocks(g); cs.moved_blocks(g); T[0] += 200; cs.moved_blocks(g)
check("dragged again before it was seen there: it goes back again, it's never left in the wrong place", at_(g, b[1]) == at("09:00") and od.calls == [])
cs.moved_blocks(g); check("... seen there: no hurry any more", cs.gray_pause() > 1)
g.drag(b[1], "10:00"); look(g, od); check("... and the next drag moves the appointment", od.appts[1]["AptDateTime"] == at("10:00"))
od, g, b = fresh((1, "09:00", 1)); old = datetime.now() - timedelta(days=2)
g.blocks[b[1]] = ("CAL1", cs._iso(old.replace(microsecond=0)), cs._iso(old.replace(microsecond=0) + timedelta(minutes=30))); look(g, od)
check("dragged to a day that's over: it goes back, nothing is moved", od.calls == [] and at_(g, b[1]) == at("09:00"))


def broken(*a, **k): raise requests.HTTPError("500 GHL")


od, g, b = fresh((1, "09:00", 1)); g.drag(b[1], "10:00"); cs.moved_blocks(g); good = g.get_blocked_slots; g.get_blocked_slots = broken
try:
    cs.moved_blocks(g); err = False
except requests.HTTPError:
    err = True
check("GHL can't be read: nothing is concluded", err and "to" not in cs._state()["od"]["1"])

print("--- whose calendar it is")
config.CALENDAR_MAP = [{"ghl_calendar_id": "CAL1", "op": 1, "ghl_user_id": "U"}, {"ghl_calendar_id": "CAL2", "op": 2, "ghl_user_id": "U"}]
check("one person, two chairs: GHL doesn't say which", cs._gray_place({"assignedUserId": "U", "calendarId": "CAL2"}) is None)
config.CALENDAR_MAP[1]["ghl_user_id"] = "V"
check("one person, one chair: that chair", (cs._gray_place({"assignedUserId": "V"}) or {}).get("op") == 2)
check("a calendar that isn't ours: unknown", cs._gray_place({"calendarId": "OTHER"}) is None)
config.CALENDAR_MAP = [{"ghl_calendar_id": "CAL1", "op": 1}, {"ghl_calendar_id": "CAL2", "op": 2}]
od, g, b = fresh((1, "09:00", 1), seen=False); g.drag(b[1], "11:00"); g.update_block_slot = lambda *a, **k: g.calls.append(a)
[look(g, od) or T.__setitem__(0, T[0] + 1000) for _ in range(8)]
check("GHL keeps showing it elsewhere, whatever we do: never a move, and put back 3 times at most", od.calls == [] and len(g.calls) == 3, g.calls)
od, g, b = fresh((1, "09:00", 1), seen=False); g.drag(b[1], "09:00", cal="CAL2")
check("never seen on its own calendar: the chair isn't changed", look(g, od) == [] and od.calls == [])

od, g, b = fresh((1, "09:00", 1), seen=False); real = g.get_blocked_slots
g.get_blocked_slots = lambda *a, **k: [dict(e, calendarId=None) for e in real("CAL1", 0, 0)] if a[0] == "CAL1" else []
cs.moved_blocks(g); g.get_blocked_slots = real; g.drag(b[1], "09:00", cal="CAL2")
check("GHL never said whose calendar it was on: the chair isn't changed either", look(g, od) == [] and od.calls == [], od.calls)

print("--- asking GHL")
config.CALENDAR_MAP = [{"ghl_calendar_id": "C1", "op": 1, "ghl_user_id": "U"}, {"ghl_calendar_id": "C2", "op": 2, "ghl_user_id": "U"}, {"ghl_calendar_id": "C3", "op": 3}]
od, g, b = fresh(); st = cs._state(); st["od"]["9"] = {"block_id": "x", "calendar_id": "C1", "start": at("09:00"), "end": at("09:30")}; cs._save(cs.BLOCKS_FILE, st)
asked = []
g.get_blocked_slots = lambda cal, s, e, user_id=None: asked.append(user_id or cal) or []
cs.moved_blocks(g); check("the same person's times are asked for once", sorted(asked) == ["C3", "U"], asked)

print("--- the server")
config.CALENDAR_MAP = [{"ghl_calendar_id": "CAL1", "op": 1}, {"ghl_calendar_id": "CAL2", "op": 2}]
od, g, b = fresh((1, "09:00", 1)); cs.moved_blocks(g)
hour = [11]
cs._now_local = lambda: datetime.now().replace(hour=hour[0])
check("nothing going on: a look every 3 s in the daytime", cs.gray_pause() == 3, cs.gray_pause())
g.drag(b[1], "10:00"); cs.moved_blocks(g)
check("a block just moved: the second look comes after 1 s", cs.gray_pause() == 1)
[cs.gray_block_event(n, od, g) for n in cs.moved_blocks(g)]
check("... then it's moved, and calm again", od.appts[1]["AptDateTime"] == at("10:00") and cs.gray_pause() == 3)
od, g, b = fresh(*rows)
for n in range(1, 8):
    g.drag(b[n], f"{9 + n:02d}:00")
cs.moved_blocks(g); check("many out of place: no hurry, it stays that way", cs.gray_pause() == 3)
od, g, b = fresh((1, "09:00", 1), seen=False); g.drag(b[1], "10:00"); cs.moved_blocks(g)
check("just put back by us: soon", cs.gray_pause() == 1)
T[0] += 200; config.CALENDAR_MAP = [{"ghl_calendar_id": f"C{n}", "op": n} for n in range(20)]
check("a clinic with many calendars: slower, so GHL's daily limit is never near", cs.gray_pause() == 20, cs.gray_pause())
config.CALENDAR_MAP = [{"ghl_calendar_id": f"C{n}", "op": n, "ghl_user_id": "U"} for n in range(20)]
check("... but one person's calendars are one question", cs.gray_pause() == 3)
hour[0] = 23
check("at night: slower", cs.gray_pause() == 10)
config.CALENDAR_MAP = [{"ghl_calendar_id": f"C{n}", "op": n} for n in range(20)]
night = cs.gray_pause(); hour[0] = 11; day_ = cs.gray_pause()
check("20 calendars, a whole day: far under GHL's 200,000", 20 * (14 * 3600 / day_ + 10 * 3600 / night) < 70000, (day_, night))
many_at_once = []
cs._still["x"] = 1; check("20 calendars and a second look is due: still under GHL's 100 in 10 s", cs.gray_pause() == 4, cs.gray_pause()); cs._still.pop("x")


def slow(cal, s, e, user_id=None):
    many_at_once.append(1); __import__("threading").Event().wait(0.1); many_at_once.append(-1); return []


g.get_blocked_slots = slow; cs._gray_times(g)
check("several calendars are asked at the same time, 5 at most", max(sum(many_at_once[:i]) for i in range(1, 41)) == 5)
ws = open(os.path.join(HERE, "webhook_server.py"), encoding="utf-8").read()
check("only for a practice system we may write into", "if TWO_WAY:" in ws[:ws.index("start_gray_watch()\n") ][-900:] if "start_gray_watch()\n" in ws else False)
import queue  # noqa: E402
os.environ.setdefault("GHL_WEBHOOK_SECRET", "x")
_cwd = os.getcwd(); os.chdir(tmp)
import webhook_server as W  # noqa: E402
W.log = lambda t: said.append(str(t))
later = []
W.threading = type("T", (), dict(vars(W.threading), Timer=lambda s, f, args=(): type("X", (), {"start": lambda self: later.append(args), "daemon": True})()))


class Stop(Exception):
    pass


class Q(queue.Queue):
    def get(self):
        if self.empty():
            raise Stop
        return super().get()


def work(od, g, attempt=1):
    W._connect = lambda: (od, g)
    q = Q(); q.put(("ghl_block", "1", attempt))
    try:
        W.worker(q)
    except Stop:
        pass


config.CALENDAR_MAP = [{"ghl_calendar_id": "CAL1", "op": 1}, {"ghl_calendar_id": "CAL2", "op": 2}]
od, g, b = fresh((1, "09:00", 1)); g.drag(b[1], "10:00"); cs.moved_blocks(g); cs.moved_blocks(g); fine = od.update_appointment
od.update_appointment = no; work(od, g)
p = problems._load().get("failed:ghl_block:1")
check("refused: on the Problems page at once, the gray time is back, no more tries", bool(p) and at_(g, b[1]) == at("09:00") and later == [], (p, later))
cs.moved_blocks(g); g.drag(b[1], "10:00"); cs.moved_blocks(g); cs.moved_blocks(g)


def away(*a, **k): raise requests.ConnectionError("https://api.opendental.com/api/v1/x: the clinic's computer didn't answer")


od.update_appointment = away; work(od, g)
check("the computer is off: it waits, said on the Problems page, the gray time stays", "waiting:1" in problems._load() and ("ghl_block", "1") in W._waiting_writes
      and at_(g, b[1]) == at("10:00") and len(later) == 1, (later, problems._load().keys()))
od.update_appointment = fine; work(od, g, W.BACK_TRY)
check("the computer is back: moved, and nothing left on the Problems page", od.appts[1]["AptDateTime"] == at("10:00") and not W._waiting_writes
      and not [k for k, v in problems._load().items() if k in ("waiting:1", "failed:ghl_block:1") and not v.get("resolved")], problems._load())
os.chdir(_cwd)
import problem_help  # noqa: E402
h = problem_help.explain({"kind": "failed", "text": "ghl_block 1: Open Dental on the clinic's computer: it can't be done as asked (it's complete)", "about": {"job": "ghl_block", "when": at("09:00")[:16]}}, pms="Open Dental")
check("the Problems page says it in plain words", "gray" in (h["what"] + h.get("title", "")).lower(), h)
check("no patient's name in the log", not any("Existing" in s for s in said))
print("ALL GRAY BLOCK TESTS PASSED" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
