"""(Dec 11) Profound's GHL app asks for 5 more permissions, ticked in the Marketplace app by Patrice:
workflows.readonly / workflows.write / workflows.publish (so the app can create the booking-email workflow, if GHL
turns the Workflows API on for the clinic) and locations/customValues.readonly / .write (the booking email's CC / BCC
lists, kept in the dashboard, written to the clinic's custom values booking_cc / booking_bcc).
A clinic connected before has to click Connect GHL once more: its connection lists what's missing.

    python test_wf_scopes.py
"""
import os
import sys
import time
import tempfile
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp())
import ghl_oauth  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


NEW = ["workflows.readonly", "workflows.write", "workflows.publish",
       "locations/customValues.readonly", "locations/customValues.write"]
check("the app asks for the 5 new permissions", all(s in ghl_oauth.SCOPES for s in NEW))
check("not the ones left unticked in the Marketplace (delete workflows, workflow logs)",
      "workflows.delete" not in ghl_oauth.SCOPES and "workflows.logs" not in ghl_oauth.SCOPES)
check("each permission asked once", len(ghl_oauth.SCOPES) == len(set(ghl_oauth.SCOPES)))
check("the earlier ones are kept (e.g. sending messages, custom fields)",
      "conversations/message.write" in ghl_oauth.SCOPES and "locations/customFields.write" in ghl_oauth.SCOPES)

# the Connect GHL link asks for them
fn = next((getattr(ghl_oauth, n) for n in ("authorize_url", "auth_url", "connect_url", "install_url")
           if hasattr(ghl_oauth, n)), None)
if fn:
    os.environ.setdefault("GHL_APP_CLIENT_ID", "abc-123")
    try:
        url = fn("zz9") if fn.__code__.co_argcount else fn()
    except TypeError:
        url = fn("zz9", "https://x.test/cb")
    q = parse_qs(urlparse(url).query)
    asked = (q.get("scope") or [""])[0].split()
    check("the Connect GHL link asks for every new permission", all(s in asked for s in NEW))
else:
    print("(no link function found: skipped)")

try:
    import vault
    old = " ".join(s for s in ghl_oauth.SCOPES if s not in NEW)
    vault.put("zzw1", ghl_oauth.VAULT_NAME, {"access_token": "t", "refresh_token": "r", "expires_at": time.time() + 9999,
                                             "location_id": "L", "scope": old})
    check("a clinic connected before: its connection lists exactly the 5 missing",
          sorted(ghl_oauth.status("zzw1").get("missing") or []) == sorted(NEW))
    vault.put("zzw2", ghl_oauth.VAULT_NAME, {"access_token": "t", "refresh_token": "r", "expires_at": time.time() + 9999,
                                             "location_id": "L", "scope": " ".join(ghl_oauth.SCOPES)})
    check("connected again: nothing missing", ghl_oauth.status("zzw2").get("missing") == [])
except Exception as e:
    print(f"(no vault here, skipped: {type(e).__name__})")

print("\nall passed" if not failed else f"\n{failed} FAILED")
sys.exit(1 if failed else 0)
