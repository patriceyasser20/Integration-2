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


WEAK = {"", "other", "unknown", "none", "-"}       # GHL's "we don't know": the next clue decides
CALL_TAG = re.compile(r"^[^:]*\bcall\b[^:]*:\s*(.+)$", re.I)   # "call source: x", "website call: x" (not "recall")
CALLED = "Called: "                                 # stored for a source taken from the number the contact called
TAG = " (tag)"                                      # stored for a source taken from a call tag: "email phone (tag)"
EXTRA = ["#4f46e5", "#be123c", "#15803d", "#b45309", "#0e7490", "#9333ea", "#c2410c", "#047857"]   # tag groups


def is_group(k):
    """A group the Appointments tab can show: a fixed one, or a call tag no group knows ("email phone (tag)")."""
    return k in ORDER or (str(k).endswith(TAG) and len(str(k)) > len(TAG))


def rank(k):
    """Where a group sits: the fixed groups, then the tag groups (A-Z), then Other and Not recorded."""
    if k in ORDER:
        i = ORDER.index(k)
        return (i if i < len(GROUPS) else i + 1, "")
    return (len(GROUPS), str(k))


def color(k):
    """A group's colour; a tag group always gets the same one."""
    if k in COLORS:
        return COLORS[k]
    return EXTRA[sum(map(ord, str(k))) % len(EXTRA)]


def number_category(name):
    """The group for a number's name ("GMB Marketing", "... Number Pool", "Google Ads Extension")."""
    n = str(name or "").lower()
    if "number pool" in n or "website" in n:
        return "Website"
    g = category(n)
    return "Phone call" if g in (OTHER, UNKNOWN) else g


def category(raw):
    raw = str(raw or "").strip()
    if raw.lower().endswith(TAG) and len(raw) > len(TAG):     # a call tag: its group if one knows it, else its own
        name = raw[:-len(TAG)].strip()
        g = number_category(name)
        return g if g != "Phone call" else name.lower() + TAG
    if raw[:len(CALLED)].lower() == CALLED.lower():
        return number_category(raw[len(CALLED):])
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


CHANNELS = {}             # {clinic: {contact_id: channel}}: the first-click channel fetch() found, saved by refresh()
NOT_TRACKED = "Not tracked"


def channel_of(c):
    """The contact's FIRST-CLICK channel from its GHL attribution (the visit that brought it): Google Ads, Meta / Social,
    Google Business, Organic Search, Direct, Referral, else Not tracked. Without a tracked visit, its call tag decides
    ("call source: google ads extension", "website call: gmb marketing", "call source: meta phone", ...): calls to the
    single tracking numbers carry no click; fetch() also uses the number the contact first called. Unlike the Contact source ("Appointment Form"), it says whether the visit was paid."""
    atts = [a for a in [c.get("attributionSource")] + list(c.get("attributions") or []) if isinstance(a, dict) and a]
    first = next((a for a in atts if a.get("isFirst")), atts[0] if atts else {})
    ss = str(first.get("utmSessionSource") or first.get("sessionSource") or "").strip().lower()
    us = str(first.get("utmSource") or "").lower()
    um = str(first.get("utmMedium") or first.get("medium") or "").lower()
    ad = str(first.get("adSource") or "").lower()
    if first.get("gclid") or first.get("gbraid") or first.get("wbraid") or "google_ads" in us or "adwords" in us \
            or ss == "paid search" or (us == "google" and um in ("cpc", "ppc", "paid", "paidsearch")):
        return "Google Ads"
    if first.get("fbclid") or ad in ("facebook", "instagram") or "facebook" in us or "instagram" in us or us in ("fb", "ig") \
            or ss in ("paid social", "social media") or um in ("facebook", "instagram", "paid_social", "paidsocial"):
        return "Meta / Social"
    if "gmb" in us or "gbp" in us or "google_my_business" in us or "business profile" in us:
        return "Google Business"
    if ss == "organic search":
        return "Organic Search"
    if ss == "direct traffic":
        return "Direct"
    if ss == "referral":
        return "Referral"
    for t in c.get("tags") or []:
        m = CALL_TAG.match(str(t).strip())
        if m and "recall" not in str(t).lower():
            ch = channel_of_text(m.group(1))
            if ch:
                return ch
    return NOT_TRACKED


def channel_of_text(v):
    """The channel a call tag's text or a tracking number's name points to ("google ads extension", "gmb marketing",
    "website paid search", "meta phone", "website organic search", ...), or None (e.g. "email phone")."""
    v = str(v or "").lower()
    if re.search(r"google ads|adwords|paid search|ppc", v):
        return "Google Ads"
    if re.search(r"gmb|gbp|business profile|google business|google maps", v):
        return "Google Business"
    if re.search(r"meta|facebook|instagram|paid social|social media", v):
        return "Meta / Social"
    if "organic" in v:
        return "Organic Search"
    if "referral" in v:
        return "Referral"
    if "direct" in v:
        return "Direct"
    return None


def _attribution(c):
    for a in [c.get("attributionSource") or {}] + list(c.get("attributions") or []):
        if isinstance(a, dict):
            v = a.get("utmSessionSource") or a.get("sessionSource") or a.get("medium") or a.get("utmSource")
            if v:
                return str(v)
    return ""


def explain(c, number_name=None):
    """(group, rule, raw) for a GHL contact: its Contact source, else its first attribution, else its call tag
    ("call source: google ads extension"), else the name of the number it first called (when known). GHL's
    "Other" / "Unknown" count as nothing."""
    src = str(c.get("source") or "").strip()
    if src.lower() not in WEAK:
        return category(src), "its Contact source", src
    att = _attribution(c)
    if att.strip().lower() not in WEAK:
        return category(att), "its first attribution", att
    for t in c.get("tags") or []:
        m = CALL_TAG.match(str(t).strip())
        if m:
            raw = m.group(1).strip().lower() + TAG
            return category(raw), f"its call tag \"{t}\"", raw
    if number_name:
        raw = CALLED + str(number_name).strip()
        return category(raw), "the number it called", raw
    raw = src or att
    return category(raw), "nothing to go on", raw


def raw_source(c, number_name=None):
    """What is kept for the contact (and grouped with category())."""
    return explain(c, number_name)[2]


def _digits(n):
    d = re.sub(r"\D", "", str(n or ""))
    return d[-10:] if len(d) >= 10 else ""


def number_names(cid, loc, ghl_get):
    """{last 10 digits: name} for the clinic's GHL numbers, pool numbers by their pool's name. Needs the app's
    phonenumbers.read / numberpools.read permissions: {} without them (the step is then skipped)."""
    out = {}
    try:
        for n in (ghl_get(cid, f"/phone-system/numbers/location/{loc}", {"skipNumberPool": "false"}) or {}).get("numbers") or []:
            if _digits(n.get("phoneNumber")) and n.get("friendlyName"):
                out[_digits(n["phoneNumber"])] = n["friendlyName"]
    except Exception:
        pass
    try:
        for pool in (ghl_get(cid, "/phone-system/number-pools", {"locationId": loc}) or {}).get("data") or []:
            for n in pool.get("numbers") or []:
                if _digits(n.get("phoneNumber")) and pool.get("name"):
                    out[_digits(n["phoneNumber"])] = pool["name"]
    except Exception:
        pass
    return out


def first_inbound_call(cid, loc, contact_id, ghl_get):
    """The contact's earliest incoming call (GHL's message), or None. GHL errors are raised (source_check shows them)."""
    convs = (ghl_get(cid, "/conversations/search", {"locationId": loc, "contactId": contact_id}) or {}).get("conversations") or []
    first = None
    for cv in convs[:5]:
        d = ghl_get(cid, f"/conversations/{cv['id']}/messages", {"type": "TYPE_CALL", "limit": 100}) or {}
        msgs = d.get("messages") or []
        if isinstance(msgs, dict):
            msgs = msgs.get("messages") or []
        for m in msgs:
            if m.get("messageType") == "TYPE_CALL" and m.get("direction") == "inbound":
                if first is None or str(m.get("dateAdded") or "") < str(first.get("dateAdded") or ""):
                    first = m
    return first


HIPAA = "CONVERSATIONS_HIPAA_RESTRICTED"     # GHL's no for an account with HIPAA mode on: it never gives apps messages


def called_number_name(cid, loc, contact_id, names, ghl_get):
    """The name of the number the contact FIRST called (its earliest incoming call), or None.
    GHL's HIPAA no is raised: it holds for every contact of the account."""
    try:
        first = first_inbound_call(cid, loc, contact_id, ghl_get)
        if not first:
            return None
        to = str(first.get("to") or "")
        return names.get(_digits(to)) or (to if to and not _digits(to) else None)   # a name instead of a number: itself
    except Exception as e:
        if HIPAA in str(e):
            raise
        return None


def fetch(cid, ghl_get=None, location=None):
    """{contact_id: raw source} for every contact of the clinic's GHL sub-account. Contacts with nothing to go on
    that have an appointment are looked up once more: the number they called."""
    if ghl_get is None:
        from .app import _ghl_get as ghl_get
    if location is None:
        from .app import _ghl_status
        location = _ghl_status(cid).get("location_id")
    loc = location
    _ghl_get = ghl_get
    if not loc:
        raise RuntimeError("this clinic isn't connected to Profound's GHL app")
    out, params, unknown, chans = {}, {"locationId": loc, "limit": 100}, [], {}
    for _ in range(500):                                  # at most 50,000 contacts
        d = _ghl_get(cid, "/contacts/", params)
        rows = d.get("contacts") or []
        for c in rows:
            if c.get("id"):
                out[c["id"]] = raw_source(c)
                chans[c["id"]] = channel_of(c)
                if explain(c)[1] == "nothing to go on":
                    unknown.append(c)
        meta = d.get("meta") or {}
        if len(rows) < 100 or not meta.get("startAfterId"):
            break
        params = dict(params, startAfterId=meta["startAfterId"], startAfter=meta.get("startAfter"))
        time.sleep(0.15)
    booked = set()
    try:
        root = os.environ.get("DATA_ROOT") or os.environ.get("DATA_DIR") or "."
        with open(os.path.join(root, cid, "apt_map.json")) as f:
            booked = {e.get("contact_id") for e in json.load(f).values() if isinstance(e, dict)}
    except (OSError, ValueError):
        pass
    todo = [c for c in unknown if c["id"] in booked]
    if todo:
        names = number_names(cid, loc, ghl_get)
        for c in todo[:500]:
            try:
                name = called_number_name(cid, loc, c["id"], names, ghl_get)
            except RuntimeError:                          # HIPAA mode on: no call can be read, stop asking
                break
            if name:
                out[c["id"]] = raw_source(c, name)
                if chans.get(c["id"]) == NOT_TRACKED and channel_of_text(name):
                    chans[c["id"]] = channel_of_text(name)    # "GMB Marketing", "Google Ads Extension (New)", "META Phone"
            time.sleep(0.1)
    CHANNELS[cid] = chans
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
            found = FETCH(cid)
            data = {"state": "done", "sources": found, "channels": CHANNELS.pop(cid, None) or old.get("channels") or {},
                    "at": time.strftime("%Y-%m-%d %H:%M", time.gmtime()), "by": who}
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
