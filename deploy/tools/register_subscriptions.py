"""
Tell Open Dental where to send appointment events.

Usage:
  python tools/register_subscriptions.py --url https://YOUR-PUBLIC-URL/opendental
  python tools/register_subscriptions.py --url https://... --polling 5
  python tools/register_subscriptions.py --list
  python tools/register_subscriptions.py --delete 14

Creates two subscriptions: Appointment (added/updated) and
AppointmentDeleted (Open Dental reports deletes separately).

--polling is how often (seconds) Open Dental checks ITS OWN database
for changes and, only if something changed, sends us a webhook. It does
not call api.opendental.com. Default 5.

REQUIREMENT: the clinic needs Open Dental or the "Open Dental API
Service" running on a workstation to process subscriptions, and the
subscription's Workstation must match that machine or be left blank
(this script leaves it blank).
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/

import argparse

import requests
import config

headers = {
    "Authorization": f"ODFHIR {config.OPENDENTAL_DEVELOPER_KEY}/{config.OPENDENTAL_CUSTOMER_KEY}",
    "Content-Type": "application/json",
}
BASE = f"{config.OPENDENTAL_BASE_URL}/subscriptions"


def show(resp):
    print(f"  {resp.status_code} {resp.text}")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--url", help="public HTTPS URL of your /opendental endpoint")
    p.add_argument("--polling", type=int, default=5, help="seconds between checks")
    p.add_argument("--list", action="store_true")
    p.add_argument("--delete", type=int, metavar="ID")
    args = p.parse_args()

    if args.list:
        show(requests.get(BASE, headers=headers, timeout=30))
    elif args.delete:
        show(requests.delete(f"{BASE}/{args.delete}", headers=headers, timeout=30))
    elif args.url:
        for table in ("Appointment", "AppointmentDeleted"):
            print(f"Creating subscription for {table}...")
            show(
                requests.post(
                    BASE,
                    headers=headers,
                    json={
                        "EndPointUrl": args.url,
                        "WatchTable": table,
                        "PollingSeconds": args.polling,
                    },
                    timeout=30,
                )
            )
    else:
        p.print_help()


if __name__ == "__main__":
    main()
