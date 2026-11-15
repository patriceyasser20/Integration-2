"""The sync counts the cards in its GHL pipeline WHEN THE PIPELINE CHANGES, for the dashboard's Pipeline screen:
  * the sync itself creates, moves, updates or deletes a card (every GHLClient card call is watched), or
  * GHL tells the sync a card changed (the /ghl webhook with an opportunity, or POST /pipeline-changed from a GHL
    workflow "Opportunity created / Pipeline stage changed / Opportunity status changed").
Changes close together are counted once: the count runs DEBOUNCE seconds after the first change, at most once every
MIN_GAP seconds. One more count runs each night, for changes made in GHL that nobody told the sync about, and one
a couple of minutes after the sync starts. Today's counts are replaced by each count.
Only the sync talks to GHL; the dashboard reads the files this writes in the clinic's folder:

    pipeline_daily.json   {"stages": [{"id", "name"}...], "days": {"YYYY-MM-DD": {stage_id: {"cards", "value",
                           "open", "won", "lost", "abandoned"}}}, "moves": {"YYYY-MM-DD": {"from>to": n}},
                           "new": {"YYYY-MM-DD": n}}           counts only, no names
    pipeline_last.json    {"day", "map": {card_id: stage_id}, "base": {card_id: stage_id}}  the latest columns, and
                           the columns at the end of the day before (what today's moves are counted against)

A move is a card found in another column than at the end of the day before (back and forth within a day counts once).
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
DEBOUNCE = 90          # wait this long after a change, so a burst of changes is counted once
MIN_GAP = 300          # never count more often than this
NIGHT_HOUR = 3         # the nightly safety count (clinic time)
STATUSES = ("open", "won", "lost", "abandoned")
_changed = threading.Event()
_last_change = [0.0]


def changed(reason=""):
    """Something in the pipeline changed: a count will follow (debounced)."""
    _last_change[0] = time.time()
    _changed.set()


def watch(ghl_class):
    """Every card call the sync makes (create / move / update / delete) marks the pipeline as changed."""
    for name in ("create_opportunity", "update_opportunity", "update_opportunity_status", "delete_opportunity"):
        fn = getattr(ghl_class, name, None)
        if fn is None or getattr(fn, "_watched", False):
            continue

        def wrap(f):
            def inner(*a, **kw):
                out = f(*a, **kw)
                changed(f.__name__)
                return out
            inner._watched = True
            inner.__name__ = f.__name__
            return inner
        setattr(ghl_class, name, wrap(fn))


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def now_local():
    """The clinic's clock (the server runs in UTC)."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(os.environ.get("GHL_TIMEZONE") or getattr(config, "GHL_TIMEZONE", "")
                                     or "America/Toronto"))
    except Exception:
        return datetime.now()


def today():
    return now_local().strftime("%Y-%m-%d")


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
    """Every card of the pipeline, any status. Also returns GHL's own total, to check nothing was missed."""
    out, seen, page, extra, total = [], set(), 1, {}, None
    while True:
        params = {"location_id": config.GHL_LOCATION_ID, "pipeline_id": config.GHL_PIPELINE_ID, "limit": 100,
                  "status": "all"}
        params.update(extra or {"page": page})
        data = _get(ghl, "/opportunities/search", params)
        rows = [o for o in data.get("opportunities") or [] if o.get("id") not in seen]
        seen.update(o.get("id") for o in rows)
        out += rows
        meta = data.get("meta") or {}
        if total is None and isinstance(meta.get("total"), int):
            total = meta["total"]
        if len(data.get("opportunities") or []) < 100 or not rows or len(out) > 200000:
            return out, total
        if meta.get("startAfterId"):
            extra = {"startAfter": meta.get("startAfter"), "startAfterId": meta["startAfterId"]}
        else:
            page += 1


def take(ghl, day=None):
    """Counts today's cards per column and the moves since the last snapshot. Returns the day's counts."""
    day = day or today()
    st = stages(ghl)
    cards, ghl_total = all_cards(ghl)
    counts = {}
    now_map = {}
    for o in cards:
        sid = o.get("pipelineStageId") or "?"
        c = counts.setdefault(sid, dict({"cards": 0, "value": 0.0}, **{s: 0 for s in STATUSES},
                                        **{f"value_{s}": 0.0 for s in STATUSES}))
        val = float(o.get("monetaryValue") or 0)
        c["cards"] += 1
        c["value"] = round(c["value"] + val, 2)
        status = str(o.get("status") or "open").lower()
        if status in STATUSES:
            c[status] += 1
            c[f"value_{status}"] = round(c[f"value_{status}"] + val, 2)
        now_map[o["id"]] = sid
    daily = _load(DAILY, {})
    last = _load(LAST, None)
    if isinstance(last, dict) and "map" not in last:          # the first version kept only the map
        last = {"day": "", "map": last, "base": last}
    if not isinstance(last, dict):
        base = None                                            # the very first count: nothing to compare with
    elif last.get("day") == day:
        base = last.get("base")                                # later today: still compared with the day before
    else:
        base = last.get("map")                                 # a new day: yesterday's last count is the base
    moves, new = {}, 0
    if isinstance(base, dict):
        for cid, sid in now_map.items():
            before = base.get(cid)
            if before is None:
                new += 1
            elif before != sid:
                k = f"{before}>{sid}"
                moves[k] = moves.get(k, 0) + 1
    daily["stages"] = st or daily.get("stages") or []
    taken = {"at": now_local().strftime("%H:%M"), "cards": len(cards), "ghl_total": ghl_total}
    for key, val in (("days", counts), ("moves", moves), ("new", new), ("taken", taken)):
        d = daily.setdefault(key, {})
        d[day] = val
        for old in sorted(d)[:-KEEP_DAYS]:
            d.pop(old, None)
    _save(DAILY, daily)
    _save(LAST, {"day": day, "map": now_map, "base": base if isinstance(base, dict) else now_map})
    gap = f" (GHL says {ghl_total}: {ghl_total - len(cards)} not read!)" if ghl_total not in (None, len(cards)) else ""
    log(f"Pipeline count {day}: {len(cards)} card(s){gap} in {len(counts)} column(s), {sum(moves.values())} moved "
        f"and {new} new since the end of the day before.")
    return counts


def start(ghl_factory, first_delay=120):
    """Background: a count a couple of minutes after start, then after each change (debounced), and each night."""
    def loop():
        time.sleep(first_delay)
        last_count, last_night = 0.0, ""
        while True:
            try:
                take(ghl_factory())
                last_count = time.time()
                _changed.clear()
            except Exception as e:
                log(f"Pipeline count failed ({str(e)[:150]}); trying again after the next change.")
                last_count = time.time()
            while True:
                if _changed.wait(timeout=600):
                    # a change: let a burst settle, and keep MIN_GAP between counts
                    time.sleep(max(DEBOUNCE - (time.time() - _last_change[0]), 0))
                    time.sleep(max(MIN_GAP - (time.time() - last_count), 0))
                    break
                d = today()
                if now_local().hour == NIGHT_HOUR and last_night != d:
                    last_night = d
                    break
    t = threading.Thread(target=loop, name="pipeline-count", daemon=True)
    t.start()
    return t
