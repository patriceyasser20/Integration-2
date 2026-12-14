"""The server side of the Profound Agent (pms/opendental/relay.py + the /agent addresses in webhook_server.py):
Open Dental requests go through the agent on the clinic's computer instead of Open Dental's cloud.
No network: a thread plays the agent.   Run: python test_agent_relay.py
"""
import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import requests  # noqa: E402
import config  # noqa: E402

config.OPENDENTAL_DEVELOPER_KEY, config.OPENDENTAL_CUSTOMER_KEY = "DEV", "CUST"
config.OPENDENTAL_BASE_URL = "https://api.opendental.com/api/v1"
config.AGENT_TOKEN = "tok-123"
import webhook_server as ws  # noqa: E402
from pms.opendental import relay  # noqa: E402
from pms.opendental.client import OpenDentalClient  # noqa: E402

relay.LONG_POLL_SECONDS = 1          # quick tests: "not taken" is decided within a few seconds
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


class R:
    def __init__(self, code, body):
        self.status_code, self._b, self.text, self.headers = code, body, str(body), {}

    def json(self):
        return self._b

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code), response=self)


cloud = []
real_get, real_post, real_put = requests.get, requests.post, requests.put


def cloud_get(url, **kw):
    cloud.append(("GET", url))
    return R(200, [{"AptNum": 7, "from": "cloud"}])


def cloud_post(url, **kw):
    cloud.append(("POST", url))
    return R(201, {"AptNum": 99, "from": "cloud"})


requests.get, requests.post = cloud_get, cloud_post


def fake_agent(answer, rounds=1, delay=0.0):
    """Plays the agent: takes jobs and answers them with answer(job)."""
    seen = []

    def run():
        for _ in range(rounds):
            jobs = relay.take_jobs(wait=3)
            for job in jobs:
                seen.append(job)
                time.sleep(delay)
                relay.give_results([dict(answer(job), id=job["id"])])
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return seen, t


od = OpenDentalClient()

print("--- 1. cloud (the default): exactly as before")
relay._reset_for_tests()
config.OPENDENTAL_ROUTE = "cloud"
cloud.clear()
rows = od.get_appointments(date_start="2026-12-14", date_end="2026-12-14")
check("goes to api.opendental.com through requests.get (tests and callers that patch it still work)",
      cloud and cloud[0][1].startswith("https://api.opendental.com/api/v1/appointments") and rows[0]["from"] == "cloud")

print("--- 2. agent: the request runs at the clinic, the answer comes back as if Open Dental answered")
relay._reset_for_tests()
config.OPENDENTAL_ROUTE = "agent"
cloud.clear()
seen, t = fake_agent(lambda j: {"status": 200, "text": '[{"AptNum": 5, "from": "agent"}]',
                                "headers": {"Content-Type": "application/json"}})
rows = od.get_appointments(date_start="2026-12-14", date_end="2026-12-15")
check("answer from the agent", rows == [{"AptNum": 5, "from": "agent"}])
check("the job carries the path and the parameters, not the cloud address",
      seen and seen[0]["method"] == "GET" and seen[0]["path"] == "/appointments"
      and seen[0]["params"]["dateStart"] == "2026-12-14" and "opendental.com" not in str(seen[0]))
check("the job never carries the keys (the agent has its own)", "DEV" not in str(seen) and "CUST" not in str(seen))
check("Open Dental's cloud not used", cloud == [])

print("--- 3. agent: a booking (POST with a body)")
relay._reset_for_tests()
seen, t = fake_agent(lambda j: {"status": 201, "text": '{"AptNum": 321}', "headers": {}})
resp = relay.Transport(config.OPENDENTAL_BASE_URL).post(config.OPENDENTAL_BASE_URL + "/appointments",
                                                        headers=od.headers, json={"PatNum": 4, "Op": 2}, timeout=30)
check("status and body come back", resp.status_code == 201 and resp.json() == {"AptNum": 321} and resp.ok)
check("the body reached the agent", seen and seen[0]["json"] == {"PatNum": 4, "Op": 2} and seen[0]["method"] == "POST")

print("--- 4. agent: Open Dental's error answers keep their meaning")
relay._reset_for_tests()
fake_agent(lambda j: {"status": 404, "text": '{"message": "not found"}', "headers": {}})
try:
    r = relay.Transport(config.OPENDENTAL_BASE_URL).get(config.OPENDENTAL_BASE_URL + "/appointments/8", timeout=30)
    r.raise_for_status()
    check("a 404 raises HTTPError with status 404", False)
except requests.HTTPError as e:
    check("a 404 raises HTTPError with status 404", e.response.status_code == 404)

print("--- 5. agent offline (route agent): fails like an Open Dental outage, never goes to the cloud")
relay._reset_for_tests()
cloud.clear()
t0 = time.time()
try:
    od.get_appointments(date_start="2026-12-14")
    check("raised", False)
except requests.ConnectionError as e:
    check("raised a ConnectionError within a few seconds", time.time() - t0 < 10)
    check("the server's outage check treats it as Open Dental not answering (retried later)", ws.od_unavailable(e))
check("cloud not used", cloud == [])
check("nothing left waiting", relay.status()["waiting_jobs"] == 0)

print("--- 6. agent_then_cloud: agent offline -> the cloud")
relay._reset_for_tests()
config.OPENDENTAL_ROUTE = "agent_then_cloud"
cloud.clear()
rows = od.get_appointments(date_start="2026-12-14")
check("went to the cloud at once (agent never seen)", rows[0]["from"] == "cloud" and len(cloud) == 1)

print("--- 7. agent_then_cloud: the agent TOOK a booking but never answered -> NOT repeated on the cloud")
relay._reset_for_tests()
relay.seen()                     # the agent is online
cloud.clear()
taken = []


def takes_but_hangs():
    taken.extend(relay.take_jobs(wait=3))   # takes the job and never answers (the computer froze)
threading.Thread(target=takes_but_hangs, daemon=True).start()
relay.EXTRA_WAIT_SECONDS = 1
try:
    relay.Transport(config.OPENDENTAL_BASE_URL).post(config.OPENDENTAL_BASE_URL + "/appointments",
                                                     json={"PatNum": 1}, timeout=1)
    check("raised", False)
except requests.ConnectionError:
    check("raised (no answer)", True)
check("the booking was NOT sent to the cloud too (no double booking)", taken and cloud == [])
relay.EXTRA_WAIT_SECONDS = 15

print("--- 8. agent: the agent can't reach Open Dental's API Service")
relay._reset_for_tests()
config.OPENDENTAL_ROUTE = "agent"
fake_agent(lambda j: {"error": "Open Dental's API Service on the clinic's computer didn't answer"})
try:
    od.get_appointments(date_start="2026-12-14")
    check("raised", False)
except requests.ConnectionError as e:
    check("raised a ConnectionError treated as an outage", ws.od_unavailable(e) and "API Service" in str(e))

print("--- 9. the /agent addresses")
relay._reset_for_tests()
c = ws.app.test_client()
check("no token -> 401", c.get("/agent/jobs?wait=0").status_code == 401)
check("wrong token -> 401", c.get("/agent/jobs?wait=0", headers={"X-Agent-Token": "nope"}).status_code == 401)
H = {"X-Agent-Token": "tok-123", "X-Agent-Version": "0.1.0", "X-Agent-Computer": "FRONTDESK-SRV"}
r = c.get("/agent/hello", headers=H)
check("hello with the token -> 200, says the route", r.status_code == 200 and r.get_json()["route"] == "agent")
st = relay.status()
check("the agent is now online, with its version and computer",
      st["online"] and st["version"] == "0.1.0" and st["computer"] == "FRONTDESK-SRV")
config.AGENT_TOKEN = ""
check("no token set for the clinic -> everything refused", c.get("/agent/hello", headers=H).status_code == 401)
config.AGENT_TOKEN = "tok-123"

result = {}


def server_side_call():
    try:
        result["rows"] = od.get_appointments(date_start="2026-12-20")
    except Exception as e:
        result["err"] = e
th = threading.Thread(target=server_side_call, daemon=True)
th.start()
time.sleep(0.2)
r = c.get("/agent/jobs?wait=3", headers=H)
jobs = r.get_json()["jobs"]
check("GET /agent/jobs hands the waiting request to the agent", len(jobs) == 1 and jobs[0]["path"] == "/appointments")
r = c.post("/agent/results", headers=H, json={"results": [{"id": jobs[0]["id"], "status": 200,
                                                           "text": '[{"AptNum": 42}]', "headers": {}}]})
th.join(5)
check("POST /agent/results answers the waiting caller", r.get_json()["matched"] == 1 and
      result.get("rows") == [{"AptNum": 42}])
check("an answer for an unknown job is ignored",
      c.post("/agent/results", headers=H, json={"results": [{"id": "999", "status": 200}]}).get_json()["matched"] == 0)
r = c.get("/agent/jobs?wait=0", headers=H)
check("nothing waiting -> empty list at once", r.status_code == 200 and r.get_json()["jobs"] == [])
health = c.get("/health").get_json()
check("/health shows the agent when the clinic uses it", health.get("agent", {}).get("route") == "agent")
check("/health never shows the token", "tok-123" not in str(health))
config.OPENDENTAL_ROUTE = "cloud"
check("/health unchanged on the cloud route", "agent" not in c.get("/health").get_json())

print("--- 10. the agent's events reach the existing Open Dental address")
got = []
ws.enqueue_od = lambda kind, n: (got.append((kind, n)), "now")[1]
r = c.post("/opendental", headers={"Authorization": "ODFHIR DEV/CUST", "Event-Type": "AppointmentUpdated"},
           json=[{"AptNum": 11}, {"AptNum": 12}])
check("changed appointments are queued like Open Dental's own events", r.status_code == 200 and
      got == [("od_apt", 11), ("od_apt", 12)])
got.clear()
r = c.post("/opendental/deleted", headers={"Authorization": "ODFHIR DEV/CUST", "Event-Type": "AppointmentDeleted"},
           json=[{"AptNum": 13}])
check("deleted appointments are queued as deletions", got == [("od_deleted", 13)])

print("--- 11. a dashboard helper (own process, PORT 0) goes through the clinic's sync and its agent, not the cloud")
relay._reset_for_tests()
config.OPENDENTAL_ROUTE = "agent"
saved_env = {k: os.environ.get(k) for k in ("PORT", "CLINIC_ID", "FRONT_DOOR_PORT")}
os.environ.update(PORT="0", CLINIC_ID="od230196", FRONT_DOOR_PORT="10000")
check("recognised as a helper process", relay.helper_process())
posted = []


def to_clinic(url, json=None, headers=None, timeout=None, **kw):
    posted.append((url, headers))
    resp = c.post("/agent/relay", json=json, headers=headers)
    return R(resp.status_code, resp.get_json())
requests.post = to_clinic
cloud.clear()
seen, t = fake_agent(lambda j: {"status": 200, "text": '[{"OperatoryNum": 1, "OpName": "Op 1"}]', "headers": {}})
ops = od.get_operatories()
check("the helper's request reached the clinic's sync at /c/<id>/agent/relay with the clinic's token",
      posted and posted[0][0] == "http://127.0.0.1:10000/c/od230196/agent/relay"
      and posted[0][1]["X-Agent-Token"] == "tok-123")
check("...and the agent answered it", ops == [{"OperatoryNum": 1, "OpName": "Op 1"}] and seen
      and seen[0]["path"] == "/operatories")
check("never the cloud", cloud == [])
relay._reset_for_tests()
try:
    od.get_operatories()            # no agent this time
    check("agent offline -> the helper gets an outage error", False)
except requests.ConnectionError as e:
    check("agent offline -> the helper gets an outage error", ws.od_unavailable(e))
check("/agent/relay refuses a wrong token", c.post("/agent/relay", json={"method": "GET", "path": "/operatories"},
                                                    headers={"X-Agent-Token": "x"}).status_code == 401)
config.OPENDENTAL_ROUTE = "cloud"
cloud.clear()
requests.post = cloud_post
od.get_operatories()
check("on the cloud route a helper still goes straight to the cloud (as before)", len(cloud) == 1)
for k, v in saved_env.items():
    if v is None:
        os.environ.pop(k, None)
    else:
        os.environ[k] = v
check("a normal process is not a helper", not relay.helper_process())

requests.get, requests.post, requests.put = real_get, real_post, real_put
print(f"\n{'AGENT RELAY TESTS PASSED' if not failed else f'{failed} FAILED'}")
sys.exit(1 if failed else 0)
