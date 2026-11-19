"""Where each contact came from (phone call, Facebook, Google, ...), for the Appointments tab. Read from GHL through
Profound's app (the contact's "Contact source", else its first attribution), kept per clinic in
DATA_ROOT/dashboard/sources/<clinic>.json as {contact_id: raw source} (no names). Refreshed every night with the
contact scan, or with the button on the Appointments tab."""
import json
import os
import re
import threading
import time

_RUNNING = set()
OTHER = "Other"
UNKNOWN = "Not recorded"
# (category, words that put a raw GHL source in it); the first match wins
GROUPS = [
    ("Phone call", ("call", "phone", "missed", "number pool", "tracking number")),
    ("Facebook / Instagram / social", ("facebook", "fb ", "fb-", "meta", "instagram", " ig", "ig ", "paid social",
                                       "social", "tiktok", "tik tok")),
    ("Google ads", ("google ads", "adwords", "paid search", "ppc", " cpc", "medium: cpc", "medium: paid")),
    ("Google Business Profile / reviews", ("gmb", "gbp", "google business", "google maps", "business profile", "review")),
    ("Google search", ("google", "search engine", "organic search", "search", "bing", "yahoo")),
    ("Form", ("form", "survey", "booking", "funnel", "landing", "widget", "chat")),
    ("Website", ("website", "direct", "web ", "site")),
    ("Referral", ("referr", "friend", "family", "word of mouth")),
    ("Clinic (walk-in / existing)", ("walk", "existing", "open dental", "oryx", "import", "crm ui", "manual")),
]
ORDER = [g for g, _w in GROUPS] + [OTHER, UNKNOWN]
COLORS = dict(zip(ORDER, ["#2563eb", "#7c3aed", "#16a34a", "#65a30d", "#0d9488", "#ea580c", "#f59e0b", "#db2777",
                          "#0891b2", "#a3a3a3", "#d4d4d4"]))


def category(raw):
    raw = str(raw or "").strip()
    if "," in raw and not raw.startswith("|"):     # several answers ("Google search, Review websites, Instagram"):
        raw = raw.split(",")[0]                      # the first one counts
    s = " " + re.sub(r"[_/|]+", " ", raw.lower()).strip() + " "
    if not s.strip():
        return UNKNOWN
    for name, words in GROUPS:
        if any(w in s for w in words):
            return name
    return OTHER


def _dir():
    root = os.environ.get("DATA_ROOT") or os.environ.get("DATA_DIR") or "."
    d = os.path.join(os.environ.get("DASHBOARD_DIR") or os.path.join(root, "dashboard"), "sources")
    os.makedirs(d, exist_ok=True)
    return d


def load(cid):
    try:
        with open(os.path.join(_dir(), f"{cid}.json")) as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    if d.get("state") == "running" and cid not in _RUNNING:
        d["state"] = "interrupted"
    return d


def _write(cid, d):
    p = os.path.join(_dir(), f"{cid}.json")
    with open(p + ".tmp", "w") as f:
        json.dump(d, f)
    os.replace(p + ".tmp", p)


def raw_source(c):
    """The contact's own "Contact source", else how its first visit was attributed."""
    s = str(c.get("source") or "").strip()
    if s:
        return s
    for a in [c.get("attributionSource") or {}] + list(c.get("attributions") or []):
        if isinstance(a, dict):
            v = a.get("utmSessionSource") or a.get("sessionSource") or a.get("medium") or a.get("utmSource")
            if v:
                return str(v)
    return ""


def fetch(cid):
    """{contact_id: raw source} for every contact of the clinic's GHL sub-account."""
    from .app import _ghl_get, _ghl_status
    loc = _ghl_status(cid).get("location_id")
    if not loc:
        raise RuntimeError("this clinic isn't connected to Profound's GHL app")
    out, params = {}, {"locationId": loc, "limit": 100}
    for _ in range(500):                                  # at most 50,000 contacts
        d = _ghl_get(cid, "/contacts/", params)
        rows = d.get("contacts") or []
        for c in rows:
            if c.get("id"):
                out[c["id"]] = raw_source(c)
        meta = d.get("meta") or {}
        if len(rows) < 100 or not meta.get("startAfterId"):
            break
        params = dict(params, startAfterId=meta["startAfterId"], startAfter=meta.get("startAfter"))
        time.sleep(0.15)
    return out


FETCH = fetch              # tests replace this


def refresh(cid, who, wait=False):
    """"" or why not. Reads GHL in the background (or right away with wait=True)."""
    if cid in _RUNNING:
        return "already reading this clinic's sources"
    old = load(cid)
    _RUNNING.add(cid)
    _write(cid, dict(old, state="running"))

    def go():
        try:
            data = {"state": "done", "sources": FETCH(cid), "at": time.strftime("%Y-%m-%d %H:%M", time.gmtime()), "by": who}
        except Exception as e:
            data = dict(old, state="error", error=str(e)[:200])
        finally:
            _RUNNING.discard(cid)
        _write(cid, data)
    if wait:
        go()
    else:
        threading.Thread(target=go, daemon=True).start()
    return ""
