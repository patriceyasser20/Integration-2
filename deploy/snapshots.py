"""Once a day the sync counts the cards in its GHL pipeline, for the dashboard's Pipeline screen. Only the sync talks
to GHL; the dashboard reads the two files this writes in the clinic's folder:

    pipeline_daily.json   {"stages": [{"id", "name"}...], "days": {"YYYY-MM-DD": {stage_id: {"cards", "value",
                           "open", "won", "lost", "abandoned"}}}, "moves": {"YYYY-MM-DD": {"from>to": n}},
                           "new": {"YYYY-MM-DD": n}}           counts only, no names
    pipeline_last.json    {card_id: stage_id}  yesterday's columns, to see which cards moved since

A move is a card found in another column than the day before (moves back and forth within one day count once).
The first day has no moves (nothing to compare with). Kept for 400 days. Never raises into the sync.
"""
import json
import os
import threading
import time
from datetime import datetime

import requests

import config

DAILY, LAST = "pipeline_daily.json", "pipeline_last.json"
KEEP_DAYS = 400


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def today():
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo(os.environ.get("GHL_TIMEZONE") or getattr(config, "GHL_TIMEZONE", "") or "America/Toronto")
        return datetime.now(tz).strftime("%Y-%m-%d")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d")


def _load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def _get(ghl, path, params):
    for attempt in range(5):
        try:
            r = requests.get(f"{ghl.base_url}{path}", headers=ghl.headers, params=params, timeout=45)
        except requests.RequestException:
            time.sleep(5 * (attempt + 1)); continue
        if r.status_code == 429 or r.status_code >= 500:
            time.sleep(8 * (attempt + 1)); continue
        r.raise_for_status()
        time.sleep(0.2)
        return r.json()
    raise RuntimeError(f"GHL didn't answer {path}")


def stages(ghl):
    data = _get(ghl, "/opportunities/pipelines", {"locationId": config.GHL_LOCATION_ID})
    for p in data.get("pipelines") or []:
        if p.get("id") == config.GHL_PIPELINE_ID:
            ss = sorted(p.get("stages") or [], key=lambda s: s.get("position", 0))
            return [{"id": s["id"], "name": s.get("name") or s["id"]} for s in ss if s.get("id")]
    return []


def all_cards(ghl):
    out, seen, page, extra = [], set(), 1, {}
    while True:
        params = {"location_id": config.GHL_LOCATION_ID, "pipeline_id": config.GHL_PIPELINE_ID, "limit": 100,
                  "status": "all"}
        params.update(extra or {"page": page})
        data = _get(ghl, "/opportunities/search", params)
        rows = [o for o in data.get("opportunities") or [] if o.get("id") not in seen]
        seen.update(o.get("id") for o in rows)
        out += rows
        if len(data.get("opportunities") or []) < 100 or not rows or len(out) > 200000:
            return out
        meta = data.get("meta") or {}
        if meta.get("startAfterId"):
            extra = {"startAfter": meta.get("startAfter"), "startAfterId": meta["startAfterId"]}
        else:
            page += 1


def take(ghl, day=None):
    """Counts today's cards per column and the moves since the last snapshot. Returns the day's counts."""
    day = day or today()
    st = stages(ghl)
    cards = all_cards(ghl)
    counts = {}
    now_map = {}
    for o in cards:
        sid = o.get("pipelineStageId") or "?"
        c = counts.setdefault(sid, {"cards": 0, "value": 0.0, "open": 0, "won": 0, "lost": 0, "abandoned": 0})
        c["cards"] += 1
        c["value"] = round(c["value"] + float(o.get("monetaryValue") or 0), 2)
        status = str(o.get("status") or "open").lower()
        if status in c:
            c[status] += 1
        now_map[o["id"]] = sid
    daily = _load(DAILY, {})
    last = _load(LAST, None)
    moves, new = {}, 0
    if isinstance(last, dict):
        for cid, sid in now_map.items():
            before = last.get(cid)
            if before is None:
                new += 1
            elif before != sid:
                k = f"{before}>{sid}"
                moves[k] = moves.get(k, 0) + 1
    daily["stages"] = st or daily.get("stages") or []
    for key, val in (("days", counts), ("moves", moves), ("new", new)):
        d = daily.setdefault(key, {})
        d[day] = val
        for old in sorted(d)[:-KEEP_DAYS]:
            d.pop(old, None)
    _save(DAILY, daily)
    _save(LAST, now_map)
    log(f"Pipeline snapshot {day}: {len(cards)} card(s) in {len(counts)} column(s), {sum(moves.values())} moved, "
        f"{new} new since the last one.")
    return counts


def start(ghl_factory, first_delay=120, every=3600):
    """Background: one snapshot a day (checked every hour), the first a couple of minutes after start."""
    def loop():
        time.sleep(first_delay)
        while True:
            try:
                if today() not in (_load(DAILY, {}).get("days") or {}):
                    take(ghl_factory())
            except Exception as e:
                log(f"Pipeline snapshot failed ({str(e)[:150]}); trying again in an hour.")
            time.sleep(every)
    t = threading.Thread(target=loop, name="pipeline-snapshot", daemon=True)
    t.start()
    return t
