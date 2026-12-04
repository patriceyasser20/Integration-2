"""Part 33 on the dashboard (Dec 4):  python test_part33_dash.py
Profound's GHL app asks for one more permission, sending messages (conversations/message.write: the confirmation for
a patient booked with someone else's email). A clinic connected before that has to connect GHL again once: the
connection says which permissions it's missing, and the Booking alerts card says so, with the way to fix it."""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_part19.py"), encoding="utf-8").read()
exec(src.split('print("--- Profound sees everything")')[0])   # bk100001: form "emergency" on CAL-EM, clinic access open
import ghl_oauth  # noqa: E402
import vault  # noqa: E402

print("--- the permission")
check("Profound's app asks for sending messages too", "conversations/message.write" in ghl_oauth.SCOPES)
old_scope = " ".join(s for s in ghl_oauth.SCOPES if s != "conversations/message.write")
vault.put("zz1", ghl_oauth.VAULT_NAME, {"access_token": "t", "refresh_token": "r", "expires_at": time.time() + 9999,
                                        "location_id": "L", "scope": old_scope})
check("a clinic connected before: its connection says it's missing", ghl_oauth.status("zz1").get("missing")
      == ["conversations/message.write"])
vault.put("zz2", ghl_oauth.VAULT_NAME, {"access_token": "t", "refresh_token": "r", "expires_at": time.time() + 9999,
                                        "location_id": "L", "scope": " ".join(ghl_oauth.SCOPES)})
check("connected again (every permission): nothing missing", ghl_oauth.status("zz2").get("missing") == [])
vault.put("zz3", ghl_oauth.VAULT_NAME, {"access_token": "t", "refresh_token": "r", "expires_at": time.time() + 9999,
                                        "location_id": "L"})
check("a connection that never said its permissions: nothing claimed missing", ghl_oauth.status("zz3").get("missing") == [])

print("--- the Booking alerts card")
real_status = appmod._ghl_status
appmod._ghl_status = lambda cid: dict(real_status(cid), missing=["conversations/message.write"])
pg = a.get(base).get_data(as_text=True)
card = pg[pg.index('id="alerts"'):].split("</section>")[0]
check("missing it: the card says to connect GHL again, linking the clinic's Setup page",
      "connect GHL again" in card and 'href="/dashboard/clinics/bk100001/setup"' in card)
appmod._ghl_status = lambda cid: dict(real_status(cid), missing=[])
pg = a.get(base).get_data(as_text=True)
card = pg[pg.index('id="alerts"'):].split("</section>")[0]
check("has it: nothing said", "connect GHL again" not in card)
appmod._ghl_status = real_status

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL PART 33 (DASHBOARD) TESTS PASSED")
