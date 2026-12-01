"""Run INSIDE one clinic's environment (the same way the maintenance scripts run): prints that clinic's practice
system and its settings as JSON on stdout. Secrets (tokens, keys, passwords, user names) are never printed, only
whether they are set. The dashboard calls this; it never imports a clinic's config itself.

    python -m dashboard.probe            (with the clinic's environment, see clinics.py)
"""
import json
import re
import sys

SENSITIVE = re.compile(r"TOKEN|KEY|PASSWORD|PASSWD|SECRET|PASS\b|_PASS_|USER|LOGIN|CREDENTIAL|AUTH", re.I)
NOT_SECRET = {"GHL_AUTH"}       # only a mode ("app" / "private"), shown so the page knows how GHL is connected


def system_key(caps):
    """The dashboard's key for a practice system: "opendental", "oryx", "ghl_only" (none) or "unknown"."""
    if not getattr(caps, "has_pms", True):
        return "ghl_only"
    low = (caps.label or "").lower()
    if "oryx" in low:
        return "oryx"
    if "open dental" in low or "opendental" in low:
        return "opendental"
    return "unknown"


def main():
    import config
    try:
        import envconfig
        envconfig.apply()
    except Exception as e:   # a clinic with a broken setting still shows up, with the problem
        print(json.dumps({"error": f"settings: {e}"}))
        return 0
    label, key = "Unknown", "unknown"
    try:
        import pms
        caps = pms.capabilities()
        label, key = caps.label or label, system_key(caps)
    except Exception as e:
        label = f"Unknown ({e.__class__.__name__})"
    settings = {}
    for name in sorted(dir(config)):
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
            continue
        v = getattr(config, name)
        if callable(v) or isinstance(v, type(sys)):
            continue
        if SENSITIVE.search(name) and not name.endswith(("_ID", "_IDS", "_FIELD", "_TAG")) and name not in NOT_SECRET:
            settings[name] = {"secret": True, "set": bool(v)}
            continue
        try:
            json.dumps(v)
        except (TypeError, ValueError):
            v = str(v)
        if isinstance(v, str) and len(v) > 300:
            v = v[:300] + " ..."
        settings[name] = {"secret": False, "value": v}
    print(json.dumps({"system": label, "system_key": key, "settings": settings,
                      "value_mode": str(getattr(config, "VALUE_MODE", "fees") or "fees")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
