"""Offline check: a clinic's worker survives a failed start (no network).  Run: python test_worker_start.py

If the worker can't connect at start (a wrong or missing Open Dental key, Open Dental not answering), it must not
die silently while the clinic's pages keep answering: it says so in the log, tries again, and once the connection
works it does the changes that were waiting.
"""
import queue
import threading
import time

import webhook_server as ws

logged, made, done = [], [], []


class Broken(Exception):
    pass


def make_client():
    made.append(time.time())
    if len(made) < 3:
        raise Broken("Missing Open Dental API keys.")
    return "OD-CLIENT"


ws.pms.make_client = make_client
ws.GHLClient = lambda: "GHL-CLIENT"
ws.log = lambda msg: logged.append(msg)
ws.handlers.ghl_contact_event = lambda key, ghl, od: done.append((key, ghl, od))
ws.WORKER_RETRY_SECONDS = 0.05

print("--- 1. the connection fails twice at start: the worker keeps trying, says why, and then works")
q = queue.Queue()
q.put(("ghl_contact", "C1", 1))          # a change that arrived while it couldn't connect
th = threading.Thread(target=ws.worker, args=(q,), daemon=True)
th.start()
for _ in range(100):
    if done:
        break
    time.sleep(0.02)
assert th.is_alive(), "the worker died"
assert len(made) == 3, f"{len(made)} tries"
assert done == [("C1", "GHL-CLIENT", "OD-CLIENT")], "the waiting change is done once it can connect"
warn = [m for m in logged if "couldn't connect" in m]
assert warn and "Missing Open Dental API keys" in warn[0] and "trying again" in warn[0], logged
assert len(warn) == 1, "said once, not on every try"
assert any("connected again" in m for m in logged), logged

print("--- 2. later changes are done as usual")
q.put(("ghl_contact", "C2", 1))
for _ in range(100):
    if len(done) == 2:
        break
    time.sleep(0.02)
assert done[-1] == ("C2", "GHL-CLIENT", "OD-CLIENT") and len(made) == 3, "no new connection per change"

print("\nWORKER START TESTS PASSED")
