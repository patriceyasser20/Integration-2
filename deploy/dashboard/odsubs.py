"""Run INSIDE one Open Dental clinic's environment: its Open Dental "API event subscriptions" (Open Dental pushes
changed / deleted appointments to the sync). Prints one JSON object. Never prints keys.

    python -m dashboard.odsubs list  <base> <cid> [live]
    python -m dashboard.odsubs add   <base> <cid> [live]   adds this clinic's two subscriptions when missing
    python -m dashboard.odsubs clean <base> <cid> <live>   removes subscriptions to THIS server for a clinic that
                                                           no longer exists here (/c/<removed id>/...). A clinic that
                                                           still runs here (it may share this Open Dental database),
                                                           an address without /c/<id>/, and other servers: untouched
    python -m dashboard.odsubs drop  <base> <cid> [live]   removes THIS clinic's own subscriptions (it's being removed)

<live>: the ids of the clinics this server runs, comma separated.

<base> is the server's public address, e.g. https://profound-connector.onrender.com

Workstation: the ONE computer that sends the changes. Left blank, every computer with Open Dental open sends its own
copy of each change (Welland: ~97% of the messages were copies, Nov 24), and from Open Dental 26.2.1 a blank one is
refused. It is the clinic's setting OPENDENTAL_WORKSTATION, else the clinic's eConnector computer as Open Dental's log
of OUR API calls names it (securitylogs, CompName), else left as it is (never blanked).
"""
import json
import re
import sys
from urllib.parse import urlsplit

POLLING_SECONDS = 10
# (Open Dental table, path on the clinic's address), as tools/set_od_subscription.py does; the address must end with "/"
WANTED = (("Appointment", "opendental/appointments/"), ("AppointmentDeleted", "opendental/deleted/"))


def wanted(base, cid, workstation=""):
    return [dict({"WatchTable": t, "EndPointUrl": f"{base.rstrip('/')}/c/{cid}/{p}", "PollingSeconds": POLLING_SECONDS},
                 **({"Workstation": workstation} if workstation else {}))
            for t, p in WANTED]


def workstation(requests, base_url, headers, config):
    """(computer name, "setting" | "found" | "") -- see the top of this file."""
    name = str(getattr(config, "OPENDENTAL_WORKSTATION", "") or "").strip()
    if name:
        return name, "setting"
    try:
        r = requests.get(f"{base_url}/securitylogs", headers=headers, timeout=120)
        logs = r.json() if r.status_code < 400 else []
    except Exception:
        logs = []
    seen = {}
    for x in logs if isinstance(logs, list) else []:
        comp = str((x or {}).get("CompName") or "").strip()
        if comp and str((x or {}).get("LogSource") or "").upper() == "API":
            seen[comp] = seen.get(comp, 0) + 1
    return (max(seen, key=seen.get), "found") if seen else ("", "")


def clinic_of(url):
    """The clinic id in an address of this server (/c/<id>/...), or "" for an address without one."""
    m = re.match(r"^/c/([^/]+)/", urlsplit(url).path or "")
    return m.group(1).lower() if m else ""


def main():
    action, base, cid = sys.argv[1], sys.argv[2], sys.argv[3]
    live = {c.strip().lower() for c in (sys.argv[4] if len(sys.argv) > 4 else "").split(",") if c.strip()} | {cid.lower()}
    import requests
    import envconfig
    envconfig.apply()
    import config
    H = {"Authorization": f"ODFHIR {config.OPENDENTAL_DEVELOPER_KEY}/{config.OPENDENTAL_CUSTOMER_KEY}",
         "Content-Type": "application/json"}
    url = f"{config.OPENDENTAL_BASE_URL}/subscriptions"

    def current():
        r = requests.get(url, headers=H, timeout=60)
        if r.status_code == 404:
            return []
        r.raise_for_status()
        d = r.json()
        return d if isinstance(d, list) else []
    host = urlsplit(base).netloc.lower()
    mine = {(w["WatchTable"], w["EndPointUrl"]) for w in wanted(base, cid)}
    done, failed, ws, ws_from = [], [], "", ""
    try:
        subs = current()
        if action == "add":
            ws, ws_from = workstation(requests, config.OPENDENTAL_BASE_URL, H, config)
            have = {(s.get("WatchTable"), s.get("EndPointUrl")): s for s in subs}
            for w in wanted(base, cid, ws):
                s = have.get((w["WatchTable"], w["EndPointUrl"]))
                if s is not None:
                    if ws and str(s.get("Workstation") or "") != ws and s.get("SubscriptionNum") is not None:
                        r = requests.put(f"{url}/{s['SubscriptionNum']}", headers=H, json={"Workstation": ws}, timeout=60)
                        (done if r.status_code < 400 else failed).append(
                            f"{w['WatchTable']}: sent by {ws}" + ("" if r.status_code < 400 else
                                                                  f" (HTTP {r.status_code}: {r.text[:120]})"))
                    continue
                r = requests.post(url, headers=H, json=w, timeout=60)
                (done if r.status_code < 400 else failed).append(
                    f"{w['WatchTable']}" + ("" if r.status_code < 400 else f" (HTTP {r.status_code}: {r.text[:120]})"))
            subs = current()
        elif action in ("clean", "drop"):
            given = {c.strip().lower() for c in (sys.argv[4] if len(sys.argv) > 4 else "").split(",") if c.strip()}
            if action == "clean" and cid.lower() not in given:
                raise RuntimeError("not cleaned: the list of clinics on this server wasn't complete")
            for s in subs:
                ep = str(s.get("EndPointUrl") or "")
                ours = urlsplit(ep).netloc.lower() == host
                gone = ours and clinic_of(ep) and clinic_of(ep) not in live          # a removed clinic's address
                own = (s.get("WatchTable"), ep) in mine
                if (gone if action == "clean" else own) and s.get("SubscriptionNum") is not None:
                    r = requests.delete(f"{url}/{s['SubscriptionNum']}", headers=H, timeout=60)
                    (done if r.status_code < 400 else failed).append(f"#{s['SubscriptionNum']} {ep}")
            subs = current()
    except Exception as e:
        print(json.dumps({"error": str(e)[:200]}))
        return 0
    rows = []
    for s in subs:
        ep = str(s.get("EndPointUrl") or "")
        rows.append({"num": s.get("SubscriptionNum"), "table": s.get("WatchTable") or s.get("UiEventType") or "?",
                     "every": s.get("PollingSeconds"), "url": ep, "workstation": str(s.get("Workstation") or ""),
                     "kind": "this clinic" if (s.get("WatchTable"), ep) in mine else
                             "another server" if urlsplit(ep).netloc.lower() != host else
                             "another clinic on this server" if clinic_of(ep) in live else
                             "a removed clinic (old address)" if clinic_of(ep) else "this server, no clinic in the address"})
    ok = all(any((r["table"], r["url"]) == m for r in rows) for m in mine)
    print(json.dumps({"rows": rows, "ok": ok, "done": done, "failed": failed, "workstation": ws,
                      "workstation_from": ws_from}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
