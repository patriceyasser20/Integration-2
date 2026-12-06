"""The real chairs again (Dec 6, part 47):  python test_part47.py
Mississauga: the chair list (/api/kois/appointment/all/<day>) answered 403 to the sync for hours while the same login
opened the Oryx calendar in a browser, so every chair was guessed from the schedule (an appointment in Operatory 6
showed in GHL as Operatory 4). The browser sends, besides the session cookie, the calendar app's own headers
(x-client-uuid, referer /kois/index.html, accept, a browser user-agent); the sync sent only the cookie. Now the chair
list is asked for the way the calendar page asks for it. Every other Oryx read is unchanged."""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_oryx.py"), encoding="utf-8").read()
exec(src.split('print("--- 1. login')[0])

failed = 0
v2 = {"id": 900, "patientId": 77, "date": {"year": 2026, "month": 11, "day": 2},
      "startTime": {"hour": 12, "minute": 0}, "endTime": {"hour": 12, "minute": 40}, "status": "Confirmed",
      "providers": [13], "procedures": [1, 2], "patient": {"id": 77, "firstName": "Test", "lastName": "Person"}}


def _slot(op, prov, h1, h2): return {"id": op * 10 + prov, "operatoryId": op, "providerId": prov, "dayOfWeek": 1,
                                     "startTime": {"hour": h1, "minute": 0}, "endTime": {"hour": h2, "minute": 0}}


def _v2(i, prov, h): return dict(v2, id=i, providers=[prov], startTime={"hour": h, "minute": 30}, endTime={"hour": h + 1, "minute": 0})


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


class LikeOryx(Fake):
    """Oryx as it answered Mississauga on Dec 6: the chair list only for the calendar app's request."""
    def _send(self, method, path, **kw):
        h = {k.lower(): v for k, v in (kw.get("headers") or {}).items()}
        self.seen = getattr(self, "seen", [])
        self.seen.append((path, h))
        if "/api/kois/" in path and not (h.get("x-client-uuid") and h.get("referer", "").endswith("/kois/index.html")):
            self.calls.append((method, path, h.get("cookie"), kw.get("params")))
            return Resp({"message": "Forbidden"}, 403)
        return super()._send(method, path, **kw)


o = LikeOryx()
o.schedule = [_slot(4, 1, 9, 18)]          # the schedule would guess Operatory 4 ...
o.rows = [_v2(1, 1, 9)]
o.kois = ([{"appointment": {"id": 1, "apptInfo": {"operatoryId": 6}}}],)   # ... Oryx has it in Operatory 6
logged = []
_log = handlers.log
handlers.log = lambda m: logged.append(m)
try:
    ops = {a["AptNum"]: a["Op"] for a in o.get_appointments("2026-11-02", "2026-11-02")}
finally:
    handlers.log = _log
check("the real chair (Operatory 6), not the schedule's guess (4); no 'couldn't read' line",
      ops == {"1": "6"} and not any("real chairs" in m for m in logged))

kois = [h for p, h in o.seen if "/api/kois/" in p]
other = [h for p, h in o.seen if "/api/kois/" not in p and not p.endswith("/login/")]
k = kois[-1] if kois else {}
check("asked like the calendar page: referer, accept, a browser user-agent, the session cookie",
      k.get("referer") == f"{o.base}/kois/index.html" and k.get("accept", "").startswith("application/json")
      and "Mozilla/5.0" in k.get("user-agent", "") and "EXSessionId=" in k.get("cookie", ""))
check("... with its own client id (a uuid, the same one every time, never the one from a browser)",
      re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", k.get("x-client-uuid", ""))
      is not None and len({h.get("x-client-uuid") for h in kois}) == 1
      and k.get("x-client-uuid") != "ef913a81-77bd-441d-add4-e926b4b58fda")
check("every other Oryx read: unchanged (only the cookie)", other and all(
      "x-client-uuid" not in h and "referer" not in h and "EXSessionId=" in h.get("cookie", "") for h in other))
o2 = LikeOryx()
check("a second sync (another clinic): its own client id", o2._client_uuid != o._client_uuid)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 47 TESTS PASSED")
