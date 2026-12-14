"""Booking-only clinics: several booking forms (the "Forms" section of the Online booking tab). It only builds
settings; the Forms screen (app.py) saves them and scheduler.py uses them:

    CFG_SCHEDULER_FORMS   [{"id", "name", "title", "color", "types": [ids], "calendar": {"ghl_calendar_id", "name",
                            "ghl_user_id"}, "hours": null (the clinic's hours) | {"0": [["08:00", "11:00"]], ...},
                            "thank_you_url": "" | "https://..." (Dec 10: where patients go 5 s after booking)}]
    CFG_SCHEDULER_TYPES   the clinic's services (a service on two forms is one service)
    CFG_CALENDAR_MAP      the forms' calendars, each once, as {"op": "*", ...} (what the busy-time reads use)

Spec: docs/superpowers/specs/2026-12-01-booking-forms-design.md
"""
import json
import re

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
ICONS = [("tooth", "Tooth"), ("user-plus", "New patient"), ("alert", "Emergency"), ("clipboard", "Consultation"),
         ("checkup", "Check-up"), ("brush", "Cleaning"), ("sparkle", "Whitening"), ("child", "Child"),
         ("smile", "Smile"), ("xray", "X-ray"), ("implant", "Implant"), ("braces", "Braces / aligners")]
# the pictures exactly as the booking form draws them (scheduler_widget.js ICONS), for choosing a service's icon
ICON_SVG = {
    "tooth": '<path d="M7 4c-2.5 0-4 2-4 4.5 0 2 1 3.5 1.5 6 .4 2.2.8 5.5 2.5 5.5 1.4 0 1.5-3 2-4.5.3-.9.7-1.5 1.5-1.5s1.2.6 '
             '1.5 1.5c.5 1.5.6 4.5 2 4.5 1.7 0 2.1-3.3 2.5-5.5.5-2.5 1.5-4 1.5-6C21 6 19.5 4 17 4c-1.8 0-2.5 1-5 1S8.8 4 7 4z"/>',
    "alert": '<path d="M5 20v-6a7 7 0 0 1 14 0v6"/><path d="M3 20h18"/><path d="M12 3v2M4.5 6.5l1.4 1.4M19.5 6.5l-1.4 1.4"/>',
    "clipboard": '<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 4V2.5h6V4"/>',
    "user-plus": '<circle cx="10" cy="8" r="4"/><path d="M3 21c0-4 3-6.5 7-6.5s7 2.5 7 6.5"/><path d="M19 4v6M16 7h6"/>',
    "checkup": '<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M3 10h18M8 3v4M16 3v4"/><path d="M9 15.5l2 2 4-4"/>',
    "brush": '<path d="M4 20l9-9"/><path d="M12.5 5.5l6 6-2.5 2.5-6-6z"/><path d="M14.5 7.5l-1.5 1.5M16.5 9.5l-1.5 1.5"/>',
    "sparkle": '<path d="M11 3l1.8 5.2L18 10l-5.2 1.8L11 17l-1.8-5.2L4 10l5.2-1.8z"/><path d="M18.5 15l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z"/>',
    "child": '<circle cx="12" cy="5.5" r="2.5"/><path d="M12 9v6M7.5 11.5L12 10l4.5 1.5M9 21l3-6 3 6"/>',
    "smile": '<circle cx="12" cy="12" r="9"/><path d="M8 14c1 1.5 2.4 2.2 4 2.2s3-.7 4-2.2"/><path d="M9 9.5h.01M15 9.5h.01"/>',
    "xray": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M12 7v10M8 9.5h8M8.5 12.5h7M9.5 15.5h5"/>',
    "implant": '<path d="M7 3h10l-1.5 5h-7z"/><path d="M10 8v11l2 2 2-2V8"/><path d="M10 11.5h4M10 14.5h4M10 17.5h4"/>',
    "braces": '<path d="M3.5 9c2.2-2 5.2-3 8.5-3s6.3 1 8.5 3v4c-2.2 2-5.2 3-8.5 3s-6.3-1-8.5-3z"/><path d="M3.5 11h17"/><path d="M8 7.5v7M12 6v10M16 7.5v7"/>',
}


def icon_svg(name, size=22):
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" '
            f'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">{ICON_SVG.get(name, ICON_SVG["tooth"])}</svg>')


HM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
NEW_ROW = re.compile(r"^new_name_(\d)$")   # a row added with "Add service" (Dec 2): new_name_0 ... new_name_9
MAX_TYPES = 10   # an Open Dental / Oryx clinic's visit types: the most its Visit types list holds
CODE = re.compile(r"^[A-Za-z0-9.]{1,10}$")   # a procedure code


def make_id(name, taken):
    """A form's / service's id from its name: a-z, 0-9 and "-", at most 30 characters, unique among `taken`."""
    base = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")[:30] or "form"
    out, n = base, 2
    while out in taken:
        out, n = f"{base}-{n}", n + 1
    return out


def _new_rows(form):
    """The numbers of the "Add service" rows that were sent, in order (at most 10: 0 to 9)."""
    return sorted(int(m.group(1)) for m in (NEW_ROW.match(k) for k in form.keys()) if m)


def _reorder(catalog, form, made):
    """The services in the order they were dragged into ("order": their ids, and new_<n> for an added row). made:
    {"new_<n>": the new service's id}. Ids not in the list keep their place after the listed ones."""
    want = [made.get(x, x) for x in (form.get("order") or "").split(",") if x.strip()]
    rank = {}
    for x in want:
        rank.setdefault(x.strip(), len(rank))
    return sorted(catalog, key=lambda t: (rank.get(t["id"], len(rank)), catalog.index(t)))


def load(settings):
    """The clinic's saved forms ([] when none, or when the setting can't be read)."""
    try:
        forms = json.loads(settings.get("CFG_SCHEDULER_FORMS") or "[]")
    except (TypeError, ValueError):
        return []
    return [f for f in forms if isinstance(f, dict) and f.get("id")] if isinstance(forms, list) else []


def parse(form, catalog, calendars, old, taken, users=None, mode="calendar", bookable=None):
    """The posted editor -> (form record, the clinic's services, None) or (None, None, the reason for the person).
    catalog: the clinic's services. calendars: {calendar id: {"name", "user", "team"}} of the clinic's GHL.
    old: the form being edited (None for a new one). taken: the ids of the clinic's other forms.
    users: no longer used (Dec 3: "Assign bookings to" is gone; bookings go to each calendar's main team member).
    mode "chairs": an Open Dental clinic's form (chairs, not a GHL calendar): see _parse_chairs; bookable: its chairs
    bookable online."""
    if mode == "chairs":
        return _parse_chairs(form, catalog, old, taken, bookable)
    # one title: what patients see, and the form's name in the dashboard (Dec 1: no separate name, no colour: the
    # form uses the clinic's colour, as before)
    title = " ".join((form.get("title") or "").split())[:80]
    if not title:
        return None, None, "Give the form a title (patients see it)."
    name = title
    catalog = [dict(t) for t in catalog]
    # Dec 3: as on an Open Dental / Oryx clinic's form, a service can be renamed or removed (for every form using it)
    if any(form.get(f"remove_{t['id']}") for t in catalog) and not form.get("confirm_remove"):
        return None, None, ("To remove the services marked with the trash icon from every form, also switch on "
                            "'Yes, remove them from every form' and save again.")
    gone = {t["id"] for t in catalog if form.get(f"remove_{t['id']}")}   # never reused for a new service
    catalog = [t for t in catalog if t["id"] not in gone]
    if not catalog:
        return None, None, "The clinic needs at least one service: undo the trash icon on one of them."
    for t in catalog:   # a service's name, minutes and picture can be changed here (for every form using it)
        if form.get(f"name_{t['id']}") is not None:
            nm = " ".join((form.get(f"name_{t['id']}") or "").split())[:60]
            if not nm:
                return None, None, f"\"{t['name']}\": give it a name (to take it off every form, use the trash icon)."
            t["name"] = nm
        if form.get(f"min_{t['id']}") is not None:
            try:
                minutes = int(form.get(f"min_{t['id']}") or 0)
            except ValueError:
                minutes = 0
            if not 5 <= minutes <= 480:
                return None, None, f"\"{t['name']}\": minutes must be between 5 and 480."
            t["minutes"] = minutes
        if form.get(f"icon_{t['id']}") is not None:
            if form.get(f"icon_{t['id']}") not in dict(ICONS):
                return None, None, f"\"{t['name']}\": pick one of the icons."
            t["icon"] = form.get(f"icon_{t['id']}")
    names = [str(t.get("name", "")).lower() for t in catalog]
    twice = next((t["name"] for t in catalog if names.count(str(t.get("name", "")).lower()) > 1), None)
    if twice:
        return None, None, f"Two services are called \"{twice}\": the clinic already has one by that name."
    types = [t["id"] for t in catalog if form.get(f"type_{t['id']}")]
    made = {}
    for i in _new_rows(form):   # services added on this form ("Add service")
        nm = " ".join((form.get(f"new_name_{i}") or "").split())[:60]
        if not nm:
            continue
        same = next((t for t in catalog if t["name"].lower() == nm.lower()), None)
        if same:   # already a service of the clinic: use it (one service, not two)
            if same["id"] not in types:
                types.append(same["id"])
            made[f"new_{i}"] = same["id"]
            continue
        try:
            minutes = int(form.get(f"new_min_{i}") or 0)
        except ValueError:
            minutes = 0
        if not 5 <= minutes <= 480:
            return None, None, f"\"{nm}\": minutes must be between 5 and 480."
        icon = form.get(f"new_icon_{i}") or ""
        if icon not in dict(ICONS):
            return None, None, f"\"{nm}\": pick one of the icons."
        t = {"id": make_id(nm, {x["id"] for x in catalog} | gone), "name": nm, "minutes": minutes, "icon": icon}
        catalog.append(t)
        types.append(t["id"])
        made[f"new_{i}"] = t["id"]
    catalog = _reorder(catalog, form, made)
    if not types:
        return None, None, "Tick at least one service (or type a new one)."
    # Dec 3 (part 18): no calendar of the form's own and no "Assign bookings to": each service on the form books into
    # its own GHL calendar, for that calendar's main team member
    svc_cals, by_id = {}, {t["id"]: t for t in catalog}
    picks = dict((t["id"], form.get(f"svc_cal_{t['id']}")) for t in catalog)
    for i in _new_rows(form):
        if f"new_{i}" in made and not (picks.get(made[f"new_{i}"]) or "").strip():
            picks[made[f"new_{i}"]] = form.get(f"new_svccal_{i}")
    for sid in types:
        pick, label = (picks.get(sid) or "").strip(), by_id[sid]["name"]
        if not pick:
            return None, None, (f"\"{label}\": pick its GHL calendar (or make one with \"Create new calendar in "
                                f"GHL\").")
        sc = calendars.get(pick)
        if not sc:
            return None, None, f"\"{label}\": that calendar isn't in this clinic's GHL any more: pick another calendar."
        if not sc.get("user"):
            return None, None, (f"\"{label}\": the calendar \"{sc['name']}\" has no team member, so GHL would refuse "
                                f"its bookings. In GHL: Calendars › that calendar › Team members: add one.")
        svc_cals[sid] = {"ghl_calendar_id": pick, "name": sc["name"], "ghl_user_id": sc["user"]}
    hours, breaks, err = _hours_and_break(form)
    if err:
        return None, None, err
    thanks, err = thank_you(form)
    if err:
        return None, None, err
    fid = old["id"] if old else make_id(name, set(taken))
    return ({"id": fid, "name": name, "title": title, "color": "", "types": types,
             "calendar": dict(svc_cals[types[0]]),   # its first service's: what older code reads as "the form's"
             "svc_calendars": svc_cals, "hours": hours, "breaks": breaks, "thank_you_url": thanks}, catalog, None)


def thank_you(form):
    """(Dec 10) The form's thank-you page: where patients go 5 seconds after booking. Optional: "" = they stay on the
    confirmation. Only a full web address (https:// or http://) -> (url, None), else ("", the reason)."""
    from urllib.parse import urlsplit
    raw = (form.get("thank_you_url") or "").strip()
    if not raw:
        return "", None
    why = ("The thank-you page must be a full web address starting with https://, "
           "e.g. https://www.yourclinic.com/thank-you (or leave it empty).")
    if len(raw) > 500 or re.search(r"\s", raw):
        return "", why
    try:
        u = urlsplit(raw)
    except ValueError:
        return "", why
    if u.scheme.lower() not in ("https", "http") or not u.hostname or "." not in u.hostname:
        return "", why
    return raw, None


def calendars_of(f):
    """A booking-only clinic's form's GHL calendars: its own first, then its services' own (each once)."""
    out, seen = [], set()
    for c in [f.get("calendar") or {}] + list((f.get("svc_calendars") or {}).values()):
        if isinstance(c, dict) and c.get("ghl_calendar_id") and c["ghl_calendar_id"] not in seen:
            seen.add(c["ghl_calendar_id"])
            out.append(c)
    return out


def _hours_and_break(form):
    """(hours, breaks, None) or (None, None, the reason): "the clinic's hours" (None: the clinic's Exclude times apply)
    or its own, each open day with an optional Exclude (Dec 2: instead of one lunch break):
    breaks {"0": [["12:00", "13:00"]], ...} or None."""
    if form.get("hours_mode") != "own":
        return None, None, None
    from .work_periods import to_old_fields   # Dec 7: Work · Exclude · Work, saved as before
    form, why = to_old_fields(form)
    if why:
        return None, None, why + "."
    hours, breaks = {}, {}
    for d in range(7):
        if not form.get(f"open_{d}"):
            continue
        a, b = (form.get(f"from_{d}") or "").strip(), (form.get(f"to_{d}") or "").strip()
        if not (HM.match(a) and HM.match(b)) or a >= b:
            return None, None, f"{DAYS[d]}: opening must be before closing (hh:mm)."
        hours[str(d)] = [[a, b]]
        x, y = (form.get(f"ex_from_{d}") or "").strip(), (form.get(f"ex_to_{d}") or "").strip()
        if not x and not y:
            continue
        if not (HM.match(x) and HM.match(y)):
            return None, None, f"{DAYS[d]}: to exclude a time, give both times (hh:mm)."
        if x >= y:
            return None, None, f"{DAYS[d]}: the excluded time must start before it ends."
        if x < a or y > b:
            return None, None, f"{DAYS[d]}: the excluded time must be inside its hours ({a}-{b})."
        breaks[str(d)] = [[x, y]]
    if not hours:
        return None, None, "Its own hours: at least one day must be open."
    return hours, breaks or None, None


def day_breaks(hours, breaks):
    """A form's breaks by day ({"0": [["12:00", "13:00"]]}), whether saved per day (Dec 2) or, before, as one lunch
    break for every day ([["12:00", "13:00"]]: each of its open days)."""
    if isinstance(breaks, dict):
        return {str(k): v for k, v in breaks.items() if isinstance(v, list) and v}
    if isinstance(breaks, list) and breaks:
        return {str(d): [list(x) for x in breaks] for d in (hours or {})}
    return {}


def form1(name):
    """An Open Dental clinic's Form 1: its current form, as it works today (every visit type, new ones included,
    every bookable chair, the clinic's hours, no title of its own, no break). Id "main": first in the list, so the
    website code without a form name keeps opening it."""
    return {"id": "main", "name": f"{name} (the current form)", "title": "", "color": "", "types": "*", "ops": [],
            "hours": None, "breaks": None}


def _parse_chairs(form, catalog, old, taken, bookable):
    """An Open Dental / Oryx clinic's form: its services (ticked, or all), its chairs (ticked; none = every bookable
    chair), its hours and break. As on a booking-only clinic's form (Dec 2), a service's minutes and picture can be
    changed here, and new services typed in, each with its procedure codes and preferred chair; a service's chair and
    codes otherwise stay as set under Visit types."""
    title = " ".join((form.get("title") or "").split())[:80]
    if not title and not (old and old.get("id") == "main"):
        return None, None, "Give the form a title (patients see it)."
    bookable = [str(o) for o in bookable or []]
    catalog = [dict(t) for t in catalog]
    if any(form.get(f"remove_{t['id']}") for t in catalog) and not form.get("confirm_remove"):
        return None, None, ("To remove the services marked with the trash icon from every form, also switch on "
                            "'Yes, remove them from every form' and save again.")
    gone = {str(t["id"]) for t in catalog if form.get(f"remove_{t['id']}")}   # never reused for a new service
    catalog = [t for t in catalog if str(t["id"]) not in gone]
    if not catalog:
        return None, None, "The clinic needs at least one visit type: undo the trash icon on one of them."
    for t in catalog:   # every detail of a visit type (Dec 2: the Visit types card is gone): for every form using it
        if form.get(f"name_{t['id']}") is not None:
            nm = " ".join((form.get(f"name_{t['id']}") or "").split())[:60]
            if not nm:
                return None, None, f"\"{t['name']}\": give it a name (to take it off every form, use the trash icon)."
            t["name"] = nm
        if form.get(f"svc_op_{t['id']}") is not None:
            op = form.get(f"svc_op_{t['id']}").strip()
            if not op:
                t.pop("op", None)
            elif op in bookable or op == str(t.get("op", "")):   # its current chair is kept even if no longer bookable
                t["op"] = int(op) if op.isdigit() else op
            else:
                return None, None, f"\"{t['name']}\": that chair isn't one the booking form books into."
            if form.get(f"svc_rule_{t['id']}"):   # its chair switches (Dec 14); an older page without them: kept
                err = _chair_rule(t, form.get(f"svc_only_{t['id']}"), form.get(f"svc_else_{t['id']}"), bookable)
                if err:
                    return None, None, err
        if form.get(f"codes_{t['id']}") is not None:
            codes = [x.strip() for x in form.get(f"codes_{t['id']}").split(",") if x.strip()]
            bad = [x for x in codes if not CODE.match(x)]
            if bad:
                return None, None, (f"\"{t['name']}\": \"{bad[0][:12]}\" isn't a procedure code (separate codes "
                                    f"with commas).")
            if codes:
                t["codes"] = codes
            else:
                t.pop("codes", None)
        if form.get(f"min_{t['id']}") is not None:
            minutes, err = _minutes(form.get(f"min_{t['id']}"), t["name"])
            if err:
                return None, None, err
            t["minutes"] = minutes
        if form.get(f"icon_{t['id']}") is not None:
            if form.get(f"icon_{t['id']}") not in dict(ICONS):
                return None, None, f"\"{t['name']}\": pick one of the icons."
            t["icon"] = form.get(f"icon_{t['id']}")
    names = [str(t.get("name", "")).lower() for t in catalog]
    twice = next((t["name"] for t in catalog if names.count(str(t.get("name", "")).lower()) > 1), None)
    if twice:
        return None, None, f"Two services are called \"{twice}\": the clinic already has one by that name."
    picked = [t["id"] for t in catalog if form.get(f"type_{t['id']}")]
    made = {}
    for i in _new_rows(form):   # services added on the form ("Add service"): new visit types
        nm = " ".join((form.get(f"new_name_{i}") or "").split())[:60]
        if not nm:
            continue
        same = next((t for t in catalog if str(t.get("name", "")).lower() == nm.lower()), None)
        if same:   # already a visit type: use it (one, not two)
            if same["id"] not in picked:
                picked.append(same["id"])
            made[f"new_{i}"] = same["id"]
            continue
        minutes, err = _minutes(form.get(f"new_min_{i}"), nm)
        if err:
            return None, None, err
        icon = form.get(f"new_icon_{i}") or ""
        if icon not in dict(ICONS):
            return None, None, f"\"{nm}\": pick one of the icons."
        t = {"id": make_id(nm, {str(x.get("id")) for x in catalog} | gone), "name": nm, "minutes": minutes,
             "icon": icon}
        op = (form.get(f"new_op_{i}") or "").strip()
        if op:
            if op not in bookable:
                return None, None, f"\"{nm}\": that chair isn't one the booking form books into."
            t["op"] = int(op) if op.isdigit() else op
        if form.get(f"new_rule_{i}"):
            err = _chair_rule(t, form.get(f"new_only_{i}"), form.get(f"new_else_{i}"), bookable)
            if err:
                return None, None, err
        codes = [x.strip() for x in (form.get(f"new_codes_{i}") or "").split(",") if x.strip()]
        bad = [x for x in codes if not CODE.match(x)]
        if bad:
            return None, None, f"\"{nm}\": \"{bad[0][:12]}\" isn't a procedure code (separate codes with commas)."
        if codes:
            t["codes"] = codes
        catalog.append(t)
        picked.append(t["id"])
        made[f"new_{i}"] = t["id"]
    catalog = _reorder(catalog, form, made)
    if len(catalog) > MAX_TYPES:
        return None, None, (f"The clinic would have {len(catalog)} visit types; it can have {MAX_TYPES} visit types "
                            f"at most. Remove one (the trash icon) first.")
    every = {str(t["id"]) for t in catalog}
    if form.get("all_types") or (old and old.get("types") == "*" and every <= set(picked)):
        types = "*"   # every service, new ones included: kept while a form that had it still has every one on
    else:
        types = [t["id"] for t in catalog if t["id"] in picked]   # in the clinic's order
        if not types:
            return None, None, "Switch on at least one service (or add one)."
    ops = []   # every chair / calendar bookable online; each service's preferred one is tried first (Dec 2)
    hours, breaks, err = _hours_and_break(form)
    if err:
        return None, None, err
    if old and old.get("id") == "main" and not title:
        name = old.get("name") or "Form 1"
    else:
        name = title
    thanks, err = thank_you(form)
    if err:
        return None, None, err
    fid = old["id"] if old else make_id(title, set(taken) | {"main"})
    return ({"id": fid, "name": name, "title": title, "color": "", "types": types, "ops": ops,
             "hours": hours, "breaks": breaks, "thank_you_url": thanks}, catalog, None)


def _chair_rule(t, only, other, bookable):
    """A service's chair switches (Dec 14): "Only this chair" (on: "op_only" left out, the default) and, when it's
    off, where its bookings move when that chair is busy ("op_else": a chair; left out: any free chair). A service
    with no preferred chair (Any chair) keeps neither. The reason when refused, else None."""
    t.pop("op_only", None)
    t.pop("op_else", None)
    if t.get("op") in (None, "") or only:
        return None
    t["op_only"] = False
    other = (other or "").strip()
    if not other:
        return None
    if other not in bookable:
        return f"\"{t['name']}\": the chair to move to when busy isn't one the booking form books into."
    if other == str(t["op"]):
        return f"\"{t['name']}\": pick another chair to move to when busy (that one is its own)."
    t["op_else"] = int(other) if other.isdigit() else other
    return None


def _minutes(raw, name):
    """(minutes, None) or (None, the reason): 5 to 480, in steps of 5 (as under Visit types)."""
    try:
        minutes = int(raw or 0)
    except ValueError:
        minutes = 0
    if not 5 <= minutes <= 480:
        return None, f"\"{name}\": minutes must be between 5 and 480."
    if minutes % 5:
        return None, f"\"{name}\": minutes must be in steps of 5."
    return minutes, None


def minus_breaks(hours, breaks):
    """Opening hours ({"0": [["09:00", "17:00"]], ...}) with the form's breaks cut out (per day, or one for every
    day: see day_breaks), for the GHL calendar. A day left with nothing open is dropped."""
    if not breaks:
        return hours
    by_day = day_breaks(hours, breaks)
    out = {}
    for d, spans in hours.items():
        cut = [list(x) for x in spans or []]
        for a, b in by_day.get(str(d), []):
            nxt = []
            for o, c in cut:
                if b <= o or a >= c:
                    nxt.append([o, c])
                    continue
                if a > o:
                    nxt.append([o, a])
                if b < c:
                    nxt.append([b, c])
            cut = nxt
        if cut:
            out[d] = cut
    return out


def settings_for(forms, catalog, chairs=False):
    """The settings to save for these forms and services. chairs: an Open Dental / Oryx clinic, whose forms book into
    its chairs: its forms, and its visit types only when catalog is given (changed on the form); never its chairs'
    calendars (CALENDAR_MAP)."""
    if chairs:
        out = {"CFG_SCHEDULER_FORMS": json.dumps(forms)}
        if catalog:
            out["CFG_SCHEDULER_TYPES"] = json.dumps(catalog)
        return out
    cmap, seen = [], set()
    for f in forms:
        for c in calendars_of(f):   # the form's calendar and its services' own
            if c["ghl_calendar_id"] not in seen:
                seen.add(c["ghl_calendar_id"])
                cmap.append({"op": "*", "name": c.get("name", ""), "ghl_calendar_id": c["ghl_calendar_id"],
                             "ghl_user_id": c.get("ghl_user_id", "")})
    return {"CFG_SCHEDULER_FORMS": json.dumps(forms), "CFG_SCHEDULER_TYPES": json.dumps(catalog),
            "CFG_CALENDAR_MAP": json.dumps(cmap)}


def embed(base, cid, form_id, legacy=False):
    """The form's own page, and the website code: an iframe of that page (Dec 2: one code for every site,
    Lovable included). The screen's height: the form scrolls inside it, its band and bottom bar staying put.
    legacy: an Open Dental clinic's Form 1, whose page has no form name (it opens the first form)."""
    root = f"{base.rstrip('/')}/c/{cid}/scheduler"
    link = root if legacy else f"{root}?form={form_id}"
    return {"link": link, "code": f'<iframe src="{link}" title="Book an appointment" '
                                  f'style="width:100%;height:100vh;border:0" loading="lazy"></iframe>'}
