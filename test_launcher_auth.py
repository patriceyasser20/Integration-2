"""The launcher's own check: a clinic connected through the GHL app (GHL_AUTH = app) doesn't need a private token,
even if the dashboard's clinic list didn't load at start-up (then clinic_registry.install isn't there to say so).
    python test_launcher_auth.py"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import pms  # noqa: F401
except Exception:   # outside the project (no practice-system adapters): a stand-in that asks for the Open Dental key
    sys.modules["pms"] = types.SimpleNamespace(name=lambda k: str(k).lower(),
                                              REQUIRED_SETTINGS={"opendental": ["OPENDENTAL_CUSTOMER_KEY"], "oryx": []})
import launcher  # noqa: E402

own = {"GHL_LOCATION_ID": "L", "GHL_PIPELINE_ID": "P", "GHL_STAGE_ID_NEW_APPOINTMENT": "S", "WEBHOOK_SECRET": "W",
       "OPENDENTAL_CUSTOMER_KEY": "K"}
assert launcher.missing_settings(own) == ["GHL_PRIVATE_TOKEN"], launcher.missing_settings(own)   # private: needed
assert launcher.missing_settings(dict(own, CFG_GHL_AUTH="app")) == []
assert launcher.missing_settings(dict(own, GHL_AUTH=" App ")) == []
assert launcher.missing_settings(dict(own, CFG_GHL_AUTH="app", GHL_LOCATION_ID="")) == ["GHL_LOCATION_ID"]  # the rest still
print("ok  launcher: an app-connected clinic starts without a private token; everything else is still required")
print("\nALL LAUNCHER SIGN-IN TESTS PASSED")
