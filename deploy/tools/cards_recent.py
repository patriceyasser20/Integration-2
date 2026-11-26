"""READ-ONLY: what happened on the pipeline board in the last N hours. Render Shell.

    python tools/cards_recent.py mississauga               the last 4 hours
    python tools/cards_recent.py mississauga --hours 8     the last 8 hours

For every column (left to right): how many cards are in it NOW, and the cards that were CREATED or MOVED INTO it in
the last N hours, with the card's name, id, value and when. GHL's API says when a card last changed column, not
which column it came from: for that, open the card in GHL -> its "Audit log" link.
The card names hold patient names: keep this output inside the team. Nothing is changed.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import os
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""
HOURS = float(sys.argv[sys.argv.index("--hours") + 1]) if "--hours" in sys.argv else 4.0

if os.environ.get("RECENT_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/recent_data")
    env["RECENT_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

import requests

import config
import envconfig
envconfig.apply()
from ghl_client import GHLClient

g = GHLClient()


def tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(getattr(config, "GHL_TIMEZONE", "") or "America/Toronto")
    except Exception:
        return timezone.utc


TZ = tz()


def call(url, params):
    r = None
    for attempt in range(6):
        try:
            r = requests.get(url, headers=g.headers, params=params, timeout=45)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
            time.sleep(5 * (attempt + 1)); continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(8 * (attempt + 1)); continue
        time.sleep(0.12)
        return r
    return r


def when(v):
    try:
        return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None


def all_cards():
    out, page, extra = [], 1, {}
    while True:
        params = {"location_id": config.GHL_LOCATION_ID, "pipeline_id": config.GHL_PIPELINE_ID, "limit": 100,
                  "status": "all"}
        params.update(extra or {"page": page})
        r = call(f"{g.base_url}/opportunities/search", params)
        if r is None or r.status_code >= 400:
            raise SystemExit(f"Couldn't read the cards (HTTP {getattr(r, 'status_code', '?')}). Stopped.")
        data = r.json()
        rows = data.get("opportunities") or []
        new = [o for o in rows if o.get("id") not in {x.get("id") for x in out[-200:]}]
        out += new
        meta = data.get("meta") or {}
        if len(rows) < 100 or not new:
            return out
        if meta.get("startAfterId"):
            extra = {"startAfter": meta.get("startAfter"), "startAfterId": meta["startAfterId"]}
        else:
            page += 1
        if len(out) % 1000 < 100:
            print(f"  ... {len(out)} cards read")


def main():
    since = datetime.now(timezone.utc) - timedelta(hours=HOURS)
    print(f'Clinic "{CID}"   GHL location {config.GHL_LOCATION_ID}   READ-ONLY   last {HOURS:g} hours '
          f'(since {since.astimezone(TZ):%Y-%m-%d %H:%M} clinic time)')
    r = call(f"{g.base_url}/opportunities/pipelines", {"locationId": config.GHL_LOCATION_ID})
    stages = []
    for p in (r.json().get("pipelines") or []) if r is not None and r.status_code < 400 else []:
        if p.get("id") == config.GHL_PIPELINE_ID:
            stages = [(s["id"], s.get("name", "?")) for s in sorted(p.get("stages") or [], key=lambda s: s.get("position", 0))]
    cards = all_cards()
    print(f"{len(cards)} card(s) in the pipeline.\n")
    count, recent = Counter(), defaultdict(list)
    for o in cards:
        sid = o.get("pipelineStageId")
        count[sid] += 1
        made, moved = when(o.get("createdAt")), when(o.get("lastStageChangeAt"))
        if made and made >= since:
            recent[sid].append((made, "created", o))
        elif moved and moved >= since:
            recent[sid].append((moved, "moved in", o))
    for sid, name in stages + [(s, "(column not in this pipeline's list)") for s in count if s not in dict(stages)]:
        rows = sorted(recent.get(sid, []), key=lambda x: x[0])
        print(f"{name}: {count.get(sid, 0)} card(s) now, {len(rows)} created / moved in during the last {HOURS:g} h")
        for t, how, o in rows:
            print(f"    {t.astimezone(TZ):%m-%d %H:%M}  {how:8}  {o.get('name') or '?'}  "
                  f"(card {o.get('id')}, ${float(o.get('monetaryValue') or 0):,.2f}, {o.get('status') or '?'})")
        print()
    print("Nothing was changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
