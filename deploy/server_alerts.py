"""Email alerts for the server's owner: something on the server needs fixing now (Dec 4).

Runs in the front door (launcher.py) only. A watchdog looks every minute at what the clinics leave in their folders
and at the server itself, and emails ALERT_EMAIL_TO:
  - a clinic not started (a setting missing), crashing again and again, or silent (no heartbeat) for 30+ minutes
  - a clinic's GHL sign-in not working (the sync can't reach GHL)
  - its practice system (Open Dental / Oryx) not answering for 15+ minutes
  - errors: a crash (HTTP 500) in a clinic or in the dashboard; 3+ changes failing to sync within an hour
  - something unusual: 10+ wrong dashboard passwords in 15 minutes, the disk 90% full, a clinic's queue stuck above 200
  - 5+ events from Profound's GHL app refused in an hour for their signature (e.g. GHL switched its key)
One email when it starts, again at most every ALERT_REPEAT_HOURS (6) while it lasts, and "Fixed" when it's over.
No patient details and no secrets in an email: which clinic, what, since when, where to look.

Render settings (environment, the front door only; never passed to the clinics):
  ALERT_EMAIL_TO        you@example.com (several: separated by commas)
  ALERT_SMTP_USER       the Gmail address it is sent from
  ALERT_SMTP_PASSWORD   that Gmail account's app password (Google Account > Security > App passwords)
  ALERT_SMTP_HOST       smtp.gmail.com (default)     ALERT_SMTP_PORT   587 (default)
  ALERT_REPEAT_HOURS    6 (default)
Without ALERT_EMAIL_TO / ALERT_SMTP_USER / ALERT_SMTP_PASSWORD nothing is sent (the log says so once).
Test from the Render Shell:  python send_test_alert.py
"""
import json
import os
import shutil
import smtplib
import threading
import time
from email.message import EmailMessage

import problem_help

LOCK = threading.Lock()
SETTINGS = ("ALERT_EMAIL_TO", "ALERT_SMTP_USER", "ALERT_SMTP_PASSWORD", "ALERT_SMTP_HOST", "ALERT_SMTP_PORT",
            "ALERT_REPEAT_HOURS")
GRACE = 300            # seconds after the server starts before the watchdog speaks (a deploy restarts everything)
EVERY = 60             # seconds between looks
SILENT_MIN = 30        # a running clinic with no heartbeat for this long
PMS_DOWN_MIN = 15      # its practice system not answering for this long
CRASHES = 3            # restarts within CRASH_WINDOW_MIN
CRASH_WINDOW_MIN = 15
FAILED_PER_HOUR = 3    # "A change failed after every retry" in the last hour
COMPUTER_BAD_MIN = 10  # Dec 20: a check failing this long on the clinic's computer (while it's on)
WAITING_MIN = 30       # an online booking waiting this long for the practice system to be written
SIGNIN_FAILS = 10      # wrong dashboard passwords within 15 minutes
DISK_FULL = 0.90
QUEUE_STUCK = 200


def log(msg):
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] [alerts] {msg}", flush=True)


# ── Sending ─────────────────────────────────────────────────────────

def settings(environ=None):
    env = os.environ if environ is None else environ
    to = [x.strip() for x in str(env.get("ALERT_EMAIL_TO") or "").split(",") if x.strip()]
    try:
        repeat = float(env.get("ALERT_REPEAT_HOURS") or 6)
    except ValueError:
        repeat = 6.0
    return {"to": to, "user": str(env.get("ALERT_SMTP_USER") or "").strip(),
            "password": str(env.get("ALERT_SMTP_PASSWORD") or "").replace(" ", ""),
            "host": str(env.get("ALERT_SMTP_HOST") or "smtp.gmail.com").strip(),
            "port": int(env.get("ALERT_SMTP_PORT") or 587), "repeat": max(0.25, repeat)}


def configured(environ=None):
    s = settings(environ)
    return bool(s["to"] and s["user"] and s["password"])


def send(subject, text, environ=None):
    """One email to ALERT_EMAIL_TO. True when the mail server took it; never raises (a failure is logged)."""
    s = settings(environ)
    if not configured(environ):
        return False
    msg = EmailMessage()
    msg["Subject"] = f"[Profound Connector] {subject}"
    msg["From"] = s["user"]
    msg["To"] = ", ".join(s["to"])
    msg.set_content(text)
    try:
        with smtplib.SMTP(s["host"], s["port"], timeout=20) as smtp:
            smtp.starttls()
            smtp.login(s["user"], s["password"])
            smtp.send_message(msg)
        return True
    except Exception as e:
        log(f"couldn't send the alert email ({e.__class__.__name__}: {str(e)[:150]})")
        return False


# ── What's going on (server_alerts.json next to the clinics' folders) ──

def _state_file():
    return os.path.join(os.environ.get("DATA_ROOT") or os.environ.get("DATA_DIR") or ".", "server_alerts.json")


def _read():
    try:
        with open(_state_file()) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(data):
    path = _state_file()
    try:
        with open(path + ".tmp", "w") as f:
            json.dump(data, f, indent=1)
        os.replace(path + ".tmp", path)
    except OSError as e:
        log(f"couldn't save the alerts' state ({e})")


def _stamp(t):
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(t))


def _footer():
    base = str(os.environ.get("RENDER_EXTERNAL_URL") or "").rstrip("/")
    return ("\n\n" + (f"Dashboard: {base}/dashboard\n" if base else "") +
            "Details: Render > Profound-Connector > Logs, around the time above.\n"
            "(Sent by the server's watchdog. No patient details are ever put in these emails.)")


def problem(key, title, text, now=None, kind="problem"):
    """Something is wrong. Emails when it's new, then again at most every ALERT_REPEAT_HOURS while it lasts.
    kind "event": a one-off (a crash): repeated the same way, never followed by "Fixed".
    Returns "sent", "quiet" (already told) or "off" (alerts not set up)."""
    now = time.time() if now is None else now
    repeat = settings()["repeat"] * 3600
    with LOCK:
        data = _read()
        old = data.get(key)
        if old and now - old.get("sent", 0) < repeat:
            old["seen"], old["count"] = now, old.get("count", 1) + 1
            _write(data)
            return "quiet"
        first = old.get("first", now) if old else now
        entry = {"title": title, "kind": kind, "first": first, "seen": now, "sent": now,
                 "count": (old or {}).get("count", 0) + 1}
        data[key] = entry
        _write(data)
    if not configured():
        return "off"
    again = f" (still going, since {_stamp(first)})" if old else ""
    body = f"{title}{again}\n\n{text}\n\nFirst seen: {_stamp(first)}\nNow: {_stamp(now)}" + _footer()
    return "sent" if send(("Still: " if old else "") + title, body) else "off"


def fixed(key, now=None):
    """The problem is over: one "Fixed" email (only for a problem that was emailed). True when there was one."""
    now = time.time() if now is None else now
    with LOCK:
        data = _read()
        old = data.pop(key, None)
        if old is None:
            return False
        _write(data)
    if old.get("kind") == "problem" and configured():
        send(f"Fixed: {old.get('title', key)}",
             f"Fixed: {old.get('title', key)}\n\nStarted: {_stamp(old.get('first', now))}\nOver: {_stamp(now)}"
             + _footer())
    return True


def active():
    return _read()


def event_in_background(key, title, text):
    """A crash in the dashboard (in a request): emailed from a thread, so the page isn't held up."""
    threading.Thread(target=problem, args=(key, title, text), kwargs={"kind": "event"}, daemon=True).start()


def where_from(exc):
    """'file.py:123 in function' of the innermost frame of our own code (never the error's text, which can hold a
    patient's name)."""
    tb, here = getattr(exc, "__traceback__", None), ""
    root = os.path.dirname(os.path.abspath(__file__))
    while tb is not None:
        f = tb.tb_frame.f_code.co_filename
        if os.path.abspath(f).startswith(root) and "site-packages" not in f:
            here = f"{os.path.relpath(f, root)}:{tb.tb_lineno} in {tb.tb_frame.f_code.co_name}"
        tb = tb.tb_next
    return here or "unknown place"


# ── The watchdog ────────────────────────────────────────────────────

_crash_log = {}        # clinic id -> [(time, its restart count)]
_errors_seen = {}      # clinic id -> the newest server error already emailed ("at")
_started = [time.time()]


def _load(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data
    except (OSError, ValueError):
        return None


def _since(t):
    return _stamp(t) if t else "unknown"


REFUSED_PER_HOUR = 5   # GHL app events refused for their signature


def _reasons(entries, pms=""):
    """Why the changes failed and what to do, each reason once, the most frequent first (never a patient's name)."""
    seen = {}
    for e in entries:
        h = problem_help.explain(e, pms=pms or "the practice system")
        seen.setdefault(h["why"], [0, h])[0] += 1
    out = []
    for n, h in sorted(seen.values(), key=lambda x: -x[0])[:5]:
        out.append(f"{n} time{'s' if n > 1 else ''}: {h['what']} {h['why']}\nWhat to do: {h['todo']}"
                   + (f"\nFor Profound: {h['tech']}" if h["tech"] else ""))
    return "\n\n".join(out)


def check(clinics, data_root, now=None, audit=None, disk=None, refused=0):
    """What's wrong right now: {key: (title, text)}. clinics: {id: launcher.Clinic}; audit: the dashboard's newest
    audit entries ({"at": ISO, "action"}); disk: (total, used) bytes of the data disk."""
    now = time.time() if now is None else now
    out = {}
    up_for = now - _started[0]
    for cid, c in sorted(clinics.items()):
        folder = os.path.join(data_root, cid)
        if getattr(c, "problem", ""):
            out[f"stopped:{cid}"] = (f"{cid}: not started",
                                     f"The clinic '{cid}' isn't running: {c.problem}\nNothing syncs for it.\n\n"
                                     f"What to do: fix that setting (the clinic's Setup page, or Render for a clinic set up "
                                     f"there), then start the clinic again.")
            continue
        hist = [x for x in _crash_log.get(cid, []) if now - x[0] <= CRASH_WINDOW_MIN * 60]
        restarts = int(getattr(c, "restarts", 0) or 0)
        if not hist or hist[-1][1] != restarts:
            hist.append((now, restarts))
        _crash_log[cid] = hist
        if restarts - hist[0][1] >= CRASHES:
            out[f"crash:{cid}"] = (f"{cid}: keeps crashing",
                                   f"The clinic '{cid}' restarted {restarts - hist[0][1]} times in the last "
                                   f"{CRASH_WINDOW_MIN} minutes.\n\nWhat to do: open the log on Render and look for "
                                   f"'{cid}' just before each restart: the last lines say why it stops. If it began "
                                   f"after a deploy, go back to the deploy before it (Render, Events, Rollback).")
        beat = _load(os.path.join(folder, "heartbeat.json")) or {}
        at = beat.get("at") if isinstance(beat.get("at"), (int, float)) else None
        running = c.running() if hasattr(c, "running") else True
        if running and up_for >= SILENT_MIN * 60 and (at is None or now - at >= SILENT_MIN * 60):
            out[f"silent:{cid}"] = (f"{cid}: the sync went quiet",
                                    f"The clinic '{cid}' hasn't reported in for "
                                    f"{'a long time' if at is None else str(int((now - at) // 60)) + ' minutes'} "
                                    f"(last: {_since(at)}). It may be stuck: nothing syncs for it.\n\nWhat to do: restart "
                                    f"the service on Render (Manual Deploy, Restart service). If it goes quiet again, the log "
                                    f"shows the last thing it did.")
        down = beat.get("pms_down_since")
        agent = beat.get("agent") if isinstance(beat.get("agent"), dict) else None
        if agent and str(agent.get("route") or "cloud") == "agent" and (
                not isinstance(agent.get("last_seen"), (int, float)) or now - agent["last_seen"] >= 180):
            down = None   # Dec 20: the clinic's computer is off (the clinic is closed): not an Open Dental problem
        ox = ((agent or {}).get("health") or {}).get("oryx") if isinstance((agent or {}).get("health"), dict) else None
        if ox and ox != "in":
            down = None   # Dec 30: said below (its computer needs something), or nobody is signed in to Windows (closed)
        if isinstance(down, (int, float)) and now - down >= PMS_DOWN_MIN * 60:
            pms = beat.get("pms") or "The practice system"
            out[f"pms:{cid}"] = (f"{cid}: {pms} isn't answering",
                                 f"{pms} hasn't answered the clinic '{cid}' since {_since(down)} "
                                 f"({int((now - down) // 60)} minutes). Appointments aren't syncing.\n\nWhat to do: "
                                 + ("see if the clinic can open Oryx in a browser. If they can, restart the computer with the "
                                    "Profound program." if "oryx" in str(pms).lower() else
                                    "ask the clinic if Open Dental opens on their computers, and if the computer that connects it "
                                    "to us is on (the one with the Profound program, or with the eConnector).")
                                 + " Nothing is lost: what was missed is caught up when it answers again.")
        h = agent.get("health") if agent and isinstance(agent.get("health"), dict) else None
        if h and isinstance(agent.get("last_seen"), (int, float)) and now - agent["last_seen"] < 180:
            # Dec 20: problems on the clinic's computer while it's on (never for a normal shutdown)
            why, todo, _who = problem_help.COMPUTER.get(h.get("opendental"), ("Open Dental isn't ready there.", "Restart that "
                              "computer. If it's still so after 10 minutes, look at its log (Clinic computer tab).", ""))
            what = {"opendental": (f"Open Dental can't take new bookings and changes at this clinic. {why} Online bookings "
                                   f"wait.", todo),
                    "database": ("Open Dental's data on the clinic's computer can't be read by the Profound program.",
                                 "check that Open Dental opens on that computer. If it does, open the Profound program there: it "
                                 "sets the reading up again."),
                    "disk": (f"The clinic's computer is almost out of disk space ({h.get('disk_free_gb')} GB free).",
                             "ask the clinic (or their IT) to free some space on it: Open Dental itself stops working on a full "
                             "disk.")}
            what["oryx"] = {
                "box": ("Somebody at the clinic has to sign in to Oryx on the computer with the Profound program. Until then Oryx isn't "
                        "read there.", "ask the clinic to sign in to Oryx in the small box at the bottom right of that computer's screen."),
                "runtime": ("The clinic's computer doesn't have Microsoft Edge WebView2, so the Profound program can't open Oryx.",
                            "ask the clinic (or their IT) to install Microsoft's Evergreen WebView2 Runtime there.")}.get(h.get("oryx"), (
                "The Profound program can't open Oryx on the clinic's computer.", "ask the clinic to restart that computer. If it's still "
                "so after 10 minutes, look at its log (Clinic computer tab)."))
            for name, since in (h.get("bad_since") or {}).items():
                if name == "oryx" and h.get("oryx") == "nobody":
                    continue                    # nobody is signed in to Windows: the clinic is closed
                if name in what and isinstance(since, (int, float)) and now - since >= COMPUTER_BAD_MIN * 60:
                    out[f"computer:{cid}:{name}"] = (f"{cid}: a problem on the clinic's computer",
                                                     f"{what[name][0]} Since {_since(since)}.\n\nWhat to do: {what[name][1]} "
                                                     f"The dashboard's Clinic computer tab shows its checks.")
            off = h.get("clock_off")
            if isinstance(off, (int, float)) and abs(off) >= 300:
                out[f"computer:{cid}:clock"] = (f"{cid}: the clinic computer's clock is wrong",
                                                f"The clinic's computer is {abs(off) / 60:.0f} minutes "
                                                f"{'ahead' if off > 0 else 'behind'}. Appointment times can be "
                                                f"affected.\n\nWhat to do: on that computer, open Windows Settings, Time & "
                                                f"language, Date & time, turn on 'Set time automatically' and press 'Sync now'.")
        queued = beat.get("queued")
        if isinstance(queued, int) and queued > QUEUE_STUCK:
            out[f"queue:{cid}"] = (f"{cid}: work is piling up",
                                   f"The clinic '{cid}' has {queued} changes waiting to be copied (usually a "
                                   f"handful). Something is slowing it down or failing.\n\nWhat to do: look at the clinic's "
                                   f"Problems page and at the last lines of the log on Render. If the number doesn't go down "
                                   f"within an hour, restart the service on Render: nothing is lost.")
        auth = _load(os.path.join(folder, "ghl_auth.json")) or {}
        if auth.get("wanted") == "app" and auth.get("using") != "app":
            why = str(auth.get("error") or "not started yet")[:150]
            out[f"ghl:{cid}"] = (f"{cid}: GHL connection broken",
                                 f"The clinic '{cid}' can't use its GHL app connection ({why}). "
                                 f"{'Nothing reaches GHL.' if auth.get('using') == 'none' else 'It uses the old private token meanwhile.'} "
                                 f"\n\nWhat to do: open the clinic's Setup page on the dashboard and press Connect GHL again "
                                 f"(or send the clinic the link to do it).")
        probs = _load(os.path.join(folder, "problems.json")) or {}
        hour_ago = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 3600))
        failing = [e for e in probs.values() if isinstance(e, dict) and e.get("kind") == "failed"
                   and str(e.get("last") or "") >= hour_ago]
        failed = len(failing)
        long_ago = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - WAITING_MIN * 60))
        waiting = sum(1 for e in probs.values() if isinstance(e, dict) and e.get("kind") == "waiting"
                      and str(e.get("first") or "9") <= long_ago)
        if waiting:
            out[f"waiting:{cid}"] = (f"{cid}: online bookings waiting for the practice system",
                                     f"{waiting} online booking(s) at '{cid}' have waited more than {WAITING_MIN} "
                                     f"minutes to be written into the practice system (it can't be written right "
                                     f"now). The patients are booked in GHL, and the bookings go in by themselves when it can "
                                     f"be written.\n\nWhat to do: look at the clinic's Problems page: it says why they wait "
                                     f"(usually the clinic's computer is off, or Open Dental doesn't open there) and what to do.")
        if failed >= FAILED_PER_HOUR:
            out[f"failed:{cid}"] = (f"{cid}: changes failing to sync",
                                    f"{failed} changes failed after every retry in the last hour at '{cid}'.\n\n"
                                    + _reasons(failing, str(beat.get("pms") or ""))
                                    + "\n\nThe dashboard's Problems page lists them, with the patients.")
    if refused >= REFUSED_PER_HOUR:
        out["ghl_signature"] = ("GHL app events refused (signature)",
                                f"{refused} events from Profound's GHL app were refused in the last hour: their "
                                f"signature didn't match GHL's public key on the server.\n\nWhat to do: if GHL switched keys "
                                f"(Dec 21, 2026), put the new key in GHL_WEBHOOK_PUBLIC_KEY on Render (Environment) "
                                f"and empty GHL_WEBHOOK_PUBLIC_KEY_2. Until then, clinics using the app's events "
                                f"don't get GHL's changes.")
    if disk:
        total, used = disk
        if total and used / total >= DISK_FULL:
            out["disk"] = ("The data disk is almost full",
                           f"The disk is {used / total:.0%} full ({used // 2**20} of {total // 2**20} MB). When it's "
                           f"full the clinics can't save what they've synced.\n\nWhat to do: make it bigger on Render "
                           f"(the service, Disks).")
    if audit:
        cut = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now - 15 * 60))
        bad = [e for e in audit if e.get("action") == "sign-in failed" and str(e.get("at") or "") >= cut]
        if len(bad) >= SIGNIN_FAILS:
            who = len({e.get("who") for e in bad})
            out["signins"] = ("Many wrong dashboard passwords",
                              f"{len(bad)} wrong passwords in the last 15 minutes, for {who} account(s). Someone may "
                              f"be guessing passwords.\n\nWhat to do: look at the dashboard's Activity log for the "
                              f"accounts. If it wasn't their owner, give them a new password (Admin, Accounts).")
    return out


def new_errors(clinics, data_root):
    """Crashes the clinics recorded (server_errors.json in their folders) since the last look: [(cid, entry)]."""
    found = []
    for cid in sorted(clinics):
        items = _load(os.path.join(data_root, cid, "server_errors.json")) or []
        last = _errors_seen.get(cid)
        fresh = [e for e in items if isinstance(e, dict) and (last is None or str(e.get("at")) > last)]
        if items:
            _errors_seen[cid] = max(str(e.get("at")) for e in items if isinstance(e, dict))
        if last is not None:              # the first look only takes note of what's already there
            found += [(cid, e) for e in fresh]
    return found


def _refused(now):
    try:
        from dashboard import events
        return events.refused_since(now - 3600)
    except Exception:
        return 0


def tick(clinics, data_root, now=None, audit=None, disk=None):
    """One look: new problems emailed, ongoing ones repeated when due, the ones that are over "Fixed"."""
    now = time.time() if now is None else now
    if now - _started[0] < GRACE:
        return {}
    wrong = check(clinics, data_root, now, audit, disk, refused=_refused(now))
    for key, (title, text) in wrong.items():
        problem(key, title, text, now)
    for key, entry in list(active().items()):
        if entry.get("kind") == "problem" and key not in wrong:
            fixed(key, now)
        elif entry.get("kind") == "event" and now - entry.get("sent", now) > settings()["repeat"] * 3600:
            fixed(key, now)                 # an old one-off: forgotten (no email)
    for cid, e in new_errors(clinics, data_root):
        problem(f"error:{cid}:{e.get('type')}:{e.get('where')}", f"{cid}: a crash ({e.get('type')})",
                f"A request to the clinic '{cid}' crashed at {e.get('at')} UTC.\nPage: {e.get('path')}\n"
                f"Where: {e.get('where')}\n\nWhat to do: this is a mistake in our own program: send this email to whoever "
                f"maintains the connector. The sync itself goes on.", now, kind="event")
    return wrong


def _audit():
    try:
        from dashboard import store
        return store.read_audit(500)
    except Exception:
        return []


def _disk(data_root):
    try:
        u = shutil.disk_usage(data_root)
        return u.total, u.used
    except OSError:
        return None


def look(clinics, data_root):
    """One minute's work: the problem alerts (after the first 5 minutes) and the bookings' BCC copies (Dec 4: always,
    booking_bcc.py). Never raises."""
    try:
        tick(clinics, data_root, audit=_audit(), disk=_disk(data_root))
    except Exception as e:
        log(f"the watchdog's look failed ({e.__class__.__name__}: {str(e)[:150]})")
    try:   # Dec 20: a clinic whose computer has connected uses it only (no choice on the dashboard any more)
        import clinic_registry
        clinic_registry.use_connected_computers(list(clinics), data_root)
    except Exception as e:
        log(f"switching clinics to their computer failed ({e.__class__.__name__}: {str(e)[:150]})")
    try:
        import booking_bcc
        booking_bcc.send_pending(clinics, data_root)
    except Exception as e:
        log(f"the bookings' BCC copies failed ({e.__class__.__name__}: {str(e)[:150]})")


def start(clinics, data_root):
    """The watchdog thread (launcher.main). Says once in the log whether emails are set up."""
    _started[0] = time.time()
    log("email alerts are ON (to " + ", ".join(settings()["to"]) + ")" if configured() else
        "email alerts are OFF: set ALERT_EMAIL_TO, ALERT_SMTP_USER and ALERT_SMTP_PASSWORD on Render to get them.")

    def loop():
        while True:
            time.sleep(EVERY)
            look(clinics, data_root)
    threading.Thread(target=loop, name="alerts", daemon=True).start()
