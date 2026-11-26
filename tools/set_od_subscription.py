"""
Point Open Dental's appointment events at your CURRENT public address.

Run this whenever the tunnel address changes (free tunnels get a new
address every time they restart):

    python tools/set_od_subscription.py https://bruce-reasons-diff-bugs.trycloudflare.com
    python tools/set_od_subscription.py https://... MY-PC-NAME
    python tools/set_od_subscription.py --list

MY-PC-NAME is the computer that runs Open Dental (default: this computer).
Only that computer sends events, so Open Dental must be open on it.

Open Dental checks its own database every few seconds and pushes changed
appointments to the address. That happens inside the clinic and does not
use your API request quota.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/

import socket
import sys

import requests

import config

HEADERS = {
    "Authorization": f"ODFHIR {config.OPENDENTAL_DEVELOPER_KEY}/{config.OPENDENTAL_CUSTOMER_KEY}",
    "Content-Type": "application/json",
}
POLLING_SECONDS = 10
# (what to watch, path on our server). EndPointUrl must end with a slash.
SUBSCRIPTIONS = (
    ("Appointment", "opendental/appointments/"),
    ("AppointmentDeleted", "opendental/deleted/"),
)


def get_subscriptions():
    resp = requests.get(f"{config.OPENDENTAL_BASE_URL}/subscriptions", headers=HEADERS, timeout=30)
    if resp.status_code >= 400:
        sys.exit(f"Couldn't list subscriptions: {resp.status_code} {resp.text}")
    data = resp.json()
    return data if isinstance(data, list) else []


def show(subs):
    if not subs:
        print("No subscriptions.")
    for s in subs:
        print(f"  #{s.get('SubscriptionNum')}  {s.get('WatchTable')}  ->  {s.get('EndPointUrl')}  "
              f"(workstation {s.get('Workstation')}, every {s.get('PollingSeconds')}s)")


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "--list":
        show(get_subscriptions())
        return
    if len(sys.argv) < 2 or not sys.argv[1].startswith("http"):
        sys.exit(__doc__)

    base = sys.argv[1].rstrip("/")
    workstation = sys.argv[2] if len(sys.argv) > 2 else socket.gethostname()
    watched = {table for table, _ in SUBSCRIPTIONS}

    # Remove our old appointment subscriptions (they point at dead addresses).
    for s in get_subscriptions():
        if s.get("WatchTable") in watched and s.get("SubscriptionNum") is not None:
            r = requests.delete(
                f"{config.OPENDENTAL_BASE_URL}/subscriptions/{s['SubscriptionNum']}",
                headers=HEADERS, timeout=30,
            )
            print(f"Removed old subscription #{s['SubscriptionNum']} ({s.get('EndPointUrl')}): {r.status_code}")

    for table, path in SUBSCRIPTIONS:
        payload = {
            "EndPointUrl": f"{base}/{path}",
            "Workstation": workstation,
            "WatchTable": table,
            "PollingSeconds": POLLING_SECONDS,
        }
        r = requests.post(f"{config.OPENDENTAL_BASE_URL}/subscriptions", headers=HEADERS, json=payload, timeout=30)
        print(f"Created {table} subscription -> {payload['EndPointUrl']} : {r.status_code} {r.text[:200]}")

    print("\nCurrent subscriptions:")
    show(get_subscriptions())


if __name__ == "__main__":
    main()
