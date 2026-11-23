"""Read-only check: how the dashboard decides one contact's source, and whether its appointments are counted.

    python source_check.py <clinic> <phone, e.g. +16476711618 | GHL contact id> [--raw] [--call]

--raw also prints GHL's own attribution fields exactly as the API returns them (no name, phone or email).
--call always reads the contact's first incoming call: the number it called and that number's name (to check the
       GHL app's call and phone permissions after "Connect GHL again").

Run in the Render Shell (deploy folder). Prints the contact's GHL source fields, the group the Appointments tab puts
it in (and which rule), and the appointments the sync linked to it. Changes nothing.
"""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def _ghl_get(cid, path, params=None):
    from dashboard.app import _ghl_get as get
    return get(cid, path, params)


def _location(cid):
    from dashboard.app import _ghl_status
    return _ghl_status(cid).get("location_id")


def _granted(cid):
    """(the permissions GHL granted at this clinic's last Connect GHL, when) - from the saved connection, no token."""
    from dashboard.app import _program
    oauth, vault = _program()
    r = vault.get(cid, oauth.VAULT_NAME) or {}
    return str(r.get("scope") or ""), str(r.get("connected_at") or "?")


def _probe(cid, path, params, version):
    """(HTTP status, GHL's answer) for one GET with a given API version: only to show why GHL refuses."""
    import requests
    from dashboard.app import _program
    oauth, _ = _program()
    r = requests.get(oauth.API + path, params=params, timeout=30,
                     headers={"Authorization": f"Bearer {oauth.access_token(cid)}", "Version": version,
                              "Accept": "application/json"})
    return r.status_code, r.text


GHL_GET, LOCATION, GRANTED, PROBE = _ghl_get, _location, _granted, _probe        # the test replaces these
NEEDED = ("conversations.readonly", "conversations/message.readonly", "phonenumbers.read", "numberpools.read")


def _phone(s):
    d = re.sub(r"\D", "", s)
    if len(d) == 10:
        d = "1" + d
    return "+" + d if len(d) >= 11 else None


def _attr(a):
    if not isinstance(a, dict) or not a:
        return "(none)"
    parts = [f"{k}={a[k]}" for k in ("utmSessionSource", "sessionSource", "medium", "utmSource", "utmMedium",
                                       "utmCampaign", "referrer") if a.get(k)]
    return ", ".join(parts) or "(none)"


def main(argv):
    raw_out, call_out = "--raw" in argv, "--call" in argv
    argv = [a for a in argv if a not in ("--raw", "--call")]
    if len(argv) != 2:
        print(__doc__)
        return 2
    cid, who = argv[0].strip().lower(), argv[1].strip()
    from dashboard import sources
    phone = _phone(who) if re.search(r"\d{7}", re.sub(r"\D", "", who)) else None
    if phone:
        found = (GHL_GET(cid, "/contacts/search/duplicate", {"locationId": LOCATION(cid), "number": phone}) or {}).get("contact")
        contact_id = (found or {}).get("id")
    else:
        contact_id = who
    if not contact_id:
        print(f"No GHL contact with the phone {phone} in {cid}'s sub-account.")
        return 1
    c = (GHL_GET(cid, f"/contacts/{contact_id}") or {}).get("contact") or {}
    first = c.get("attributionSource") or (c.get("attributions") or [{}])[0]
    print(f"Contact {contact_id} in {cid}")
    print(f"  Contact source: {c.get('source') or '(empty)'}")
    print(f"  First attribution: {(first or {}).get('sessionSource') or (first or {}).get('utmSessionSource') or '(none)'}"
          f"   [{_attr(first)}]")
    print(f"  Last attribution:  {_attr(c.get('lastAttributionSource'))}")
    group, rule, raw = sources.explain(c)
    called = None
    if rule == "nothing to go on":       # the number it called (needs the app's call / phone permissions)
        loc = LOCATION(cid)
        names = sources.number_names(cid, loc, GHL_GET)
        called = sources.called_number_name(cid, loc, contact_id, names, GHL_GET)
        if called:
            group, rule, raw = sources.explain(c, called)
        elif not names:
            print("  (couldn't read the clinic's numbers: the GHL app needs its call / phone permissions and a"
                  " Connect GHL again)")
    print(f"  Counted as: {group}   (rule: {rule}: \"{raw or '-'}\")")
    if call_out:
        try:
            scope, when = GRANTED(cid)
            missing = [n for n in NEEDED if n not in scope.split()]
            print(f"  GHL connection: connected {when}; " +
                  (f"missing: {', '.join(missing)} (save them in the Marketplace, then Connect GHL again)" if missing
                   else "all 4 call / phone permissions granted"))
        except Exception as e:
            print(f"  GHL connection: couldn't read it ({str(e)[:100]})")
        loc = LOCATION(cid)
        try:
            names = {}
            for path, params in ((f"/phone-system/numbers/location/{loc}", {"skipNumberPool": "false"}),
                                 ("/phone-system/number-pools", {"locationId": loc})):
                GHL_GET(cid, path, params)                     # raises if the permission is missing
            names = sources.number_names(cid, loc, GHL_GET)
            print(f"  The clinic's numbers: {len(names)} read from GHL.")
            m = sources.first_inbound_call(cid, loc, contact_id, GHL_GET)
            if not m:
                print("  First incoming call: none found for this contact.")
            else:
                to = str(m.get("to") or "")
                name = names.get(sources._digits(to)) or "(not one of the clinic's numbers)"
                print(f"  First incoming call: {str(m.get('dateAdded') or '?')[:16]}  to {to}  = {name}"
                      f"   -> {sources.number_category(name) if name[:1] != '(' else '-'}")
        except Exception as e:
            print(f"  Couldn't read the calls: {str(e)[:120]}. The GHL app needs its call and phone permissions "
                  f"(saved in the Marketplace) and a Connect GHL again for this clinic.")
            print("  GHL's own answer to the conversation search, per API version:")
            conv = None
            for version in ("2021-07-28", "2021-04-15"):
                try:
                    code, body = PROBE(cid, "/conversations/search", {"locationId": loc, "contactId": contact_id}, version)
                    msg = body if code >= 400 else "(answered)"
                    print(f"    Version {version}: HTTP {code}  {str(msg)[:200]}")
                    if code < 400 and conv is None:
                        convs = (json.loads(body or "{}") or {}).get("conversations") or []
                        conv = convs[0].get("id") if convs else ""
                except Exception as e2:
                    print(f"    Version {version}: {str(e2)[:120]}")
            if conv:
                print("  GHL's own answer to reading the messages of the contact's first conversation:")
                for label, params in (("calls only", {"type": "TYPE_CALL", "limit": 100}), ("all types", {"limit": 100})):
                    for version in ("2021-07-28", "2021-04-15"):
                        try:
                            code, body = PROBE(cid, f"/conversations/{conv}/messages", params, version)
                            msg = body if code >= 400 else "(answered)"
                            print(f"    Messages, {label}, Version {version}: HTTP {code}  {str(msg)[:200]}")
                        except Exception as e2:
                            print(f"    Messages, {label}, Version {version}: {str(e2)[:120]}")
            elif conv == "":
                print("  The search found no conversation for this contact.")
    stored = (sources.load(cid).get("sources") or {}).get(contact_id)
    if stored is not None and stored != raw:
        print(f"  Note: last night's read had \"{stored}\"; the dashboard shows that until the next read (or the button).")
    if raw_out:
        keep = {k: c.get(k) for k in ("source", "attributionSource", "lastAttributionSource", "attributions",
                                      "dateAdded", "type", "tags") if k in c}
        print("  GHL's fields, as the API returns them:")
        print("    " + json.dumps(keep, indent=2, default=str).replace("\n", "\n    "))
    root = os.environ.get("DATA_ROOT") or os.environ.get("DATA_DIR") or "/var/data"
    try:
        apts = json.load(open(os.path.join(root, cid, "apt_map.json")))
    except (OSError, ValueError):
        apts = {}
    mine = sorted(((k, v) for k, v in apts.items() if isinstance(v, dict) and v.get("contact_id") == contact_id),
                  key=lambda kv: str(kv[1].get("datetime") or ""))
    print(f"  {len(mine)} appointment(s) linked to this contact by the sync"
          + ("" if mine else ": it isn't counted on the Appointments tab (no booking reached GHL)."))
    for k, v in mine:
        state = "came in" if v.get("arrived") else ("no-show" if v.get("noshow") else "booked")
        print(f"    appointment {k}: {str(v.get('datetime') or '?')[:16]}  {state}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
