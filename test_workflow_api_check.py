"""(Dec 10) tools/workflow_api_check.py: can our clinics' GHL keys use GHL's Workflows API (private beta)?
Read-only (GET only), never prints a key. No network here: a fake GHL answers.

    python test_workflow_api_check.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "tools"))
sys.path.insert(0, HERE)
import workflow_api_check as w   # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


class R:
    def __init__(self, code, body):
        self.status_code, self._b = code, body

    def json(self):
        return self._b


class Fake:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def get(self, url, headers=None, params=None, timeout=None):
        self.calls.append((url, dict(headers or {}), dict(params or {})))
        for part, r in self.answers.items():
            if part in url:
                return r
        return R(404, {})

    def post(self, *a, **k):
        raise AssertionError("never POSTs")

    put = delete = patch = post


TOKEN = "pit-SECRET-1234567890abcdef"
LOC = "LocAbc123"

# 1. not in the beta, and the key has no workflow permission at all
f = Fake({"/workflows/step-types": R(403, {"message": "Workflow API is not enabled", "code": "WORKFLOW_API_NOT_ENABLED_FOR_LOCATION"}),
          "/workflows/": R(401, {"message": "The token is not authorized for this scope."})})
lines = w.probe(TOKEN, LOC, f)
out = "\n".join(lines)
check("not in the beta: says so, with GHL's code", "NOT in GHL's Workflows API beta" in out and "WORKFLOW_API_NOT_ENABLED_FOR_LOCATION" in out)
check("no workflow permission on the key: says so", "no permission" in out.lower())
check("never prints the key", TOKEN not in out and "SECRET" not in out)
check("only GETs, with the location id, the v3 header on step-types",
      all(c[2].get("locationId") == LOC for c in f.calls) and
      any("/workflows/step-types" in c[0] and c[1].get("Version") == "v3" for c in f.calls))

# 2. in the beta: lists the trigger / action names that matter
types = {"stepTypes": [{"key": "appointment_booked", "kind": "trigger", "name": "Customer Booked Appointment"},
                       {"key": "external_tracking_event", "kind": "trigger", "name": "External Tracking Event"},
                       {"key": "internal_notification", "kind": "action", "name": "Internal Notification"},
                       {"key": "add_contact_tag", "kind": "action", "name": "Add Tag"}]}
f = Fake({"/workflows/step-types": R(200, types), "/workflows/": R(200, {"workflows": [{"id": "a"}, {"id": "b"}]})})
out = "\n".join(w.probe(TOKEN, LOC, f))
check("in the beta: says so", "IN GHL's Workflows API beta" in out)
check("in the beta: names the appointment trigger, the tracking trigger, the internal notification",
      "Customer Booked Appointment" in out and "External Tracking Event" in out and "Internal Notification" in out)
check("in the beta: leaves out unrelated step types", "Add Tag" not in out)
check("counts the existing workflows", "2 workflow" in out)

# 3. GHL unreachable
class Down(Fake):
    def get(self, *a, **k):
        raise OSError("connection refused")
out = "\n".join(w.probe(TOKEN, LOC, Down({})))
check("GHL unreachable: says it, doesn't crash", "couldn't reach GHL" in out)

# 4. --key: the key is typed hidden, never printed
import io, contextlib   # noqa: E402
seen = {}
real = w.probe
w.probe = lambda tok, loc, http=None: (seen.update(tok=tok, loc=loc), ["step types: 403 -> NOT in beta"])[1]
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    w.typed_key(ask=lambda q: " LocTyped ", hidden=lambda q: " " + TOKEN + " ")
w.probe = real
check("--key: probes the typed location and key (trimmed)", seen == {"tok": TOKEN, "loc": "LocTyped"})
check("--key: never prints the key", TOKEN not in buf.getvalue() and "NOT in beta" in buf.getvalue())

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
