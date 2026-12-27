"""
ONE server for MANY clinics.

Start it exactly like before (python webhook_server.py). When the environment variable CLINICS is set,
webhook_server.py hands over to this file instead of running a single clinic.

    CLINICS=demo,smile            the clinic ids (letters, digits, - and _)

HOW IT WORKS
  * Every clinic gets its OWN copy of the sync (the very same code) running as a separate process, with its
    own settings, its own saved files (DATA_DIR/<id>/) and its own keys. Nothing is shared between clinics,
    so one clinic can never see, change or slow down another one, and a crash in one is restarted on its own.
  * This file is the front door. It listens on the host's public port and passes each request to the right
    clinic, by the clinic id in the address:

        https://YOUR-SERVER/c/<id>/opendental        Open Dental  ->  server   (API Event subscription)
        https://YOUR-SERVER/c/<id>/ghl?secret=...    GHL workflow webhook  ->  server
        https://YOUR-SERVER/c/<id>/scheduler/widget.js    the booking widget for that clinic
        https://YOUR-SERVER/health                   everything is up?
        https://YOUR-SERVER/dashboard                the Profound dashboard (dashboard/; needs DASHBOARD_SECRET_KEY)

    An address WITHOUT /c/<id> goes to the default clinic (DEFAULT_CLINIC, otherwise the first one), so a
    clinic that was set up before this existed keeps working.
  * One deploy updates every clinic: they all run the same code.

SETTINGS PER CLINIC
  A variable that starts with the clinic's id and two underscores belongs to that clinic only:

      DEMO__OPENDENTAL_CUSTOMER_KEY = ...          (clinic "demo")
      DEMO__CFG_CALENDAR_MAP = [...]               (any config.py setting: CFG_<NAME>)
      SMILE__OPENDENTAL_CUSTOMER_KEY = ...         (clinic "smile")

  A variable WITHOUT a prefix is shared by all clinics (good for the Open Dental developer key, PYTHON_VERSION,
  GHL_TIMEZONE when every clinic is in the same zone, ...).
  The id is upper-cased and anything that is not a letter or digit becomes "_" in the prefix:  "my-clinic" -> MY_CLINIC__

  The things that tie a clinic to ITS accounts must be given per clinic (with the prefix), never shared, so one
  clinic can't end up writing into another clinic's GoHighLevel or Open Dental:
      GHL_PRIVATE_TOKEN, GHL_LOCATION_ID, GHL_PIPELINE_ID, GHL_STAGE_ID_NEW_APPOINTMENT, WEBHOOK_SECRET,
      OPENDENTAL_CUSTOMER_KEY (not for Oryx clinics, nor with an AGENT_TOKEN: the clinic's own computer, no key)
  A clinic that is missing one of them is NOT started (the log says which one), the others carry on.

OTHER VARIABLES
  PORT             the host's public port (set by the host)
  DATA_DIR         persistent disk folder; each clinic uses DATA_DIR/<id>/   (default: ./clinic_data/<id>/)
  DEFAULT_CLINIC   which clinic answers addresses without /c/<id>  (default: the first in CLINICS)
  KEEPALIVE_URL / KEEPALIVE_MINUTES   same as before; the front door does the keep-alive once for everyone
"""

import atexit
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime

import requests
from flask import Flask, Response, jsonify, request

import error_page

HERE = os.path.dirname(os.path.abspath(__file__))
CHILD_CMD = [sys.executable, os.path.join(HERE, "webhook_server.py")]   # what runs one clinic (tests replace it)
INTERNAL_BASE_PORT = 9101
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,39}$")
# Must be set for each clinic itself (never inherited from the shared settings).
PER_CLINIC_REQUIRED = ["GHL_PRIVATE_TOKEN", "GHL_LOCATION_ID", "GHL_PIPELINE_ID", "GHL_STAGE_ID_NEW_APPOINTMENT",
                       "WEBHOOK_SECRET"]
HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
              "transfer-encoding", "upgrade"}


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


# ── Reading the clinic list and each clinic's settings ──────────────

def load_encrypted_store(environ=None):
    """For a script run by hand (Render Shell): the keys kept in the encrypted store (a clinic's Open Dental key, its
    webhook secret, the clinics added from the dashboard) are put in the SERVER's settings when it starts. A script
    loads them itself, the same way, before it looks up a clinic, or every check it makes fails for want of a key.
    Never stops the script: without the store (no database), Render's settings are used alone."""
    environ = os.environ if environ is None else environ
    try:
        import clinic_registry
        return clinic_registry.merge_into(environ)
    except Exception as e:
        print(f"Note: the encrypted store couldn't be read ({str(e)[:120]}); using Render's settings only.", flush=True)
        return []


def clinic_ids(environ):
    """The clinic ids from CLINICS ("demo, smile" or "demo smile"), lower-cased, in order, without repeats."""
    raw = str(environ.get("CLINICS", "") or "")
    ids, bad = [], []
    for part in re.split(r"[,\s;]+", raw.strip()):
        if not part:
            continue
        if not ID_RE.match(part):
            bad.append(part)
            continue
        cid = part.lower()
        if cid not in ids:
            ids.append(cid)
    if bad:
        raise ValueError("these clinic ids are not allowed (use letters, digits, - and _): " + ", ".join(bad))
    prefixes = {}
    for cid in ids:
        p = env_prefix(cid)
        if p in prefixes:
            raise ValueError(f"clinics '{prefixes[p]}' and '{cid}' would share the settings prefix {p}; rename one")
        prefixes[p] = cid
    return ids


def env_prefix(cid):
    return re.sub(r"[^A-Z0-9]", "_", cid.upper()) + "__"


def settings_file(cid, environ):
    """Where this clinic's settings file is, or None. Name: clinic_<id>.json. Looked for in CLINIC_SETTINGS_DIR
    if that is set, otherwise in /etc/secrets (Render's "Secret Files") and next to the program."""
    name = f"clinic_{cid}.json"
    folders = ([environ["CLINIC_SETTINGS_DIR"]] if environ.get("CLINIC_SETTINGS_DIR")
               else ["/etc/secrets", HERE])
    for folder in folders:
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            return path
    return None


def file_settings(cid, environ):
    """(settings, problem) from the clinic's settings file: {"NAME": value, ...}, the same names as the
    <ID>__NAME variables without the prefix. A value that isn't text (a list, a number, true/false) is passed on
    as JSON, which is how CFG_ settings are read."""
    path = settings_file(cid, environ)
    if not path:
        return {}, ""
    try:
        with open(path, encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        return {}, f"{os.path.basename(path)} can't be read as JSON ({e})"
    if not isinstance(data, dict):
        return {}, f"{os.path.basename(path)} must be one {{...}} object of settings"
    out = {}
    for k, v in data.items():
        k = str(k).strip()
        if not k:
            continue
        out[k] = v if isinstance(v, str) else json.dumps(v)
    return out, ""


def split_environment(cid, ids, environ):
    """(shared, own): the variables nobody owns, and this clinic's own (prefix removed).
    A variable belongs to the clinic whose prefix is the longest one it starts with.
    The clinic's settings file (clinic_<id>.json) is read first; an <ID>__NAME variable wins over the file."""
    prefixes = sorted(((env_prefix(i), i) for i in ids), key=lambda pi: -len(pi[0]))
    shared = {}
    own, _problem = file_settings(cid, environ)
    for k, v in environ.items():
        owner = next((i for p, i in prefixes if k.startswith(p) and len(k) > len(p)), None)
        if owner is None:
            shared[k] = v
        elif owner == cid:
            own[k[len(env_prefix(cid)):]] = v
    return shared, own


def missing_settings(own):
    """Names of the per-clinic settings this clinic hasn't set itself."""
    def has(name):
        return bool(str(own.get(name) or own.get("CFG_" + name) or "").strip())
    # connected through Profound's GHL app (GHL_AUTH = app): it signs in with Connect GHL, no private token needed.
    # Here, not only in clinic_registry.install: that one is missing when the dashboard's clinic list can't load.
    app_auth = str(own.get("CFG_GHL_AUTH") or own.get("GHL_AUTH") or "").strip().lower() == "app"
    miss = [n for n in PER_CLINIC_REQUIRED if not has(n) and not (app_auth and n == "GHL_PRIVATE_TOKEN")]
    import pms
    kind = pms.name(own.get("CFG_PMS") or own.get("PMS") or "opendental")
    if kind not in pms.REQUIRED_SETTINGS:
        return miss + [f"PMS (unknown practice system '{kind}'; known: {', '.join(sorted(pms.REQUIRED_SETTINGS))})"]
    # each clinic logs in to ITS OWN practice system (Open Dental key, or the Oryx API user its office made for us)
    if not has(pms.ENOUGH.get(kind, "-")):
        miss += [n for n in pms.REQUIRED_SETTINGS[kind] if not has(n)]
    return miss


# Better set per clinic too: otherwise the clinic uses the value in config.py (the first clinic's calendars, the
# clinic name shown on the booking form, ...). Only a warning: some clinics really want the default.
PER_CLINIC_RECOMMENDED = ["CALENDAR_MAP", "SCHEDULER_CLINIC", "GHL_STAGE_ID_TREATMENT_STARTED", "GHL_STAGE_ID_NO_SHOW"]


def unset_recommended(own):
    return [n for n in PER_CLINIC_RECOMMENDED if not str(own.get(n) or own.get("CFG_" + n) or "").strip()]


ALERT_SETTINGS = ("ALERT_EMAIL_TO", "ALERT_SMTP_USER", "ALERT_SMTP_PASSWORD", "ALERT_SMTP_HOST", "ALERT_SMTP_PORT",
                  "ALERT_REPEAT_HOURS")
BOOKING_SETTINGS = ("BOOKING_SMTP_USER", "BOOKING_SMTP_PASSWORD", "BOOKING_SMTP_HOST", "BOOKING_SMTP_PORT",
                    "BOOKING_SMTP_FROM", "BOOKING_SMTP_FROM_NAME")   # the booking copies' mailbox (booking_bcc.py, Dec 5)


def child_environment(cid, ids, environ, port, data_root):
    shared, own = split_environment(cid, ids, environ)
    env = dict(shared)
    for drop in ("CLINICS", "DEFAULT_CLINIC", "PORT", "DATA_DIR") + ALERT_SETTINGS + BOOKING_SETTINGS:   # the mailboxes: front door only
        env.pop(drop, None)
    env.update(own)
    # A key left empty (e.g. imported from a template and not filled in yet) means "not set": the default is
    # used, never an empty calendar list or an empty time zone.
    env = {k: v for k, v in env.items() if str(v).strip()}
    env.update({
        "PORT": str(port),
        "DATA_DIR": os.path.join(data_root, cid),
        "CLINIC_CHILD": "1",
        "CLINIC_ID": cid,
        "CFG_KEEPALIVE_MINUTES": "0",       # the front door keeps the host awake, once for everyone
        "PYTHONUNBUFFERED": "1",
        # how a dashboard helper (PORT 0) reaches this clinic's running sync, e.g. for its Open Dental agent
        "FRONT_DOOR_PORT": str(environ.get("PORT") or "8080"),
    })
    return env


# ── One process per clinic ──────────────────────────────────────────

class Clinic:
    def __init__(self, cid, port, env, problem=""):
        self.id, self.port, self.env, self.problem = cid, port, env, problem
        self.proc = None
        self.stopping = False
        self.restarts = 0

    def start(self):
        if self.problem:
            log(f"[{self.id}] NOT STARTED: {self.problem}")
            return
        threading.Thread(target=self._supervise, name=f"clinic-{self.id}", daemon=True).start()

    def _spawn(self):
        if port_in_use(self.port):
            # something already holds this clinic's port (e.g. a copy left over from a run that was killed):
            # never send this clinic's requests to it, take a free port instead
            old, self.port = self.port, free_port()
            self.env["PORT"] = str(self.port)
            log(f"[{self.id}] port {old} is already taken by another program; using port {self.port} instead.")
        self.env["CLINIC_PARENT_PID"] = str(os.getpid())
        self.proc = subprocess.Popen(CHILD_CMD, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, bufsize=1, errors="replace")
        threading.Thread(target=self._pump, args=(self.proc,), name=f"log-{self.id}", daemon=True).start()

    def _pump(self, proc):
        try:
            for line in proc.stdout:
                print(f"[{self.id}] {line.rstrip()}", flush=True)
        except Exception:
            pass

    def _supervise(self):
        fails = 0
        while not self.stopping:
            began = time.time()
            try:
                self._spawn()
                if self.stopping:              # stopped in the very moment it was being started
                    self.proc.terminate()
                code = self.proc.wait()
            except Exception as e:
                code = f"could not start ({e})"
            if self.stopping:
                return
            ran = time.time() - began
            fails = 0 if ran > 60 else fails + 1
            wait = min(60, 2 ** fails)
            self.restarts += 1
            log(f"[{self.id}] stopped (exit {code}); restarting in {wait}s. Only this clinic is affected.")
            time.sleep(wait)

    def running(self):
        return not self.problem and self.proc is not None and self.proc.poll() is None

    def stop(self):
        self.stopping = True
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.terminate()
            except Exception:
                pass


def port_in_use(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def build_clinics(environ, data_root=None, base_port=INTERNAL_BASE_PORT):
    ids = clinic_ids(environ)
    data_root = data_root or environ.get("DATA_DIR") or os.path.abspath("clinic_data")
    clinics = {}
    for n, cid in enumerate(ids):
        _shared, own = split_environment(cid, ids, environ)
        from_file, file_problem = file_settings(cid, environ)
        miss = missing_settings(own)
        problem = file_problem or (("these settings must be given for this clinic itself (name them "
                                    f"{env_prefix(cid)}<NAME>, or put them in clinic_{cid}.json): "
                                    + ", ".join(miss)) if miss else "")
        if from_file and not file_problem:
            n_env = len(own) - len(from_file) + len([k for k in from_file if environ.get(env_prefix(cid) + k) is not None])
            log(f"[{cid}] {len(from_file)} setting(s) from {settings_file(cid, environ)}, "
                f"{n_env} from {env_prefix(cid)}... variables (a variable wins over the file).")
        if not miss and unset_recommended(own):
            log(f"[{cid}] note: not set for this clinic (variable or clinic_{cid}.json), so config.py's value is used: "
                + ", ".join(f"{env_prefix(cid)}{'CFG_' if n in ('CALENDAR_MAP', 'SCHEDULER_CLINIC') else ''}{n}"
                            for n in unset_recommended(own)))
        clinics[cid] = Clinic(cid, base_port + n, child_environment(cid, ids, environ, base_port + n, data_root), problem)
    return clinics


# ── The front door ──────────────────────────────────────────────────

app = Flask(__name__)
CLINICS = {}
CONNECTING = {}          # Dec 22: clinics not started yet, whose computer may already connect (clinic_registry.connect)
SERVING = [False]        # this process is the server (main ran), not a test or a script importing it
DEFAULT = [""]
ALL_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]


@app.get("/")
def home():
    return jsonify(status="ok")


@app.get("/health")
def health():
    state = {cid: ("running" if c.running() else ("not started" if c.problem else "restarting"))
             for cid, c in CLINICS.items()}
    return jsonify(status="ok", clinics=state)


def _unavailable(code, message):
    """A person opening the link in a browser gets a proper page (Dec 3); webhooks and the booking form's own calls
    keep the JSON answer."""
    if error_page.wants_html(request):
        return Response(error_page.html(code), status=code, mimetype="text/html")
    return jsonify(error=message), code


def forward(cid, path):
    clinic = CLINICS.get(cid)
    if (clinic is None or clinic.problem) and cid in CONNECTING:
        clinic = CONNECTING[cid]           # only its computer gets an answer there (webhook_server, CONNECT_ONLY)
    if clinic is None:
        import agent_removal
        gone = agent_removal.answer(cid, path, request.headers.get("X-Agent-Token", ""),      # Dec 27: removed in the
                                    request.headers.get("X-Agent-Version", "")[:20],          # dashboard: its program goes too
                                    request.headers.get("X-Agent-Computer", "")[:60])
        if gone:
            return jsonify(gone[0]), gone[1]
        return _unavailable(404, f"no clinic called '{cid}'")
    if clinic.problem:
        return _unavailable(503, f"clinic '{cid}' is not set up: {clinic.problem}")
    url = f"http://127.0.0.1:{clinic.port}{path}"
    qs = request.query_string.decode("latin-1")
    if qs:
        url += "?" + qs
    headers = {k: v for k, v in request.headers if k.lower() not in HOP_BY_HOP | {"host", "content-length"}}
    try:
        r = requests.request(request.method, url, headers=headers, data=request.get_data(), timeout=120,
                             allow_redirects=False)
    except requests.RequestException:
        return _unavailable(503, f"clinic '{cid}' is starting or restarting; try again in a moment")
    resp = Response(r.content, status=r.status_code)
    for k, v in r.headers.items():
        if k.lower() not in HOP_BY_HOP | {"content-encoding", "content-length"}:
            resp.headers[k] = v
    return resp


@app.route("/c/<clinic>", defaults={"rest": ""}, methods=ALL_METHODS, strict_slashes=False)
@app.route("/c/<clinic>/<path:rest>", methods=ALL_METHODS)
def clinic_route(clinic, rest):
    return forward(clinic.lower(), "/" + rest)


@app.route("/<path:rest>", methods=ALL_METHODS)
def default_route(rest):
    """No clinic id in the address: the default clinic answers (how a clinic set up earlier keeps working)."""
    return forward(DEFAULT[0], "/" + rest)


# ── The dashboard (dashboard/): served by the front door, never by a clinic ──

def start_dashboard(environ, data_root):
    """Adds /dashboard to the front door. It only READS the clinics' saved files, so a problem in it can never stop
    a clinic: if it fails to load, the clinics run on and the log says why."""
    try:
        os.environ.setdefault("DATA_ROOT", data_root)
        import dashboard
        if dashboard.register(app):
            base = str(environ.get("RENDER_EXTERNAL_URL") or "").rstrip("/")
            log(f"Dashboard: {base}/dashboard")
            return True
    except Exception as e:
        log(f"Dashboard NOT started ({e.__class__.__name__}: {e}); the clinics are not affected.")
    return False


# ── Keep-alive (once, for everybody) ────────────────────────────────

def _keepalive_loop(url, minutes):
    failed = False
    while True:
        time.sleep(minutes * 60)
        try:
            requests.get(url, timeout=30)
            if failed:
                log("Keep-alive: the address answers again.")
                failed = False
        except Exception as e:
            if not failed:
                log(f"Keep-alive: couldn't open {url} ({e}); will keep trying.")
                failed = True


def start_keepalive(environ):
    raw = environ.get("CFG_KEEPALIVE_MINUTES", environ.get("KEEPALIVE_MINUTES", "10"))
    try:
        minutes = float(json.loads(str(raw)))
    except (ValueError, TypeError):
        minutes = 10.0
    base = str(environ.get("KEEPALIVE_URL") or environ.get("CFG_KEEPALIVE_URL")
               or environ.get("RENDER_EXTERNAL_URL") or "").strip().strip('"').rstrip("/")
    if minutes <= 0 or not base:
        return None
    minutes = min(minutes, 14)
    t = threading.Thread(target=_keepalive_loop, args=(base + "/health", minutes), name="keepalive", daemon=True)
    t.start()
    log(f"Keep-alive: opening {base}/health every {minutes:g} min so the host doesn't put the server to sleep.")
    return t


# ── Start ───────────────────────────────────────────────────────────

def stop_all():
    for c in list(CLINICS.values()) + list(CONNECTING.values()):
        c.stop()


def main(environ=None):
    environ = dict(os.environ if environ is None else environ)
    try:
        import clinic_registry
        clinic_registry.install(sys.modules[__name__], environ)   # clinics added from the dashboard (phase 3)
    except Exception as e:
        log(f"WARNING: clinics added from the dashboard weren't loaded ({e}); the others start as usual.")
    try:
        clinics = build_clinics(environ)
    except ValueError as e:
        log(f"STOPPED: {e}")
        sys.exit(1)
    held = []
    try:   # (Dec 17) a clinic stopped from the dashboard stays stopped after a deploy, until Start
        import clinic_registry
        held = [cid for cid in clinics if clinic_registry.stopped(cid)]
    except Exception as e:
        log(f"WARNING: couldn't read which clinics were stopped from the dashboard ({e}); all start.")
    for cid in held:
        clinics.pop(cid)
        log(f"[{cid}] stopped from the dashboard: not started. Press Start on its Setup page to run it again.")
    if not clinics and not held:
        log("STOPPED: CLINICS is empty. Example:  CLINICS=demo,smile")
        sys.exit(1)
    CLINICS.update(clinics)
    SERVING[0] = True
    ids = list(clinics)
    default = (environ.get("DEFAULT_CLINIC") or (ids[0] if ids else "")).strip().lower()
    if ids and default not in clinics:
        log(f"WARNING: DEFAULT_CLINIC '{default}' is not in CLINICS; using '{ids[0]}'.")
        default = ids[0]
    DEFAULT[0] = default
    base = str(environ.get("RENDER_EXTERNAL_URL") or "https://YOUR-SERVER").rstrip("/")
    log(f"Multi-clinic mode: {len(ids)} clinic(s): {', '.join(ids)}. Addresses without /c/<id> go to '{default}'.")
    for cid in ids:
        log(f"  {cid}: Open Dental -> {base}/c/{cid}/opendental     GHL -> {base}/c/{cid}/ghl?secret=<its WEBHOOK_SECRET>")
        clinics[cid].start()
    try:   # Dec 22: clinics still being set up: their computer can connect already
        import clinic_registry
        clinic_registry.connect_all()
    except Exception as e:
        log(f"WARNING: the computers of clinics being set up can't connect yet ({e}); the clinics are not affected.")
    atexit.register(stop_all)
    try:
        signal.signal(signal.SIGTERM, lambda *a: (stop_all(), sys.exit(0)))
    except ValueError:
        pass   # not the main thread (tests)
    start_keepalive(environ)
    start_dashboard(environ, environ.get("DATA_DIR") or os.path.abspath("clinic_data"))
    try:   # Dec 4: emails the owner when something needs fixing now (server_alerts.py)
        import server_alerts
        server_alerts.start(clinics, environ.get("DATA_DIR") or os.path.abspath("clinic_data"))
    except Exception as e:
        log(f"WARNING: the alert emails didn't start ({e}); the clinics are not affected.")
    port = int(environ.get("PORT", "8080"))
    log(f"Listening on port {port}. Waiting for changes...")
    try:
        from waitress import serve
        serve(app, host="0.0.0.0", port=port, threads=32)
    except ImportError:
        app.run(host="0.0.0.0", port=port, threaded=True)


if __name__ == "__main__":
    main()