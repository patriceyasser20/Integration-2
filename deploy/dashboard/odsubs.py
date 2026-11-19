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
"""
import json
import re
import sys
from urllib.parse import urlsplit

POLLING_SECONDS = 10
# (Open Dental table, path on the clinic's address), as set_od_subscription.py does; the address must end with "/"
WANTED = (("Appointment", "opendental/appointments/"), ("AppointmentDeleted", "opendental/deleted/"))


def wanted(base, cid):
    return [{"WatchTable": t, "EndPointUrl": f"{base.rstrip('/')}/c/{cid}/{p}", "PollingSeconds": POLLING_SECONDS}
            for t, p in WANTED]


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
    done, failed = [], []
    try:
        subs = current()
        if action == "add":
            have = {(s.get("WatchTable"), s.get("EndPointUrl")) for s in subs}
            for w in wanted(base, cid):
                if (w["WatchTable"], w["EndPointUrl"]) in have:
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
                     "every": s.get("PollingSeconds"), "url": ep,
                     "kind": "this clinic" if (s.get("WatchTable"), ep) in mine else
                             "another server" if urlsplit(ep).netloc.lower() != host else
                             "another clinic on this server" if clinic_of(ep) in live else
                             "a removed clinic (old address)" if clinic_of(ep) else "this server, no clinic in the address"})
    ok = all(any((r["table"], r["url"]) == m for r in rows) for m in mine)
    print(json.dumps({"rows": rows, "ok": ok, "done": done, "failed": failed}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
