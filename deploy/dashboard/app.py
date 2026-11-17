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
import os
import secrets
import sys
import time
from functools import wraps

from flask import (Blueprint, Flask, abort, flash, redirect, render_template, request, send_from_directory, session,
                   url_for)

from . import clinics, store

IDLE_MINUTES = int(os.environ.get("DASHBOARD_IDLE_MINUTES", "30"))
bp = Blueprint("dashboard", __name__, url_prefix="/dashboard", template_folder="templates",
               static_folder="static", static_url_path="/static")

# who may open which screen (phase 1: only Profound roles can sign in at all)
SCREENS = {
    "overview": set(store.ROLES),                                 # clinic users: their own clinic only (phase 2)
    "results": store.PROFOUND,                                    # instructor: the clinic numbers are Profound-only
    "pipeline": set(store.ROLES),                                 # proposal: everyone (their own clinic)
    "problems": store.PROFOUND | {"clinic_admin", "clinic_viewer"},   # the front desk (viewer) fixes them (Nov 16)
    "names": {"profound_admin", "clinic_admin", "clinic_viewer"},     # patient names on the Problems screen
    "config": {"profound_admin", "clinic_admin"},                 # settings: not for staff / viewers
    "users": {"profound_admin"},
    "connect": {"profound_admin"},                                # phase 3: connect / disconnect a clinic's GHL
}
PHASE1_ROLES = store.PROFOUND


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
            if screen and not can(screen, u):
                abort(403)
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
        else:
            session["last"] = time.time()
    session.setdefault("csrf", secrets.token_urlsafe(24))
    if request.method == "POST" and request.form.get("csrf") != session.get("csrf"):
        abort(400)


@bp.after_request
def _headers(resp):
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["Content-Security-Policy"] = ("default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                               "img-src 'self' data:; frame-ancestors 'none'")
    return resp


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
    return {"user": u, "roles": store.ROLES, "can": lambda s: can(s, u), "nav": nav,
            "systems": dict(clinics.SYSTEMS, unknown="Not recognised"), "csrf": session.get("csrf", "")}


# ── sign in / out ───────────────────────────────────────────────────────────────────────────────────────────────

@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "")
        u, why = store.check_login(email, request.form.get("password", ""))
        if not u:
            store.audit(store.norm_email(email), "sign-in failed", why)
            msg = ("Too many wrong passwords. Try again in a few minutes." if why == "locked"
                   else "Wrong email or password.")
            return render_template("login.html", error=msg, email=email), 401
        csrf = session.get("csrf")
        session.clear()
        session.update(email=u["email"], last=time.time(), csrf=csrf or secrets.token_urlsafe(24))
        store.audit(u["email"], "signed in")
        nxt = request.args.get("next") or ""
        if not nxt.startswith("/dashboard") or nxt.startswith("//"):
            nxt = url_for("dashboard.home")
        return redirect(url_for("dashboard.password") if u.get("must_change") else nxt)
    return render_template("login.html")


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
        rows.append({"c": c, "o": clinics.overview(c["id"])})
    groups = []
    for key, label in list(clinics.SYSTEMS.items()) + [("unknown", "Not recognised")]:
        g = [r for r in rows if r["c"]["system_key"] == key]
        if g:
            groups.append({"key": key, "label": label, "rows": g})
    return render_template("overview.html", groups=groups)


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


@bp.route("/<system>/")
@needs("results")   # every clinic of one system side by side: Profound only
def section(system):
    if system not in clinics.SYSTEMS and system != "unknown":
        abort(404)
    cs = clinics.by_system(system)
    rows = [{"c": c, "r": clinics.results(c["id"], c.get("value_mode", "fees"), start=clinics.setting(c, "INTEGRATION_START"))} for c in cs]
    return render_template("section.html", system=system, label=clinics.SYSTEMS.get(system, "Not recognised"),
                           rows=rows)


@bp.route("/<system>/<cid>")
@needs("results")
def clinic(system, cid):
    c = _clinic_or_404(system, cid)
    r = clinics.results(cid, c.get("value_mode", "fees"), start=clinics.setting(c, "INTEGRATION_START"))
    store.audit(current_user()["email"], "opened results", cid)
    return render_template("results.html", c=c, r=r, tab="results")


@bp.route("/<system>/<cid>/pipeline")
@needs("pipeline")
def pipeline(system, cid):
    c = _clinic_or_404(system, cid)
    p = clinics.pipeline(cid, status=request.args.get("status", "all"), hide_empty=request.args.get("hide") == "1")
    return render_template("pipeline.html", c=c, p=p, tab="pipeline")


@bp.route("/<system>/<cid>/problems")
@needs("problems")
def problems(system, cid):
    c = _clinic_or_404(system, cid)
    names = can("names")
    rows = clinics.problems(cid, names=names)
    # every look at patient-level data is recorded (proposal: privacy)
    store.audit(current_user()["email"], "opened problems" + (" (names shown)" if names else ""), cid)
    return render_template("problems.html", c=c, rows=rows, names=names, kinds=clinics.PROBLEM_KINDS,
                           tab="problems")


@bp.route("/<system>/<cid>/config")
@needs("config")
def config(system, cid):
    c = _clinic_or_404(system, cid)
    if request.args.get("refresh"):
        c = clinics.info(cid, fresh=True)
    store.audit(current_user()["email"], "opened configuration", cid)
    return render_template("config.html", c=c, groups=clinics.config_groups(c), tab="config",
                           ghl=_ghl_status(cid) if can("connect") else None)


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
        return {"ready": False, "why": "GHL_APP_CLIENT_ID / GHL_APP_CLIENT_SECRET aren't set on the server"}
    if not vault.configured():
        return {"ready": False, "why": "DATABASE_URL / VAULT_KEY aren't set on the server"}
    st = dict(oauth.status(cid), ready=True)
    st["auth"] = clinics.load_json(cid, "ghl_auth.json")       # which token the sync is using (ghl_auth.py)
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
        name = oauth.check(rec["access_token"], rec["location_id"])
        oauth.save(cid, rec, who)
    except Exception as e:
        return fail(str(e)[:300])
    store.audit(who, "connected GHL", f"{cid}: {rec['location_id']}")
    return render_template("message.html", title="GHL connected",
                           text=f"{c['name']} is connected to the GHL sub-account \"{name}\". The token is saved "
                                f"encrypted and refreshes itself.",
                           back=url_for("dashboard.config", system=pend.get("system"), cid=cid))


@bp.route("/users", methods=["GET", "POST"])
@needs("users")
def users():
    me = current_user()
    new_pw, error = None, None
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
                store.audit(me["email"], "added account",
                            f"{store.norm_email(email)} ({role}{', ' + clinic if clinic else ''})")
            elif action == "reset":
                new_pw = (store.norm_email(email), store.reset_password(email))
                store.audit(me["email"], "reset password", store.norm_email(email))
            elif action in ("disable", "enable"):
                if store.norm_email(email) == me["email"]:
                    raise ValueError("you can't disable your own account")
                store.set_disabled(email, action == "disable")
                store.audit(me["email"], f"{action}d account", store.norm_email(email))
        except ValueError as e:
            error = str(e)[:1].upper() + str(e)[1:] + "."
    return render_template("users.html", accounts=store.list_users(), new_pw=new_pw, error=error,
                           log=store.read_audit(100), phase1=sorted(PHASE1_ROLES), clinic_list=clinics.all_clinics(),
                           clinic_roles=CLINIC_ROLES, clinic_open=clinic_access_open())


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


# ── mounting ────────────────────────────────────────────────────────────────────────────────────────────────────

def register(app):
    """Adds /dashboard to an existing Flask app. Without DASHBOARD_SECRET_KEY the dashboard stays off (and the rest
    of the app is untouched)."""
    key = os.environ.get("DASHBOARD_SECRET_KEY", "")
    if len(key) < 32:
        print("Dashboard is OFF: set DASHBOARD_SECRET_KEY (a random string of 32+ characters).", flush=True)
        return False
    app.secret_key = key
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=os.environ.get("DASHBOARD_INSECURE_COOKIES") != "1",
                      SESSION_COOKIE_NAME="profound_dash")
    app.register_blueprint(bp)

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
