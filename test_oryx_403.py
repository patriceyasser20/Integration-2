"""Oryx answering 403 Forbidden (Dec 5, part 42):  python test_oryx_403.py
Found Dec 5 (Mississauga): from 11:17 UTC every look got 403 Forbidden, every 5 seconds, for hours: the sign-in
was only renewed on 401 / 440, and only 429 / 5xx slowed the loop down. Now a 403 signs in again once (an expired
session); still 403 after a fresh sign-in (password changed, access removed): the loop slows down step by step
instead of hitting Oryx every few seconds."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_oryx.py"), encoding="utf-8").read()
exec(src.split('print("--- 1. login')[0])
from pms.oryx import sync as oryx_sync  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


class Forbid(Fake):
    def __init__(self, forbid):
        super().__init__()
        self.forbid = forbid          # how many answers are 403 (after the sign-in)

    def _send(self, method, path, **kw):
        if not path.endswith("/login/") and self.forbid > 0:
            self.calls.append((method, path, kw.get("headers", {}).get("Cookie"), kw.get("params")))
            self.forbid -= 1
            return Resp({"message": "Forbidden"}, 403)
        return super()._send(method, path, **kw)


o = Forbid(0)
o.get_appointments("2026-12-04", "2026-12-20")
o.forbid = 1
o.get_appointments("2026-12-04", "2026-12-20")
logins = [c for c in o.calls if c[1].endswith("/login/")]
check("a 403 (the session no longer accepted): signs in again once, then works", len(logins) == 2
      and o.calls[-1][2] == "EXSessionId=TOK2")
o = Forbid(10)
try:
    o.get_appointments("2026-12-04", "2026-12-20")
    raised = None
except requests.HTTPError as e:
    raised = e
check("still 403 after a fresh sign-in: the error is raised (one retry, not a loop)", raised is not None
      and raised.response.status_code == 403 and len([c for c in o.calls if c[1].endswith("/login/")]) == 2)
check("... and the loop slows down for it (not every 5 seconds)", oryx_sync._backoff_seconds(raised, 1) == 30
      and oryx_sync._backoff_seconds(raised, 3) == 120)

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL ORYX 403 TESTS PASSED")
