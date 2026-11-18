"""Run INSIDE one Open Dental clinic's environment: its Open Dental "API event subscriptions" (Open Dental pushes
changed / deleted appointments to the sync). Prints one JSON object. Never prints keys.

    python -m dashboard.odsubs list  <base> <cid>
    python -m dashboard.odsubs add   <base> <cid>     adds this clinic's two subscriptions when missing
    python -m dashboard.odsubs clean <base> <cid>     removes subscriptions to THIS server that aren't this clinic's
                                                      (e.g. Demo's old /c/demo/... address); other servers untouched

<base> is the server's public address, e.g. https://profound-connector.onrender.com
"""
import json
import sys
from urllib.parse import urlsplit

POLLING_SECONDS = 10
# (Open Dental table, path on the clinic's address), as set_od_subscription.py does; the address must end with "/"
WANTED = (("Appointment", "opendental/appointments/"), ("AppointmentDeleted", "opendental/deleted/"))


def wanted(base, cid):
    return [{"WatchTable": t, "EndPointUrl": f"{base.rstrip('/')}/c/{cid}/{p}", "PollingSeconds": POLLING_SECONDS}
            for t, p in WANTED]


def main():
    action, base, cid = sys.argv[1], sys.argv[2], sys.argv[3]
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
        elif action == "clean":
            for s in subs:
                ep = str(s.get("EndPointUrl") or "")
                if urlsplit(ep).netloc.lower() == host and (s.get("WatchTable"), ep) not in mine \
                        and s.get("SubscriptionNum") is not None:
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
                             ("old address on this server" if urlsplit(ep).netloc.lower() == host else "another server")})
    ok = all(any((r["table"], r["url"]) == m for r in rows) for m in mine)
    print(json.dumps({"rows": rows, "ok": ok, "done": done, "failed": failed}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
