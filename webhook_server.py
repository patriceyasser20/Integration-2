"""
Instant two-way sync server: Open Dental <-> GoHighLevel.

Runs one small web server with two webhook endpoints. Nothing polls;
work happens only when one of the systems tells us something changed.

  POST /opendental   Open Dental API Event (appointment added/updated,
                     and the separate AppointmentDeleted event)
  POST /ghl          GHL workflow "Webhook" action (appointment_id for a calendar
                     booking, or opportunity_id / contact_id)
  GET  /health       liveness check
  POST /pipeline-changed   a GHL workflow says a card was created / moved / changed: the dashboard's pipeline
                     count is refreshed (needs ?secret=WEBHOOK_SECRET, like /ghl)

Every incoming request is logged ("Incoming POST /ghl ..."), so you can
see at a glance whether Open Dental / GHL are reaching this server.

SECURITY
  /opendental  the program on the clinic's computer sends its own token (X-Agent-Token, AGENT_TOKEN here); a clinic
               still on Open Dental's online service sends its Customer Key in the Authorization header.
  /ghl         requires WEBHOOK_SECRET (env var or config.py) sent either
               as an "X-Webhook-Secret" header or a "?secret=" query string.
  Set both before exposing the server to the internet, and always
  serve it over HTTPS (a tunnel or reverse proxy does this for you).

ENV VARS
  WEBHOOK_SECRET   required for /ghl (make one up: a long random string)
  PORT             default 8080
  DATA_DIR         folder for the saved files (a persistent disk on the host); default: the program's folder
  CFG_<NAME>       sets config.<NAME> (see envconfig.py)
  DEBUG_PAYLOADS   set to 1 to also log raw payloads while you're checking
                   the format. They contain patient info, so leave this
                   off in production.

RUN
  pip install -r requirements.txt
  python webhook_server.py
"""

import hashlib
import hmac
import json
import os
import queue
import threading
import time

if __name__ == "__main__" and os.environ.get("CLINICS", "").strip() and not os.environ.get("CLINIC_CHILD"):
    # Several clinics on this one server: launcher.py runs one copy of this program per clinic and passes each
    # request to the right one (see launcher.py). Nothing below is loaded in the front door itself.
    import launcher
    launcher.main()
    raise SystemExit(0)

import requests
from flask import Flask, Response, jsonify, request
from werkzeug.exceptions import HTTPException

import clinic_time
import config
import pms_health
import problem_help
import envconfig
envconfig.apply()   # CFG_<NAME> environment variables override config.py (how a host like Render is set up)
import booking_card
import error_page
import calendar_sync
import handlers
import problems
from datetime import datetime
import snapshots
import scheduler
import pms
from ghl_client import GHLClient

# Environment variable wins; otherwise fall back to config.WEBHOOK_SECRET.
WEBHOOK_SECRET = os.environ.get("WEBHOOK_SECRET") or getattr(config, "WEBHOOK_SECRET", "")
DEBUG_PAYLOADS = os.environ.get("DEBUG_PAYLOADS") == "1"
MAX_ATTEMPTS = 3
RETRY_DELAY_SECONDS = 30
# Open Dental's short outages (its server or the office's eConnector, often at night): tried again later, never
# shown as "Sync failed" on the dashboard. Seen Nov 24: 400 "An unexpected error occurred" for ~2 minutes.
# Dec 15: "API Service. Unable to process request." is what the clinic's API Service answers to everything when it
# can't confirm the keys with Open Dental's servers (tested with them blocked): an outage too.
OD_OUTAGE_TEXTS = ("an unexpected error occurred", "econnector is not running", "unable to process request")
OD_OUTAGE_DELAYS = (120, 300, 900)      # seconds: 2, 5 and 15 minutes
# Dec 15: a change made in GHL (a booking, a move, a cancellation, a confirmation) that Open Dental can't take during
# an outage WAITS: after the tries above, again every 15 minutes for up to a day, shown on the Problems screen as
# "Online booking waiting" until it's written.
GHL_WRITES = ("ghl_appt", "ghl_opp", "ghl_contact", "ghl_details", "ghl_block")
OD_WAIT_EVERY = 900
OD_WAIT_TRIES = 96                       # 96 x 15 min = 24 hours


def od_unavailable(e):
    """True when Open Dental can't serve the request right now (an outage, not our error): it answered so, or it
    didn't answer in time / couldn't be reached (Dec 1: "api.opendental.com ... Read timed out" at two clinics)."""
    if isinstance(e, (requests.Timeout, requests.ConnectionError)):
        url = (getattr(getattr(e, "request", None), "url", "") or str(e)).lower()
        return "opendental.com" in url or "oryx.clinic-computer" in url      # (Dec 31) relay.ORYX_URL: the clinic's computer
    resp = getattr(e, "response", None)
    if not isinstance(e, requests.HTTPError) or resp is None:
        return False
    try:
        text = (resp.text or "").lower()
    except Exception:
        return False
    return any(t in text for t in OD_OUTAGE_TEXTS)

app = Flask(__name__)
work = queue.Queue()        # live changes (Open Dental / GHL events)
slow_work = queue.Queue()   # background jobs: startup catch-up, timer checks
BACKGROUND_KINDS = ("catchup", "payments", "ghl_catchup")
pending = set()
pending_lock = threading.Lock()
log = handlers.log
PMS = pms.capabilities()              # which practice system this clinic uses: see pms/
TWO_WAY = PMS.writes_appointments     # Open Dental: bookings are written into it. Oryx: read-only.
calendar_sync.BLOCK_TITLE = f"Busy ({PMS.label})"   # "Busy (Open Dental)" / "Busy (Oryx)": how our slots are recognised
if PMS.has_pms:
    calendar_sync.PMS_NAME = PMS.label
if pms.name() == "oryx":
    calendar_sync.CARDS = bool(getattr(config, "ORYX_PIPELINE", False))


# ── Work queue: one worker, so changes are applied one at a time ────

def enqueue(kind, key, attempt=1):
    item = (kind, key)
    with pending_lock:
        if attempt == 1 and item in pending:
            return  # same change already waiting -> don't do it twice
        pending.add(item)
    (slow_work if kind in BACKGROUND_KINDS else work).put((kind, key, attempt))


WORKER_RETRY_SECONDS = 60


def _connect():
    """(od, ghl) for a worker. If that fails at start (a wrong or missing key, the practice system not answering),
    the worker must not die silently while the clinic's pages keep answering: it says so once, tries again every
    WORKER_RETRY_SECONDS, and the changes that arrive meanwhile wait in the queue until it can connect."""
    failed = False
    while True:
        try:
            od = pms.make_client() if TWO_WAY or pms.writing() else None
            ghl = GHLClient()
            if failed:
                log("The sync connected again: doing the changes that were waiting.")
            return od, ghl
        except Exception as e:
            if not failed:
                log(f"ERROR: the sync couldn't connect ({str(e)[:200]}). Nothing is synced until it can: trying "
                    f"again every {WORKER_RETRY_SECONDS:g} s. Check the clinic's keys.")
                failed = True
            time.sleep(WORKER_RETRY_SECONDS)


WAITING_WRITES = "waiting_writes.json"   # Dec 20: GHL changes waiting for the clinic's computer (kind, key)
_waiting_writes = set()
_waiting_lock = threading.Lock()
_back_at = [0.0]


def _waiting_save():
    try:
        with open(WAITING_WRITES + ".tmp", "w", encoding="utf-8") as f:
            json.dump(sorted([list(x) for x in _waiting_writes]), f)
        os.replace(WAITING_WRITES + ".tmp", WAITING_WRITES)
    except OSError:
        pass


def _waiting_load():
    try:
        with open(WAITING_WRITES, encoding="utf-8") as f:
            for kind, key in json.load(f):
                if kind in GHL_WRITES:
                    _waiting_writes.add((kind, str(key)))
    except (OSError, ValueError, TypeError):
        pass


def _waits(kind, key, waiting):
    with _waiting_lock:
        item = (kind, str(key))
        if waiting and item not in _waiting_writes:
            _waiting_writes.add(item)
            _waiting_save()
        elif not waiting and item in _waiting_writes:
            _waiting_writes.discard(item)
            _waiting_save()


def _computer_off():
    """The clinic's Open Dental is reached only through its computer, and that computer is off."""
    try:
        from pms.opendental import relay
        return relay.route() == "agent" and bool(relay.token()) and not relay.agent_online()
    except Exception:
        return False


def computer_back(why=""):
    """Dec 20 (Patrice: "when a computer comes back online, put the appointments instantly"): everything that waited
    for Open Dental is written now, and what changed in Open Dental while it was off is caught up. Not on a timer."""
    if CONNECT_ONLY:
        return 0
    if not PMS.writes_appointments:      # Oryx (Dec 30): it's looked at now
        scheduler.invalidate()
        pms.nudge()
        if not pms.writing():
            return 0                     # nothing waits to be written there
    with _waiting_lock:
        if time.time() - _back_at[0] < 20:
            return 0                     # the program's "back" and its first request: once
        _back_at[0] = time.time()
        items = sorted(_waiting_writes)
    log(f"The clinic's computer is back ({why or 'heard from again'}): writing {len(items)} waiting change(s) into "
        f"{PMS.label} now and catching up.")
    pms_health.ok()                      # no "Open Dental isn't answering" left over from while it was off
    try:
        import od_outage
        od_outage._od_back("the clinic's computer is back")
    except Exception:
        pass
    for kind, key in items:
        enqueue(kind, key, BACK_TRY)
    enqueue("catchup" if TWO_WAY else "ghl_catchup", "back")     # its own changes meanwhile, and GHL bookings still missing there
    return len(items)


BACK_TRY = -1        # a write tried because the computer is back: on failure it keeps waiting, no new timer


def _whose_waits(kind, key, why=""):
    try:
        patient, about = _whose(kind, key)
        return {"patient": patient, "about": dict(about, job=kind, reason=str(why)[:300])}
    except Exception:
        return {"about": {"job": kind, "reason": str(why)[:300]}}


def _change_waiting(kind, key, why=""):
    """A change made in GHL that Open Dental can't take right now, on the Problems screen. A new online booking already
    has its own entry (calendar_sync: the patient's name and phone): kept as it is."""
    try:
        if f"waiting:{key}" in problems._load():
            return
    except Exception:
        return
    what = {"ghl_appt": "An appointment change made in GHL (a move, a cancellation or a confirmation)",
            "ghl_opp": "A change to a patient's card in GHL", "ghl_contact": "A change to a contact in GHL",
            "ghl_details": "A phone number or email added in GHL",
            "ghl_block": "An appointment moved in GHL (its gray time)"}[kind]
    problems.record("waiting", f"{what} isn't in {PMS.label} yet ({PMS.label} can't be written right now). It's "
                               f"added automatically when it can be.", key=f"waiting:{key}", **_whose_waits(kind, key, why))


def _whose(kind, key):
    """(patient, about) of a change, from the sync's own notes: whose it is and which appointment (best effort)."""
    m, key = handlers.load_map(), str(key)
    entry, contact, when = {}, "", ""
    if kind.startswith("od_"):
        entry = m.get(key) or {}
    elif kind == "ghl_appt":
        link = (calendar_sync._state().get("ghl") or {}).get(key) or {}
        entry, when = m.get(str(link.get("apt_num"))) or {}, str(link.get("start") or "")
    elif kind == "ghl_block":
        link = (calendar_sync._state().get("od") or {}).get(key) or {}
        entry, when = m.get(key) or {}, str(link.get("start") or "")
    elif kind == "ghl_opp":
        entry = m.get(handlers._current_key(m, key)) or {}
    elif kind in ("ghl_contact", "ghl_details"):
        contact = key
    contact = contact or entry.get("contact_id") or ""
    c = handlers.load_contacts().get(contact) or {}
    name = c.get("name") if isinstance(c.get("name"), list) else []
    return ({"pat_num": entry.get("pat_num") or c.get("pat_num"), "name": " ".join(str(x) for x in name if x)},
            {"when": (handlers._entry_dt(entry) or when)[:16], "contact": contact})


def gave_up(kind, key, e):
    """A change failed after every try: on the Problems screen with what's needed to say what happened, why and what to do
    (Dec 23: problem_help.py), and in the log in the same words."""
    b = getattr(e, "booking", None) or {}         # a new online booking (calendar_sync): when, and whose
    patient, about = b.get("patient"), {"when": b.get("when"), "new": True, "contact": b.get("contact")}
    if not b:
        try:
            patient, about = _whose(kind, key)
        except Exception:
            patient, about = None, {}
    about.update(job=kind, etype=type(e).__name__, said=problem_help.said_by(e))
    text = f"{kind} {key}: {str(e)[:300]}"
    problems.record("failed", text, key=f"failed:{kind}:{key}", patient=patient, about=about)
    h = problem_help.explain({"kind": "failed", "text": text, "about": about}, pms=PMS.label,
                             now=clinic_time.now().strftime("%Y-%m-%d %H:%M"))
    log(f"GAVE UP on {kind} {key}: {e}")
    log((f"  -> {h['what']} {h['why']} What to do: {h['todo']}" + (f" For Profound: {h['tech']}" if h["tech"] else "")
         ).replace("›", ">"))                     # plain characters only: a Windows console may not know the others


def worker(q):
    od, ghl = _connect()
    while True:
        kind, key, attempt = q.get()
        with pending_lock:
            pending.discard((kind, key))
        try:
            if kind == "od_apt":
                # First: an online booking of ours that must leave its time to the front desk's goes (nothing else is moved).
                if calendar_sync.od_overlap_guard(int(key), od, ghl):
                    continue
                # The calendar slot next: that is the part people watch for in GHL.
                err = None
                try:
                    calendar_sync.od_block_event(int(key), od, ghl)
                except Exception as e1:
                    err = e1
                res = handlers.od_appointment_event(int(key), od, ghl)
                if res == "unknown" and attempt == 1:
                    # Broken, but Open Dental hasn't written "Missed"/"Cancelled" yet: ask once more.
                    threading.Timer(20, enqueue, args=("od_missed", key, 2)).start()
                if err:
                    raise err
            elif kind == "od_missed":
                handlers.no_show_from_break(int(key), od, ghl, final=True)
            elif kind == "od_deleted":
                handlers.od_appointment_deleted(int(key), ghl)
                calendar_sync.od_block_deleted(int(key), ghl)
            elif kind == "ghl_appt":
                if TWO_WAY:
                    calendar_sync.ghl_appointment_event(key, ghl, od)
                elif pms.writing():
                    pms.writing().event(key, ghl, od or pms.make_client())
            elif kind == "ghl_catchup":
                if pms.writing():
                    pms.writing().catch_up(od or pms.make_client(), ghl)
            elif kind == "ghl_block":
                calendar_sync.gray_block_event(key, od, ghl)
            elif kind == "ghl_card":
                booking_card.card_for_event(ghl, key)
            elif kind == "ghl_opp":
                handlers.ghl_opportunity_event(key, ghl, od)
            elif kind == "ghl_contact":
                handlers.ghl_contact_event(key, ghl, od)
            elif kind == "ghl_details":
                handlers._fill_missing_in_od(key, ghl, od)
            elif kind == "catchup":
                handlers.catch_up(od, ghl)
                calendar_sync.catch_up(od, ghl)
            elif kind == "payments":
                if _computer_off():
                    # Dec 20: the clinic's computer is off (closed): nothing to check, no "isn't answering" email.
                    # Everything waits for its "back" message (computer_back).
                    continue
                state = handlers.od_outage_check(od)   # one small read: is the office's Open Dental answering?
                if state == "back":                    # it was asleep / off: catch up on what changed meanwhile
                    enqueue("catchup", "back")         # its own job (own retries); same key as the webhook's: once
                if state != "down":                    # not answering: skipped (said once), not one error per lead
                    handlers.check_leads(od, ghl)
                    handlers.check_all_payments(od, ghl)
                    calendar_sync.catch_up_ghl(od, ghl)  # GHL bookings still missing in Open Dental
                    try:
                        calendar_sync.overlap_sweep(od, ghl)  # online bookings that still have to give way
                    except Exception as e2:
                        log(f"Overlap sweep failed: {e2}")
            if kind in GHL_WRITES and (attempt > 1 or attempt == BACK_TRY):
                problems.resolve(f"waiting:{key}")       # it waited for Open Dental: written now
            if kind in GHL_WRITES:
                _waits(kind, key, False)
                problems.resolve(f"failed:{kind}:{key}")  # it failed before, and went through now
        except Exception as e:
            if od_unavailable(e):
                if kind in GHL_WRITES and attempt == 1:
                    _change_waiting(kind, key, e)
                if kind in GHL_WRITES:
                    _waits(kind, key, True)
                if attempt == BACK_TRY:
                    log(f"{kind} {key} still can't be written into {PMS.label}: it keeps waiting.")
                elif kind in GHL_WRITES and _computer_off():
                    # The clinic's computer is off: no timed retries. It's written the moment the computer says it's
                    # back (computer_back), or by the catch-up.
                    log(f"{kind} {key} waits for the clinic's computer: written the moment it's back on.")
                elif attempt <= len(OD_OUTAGE_DELAYS):
                    wait = OD_OUTAGE_DELAYS[attempt - 1]
                    log(f"{PMS.label} isn't answering for {kind} {key} ({str(e)[:200]}) -- trying again in "
                        f"{wait // 60} min (try {attempt}/{len(OD_OUTAGE_DELAYS)}).")
                    threading.Timer(wait, enqueue, args=(kind, key, attempt + 1)).start()
                elif kind in GHL_WRITES and attempt <= len(OD_OUTAGE_DELAYS) + OD_WAIT_TRIES:
                    if attempt == len(OD_OUTAGE_DELAYS) + 1:
                        log(f"Open Dental still can't be written for {kind} {key}: it waits, tried again every "
                            f"{OD_WAIT_EVERY // 60} min for up to a day.")
                    threading.Timer(OD_WAIT_EVERY, enqueue, args=(kind, key, attempt + 1)).start()
                else:
                    log(f"Open Dental still isn't answering for {kind} {key}: left for the catch-up and the "
                        f"appointment's next change.")
            elif attempt < MAX_ATTEMPTS and not getattr(e, "final", False):
                log(f"FAILED {kind} {key}: {e} -- retrying in {RETRY_DELAY_SECONDS}s "
                    f"(attempt {attempt}/{MAX_ATTEMPTS})")
                threading.Timer(
                    RETRY_DELAY_SECONDS, enqueue, args=(kind, key, attempt + 1)
                ).start()
            else:
                gave_up(kind, key, e)
                if kind == "ghl_block":          # Open Dental didn't take it: GHL shows where the appointment really is
                    calendar_sync.put_block_back(key, ghl)
        finally:
            q.task_done()


# Online booking scheduler for the website (pages under /scheduler)
scheduler.init(app, enqueue)


# ── Repeats from Open Dental ────────────────────────────────────────
# Some clinics' eConnector sends the same appointment many times a second. The first copy is queued at once; a
# repeat within REPEAT_WINDOW seconds is not run again right away but once more when the window ends, so a real
# second change is still picked up (at most REPEAT_WINDOW seconds later) and a flood costs nothing.
REPEAT_WINDOW = 30
_recent = {}            # (kind, AptNum) -> when it was last queued
_deferred = set()       # (kind, AptNum) with a re-check already planned
_recent_lock = threading.Lock()


def enqueue_od(kind, n):
    """Returns "now", "later" (a re-check is planned) or "repeat" (one is already planned)."""
    item, now = (kind, n), time.time()
    with _recent_lock:
        if len(_recent) > 5000:
            for k in [k for k, t in _recent.items() if now - t > REPEAT_WINDOW]:
                del _recent[k]
        last = _recent.get(item)
        if last is None or now - last >= REPEAT_WINDOW:
            _recent[item] = now
            delay = 0
        elif item in _deferred:
            return "repeat"
        else:
            _deferred.add(item)
            delay = REPEAT_WINDOW - (now - last)
    if not delay:
        enqueue(kind, n)
        return "now"

    def later():
        with _recent_lock:
            _deferred.discard(item)
            _recent[item] = time.time()
        enqueue(kind, n)
    t = threading.Timer(delay, later)
    t.daemon = True
    t.start()
    return "later"


# ── Helpers ─────────────────────────────────────────────────────────

def find_apt_nums(payload):
    """Pull every AptNum out of an Open Dental event payload, whatever
    its exact shape (list of objects, nested, or bare numbers)."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            for k, v in node.items():
                if str(k).lower() == "aptnum":
                    try:
                        found.append(int(v))
                    except (TypeError, ValueError):
                        pass
                else:
                    walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(payload)
    if not found and isinstance(payload, list):
        found = [int(x) for x in payload if isinstance(x, int) or str(x).isdigit()]
    return list(dict.fromkeys(found))


def od_auth_ok():
    header = request.headers.get("Authorization", "")
    candidate = header.replace("ODFHIR", "").strip().split("/")[-1].strip()
    return bool(candidate) and hmac.compare_digest(
        candidate, str(config.OPENDENTAL_CUSTOMER_KEY)
    )


def ghl_auth_ok():
    if not WEBHOOK_SECRET:
        return False
    sent = request.headers.get("X-Webhook-Secret") or request.args.get("secret") or ""
    return hmac.compare_digest(sent, WEBHOOK_SECRET)


def first_of(*values):
    for v in values:
        if v:
            return v
    return None


# ── Request logging ─────────────────────────────────────────────────

CONNECT_ONLY = os.environ.get("CONNECT_ONLY") == "1"   # Dec 22: a clinic being set up (clinic_registry.connect)


@app.before_request
def only_its_computer():
    """A clinic that isn't started yet: its computer is answered, nothing else is."""
    if not CONNECT_ONLY or request.path == "/health" or request.path.startswith("/agent/"):
        return None
    if request.path.startswith("/opendental") and agent_auth_ok():
        return jsonify(ok=True), 200        # a change in Open Dental: nothing is synced yet (the start reads everything)
    return jsonify(error="this clinic isn't started yet"), 503


@app.before_request
def log_incoming():
    if request.path not in ("/", "/health", "/calendar-version", "/scheduler/availability",
                            "/scheduler/config", "/scheduler/widget.js", "/scheduler/version",
                            "/agent/jobs", "/agent/results", "/agent/relay", "/agent/update", "/agent/update/progress", "/agent/health", "/agent/back",
                            "/agent/details"):  # polled often: keep the log readable
        log(f"Incoming {request.method} {request.path}")


@app.errorhandler(404)
def not_found(e):
    log(f"404 - nothing is listening at {request.method} {request.path}. "
        f"Check the URL set in Open Dental / GHL.")
    if error_page.wants_html(request):   # a person in a browser: a proper page (Dec 3)
        return Response(error_page.html(404), status=404, mimetype="text/html")
    return jsonify(error="not found"), 404


def record_crash(e):
    """A request that crashed (HTTP 500): one line in server_errors.json in the clinic's folder (the last 50), which
    the front door's watchdog emails (server_alerts.py, Dec 4). The page and the place in our code only: never the
    error's text (it can hold a patient's name)."""
    import json
    import server_alerts
    err = getattr(e, "original_exception", None) or e
    entry = {"at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), "path": request.path[:200],
             "type": err.__class__.__name__, "where": server_alerts.where_from(err)}
    try:
        try:
            with open("server_errors.json") as f:
                items = json.load(f)
        except (OSError, ValueError):
            items = []
        items = ([x for x in items if isinstance(x, dict)] + [entry])[-50:]
        with open("server_errors.json.tmp", "w") as f:
            json.dump(items, f)
        os.replace("server_errors.json.tmp", "server_errors.json")
    except Exception:
        pass


@app.errorhandler(HTTPException)
def http_error(e):
    """Other errors (a bad request, a wrong method): a proper page in a browser, JSON for webhooks and the booking
    form (Dec 3; before, Flask's bare "Bad Request" page)."""
    if (e.code or 500) >= 500 and getattr(e, "original_exception", None) is not None:
        record_crash(e)
    if error_page.wants_html(request):
        return Response(error_page.html(e.code or 500), status=e.code or 500, mimetype="text/html")
    return jsonify(error=(e.name or "error").lower()), e.code or 500


# ── Endpoints ───────────────────────────────────────────────────────

@app.get("/")
def home():
    """The plain address: an uptime monitor (or anyone opening the link) gets "ok", not a 404 line in the log."""
    return jsonify(status="ok")


@app.get("/health")
def health():
    from pms.opendental import relay
    extra = {"agent": relay.status()} if PMS.has_pms and relay.route() != "cloud" else {}
    return jsonify(status="ok", queued=work.qsize() + slow_work.qsize(), **extra)


@app.get("/calendar-version")
def calendar_version():
    """Changes whenever a blocked slot or a calendar booking is added, moved or removed. The browser
    script (ghl_calendar_autorefresh.user.js) polls this to know when to refresh the GHL calendar."""
    if not ghl_auth_ok():
        return jsonify(error="unauthorized"), 401
    try:
        stt = os.stat(calendar_sync.BLOCKS_FILE)
        v = f"{stt.st_mtime_ns}-{stt.st_size}"
    except OSError:
        v = "0"
    resp = jsonify(v=v)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp


@app.post("/opendental", strict_slashes=False)
@app.post("/opendental/<path:extra>", strict_slashes=False)
def opendental_webhook(extra=""):
    if not PMS.has_pms:
        return jsonify(error="this clinic has no practice system"), 404
    if not (agent_auth_ok() or od_auth_ok()):    # the clinic's own computer (its token), or Open Dental's cloud (the key)
        log("  Rejected: neither the clinic's computer (its token) nor Open Dental's Customer Key.")
        return jsonify(error="unauthorized"), 401

    event_type = request.headers.get("Event-Type", "")
    payload = request.get_json(silent=True)
    apt_nums = find_apt_nums(payload)
    deleted = "deleted" in event_type.lower() or "deleted" in extra.lower()

    scheduler.invalidate()   # open booking forms refresh their times right away
    if handlers.od_event_received():   # Open Dental was not answering and now sends a change: catch up at once
        enqueue("catchup", "back")
    if DEBUG_PAYLOADS:
        log(f"  raw payload: {str(payload)[:2000]}")

    if apt_nums:
        kind = "od_deleted" if deleted else "od_apt"
        res = {n: enqueue_od(kind, n) for n in apt_nums}
        fresh = [n for n, r in res.items() if r == "now"]
        if fresh:
            log(f"Open Dental event '{event_type}' -> appointments {fresh}")
        if len(fresh) < len(apt_nums):
            # A short line instead of the whole list again: these were queued less than REPEAT_WINDOW s ago.
            log(f"Open Dental sent {len(apt_nums) - len(fresh)} appointment(s) again within {REPEAT_WINDOW} s: "
                f"re-checked once when the {REPEAT_WINDOW} s are up.")
    else:
        log(f"Open Dental event '{event_type}' -> appointments (none found)")
        # Payload shape wasn't what we expected: fall back to a one-off
        # catch-up so the change isn't lost. Turn on DEBUG_PAYLOADS to see why.
        log("  No AptNum in payload -- running a catch-up instead.")
        enqueue("catchup", "od")
    return jsonify(ok=True), 200


@app.post("/ghl", strict_slashes=False)
@app.post("/ghl/<path:extra>", strict_slashes=False)
def ghl_webhook(extra=""):
    if not WEBHOOK_SECRET:
        log("  Rejected: WEBHOOK_SECRET is not set on the server.")
        return jsonify(error="WEBHOOK_SECRET is not set on the server"), 503
    if not ghl_auth_ok():
        log("  Rejected: the secret in the GHL webhook URL (?secret=...) doesn't match "
            "WEBHOOK_SECRET on this server.")
        return jsonify(error="unauthorized"), 401

    data = request.get_json(silent=True) or request.form.to_dict() or {}
    opp = data.get("opportunity") if isinstance(data.get("opportunity"), dict) else {}
    contact = data.get("contact") if isinstance(data.get("contact"), dict) else {}

    opp_id = first_of(data.get("opportunity_id"), data.get("opportunityId"), opp.get("id"))
    contact_id = first_of(data.get("contact_id"), data.get("contactId"), contact.get("id"))
    cal = data.get("calendar") if isinstance(data.get("calendar"), dict) else {}
    appt_id = first_of(
        data.get("appointment_id"), data.get("appointmentId"), cal.get("appointmentId"),
    )
    if DEBUG_PAYLOADS:
        log(f"  raw payload: {str(data)[:2000]}")
    if opp_id or contact_id:
        snapshots.changed("ghl webhook")   # a card may have changed: the dashboard's count follows

    if not PMS.has_pms:
        # A booking-only clinic (no practice system): a booking made in the GHL calendar gets its card in the
        # pipeline; nothing else to sync.
        if appt_id:
            scheduler.invalidate()
            log(f"GHL event -> calendar appointment {appt_id} (no practice system: making sure it has its card)")
            enqueue("ghl_card", appt_id)
        return "", 200

    if not TWO_WAY:
        # A read-only PMS (Oryx) can't be written to, so there is nothing to book or move there: just refresh the
        # booking form.
        if appt_id:
            scheduler.invalidate()
            if pms.writing():
                enqueue("ghl_appt", appt_id)       # (Dec 31) some bookings go into Oryx: pms/oryx/bookings.py decides which
        log(f"GHL event received ({PMS.label} is read-only: calendar changes only refresh the booking form"
            f"{', and the test patients go into it' if pms.writing() else ''}).")
        return "", 200

    if appt_id:
        scheduler.invalidate()   # a booking or block changed on the GHL calendar
        log(f"GHL event -> calendar appointment {appt_id}")
        enqueue("ghl_appt", appt_id)
    elif data.get("only_details") and contact_id:
        from pms.opendental import relay        # a contact without the sync tag: only its phone / email matter
        if relay.program_writes():
            enqueue("ghl_details", contact_id)
    elif opp_id:
        log(f"GHL event -> opportunity {opp_id}")
        enqueue("ghl_opp", opp_id)
    elif contact_id:
        # No opportunity id in the payload: check all of this contact's opportunities.
        log(f"GHL event -> contact {contact_id} (no opportunity_id sent; "
            f"checking the contact's opportunities)")
        enqueue("ghl_contact", contact_id)
    else:
        log(f"GHL event had no appointment_id, opportunity_id or contact_id. Fields received: {list(data)[:25]}")
        return jsonify(error="send appointment_id, opportunity_id or contact_id"), 400
    return "", 200


@app.post("/pipeline-changed", strict_slashes=False)
def pipeline_changed():
    """For a GHL workflow (triggers: Opportunity Created, Pipeline Stage Changed, Opportunity Status Changed; action:
    Webhook to this address with ?secret=WEBHOOK_SECRET). Only refreshes the dashboard's pipeline count; it never
    changes anything in the practice system or GHL."""
    if not ghl_auth_ok():
        return jsonify(error="unauthorized"), 401
    snapshots.changed("ghl workflow")
    return "", 200


# ── The Profound Agent on the clinic's computer (agent/profound_agent.py; see pms/opendental/relay.py) ──

def agent_auth_ok():
    from pms.opendental import relay
    expected = relay.token()
    sent = request.headers.get("X-Agent-Token", "")
    return bool(expected) and bool(sent) and hmac.compare_digest(sent, expected)


def _computer_heard(relay):
    """Every call of a clinic's computer. An Oryx clinic can have several: which one it is, and how Oryx is there."""
    h = request.headers.get
    relay.seen(h("X-Agent-Version", ""), h("X-Agent-Computer", ""), who=h("X-Agent-Id", ""), oryx=h("X-Agent-Oryx", ""))


@app.get("/agent/hello")
def agent_hello():
    """The agent's start-up check: is this the right clinic and the right token?"""
    from pms.opendental import relay
    if not agent_auth_ok():
        return jsonify(error="unauthorized"), 401
    _computer_heard(relay)
    _update_finished(request.headers.get("X-Agent-Version", ""))
    return jsonify(ok=True, clinic=os.environ.get("CLINIC_ID", "") or "main", pms=PMS.label,
                   route=relay.route(), long_poll=relay.LONG_POLL_SECONDS)


@app.post("/agent/back")
def agent_back():
    """Dec 20: the clinic's computer says it's back (it started, or reached the server again after it couldn't)."""
    from pms.opendental import relay
    if not agent_auth_ok():
        return jsonify(error="unauthorized"), 401
    _computer_heard(relay)
    why = str((request.get_json(silent=True) or {}).get("why") or "")[:80]
    if why == "started":
        relay.program_started(who=request.headers.get("X-Agent-Id", ""))
    n = computer_back(why)
    return jsonify(ok=True, writing=n)


AGENT_EVENTS = "agent_events.json"            # Dec 20: what happened to the clinic's computer (newest last)
AGENT_DETAILS = "agent_details.json"          # its log lines and settings, asked from the dashboard
AGENT_DETAILS_WANTED = "agent_details_wanted"  # the dashboard's "Send details to Profound" (a flag file)
MAX_AGENT_EVENTS = 300


@app.post("/agent/health")
def agent_health():
    """Dec 20: the computer's health snapshot and what happened (shut down, lost power, asleep, no internet ...).
    The answer asks for the details when someone pressed "Send details to Profound" on the dashboard."""
    from pms.opendental import relay
    if not agent_auth_ok():
        return jsonify(error="unauthorized"), 401
    _computer_heard(relay)
    body = request.get_json(silent=True) or {}
    _update_finished(request.headers.get("X-Agent-Version", ""))
    snap = body.get("snapshot")
    if isinstance(snap, dict):
        clock = snap.get("clock")
        snap = dict(snap, received=time.time(),
                    clock_off=(clock - time.time()) if isinstance(clock, (int, float)) else None)
        relay.health(snap, who=request.headers.get("X-Agent-Id", ""))
        try:   # also on disk: the dashboard still shows the last checks after a server restart while the computer is off
            if relay.in_charge(request.headers.get("X-Agent-Id", "")):
                with open("agent_health.json.tmp", "w", encoding="utf-8") as f:
                    json.dump(snap, f)
                os.replace("agent_health.json.tmp", "agent_health.json")
        except OSError:
            pass
    events = [e for e in (body.get("events") or []) if isinstance(e, dict) and e.get("kind")][:MAX_AGENT_EVENTS]
    if events:
        try:
            with open(AGENT_EVENTS, encoding="utf-8") as f:
                old = json.load(f)
        except (OSError, ValueError):
            old = []
        old = old if isinstance(old, list) else []
        for e in events:
            old.append(dict(e, received=time.time(), computer=request.headers.get("X-Agent-Computer", "")[:80]))
        with open(AGENT_EVENTS + ".tmp", "w", encoding="utf-8") as f:
            json.dump(old[-MAX_AGENT_EVENTS:], f)
        os.replace(AGENT_EVENTS + ".tmp", AGENT_EVENTS)
    return jsonify(ok=True, send_details=os.path.exists(AGENT_DETAILS_WANTED) and relay.in_charge(request.headers.get("X-Agent-Id", "")),
                   update=_newer_program_waiting(request.headers.get("X-Agent-Version", "")), office=_oryx_address())


def _oryx_address():
    """The address the clinic opens Oryx at, for its computers: changed on the dashboard, they take it over by themselves."""
    if pms.name() != "oryx":
        return ""
    try:
        import clinic_registry
        return clinic_registry.oryx_address(getattr(config, "ORYX_OFFICE", ""))
    except Exception:                      # not complete: they keep the one they have
        return ""


def _newer_program_waiting(version):
    """Dec 20: a newer program is on the server than the computer runs (it then takes it right away)."""
    try:
        import agent_release
        rel = agent_release.info(agent_release.for_clinic())
        return bool(rel and version and agent_release.version_tuple(rel["version"]) > agent_release.version_tuple(version))
    except Exception:
        return False


@app.post("/agent/update/progress")
def agent_update_progress():
    """Dec 20: the computer's update, step by step (downloading 40%, checking the file, restarting, or why it failed)."""
    from pms.opendental import relay
    if not agent_auth_ok():
        return jsonify(error="unauthorized"), 401
    body = request.get_json(silent=True) or {}
    stage = str(body.get("stage") or "")
    if stage not in ("downloading", "checking", "restarting", "failed"):
        return jsonify(error="unknown step"), 400
    pct = body.get("percent")
    progress = {"stage": stage, "percent": max(0, min(100, int(pct))) if isinstance(pct, (int, float)) else None,
                "version": str(body.get("version") or "")[:20], "reason": str(body.get("reason") or "")[:120],
                "from": request.headers.get("X-Agent-Version", "")[:20], "at": time.time()}
    relay.update_progress(progress)
    _save_update(progress)        # a file, so the dashboard's progress line moves at once (the heartbeat is per minute)
    return jsonify(ok=True)


AGENT_UPDATE = "agent_update.json"


def _save_update(progress):
    try:
        with open(AGENT_UPDATE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(progress, f)
        os.replace(AGENT_UPDATE + ".tmp", AGENT_UPDATE)
    except OSError:
        pass


def _update_finished(version):
    """The new program said hello: the update is done (the progress line fills)."""
    try:
        with open(AGENT_UPDATE, encoding="utf-8") as f:
            p = json.load(f)
    except (OSError, ValueError):
        return
    if isinstance(p, dict) and p.get("stage") != "done" and version and p.get("version") == version:
        _save_update(dict(p, stage="done", percent=100, at=time.time()))


@app.post("/agent/details")
def agent_details():
    if not agent_auth_ok():
        return jsonify(error="unauthorized"), 401
    body = request.get_json(silent=True) or {}
    data = {"at": time.time(), "computer": request.headers.get("X-Agent-Computer", "")[:80],
            "settings": body.get("settings") if isinstance(body.get("settings"), dict) else {},
            "log": [str(x)[:300] for x in (body.get("log") or [])][-300:]}
    with open(AGENT_DETAILS + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(AGENT_DETAILS + ".tmp", AGENT_DETAILS)
    try:
        os.remove(AGENT_DETAILS_WANTED)
    except OSError:
        pass
    return jsonify(ok=True)


@app.post("/agent/move")
def agent_move():
    """Dec 22: a move the program made in Open Dental stopped halfway (state "stuck": the appointment is on the
    Unscheduled List, not cancelled), or such a one is over (state "done")."""
    if not agent_auth_ok():
        return jsonify(error="unauthorized"), 401
    body = request.get_json(silent=True) or {}
    state, apt = body.get("state"), body.get("apt")
    if state not in ("stuck", "done") or not isinstance(apt, int):
        return jsonify(error="unknown"), 400
    if state == "done":
        problems.resolve(f"move_stuck:{apt}")
        return jsonify(ok=True)
    p = body.get("patient") if isinstance(body.get("patient"), dict) else {}
    problems.record("move_stuck", f"Moving appointment {apt} from {_plain_time(body.get('from'))} to "
                                  f"{_plain_time(body.get('to'))} stopped halfway: it's on Open Dental's Unscheduled "
                                  f"List.", key=f"move_stuck:{apt}",
                    patient={"pat_num": p.get("pat_num"), "name": str(p.get("name") or "")[:80]},
                    about={"frm": _plain_time(body.get("from")), "to": _plain_time(body.get("to"))})
    return jsonify(ok=True)


def _plain_time(text):
    try:
        t = datetime.fromisoformat(str(text))
    except ValueError:
        return "its old time" if not text else str(text)[:20]
    return f"{t:%a %b} {t.day}, {t.hour % 12 or 12}:{t:%M %p}"


@app.get("/agent/jobs")
def agent_jobs():
    """Long poll: the agent waits here for Open Dental requests to run at the clinic."""
    from pms.opendental import relay
    if not agent_auth_ok():
        return jsonify(error="unauthorized"), 401
    _computer_heard(relay)
    try:
        wait = float(request.args.get("wait", relay.LONG_POLL_SECONDS))
    except ValueError:
        wait = relay.LONG_POLL_SECONDS
    return jsonify(jobs=relay.take_jobs(wait, who=request.headers.get("X-Agent-Id", "")))


@app.post("/agent/results")
def agent_results():
    from pms.opendental import relay
    if not agent_auth_ok():
        return jsonify(error="unauthorized"), 401
    data = request.get_json(silent=True) or {}
    return jsonify(ok=True, matched=relay.give_results(data.get("results") or []))


@app.post("/agent/relay")
def agent_relay():
    """A dashboard helper of THIS clinic (its own process, no agent there) hands us an Open Dental request: it goes
    through this clinic's agent like the sync's own requests (pms/opendental/relay.py)."""
    from pms.opendental import relay
    if not agent_auth_ok():
        return jsonify(error="unauthorized"), 401
    d = request.get_json(silent=True) or {}
    try:
        timeout = min(float(d.get("timeout") or 30), 180.0)
    except (TypeError, ValueError):
        timeout = 30.0
    return jsonify(relay.run_for_helper(d.get("method", "GET"), d.get("path", "/"), d.get("params") or {},
                                        d.get("json"), timeout))


@app.get("/agent/update")
def agent_update():
    """Dec 15: the newest program for the clinic's computer (agent_release.py): its version and SHA-256."""
    import agent_release
    if not agent_auth_ok():
        return jsonify(error="unauthorized"), 401
    rel = agent_release.info(agent_release.for_clinic())
    return jsonify({k: rel[k] for k in ("version", "sha256", "size")} if rel else {})


@app.get("/agent/update/file")
def agent_update_file():
    import agent_release
    from flask import send_file
    if not agent_auth_ok():
        return jsonify(error="unauthorized"), 401
    path = agent_release.for_clinic()
    if not agent_release.info(path):
        return jsonify(error="none"), 404
    return send_file(os.path.join(path, "ProfoundAgent.exe"), mimetype="application/octet-stream",
                     as_attachment=True, download_name="ProfoundAgent.exe")


@app.get("/agent/status")
def agent_status():
    from pms.opendental import relay
    if not agent_auth_ok() and not ghl_auth_ok():
        return jsonify(error="unauthorized"), 401
    return jsonify(relay.status())


@app.post("/pms", strict_slashes=False)
@app.post("/pms/<path:extra>", strict_slashes=False)
@app.post("/oryx", strict_slashes=False)
@app.post("/oryx/<path:extra>", strict_slashes=False)
def pms_nudge_webhook(extra=""):
    """For a PMS that is read by polling (Oryx): if it can call an address when something changes, point it here
    (or at /oryx) and the change is copied into GHL at once instead of at the next check."""
    if PMS.pushes_events:
        return jsonify(error=f"{PMS.label} sends its own events; this address is for a polled PMS"), 404
    if not WEBHOOK_SECRET or request.args.get("secret") != WEBHOOK_SECRET:
        return jsonify(error="unauthorized"), 401
    scheduler.invalidate()
    pms.nudge()
    log(f"{PMS.label} event -> checking {PMS.label} now.")
    return "", 200


# ── Light timer: payments and open leads only ───────────────────────

GRAY_LOOK_AGAIN = 30       # after an error reading GHL


def start_gray_watch():
    """Dec 30: GHL doesn't tell when a gray time is moved, so it's looked at every few seconds (calendar_sync.gray_pause); two looks that
    agree and the appointment moves in Open Dental (calendar_sync.moved_blocks). Said once when GHL can't be read."""
    if not config.CALENDAR_MAP or not getattr(config, "GRAY_BLOCK_MOVES", True):
        return

    def loop():
        ghl, bad, pause = None, False, GRAY_LOOK_AGAIN
        while True:
            time.sleep(pause)
            pause = GRAY_LOOK_AGAIN
            try:
                ghl = ghl or GHLClient()
                for key in calendar_sync.moved_blocks(ghl):
                    enqueue("ghl_block", key)
                pause = calendar_sync.gray_pause()
                bad = False
            except Exception as e:
                if not bad:
                    log(f"Couldn't look at the gray times in GHL ({str(e)[:150]}); trying again.")
                bad = True
    threading.Thread(target=loop, name="gray-watch", daemon=True).start()


def ghl_catchup_timer():
    """(Dec 31) Oryx clinics that take bookings: what GHL never told us about, every 15 minutes."""
    enqueue("ghl_catchup", "timer")
    t = threading.Timer(15 * 60, ghl_catchup_timer)
    t.daemon = True
    t.start()


def payment_timer():
    """Open Dental can't announce payments, so every PAYMENT_CHECK_MINUTES the
    worker re-checks new patients' payments and open leads. Everything else
    stays event-driven."""
    minutes = getattr(config, "PAYMENT_CHECK_MINUTES", 15)
    if minutes <= 0:
        return
    enqueue("payments", "timer")
    t = threading.Timer(minutes * 60, payment_timer)
    t.daemon = True
    t.start()


# ── Start ───────────────────────────────────────────────────────────

# ── Keep-alive: the free plan of the host puts a server to sleep after ~15 minutes without a visit ─────────────
def _keepalive_loop(url, minutes):
    """A timer inside the program: every few minutes it opens the server's own public /health address, which the
    host counts as a visit, so the server is never put to sleep."""
    import requests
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


def start_keepalive():
    """On Render the public address is known automatically (RENDER_EXTERNAL_URL). Elsewhere set KEEPALIVE_URL.
    KEEPALIVE_MINUTES (default 10, at most 14) = 0 switches it off. Returns the thread, or None."""
    try:
        minutes = float(getattr(config, "KEEPALIVE_MINUTES", 10) or 0)
    except (TypeError, ValueError):
        minutes = 10
    base = str(getattr(config, "KEEPALIVE_URL", "") or os.environ.get("RENDER_EXTERNAL_URL", "")).strip().rstrip("/")
    if minutes <= 0 or not base:
        return None
    minutes = min(minutes, 14)
    t = threading.Thread(target=_keepalive_loop, args=(base + "/health", minutes), name="keepalive", daemon=True)
    t.start()
    log(f"Keep-alive: opening {base}/health every {minutes:g} min so the host doesn't put the server to sleep.")
    return t


def _parent_alive(pid):
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok) and code.value == 259     # STILL_ACTIVE
    return os.getppid() == pid


def watch_parent():
    """Multi-clinic mode: this copy stops by itself when the front door (launcher.py) is gone, so a copy can
    never be left behind holding a port and answering for the clinic."""
    try:
        pid = int(os.environ.get("CLINIC_PARENT_PID", "0"))
    except ValueError:
        return
    if not pid:
        return

    def loop():
        while True:
            time.sleep(2)
            try:
                alive = _parent_alive(pid)
            except Exception:
                alive = True
            if not alive:
                os._exit(0)
    threading.Thread(target=loop, name="watch-parent", daemon=True).start()


def _agent_beat():
    """The clinic's Profound Agent for heartbeat.json: where Open Dental requests go and when the agent was last
    heard from. None when the clinic has no agent token (no agent)."""
    try:
        from pms.opendental import relay
        if not PMS.has_pms or not relay.token():
            return None
        st = relay.status()
        beat = {k: st.get(k) for k in ("route", "last_seen", "version", "computer", "waiting_jobs", "update")}
        if st.get("computers"):   # Oryx: every computer of the clinic, and which one is in charge
            beat["computers"] = st["computers"]
        beat["of"] = hashlib.sha256(relay.token().encode()).hexdigest()[:12]   # whose contact this is (not the token)
        h = st.get("health")
        if isinstance(h, dict):   # Dec 20: the computer's checks, for the dashboard and the daytime alerts
            beat["health"] = {k: h.get(k) for k in ("opendental", "oryx", "database", "disk_free_gb", "disk_free_pct",
                                                     "memory_free_pct", "restart_pending", "clock_off", "boot",
                                                     "received", "bad_since", "api_error", "api_ok_at", "errors",
                                                     "windows")}
        return beat
    except Exception:
        return None


_beat_now = threading.Event()


def _last_contact(agent, old):
    """Dec 27: this copy of the program has just started (Start, a Save, a deploy) and its computer hasn't called it yet.
    The contact the copy before it wrote is kept, else the dashboard says "isn't connected yet" of a connected computer.
    It ages like any other: a computer that is really off is shown as off 3 minutes after its last contact. Not kept
    after new install files (another token)."""
    if agent.get("last_seen") or not isinstance(old, dict) or not old.get("last_seen") or old.get("of") != agent.get("of"):
        return agent
    return dict(agent, **{k: old.get(k) for k in ("last_seen", "version", "computer", "health", "computers") if old.get(k)})


def start_heartbeat():
    """Every minute: heartbeat.json in the clinic's folder says this copy of the sync is alive. The dashboard's
    Overview shows green / amber / red from it. No patient data in it."""
    import json
    try:
        with open("heartbeat.json") as f:
            before = json.load(f).get("agent")
    except (OSError, ValueError, AttributeError):
        before = None
    if PMS.has_pms:
        from pms.opendental import relay
        relay.on_connect = _beat_now.set      # its computer connects: written now, not at the next minute

    def loop():
        while True:
            _beat_now.clear()
            try:
                beat = {"at": time.time(), "pms": PMS.label, "queued": work.qsize() + slow_work.qsize(),
                        "pms_down_since": pms_health.down_since()}   # Dec 4: for the alert email
                if CONNECT_ONLY:
                    beat["setup"] = True    # not started yet: the dashboard doesn't call it running
                agent = _agent_beat()
                if agent:
                    beat["agent"] = _last_contact(agent, before)   # Dec 15: the dashboard's "Agent online / last seen" and its alert
                with open("heartbeat.json.tmp", "w") as f:
                    json.dump(beat, f)
                os.replace("heartbeat.json.tmp", "heartbeat.json")
            except Exception:
                pass
            _beat_now.wait(60)
    threading.Thread(target=loop, name="heartbeat", daemon=True).start()


def main():
    watch_parent()
    data_dir = os.environ.get("DATA_DIR", "")
    if data_dir:   # keep the saved files (contact map, appointment map, ...) on the host's persistent disk
        try:
            os.makedirs(data_dir, exist_ok=True)
            probe = os.path.join(data_dir, ".write_test")
            with open(probe, "w") as f:
                f.write("ok")
            os.remove(probe)
            os.chdir(data_dir)
            log(f"Saved files live in {data_dir}.")
        except OSError as e:
            # No disk mounted there (or no permission): keep running with a temporary folder rather than not at all
            fallback = os.path.join(os.path.dirname(os.path.abspath(__file__)), "local_data",
                                    os.environ.get("CLINIC_ID", "") or "main")
            os.makedirs(fallback, exist_ok=True)
            os.chdir(fallback)
            log(f"WARNING: can't write to DATA_DIR {data_dir} ({e.strerror or e}). Is the disk added and mounted "
                f"there? Using the TEMPORARY folder {fallback} instead: saved files are lost at every deploy until "
                f"this is fixed.")
    start_heartbeat()   # after the chdir: heartbeat.json goes in the clinic's own folder
    if CONNECT_ONLY:
        log("This clinic isn't started yet: only its computer can connect.")
        return _serve(int(os.environ.get("PORT", "8080")))
    snapshots.watch(GHLClient)   # every card the sync creates / moves / changes triggers a pipeline count
    snapshots.start(GHLClient)   # the dashboard's Pipeline count: at start, after each change, and each night
    if PMS.has_pms:   # both read the practice system: a booking-only clinic has none
        try:
            import win_dates_job
            win_dates_job.start()    # the dashboard's win dates: new wins every night, all wins every 30 days
        except Exception as e:       # never stops the sync
            log(f"WARNING: the nightly win dates check didn't start ({str(e)[:150]}).")
        try:
            import production_job
            production_job.start()   # the clinic's production per month for the dashboard (start-up + every night)
        except Exception as e:       # never stops the sync
            log(f"WARNING: the production count didn't start ({str(e)[:150]}).")
        try:
            import cohort_job
            cohort_job.start()       # patient value by acquisition month for the dashboards (Oryx; every night)
        except Exception as e:       # never stops the sync
            log(f"WARNING: the cohort count didn't start ({str(e)[:150]}).")
# Two workers: a slow background job (catch-up, timer) never holds up a live change.
    _waiting_load()                    # Dec 20: GHL changes still waiting for the clinic's computer
    try:   # the computer heard from again after being off (woke up, internet back): the same as its "back" message
        from pms.opendental import relay as _relay
        _relay.on_back = lambda: threading.Thread(target=computer_back, args=("heard from again",),
                                                  name="computer-back", daemon=True).start()
    except Exception:
        pass
    threading.Thread(target=worker, args=(work,), daemon=True).start()
    threading.Thread(target=worker, args=(slow_work,), daemon=True).start()
    if TWO_WAY:
        enqueue("catchup", "startup")  # one-time, for changes made while offline
        start_gray_watch()
        t = threading.Timer(getattr(config, "PAYMENT_CHECK_MINUTES", 15) * 60, payment_timer)
        t.daemon = True
        t.start()
    if pms.writing():
        log(f"{PMS.label}: bookings of the TEST PATIENTS go into it (ORYX_WRITES = test); everybody else's stay in GHL.")
        t = threading.Timer(60, ghl_catchup_timer)      # once it has been read
        t.daemon = True
        t.start()
    if not PMS.pushes_events:
        pms.start(GHLClient())   # a polled PMS (Oryx): read every few seconds and mirrored into GHL
    log(f"Practice system: {PMS.label}" + ("" if TWO_WAY else " (read-only: bookings stay in GHL)" if PMS.has_pms
                                             else " (booking-only: bookings stay in GHL, each gets its card)") + ".")

    def _stage_check():
        try:
            handlers.check_stage_settings(GHLClient())
        except Exception as e:
            log(f"Stage check failed: {e}")
    threading.Thread(target=_stage_check, name="stage-check", daemon=True).start()
    start_keepalive()
    port = int(os.environ.get("PORT", "8080"))
    if not WEBHOOK_SECRET:
        log("WARNING: WEBHOOK_SECRET is not set -- /ghl will refuse all requests.")
    log(f"Listening on port {port}. Waiting for changes...")
    _serve(port)


def _serve(port):
    try:
        from waitress import serve
        serve(app, host="0.0.0.0", port=port, threads=16)   # Dec 4: was waitress's 4 (the booking form's bursts)
    except ImportError:
        app.run(host="0.0.0.0", port=port)


if __name__ == "__main__":
    main()
