"""The "Online booking" tab: the clinic's opening hours, closed dates, visit types and booking rules for the website
booking form (scheduler.py), as a form instead of hand-written settings. It only WRITES SETTINGS:

    CFG_SCHEDULER_HOURS, CFG_SCHEDULER_CLOSED_DATES, CFG_SCHEDULER_TYPES,
    CFG_SCHEDULER_STEP_MINUTES, CFG_SCHEDULER_MIN_NOTICE_HOURS, CFG_SCHEDULER_WINDOW_DAYS

(envconfig.py turns the JSON back into what scheduler.py expects: day numbers as numbers, (open, close) pairs).
Where they go: a clinic added from the dashboard -> its encrypted settings (clinic_registry). A clinic set up on
Render -> nothing is written; Profound gets the exact lines to paste, and a clinic admin's answers are kept as a
request for Profound (booking_request.json in the clinic's folder).
"""
import json
import os
import re
import subprocess
import sys
import threading
import time

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
from .booking_forms import ICONS, MAX_TYPES   # noqa: E402  the booking form's pictures; the most visit types
# scheduler.py's own defaults (used while a clinic has no SCHEDULER_TYPES): shown so the first save keeps them
DEFAULT_TYPES = [
    {"id": "cosmetic", "name": "Cosmetic Consultation", "minutes": 20, "icon": "tooth"},
    {"id": "emergency", "name": "Dental Emergency", "minutes": 30, "icon": "alert"},
    {"id": "aligners", "name": "Invisalign Consultation", "minutes": 40, "icon": "clipboard"},
    {"id": "np-adult", "name": "New Patient Exam and Cleaning (Adult)", "minutes": 90, "icon": "user-plus"},
    {"id": "np-child", "name": "New Patient Exam and Cleaning (Child)", "minutes": 60, "icon": "user-plus"},
    {"id": "np-exam", "name": "New Patient Exam Only", "minutes": 60, "icon": "user-plus"},
]
HM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
CODE = re.compile(r"^[A-Za-z0-9.]{1,10}$")
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
EMAIL = re.compile(r"^[^@\s,;<>\"]+@[^@\s,;<>\"]+\.[A-Za-z]{2,}$")
NAMES = ("SCHEDULER_CLINIC", "SCHEDULER_HOURS", "SCHEDULER_CLOSED_DATES", "SCHEDULER_TYPES", "SCHEDULER_STEP_MINUTES",
         "SCHEDULER_MIN_NOTICE_HOURS", "SCHEDULER_WINDOW_DAYS", "SCHEDULER_BREAKS", "PREVENT_DOUBLE_BOOKING",
         "GHL_TIMEZONE", "SCHEDULER_HOLIDAYS", "DOUBLE_BOOK_OPS", "DOUBLE_BOOK_CHAIRS", "ONLINE_FREE_OPS")
# (Dec 16) the clinic's time zone (GHL_TIMEZONE): the whole clinic's, not only the booking form's. Names follow daylight
# saving on their own (never a fixed offset). The shared default is Eastern (config_defaults: America/Toronto).
TIMEZONES = [("America/Toronto", "Eastern Time"), ("America/Chicago", "Central Time"),
             ("America/Regina", "Central Time, no daylight saving (Saskatchewan)"),
             ("America/Denver", "Mountain Time"), ("America/Phoenix", "Mountain Time, no daylight saving (Arizona)"),
             ("America/Los_Angeles", "Pacific Time"), ("America/Halifax", "Atlantic Time"),
             ("America/St_Johns", "Newfoundland Time"), ("America/Anchorage", "Alaska Time"),
             ("Pacific/Honolulu", "Hawaii Time")]
DEFAULT_TZ = "America/Toronto"


def chairs(cid):
    """{"chairs": [{num, name, hidden}]} read from the clinic's Open Dental (in its own environment), or {"error"}."""
    try:
        import launcher
        from .clinics import PROJECT
        ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [cid]))
        env = launcher.child_environment(cid, ids, os.environ, 0, "/tmp/dashboard_probe")
        env["PYTHONPATH"] = PROJECT
        r = subprocess.run([sys.executable, "-m", "dashboard.chairs"], env=env, cwd=PROJECT, capture_output=True,
                           text=True, timeout=60)
        lines = [ln for ln in (r.stdout or "").splitlines() if ln.startswith("{")]
        return json.loads(lines[-1]) if lines else {"error": f"no answer (exit {r.returncode})"}
    except Exception as e:
        return {"error": str(e)[:150]}


CHAIRS = chairs          # tests replace this
_chair_cache = {}
# (Dec 10) a page never waits long for Open Dental: Aroma's Setup took 32 s while Open Dental was down
WAIT = 4                 # seconds a page waits for the chairs before showing the last list read
ERROR_KEEP = 120         # after a failed read, Open Dental isn't asked again for this long (except "Try again")
_reading = {}            # cid -> the read running in the background
_reading_lock = threading.Lock()


def _saved_path(cid):
    from . import store
    return os.path.join(store.dash_dir(), "chairs", re.sub(r"[^a-z0-9_-]", "", str(cid).lower()) + ".json")


def _save_last(cid, out):
    """The last good list (chair and provider numbers and names only: no patient data), for when Open Dental is
    slow or down."""
    try:
        path = _saved_path(cid)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"at": time.time(), "chairs": out.get("chairs") or [], "providers": out.get("providers") or []}, f)
        os.replace(tmp, path)
    except Exception:
        pass


def _last(cid):
    try:
        with open(_saved_path(cid), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def _read(cid):
    try:
        out = CHAIRS(cid)
    except Exception as e:
        out = {"error": str(e)[:150]}
    _chair_cache[cid] = (time.time(), out)
    if "error" not in out:
        _save_last(cid, out)


def _instead(cid, error):
    """When Open Dental is down (error) or slow (None): the last list read, with a note; else the error."""
    last = _last(cid)
    if last and last.get("chairs"):
        when = time.strftime("%b %d", time.gmtime(last.get("at") or 0)).replace(" 0", " ")
        why = "Couldn't read the chairs from Open Dental just now" if error else "Open Dental is slow to answer"
        return {"chairs": last["chairs"], "providers": last.get("providers") or [],
                "note": f"{why}, so this shows the list read on {when}."}
    return {"error": error or "Open Dental is slow to answer; try again in a moment", "chairs": []}


def chairs_cached(cid, fresh=False):
    """The clinic's chairs for the booking page: kept 5 minutes after a good read. Waits at most WAIT seconds for
    Open Dental (the read carries on in the background); slow or down -> the last list read, with a note."""
    hit = _chair_cache.get(cid)
    if hit and not fresh:
        age = time.time() - hit[0]
        if "error" not in hit[1] and age < 300:
            return hit[1]
        if "error" in hit[1] and age < ERROR_KEEP:
            return _instead(cid, hit[1]["error"])
    with _reading_lock:
        t = _reading.get(cid)
        if t is None or not t.is_alive():
            t = threading.Thread(target=_read, args=(cid,), daemon=True)
            _reading[cid] = t
            t.start()
    t.join(WAIT)
    if t.is_alive():
        return _instead(cid, None)
    out = _chair_cache.get(cid, (0, {"error": "no answer"}))[1]
    return out if "error" not in out else _instead(cid, out["error"])


def overridden(cid, names=NAMES):
    """For a clinic added from the dashboard: which of these settings are ALSO set on Render or in its Secret File
    (those win, so a save here wouldn't change them)."""
    import clinic_registry as reg
    prefix = reg._prefix(cid)
    in_file = reg._file_names(cid, os.environ)
    out = []
    for n in names:
        for k in ("CFG_" + n, n):
            if k in in_file or (prefix + k in os.environ and prefix + k not in reg._FROM_REGISTRY):
                out.append(n)
                break
    return out


def paste_lines(cid, values):
    """[(Render name, value)] to type on Render (Environment) for a clinic set up there."""
    import re as _re
    prefix = _re.sub(r"[^A-Z0-9]", "_", cid.upper()) + "__"
    return [(prefix + k, v) for k, v in as_settings(values).items()]


def _union(spans):
    """[["09:00", "12:00"], ...] sorted, overlapping or touching ones merged; badly written ones dropped."""
    out = []
    for a, b in sorted((str(x[0]), str(x[1])) for x in spans if HM.match(str(x[0])) and HM.match(str(x[1])) and x[0] < x[1]):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def current(c):
    """The clinic's settings as the form shows them (scheduler.py's defaults where nothing is set)."""
    s = c.get("settings") or {}

    def val(name, default):
        v = (s.get(name) or {}).get("value")
        return default if v in (None, "") else v
    hours_raw = val("SCHEDULER_HOURS", {str(d): [["08:30", "17:00"]] for d in range(5)})
    hours, gaps = {}, {}
    for d in range(7):   # a split day (9-12 and 1-5) shows as one range, its gap excluded (Dec 2: no "kept as is")
        spans = hours_raw.get(str(d), hours_raw.get(d)) if isinstance(hours_raw, dict) else None
        spans = _union([list(x) for x in spans or [] if isinstance(x, (list, tuple)) and len(x) == 2])
        if spans:
            hours[d] = {"open": True, "from": spans[0][0], "to": spans[-1][1], "more": []}
            gaps[d] = [[spans[i][1], spans[i + 1][0]] for i in range(len(spans) - 1)]
        else:
            hours[d] = {"open": False, "from": "08:30", "to": "17:00", "more": []}
    breaks = val("SCHEDULER_BREAKS", {})            # hours excluded from a day (Dec 2): the first is edited, others kept
    for d in range(7):
        spans = breaks.get(str(d), breaks.get(d)) if isinstance(breaks, dict) else None
        spans = _union([list(x) for x in spans or [] if isinstance(x, (list, tuple)) and len(x) == 2] + gaps.get(d, []))
        hours[d]["ex"], hours[d]["ex_more"] = (spans[0] if spans else None), spans[1:]
    types = val("SCHEDULER_TYPES", DEFAULT_TYPES)
    cal = val("CALENDAR_MAP", [])
    clinic = val("SCHEDULER_CLINIC", {})
    return {"clinic": clinic if isinstance(clinic, dict) else {},
            "hours": hours, "closed": [str(x) for x in val("SCHEDULER_CLOSED_DATES", [])],
            "types": types if isinstance(types, list) else [], "types_default": "SCHEDULER_TYPES" not in s or
            (s.get("SCHEDULER_TYPES") or {}).get("value") in (None, ""),
            "od_days": _od_days(val("SCHEDULER_OD_SCHEDULE_DAYS", [])),
            "step": val("SCHEDULER_STEP_MINUTES", 30), "notice": val("SCHEDULER_MIN_NOTICE_HOURS", 4),
            "window": val("SCHEDULER_WINDOW_DAYS", 60),
            # Dec 14: the clinic's "Allow double booking" switch (PREVENT_DOUBLE_BOOKING, on = not allowed)
            "double": str(val("PREVENT_DOUBLE_BOOKING", True)).strip().lower() in ("false", "0", "no", "off"),
            "tz": _tz_name(val("GHL_TIMEZONE", DEFAULT_TZ)),   # (Dec 16)
            # (Dec 17) the holidays it closes on: None = never saved (the page offers its region's usual ones)
            "holidays": val("SCHEDULER_HOLIDAYS", None) if isinstance(val("SCHEDULER_HOLIDAYS", None), dict) else None,
            # (Dec 17) the chairs that allow double booking; None = the clinic's one old switch decides
            "dbl_ops": _dbl_ops(val("DOUBLE_BOOK_OPS", None)),
            # (Dec 28) the chairs somebody could switch when that was saved: any other chair follows the clinic's one switch
            "dbl_chairs": _dbl_ops(val("DOUBLE_BOOK_CHAIRS", None)),
            # (Dec 28) of those, the chairs where the online form still only offers free times
            "free_ops": _dbl_ops(val("ONLINE_FREE_OPS", None)) or [],
            "bookable": [str(x.get("op")) for x in (cal if isinstance(cal, list) else [])
                         if isinstance(x, dict) and "op" in x and str(x.get("op")) != "*" and x.get("online") is not False]}


def _dbl_ops(v):
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            return None
    return [str(x) for x in v] if isinstance(v, list) else None


def dbl_now(cur, op):
    """Whether a chair allows double booking now (its own setting, or the clinic's one old switch)."""
    ops, seen = cur.get("dbl_ops"), cur.get("dbl_chairs")      # (the same rule as chair_rules.double_ok)
    if ops is not None and (str(op) in ops or str(op) in (cur.get("bookable") if seen is None else seen)):
        return str(op) in ops
    return bool(cur.get("double"))


def holiday_view(cur, region_guess=None):
    """What the Closed dates card shows: {"region" (picked), "saved", "regions": [(code, label, rows)]}, rows
    [(key, name, date, on)] for the coming year. The picked region's rows are ticked as saved (never saved: its usual
    ones); every other region's (shown when picked instead) as its usual ones."""
    import holidays
    saved = cur.get("holidays")
    region = holidays.norm_region((saved or {}).get("region") or region_guess)
    out = []
    for code, label in holidays.REGIONS:
        on = set(saved.get("on") or []) if (saved and code == region) else set(holidays.defaults(code))
        out.append((code, label, [(k, n, d, k in on) for k, n, d, _o in holidays.upcoming(code)]))
    return {"region": region, "saved": saved is not None, "regions": out}


def _tz_name(v):
    """A saved zone as its plain name ('"America/Chicago"' as written by as_settings, or America/Chicago)."""
    v = str(v or "").strip()
    if v[:1] == '"':
        try:
            v = json.loads(v)
        except ValueError:
            v = v.strip('"')
    return v or DEFAULT_TZ


def tz_choices(current_tz):
    """[(name, label)] for the picker: the US and Canada zones, plus the clinic's own if it uses another name."""
    out = list(TIMEZONES)
    if current_tz and current_tz not in dict(out):
        out.append((current_tz, current_tz))
    return out


def _od_days(v):
    """SCHEDULER_OD_SCHEDULE_DAYS as weekday numbers (0 = Monday): those days follow the Open Dental schedule."""
    if isinstance(v, str):
        v = list(range(7)) if v.strip().lower() == "all" else [x for x in v.replace(",", " ").split()]
    out = []
    for x in v if isinstance(v, (list, tuple)) else []:
        if str(x).strip().lower() == "all":
            return list(range(7))
        if str(x).strip().isdigit() and 0 <= int(x) <= 6:
            out.append(int(x))
    return sorted(set(out))


def _num(form, name, lo, hi, label):
    try:
        v = int(str(form.get(name, "")).strip())
    except ValueError:
        raise ValueError(f"{label} must be a whole number")
    if not lo <= v <= hi:
        raise ValueError(f"{label} must be between {lo} and {hi}")
    return v


def _slug(name, taken):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:30] or "visit"
    out, n = base, 2
    while out in taken:
        out, n = f"{base}-{n}", n + 1
    taken.add(out)
    return out


def minus_day_breaks(hours, breaks):
    """Opening hours with each day's excluded hours (SCHEDULER_BREAKS) cut out: for the GHL calendars (Dec 2)."""
    from .booking_forms import minus_breaks
    if not isinstance(breaks, dict) or not breaks:
        return hours
    out = {}
    for d, spans in hours.items():
        cut = minus_breaks({d: spans}, breaks.get(str(d)) or breaks.get(d) or [])
        if cut.get(d):
            out[d] = cut[d]
    return out


ADDRESS = re.compile(r"^[\w\s,.#'&()/\-]{3,200}$", re.UNICODE)


def _clinic_details(form, cur, logo=None):
    """What the booking form shows about the clinic, each only if given (Dec 4: the name is optional too): name,
    phone, email, location, logo. logo: the address of a logo just uploaded; None keeps the current one (or removes
    it, c_logo_remove)."""
    name = form.get("c_name", "").strip()[:80]
    old = cur.get("clinic") or {}
    out = {k: v for k, v in old.items() if k not in ("name", "phone", "email", "logo", "tracking_id", "address",
                                                    "logo_size")}   # (Dec 15) the size slider was removed
    if name:
        out["name"] = name
    phone = form.get("c_phone", "").strip()[:30]
    if phone:
        if not re.fullmatch(r"[0-9+()\-. ]{7,30}", phone):
            raise ValueError("Clinic details: the phone may only use digits, spaces, + ( ) - .")
        out["phone"] = phone
    email = form.get("c_email", "").strip()[:120]
    if email:
        if not EMAIL.match(email):
            raise ValueError("Clinic details: that email doesn't look right")
        out["email"] = email
    address = " ".join(form.get("c_address", "").split())[:200]
    if address:                                          # the clinic's location (Dec 2): shown with a map link
        if not ADDRESS.match(address):
            raise ValueError("Clinic details: the location may use letters, numbers, spaces and , . # ' & ( ) / -")
        out["address"] = address
    if logo:                                             # optional: many clinics have no logo (uploaded, Dec 2)
        out["logo"] = logo
    elif old.get("logo") and not form.get("c_logo_remove"):
        out["logo"] = old["logo"]
    if "c_tracking" not in form:   # not on the page (a clinic's own account, Dec 3): kept as it is
        if old.get("tracking_id"):
            out["tracking_id"] = old["tracking_id"]
        return out
    tracking = form.get("c_tracking", "").strip()[:2000]
    if tracking:   # GHL's External Tracking ID (tk_...), or the whole snippet GHL gives, pasted as is (Dec 2)
        m = re.search(r"data-tracking-id=[\"']([^\"']*)[\"']", tracking)
        tk = (m.group(1) if m else tracking).strip()
        if not re.fullmatch(r"tk_[A-Za-z0-9]{8,64}", tk):
            raise ValueError("Clinic details: the tracking ID should look like tk_1b8336… (in the clinic's GHL: "
                             "Settings > External Tracking; you can paste the whole code)")
        out["tracking_id"] = tk
    return out


def _breaks(form, cur, hours):
    """Each day's excluded hours (one range edited per day; any others kept as they are)."""
    out = {}
    for d in range(7):
        h = cur["hours"][d]
        a, b = form.get(f"ex_from_{d}", "").strip(), form.get(f"ex_to_{d}", "").strip()
        spans = []
        if a or b:
            if not (a and b):
                raise ValueError(f"{DAYS[d]}: give both times of the hours to exclude (or neither)")
            if not (HM.match(a) and HM.match(b)) or a >= b:
                raise ValueError(f"{DAYS[d]}: the hours to exclude must start before they end (hh:mm)")
            day = hours.get(str(d))
            if d not in cur.get("od_days", []):
                if not day:
                    a = b = ""                           # a closed day has nothing to exclude
                elif not any(o <= a and b <= c for o, c in day):
                    raise ValueError(f"{DAYS[d]}: the hours to exclude must be inside its opening hours")
            if a:
                spans.append([a, b])
        spans += [list(x) for x in h.get("ex_more") or []]
        if spans:
            out[str(d)] = spans
    return out


def parse(form, cur, bookable, with_types=True, logo=None):
    """The posted form -> {NAME: value} for the settings above. Raises ValueError with a message for the person.
    with_types=False: a booking-only clinic, whose services are edited on its booking forms: SCHEDULER_TYPES is left
    out (kept as it is)."""
    from .work_periods import to_old_fields   # Dec 7: Work · Exclude · Work, saved as before
    form, why = to_old_fields(form)
    if why:
        raise ValueError(why)
    hours = {}
    for d in range(7):
        if d in cur.get("od_days", []):
            h = cur["hours"][d]
            if h["open"]:
                hours[str(d)] = [[h["from"], h["to"]]]   # (its gaps, if any, are kept as excluded hours)
            continue
        if not form.get(f"open_{d}"):
            continue
        a, b = form.get(f"from_{d}", "").strip(), form.get(f"to_{d}", "").strip()
        if not (HM.match(a) and HM.match(b)) or a >= b:
            raise ValueError(f"{DAYS[d]}: opening must be before closing (hh:mm)")
        hours[str(d)] = [[a, b]]   # one range a day (Dec 2): a split day's gap is one of its excluded hours
    if not hours and not cur.get("od_days"):
        raise ValueError("at least one day must be open")
    closed = []
    parts = form.getlist("closed_d") if hasattr(form, "getlist") and "closed_shown" in form else \
        re.split(r"[\s,;]+", form.get("closed", ""))   # (Dec 17) one box per date; an older page: the text line
    for part in parts:
        part = str(part).strip()
        if part:
            if not DATE.match(part):
                raise ValueError(f"closed date \"{part[:12]}\" must look like 2026-12-25")
            if part not in closed:
                closed.append(part)
    closed.sort()
    rules = {"SCHEDULER_CLINIC": _clinic_details(form, cur, logo),
             "SCHEDULER_HOURS": hours, "SCHEDULER_CLOSED_DATES": closed, "SCHEDULER_BREAKS": _breaks(form, cur, hours),
             "SCHEDULER_STEP_MINUTES": _num(form, "step", 5, 120, "Start times every"),
             "SCHEDULER_MIN_NOTICE_HOURS": _num(form, "notice", 0, 168, "Minimum notice"),
             "SCHEDULER_WINDOW_DAYS": _num(form, "window", 1, 365, "Days ahead")}
    if form.get("tz_shown"):   # (Dec 16) the clinic's time zone; an older page without it leaves it as it was
        tz = str(form.get("tz", "")).strip()
        if tz not in dict(tz_choices(cur.get("tz"))):
            raise ValueError("Pick the clinic's time zone from the list")
        rules["GHL_TIMEZONE"] = tz
    if form.get("hol_shown") and form.get("hol_region") is not None:   # (Dec 17) the holidays it closes on, by
        import holidays                                                     # region (none sent: left as they were)
        region = str(form.get("hol_region", "")).strip().upper()
        if region not in dict(holidays.REGIONS):
            raise ValueError("Pick the clinic's country / province for its holidays")
        keys = {k for k, _n, _d, _o in holidays.listing(region, 2026)} | \
               {k for k, _n, _d, _o in holidays.listing(region, 2027)}
        rules["SCHEDULER_HOLIDAYS"] = {"region": region,
                                       "on": sorted(k for k in keys if form.get(f"hol_{region}_{k}"))}
    if form.get("double_shown"):   # Dec 14: "Allow double booking" (Open Dental / Oryx clinics; the card shows it)
        rules["PREVENT_DOUBLE_BOOKING"] = not form.get("double")
    if not with_types:
        return rules
    old = {str(t.get("id")): t for t in cur["types"] if isinstance(t, dict)}
    taken, types = set(), []
    for i in range(MAX_TYPES):
        name = form.get(f"t_name_{i}", "").strip()[:60]
        if not name:
            continue
        minutes = _num(form, f"t_min_{i}", 5, 480, f"\"{name}\": length")
        if minutes % 5:
            raise ValueError(f"\"{name}\": length must be in steps of 5 minutes")
        prev = old.get(form.get(f"t_id_{i}", ""), {})
        t = {k: v for k, v in prev.items() if k not in ("name", "minutes", "op", "codes", "icon", "id")}  # kept as is
        t["id"] = prev.get("id") if prev.get("id") and prev["id"] not in taken else _slug(name, set(taken))
        taken.add(t["id"])
        t.update(name=name, minutes=minutes, icon=form.get(f"t_icon_{i}") if form.get(f"t_icon_{i}") in dict(ICONS) else "tooth")
        op = form.get(f"t_op_{i}", "").strip()
        if op:
            if op not in bookable:
                raise ValueError(f"\"{name}\": that chair isn't one the booking form books into")
            t["op"] = int(op) if op.isdigit() else op
        codes = [c.strip() for c in form.get(f"t_codes_{i}", "").split(",") if c.strip()]
        bad = [c for c in codes if not CODE.match(c)]
        if bad:
            raise ValueError(f"\"{name}\": \"{bad[0][:12]}\" isn't a procedure code")
        if codes:
            t["codes"] = codes
        types.append(t)
    if not types:
        raise ValueError("add at least one visit type")
    return dict(rules, SCHEDULER_TYPES=types)


def as_settings(values):
    """{"CFG_SCHEDULER_...": "<json>"}: exactly what goes on Render, in clinic_<id>.json or in the registry."""
    return {"CFG_" + k: json.dumps(v, separators=(",", ":")) for k, v in values.items()}


def save_request(cid, values, who):
    from .clinics import data_dir
    os.makedirs(data_dir(cid), exist_ok=True)
    path = os.path.join(data_dir(cid), "booking_request.json")
    with open(path + ".tmp", "w") as f:
        json.dump({"by": who, "at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), "values": values}, f)
    os.replace(path + ".tmp", path)


def load_request(cid):
    from .clinics import data_dir
    try:
        with open(os.path.join(data_dir(cid), "booking_request.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
