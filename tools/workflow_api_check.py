"""Can our clinics' GHL keys use GHL's Workflows API (a private beta: only some sub-accounts have it)?
Read-only: it only asks GHL (GET), changes nothing, and never prints a key.

    python tools/workflow_api_check.py            every clinic on this server
    python tools/workflow_api_check.py welland    one clinic
    python tools/workflow_api_check.py --key      a key you type (hidden, never saved): e.g. a test sub-account's
                                                  private integration with "View Workflows" ticked

For each clinic and each key it has (the private token, and the "Connect GHL" app key):
  - the old workflow list (GET /workflows/): does the key have workflow permission at all?
  - the beta's step types (GET /workflows/step-types, Version v3): is the sub-account in the beta? If it is, the
    triggers and actions we'd need (appointment booked, external tracking event, internal notification).
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import os
import sys

API = "https://services.leadconnectorhq.com"
WANTED = ("appointment", "booked", "external", "tracking", "internal", "notification", "notify")


def _why(r):
    try:
        b = r.json() or {}
    except Exception:
        b = {}
    if not isinstance(b, dict):
        b = {}
    msg = b.get("message") or b.get("error") or ""
    if isinstance(msg, list):
        msg = "; ".join(str(x) for x in msg)
    code = b.get("code") or b.get("errorCode") or ""
    return (f"{code} " if code else "") + str(msg)[:160]


def _get(http, url, head, params):
    try:
        return http.get(url, headers=head, params=params, timeout=30)
    except Exception as e:
        return e


def probe(token, location_id, http=None):
    """Lines describing what GHL allows this key in this sub-account. GET requests only."""
    http = http or __import__("requests")
    out = []
    head = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    r = _get(http, f"{API}/workflows/", dict(head, Version="2021-07-28"), {"locationId": location_id})
    if isinstance(r, Exception):
        return [f"couldn't reach GHL ({type(r).__name__})"]
    if r.status_code == 200:
        try:
            n = len((r.json() or {}).get("workflows") or [])
        except Exception:
            n = 0
        out.append(f"workflow list: OK, {n} workflow(s) in this sub-account (the key may read workflows)")
    elif r.status_code in (401, 403):
        out.append(f"workflow list: {r.status_code}, no permission for workflows on this key ({_why(r)})")
    else:
        out.append(f"workflow list: {r.status_code} ({_why(r)})")

    r = _get(http, f"{API}/workflows/step-types", dict(head, Version="v3"), {"locationId": location_id})
    if isinstance(r, Exception):
        out.append(f"step types: couldn't reach GHL ({type(r).__name__})")
        return out
    why = _why(r) if r.status_code != 200 else ""
    if r.status_code == 200:
        out.append("step types: 200 -> this sub-account is IN GHL's Workflows API beta")
        try:
            b = r.json()
        except Exception:
            b = {}
        items = b if isinstance(b, list) else next((v for v in (b or {}).values() if isinstance(v, list)), [])
        hits = []
        for it in items:
            if not isinstance(it, dict):
                continue
            words = " ".join(str(it.get(k) or "") for k in ("key", "type", "name", "label")).lower()
            if any(x in words for x in WANTED):
                hits.append(f"{it.get('kind') or it.get('category') or ''} {it.get('name') or it.get('label') or ''} "
                            f"[{it.get('key') or it.get('type') or ''}]".strip())
        out.append("  useful step types: " + ("; ".join(hits) if hits else "none of appointment / tracking / "
                                                "internal notification found"))
    elif "WORKFLOW_API_NOT_ENABLED" in why or r.status_code == 403 and "not enabled" in why.lower():
        out.append(f"step types: {r.status_code} -> this sub-account is NOT in GHL's Workflows API beta ({why})")
    elif r.status_code == 401:
        out.append(f"step types: 401, no permission for workflows on this key ({why})")
    else:
        out.append(f"step types: {r.status_code} ({why})")
    return out


def _keys(cid, env):
    """[(label, token, location id)] for the clinic: its private token, and the "Connect GHL" key if connected."""
    keys = []
    loc = env.get("CFG_GHL_LOCATION_ID") or env.get("GHL_LOCATION_ID") or ""
    tok = env.get("CFG_GHL_PRIVATE_TOKEN") or env.get("GHL_PRIVATE_TOKEN") or ""
    if tok and loc:
        keys.append(("private token", tok, loc))
    try:
        import ghl_oauth
        import vault
        if ghl_oauth.app_configured() and vault.configured():
            st = ghl_oauth.status(cid) or {}
            if st.get("connected"):
                keys.append(("Connect GHL app key", ghl_oauth.access_token(cid), st.get("location_id") or loc))
    except Exception as e:
        keys.append(("Connect GHL app key", None, f"couldn't get it ({type(e).__name__})"))
    return keys


def typed_key(ask=None, hidden=None):
    """--key: the location id and the key are typed in this terminal; the key isn't shown or saved."""
    import getpass
    ask = ask or input
    hidden = hidden or getpass.getpass
    loc = ask("GHL location id (the part after /location/ in the GHL address): ").strip()
    tok = hidden("Private integration key (hidden while you type): ").strip()
    print("\ntyped key:")
    for line in probe(tok, loc):
        print("    " + line)
    print("\nNothing was changed in GHL.")


def main():
    if "--key" in sys.argv:
        return typed_key()
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = launcher.clinic_ids(os.environ)
    want = [a for a in sys.argv[1:] if not a.startswith("-")]
    for cid in (want or ids):
        print(f"\n{cid}")
        if cid not in ids:
            print("  not a clinic on this server")
            continue
        env = launcher.child_environment(cid, ids, os.environ, 0, "/tmp/workflow_check")
        keys = _keys(cid, env)
        if not keys:
            print("  no GHL key found for this clinic")
        for label, tok, loc in keys:
            print(f"  {label}:")
            if not tok:
                print(f"    {loc}")
                continue
            for line in probe(tok, loc):
                print("    " + line)
    print("\nNothing was changed in GHL.")


if __name__ == "__main__":
    main()
