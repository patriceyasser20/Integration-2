"""The dashboard's pages (phase 1: Profound logins only, read-only).

    /dashboard/                         -> Overview (Profound only) or the first clinic
    /dashboard/overview                 every clinic's status            everyone (a clinic: its own only)
    /dashboard/<system>/                one system's clinics             oryx | opendental     Profound only
    /dashboard/<system>/<clinic>        Results: marketing wins + treatment value by month    Profound only
    /dashboard/<system>/<clinic>/config the clinic's settings for that system (read-only)   Profound admin
    /dashboard/users                    accounts + audit log             Profound admin
    /dashboard/login, /logout, /password

Mount it on any Flask app:  from dashboard import register; register(app)
"""
import hmac
import json
import re
import os
import secrets
import sys
import threading
import time
from datetime import datetime, timedelta
from functools import wraps

from flask import (Blueprint, Flask, Response, abort, flash, jsonify, make_response, redirect, render_template, request, send_from_directory, session,
                   url_for)

from . import booking, booking_forms, calendars, output_view, clinics, comments, contacts_scan, golive, keylinks, odkey, store

IDLE_MINUTES = int(os.environ.get("DASHBOARD_IDLE_MINUTES", "30"))
bp = Blueprint("dashboard", __name__, url_prefix="/dashboard", template_folder="templates",
               static_folder="static", static_url_path="/static")

# who may open which screen (phase 1: only Profound roles can sign in at all)
SCREENS = {
    "overview": set(store.ROLES),                                 # clinic users: their own clinic only (phase 2)
    "results": store.PROFOUND,                                    # instructor: the clinic numbers are Profound-only
    "numbers": set(store.ROLES),                                  # Nov 28: the clinic's own production and marketing
    "pipeline": set(store.ROLES),                                 # proposal: everyone (their own clinic)
    "appointments": set(store.ROLES),
    "contacts": set(store.ROLES),                                 # proposal: everyone (their own clinic); names as Problems                             # proposal: everyone (their own clinic), counts only
    "problems": store.PROFOUND | {"clinic_admin", "clinic_viewer"},   # the front desk (viewer) fixes them (Nov 16)
    "names": {"profound_admin", "clinic_admin", "clinic_viewer"},     # patient names on the Problems screen
    "config": {"profound_admin", "clinic_admin"},                 # settings: not for staff / viewers
    "booking": {"profound_admin", "clinic_admin"},
    "bookings": set(store.ROLES),                                 # booking-only clinics: the online bookings list                # online booking: hours, visit types (Open Dental)
    "users": {"profound_admin"},
    "team": {"clinic_admin"},                                     # proposal: a clinic admin invites their own staff
    "connect": {"profound_admin"},                                # phase 3: connect / disconnect a clinic's GHL
    "activity": store.PROFOUND,                                   # proposal: what the sync did, without patient details
    "activity_full": {"profound_admin"},                          # the full lines (may hold patient names; audited)
}
PHASE1_ROLES = store.PROFOUND
SYNCED_SCREENS = {"contacts"}   # pages about synced patients: not for ghl_only (its Overview is read from GHL, Dec 4)


def clinic_access_open():
    """Phase 2: clinic accounts may sign in once DASHBOARD_CLINIC_ACCESS=1 is set on the server (after the clinics'
    privacy approval). Until then only Profound accounts sign in (and Profound can still preview a clinic)."""
    return os.environ.get("DASHBOARD_CLINIC_ACCESS", "").strip() == "1"


def signin_roles():
    return PHASE1_ROLES | (set(CLINIC_ROLES) if clinic_access_open() else set())


def current_user():
    email = session.get("email")
    if not email:
        return None
    u = store.get_user(email)
    if not u or u.get("disabled"):
        session.clear()
        return None
    u = dict(u, email=email)
    va = session.get("view_as")
    if va and u["role"] == "profound_admin" and va.get("role") in CLINIC_ROLES:
        # "View as a clinic": a Profound admin sees exactly what that clinic account would see (nothing is changed)
        return dict(u, role=va["role"], clinic=va.get("clinic"), preview=True, real_role=u["role"])
    return u


CLINIC_ROLES = ("clinic_admin", "clinic_viewer")


def can(screen, user=None):
    user = user or current_user()
    return bool(user) and user["role"] in SCREENS.get(screen, set())


def needs(screen=None):
    def deco(fn):
        @wraps(fn)
        def inner(*a, **kw):
            u = current_user()
            if not u:
                return redirect(url_for("dashboard.login", next=request.path))
            if u.get("must_change") and request.endpoint != "dashboard.password":
                return redirect(url_for("dashboard.password"))
            if u["role"] not in signin_roles() and not u.get("preview"):
                return render_template("message.html", title="Not open yet",
                                       text="Clinic access isn't open yet. Profound will tell you when it is."), 403
            if (u["role"] in CLINIC_ROLES and request.endpoint != "dashboard.password"
                    and not visible(u, clinics.all_clinics())):
                # their clinic was removed from this server (or never existed): say so instead of an empty page
                return render_template("message.html", title="No clinic linked",
                                       text="This account belongs to a clinic that isn't on the dashboard any more. "
                                            "Ask a Profound admin to link your account to your clinic."), 403
            screens = screen if isinstance(screen, tuple) else ((screen,) if screen else ())
            if screens and not any(can(x, u) for x in screens):   # a tuple: any one of them (the Overview page)
                abort(403)
            if any(x in SYNCED_SCREENS for x in screens) and kw.get("system") == "ghl_only":
                abort(404)   # a booking-only clinic has no practice system: nothing synced to show there
            return fn(*a, **kw)
        return inner
    return deco


@bp.before_request
def _session_rules():
    # sign out after inactivity; one CSRF token per session
    if session.get("email"):
        last = session.get("last", 0)
        if time.time() - last > IDLE_MINUTES * 60:
            store.audit(session.get("email"), "signed out (inactive)")
            session.clear()
            flash("You were signed out after a while without activity.")
        elif request.endpoint != "dashboard.activity_new" and request.args.get("details") != "status":   # a page asking by itself isn't activity
            session["last"] = time.time()
    session.setdefault("csrf", secrets.token_urlsafe(24))
    if request.method == "POST" and request.form.get("csrf") != session.get("csrf"):
        # a form from a page left open too long (Dec 3: a proper page, not "Bad Request"); nothing was saved
        if not session.get("email"):   # signed out meanwhile: sign in (a key link: its own page) and try again
            flash("Nothing was saved: the page had expired. Please try again.")
            return redirect(request.path if request.path.startswith("/dashboard/key/") else url_for("dashboard.login"))
        abort(400, description="expired")


# (Dec 10) the dashboard's own files carry a fingerprint of their content (?v=...): the browser keeps them for a
# year instead of downloading the fonts and scripts again on every page; a changed file gets a new address
_FINGERPRINTS = {}


def _fingerprint_of(data):
    import hashlib
    return hashlib.sha256(data).hexdigest()[:10]


def _static_fingerprint(filename):
    path = os.path.join(bp.static_folder, filename)
    try:
        st = os.stat(path)
    except OSError:
        return None
    hit = _FINGERPRINTS.get(filename)
    if hit and hit[0] == (st.st_mtime, st.st_size):
        return hit[1]
    with open(path, "rb") as f:
        fp = _fingerprint_of(f.read())
    _FINGERPRINTS[filename] = ((st.st_mtime, st.st_size), fp)
    return fp


@bp.url_defaults
def _static_version(endpoint, values):
    if endpoint == "dashboard.static" and "v" not in values and values.get("filename"):
        fp = _static_fingerprint(values["filename"])
        if fp:
            values["v"] = fp


@bp.after_request
def _headers(resp):
    dl = request.form.get("dl", "") if request.method == "POST" else ""   # Dec 27: tells the page its file has come (ux.js)
    if dl.isdigit() and len(dl) <= 20 and "attachment" in resp.headers.get("Content-Disposition", ""):
        resp.set_cookie("dl", dl, max_age=120, path="/", samesite="Lax", secure=request.is_secure)
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers.setdefault("Referrer-Policy", "same-origin")      # the key guide page sets no-referrer itself
    if (request.endpoint == "dashboard.static" and request.args.get("v") and resp.status_code == 200
            and request.args["v"] == _static_fingerprint(request.view_args.get("filename", ""))):
        resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"   # (Dec 10) fingerprinted: never stale
    elif request.endpoint != "dashboard.logo":   # a clinic's logo may be cached (it's public; a new upload = a new name)
        resp.headers["Cache-Control"] = "no-store"
    resp.headers["Content-Security-Policy"] = ("default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                               "img-src 'self' data:; frame-ancestors 'none'")
    return resp


def _added_here(cid):
    """True for a clinic added from the dashboard (it has a Setup tab)."""
    try:
        return bool(_registry().get(cid))
    except Exception:
        return False


from . import ui as _ui  # noqa: E402
_ui.register(bp)


def _move_pending(cid):
    """True while a Render clinic can be moved, or a moved one still has lines on Render (the move page applies)."""
    try:
        import clinic_move
        reg = _registry()
        e = reg.get(cid) if reg.available() else None
        if not e:
            return cid in __import__("launcher").clinic_ids(os.environ)
        if not e.get("moved_from_render"):
            return False
        left = clinic_move.leftovers(cid, os.environ)
        return bool(left["file"] or left["variables"])
    except Exception:
        return False


def _booking_only_home(u, cid):
    """Where a booking-only clinic opens: the first of its tabs this person can see (the Overview (Dec 4), Online
    booking, Bookings, Pipeline: Setup is never the first one, Online booking always comes before it)."""
    if any(can(x, u) for x in ("results", "numbers", "appointments")):
        return url_for("dashboard.clinic", system="ghl_only", cid=cid)
    if can("booking", u) and _added_here(cid):
        return url_for("dashboard.booking_page", system="ghl_only", cid=cid)
    if can("bookings", u):
        return url_for("dashboard.bookings_page", system="ghl_only", cid=cid)
    return url_for("dashboard.pipeline", system="ghl_only", cid=cid)


@bp.app_context_processor
def _ctx():
    if not request.blueprint == "dashboard":
        return {}
    u = current_user()
    nav = {}
    if u and (u["role"] in signin_roles() or u.get("preview")) and not u.get("must_change"):
        for key in clinics.SYSTEMS:
            cs = visible(u, clinics.by_system(key))
            if cs:
                nav[key] = cs
        other = visible(u, [c for c in clinics.all_clinics() if c["system_key"] not in clinics.SYSTEMS])
        if other:
            nav["unknown"] = other
    ids = [c["id"] for cs in nav.values() for c in cs]   # (Dec 4) the clinics open in the side menu, with their sections:
    here = (request.view_args or {}).get("cid")            # the one you're on, or the only one; in clinic accounts only
    side_open = {x for x in ids if x == here or len(ids) == 1} if u and u["role"] not in store.PROFOUND else set()
    return {"user": u, "roles": store.ROLES, "can": lambda s: can(s, u), "nav": nav, "added_here": _added_here, "has_login": _has_login,
            "side_open": side_open, "takes_codes": clinics.takes_codes,
            "first_tab": lambda cid: _booking_only_home(u, cid),
            "move_pending": _move_pending,
            "tz_choices": booking.tz_choices,   # Dec 16: Booking rules' Time zone picker
            "clinic_running": lambda cid: _registry().running(cid),   # Dec 6: the Stop button in the clinic's tab row
            "systems": dict(clinics.SYSTEMS, unknown="Not recognised"), "csrf": session.get("csrf", "")}


# ── sign in / out ───────────────────────────────────────────────────────────────────────────────────────────────

@bp.route("/login", methods=["GET", "POST"])
def login():
    return _sign_in()


@bp.route("/login/<cid>", methods=["GET", "POST"])
def clinic_login(cid):
    """The clinic's own sign-in page (its name on it); afterwards the Overview, like every sign-in."""
    if cid not in clinics.clinic_ids():
        abort(404)
    return _sign_in(clinics.info(cid))


def _sign_in(clinic=None):
    if request.method == "POST":
        email = request.form.get("email", "")
        u, why = store.check_login(email, request.form.get("password", ""))
        if not u:
            store.audit(store.norm_email(email), "sign-in failed", why)
            msg = ("Too many wrong passwords. Try again in a few minutes." if why == "locked"
                   else "Wrong email or password.")
            return render_template("login.html", error=msg, email=email, clinic=clinic), 401
        csrf = session.get("csrf")
        session.clear()
        session.update(email=u["email"], last=time.time(), csrf=csrf or secrets.token_urlsafe(24))
        store.audit(u["email"], "signed in", clinic["id"] if clinic else "")
        nxt = request.args.get("next") or ""
        if not nxt.startswith("/dashboard") or nxt.startswith("//"):
            nxt = url_for("dashboard.home")
        return redirect(url_for("dashboard.password") if u.get("must_change") else nxt)
    return render_template("login.html", clinic=clinic)


@bp.route("/logout", methods=["POST"])
def logout():
    store.audit(session.get("email"), "signed out")
    session.clear()
    return redirect(url_for("dashboard.login"))


@bp.route("/password", methods=["GET", "POST"])
@needs()
def password():
    u = current_user()
    error = None
    if request.method == "POST":
        new, again = request.form.get("new", ""), request.form.get("again", "")
        try:
            if new != again:
                raise ValueError("the two new passwords don't match")
            store.change_password(u["email"], request.form.get("old", ""), new)
            store.audit(u["email"], "changed their password")
            flash("Password changed.")
            return redirect(url_for("dashboard.home"))
        except ValueError as e:
            error = str(e)[:1].upper() + str(e)[1:] + "."
    return render_template("password.html", error=error, first=u.get("must_change"), minimum=store.MIN_PASSWORD)


@bp.route("/email", methods=["GET", "POST"])
@needs()
def change_email():
    """Change the email you sign in with (Dec 2): needs your password; the session carries on under the new email."""
    u = current_user()
    error, new_email = None, ""
    if request.method == "POST":
        new_email = request.form.get("new_email", "").strip()
        try:
            if u.get("preview"):
                raise ValueError("not while viewing as a clinic")
            moved = store.change_email(session["email"], new_email, request.form.get("password", ""))
            store.audit(moved, "changed their email", f"from {store.norm_email(session['email'])}")
            session["email"] = moved
            flash("Email changed. Sign in with the new one from now on.")
            return redirect(url_for("dashboard.home"))
        except ValueError as e:
            error = str(e)[:1].upper() + str(e)[1:] + "."
    return render_template("email.html", error=error, new_email=new_email)


# ── screens ─────────────────────────────────────────────────────────────────────────────────────────────────────

@bp.route("/")
@needs()
def home():
    if can("overview"):
        return redirect(url_for("dashboard.overview"))
    for c in visible(current_user(), clinics.all_clinics()):
        return redirect(url_for("dashboard.clinic", system=c["system_key"], cid=c["id"]))
    return render_template("message.html", title="No clinics", text="No clinic is set up on this server yet.")


@bp.route("/overview")
@needs("overview")
def overview():
    rows = []
    for c in visible(current_user(), clinics.all_clinics()):
        rows.append({"c": c, "o": clinics.overview(c["id"], start=clinics.setting(c, "INTEGRATION_START"))})
    groups = []
    for key, label in list(clinics.SYSTEMS.items()) + [("unknown", "Not recognised")]:
        g = [r for r in rows if r["c"]["system_key"] == key]
        if g:
            groups.append({"key": key, "label": label, "rows": g})
    os_ = [r["o"] for r in rows]
    synced = [r["o"] for r in rows if r["c"]["system_key"] != "ghl_only"]   # (Dec 6) booking-only rows show "-"
    total = {"contacts": sum(o["contacts"] for o in synced),
             "leads": sum(o["leads"] or 0 for o in os_) if any(o["leads"] is not None for o in os_) else None,
             "appointments": sum(o["appointments"] for o in synced),
             "problems": sum(o["problems"] for o in os_), "failing": sum(o["failing"] for o in os_),
             "unhealthy": [r for r in rows if r["o"]["health"] in ("amber", "red")]}
    notes = []
    if current_user()["role"] in store.PROFOUND:   # the clinics' comments on their forms, until marked done (Dec 3)
        by_id = {r["c"]["id"]: r["c"] for r in rows}
        for x in comments.open_all():
            cl = by_id.get(x["cid"])
            if cl:
                notes.append(dict(x, clinic=cl["name"], link=(url_for("dashboard.booking_page", system=cl["system_key"],
                                                                      cid=cl["id"]) + f"#form-{x['form']}")
                                  if can("booking") else ""))
    return render_template("overview.html", groups=groups, total=total, notes=notes)


def visible(user, cs):
    """A clinic user only ever sees their own clinic (phase 2); Profound sees every clinic."""
    if user["role"] in store.PROFOUND:
        return cs
    return [c for c in cs if c["id"] == user.get("clinic")]


def _clinic_or_404(system, cid):
    u = current_user()
    if cid not in clinics.clinic_ids() or (u["role"] not in store.PROFOUND and u.get("clinic") != cid):
        abort(404)
    c = clinics.info(cid)
    if c["system_key"] != system:
        abort(404)
    return c


@bp.route("/feed/<cid>")
def report_feed(cid):
    """Read-only JSON for Profound's agency dashboard (dashboard/feed.py): production, marketing results, appointment
    counts. No sign-in: a key per clinic in the Authorization header. Off (404) unless the clinic's key is set."""
    from . import feed
    cid = cid.lower()
    if cid not in clinics.clinic_ids():
        abort(404)
    ok = feed.allowed(cid, request.headers.get("Authorization", ""))
    if ok is None:
        abort(404)
    if not ok:
        abort(403)
    resp = jsonify(feed.payload(cid))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/<system>/")
@needs("results")   # every clinic of one system side by side: Profound only
def section(system):
    if (system not in clinics.SYSTEMS and system != "unknown") or system == "ghl_only":   # (booking-only: per clinic)
        abort(404)
    cs = clinics.by_system(system)
    rows = [{"c": c, "r": clinics.results(c["id"], c.get("value_mode", "fees"), start=clinics.setting(c, "INTEGRATION_START"))} for c in cs]
    return render_template("section.html", system=system, label=clinics.SYSTEMS.get(system, "Not recognised"),
                           rows=rows)


NUMBERS_ARGS = ("range", "from", "to", "by")   # the Numbers section's choices (Appointments' is "src")


@bp.route("/<system>/<cid>")
@needs(("results", "numbers", "appointments"))
def clinic(system, cid):
    """A clinic's Overview (Dec 2): Results, Numbers and Appointments on one page, each section for those who may see
    it; the Overview menu jumps to a section (#results, #numbers, #appointments)."""
    c = _clinic_or_404(system, cid)
    out = {"c": c, "tab": "overview", "r": None, "n": None, "a": None, "ghl": None,
           "keep_num": {k: request.args[k] for k in NUMBERS_ARGS if request.args.get(k)},
           "keep_src": request.args.getlist("src")}
    start = clinics.setting(c, "INTEGRATION_START")
    if c.get("system_key") == "ghl_only":   # no practice system: the Overview is read from its GHL (Dec 4)
        return _ghl_overview_page(c, cid, out, start)
    if can("results"):
        out["r"] = clinics.results(cid, c.get("value_mode", "fees"), start=start)
    if can("numbers"):
        frm, to, choice = clinics.date_range(request.args.get("range", ""), request.args.get("from", ""),
                                             request.args.get("to", ""), start, clinics.clinic_today(cid))
        out["n"] = clinics.numbers(cid, c.get("value_mode", "fees"), start=start, frm=frm, to=to,
                                   group=request.args.get("by", "month"))
        out.update(choice=choice, ranges=clinics.RANGES, groups=clinics.GROUPS)
    if can("appointments"):
        out.update(_appointments_view(cid))
    store.audit(current_user()["email"], "opened overview", cid)
    return render_template("clinic_overview.html", **out)


def _ghl_sources(c, cid):
    """(location, booking calendars, pipeline) of a booking-only clinic, for reading its GHL."""
    sets = dict((_registry().get(cid) or {}).get("settings") or {})
    cals = [x["ghl_calendar_id"] for fm in booking_forms.load(sets) for x in booking_forms.calendars_of(fm)]
    try:
        cals += [x.get("ghl_calendar_id") for x in json.loads(sets.get("CFG_CALENDAR_MAP") or "[]") if isinstance(x, dict)]
    except ValueError:
        pass
    pipe = clinics.setting(c, "GHL_PIPELINE_ID") or sets.get("CFG_GHL_PIPELINE_ID") or sets.get("GHL_PIPELINE_ID") or ""
    return _ghl_status(cid).get("location_id"), [x for x in dict.fromkeys(cals) if x], pipe


def _ghl_overview_page(c, cid, out, start):
    """A booking-only clinic's Overview, counted from its GHL snapshot; read again in the background when it's over an
    hour old (not from a preview: nothing is started there)."""
    from . import ghl_overview
    snap = ghl_overview.load(cid)
    if ghl_overview.stale(snap) and snap.get("state") != "running" and not current_user().get("preview"):
        loc, cals, pipe = _ghl_sources(c, cid)
        if loc:
            ghl_overview.refresh(cid, current_user()["email"], loc, cals, pipe, start)
            snap = ghl_overview.load(cid)
    out["ghl"] = {k: snap.get(k) for k in ("state", "at", "error")}
    if can("results"):
        out["r"] = ghl_overview.results(cid, start)
    if can("numbers"):
        frm, to, choice = clinics.date_range(request.args.get("range", ""), request.args.get("from", ""),
                                             request.args.get("to", ""), start, clinics.clinic_today(cid))
        out["n"] = ghl_overview.numbers(cid, start, frm=frm, to=to, group=request.args.get("by", "month"))
        out.update(choice=choice, ranges=clinics.RANGES, groups=clinics.GROUPS)
    if can("appointments"):
        out.update(_appointments_view(cid, ghl_overview.appointments(cid)))
    store.audit(current_user()["email"], "opened overview", cid)
    return render_template("clinic_overview.html", **out)


@bp.route("/<system>/<cid>/overview/ghl", methods=["POST"])
@needs(("results", "numbers", "appointments"))
def ghl_overview_refresh(system, cid):
    """'Update from GHL' on a booking-only clinic's Overview."""
    from . import ghl_overview
    c = _clinic_or_404(system, cid)
    if system != "ghl_only":
        abort(404)
    me = current_user()
    loc, cals, pipe = _ghl_sources(c, cid)
    why = ("this is a preview of a clinic account: nothing is started" if me.get("preview") else
           "this clinic isn't connected to Profound's GHL app" if not loc else
           ghl_overview.refresh(cid, me["email"], loc, cals, pipe, clinics.setting(c, "INTEGRATION_START")))
    store.audit(me["email"], "read the overview from GHL" if not why else "overview not read", cid)
    if why:
        flash(f"Not started: {why}.")
    return redirect(url_for("dashboard.clinic", system=system, cid=cid))


@bp.route("/<system>/<cid>/numbers")
@needs("numbers")
def numbers(system, cid):
    """The Numbers part of the Overview page (its old address, with its choices)."""
    _clinic_or_404(system, cid)
    return redirect(url_for("dashboard.clinic", system=system, cid=cid, **request.args.to_dict(flat=False))
                    + "#numbers")


@bp.route("/<system>/<cid>/pipeline")
@needs("pipeline")
def pipeline(system, cid):
    c = _clinic_or_404(system, cid)
    p = clinics.pipeline(cid, status=request.args.get("status", "all"), hide_empty=request.args.get("hide") == "1")
    return render_template("pipeline.html", c=c, p=p, tab="pipeline")


@bp.route("/<system>/<cid>/bookings")
@needs("bookings")
def bookings_page(system, cid):
    """Booking-only clinics: the bookings made on the online form (names only for the roles that see names)."""
    if system != "ghl_only":
        abort(404)
    c = _clinic_or_404(system, cid)
    store.audit(current_user()["email"], "opened bookings", cid)
    return render_template("bookings.html", c=c, b=clinics.bookings(cid), names=can("names"), tab="bookings")


@bp.route("/<system>/<cid>/appointments")
@needs("appointments")
def appointments(system, cid):
    """The Appointments part of the Overview page (its old address, with its choices)."""
    _clinic_or_404(system, cid)
    return redirect(url_for("dashboard.clinic", system=system, cid=cid, **request.args.to_dict(flat=False))
                    + "#appointments")


def _appointments_view(cid, a=None):
    """The Appointments section: the weeks, their sources and the source filter ("src", none = every source).
    a: the weeks already counted (a booking-only clinic's, from its GHL)."""
    from . import sources
    a = a if a is not None else clinics.appointments(cid)
    picked = [k for k in request.args.getlist("src") if sources.is_group(k)]      # the filter (none = every source)
    shown = [k for k in a["cats"] if not picked or k in picked]
    a["shown_total"] = sum(a["by_total"].get(k, 0) for k in shown)
    for w in a["weeks"]:
        w["shown"] = sum(w["by"].get(k, 0) for k in shown)
    a["shown_peak"] = max([w["shown"] for w in a["weeks"]] + [1])
    colors = {k: sources.color(k) for k in set(a["cats"]) | {cat for cat, _r, _n in a["raw"]}}
    return {"a": a, "colors": colors, "picked": picked, "shown": shown}


@bp.route("/<system>/<cid>/appointments/sources", methods=["POST"])
@needs("appointments")
def appointments_sources(system, cid):
    _clinic_or_404(system, cid)
    from . import sources
    me = current_user()
    why = "this is a preview of a clinic account: nothing is started" if me.get("preview") else sources.refresh(cid, me["email"])
    store.audit(me["email"], "read contact sources from GHL" if not why else "sources not read", cid)
    if why:
        flash(f"Not started: {why}.")
    return redirect(url_for("dashboard.clinic", system=system, cid=cid) + "#appointments")


@bp.route("/<system>/<cid>/import", methods=["GET", "POST"])
@needs("connect")
def import_past(system, cid):
    """Import past appointments for an Open Dental clinic set up on Render (Welland, Aroma): the same three steps
    as a dashboard clinic's Setup page (dry run, 3 patients, everyone), the same program, the clinic's own dates."""
    import re as _re
    c = _clinic_or_404(system, cid)
    if _added_here(cid) or c.get("system_key") != "opendental":
        abort(404)                                     # dashboard clinics do this on their Setup page
    note, error = None, None
    if request.method == "POST":
        mode = request.form.get("mode", "dry")
        frm, to = request.form.get("from", "").strip(), request.form.get("to", "").strip()
        if mode not in ("dry", "three", "all"):
            abort(400)
        if not (_re.fullmatch(r"\d{4}-\d{2}-\d{2}", frm) and _re.fullmatch(r"\d{4}-\d{2}-\d{2}", to)) or frm > to:
            error = "Pick a From date before the To date."
        elif mode in ("three", "all") and not golive.dry_run_matches(cid, frm, to):
            error = "Run the dry run for these exact dates first, and read its result."
        elif mode == "all" and not golive.three_done(cid, frm, to):
            error = "Apply to 3 patients first (same dates), and check them in GHL."
        else:
            args = ["--from", frm, "--to", to]
            if mode in ("three", "all"):
                args += ["--apply"] + (["--limit", "3"] if mode == "three" else [])
            why = golive.start_job(cid, "import", args, current_user()["email"])
            what = {"dry": "import dry run", "three": "import applied to 3 patients", "all": "import applied to all"}[mode]
            store.audit(current_user()["email"], what if not why else "import not started", f"{cid} {frm}..{to}")
            if why:
                error = f"Not started: {why}."
            else:
                return redirect(url_for("dashboard.import_past", system=system, cid=cid, started=mode))
    if request.args.get("started"):
        note = "Started. This page refreshes by itself until it's done."
    return render_template("import_past.html", c=c, tab="import", note=note, error=error,
                           gl=golive.load(cid), gl_job=golive.job(cid), gl_output=golive.output(cid),
                           gl_view=output_view.view(golive.job(cid), golive.output(cid)),
                           today=clinics.clinic_today(cid).isoformat(),
                           year_ago=(clinics.clinic_today(cid) - timedelta(days=365)).isoformat())


@bp.route("/<system>/<cid>/activity")
@needs("activity")
def activity_page(system, cid):
    c = _clinic_or_404(system, cid)
    from . import activity
    search = (request.args.get("q") or "").strip()[:100]
    show = request.args.get("show") if request.args.get("show") in ("errors", "synced", "all") else "all"
    full = request.args.get("full") == "1" and can("activity_full")
    offset = activity.size(cid)                       # read before the lines, so nothing falls in between
    events = _activity_events(activity.lines(cid, 400, search), full, show)
    if full:
        store.audit(current_user()["email"], "opened activity log (full lines)", f"{cid} {search}"[:200])
    counts = {"errors": sum(1 for e in events if e["kind"] == "error")} if show == "all" else {}
    return render_template("activity.html", c=c, events=events, q=search, full=full, show=show, tab="activity",
                           offset=offset, counts=counts)


def _activity_events(rows, full, show="all"):
    """Log lines -> friendly events (newest first as given), hidden / redacted like before, filtered by the chip."""
    from . import activity
    words = None if full else activity.vocab()
    out = []
    for r in rows:
        ev = activity.event(r)                      # classified on the line as written (its own clock)
        if not activity.keep(ev, show):
            continue
        raw = r if full else activity.redact(r, words)
        ev["raw"] = activity.local(raw)
        out.append(ev)
    return out


@bp.route("/activity")
@needs("users")
def activity_all():
    """The Activity log in the sidebar (Dec 2): the dashboard's audit log (who did what), by the clinics' days,
    person and words. Admins only, as the audit log was on the Accounts page."""
    from zoneinfo import ZoneInfo
    tz = ZoneInfo(os.environ.get("DASHBOARD_TIMEZONE") or os.environ.get("GHL_TIMEZONE") or "America/Toronto")
    today = datetime.now(tz).strftime("%Y-%m-%d")
    d1, d2 = (request.args.get("from") or today)[:10], (request.args.get("to") or today)[:10]
    who = (request.args.get("who") or "").strip()[:200]
    q = (request.args.get("q") or "").strip()[:100]
    error, rows, limit = None, [], 2000
    try:
        a = datetime.strptime(d1, "%Y-%m-%d").replace(tzinfo=tz)
        b = datetime.strptime(d2, "%Y-%m-%d").replace(tzinfo=tz)
        if a > b:
            raise ValueError
        rows = store.audit_between(a.timestamp(), (b.timestamp() + 86400), q=q, who=who)
    except ValueError:
        error = "Pick a From date on or before the To date."
    for e in rows:
        e["when"] = datetime.fromtimestamp(e["t"], tz).strftime("%b %d, %I:%M %p").replace(" 0", " ")
    people = sorted({e.get("who") for e in store.audit_between(0, time.time() + 86400) if e.get("who") not in (None, "-")})
    return render_template("activity_all.html", rows=rows[:limit], capped=len(rows) > limit, limit=limit, d1=d1, d2=d2,
                           today=today, who=who, q=q, people=people, error=error)


@bp.route("/<system>/<cid>/activity/new")
@needs("activity")
def activity_new(system, cid):
    """The live log: events added since `after` (a position in the clinic's log), newest first. Same hiding, search
    and filter as the page; full lines only for the roles that may see them (opening them was audited by the page)."""
    _clinic_or_404(system, cid)
    from . import activity
    search = (request.args.get("q") or "").strip()[:100].lower()
    show = request.args.get("show") if request.args.get("show") in ("errors", "synced", "all") else "all"
    full = request.args.get("full") == "1" and can("activity_full")
    try:
        after = int(request.args.get("after", "0"))
    except ValueError:
        after = 0
    rows, pos, reset = activity.since(cid, after)
    if reset:
        pos = activity.size(cid)
        rows = activity.lines(cid, 400)[::-1]
    if search:
        rows = [r for r in rows if search in r.lower()]
    events = _activity_events(rows[::-1], full, show)
    return jsonify(events=[{k: e[k] for k in ("kind", "icon", "title", "at", "raw")} for e in events],
                   after=pos, reset=reset)


@bp.route("/<system>/<cid>/contacts")
@needs("contacts")
def contacts_page(system, cid):
    c = _clinic_or_404(system, cid)
    names = can("names")
    scan = contacts_scan.load(cid)
    k = clinics.contacts(cid, scan, names=names)
    if names and k.get("families"):
        store.audit(current_user()["email"], "opened contacts (names shown)", cid)
    return render_template("contacts.html", c=c, k=k, names=names, missing=scan, tab="contacts",
                           window=contacts_scan.default_window())


@bp.route("/<system>/<cid>/problems")
@needs("problems")
def problems(system, cid):
    c = _clinic_or_404(system, cid)
    names = can("names")
    rows = clinics.problems(cid, names=names)
    # every look at patient-level data is recorded (proposal: privacy)
    store.audit(current_user()["email"], "opened problems" + (" (names shown)" if names else ""), cid)
    return render_template("problems.html", c=c, rows=rows, names=names, kinds=clinics.PROBLEM_KINDS,
                           tech=current_user()["role"] in store.PROFOUND,   # raw details: never for a clinic
                           tab="problems", missing=contacts_scan.load(cid), window=contacts_scan.default_window())


@bp.route("/<system>/<cid>/problems/resolve", methods=["POST"])
@needs("problems")
def problems_resolve(system, cid):
    """Hides a problem someone fixed until the sync sees it again."""
    _clinic_or_404(system, cid)
    if current_user().get("preview"):
        abort(403)
    key, last = request.form.get("key", ""), request.form.get("last", "")
    if key and key in clinics._load(cid, "problems.json"):
        clinics.mark_resolved(cid, key, last)
        store.audit(current_user()["email"], "marked a problem resolved", f"{cid} {key}"[:200])
        flash("Marked resolved. It comes back if the sync runs into it again.")
    return redirect(url_for("dashboard.problems", system=system, cid=cid))


@bp.route("/<system>/<cid>/problems/scan", methods=["POST"])
@needs("problems")
def problems_scan(system, cid):
    """Looks for the clinic's active patients with no phone and no email (read-only, in the background)."""
    _clinic_or_404(system, cid)
    me = current_user()
    import re as _re
    from datetime import date as _date
    frm, to = request.form.get("from", "").strip(), request.form.get("to", "").strip()
    why = ""
    if not (_re.fullmatch(r"\d{4}-\d{2}-\d{2}", frm) and _re.fullmatch(r"\d{4}-\d{2}-\d{2}", to)) or frm > to:
        why = "pick a From date before the To date"
    elif (_date.fromisoformat(to) - _date.fromisoformat(frm)).days > 3660:
        why = "the window can be at most 10 years"
    if me.get("preview"):
        why = "this is a preview of a clinic account: nothing is started"
    why = why or contacts_scan.start(cid, me["email"], frm, to)
    store.audit(me["email"], "scanned for patients without phone or email" if not why else "scan not started", cid)
    if why:
        flash(f"Not started: {why}.")
    back = "dashboard.contacts_page" if request.form.get("back") == "contacts" and can("contacts") else "dashboard.problems"
    return redirect(url_for(back, system=system, cid=cid))


@bp.route("/<system>/<cid>/config")
@needs("config")
def config(system, cid):
    c = _clinic_or_404(system, cid)
    if request.args.get("refresh"):
        c = clinics.info(cid, fresh=True)
    store.audit(current_user()["email"], "opened configuration", cid)
    return render_template("config.html", c=c, groups=clinics.config_groups(c), tab="config",
                           ghl=_ghl_status(cid) if can("connect") else None, keys=_key_sources(cid))


def _key_sources(cid):
    """Profound admins, clinics set up on Render: where each key comes from (never its value)."""
    if not can("connect"):
        return None
    try:
        reg = _registry()
        if not reg.available() or reg.get(cid):
            return None                       # a clinic added from the dashboard keeps its keys there already
        return reg.key_sources(cid)
    except Exception:
        return None


@bp.route("/<system>/<cid>/keys/move", methods=["POST"])
@needs("connect")
def keys_move(system, cid):
    _clinic_or_404(system, cid)
    reg = _registry()
    if reg.get(cid):
        abort(404)
    names = reg.move_keys(cid, current_user()["email"])
    store.audit(current_user()["email"], "copied keys into the encrypted store", f"{cid}: {', '.join(names) or 'none'}")
    flash(f"Copied into the encrypted store: {', '.join(names)}. Now delete those lines from clinic_{cid}.json "
          f"(and any {reg._prefix(cid)}... Render variable of the same name), Save, then Manual Deploy."
          if names else "Nothing to copy: every key is already in the encrypted store.")
    return redirect(url_for("dashboard.config", system=system, cid=cid))


# ── The Profound Agent (Dec 15): its token and route made here and kept in Supabase, its agent.json, its status ──

def _agent_clinic(system, cid):
    c = _clinic_or_404(system, cid)
    if c["system_key"] not in ("opendental", "oryx"):
        abort(404)
    return c


def _agent_used(cid):
    """After a change: a dashboard clinic restarts now; a clinic set up on Render at its next restart."""
    if _registry().get(cid):
        done = _apply(cid)
        return "" if not done.startswith("NOT") else "It couldn't be applied yet: tell Profound's developer."
    return "It starts working after the server's next restart (Profound's developer does this)."


def agent_file(cid, base):
    """The agent.json for the clinic's computer: everything filled in but the read-only database user, which the setup
    makes there. It holds the clinic's token (its computer's password here) and no Open Dental key (Dec 22): only for a
    Profound admin, recorded."""
    reg = _registry()
    if reg.is_oryx(cid):                # Dec 30: the address the clinic opens Oryx at; it signs in there itself
        try:
            office = reg.oryx_address(reg.effective(cid, "ORYX_OFFICE"))
        except ValueError:
            raise ValueError("The clinic's Oryx address isn't complete: fill it in below first.")
        return {"server": base, "clinic": cid, "agent_token": reg.agent_token(cid), "pms": "oryx", "office": office}
    return {"server": base, "clinic": cid, "agent_token": reg.agent_token(cid),
            "database": {"host": "127.0.0.1", "port": 3306, "name": "opendental", "user": "", "password": ""},
            "watch_seconds": 5, "full_scan_seconds": 60, "days_back": 1,
            "days_ahead": 120, "workers": 4}


ORYX_FROM = "0.7.9"      # the first Profound program that knows Oryx


@bp.route("/<system>/<cid>/agent", methods=["GET", "POST"])
@needs("connect")
def agent_page(system, cid):
    c = _agent_clinic(system, cid)
    reg, oryx = _registry(), c["system_key"] == "oryx"
    note = error = None
    if request.method == "POST":
        if current_user().get("preview"):
            abort(403)
        action, who = request.form.get("action", ""), current_user()["email"]
        try:
            if action == "prepare":
                old_way = reg.agent_settings(cid)["token_from"] != "dashboard"
                if reg.prepare_agent(cid, who):
                    store.audit(who, "set up the clinic computer connection", cid)
                    note = ("Moved here. Profound's developer still removes the old setting on the server; nothing "
                            "changes for the clinic meanwhile." if old_way else
                            "Ready. Download the install files below for the clinic's computer.")
                    more = _agent_used(cid)
                    note += (" " + more) if more else ""
                else:
                    note = "This clinic is already set up."
            elif action == "route":
                route = request.form.get("route", "")
                st = clinics.agent_status(cid)
                if route not in reg.AGENT_ROUTES:
                    raise ValueError("Pick one of the choices.")
                if route == "agent" and not (st and st["online"]):
                    raise ValueError("The clinic's computer isn't connected yet. Install the program there first, "
                                     "or pick the last choice (it uses Open Dental's online service while the "
                                     "computer is off).")
                try:
                    reg.set_agent_route(cid, route, who)
                except ValueError:
                    raise ValueError("This can't be changed here yet: ask Profound's developer.")
                store.audit(who, "changed how the sync works with Open Dental", f"{cid}: {route}")
                more = _agent_used(cid)
                note = "Saved." + ((" " + more) if more else "")
            elif action == "new_token":
                if request.form.get("confirm", "").strip().lower() != cid:
                    raise ValueError(f"Type the clinic's code ({cid.upper()}) in the box first.")
                try:
                    reg.new_agent_token(cid, who)
                except ValueError:
                    raise ValueError("This can't be changed here yet: ask Profound's developer.")
                store.audit(who, "replaced the clinic computer's install file", cid)
                more = _agent_used(cid)
                note = ("Replaced. Download the new install files for the clinic's computer: it stops working until "
                        "it gets them." + ((" " + more) if more else ""))
            elif action == "office" and oryx:
                office = reg.oryx_address(request.form.get("office"))
                try:
                    reg.set_login(cid, "ORYX_OFFICE", office)
                except ValueError:
                    raise ValueError("This can't be changed here yet: ask Profound's developer.")
                store.audit(who, "changed the clinic's Oryx address", f"{cid}: {office}")
                more = _agent_used(cid)
                if reg.get(cid) and not reg.running(cid):
                    reg.connect(cid)                      # not started: its computers still call, and hear the new address
                note = "Saved. The clinic's computers take it over by themselves within a few minutes, or when they're on again." + ((" " + more) if more else "")
            elif action == "details":   # Dec 20: the computer sends its log lines and settings at its next report
                with open(os.path.join(clinics.data_dir(cid), "agent_details_wanted"), "w") as f:
                    f.write(str(time.time()))
                store.audit(who, "asked the clinic computer for its details", cid)
                note = "Asked. The clinic's computer sends them within a minute, if it's on."
            elif action == "details_file":
                try:
                    with open(os.path.join(clinics.data_dir(cid), "agent_details.json")) as f:
                        d = json.load(f)
                except (OSError, ValueError):
                    raise ValueError("No details have been received yet.")
                text = "\n".join([f"Clinic computer details, {clinics.local_time(d.get('at') or 0)} ({d.get('computer')})",
                                   ""] + [f"{k}: {v}" for k, v in (d.get("settings") or {}).items()]
                                  + ["", "Last lines of the program's log:"] + list(d.get("log") or []))
                store.audit(who, "downloaded the clinic computer's details", cid)
                return Response(text, mimetype="text/plain", headers={
                    "Content-Disposition": f"attachment; filename=Clinic computer details {cid.upper()}.txt",
                    "Cache-Control": "no-store"})
            elif action == "download":
                if not reg.agent_token(cid):
                    raise ValueError("Start the setup first.")
                # Dec 15: one zip with both files: the newest program (Clinic program page) and the install file
                import io
                import zipfile
                import agent_release
                rel_dir = agent_release.folder(clinics.DATA_ROOT)
                if not agent_release.info(rel_dir):
                    raise ValueError("The program isn't on the server yet: upload it first on the Clinic program "
                                     "page (Admin menu).")
                if oryx and agent_release.version_tuple(agent_release.info(rel_dir)["version"]) < agent_release.version_tuple(ORYX_FROM):
                    raise ValueError(f"The program on the server is too old for Oryx: upload version {ORYX_FROM} or newer first, on the "
                                     f"Clinic program page (Admin menu).")
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                    z.write(os.path.join(rel_dir, "ProfoundAgent.exe"), "ProfoundAgent.exe")
                    z.writestr("agent.json", json.dumps(agent_file(cid, golive.public_base(request)), indent=2))
                    guide = os.path.join(os.path.dirname(os.path.abspath(__file__)), "files", "How to install.pdf")
                    if os.path.exists(guide) and not oryx:         # (it shows Open Dental's steps) Dec 15: the clinic's one-page guide travels with the files
                        z.write(guide, "How to install.pdf")
                store.audit(who, "downloaded the clinic computer's install files (they hold the clinic's keys)", cid)
                return Response(buf.getvalue(), mimetype="application/zip", headers={
                    "Content-Disposition": f"attachment; filename=Profound setup {cid.upper()}.zip",
                    "Cache-Control": "no-store"})
            else:
                abort(400)
        except ValueError as e:
            error = str(e)
        clinics._cache.pop(cid, None)
    try:
        settings = reg.agent_settings(cid)
    except Exception as e:
        settings, error = None, error or "This page couldn't be loaded right now. Try again, or tell Profound's developer."
    st = clinics.agent_status(cid)
    details = None
    try:
        with open(os.path.join(clinics.data_dir(cid), "agent_details.json")) as f:
            details = json.load(f)
    except (OSError, ValueError):
        pass
    asked_at = None                         # Dec 20: when "Send details to Profound" was pressed (for the progress line)
    try:
        with open(os.path.join(clinics.data_dir(cid), "agent_details_wanted")) as f:
            asked_at = float(f.read().strip() or 0) or time.time()
    except (OSError, ValueError):
        pass
    if request.method == "GET" and request.args.get("details") == "status":   # the page asks while it waits
        return jsonify(waiting=asked_at is not None, asked_at=asked_at,
                       received_at=(details or {}).get("at"), online=bool(st and st["online"]),
                       computer=(st or {}).get("computer") or "")
    office = ""
    if oryx:
        try:
            office = reg.effective(cid, "ORYX_OFFICE") or ""
        except Exception:
            pass
    return render_template("agent.html", c=c, tab="agent", st=st, a=settings, oryx=oryx, office=office,
                           oryx_note=clinics.oryx_note(st) if oryx else "", computers=clinics.computers(st, _ago_seconds) if oryx else [],
                           routes=reg.AGENT_ROUTES, prefix=reg._prefix(cid), note=note, error=error,
                           ago=_ago_seconds, events=clinics.agent_events(cid), checks=clinics.sync_checks(cid, st) if st and st.get("health") else [],
                           reason=(clinics.offline_reason(cid, st) if st and not st["online"] and st["last_seen"]
                                   else ""), details=details,
                           details_when=clinics._clock(details["at"]) if details and details.get("at") else "",
                           details_wanted=asked_at is not None, asked_at=asked_at, now=time.time())


def _ago_seconds(ts):
    if not ts:
        return "never"
    s = max(0, int(time.time() - ts))
    if s < 90:
        return "just now"
    if s < 90 * 60:
        return f"{s // 60} min ago"
    if s < 36 * 3600:
        return f"{s // 3600} h ago"
    return f"{s // 86400} days ago"


# ── Online booking: the website booking form's hours, visit types and rules (Open Dental clinics) ───────────────

@bp.route("/<system>/<cid>/booking", methods=["GET", "POST"])
@needs("booking")
def booking_page(system, cid):
    c = _clinic_or_404(system, cid)
    booking_only = c.get("system_key") == "ghl_only" and _added_here(cid)
    oryx = c.get("system_key") == "oryx" and _added_here(cid)   # an Oryx clinic run from the dashboard (Dec 2)
    if c.get("system_key") != "opendental" and not booking_only and not oryx:
        return render_template("message.html", title="Online booking",
                               text="Online booking settings are for Open Dental and booking-only clinics."), 404
    me = current_user()
    cur, ch, chairs, reg, registered = _booking_state(c, cid)
    error = note = None
    paste = None
    if request.method == "POST" and me.get("preview"):
        error = "This is a preview of a clinic account: nothing is saved or sent."
    elif request.method == "POST":
        try:
            # (Dec 4) Booking alerts typed before this Save (or Enter) aren't lost: checked first, set below if changed
            alert_cals = _alert_calendars(c, cid, registered) if registered and me["role"] == "profound_admin" else []
            wanted, patient, why = _alert_inputs(alert_cals, request.form)
            if alert_cals and not why and not any(f"alerts_{x['ghl_calendar_id']}" in request.form for x in alert_cals):
                # (Dec 17) the alerts are set on each form's page now: the Setup Save keeps them as they are, and still
                # sets each calendar's GHL email for who sends (the workflow) when that wasn't done yet
                had = _alert_emails(cid)
                wanted = {x["ghl_calendar_id"]: had.get(x["ghl_calendar_id"]) or [] for x in alert_cals}
                patient = {k: True for k in wanted}
            bcc, why = (_bcc_inputs(alert_cals, request.form) if not why else ({}, why))
            team, why = (_profound_input(request.form) if not why and me["role"] == "profound_admin" else (None, why))
            if why:
                raise ValueError(why)
            wf_new = _workflow_input(request.form) if alert_cals else None   # Dec 11: the card's switch
            setup_plain, setup_name = None, None   # Dec 7: Setup's one Save also saves the name and the pipeline
            if _from_setup(cid, me):
                if request.form.get("setup_pipeline"):
                    setup_plain, _pname, why = _pipeline_values(cid, request.form)
                    if why:
                        raise ValueError(why)
                if "setup_name" in request.form:
                    setup_name = " ".join(request.form.get("setup_name", "").split())[:80]
                    if not setup_name:
                        raise ValueError("Type the clinic's name (Practice system)")
            forms_here = registered and c.get("system_key") in ("opendental", "oryx")   # services edited on its forms
            logo = _save_logo(cid, request.files.get("c_logo_file"))
            data = request.form
            if me["role"] not in store.PROFOUND:   # the GHL tracking ID is Profound's to set (Dec 3): never from a clinic
                data = request.form.copy()
                data.poplist("c_tracking")
            values = booking.parse(data, cur, {x["num"] for x in chairs},
                                   with_types=not booking_only and not forms_here, logo=logo)
        except ValueError as ex:
            error = str(ex)
        else:
            if registered:
                over = booking.overridden(cid)
                if setup_plain:
                    reg.update_settings(cid, setup_plain)
                    store.audit(me["email"], "set clinic pipeline", f"{cid}: {request.form.get('pipeline', '')}")
                if setup_name and setup_name != (reg.get(cid) or {}).get("name"):
                    reg.rename(cid, setup_name)
                    store.audit(me["email"], "renamed clinic", f"{cid}: {setup_name}")
                reg.update_settings(cid, booking.as_settings(values))
                clinics._cache.pop(cid, None)
                store.audit(me["email"], "saved online booking settings", cid)
                if "chairs_shown" in request.form:   # (Dec 17) the chairs are saved with the page's one Save
                    cerr = _save_chairs(c, cid, me)
                    if cerr:
                        error = ((error + " ") if error else "") + cerr
                if booking_only:   # the excluded hours are left out of the GHL calendars' hours too (Dec 2)
                    error = _ghl_calendar_hours(
                        cid, booking.minus_day_breaks(values["SCHEDULER_HOURS"], values.get("SCHEDULER_BREAKS")), me["email"])
                note = _saved(cid, f"Note: {', '.join(_ui.setting_label(o) for o in over)} is also set on Render, and "
                                   f"that one wins until it's removed there." if over else "")
                import booking_bcc
                _save_profound_skip(cid, request.form, me["email"])   # Dec 11: removed for this clinic only
                if team is not None and team != booking_bcc.profound_list():   # Dec 7: set once for every clinic
                    booking_bcc.save_profound_list(team)
                    store.audit(me["email"], "set the Profound team's booking BCC", f"{len(team)} email(s)")
                had_b = _bcc_emails(cid)
                if any(bcc[k] != (had_b.get(k) or []) for k in bcc):
                    _save_bcc(cid, {k: v for k, v in bcc.items() if v != (had_b.get(k) or [])}, me["email"])
                had_e, had_p = _alert_emails(cid), _patient_emails(cid)   # as the card showed them (patient: on)
                changed = [k for k in wanted if wanted[k] != (had_e.get(k) or []) or patient[k] != had_p.get(k, True)]
                if request.form.get("to") == "alerts" or request.endpoint == "dashboard.booking_alerts":
                    changed = list(wanted)   # "Save booking alerts": every calendar's alerts set in GHL again, as before
                if _save_workflow(cid, wf_new, me["email"]) or _workflow_unset(cid):
                    changed = list(wanted)   # Dec 11: every calendar's GHL email set for who sends (once)
                bad = _apply_alerts(cid, alert_cals, {k: wanted[k] for k in changed}, patient, me["email"]) if changed else []
                if changed and not bad:
                    _workflow_done(cid, [k for k in wanted if k not in changed])
                if bad:
                    error = ((error + " ") if error else "") + "GHL didn't set the booking alerts of: " + "; ".join(bad)
                verr = _sync_booking_values(cid, alert_cals, me["email"]) if alert_cals else ""
                if verr:
                    error = ((error + " ") if error else "") + verr
                c = clinics.info(cid, fresh=True)
                cur = booking.current(c)
                to_alerts = request.form.get("to") == "alerts" or request.endpoint == "dashboard.booking_alerts"
                if not error and note == "Saved" and (to_alerts or _from_setup(cid, me)):   # back where it was saved from
                    if to_alerts:   # "Save booking alerts" (it saves the whole page since Dec 7): back on the alerts
                        return redirect(_booking_back(system, cid, "#alerts", alerts=1, **({"saved": 1} if _on_setup(cid, me) else {})))
                    return redirect(url_for("dashboard.clinic_setup", cid=cid, saved=1) + "#details")
            elif me["role"] == "profound_admin":
                paste = booking.paste_lines(cid, values)
                store.audit(me["email"], "made online booking settings to paste", cid)
                note = ("This clinic is set up on Render, so nothing was changed. Put these on Render (Environment), "
                        "Save, then Manual Deploy.")
            else:
                booking.save_request(cid, values, me["email"])
                store.audit(me["email"], "sent online booking changes to Profound", cid)
                note = "Sent to Profound. They'll put it live and tell you when the booking form uses it."
    return _booking_render(c, cid, me, cur, ch, chairs, registered, error, note, paste)


def _booking_state(c, cid):
    """What the Online booking tab shows: (its settings, its chairs as read, the chairs bookable online, the clinic
    registry, whether the clinic is run from the dashboard)."""
    booking_only = c.get("system_key") == "ghl_only" and _added_here(cid)
    oryx = c.get("system_key") == "oryx" and _added_here(cid)
    cur = booking.current(c)
    if booking_only:   # no practice system: no chairs to read, no days that follow its schedule
        cur["od_days"], ch = [], {"chairs": []}
    elif oryx:   # Oryx: its calendars come from its calendar list; nothing is read from Open Dental
        cur["od_days"], ch = [], {"chairs": _map_chairs(c)}
    else:
        ch = booking.chairs_cached(cid, fresh=bool(request.args.get("refresh")))
    names = {x["num"]: x["name"] for x in ch.get("chairs") or []}
    chairs = [{"num": op, "name": names.get(op, f"Chair {op}")} for op in cur["bookable"]]
    try:
        reg = _registry()
        registered = bool(reg.available() and reg.get(cid))
    except Exception:
        reg, registered = None, False
    return cur, ch, chairs, reg, registered


def _clinic_forms(c, cid, registered=True):
    """The clinic's booking forms as the Forms card lists them (an Open Dental / Oryx clinic with none saved: its
    current form, as Form 1). [] for a clinic not run from the dashboard."""
    if c.get("system_key") not in ("ghl_only", "opendental", "oryx") or not registered:
        return []
    saved = booking_forms.load(dict((_registry().get(cid) or {}).get("settings") or {}))
    if c.get("system_key") in ("opendental", "oryx") and not saved:
        saved = [booking_forms.form1(c.get("name") or cid)]   # its current form, shown as Form 1 (not saved yet)
    return saved


@bp.route("/<system>/<cid>/booking/forms/<fid>/comment", methods=["POST"])
@needs("booking")
def form_comment(system, cid, fid):
    """A clinic account's comment on one of its forms, for Profound (Dec 3). Profound sees it on the form and on the
    Overview until an admin marks it done."""
    c = _clinic_or_404(system, cid)
    me = current_user()
    if me["role"] in store.PROFOUND and not me.get("preview"):
        abort(403)   # comments come from the clinic
    cur, ch, chairs, _reg, registered = _booking_state(c, cid)
    fm = next((x for x in _clinic_forms(c, cid, registered) if x["id"] == fid), None) or abort(404)
    if me.get("preview"):
        error = "This is a preview of a clinic account: nothing is saved or sent."
    else:
        try:
            comments.add(cid, fid, fm.get("name") or fid, me["email"], request.form.get(f"comment_{fid}", ""))
        except ValueError as ex:
            error = str(ex)
        else:
            store.audit(me["email"], "sent a form comment", f"{cid}: {fm.get('name') or fid}")
            return redirect(_booking_back(system, cid, f"#form-{fid}", sent=fid))
    return _booking_render(c, cid, me, cur, ch, chairs, registered, error=error)


@bp.route("/<system>/<cid>/booking/comments/<cmid>/done", methods=["POST"])
@needs("connect")
def form_comment_done(system, cid, cmid):
    """Profound admin: a clinic's form comment is dealt with."""
    _clinic_or_404(system, cid)
    hit = next((x for x in comments.for_clinic(cid) if x["id"] == cmid), None) or abort(404)
    comments.done(cmid, current_user()["email"])
    store.audit(current_user()["email"], "marked a form comment done", f"{cid}: {hit.get('form_name')}")
    return redirect(_booking_back(system, cid, f"#form-{hit['form']}"))


LOGO_TYPES = {b"\x89PNG\r\n\x1a\n": "png", b"\xff\xd8\xff": "jpg", b"GIF87a": "gif", b"GIF89a": "gif"}
LOGO_MAX = 1_000_000


def _logo_dir():
    d = os.path.join(os.path.dirname(store._path("users.json")), "logos")
    os.makedirs(d, exist_ok=True)
    return d


def _save_logo(cid, f):
    """An uploaded logo (Dec 2): checked to be a real PNG, JPG, WebP or GIF (never SVG: it can carry code) up to
    1 MB, kept on the dashboard's disk, and its public address returned for the booking form. None: no file sent."""
    if not f or not f.filename:
        return None
    data = f.read(LOGO_MAX + 1)
    if len(data) > LOGO_MAX:
        raise ValueError("Clinic details: the logo must be 1 MB or smaller")
    ext = next((e for magic, e in LOGO_TYPES.items() if data.startswith(magic)), None)
    if not ext and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        ext = "webp"
    if not ext:
        raise ValueError("Clinic details: the logo must be a PNG, JPG, WebP or GIF picture")
    import hashlib
    name = f"{re.sub(r'[^a-z0-9]', '', cid.lower())[:40]}-{hashlib.sha256(data).hexdigest()[:12]}.{ext}"
    with open(os.path.join(_logo_dir(), name), "wb") as out:
        out.write(data)
    store.audit(current_user()["email"], "uploaded a clinic logo", f"{cid}: {name}")
    url = url_for("dashboard.logo", name=name, _external=True, _scheme="https")   # https: the form sits on https sites
    if not url.startswith("https://") and "//localhost" not in url and "//127.0.0.1" not in url:
        url = "https://" + url.split("://", 1)[1]       # Render passes https on to us as http
    return url


@bp.route("/logo/<name>")
def logo(name):
    """A clinic's uploaded logo, for the booking form on any website: no sign-in needed."""
    if not re.fullmatch(r"[a-z0-9]{1,40}-[0-9a-f]{12}\.(png|jpg|webp|gif)", name or ""):
        abort(404)
    resp = make_response(send_from_directory(_logo_dir(), name, max_age=86400 * 30))
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cross-Origin-Resource-Policy"] = "cross-origin"
    return resp


def _ghl_calendar_hours(cid, hours, who, cals=None):
    """Booking-only clinics: the clinic's opening hours also become the open hours of the GHL calendars of the booking
    forms that use them (a form with its own hours keeps those). cals: those calendars ({"ghl_calendar_id", "name"});
    default: the calendars of the forms using the clinic's hours. None, or the sentence for the page when GHL refused
    (the hours are saved either way)."""
    if cals is None:
        reg = _registry()
        forms = booking_forms.load(dict((reg.get(cid) or {}).get("settings") or {}))
        cals = list({c["ghl_calendar_id"]: dict(c, breaks=f.get("breaks")) for f in forms if not f.get("hours")
                     for c in booking_forms.calendars_of(f)}.values())   # services' own calendars too (Dec 3)
    bad = []
    for cal in cals:
        if not cal.get("ghl_calendar_id"):
            continue
        try:   # a form's lunch break is cut out of the hours its GHL calendar gets
            calendars.set_open_hours(cid, cal["ghl_calendar_id"], booking_forms.minus_breaks(hours, cal.get("breaks")))
        except Exception as ex:
            bad.append(f"{cal.get('name') or cal['ghl_calendar_id']} ({str(ex)[:160]})")
    store.audit(who, "set GHL calendar hours", f"{cid}: " + ("ok" if not bad else "refused"))
    if bad:
        return ("The booking form uses the new hours, but GHL didn't change its calendar's hours: " + "; ".join(bad)
                + ". Set the same hours in GHL (Calendars › the calendar › Availability).")
    return None


def _map_chairs(c):
    """[{num, name}] of the clinic's calendar list (CALENDAR_MAP) entries: an Oryx clinic's chairs / providers, named
    as in its list (nothing read from a practice system)."""
    cmap = ((c.get("settings") or {}).get("CALENDAR_MAP") or {}).get("value") or []
    return [{"num": str(x["op"]), "name": str(x.get("name") or x["op"])} for x in cmap if isinstance(x, dict) and "op" in x]


def _calendar_card(cid, c, ch, registered):
    """The "Chairs for online booking" card: only for Open Dental clinics added from the dashboard."""
    if not registered or c.get("system_key") != "opendental":
        return None
    card = {"rows": calendars.rows(cid, ch), "users": [], "error": None, "blocked": None,
            "providers": ch.get("providers") or [], "inherited": calendars.own_map(cid) is None}
    if booking.overridden(cid, ("CALENDAR_MAP",)):
        card["blocked"] = "This clinic's chairs and calendars are set on Render, so they're managed there, not here."
        return card
    ghl = _ghl_status(cid)
    if not ghl.get("connected"):
        card["blocked"] = "Connect GHL first (Add a clinic → this clinic → Connect GHL)."
        return card
    card["location_id"] = ghl.get("location_id")
    names = _ghl_calendar_names(cid) if any(r["linked"] for r in card["rows"]) else {}
    for r in card["rows"]:   # "linked: Emergency": the GHL calendar the chair's bookings land on
        r["ghl_name"] = names.get(r.get("cal_id"), "")
    if any(not r["linked"] for r in card["rows"]):
        try:
            card["users"] = calendars.ghl_users(cid, ghl["location_id"])
        except Exception as ex:
            card["error"] = f"Couldn't read the GHL users: {str(ex)[:150]}"
    return card


def _on_setup(cid, u=None):
    """Dec 7: Online booking is part of the Setup page for whoever has one (Profound, a clinic added here)."""
    return can("connect", u if u is not None else current_user()) and _added_here(cid)


def _from_setup(cid, u=None):
    """This save came from the Online booking part of the Setup page (its form carries from=setup)."""
    return request.method == "POST" and request.form.get("from") == "setup" and _on_setup(cid, u)


def _booking_back(system, cid, anchor="", **args):
    """Where to go back to after a booking change: the Setup page for Profound (Dec 7), else Online booking."""
    if _on_setup(cid):
        return url_for("dashboard.clinic_setup", cid=cid, **args) + anchor
    return url_for("dashboard.booking_page", system=system, cid=cid, **args) + anchor


def _booking_render(c, cid, me, cur, ch, chairs, registered, error=None, note=None, paste=None, cal_note=None,
                    cal_error=None):
    ctx = _booking_ctx(c, cid, me, cur, ch, chairs, registered, error, note, paste, cal_note, cal_error)
    if _from_setup(cid, me):   # sent from the Setup page: shown there, the mistake and what was typed kept
        return _setup_page(cid, booking=ctx)
    return render_template("booking.html", **ctx)


def _booking_ctx(c, cid, me, cur, ch, chairs, registered, error=None, note=None, paste=None, cal_note=None,
                 cal_error=None):
    import booking_bcc
    req = booking.load_request(cid) if me["role"] == "profound_admin" and not registered else None
    if req and request.args.get("use") == "request":
        paste = booking.paste_lines(cid, req["values"])
    forms = []
    saved = _clinic_forms(c, cid, registered)
    if saved:   # its forms, with their website code and the clinic's comments on each (Dec 3)
        base = _public_base()
        chairs_mode = c.get("system_key") in ("opendental", "oryx")
        notes = comments.for_clinic(cid)
        forms = [dict(f, embed=booking_forms.embed(base, cid, f["id"], legacy=f["id"] == "main" and chairs_mode),
                      notes=[x for x in notes if x["form"] == f["id"]]) for f in saved]
    return dict(c=c, tab="booking", v=cur, chairs=chairs, chairs_error=ch.get("error"), chairs_note=ch.get("note"),
                           forms=forms, made=request.args.get("made", ""), sent=request.args.get("sent", ""),
                           alert_cals=(_alert_calendars(c, cid, registered) if me["role"] == "profound_admin" else []),
                           alert_emails=(_alert_emails(cid) if me["role"] == "profound_admin" and registered else {}),
                           # (Dec 17) each calendar's emails, team member and custom values are on the forms' pages
                           # now: not worked out here (up to 2 GHL calls per calendar made Setup slow)
                           profound_bcc=(booking_bcc.profound_list() if me["role"] == "profound_admin" and registered else []),
                           profound_skip=(booking_bcc.profound_skip(cid) if me["role"] == "profound_admin" and registered else []),
                           hol=booking.holiday_view(cur, _holiday_region(cid, c)),
                           f=request.form if request.method == "POST" and error else {}, days=booking.DAYS,
                           icons=booking.ICONS, max_types=booking.MAX_TYPES, registered=registered, error=error,
                           note=note, paste=paste, req=req, session_role=me["role"],
                           cal=_calendar_card(cid, c, ch, registered), cal_note=cal_note, cal_error=cal_error)


_REGION_CACHE = {}


def _holiday_region(cid, c):
    """(Dec 17) The clinic's holiday region from its GHL sub-account's address (country, state), remembered a day;
    else from its time zone (Central/Eastern/... in Canada: Ontario; any US zone name: the US); else None."""
    import holidays
    hit = _REGION_CACHE.get(cid)
    if hit and time.time() - hit[1] < 86400:
        return hit[0]
    region = None
    try:
        loc = _ghl_status(cid).get("location_id")
        if loc:
            data = _ghl_get(cid, f"/locations/{loc}", {}) or {}
            place = data.get("location") or data
            region = holidays.region_from(place.get("country"), place.get("state"))
    except Exception:
        region = None
    if region is None:
        tz = str(((c.get("settings") or {}).get("GHL_TIMEZONE") or {}).get("value") or "")
        region = "US" if tz.strip('"') in ("America/Chicago", "America/Denver", "America/Phoenix",
                                           "America/Los_Angeles", "America/New_York", "America/Anchorage",
                                           "Pacific/Honolulu") else None
    _REGION_CACHE[cid] = (region, time.time())
    return region


def _public_base():
    """The address patients reach the booking form at (this server's public address)."""
    return (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or request.url_root).rstrip("/")


def _preview(c, cid, form):
    """The saved form's own page (the editor's Preview button), or "" for a form not saved yet."""
    if not form:
        return ""
    legacy = form["id"] == "main" and c.get("system_key") in ("opendental", "oryx")
    return booking_forms.embed(_public_base(), cid, form["id"], legacy=legacy)["link"]


def _forms_clinic(system, cid):
    """(clinic, registry, its settings) for the Forms screens: booking-only clinics added from the dashboard only."""
    c = _clinic_or_404(system, cid)
    reg = _registry()
    e = reg.get(cid) if reg.available() else None
    if system not in ("ghl_only", "opendental", "oryx") or c.get("system_key") != system or not e:
        abort(404)   # booking-only and Open Dental clinics run from the dashboard (a Render clinic: none)
    return c, reg, dict(e.get("settings") or {})


def _catalog(settings):
    """The clinic's services (SCHEDULER_TYPES), or the usual dental ones to start from."""
    try:
        types = json.loads(settings.get("CFG_SCHEDULER_TYPES") or "null")
    except ValueError:
        types = None
    return [t for t in types if isinstance(t, dict) and t.get("id")] if isinstance(types, list) else \
        [dict(t) for t in booking.DEFAULT_TYPES]


def _form_editor(c, cid, form, settings, error=None, note=None, cal_error=None, extra_cals=()):
    """A booking-only clinic's form editor. note: a calendar just made in GHL; cal_error: why it couldn't be made (shown
    in the open "Create new calendar in GHL" panel); extra_cals: calendars just made (GHL may list them a moment late)."""
    loc = _ghl_status(cid).get("location_id")
    cals, users, gerr = [], [], None
    try:
        cals = _location_calendars(cid, loc)
        users = calendars.ghl_users(cid, loc)
    except Exception as ex:
        gerr = f"Couldn't read the clinic's GHL: {str(ex)[:200]}"
    cals = cals + [x for x in extra_cals if x["id"] not in {y["id"] for y in cals}]
    f = request.form if request.method == "POST" else None
    return render_template("booking_form.html", c=c, cid=cid, form=form, f=f, catalog=_catalog(settings),
                           calendars=cals, users=users, days=booking_forms.DAYS, icons=booking_forms.ICONS,
                           icon_svg=booking_forms.icon_svg, error=error or gerr, note=note, cal_error=cal_error,
                           preview=_preview(c, cid, form), tab="booking",
                           frows=_form_chairs(c, cid, form, False) if form else [],
                           back=_booking_back(c.get("system_key"), cid, f"#form-{form['id']}" if form else "#forms"))


@bp.route("/<system>/<cid>/booking/forms/new", methods=["GET", "POST"])
@bp.route("/<system>/<cid>/booking/forms/<fid>", methods=["GET", "POST"])
@needs("connect")
def booking_form_edit(system, cid, fid=None):
    """Profound admin: make or change one of a booking-only clinic's booking forms."""
    c, reg, s = _forms_clinic(system, cid)
    if c.get("system_key") in ("opendental", "oryx"):
        return _od_form_edit(system, cid, fid, c, reg, s)
    forms = booking_forms.load(s)
    old = next((x for x in forms if x["id"] == fid), None) if fid else None
    if fid and not old:
        abort(404)
    if request.method == "GET":
        return _form_editor(c, cid, old, s)
    me = current_user()
    loc = _ghl_status(cid).get("location_id")
    if request.form.get("action") == "new_calendar":   # "Create new calendar in GHL": the form isn't saved
        return _new_calendar(c, cid, old, s, loc, me)
    try:
        known = {x["id"]: x for x in _location_calendars(cid, loc)}
    except Exception as ex:
        return _form_editor(c, cid, old, s, error=f"Couldn't read the calendars from GHL: {str(ex)[:200]}")
    data = request.form.copy()
    rec, catalog, err = booking_forms.parse(data, _catalog(s), known, old, {x["id"] for x in forms if x is not old})
    if err:
        return _form_editor(c, cid, old, s, error=err)
    rows = _form_chairs(c, cid, rec, False)   # (Dec 17) its calendars' booking emails, on this form
    try:
        rec["alerts"] = _form_alerts_input(rows, request.form, old)
    except ValueError as ex:
        return _form_editor(c, cid, old, s, error=str(ex))
    gone = {t["id"] for t in _catalog(s)} - {t["id"] for t in catalog}   # removed (trash icon): off every form
    if gone:
        others = []
        for x in forms:
            if x is not old and isinstance(x.get("types"), list):
                x = dict(x, types=[t for t in x["types"] if t not in gone])
                if x.get("svc_calendars"):   # a removed service's own calendar on that form goes too
                    x["svc_calendars"] = {k: v for k, v in x["svc_calendars"].items() if k not in gone}
                    if not x["svc_calendars"]:
                        x.pop("svc_calendars")
                if x["types"] and x["types"][0] in (x.get("svc_calendars") or {}):   # "the form's" = its first's
                    x["calendar"] = dict(x["svc_calendars"][x["types"][0]])
                if not x["types"]:
                    return _form_editor(c, cid, old, s, error=(
                        f"The form \"{x['name']}\" would have no service left. Add another service to it first, or "
                        f"delete that form."))
            others.append(x)
        forms = others
    forms = [rec if (old and x["id"] == old["id"]) else x for x in forms] if old else forms + [rec]
    reg.update_settings(cid, booking_forms.settings_for(forms, catalog))
    clinics._cache.pop(cid, None)
    store.audit(me["email"], "saved booking form", f"{cid}: {rec['name']} ({rec['id']})")
    try:
        hours = rec["hours"] or json.loads(s.get("CFG_SCHEDULER_HOURS") or "null")
    except ValueError:
        hours = None
    if isinstance(hours, dict) and hours:
        _ghl_calendar_hours(cid, hours, me["email"],
                            cals=[dict(x, breaks=rec.get("breaks")) for x in booking_forms.calendars_of(rec)])
    aerr = _apply_form_alerts(c, cid, forms, {r["key"] for r in rows if r["key"]}, me)
    _apply(cid)
    return redirect(_booking_back(system, cid, f"#form-{rec['id']}", made=rec["id"],
                                  **({"alerts_err": aerr[:300]} if aerr else {})))


def _new_calendar(c, cid, old, s, loc, me):
    """ "Create new calendar in GHL" on a booking-only clinic's form: makes the calendar in the clinic's GHL (a name and
    the team member its bookings go to) and shows the editor again with everything typed kept, the new calendar
    offered on every service. Nothing of the form is saved."""
    name = " ".join(request.form.get("new_cal_name", "").split())[:100]
    who = request.form.get("new_cal_user", "").strip()
    if not name:
        return _form_editor(c, cid, old, s, cal_error="Give the new calendar a name.")
    if not who:
        return _form_editor(c, cid, old, s, cal_error="Pick its team member (GHL books for them).")
    extra, why = calendars.parse_emails(", ".join(request.form.getlist("new_cal_alerts")))   # one per box (Dec 4)
    if why:
        return _form_editor(c, cid, old, s, cal_error=f"Booking alerts: {why}")
    try:
        if who not in {u["id"] for u in calendars.ghl_users(cid, loc)}:
            return _form_editor(c, cid, old, s, cal_error="That person isn't a user of this clinic's GHL sub-account.")
        new_id = calendars.create_calendar(cid, loc, name, who, description=(
            "Made by the Profound dashboard for one of this clinic's online booking forms. Bookings stay in GHL."))
    except Exception as ex:
        return _form_editor(c, cid, old, s, cal_error=f"GHL didn't make the calendar: {str(ex)[:300]}")
    store.audit(me["email"], "made booking calendar", f"{cid}: {name} ({new_id})")
    note = f'Calendar "{name}" made in GHL. Pick it for the services that should use it.'
    try:   # its booking alert (Dec 3): the calendar's own email to its team member, and to the extra emails; and
        calendars.set_booking_alerts(cid, new_id, extra, patient=True)   # the patient's own (Dec 4)
        _save_alert_emails(cid, {new_id: extra})
        _save_patient_emails(cid, {new_id: True})
        store.audit(me["email"], "set booking alerts", f"{cid}: {name} (+{len(extra)} emails)")
    except Exception as ex:
        note += (f" GHL didn't set its booking alert ({str(ex)[:200]}): set it under Online booking › Booking "
                 f"alerts.")
    return _form_editor(c, cid, old, s, note=note, extra_cals=[{"id": new_id, "name": name, "user": who, "team": [who]}])


def _alert_emails(cid):
    """{calendar id: [extra emails]} the booking alerts were last set with (CFG_GHL_BOOKING_ALERTS)."""
    raw = ((_registry().get(cid) or {}).get("settings") or {}).get("CFG_GHL_BOOKING_ALERTS")
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_alert_emails(cid, changes):
    _registry().update_settings(cid, {"CFG_GHL_BOOKING_ALERTS": json.dumps(dict(_alert_emails(cid), **changes))})


def _patient_emails(cid):
    """{calendar id: True / False} whether each calendar emails the patient when they book (CFG_GHL_PATIENT_EMAIL,
    Dec 4). A calendar not in it: on (the card shows it on; nothing is set in GHL until it's saved)."""
    raw = ((_registry().get(cid) or {}).get("settings") or {}).get("CFG_GHL_PATIENT_EMAIL")
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return {k: bool(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _save_patient_emails(cid, changes):
    _registry().update_settings(cid, {"CFG_GHL_PATIENT_EMAIL": json.dumps(dict(_patient_emails(cid), **changes))})


def _alert_calendars(c, cid, registered):
    """The GHL calendars a clinic's forms book into ({"ghl_calendar_id", "name"}), each once: a booking-only
    clinic's forms' calendars; an Open Dental / Oryx clinic run from the dashboard (Dec 4): its chairs' calendars that
    are bookable online (CALENDAR_MAP), named as in its GHL."""
    out = {}
    if c.get("system_key") == "ghl_only":
        for fm in _clinic_forms(c, cid, registered):
            for cal in booking_forms.calendars_of(fm):
                out.setdefault(cal["ghl_calendar_id"], cal)
    elif c.get("system_key") in ("opendental", "oryx") and registered:
        cmap = ((c.get("settings") or {}).get("CALENDAR_MAP") or {}).get("value") or []
        rows = [x for x in cmap if isinstance(x, dict) and x.get("ghl_calendar_id") and "op" in x
                and str(x["op"]) != "*" and x.get("online") is not False]
        names = _ghl_calendar_names(cid) if rows else {}
        for x in rows:
            out.setdefault(x["ghl_calendar_id"], {"ghl_calendar_id": x["ghl_calendar_id"],
                                                  "name": names.get(x["ghl_calendar_id"]) or str(x.get("name") or x["op"])})
    return list(out.values())


def _alert_inputs(cals, form):
    """(extra emails {calendar: [...]}, the patient's email {calendar: on?}, None) from the Booking alerts card's boxes,
    or ({}, {}, the reason) for an email that isn't one. Only the calendars whose box was on the page."""
    wanted, patient = {}, {}
    for cal in cals:
        k = cal["ghl_calendar_id"]
        if f"alerts_{k}" not in form:
            continue
        emails, why = calendars.parse_emails(", ".join(form.getlist(f"alerts_{k}")))   # one per box (Dec 4)
        if why:
            return {}, {}, f"Booking alerts, {cal['name']}: {why}"
        wanted[k], patient[k] = emails, True   # (Dec 11, Patrice: the patient is always emailed; no switch)
    return wanted, patient, None


def _bcc_inputs(cals, form):
    """({calendar: [BCC emails]}, None) from the card's BCC boxes, or ({}, the reason). Only the calendars on the page."""
    out = {}
    for cal in cals:
        k = cal["ghl_calendar_id"]
        if f"bcc_{k}" not in form and f"alerts_{k}" not in form:
            continue
        emails, why = calendars.parse_emails(", ".join(form.getlist(f"bcc_{k}")))
        if why:
            return {}, f"Booking alerts, {cal['name']}, BCC: {why}"
        out[k] = emails
    return out, None


def _profound_input(form):
    """(the Profound team's BCC list, None) from the card's boxes, (None, None) when not on the page, or (None, why)."""
    if "bcc_profound" not in form:
        return None, None
    emails, why = calendars.parse_emails(", ".join(form.getlist("bcc_profound")))
    return (None, f"Booking alerts, Profound team: {why}") if why else (emails, None)


def _alert_defaults(cals, cid):
    """{calendar id: its default alert email (its team member's in GHL, "" when it can't be read)} (Dec 7)."""
    return {cal["ghl_calendar_id"]: calendars.team_member_email(cid, cal["ghl_calendar_id"], cal.get("ghl_user_id"))
            for cal in cals}


def _bcc_emails(cid):
    """{calendar id: [emails]} that get a hidden copy of each booking (CFG_GHL_BOOKING_BCC, Dec 4; booking_bcc.py)."""
    raw = ((_registry().get(cid) or {}).get("settings") or {}).get("CFG_GHL_BOOKING_BCC")
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save_bcc(cid, changes, who):
    _registry().update_settings(cid, {"CFG_GHL_BOOKING_BCC": json.dumps(dict(_bcc_emails(cid), **changes))})
    store.audit(who, "set booking BCC", f"{cid}: " + ", ".join(f"{k} ({len(v)})" for k, v in changes.items())[:300])


def _save_profound_skip(cid, form, who):
    """Dec 11: the Profound team's pills on the card (profound_keep, one per pill still shown): the others are kept as
    removed for this clinic (CFG_GHL_PROFOUND_SKIP). Not on the page (no profound_shown): left as it is."""
    import booking_bcc
    if "profound_shown" not in form:
        return
    keep = set(form.getlist("profound_keep"))
    skip = [x for x in booking_bcc.profound_list() if x not in keep]
    if skip != booking_bcc.profound_skip(cid):
        _registry().update_settings(cid, {booking_bcc.SKIP: json.dumps(skip)})
        store.audit(who, "Profound team BCC removed for this clinic", f"{cid}: {len(skip)} email(s)")


def _workflow_input(form):
    """Dec 11: the card's switch "A GHL workflow sends the booking email": True / False, or None when the card (its
    hidden marker) wasn't on the page (nothing changed then)."""
    return (form.get("ghl_workflow") == "1") if "ghl_workflow_shown" in form else None


def _save_workflow(cid, on, who):
    """Saves the switch; True when it changed."""
    import booking_bcc
    if on is None or on == booking_bcc.workflow_sends(cid):
        return False
    _registry().update_settings(cid, {booking_bcc.WORKFLOW: "1" if on else "0"})   # "" would be dropped
    clinics._cache.pop(cid, None)
    store.audit(who, "booking email sent by", f"{cid}: {'its GHL workflow' if on else 'Profound / GHL calendar'}")
    return True


PATIENT_EMAIL_VERSION = "4"   # Dec 11: the patient's email from the clinic's GHL workflow (its calendar email off);
# "4": also each calendar's team member kept for the workflow's To (CFG_GHL_BOOKING_WF_TO, "Booking To - <calendar>")


def _workflow_unset(cid):
    """Dec 11: the calendars' GHL emails haven't been set yet for who sends now (the workflow, or as before), or for
    the current patient's email (PATIENT_EMAIL_VERSION)."""
    import booking_bcc
    st = (_registry().get(cid) or {}).get("settings") or {}
    done = str(st.get("CFG_GHL_WORKFLOW_SET") or "")
    if str(st.get("CFG_GHL_PATIENT_SET") or "") != PATIENT_EMAIL_VERSION:
        return True
    return done != "1" if booking_bcc.workflow_sends(cid) else done == "1"   # off: only after it was on


def _workflow_done(cid, left_out):
    """Remembers that every calendar was set for who sends now (none left out)."""
    import booking_bcc
    if not left_out and _workflow_unset(cid):
        _registry().update_settings(cid, {"CFG_GHL_WORKFLOW_SET": "1" if booking_bcc.workflow_sends(cid) else "0",
                                          "CFG_GHL_PATIENT_SET": PATIENT_EMAIL_VERSION})


def _booking_values(cid):
    """{calendar id: {"cc", "bcc"}}: the merge fields of each calendar's custom values (CFG_GHL_BOOKING_VALUES)."""
    raw = ((_registry().get(cid) or {}).get("settings") or {}).get("CFG_GHL_BOOKING_VALUES")
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _sync_booking_values(cid, cals, who):
    """Dec 11: each calendar's CC / BCC lists written to the clinic's GHL custom values (dashboard/custom_values.py),
    for its GHL workflow. "" when done (or the clinic isn't connected to GHL), else the problem, for the page."""
    import booking_bcc
    from . import custom_values
    try:
        keys = custom_values.save_booking_values(cid, cals, _alert_emails(cid), _bcc_emails(cid),
                                                 booking_bcc.profound_for(cid), to=booking_bcc.wf_to_lists(cid))
    except Exception as ex:
        store.audit(who, "booking email custom values", f"{cid}: refused: {str(ex)[:200]}")
        return f"GHL didn't save the booking email's custom values ({str(ex)[:240]})"
    if keys:
        had = _booking_values(cid)
        if dict(had, **keys) != had:
            _registry().update_settings(cid, {"CFG_GHL_BOOKING_VALUES": json.dumps(dict(had, **keys))})
    return ""


def _apply_alerts(cid, cals, wanted, patient, who):
    """Sets these booking alerts in the clinic's GHL and keeps those GHL took. [] or "calendar (GHL's reason)" of each
    one GHL refused."""
    import booking_bcc
    names = {x["ghl_calendar_id"]: x["name"] for x in cals}
    users = {x["ghl_calendar_id"]: x.get("ghl_user_id") for x in cals}
    sends = booking_bcc.can_send()   # Dec 7: the Profound server sends the one email To / CC / BCC when it can...
    wf = booking_bcc.workflow_sends(cid)   # Dec 11: ...unless the clinic's GHL workflow sends it
    done, bad, tos, wf_tos = {}, [], {}, {}
    for k in wanted:
        to = calendars.team_member_email(cid, k, users.get(k)) if sends and not wf else ""   # ...and knows who it's To
        if wf:   # (Dec 11) the workflow's To: "Booking To - <calendar>", the calendar's team member
            wf_tos[k] = calendars.team_member_email(cid, k, users.get(k))
        try:
            if to or wf:   # GHL's own email to the team member and the CC list switched off: nobody gets it twice
                # (Dec 11) a clinic's GHL workflow also emails the patient: GHL's calendar email to them off too
                calendars.set_booking_alerts(cid, k, wanted[k], patient=False if wf else patient[k], profound_sends=True)
            else:    # GHL keeps sending them, as before
                calendars.set_booking_alerts(cid, k, wanted[k], patient=patient[k])
            done[k], tos[k] = wanted[k], to
        except Exception as ex:
            bad.append(f"{names.get(k, k)} ({str(ex)[:160]})")
    if done:
        had = booking_bcc.to_lists(cid)
        now = {k: v for k, v in dict(had, **tos).items() if v}   # a calendar GHL sends for again: off this list
        if now != had:
            _registry().update_settings(cid, {"CFG_GHL_BOOKING_TO": json.dumps(now)})
        had_wf = booking_bcc.wf_to_lists(cid)
        now_wf = {k: v for k, v in dict(had_wf, **{k: wf_tos.get(k, "") for k in done if wf}).items() if v}
        if wf and now_wf != had_wf:
            _registry().update_settings(cid, {"CFG_GHL_BOOKING_WF_TO": json.dumps(now_wf)})
        _save_alert_emails(cid, done)
        _save_patient_emails(cid, {k: patient[k] for k in done})
        clinics._cache.pop(cid, None)
    store.audit(who, "set booking alerts", f"{cid}: " + ("ok" if not bad else "refused: " + "; ".join(bad))[:400])
    return bad


@bp.route("/<system>/<cid>/booking/alerts", methods=["POST"])
@needs("connect")
def booking_alerts(system, cid):
    """Profound admin: the booking alerts of every calendar the clinic's forms use (the calendar's own email to its
    team member, and to extra emails), set in the clinic's GHL."""
    if "step" in request.form:   # the whole page was sent (Dec 7): saved as a whole, nothing typed is lost
        return booking_page(system, cid)
    c = _clinic_or_404(system, cid)
    me = current_user()
    cur, ch, chairs, _reg, registered = _booking_state(c, cid)
    cals = _alert_calendars(c, cid, registered)
    wanted, patient, why = _alert_inputs(cals, request.form)
    bcc, why = (_bcc_inputs(cals, request.form) if not why else ({}, why))
    if why:
        return _booking_render(c, cid, me, cur, ch, chairs, registered, error=why)
    if bcc:   # the hidden copies are sent by the server (booking_bcc.py): nothing in GHL
        _save_bcc(cid, bcc, me["email"])
    _save_profound_skip(cid, request.form, me["email"])   # Dec 11
    _save_workflow(cid, _workflow_input(request.form), me["email"])   # Dec 11
    bad = _apply_alerts(cid, cals, wanted, patient, me["email"])
    if bad:
        return _booking_render(c, cid, me, cur, ch, chairs, registered,
                               error="GHL didn't set the booking alerts of: " + "; ".join(bad))
    if wanted and set(wanted) == {x["ghl_calendar_id"] for x in cals}:
        _workflow_done(cid, [])
    verr = _sync_booking_values(cid, cals, me["email"]) if cals else ""
    if verr:
        return _booking_render(c, cid, me, cur, ch, chairs, registered, error=verr)
    return redirect(_booking_back(system, cid, "#alerts", alerts=1))


def _od_form_edit(system, cid, fid, c, reg, s):
    """An Open Dental clinic's form: its services (from Visit types), its chairs, its hours and lunch break. Only its
    forms are saved: never its chairs' calendars (CALENDAR_MAP), its visit types, or anything in GHL."""
    cur = booking.current(c)
    saved = booking_forms.load(s)
    forms = saved or [booking_forms.form1(c.get("name") or cid)]   # Form 1 = its current form, kept first
    old = next((x for x in forms if x["id"] == fid), None) if fid else None
    if fid and not old:
        abort(404)
    if request.method == "POST":
        rec, catalog, err = booking_forms.parse(
            request.form, cur["types"], {}, old, {x["id"] for x in forms if x is not old},
            mode="chairs", bookable=cur["bookable"])
        changed = not err and catalog != cur["types"]   # minutes, pictures or new services changed on the form
        if not err:   # a service removed on the form comes off every other form too
            gone = {str(t.get("id")) for t in cur["types"]} - {str(t.get("id")) for t in catalog}
            if gone:
                others = []
                for x in forms:
                    if x is not old and isinstance(x.get("types"), list):
                        x = dict(x, types=[t for t in x["types"] if t not in gone])
                        if not x["types"]:
                            err = (f"The form \"{x['name']}\" would have no service left. Add another service to it "
                                   f"first, or delete that form.")
                    others.append(x)
                forms = others
        rows = _form_chairs(c, cid, old, True, cur) if not err else []
        dbl = free = None
        if not err:   # (Dec 17) the form's booking emails and its chairs' double booking
            try:
                rec["alerts"] = _form_alerts_input(rows, request.form, old)
                dbl = _form_dbl_input(c, rows, request.form, cur)
                free = _form_free_input(c, rows, request.form, cur)
            except ValueError as ex:
                err = str(ex)
        if changed and not err and booking.overridden(cid, ("SCHEDULER_TYPES",)):
            err = ("The clinic's visit types are also set on Render, and that one wins, so a change to them here "
                   "wouldn't take effect. Remove them on Render first, or leave the services as they are.")
        if not err:
            forms = [rec if (old and x["id"] == old["id"]) else x for x in forms] if old else forms + [rec]
            reg.update_settings(cid, booking_forms.settings_for(forms, catalog if changed else [], chairs=True))
            chairs_seen = sorted(set(cur.get("dbl_chairs") or []) | {r["op"] for r in rows if r["op"] is not None},
                                 key=lambda x: (len(x), x))
            if dbl is not None and (dbl != cur.get("dbl_ops") or chairs_seen != cur.get("dbl_chairs")):
                reg.update_settings(cid, {"CFG_DOUBLE_BOOK_OPS": json.dumps(dbl), "CFG_DOUBLE_BOOK_CHAIRS": json.dumps(chairs_seen)})
                store.audit(current_user()["email"], "chairs that allow double booking",
                            f"{cid}: {', '.join(dbl) or 'none'}")
            if free is not None and free != cur["free_ops"]:
                reg.update_settings(cid, {"CFG_ONLINE_FREE_OPS": json.dumps(free)})
                store.audit(current_user()["email"], "chairs where patients only see free times",
                            f"{cid}: {', '.join(free) or 'none'}")
            clinics._cache.pop(cid, None)
            store.audit(current_user()["email"], "saved booking form", f"{cid}: {rec['name']} ({rec['id']})"
                        + (" and its visit types" if changed else ""))
            aerr = _apply_form_alerts(c, cid, forms, {r["key"] for r in rows if r["key"]}, current_user())
            _apply(cid)
            return redirect(_booking_back(system, cid, f"#form-{rec['id']}", made=rec["id"],
                                          **({"alerts_err": aerr[:300]} if aerr else {})))
    else:
        err = None
    listed = _map_chairs(c) if c.get("system_key") == "oryx" else (booking.chairs_cached(cid).get("chairs") or [])
    names = {x["num"]: x["name"] for x in listed}
    ghl_names, cal_ids = _ghl_calendar_names(cid), _chair_calendar_ids(c)
    chairs = [{"num": o, "name": names.get(o, f"Chair {o}"), "ghl": ghl_names.get(cal_ids.get(o), "")}
              for o in cur["bookable"]]
    f = request.form if request.method == "POST" else None
    return render_template("booking_form.html", c=c, cid=cid, form=old, f=f, catalog=cur["types"], mode="chairs",
                           chair_names=names, frows=_form_chairs(c, cid, old, True, cur),
                           back=_booking_back(system, cid, f"#form-{old['id']}" if old else "#forms"),
                           chairs=chairs, calendars=[], users=[], days=booking_forms.DAYS, icons=booking_forms.ICONS,
                           icon_svg=booking_forms.icon_svg, error=err, preview=_preview(c, cid, old),
                           tab="booking")


def _form_chairs(c, cid, form, chairs_mode, cur=None, catalog=None):
    """(Dec 17) The form page's "Chairs and booking emails" rows: [{"key" (GHL calendar id), "name", "op", "to",
    "cc", "bcc", "dbl", "free"}]. An Open Dental / Oryx form: every chair bookable online (the form books into any of them);
    a booking-only form: the GHL calendars its services book into. cc / bcc: the form's own lists, else the
    calendar's (as every form had them before Dec 17)."""
    own = (form or {}).get("alerts") if isinstance((form or {}).get("alerts"), dict) else {}
    cal_cc, cal_bcc = _alert_emails(cid), _bcc_emails(cid)
    rows = []
    if chairs_mode:
        cur = cur or booking.current(c)
        listed = _map_chairs(c) if c.get("system_key") == "oryx" else (booking.chairs_cached(cid).get("chairs") or [])
        names = {x["num"]: x["name"] for x in listed}
        ids, ghl_names = _chair_calendar_ids(c), _ghl_calendar_names(cid)
        for op in cur["bookable"]:
            k = ids.get(op) or ""
            rows.append({"key": k, "op": op, "name": names.get(op, f"Chair {op}"), "ghl": ghl_names.get(k, ""),
                         "dbl": booking.dbl_now(cur, op), "free": op in cur["free_ops"]})
    else:
        for cal in booking_forms.calendars_of(form or {}):
            rows.append({"key": cal["ghl_calendar_id"], "op": None, "name": cal.get("name") or cal["ghl_calendar_id"],
                         "ghl": "", "dbl": False, "user": cal.get("ghl_user_id")})
    for r in rows:
        mine = own.get(r["key"]) if isinstance(own.get(r["key"]), dict) else None
        r["cc"] = list((mine or {}).get("cc") or []) if mine is not None else list(cal_cc.get(r["key"]) or [])
        r["bcc"] = list((mine or {}).get("bcc") or []) if mine is not None else list(cal_bcc.get(r["key"]) or [])
        r["to"] = calendars.team_member_email(cid, r["key"], r.get("user")) if r["key"] else ""
    return rows


def _form_alerts_input(rows, data, old):
    """(Dec 17) {calendar id: {"cc", "bcc"}} typed on the form page (none on the page: the form's as they were), or
    raises ValueError with the reason."""
    alerts = dict((old or {}).get("alerts") or {}) if isinstance((old or {}).get("alerts"), dict) else {}
    if "falerts_shown" not in data:
        return alerts
    for r in rows:
        if not r["key"] or f"fcc_{r['key']}" not in data:
            continue
        cc, why = calendars.parse_emails(", ".join(data.getlist(f"fcc_{r['key']}")))
        if why:
            raise ValueError(f"Booking emails, {r['name']}, CC: {why}")
        bcc, why = calendars.parse_emails(", ".join(data.getlist(f"fbcc_{r['key']}")))
        if why:
            raise ValueError(f"Booking emails, {r['name']}, BCC: {why}")
        alerts[r["key"]] = {"cc": cc, "bcc": bcc}
    return alerts


def _form_dbl_input(c, rows, data, cur):
    """(Dec 17) The chairs that allow double booking after this form page's switches (a list of ops), or None when
    the page had none. Starts from the clinic's chairs as they are now (its old one switch: every chair or none)."""
    if "dbl_shown" not in data or c.get("system_key") not in ("opendental", "oryx"):
        return None
    now = {op for op in cur["bookable"] if booking.dbl_now(cur, op)}
    now |= set(cur.get("dbl_ops") or [])
    for r in rows:
        if r["op"] is None:
            continue
        if data.get(f"dbl_{r['op']}"):
            now.add(r["op"])
        else:
            now.discard(r["op"])
    return sorted(now, key=lambda x: (len(x), x))


def _form_free_input(c, rows, data, cur):
    """(Dec 28) The chairs where patients only see free times, after this form page's switches (a list of ops), or None
    when the page had none. A chair not on the page keeps what it has."""
    if "free_shown" not in data or c.get("system_key") not in ("opendental", "oryx"):
        return None
    shown = {r["op"] for r in rows if r["op"] is not None}
    now = (set(cur["free_ops"]) - shown) | {op for op in shown if data.get(f"free_{op}")}
    return sorted(now, key=lambda x: (len(x), x))


def _apply_form_alerts(c, cid, forms, keys, me):
    """(Dec 17) Each calendar's GHL booking email as before (until the clinic's workflow reads the booking's own
    Booking CC / BCC fields): its CC / BCC = every form's lists for that calendar together. "" or the problem."""
    if not keys:
        return ""
    cc, bcc = {}, {}
    for fm in forms:
        for k, v in ((fm.get("alerts") or {}) if isinstance(fm.get("alerts"), dict) else {}).items():
            if k in keys and isinstance(v, dict):
                cc.setdefault(k, [])
                bcc.setdefault(k, [])
                cc[k] += [x for x in v.get("cc") or [] if x not in cc[k]]
                bcc[k] += [x for x in v.get("bcc") or [] if x not in bcc[k]]
    if not cc:
        return ""
    had_b = _bcc_emails(cid)
    if any(bcc[k] != (had_b.get(k) or []) for k in bcc):
        _save_bcc(cid, {k: v for k, v in bcc.items() if v != (had_b.get(k) or [])}, me["email"])
    cals = [x for x in _alert_calendars(c, cid, True) if x["ghl_calendar_id"] in cc]
    had = _alert_emails(cid)
    changed = {k: v for k, v in cc.items() if v != (had.get(k) or [])}
    bad = _apply_alerts(cid, cals, changed, {k: True for k in changed}, me["email"]) if changed and cals else []
    err = ("GHL didn't set the booking emails of: " + "; ".join(bad)) if bad else ""
    verr = _sync_booking_values(cid, cals, me["email"]) if cals else ""
    return " ".join(x for x in (err, verr) if x)


@bp.route("/<system>/<cid>/booking/forms/<fid>/delete", methods=["POST"])
@needs("connect")
def booking_form_delete(system, cid, fid):
    c, reg, s = _forms_clinic(system, cid)
    od = c.get("system_key") in ("opendental", "oryx")   # forms on its chairs / calendar list
    forms = booking_forms.load(s)
    gone = next((x for x in forms if x["id"] == fid), None) or abort(404)
    if od and fid == "main":   # Form 1: the website's current code opens it, so it stays
        return redirect(_booking_back(system, cid))
    forms = [x for x in forms if x is not gone]
    reg.update_settings(cid, booking_forms.settings_for(forms, [] if od else _catalog(s), chairs=od))
    clinics._cache.pop(cid, None)
    store.audit(current_user()["email"], "deleted booking form", f"{cid}: {gone['name']} ({fid})")
    _apply(cid)
    return redirect(_booking_back(system, cid, "#forms"))


def _save_chairs(c, cid, me):
    """(Dec 17) The Chairs card's ticks and providers, saved with the page's Save (no "Save chairs" button). "" when
    done, else the problem for the page. Only an Open Dental clinic run from the dashboard has the card."""
    if c.get("system_key") != "opendental":
        return ""
    ch = booking.chairs_cached(cid, fresh=True)
    card = _calendar_card(cid, c, ch, True)
    if "error" in ch:
        return f"Couldn't read the chairs from Open Dental: {ch['error']}"
    if card.get("blocked"):
        return card["blocked"]
    _map, made, err = calendars.save(cid, c, ch, request.form, card["location_id"], me["email"])
    clinics._cache.pop(cid, None)
    store.audit(me["email"], "saved chairs for online booking",
                f"{cid}: {len(made)} GHL calendar(s) made" + (" (stopped: GHL error)" if err else ""))
    return f"Chairs: {err}" if err else ""


@bp.route("/<system>/<cid>/booking/chairs", methods=["POST"])
@needs("booking")
def booking_chairs(system, cid):
    c = _clinic_or_404(system, cid)
    me = current_user()
    reg = _registry()
    if c.get("system_key") != "opendental" or not (reg.available() and reg.get(cid)):
        abort(404)                                     # the clinics set up on Render keep their calendars as they are
    ch = booking.chairs_cached(cid, fresh=True)
    card = _calendar_card(cid, c, ch, True)
    made, err = [], None
    if me.get("preview"):
        err = "This is a preview of a clinic account: nothing is saved or made."
    elif "error" in ch:
        err = f"Couldn't read the chairs from Open Dental: {ch['error']}"
    elif card.get("blocked"):
        err = card["blocked"]
    else:
        _map, made, err = calendars.save(cid, c, ch, request.form, card["location_id"], me["email"])
        clinics._cache.pop(cid, None)
        store.audit(me["email"], "saved chairs for online booking",
                    f"{cid}: {len(made)} GHL calendar(s) made" + (" (stopped: GHL error)" if err else ""))
        c = clinics.info(cid, fresh=True)
    cur = booking.current(c)
    names = {x["num"]: x["name"] for x in ch.get("chairs") or []}
    chairs = [{"num": op, "name": names.get(op, f"Chair {op}")} for op in cur["bookable"]]
    note = None
    if not err:
        note = _saved(cid)
    elif made:
        note = f"Made and saved before the error: {', '.join(made)}. " + _apply(cid)
    return _booking_render(c, cid, me, cur, ch, chairs, True, cal_note=note, cal_error=err)


# ── phase 3: connect a clinic's GHL sub-account through Profound's GHL app ─────────────────────────────────────

def _program():
    """vault.py and ghl_oauth.py live next to the sync, one folder up from the dashboard."""
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if here not in sys.path:
        sys.path.insert(0, here)
    import ghl_oauth
    import vault
    return ghl_oauth, vault


def _callback_url():
    fixed = os.environ.get("GHL_APP_REDIRECT_URL", "").strip()
    if fixed:
        return fixed
    scheme = "http" if os.environ.get("DASHBOARD_INSECURE_COOKIES") == "1" else "https"
    return f"{scheme}://{request.host}{url_for('dashboard.ghl_callback')}"


def _ghl_status(cid):
    try:
        oauth, vault = _program()
    except Exception as e:
        return {"ready": False, "why": f"the connection code can't load ({str(e)[:120]})"}
    if not oauth.app_configured():
        return {"ready": False, "why": "Profound's GHL app isn't set up on the server"}
    if not vault.configured():
        return {"ready": False, "why": "the server's encrypted store isn't set up"}
    st = dict(oauth.status(cid), ready=True)
    st["auth"] = clinics.load_json(cid, "ghl_auth.json")       # which token the sync is using (ghl_auth.py)
    from .events import load as load_events
    ev = load_events()
    st["events"] = ev.get(cid) or {}
    try:
        from .events import clinic_settings, _get
        st["events_on"] = _get(clinic_settings(cid), "GHL_EVENTS").lower() == "app"
    except Exception:
        st["events_on"] = False
    st["events_unknown"] = sum((ev.get("(unknown location)") or {}).get("counts", {}).values())
    return st


@bp.route("/<system>/<cid>/connect/ghl", methods=["POST"])
@needs("connect")
def connect_ghl(system, cid):
    c = _clinic_or_404(system, cid)
    st = _ghl_status(cid)
    if not st.get("ready"):
        return render_template("message.html", title="Can't connect yet", text=st.get("why")), 400
    oauth, _ = _program()
    if request.form.get("action") == "disconnect":
        oauth.disconnect(cid)
        store.audit(current_user()["email"], "disconnected GHL", cid)
        return redirect(url_for("dashboard.config", system=system, cid=cid))
    state = secrets.token_urlsafe(24)
    session["ghl_connect"] = {"state": state, "cid": cid, "system": system, "at": time.time()}
    store.audit(current_user()["email"], "started GHL connect", c["id"])
    return redirect(oauth.install_url(_callback_url(), state))


@bp.route("/connect/crm/callback")
@needs("connect")
def ghl_callback():
    pend = session.pop("ghl_connect", None) or {}
    state, code = request.args.get("state", ""), request.args.get("code", "")
    who = current_user()["email"]

    def fail(text, code_=400):
        store.audit(who, "GHL connect failed", f"{pend.get('cid', '?')}: {text[:150]}")
        return render_template("message.html", title="GHL wasn't connected", text=text), code_
    if not pend or not state or not hmac.compare_digest(state, pend.get("state", "")):
        return fail("This link doesn't match a Connect GHL you started here. Start again from the clinic's "
                    "configuration tab.")
    if time.time() - float(pend.get("at") or 0) > 900:
        return fail("That took more than 15 minutes. Start again from the clinic's configuration tab.")
    if request.args.get("error") or not code:
        return fail(f"GHL didn't approve: {request.args.get('error_description') or request.args.get('error') or 'no code'}.")
    oauth, _ = _program()
    cid = pend["cid"]
    c = clinics.info(cid, fresh=True)
    expected = clinics.setting(c, "GHL_LOCATION_ID")
    try:
        rec = oauth.exchange(code, _callback_url())
        if expected and rec["location_id"] != str(expected):
            return fail(f"The sub-account chosen in GHL ({rec['location_id']}) isn't {c['name']}'s "
                        f"({expected}). Nothing was saved. Start again and pick {c['name']}'s sub-account.")
        from .events import clinic_for
        other = clinic_for(rec["location_id"])
        if other and other != cid:            # one GHL sub-account belongs to ONE clinic: never write into another's
            return fail(f"The sub-account chosen in GHL ({rec['location_id']}) already belongs to the clinic "
                        f"'{other}'. Nothing was saved. Start again and pick {c['name']}'s own sub-account. If GHL "
                        f"only offers that one, the GHL user you're signed in as can't see {c['name']}'s "
                        f"sub-account, or it isn't in Profound's agency (see the note on the setup page).")
        name = oauth.check(rec["access_token"], rec["location_id"])
        oauth.save(cid, rec, who)
    except Exception as e:
        return fail(str(e)[:300])
    store.audit(who, "connected GHL", f"{cid}: {rec['location_id']}")
    try:
        reg = _registry()
        if reg.get(cid):
            reg.update_settings(cid, {"CFG_GHL_LOCATION_ID": rec["location_id"]})
            clinics._cache.pop(cid, None)
            return redirect(url_for("dashboard.clinic_setup", cid=cid))
    except Exception:
        pass
    return render_template("message.html", title="GHL connected",
                           text=f"{c['name']} is connected to the GHL sub-account \"{name}\". The token is saved "
                                f"encrypted and refreshes itself.",
                           back=url_for("dashboard.config", system=pend.get("system"), cid=cid))


# ── phase 3: the connection form (add a clinic from the dashboard) ─────────────────────────────────────────────

STAGE_FIELDS = [("GHL_STAGE_ID_NEW_APPOINTMENT", "Column for a booked appointment", True),
                ("GHL_STAGE_ID_TREATMENT_STARTED", "Column for treatment started", False),
                ("GHL_STAGE_ID_EXISTING_PATIENT", "Column for an existing patient", False),
                ("GHL_STAGE_ID_NO_SHOW", "Column for a no-show", False)]
STAGE_GUESS = {"GHL_STAGE_ID_NEW_APPOINTMENT": "appointment booked", "GHL_STAGE_ID_TREATMENT_STARTED": "treatment started",
               "GHL_STAGE_ID_EXISTING_PATIENT": "existing patient", "GHL_STAGE_ID_NO_SHOW": "no show"}


def _saved(cid, warn=""):
    """A successful save, as the page says it (Dec 2): just "Saved", unless something still needs doing (the clinic
    couldn't restart, or a setting on Render wins): then "Saved." and what to do."""
    applied = _apply(cid)
    more = [x for x in ((applied if applied.startswith("NOT applied") else ""), warn) if x]
    return "Saved. " + " ".join(more) if more else "Saved"


def _apply(cid):
    """Restarts a dashboard clinic after a save (only that clinic). Returns the sentence for the page."""
    try:
        done, why = _registry().apply(cid)
    except Exception as ex:
        done, why = False, str(ex)[:150]
    clinics._cache.pop(cid, None)
    if done:
        store.audit(current_user()["email"], "restarted clinic for new settings", cid)
        return "Applied: the clinic restarted with the new settings (the other clinics weren't touched)."
    if why:
        return f"NOT applied yet: the clinic couldn't restart ({why}). Tell Profound."
    return "It's used when the clinic is started."


def _registry():
    _program()
    import clinic_registry
    return clinic_registry


def _ghl_get(cid, path, params=None, version=None):
    import requests
    oauth, _ = _program()
    r = requests.get(oauth.API + path, params=params or {}, timeout=30,
                     headers={"Authorization": f"Bearer {oauth.access_token(cid)}", "Version": version or "2021-07-28",
                              "Accept": "application/json"})
    if r.status_code >= 400:
        try:
            code = (r.json() or {}).get("canonicalCode")
        except Exception:
            code = None
        raise RuntimeError(f"GHL answered HTTP {r.status_code}" + (f" ({code})" if code else ""))
    return r.json() or {}


# One click = one clinic (Dec 7: "Save and continue" clicked twice while the page was slow added a second, unfinished
# Trio Dentistry). Each opening of the form carries a one-time code; the code a clinic was added with leads back to
# that clinic, so the same form sent again opens it instead of adding another. A refused try doesn't use the code up.
_ADD_ONCE = {}                      # one-time code -> the clinic it added (newest last; the oldest are dropped)
_ADD_ONCE_LOCK = threading.Lock()   # two clicks at the same moment: the second waits for the first, then finds it


@bp.route("/clinics/new", methods=["GET", "POST"])
@needs("connect")
def clinic_new():
    st = _ghl_status("_new")
    ready, why = st.get("ready"), st.get("why")
    error, f = None, {}
    if request.method == "POST" and ready:
        f = request.form
        pms = f.get("pms", "")
        reg = _registry()
        secret = {k: f.get(k, "") for k in reg.PMS_SECRETS.get(pms, [])}
        plain = {k: f.get(k, "") for k in reg.PMS_PLAIN.get(pms, [])}
        once = str(f.get("once", ""))[:64]
        with _ADD_ONCE_LOCK:
            done = _ADD_ONCE.get(once) if once else None
            if done and reg.get(done):                      # already added by this form: open it, add nothing
                return redirect(url_for("dashboard.clinic_setup", cid=done))
            try:
                if not f.get("name", "").strip():
                    raise ValueError("type the clinic's name")
                cid = reg.add(reg.make_id(f.get("name", ""), pms), f.get("name", ""), pms, plain, secret,
                              current_user()["email"])
            except ValueError as e:
                error = str(e)[:300]
            else:
                if once:
                    _ADD_ONCE[once] = cid
                    while len(_ADD_ONCE) > 200:
                        _ADD_ONCE.pop(next(iter(_ADD_ONCE)))
                store.audit(current_user()["email"], "added clinic", f"{cid} ({pms})")
                try:
                    reg.connect(cid)          # its computer can connect right away (Dec 22)
                except Exception as ex:
                    print(f"WARNING: [{cid}] its computer can't connect yet ({str(ex)[:150]})", flush=True)
                clinics._cache.pop(cid, None)
                return redirect(url_for("dashboard.clinic_setup", cid=cid))
    if not f:   # the top bar's "Add a clinic" menu picks the kind (?pms=)
        pms = request.args.get("pms", "")
        f = {"pms": pms if pms in ("opendental", "oryx", "ghl_only") else "opendental"}
    once = (f.get("once") if error else None) or secrets.token_urlsafe(16)   # a refused try keeps its code
    return render_template("clinic_new.html", ready=ready, ready_why=why, error=error, f=f, once=once)


_PIPELINES = {}   # cid -> (time, the GHL sub-account's pipelines as Setup shows them)


def _setup_page(cid, error=None, note=None, key_link_url=None, login=None, booking=None):
    reg = _registry()
    e = reg.get(cid)
    if not e:
        abort(404)
    if login is None and _has_login(cid, e.get("pms")):   # Dec 7: the practice system's login, each value editable
        login = _login_ctx(cid, e["pms"])
    if booking is None:
        booking = _setup_booking(cid)
    s = dict(e.get("settings") or {})
    for k, v in list(s.items()):   # a clinic moved from Render may keep its Render spelling (no CFG_): show what it
        if not k.startswith("CFG_") and v and not s.get("CFG_" + k):   # really uses, never a guess (Dec 2)
            s["CFG_" + k] = v
    ghl = _ghl_status(cid)
    pipelines, perr, location_name = [], None, None
    if ghl.get("connected"):
        hit = _PIPELINES.get(cid)   # (Dec 17) kept 5 minutes: GHL was asked on every open of the Setup page
        if hit and time.time() - hit[0] < 300 and not request.args.get("refresh"):
            pipelines = hit[1]
        else:
            try:
                data = _ghl_get(cid, "/opportunities/pipelines", {"locationId": ghl["location_id"]})
                pipelines = [{"id": p.get("id"), "name": p.get("name"),
                              "stages": sorted(p.get("stages") or [], key=lambda x: x.get("position", 0))}
                             for p in data.get("pipelines") or []]
                _PIPELINES[cid] = (time.time(), pipelines)
            except Exception as ex:
                perr = str(ex)[:200]
    guess = {}
    for key, word in STAGE_GUESS.items():
        guess[key] = next((st["id"] for p in pipelines if p["id"] == (s.get("CFG_GHL_PIPELINE_ID") or
                           (pipelines[0]["id"] if pipelines else "")) for st in p["stages"]
                           if word in str(st.get("name", "")).lower()), "")
    import launcher
    try:
        _shared, own = launcher.split_environment(cid, launcher.clinic_ids(os.environ), os.environ)
        missing = launcher.missing_settings(own)
    except Exception as ex:
        missing = [str(ex)[:120]]
    if not ghl.get("connected") and "Connect GHL" not in missing:
        missing = ["Connect GHL"] + [m for m in missing if m != "GHL_LOCATION_ID"]
    is_od = e.get("pms") == "opendental"
    by_computer = (is_od and not reg.needs_key(cid)) or (e.get("pms") == "oryx" and bool(reg.agent_token(cid)))
    if by_computer and not (clinics.agent_status(cid) or {}).get("online"):
        missing = missing + ["Connect the clinic's computer"]
    booking_only = e.get("pms") == "ghl_only"   # (its calendars are picked on its booking forms, not here)
    try:   # the clinic's tabs stay on its Setup page: a normal tab (Dec 1; every clinic since Dec 2)
        c = clinics.info(cid)
    except Exception:
        c = None
    return render_template("clinic_setup.html", tab="setup", booking_only=booking_only, c=c, cid=cid, e=e, s=s, ghl=ghl,
                           computer=clinics.agent_status(cid) if by_computer else None, by_computer=by_computer,
                           ago_text=_ago_seconds,
                           key_link=keylinks.state(cid) if is_od else None, key_link_url=key_link_url,
                           has_key=is_od and bool(_customer_key(cid)), is_od=is_od, pipelines=pipelines, pipelines_error=perr,
                           stage_fields=STAGE_FIELDS, guess=guess, missing=missing, is_running=reg.running(cid), was_stopped=reg.stopped(cid),
                           location_name=location_name, error=error, note=note,
                           gl=golive.load(cid), gl_job=golive.job(cid), gl_output=golive.output(cid),
                           gl_view=output_view.view(golive.job(cid), golive.output(cid)),
                           gl_not_yet=golive.can_start(cid), today=clinics.clinic_today(cid).isoformat(),
                           year_ago=(clinics.clinic_today(cid) - timedelta(days=365)).isoformat(),
                           **(login or {}), **_as_setup_part(booking))


def _setup_booking(cid):
    """The Online booking part of the Setup page (Dec 7), or None (no booking for this clinic, or it can't be read:
    the Setup steps still show)."""
    me = current_user()
    if not can("booking", me):
        return None
    try:
        c = clinics.info(cid)
        if c.get("system_key") not in ("ghl_only", "opendental", "oryx"):
            return None
        cur, ch, chairs, _reg, registered = _booking_state(c, cid)
        return _booking_ctx(c, cid, me, cur, ch, chairs, registered,
                            note="Saved" if request.args.get("saved") and not request.args.get("alerts") else None)
    except Exception as ex:
        log_problem = str(ex)[:200]
        return {"booking_broken": log_problem}


def _as_setup_part(ctx):
    """The booking page's values for the Setup page: its own error / note / tab kept apart from Setup's."""
    if not ctx:
        return {"has_booking": False}
    if ctx.get("booking_broken"):
        return {"has_booking": False, "booking_broken": ctx["booking_broken"]}
    out = {k: v for k, v in ctx.items() if k not in ("error", "note", "tab", "c")}
    out.update(has_booking=True, booking_error=ctx.get("error"), booking_note=ctx.get("note"))
    return out


_GHL_NAMES = {}   # cid -> (time, {calendar id: its name in GHL})


def _ghl_calendar_names(cid):
    """{GHL calendar id: its name in GHL} of the clinic's sub-account, to show which calendar each chair is linked to.
    Read at most every 5 minutes; {} when GHL can't be reached (the screens still work, just without the names)."""
    hit = _GHL_NAMES.get(cid)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    try:
        ghl = _ghl_status(cid)
        names = {x["id"]: x["name"] for x in _location_calendars(cid, ghl["location_id"])} \
            if ghl.get("connected") and ghl.get("location_id") else {}
    except Exception:
        names = {}
    _GHL_NAMES[cid] = (time.time(), names)
    return names


def _chair_calendar_ids(c):
    """{chair (op, as text): its GHL calendar id} from the clinic's calendar list (CALENDAR_MAP)."""
    cmap = ((c.get("settings") or {}).get("CALENDAR_MAP") or {}).get("value") or []
    return {str(x["op"]): x.get("ghl_calendar_id") or "" for x in cmap if isinstance(x, dict) and "op" in x}


def _location_calendars(cid, location_id):
    """[{id, name, user}] of the GHL sub-account's calendars (GHL's calendars API wants version 2021-04-15). user: the
    calendar's team member a booking is assigned to (its primary one, else the first; "" when it has none). GHL
    refuses a booking on a team calendar without one ("assignedUserId is missing")."""
    data = _ghl_get(cid, "/calendars/", {"locationId": location_id}, version="2021-04-15")
    out = []
    for c in data.get("calendars") or []:
        if not c.get("id"):
            continue
        team = [m for m in c.get("teamMembers") or [] if isinstance(m, dict) and m.get("userId")]
        user = next((m["userId"] for m in team if m.get("isPrimary")), team[0]["userId"] if team else "")
        out.append({"id": c["id"], "name": str(c.get("name") or c["id"]), "user": user,
                    "team": [m["userId"] for m in team]})
    return out


@bp.route("/clinics/<cid>/setup")
@needs("connect")
def clinic_setup(cid):
    return _setup_page(cid)


def _pipeline_values(cid, form):
    """(the settings, the pipeline's name, None) from the Pipeline and columns fields, or (None, None, the reason)."""
    pipe = form.get("pipeline", "")
    try:
        data = _ghl_get(cid, "/opportunities/pipelines", {"locationId": _ghl_status(cid).get("location_id")})
    except Exception as ex:
        return None, None, f"Couldn't read the pipelines from GHL: {str(ex)[:200]}"
    p = next((p for p in data.get("pipelines") or [] if p.get("id") == pipe), None)
    if not p:
        return None, None, "That pipeline isn't in this clinic's GHL."
    in_pipe = {st.get("id") for st in p.get("stages") or []}
    plain = {"CFG_GHL_PIPELINE_ID": pipe}
    for key, label, req in STAGE_FIELDS:
        v = form.get(key, "")
        if v and v not in in_pipe:
            return None, None, f"\"{label}\" must be a column of the pipeline \"{p.get('name')}\"."
        if req and not v:
            return None, None, f"\"{label}\" is needed."
        plain["CFG_" + key] = v
    if form.get("INTEGRATION_START"):
        plain["CFG_INTEGRATION_START"] = form["INTEGRATION_START"][:10]
    return plain, p.get("name"), None


@bp.route("/clinics/<cid>/pipeline", methods=["POST"])
@needs("connect")
def clinic_pipeline(cid):
    reg = _registry()
    reg.get(cid) or abort(404)
    plain, pname, why = _pipeline_values(cid, request.form)
    if why:
        return _setup_page(cid, error=why)
    p = {"name": pname}
    reg.update_settings(cid, plain)
    clinics._cache.pop(cid, None)
    store.audit(current_user()["email"], "set clinic pipeline", f"{cid}: {p.get('name')}")
    return _setup_page(cid, note=_saved(cid))


@bp.route("/clinics/<cid>/move", methods=["GET", "POST"])
@needs("connect")
def clinic_move_page(cid):
    """Profound admin: move a clinic set up on Render into the dashboard (clinic_move.py). Names only, never values."""
    import clinic_move
    import launcher
    reg = _registry()
    if not reg.available():
        abort(404)
    e = reg.get(cid)
    if not e and cid not in launcher.clinic_ids(os.environ):
        abort(404)
    me = current_user()
    error = note = None
    if request.method == "POST":
        action = request.form.get("action")
        if action == "move":
            if request.form.get("confirm", "").strip().lower() != cid:
                error = f"Type the clinic id ({cid.upper()}) to confirm the move."
            else:
                try:
                    shown = clinics.info(cid)["name"]   # the name the dashboard shows now: kept
                except Exception:
                    shown = None
                why = clinic_move.move(cid, me["email"], os.environ, name=shown)
                if why:
                    error = f"Not moved: {why}."
                else:
                    store.audit(me["email"], "moved clinic to the dashboard",
                                f"{cid}: " + ", ".join(sorted((reg.get(cid) or {}).get("settings") or {}))[:900])
                    clinics._cache.pop(cid, None)
                    note = "Moved. The clinic keeps running exactly as before: Render still wins until its lines there are deleted."
        elif action == "undo":
            why = clinic_move.undo(cid, me["email"], os.environ)
            if why:
                error = f"Not undone: {why}."
            else:
                store.audit(me["email"], "undid clinic move", cid)
                clinics._cache.pop(cid, None)
                note = "Undone: the clinic is a Render clinic again (it never stopped using its Render settings)."
        e = reg.get(cid)
    moved = (e or {}).get("moved_from_render")
    ctx = {"cid": cid, "e": e, "moved": moved, "error": error, "note": note}
    if e and not moved:
        ctx["already"] = True
    elif moved:
        left = clinic_move.leftovers(cid, os.environ)
        ctx.update(left=left, diffs=clinic_move.differences(cid, os.environ),
                   can_undo=bool(left["file"] or left["variables"]) and not (moved.get("had_file") and not left["file"]))
    else:
        ctx["pv"] = clinic_move.preview(cid, os.environ)
    try:
        ctx["c"] = clinics.info(cid)
    except Exception:
        ctx["c"] = None
    return render_template("clinic_move.html", tab="move", **ctx)


@bp.route("/clinics/<cid>/start", methods=["POST"])
@needs("connect")
def clinic_start(cid):
    reg = _registry()
    reg.get(cid) or abort(404)
    not_yet = golive.can_start(cid)                 # a passed check and a finished preview come first
    if not_yet:
        return _setup_page(cid, error=f"Not started: {not_yet}.")
    why = reg.start(cid)
    store.audit(current_user()["email"], "approved and started clinic" if not why else "clinic didn't start",
                f"{cid} {why}"[:200])
    ev = ""
    if not why and (reg.get(cid).get("settings") or {}).get("CFG_PMS", "opendental") == "opendental":
        res = golive.od_events_auto(cid, golive.public_base(request))   # Open Dental -> this clinic, automatic
        ev = " Its computer sends Open Dental's changes here." if res.get("own_computer") else (
              " Open Dental now sends its appointment changes here." + (
                  "" if res.get("workstation") else
                  " Its eConnector computer isn't known yet, so for now every computer with Open Dental open sends a "
                  "copy of each change (the sync ignores the copies). It's set by itself once Open Dental names it "
                  "(checked after each deploy and every night).") if res.get("ok") else
              " Open Dental's instant updates couldn't be set up yet: changes still arrive, a few minutes later. "
              "It's tried again automatically after the next deploy and every night.")
        if not res.get("own_computer"):
            store.audit(current_user()["email"], "set Open Dental events", f"{cid}: {'ok' if res.get('ok') else 'failed'}")
    return _setup_page(cid, error=f"Not started: {why}." if why else None,
                       note=None if why else "Started." + ev + " Next: Online booking (clinic details, chairs, "
                                             "hours), then a test booking.")


# ── check the connection, preview the first start, import past appointments (Setup page) ───────────────────

@bp.route("/clinics/<cid>/check", methods=["POST"])
@needs("connect")
def clinic_check(cid):
    _registry().get(cid) or abort(404)
    ok, items = golive.check(cid, current_user()["email"])
    store.audit(current_user()["email"], "checked clinic connection", f"{cid}: {'all green' if ok else 'problems'}")
    return _setup_page(cid, note="Connection check: all green." if ok else None,
                       error=None if ok else "Connection check: something needs fixing (see step 4).")


@bp.route("/clinics/<cid>/preview", methods=["POST"])
@needs("connect")
def clinic_preview(cid):
    _registry().get(cid) or abort(404)
    if not golive.check_passed(cid):
        return _setup_page(cid, error="Run the connection check first: it must be all green.")
    why = golive.start_job(cid, "preview", [], current_user()["email"])
    store.audit(current_user()["email"], "previewed first start" if not why else "preview not started", cid)
    return _setup_page(cid, error=f"Not started: {why}." if why else None,
                       note=None if why else "Preview running: it reads only and takes a few minutes. This page "
                                             "refreshes by itself.")


@bp.route("/clinics/<cid>/import", methods=["POST"])
@needs("connect")
def clinic_import(cid):
    import re as _re
    _registry().get(cid) or abort(404)
    mode = request.form.get("mode", "dry")
    frm, to = request.form.get("from", "").strip(), request.form.get("to", "").strip()
    if not (_re.fullmatch(r"\d{4}-\d{2}-\d{2}", frm) and _re.fullmatch(r"\d{4}-\d{2}-\d{2}", to)) or frm > to:
        return _setup_page(cid, error="Import: pick a From date before the To date.")
    if not golive.check_passed(cid):
        return _setup_page(cid, error="Run the connection check first: it must be all green.")
    args = ["--from", frm, "--to", to]
    if mode in ("three", "all"):
        if not golive.dry_run_matches(cid, frm, to):
            return _setup_page(cid, error="Run the dry run for these exact dates first, and read its result.")
        if mode == "all" and not golive.three_done(cid, frm, to):
            return _setup_page(cid, error="Apply to 3 patients first (same dates), and check them in GHL.")
        args += ["--apply"] + (["--limit", "3"] if mode == "three" else [])
    why = golive.start_job(cid, "import", args, current_user()["email"])
    what = {"dry": "import dry run", "three": "import applied to 3 patients", "all": "import applied to all"}[mode]
    store.audit(current_user()["email"], what if not why else "import not started", f"{cid} {frm}..{to}")
    return _setup_page(cid, error=f"Not started: {why}." if why else None,
                       note=None if why else f"Started: {what}. This page refreshes by itself until it's done.")


@bp.route("/clinics/<cid>/rename", methods=["POST"])
@needs("connect")
def clinic_rename(cid):
    """A dashboard clinic's display name ("demo dental" -> "Demo Dental"): nothing else changes."""
    reg = _registry()
    reg.get(cid) or abort(404)
    try:
        reg.rename(cid, request.form.get("name", ""))
    except ValueError as e:
        return _setup_page(cid, error=f"Not renamed: {e}.")
    clinics._cache.pop(cid, None)
    store.audit(current_user()["email"], "renamed clinic", f"{cid}: {request.form.get('name', '')[:80]}")
    return _setup_page(cid, note="Renamed. The new name shows everywhere in the dashboard.")


LOGIN_SYSTEM = {"opendental": "Open Dental", "oryx": "Oryx"}


def _has_login(cid, pms):
    """The clinic signs in to its practice system with something kept here: Oryx's login, or an Open Dental customer key.
    (An Open Dental clinic added since Dec 22 has none: its own computer does everything.)"""
    if pms == "oryx":                    # Dec 30: read by its own computer; an old sign-in isn't used any more
        return not _registry().agent_token(cid)
    return (pms == "opendental" and (not _added_here(cid) or _registry().needs_key(cid)))


def _login_pms(cid):
    """The practice system whose login this clinic has ("opendental" / "oryx"), or None."""
    e = _registry().get(cid)
    pms = (e or {}).get("pms")
    if not pms:
        try:
            pms = clinics.info(cid).get("system_key")
        except Exception:
            pms = None
    return pms if pms in LOGIN_SYSTEM else None


def _login_ctx(cid, pms, shown=None, note=None, error=None):
    """The practice-system login card's values (Dec 7): each value as the clinic's program uses it, and where from."""
    reg = _registry()
    rows = []
    for name, label, hidden in reg.LOGIN_FIELDS[pms]:
        try:
            value = reg.effective(cid, name)
        except Exception:
            value = ""
        rows.append({"name": name, "label": label, "hidden": hidden, "value": value, "source": reg.login_source(cid, name)})
    return {"login": rows, "login_cid": cid, "login_system": LOGIN_SYSTEM[pms], "login_shown": shown,
            "login_note": note, "login_error": error}


@bp.route("/clinics/<cid>/login", methods=["GET", "POST"])
@needs("connect")
def pms_login(cid):
    """Profound admin: the clinic's practice-system login (Dec 7): Show a hidden value (logged), or change one."""
    import launcher
    reg = _registry()
    if not reg.get(cid) and cid not in launcher.clinic_ids(os.environ):
        abort(404)
    pms = _login_pms(cid)
    if not pms:
        abort(404)
    shown = note = error = None
    if request.method == "POST":
        field = request.form.get("field", "")
        labels = {n: lbl for n, lbl, _h in reg.LOGIN_FIELDS[pms]}
        if field not in labels:
            abort(400)
        what = f"the {LOGIN_SYSTEM[pms]} {labels[field].lower()}"
        if request.form.get("action") == "show":
            shown = field
            store.audit(current_user()["email"], f"viewed {what}", cid)
            if request.headers.get("X-Requested-With") == "fetch":   # the eye button: just the value, no reload
                try:
                    return jsonify(value=reg.effective(cid, field))
                except Exception:
                    return jsonify(value=""), 500
        elif request.form.get("action") == "save":
            try:
                reg.set_login(cid, field, request.form.get("value", ""))
            except ValueError as e:
                error = f"Not saved: {e}."
            else:
                store.audit(current_user()["email"], f"changed {what}", cid)
                clinics._cache.pop(cid, None)
                note = (_saved(cid) if reg.get(cid) else "Saved")   # a dashboard clinic restarts to use it
        else:
            abort(400)
    elif reg.get(cid):
        return redirect(url_for("dashboard.clinic_setup", cid=cid) + "#pmslogin")
    ctx = _login_ctx(cid, pms, shown, note, error)
    if reg.get(cid):
        return _setup_page(cid, login=ctx)
    return render_template("pms_login.html", c=clinics.info(cid), tab="login", **ctx)


@bp.route("/clinics/<cid>/stop", methods=["POST"])
@needs("connect")
def clinic_stop(cid):
    reg = _registry()
    reg.get(cid) or abort(404)
    if request.form.get("confirm", "").strip().lower() != cid:
        return _setup_page(cid, error=f"To stop it, type its id ({cid}) in the box first.")
    why = reg.stop(cid)
    store.audit(current_user()["email"], "stopped clinic" if not why else "clinic didn't stop", f"{cid} {why}"[:200])
    return _setup_page(cid, error=f"Not stopped: {why}." if why else None,
                       note=None if why else "Stopped: its sync is off. It stays stopped, also after a deploy, until "
                                             "you press Start on this page (or remove it below).")


@bp.route("/clinics/<cid>/remove", methods=["POST"])
@needs("connect")
def clinic_remove(cid):
    reg = _registry()
    reg.get(cid) or abort(404)
    if request.form.get("confirm", "").strip().lower() != cid:
        return _setup_page(cid, error=f"To remove it, type its id ({cid}) in the box first.")
    if (reg.get(cid).get("settings") or {}).get("CFG_PMS", "opendental") == "opendental":
        # Open Dental stops sending this clinic's appointment changes to the server (its own addresses only)
        res = golive.od_events(cid, "drop", golive.public_base(request))
        if not res.get("own_computer"):
            store.audit(current_user()["email"], "removed Open Dental events", f"{cid}: {'ok' if not res.get('error') else 'failed'}")
    # Dec 27: the program on its computer goes too (agent_removal). Noted before its token is deleted; taken back when the
    # clinic stays.
    import agent_removal
    note, computer = "", clinics.agent_status(cid) or {}
    if request.form.get("program_shown") and request.form.get("program") and not reg.running(cid):
        note = agent_removal.ask(cid, reg.get(cid).get("name") or cid, reg.agent_token(cid), current_user()["email"],
                                 computer.get("computer") or "", computer.get("version") or "")
    try:
        why = reg.remove(cid)
    except Exception:
        if note:
            agent_removal.cancel(note)
        raise
    if why:
        if note:
            agent_removal.cancel(note)
        return _setup_page(cid, error=f"Not removed: {why}.")
    clinics._cache.pop(cid, None)
    golive.reset(cid)
    if keylinks.cancel(cid):                     # its key link stops at once (an id is never reused while it could work)
        store.audit(current_user()["email"], "cancelled a key link", f"{cid} (clinic removed)")
    store.audit(current_user()["email"], "removed clinic", cid + (" (and the program on its computer)" if note else ""))
    more = ""
    if note and computer.get("last_seen"):
        more = (" The Profound program on its computer is too old to remove itself: take it off there by hand." if
                agent_removal.too_old(computer.get("version")) else
                " The Profound program on its computer removes itself in a few minutes, or when that computer is on again. "
                "You can follow it on the Clinic program page.")
    return render_template("message.html", title="Clinic removed",
                           text=f"{cid} was removed: its settings, keys and GHL connection are deleted. Its saved files "
                                f"on the server's disk are kept." + more, back=url_for("dashboard.clinic_new"))


@bp.route("/clinics/<cid>/new-secret", methods=["POST"])
@needs("connect")
def clinic_new_secret(cid):
    reg = _registry()
    reg.get(cid) or abort(404)
    reg.new_webhook_secret(cid)
    store.audit(current_user()["email"], "new webhook secret", cid)
    used = "the dashboard's" if reg.effective(cid, "WEBHOOK_SECRET") == reg.settings_of(cid).get("WEBHOOK_SECRET") \
        else "the one on Render (a variable or the Secret File), which wins"
    return _setup_page(cid, note=f"A new webhook secret was made. This clinic uses {used}. {_apply(cid)} Nothing else "
                                 f"to change: Open Dental's events and the GHL app don't use it.")


# ── the customer key link: a 48-hour page that shows a new Open Dental clinic its key and how to add it ──

def _customer_key(cid):
    """The Open Dental customer key this dashboard clinic really uses: one set on Render (a variable or the Secret
    File) wins, else the one saved here (read fresh, so a key changed after the link was made shows the new one)."""
    reg, name = _registry(), "OPENDENTAL_CUSTOMER_KEY"
    try:
        env_name = reg._prefix(cid) + name
        if env_name in os.environ and env_name not in reg._FROM_REGISTRY:
            return os.environ[env_name]
        if name in reg._file_names(cid, os.environ):
            return reg.effective(cid, name)
        return (reg.settings_of(cid) or {}).get(name, "") or ""
    except Exception:
        return ""


def _developer_key(cid):
    try:
        return _registry().effective(cid, "OPENDENTAL_DEVELOPER_KEY") or os.environ.get("OPENDENTAL_DEVELOPER_KEY", "")
    except Exception:
        return os.environ.get("OPENDENTAL_DEVELOPER_KEY", "")


def _key_link_ok(cid):
    e = _registry().get(cid) if _added_here(cid) else None
    return bool(e and e.get("pms") == "opendental" and _customer_key(cid))


@bp.route("/clinics/<cid>/key-link", methods=["POST"])
@needs("connect")
def key_link_make(cid):
    if not _key_link_ok(cid):
        abort(404)
    code = keylinks.make(cid, current_user()["email"])
    store.audit(current_user()["email"], "made a key link", cid)
    # shown in this answer only: never kept in the session (its cookie is signed, not hidden)
    return _setup_page(cid, key_link_url=golive.public_base(request) + url_for("dashboard.key_guide", code=code))


@bp.route("/clinics/<cid>/key-link/cancel", methods=["POST"])
@needs("connect")
def key_link_cancel(cid):
    if keylinks.cancel(cid):
        store.audit(current_user()["email"], "cancelled a key link", cid)
    return redirect(url_for("dashboard.clinic_setup", cid=cid))


def _key_page(code, test=False):
    cid = keylinks.find(code)
    e = None
    try:
        e = _registry().get(cid) if cid and _added_here(cid) else None
    except Exception:
        e = None
    key = _customer_key(cid) if e and e.get("pms") == "opendental" else ""
    if not key:
        resp = make_response(render_template("key_expired.html"), 404)
    else:
        result = None
        if test:
            if keylinks.allow_test(cid):
                ok, msg = odkey.check(_developer_key(cid), key)
                keylinks.record_test(cid, ok, msg)
                store.audit("clinic (key link)", "key tested", f"{cid}: {'ok' if ok else 'failed'}")
                result = {"ok": ok, "msg": msg}
            else:
                result = {"ok": False, "msg": "Too many tries: wait a minute."}
        elif not (keylinks.state(cid) or {}).get("opened"):     # once per link: reloads and link previews don't add more
            keylinks.mark_opened(cid)
            store.audit("clinic (key link)", "key link opened", cid)
        st = keylinks.state(cid) or {}
        resp = make_response(render_template("key_guide.html", name=e.get("name") or cid, key=key, code=code,
                                             expires_text=_ui.date_time(st.get("expires") or time.time()), result=result))
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    resp.headers["Referrer-Policy"] = "no-referrer"
    return resp


@bp.route("/key/<code>")
def key_guide(code):
    return _key_page(code)


@bp.route("/key/<code>/test", methods=["GET", "POST"])
def key_test(code):
    if request.method == "GET":                # a reload or a bookmark of the test address: back to the page
        return redirect(url_for("dashboard.key_guide", code=code))
    return _key_page(code, test=True)


def _sign_in_url(clinic=None):
    """The full sign-in address: the clinic's own page for a clinic account, the general one otherwise."""
    base = (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or request.url_root).rstrip("/")
    path = url_for("dashboard.clinic_login", cid=clinic) if clinic else url_for("dashboard.login")
    return base + path


def welcome_message(email, role, clinic=None, password=""):
    """A message the admin can copy and send to the new account's owner: the sign-in address (the clinic's own page
    for a clinic account), the email and the one-time password (Patrice, Nov 30: in the message). The password
    works once: at the first sign-in they must choose their own."""
    url = _sign_in_url(clinic)
    if clinic:
        name = clinics.info(clinic)["name"]
        return (f"Hi {name} team,\n\n"
                f"You now have access to the Profound dashboard, where you can see your clinic's numbers: your "
                f"production and what came from our marketing.\n\n"
                f"Sign in here: {url}\n"
                f"Email: {email}\n"
                f"One-time password: {password}\n\n"
                f"This password works only for your first sign-in. When you sign in, you'll be asked to choose your "
                f"own password, and the one-time password stops working.\n\n"
                f"Profound Marketing")
    return (f"Hi,\n\n"
            f"You now have an account on the Profound Connector dashboard.\n\n"
            f"Sign in here: {url}\n"
            f"Email: {email}\n"
            f"One-time password: {password}\n\n"
            f"This password works only for your first sign-in. When you sign in, you'll be asked to choose your own "
            f"password, and the one-time password stops working.")


@bp.route("/email-sending", methods=["GET", "POST"])
@needs("users")
def email_sending():
    """Admin > Email sending (Dec 5): the Resend API key for the bookings' BCC copies (kept encrypted in the vault,
    never shown again), the From address and name; a test email; removing the key. Profound admins only."""
    import email_sender
    me = current_user()
    error = note = None
    if request.method == "POST":
        action = request.form.get("action")
        try:
            if action == "save":
                email_sender.save(request.form.get("resend_key", ""), request.form.get("from_email", ""),
                                  request.form.get("from_name", ""), me["email"])
                store.audit(me["email"], "email sending: saved", "Resend key and From"
                            if request.form.get("resend_key", "").strip() else "From only")
                note = "Saved."
            elif action == "test":
                ok, why = email_sender.send(me["email"], "Test email from the Profound Connector",
                                            "This is a test of the bookings' email sending (Resend).")
                store.audit(me["email"], "email sending: test", "sent" if ok else why[:200])
                if ok:
                    note = f"Test email sent to {me['email']}."
                else:
                    error = f"Not sent: {why}"
            elif action == "remove":
                email_sender.remove()
                store.audit(me["email"], "email sending: key removed", "")
                note = "Key removed: the BCC copies stop until a key is saved again."
        except ValueError as e:
            error = str(e)
        except Exception as e:
            error = f"Couldn't save it ({e.__class__.__name__}): is the vault set up on Render?"
    s = email_sender.settings()
    return render_template("email_sending.html", s=s, error=error, note=note,
                           default_from=email_sender.DEFAULT_FROM, default_name=email_sender.DEFAULT_NAME)


@bp.route("/clinic-program", methods=["GET", "POST"])
@needs("users")
def clinic_program():
    """Dec 15: the newest program for clinic computers. Uploaded here; every clinic's computer takes it by itself."""
    _program()
    import agent_release
    path = agent_release.folder(clinics.DATA_ROOT)
    note = error = None
    if request.method == "POST":
        if current_user().get("preview"):
            abort(403)
        f = request.files.get("program")
        try:
            if not f or not f.filename:
                raise ValueError("pick the file first")
            rel = agent_release.save(path, f.filename, f.stream, current_user()["email"])
            store.audit(current_user()["email"], "uploaded a new clinic computer program", rel["version"])
            flash(f"Version {rel['version']} is ready. Every clinic's computer takes it by itself, usually within a "
                  f"few minutes and always within an hour; the list below shows each one's progress.")
            if request.headers.get("X-Requested-With") == "fetch":   # sent by the page's progress bar (ui.js)
                return jsonify(ok=True)
            return redirect(url_for("dashboard.clinic_program"))   # a reload doesn't send the file again
        except ValueError as e:
            error = f"Not uploaded: {e}."
            if request.headers.get("X-Requested-With") == "fetch":
                return jsonify(error=error), 400
    rel = agent_release.info(path)
    if rel:
        rel = dict(rel, uploaded_local=clinics.local_time(rel.get("uploaded_ts") or 0) if rel.get("uploaded_ts")
                   else rel.get("uploaded_at"))
    rows = []
    for c in clinics.all_clinics():
        if c.get("system_key") not in ("opendental", "oryx"):      # Dec 30: Oryx clinics have the program too
            continue
        st = clinics.agent_status(c["id"])
        if not st:
            continue
        v = st.get("version") or ""
        rows.append({"id": c["id"], "name": c["name"], "version": v, "online": st["online"],
                     "current": bool(rel) and agent_release.version_tuple(v) >= agent_release.version_tuple(rel["version"]),
                     "up": clinics.update_state(c["id"], st, rel["version"] if rel else "")})
    if request.args.get("status"):            # Dec 20: the page's progress lines ask every few seconds
        return jsonify(rows=[{"id": r["id"], "version": r["version"] or "?", **r["up"]} for r in rows])
    import agent_removal
    gone = [dict(e, when=clinics.local_time(e["done_at"] or e["asked_at"])) for e in agent_removal.rows()]
    return render_template("clinic_program.html", rel=rel, rows=rows, note=note, error=error, gone=gone)


@bp.route("/users", methods=["GET", "POST"])
@needs("users")
def users():
    me = current_user()
    new_pw, error, welcome = None, None, None
    if request.method == "POST":
        action, email = request.form.get("action"), request.form.get("email", "")
        try:
            if action == "add":
                role = request.form.get("role", "")
                clinic = None
                if role in CLINIC_ROLES:
                    clinic = request.form.get("clinic", "")
                    if clinic not in {c["id"] for c in clinics.all_clinics()}:
                        raise ValueError("pick the clinic this account belongs to")
                elif role not in PHASE1_ROLES:
                    raise ValueError("unknown role")
                new_pw = (store.norm_email(email), store.add_user(email, role, clinic=clinic))
                welcome = welcome_message(new_pw[0], role, clinic, new_pw[1])
                store.audit(me["email"], "added account",
                            f"{store.norm_email(email)} ({role}{', ' + clinic if clinic else ''})")
            elif action == "reset":
                new_pw = (store.norm_email(email), store.reset_password(email))
                acct = dict(store.list_users()).get(new_pw[0]) or {}
                welcome = welcome_message(new_pw[0], acct.get("role"), acct.get("clinic"), new_pw[1])
                store.audit(me["email"], "reset password", store.norm_email(email))
            elif action == "remove":
                if store.norm_email(email) == me["email"]:
                    raise ValueError("you can't remove your own account")
                store.remove_user(email)
                store.audit(me["email"], "removed account", store.norm_email(email))
            elif action in ("disable", "enable"):
                if store.norm_email(email) == me["email"]:
                    raise ValueError("you can't disable your own account")
                store.set_disabled(email, action == "disable")
                store.audit(me["email"], f"{action}d account", store.norm_email(email))
        except ValueError as e:
            error = str(e)[:1].upper() + str(e)[1:] + "."
    return render_template("users.html", accounts=store.list_users(), new_pw=new_pw, error=error, welcome=welcome,
                           phase1=sorted(PHASE1_ROLES), clinic_list=clinics.all_clinics(),
                           clinic_names={c["id"]: c["name"] for c in clinics.all_clinics()},
                           clinic_roles=CLINIC_ROLES, clinic_open=clinic_access_open())


@bp.route("/team", methods=["GET", "POST"])
@needs("team")
def team():
    """A clinic admin's own staff: add clinic accounts (front desk = viewer, or another admin), give a new first
    password, disable / enable, remove. Only accounts of THEIR clinic are listed or touched; never Profound's or another
    clinic's."""
    me = current_user()
    cid = me.get("clinic")
    new_pw, error = None, None
    mine = lambda: [(e, u) for e, u in store.list_users() if u.get("clinic") == cid and u.get("role") in CLINIC_ROLES]
    if request.method == "POST":
        try:
            if me.get("preview"):
                raise ValueError("this is a preview of a clinic account: nothing is saved")
            action, email = request.form.get("action"), store.norm_email(request.form.get("email", ""))
            if action == "add":
                role = request.form.get("role", "")
                if role not in CLINIC_ROLES:
                    raise ValueError("pick Front desk (viewer) or Clinic admin")
                try:
                    pw = store.add_user(email, role, clinic=cid)
                except ValueError as ex:
                    if "already exists" in str(ex):          # never say whose account it is
                        raise ValueError("that email can't be added here; ask Profound if it should be")
                    raise
                new_pw = (email, pw)
                store.audit(me["email"], "added account", f"{email} ({role}, {cid}) by the clinic")
            else:
                if email not in dict(mine()):
                    raise ValueError("that account isn't one of your clinic's")
                if action == "reset":
                    new_pw = (email, store.reset_password(email))
                    store.audit(me["email"], "reset password", f"{email} by the clinic")
                elif action in ("disable", "enable"):
                    if email == me["email"]:
                        raise ValueError("you can't disable your own account")
                    store.set_disabled(email, action == "disable")
                    store.audit(me["email"], f"{action}d account", f"{email} by the clinic")
                elif action == "remove":
                    if email == me["email"]:
                        raise ValueError("you can't remove your own account")
                    store.remove_user(email)
                    store.audit(me["email"], "removed account", f"{email} by the clinic")
                else:
                    raise ValueError("unknown action")
        except ValueError as e:
            error = str(e)[:1].upper() + str(e)[1:] + "."
    name = next((c["name"] for c in clinics.all_clinics() if c["id"] == cid), cid)
    return render_template("team.html", accounts=mine(), new_pw=new_pw, error=error, clinic_name=name,
                           clinic_roles=CLINIC_ROLES)


@bp.route("/preview", methods=["POST"])
@needs("users")
def preview():
    """A Profound admin looks at the dashboard as a clinic account would (no clinic account is made or changed)."""
    cid, role = request.form.get("clinic", ""), request.form.get("role", "")
    if cid not in clinics.clinic_ids() or role not in CLINIC_ROLES:
        abort(400)
    session["view_as"] = {"clinic": cid, "role": role}
    store.audit(session.get("email"), "started viewing as a clinic", f"{cid} ({store.ROLES[role]})")
    return redirect(url_for("dashboard.home"))


@bp.route("/preview/stop", methods=["POST"])
def preview_stop():
    if session.pop("view_as", None):
        store.audit(session.get("email"), "stopped viewing as a clinic")
    return redirect(url_for("dashboard.users") if session.get("email") else url_for("dashboard.login"))


@bp.errorhandler(403)
def _forbidden(e):
    return render_template("message.html", title="Not for your account",
                           text="Your role can't open this screen."), 403


# ── error pages (Dec 3): the dashboard's own layout, never Flask's bare "Bad Request" / "Not Found" ──

def _back_here():
    """Where "try again" goes: the page the person came from (this site only), else the dashboard's start."""
    ref = request.referrer or ""
    return ref if ref.startswith(request.host_url) else url_for("dashboard.home")


def _error_page(code, e=None):
    if code == 400 and getattr(e, "description", "") == "expired":
        return render_template("message.html", title="This page had expired",
                               text="Nothing was saved: the page was open for a long time. Reload it and try again.",
                               retry=_back_here()), 400
    pages = {400: ("That didn't work", "The page sent something the dashboard couldn't read. Go back and try again."),
             404: ("Page not found", "This address doesn't lead to a page of the dashboard. The link may be "
                                     "mistyped, or the page has moved."),
             405: ("That didn't work", "This page can't be used that way. Go back and try again."),
             500: ("Something went wrong", "The dashboard ran into a problem showing this page. Try again in a moment; "
                                           "if it keeps happening, tell the Profound team.")}
    title, text = pages.get(code, pages[500])
    return render_template("message.html", title=title, text=text,
                           retry=_back_here() if code in (400, 405, 500) else None), code


@bp.errorhandler(400)
def _bad_request(e):
    return _error_page(400, e)


@bp.errorhandler(404)
def _not_found(e):
    return _error_page(404, e)


@bp.errorhandler(500)
def _server_error(e):
    err = getattr(e, "original_exception", None)
    if err is not None:   # a crash in the dashboard: the owner gets an email (server_alerts.py, Dec 4)
        try:
            import server_alerts
            where = server_alerts.where_from(err)
            server_alerts.event_in_background(
                f"error:dashboard:{err.__class__.__name__}:{where}", f"dashboard: a crash ({err.__class__.__name__})",
                f"A dashboard page crashed.\nPage: {request.path[:200]}\nWhere: {where}")
        except Exception:
            pass
    return _error_page(500, e)


@bp.route("/<path:rest>", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"])
def _nowhere(rest):
    """An address under /dashboard that isn't a page: the dashboard's "Page not found" (the front door would
    otherwise pass it on to a clinic, which answers in JSON)."""
    abort(404)


# ── mounting ────────────────────────────────────────────────────────────────────────────────────────────────────

def register(app):
    """Adds /dashboard to an existing Flask app. Without DASHBOARD_SECRET_KEY the dashboard stays off (and the rest
    of the app is untouched)."""
    key = os.environ.get("DASHBOARD_SECRET_KEY", "")
    if len(key) < 32:
        print("Dashboard is OFF: set DASHBOARD_SECRET_KEY (a random string of 32+ characters).", flush=True)
        return False
    app.secret_key = key

    def _app_errors(e):   # errors found before a dashboard page is picked (a wrong method, an unknown address)
        if request.path == "/dashboard" or request.path.startswith("/dashboard/"):
            return _error_page(e.code, e)
        return e
    for code in (404, 405):
        app.register_error_handler(code, _app_errors)
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=os.environ.get("DASHBOARD_INSECURE_COOKIES") != "1",
                      SESSION_COOKIE_NAME="profound_dash")
    app.register_blueprint(bp)
    if not os.environ.get("CLINIC_ID"):          # the front door only, never inside one clinic's program
        contacts_scan.start_nightly()
        golive.od_events_after_deploy()
    from .events import events_bp             # GHL app events, observe mode (dashboard/events.py)
    app.register_blueprint(events_bp)

    # browsers also ask the site root for /favicon.ico (otherwise the tab shows a blank globe)
    def _favicon():
        return send_from_directory(os.path.join(os.path.dirname(__file__), "static"), "favicon.ico",
                                   mimetype="image/vnd.microsoft.icon", max_age=86400)
    app.add_url_rule("/favicon.ico", "dashboard_favicon", _favicon)
    return True


def create_app():
    """A stand-alone app with only the dashboard (local testing, or its own process)."""
    app = Flask(__name__)
    if not register(app):
        raise SystemExit("Set DASHBOARD_SECRET_KEY first.")

    @app.route("/")
    def _root():
        return redirect(url_for("dashboard.home"))
    return app
