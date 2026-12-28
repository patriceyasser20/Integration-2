"""A time the form just offered can still be booked (Dec 28):  python test_too_soon.py
Minimum notice 4 hours: the form opened at 5:58 offers 10:00, the patient presses Book at 6:03. That is taken for
15 minutes more (BOOK_GRACE_MINUTES), never a time that has passed; after that the patient reads "too soon", not "isn't
available". While the times are on screen, the ones that become too soon go away by themselves."""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
src = open(os.path.join(HERE, "test_scheduler.py"), encoding="utf-8").read()
exec(src.split('print("--- 1. config')[0])   # fake Open Dental / GHL, the scheduler app (c), book(), BODY, DAY
import json  # noqa: E402
import subprocess  # noqa: E402
import datetime as dt  # noqa: E402
import scheduler  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


D = (d + timedelta(days=7)).isoformat()   # an open weekday
TOO_SOON = "too soon to book online"


def at(hm):
    scheduler._now = lambda: dt.datetime.strptime(f"{D} {hm}", "%Y-%m-%d %H:%M")
    scheduler._hits.clear()
    scheduler.invalidate()


def one(time):
    return c.post("/scheduler/book", json=dict(BODY, date=D, time=time))


def many(time):
    return c.post("/scheduler/book_many", json={"appointments": [dict(BODY, date=D, time=time)]})


def offered():
    return c.get("/scheduler/availability?type=" + BODY["type"]).get_json()


print("--- the server")
config.SCHEDULER_MIN_NOTICE_HOURS = 4
at("05:58")
j = offered()
check("5:58: 10:00 is offered", "10:00" in j["days"][D])
check("... and the form is told the earliest time", j.get("earliest") == f"{D} 09:58")
at("06:03")
check("6:03: 10:00 isn't offered to somebody new", "10:00" not in offered()["days"][D])
for name, post, last in (("one patient", one, "10:00"), ("a visit", many, "10:30")):
    at("06:16" if last == "10:00" else "06:46")
    r = post(last)
    check(f"{name}: 16 minutes late is refused as too soon", r.status_code == 409 and TOO_SOON in r.get_json()["error"]
          and r.get_json()["taken"] is True)
    at("06:15" if last == "10:00" else "06:45")
    check(f"{name}: 15 minutes late is still booked", post(last).status_code == 200)
at("06:03")
r = many("03:00")
check("a time that isn't offered at all is never booked", r.status_code == 409)
at("05:00")
r = many("20:00")
check("outside the hours: 'isn't available', not 'too soon'", r.status_code == 409 and "isn't available any more" in r.get_json()["error"])
config.SCHEDULER_MIN_NOTICE_HOURS = 0
at("13:01")
r = many("13:00")
check("no notice: a time that has passed is never booked", r.status_code == 409 and TOO_SOON in r.get_json()["error"])

print("--- the form (the real scheduler_widget.js in Node, with a page and a clock of the test's own)")
JS = r"""
const fs = require("fs"), CODE = fs.readFileSync(process.argv[1], "utf8");
const RealDate = Date, F0 = "2027-03-02", F1 = "2027-03-03";   // a Tuesday and Wednesday
const settle = async () => { for (let i = 0; i < 30; i++) await Promise.resolve(); await new Promise(r => setImmediate(r)); };
async function open(earliest) {
  // the patient's own clock is another time zone than the clinic's: only the minutes that passed count
  let now = new RealDate(2027, 2, 2, 10, 58).getTime(), ticks = [], asked = 0, seen = null, els = {};
  class FDate extends RealDate { constructor(...a) { if (a.length) super(...a); else super(now); } static now() { return now; } }
  const ans = { version: 1, minutes: 30, days: { [F0]: ["10:00", "10:30"], [F1]: ["09:00"] } };
  if (earliest) ans.earliest = earliest;
  const p = { ans, version: 1 };
  const root = { innerHTML: "", querySelector: () => null, querySelectorAll(q) {
    if (seen !== root.innerHTML) { seen = root.innerHTML; els = {}; }
    if (els[q]) return els[q];
    const m = /^\[(data-[a-z]+)\]$/.exec(q), out = [];
    if (m) for (const x of root.innerHTML.matchAll(/<button([^>]*)>/g)) {
      const v = new RegExp(m[1] + '="([^"]*)"').exec(x[1]);
      if (v) out.push({ attrs: x[1], getAttribute: () => v[1] });
    }
    return els[q] = out; } };
  const host = { attachShadow: () => root, hasAttribute: () => false, scrollIntoView() {} };
  const document = { currentScript: { src: "http://t.test/scheduler/widget.js" }, hidden: false, getElementById: () => host,
                     querySelector: () => null, addEventListener() {} };
  const cfg = { clinic: { name: "Trio" }, colors: {}, types: [{ id: "e", name: "Dental Emergency", minutes: 30, icon: "tooth" },
    { id: "c", name: "Cosmetic Consultation", minutes: 20, icon: "tooth" }] };
  const fetch = async (u) => {
    if (u.includes("/availability")) asked++;
    const j = u.includes("/config") ? cfg : u.includes("/version") ? { v: p.version } : ans;
    return { ok: true, json: async () => JSON.parse(JSON.stringify(j)) };
  };
  new Function("document", "window", "fetch", "Date", "setInterval", "setTimeout", CODE)(
    document, {}, fetch, FDate, f => ticks.push(f), f => setImmediate(f));
  await settle();
  p.click = async (attr, v) => { root.querySelectorAll("[" + attr + "]").find(b => b.getAttribute() === v).onclick(); await settle(); };
  p.later = async min => { now += min * 60000; ticks.forEach(f => f()); await settle(); };
  p.times = () => root.querySelectorAll("[data-time]").map(b => b.getAttribute());
  p.on = (attr, v) => root.querySelectorAll("[" + attr + "]").some(b => b.getAttribute() === v && /class="[^"]* on\b/.test(b.attrs));
  p.canGoOn = () => !/disabled/.test(root.querySelectorAll("[data-act]").find(b => b.getAttribute() === "next0").attrs);
  p.asked = () => asked;
  p.html = () => root.innerHTML;
  return p;
}
(async () => {
  const E = F0 + " 09:58", r = {};
  let p = await open(E);
  await p.click("data-type", "e");
  r.first = p.times(); const n = p.asked();
  await p.later(5); r.after5 = p.times(); r.noask = p.asked() === n;
  await p.later(35); r.nextday = p.times(); r.nextdayOn = p.on("data-day", F1);

  p = await open(E);
  await p.click("data-type", "e"); await p.click("data-time", "10:00"); await p.later(5);
  r.kept = p.on("data-time", "10:00") && p.canGoOn();
  p.ans.days[F0] = ["10:30"]; p.ans.version = p.version = 2; p.ans.earliest = F0 + " 10:03";
  await p.later(1);
  r.keptAfterRefresh = p.on("data-time", "10:00") && p.canGoOn() && !/just taken/.test(p.html());

  p = await open(E);
  await p.click("data-type", "e"); await p.click("data-time", "10:30");
  p.ans.days[F0] = ["10:00"]; p.ans.version = p.version = 2;
  await p.later(1);
  r.takenStill = /just taken/.test(p.html()) && !p.canGoOn();

  p = await open(E); await p.later(5); await p.click("data-type", "e"); r.ahead = p.times();
  p = await open(null); await p.click("data-type", "e"); await p.later(5); r.old = p.times();
  console.log(JSON.stringify(r));
})().catch(e => { console.error(e); process.exit(1); });
"""
out = subprocess.run(["node", "-e", JS, os.path.join(HERE, "scheduler_widget.js")], capture_output=True, text=True, encoding="utf-8")
assert out.returncode == 0, out.stderr[-1500:]
r = json.loads(out.stdout)
check("both times are shown first", r["first"] == ["10:00", "10:30"])
check("5 minutes later 10:00 is gone", r["after5"] == ["10:30"])
check("... without asking the server for the times again", r["noask"])
check("the day's last time gone: the next day with times is shown", r["nextday"] == ["09:00"] and r["nextdayOn"])
check("a time already picked stays picked (the server still takes it)", r["kept"])
check("... also when the times are read again, and nobody 'took' it", r["keptAfterRefresh"])
check("a picked time that somebody did take: said so, as before", r["takenStill"])
check("times read ahead when the form opened: too-soon ones aren't shown either", r["ahead"] == ["10:30"])
check("a server that doesn't say the earliest time: the times stay", r["old"] == ["10:00", "10:30"])

if failed:
    print(f"{failed} failed")
    raise SystemExit(1)
print("\nALL TOO SOON TESTS PASSED")
