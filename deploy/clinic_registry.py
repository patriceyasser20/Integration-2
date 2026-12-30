"""Clinics added from the dashboard's connection form (phase 3), kept in the vault instead of Render settings.

    in the vault:  ("_registry", "clinics")      {cid: {"name", "pms", "created_by", "created_at", "settings": {...}}}
                   (cid, "settings_secret")       {"OPENDENTAL_CUSTOMER_KEY": ..., "WEBHOOK_SECRET": ..., ...}

At start the launcher calls install(launcher, environ): every registered clinic is added to CLINICS and its settings
are put in as <ID>__NAME variables, exactly as if they had been typed on Render. A variable that really is on Render
always wins (so a clinic can still be fixed from Render). start(cid) starts a newly added clinic without a deploy.

Names are the usual setting names: CFG_<NAME> for config.<NAME> (CFG_PMS, CFG_GHL_LOCATION_ID, ...), plus
WEBHOOK_SECRET and the practice system's keys, which the program reads under their own names.

A new Open Dental clinic needs no Open Dental key (Dec 22): add() makes the token of its own computer (AGENT_TOKEN), and
connect(cid) lets that computer connect before the clinic starts, for the connection check and the preview.
"""
import json
import os
import re
import secrets
import threading
import time

import clinic_time
import vault

REG = ("_registry", "clinics")
SECRET = "settings_secret"
_FROM_REGISTRY = set()          # variable names this module put in (so a later change can replace them)
_LOCK = threading.Lock()
_APPLY_LOCK = threading.Lock()

KEYS = "keys_secret"           # (cid, KEYS): the keys of a clinic set up on RENDER, moved here from its Secret File
MOVABLE = {"opendental": ["OPENDENTAL_CUSTOMER_KEY", "WEBHOOK_SECRET"],
           "oryx": ["ORYX_OFFICE", "ORYX_USERNAME", "ORYX_PASSWORD", "WEBHOOK_SECRET"]}
PMS_SECRETS = {"opendental": ["OPENDENTAL_CUSTOMER_KEY"], "oryx": ["ORYX_USERNAME", "ORYX_PASSWORD"],
               "ghl_only": []}   # booking-only: no practice system, so no keys
PMS_PLAIN = {"opendental": [], "oryx": ["ORYX_OFFICE"], "ghl_only": []}


def log(msg):
    from datetime import datetime
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def oryx_address(value):
    """The clinic's own Oryx address, "abc.myoryx.ca", from whatever part of it was pasted. ValueError when it isn't one."""
    m = re.match(r"^(?:https://)?([a-z0-9][a-z0-9-]*\.myoryx\.(?:ca|com))(?:/.*)?$", str(value or "").strip().lower())
    if not m:
        raise ValueError("paste the clinic's whole Oryx address, as in the browser when Oryx is open (e.g. abc.myoryx.ca)")
    return m.group(1)


def is_oryx(cid):
    e = get(cid)
    if e:
        return e.get("pms") == "oryx"
    try:
        return str(effective(cid, "PMS") or "").strip().strip('"').lower() == "oryx"
    except Exception:
        return False


def _prefix(cid):
    import re
    return re.sub(r"[^A-Z0-9]", "_", cid.upper()) + "__"


def available():
    return vault.configured()


def clinics():
    """{cid: entry} of the registered clinics (no secrets)."""
    if not available():
        return {}
    return vault.get(*REG) or {}


def get(cid):
    return clinics().get(cid)


def settings_of(cid):
    """All of a registered clinic's settings, secrets included (for the clinic's own process only)."""
    e = get(cid) or {}
    out = dict(e.get("settings") or {})
    out.update(vault.get(cid, SECRET) or {})
    return out


SYSTEM_TAG = {"opendental": "od", "oryx": "ox", "ghl_only": "bk"}


def make_id(name, pms):
    """A new clinic's id: its practice system + 6 random digits, e.g. OD597220 (Open Dental) or OX318405 (Oryx).
    Kept lower-case inside (od597220: addresses /c/od597220/...), shown in capitals. Never one that's already used.
    (name is not used: kept so callers don't change.)"""
    import secrets
    import launcher
    taken = set(launcher.clinic_ids(os.environ)) | set(clinics())
    while True:
        cid = SYSTEM_TAG.get(pms, "cl") + f"{secrets.randbelow(900000) + 100000}"
        if cid not in taken:
            return cid


def add(cid, name, pms, plain, secret, who):
    """A new clinic: its name, practice system and first settings. Raises ValueError when it can't be added."""
    import launcher
    cid = str(cid or "").strip().lower()
    if not launcher.ID_RE.match(cid):
        raise ValueError("the clinic id may only use letters, digits, - and _ (e.g. smiles-oakville)")
    if pms not in PMS_SECRETS:
        raise ValueError("pick Open Dental, Oryx or No practice system")
    existing = set(launcher.clinic_ids(os.environ)) | set(clinics())
    if cid in existing:
        raise ValueError(f"there is already a clinic '{cid}'")
    launcher.clinic_ids({"CLINICS": ",".join(sorted(existing | {cid}))})   # checks the settings prefixes don't clash
    # Dec 30: an Oryx clinic is read by the program on its computer: only its Oryx address is needed, no sign-in here
    by_computer = pms == "oryx" and not any(str(secret.get(k) or "").strip() for k in PMS_SECRETS["oryx"])
    if by_computer:
        plain = dict(plain, ORYX_OFFICE=oryx_address(plain.get("ORYX_OFFICE")))
    for k in () if by_computer else PMS_SECRETS[pms]:
        if pms != "opendental" and not str(secret.get(k) or "").strip():
            raise ValueError(f"{k} is needed for Oryx")
    for k in PMS_PLAIN[pms]:
        if not str(plain.get(k) or "").strip():
            raise ValueError(f"{k} is needed for Oryx")
    # its own (empty) calendar list, so config.py's built-in one (Demo Dental's) is never used for it, and GHL's
    # app events passed on to it (a new clinic has no sync workflows in GHL)
    # ...and its own booking-form details (its name), so config.py's (Demo Dental's) are never shown for it
    settings = {"CFG_PMS": pms, "CFG_GHL_AUTH": "app", "CFG_GHL_EVENTS": "app", "CFG_CALENDAR_MAP": "[]",
                "CFG_INTEGRATION_START": clinic_time.day(clinic_time.shared()),   # (the server is on UTC)
                "CFG_SCHEDULER_CLINIC": json.dumps({"name": str(name or "").strip()[:80]})}
    settings.update({k: str(v).strip() for k, v in plain.items() if str(v or "").strip()})
    if pms == "opendental" and not str(secret.get("OPENDENTAL_CUSTOMER_KEY") or "").strip():
        # Dec 22: no Open Dental key at all. The Profound program on the clinic's computer does everything; this token,
        # made here and put in its install file, is how the server knows it.
        secret = dict(secret, AGENT_TOKEN=secrets.token_urlsafe(32))
        settings["CFG_OPENDENTAL_ROUTE"] = "agent"
    if by_computer:
        secret = {"AGENT_TOKEN": secrets.token_urlsafe(32)}
    vault.put(cid, SECRET, dict({k: str(v).strip() for k, v in secret.items() if str(v or "").strip()},
                                WEBHOOK_SECRET=secrets.token_urlsafe(32)))

    def put(reg):
        reg = dict(reg or {})
        if cid in reg:
            raise ValueError(f"there is already a clinic '{cid}'")
        reg[cid] = {"name": str(name or cid).strip()[:80], "pms": pms, "created_by": who,
                    "created_at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), "settings": settings}
        return reg
    vault.update(*REG, put)
    merge_into(os.environ)
    return cid


def rename(cid, name):
    """Changes a dashboard clinic's display name (its id, addresses and settings stay the same)."""
    name = " ".join(str(name or "").split())[:80]
    if not name:
        raise ValueError("the clinic needs a name")

    def put(reg):
        reg = dict(reg or {})
        if cid not in reg:
            raise ValueError(f"'{cid}' wasn't added from the dashboard")
        reg[cid] = dict(reg[cid], name=name)
        return reg
    vault.update(*REG, put)


def update_settings(cid, plain):
    """Adds / changes a registered clinic's (non-secret) settings."""
    def put(reg):
        reg = dict(reg or {})
        if cid not in reg:
            raise ValueError(f"'{cid}' wasn't added from the dashboard")
        reg[cid] = dict(reg[cid], settings=dict(reg[cid].get("settings") or {},
                                                **{k: str(v) for k, v in plain.items() if v not in (None, "")}))
        return reg
    vault.update(*REG, put)
    merge_into(os.environ)


def remove(cid):
    """Removes a clinic added from the dashboard that ISN'T running: its entry, its encrypted settings and its GHL
    connection. Its saved files (DATA_DIR/<id>/) are kept. Returns "" or why it can't be removed."""
    if running(cid):
        return "it's running: it can only be removed after it was stopped (a restart without it)"
    disconnect(cid)
    removed = []

    def take(reg):
        reg = dict(reg or {})
        if reg.pop(cid, None) is not None:
            removed.append(cid)
        return reg
    vault.update(*REG, take)
    if not removed:
        return f"'{cid}' wasn't added from the dashboard"
    for name in (SECRET, "ghl_oauth"):
        vault.delete(cid, name)
    with _LOCK:
        pre = _prefix(cid)
        for key in [k for k in _FROM_REGISTRY if k.startswith(pre)]:
            os.environ.pop(key, None)
            _FROM_REGISTRY.discard(key)
        ids = [c for c in str(os.environ.get("CLINICS", "")).split(",") if c.strip() and c.strip().lower() != cid]
        os.environ["CLINICS"] = ",".join(ids)
    return ""


def _file_names(cid, environ):
    """The setting names in the clinic's settings file, both with and without CFG_ (so either spelling wins)."""
    try:
        import launcher
        names = set(launcher.file_settings(cid, environ)[0])
    except Exception:
        return set()
    return names | {"CFG_" + n for n in names} | {n[4:] for n in names if n.startswith("CFG_")}


def effective(cid, name):
    """The value this clinic really uses (Render variable > Secret File > dashboard), e.g. its WEBHOOK_SECRET."""
    import launcher
    _shared, own = launcher.split_environment(cid, launcher.clinic_ids(os.environ), os.environ)
    return own.get("CFG_" + name) or own.get(name) or ""   # (Dec 7) CFG_<NAME> first: the program reads it first


# ── the practice system's login (Dec 7: Mississauga's Oryx password changed) ─────────────────────────────────────
LOGIN_FIELDS = {"opendental": [("OPENDENTAL_CUSTOMER_KEY", "Customer key", True)],
                "oryx": [("ORYX_OFFICE", "Office", False), ("ORYX_USERNAME", "User name", False),
                         ("ORYX_PASSWORD", "Password", True)]}   # (name, label, hidden until Show)


def login_source(cid, name, environ=None):
    """Where the clinic's program gets this login value: "Render variable", "Secret File" (both win: changed only on
    Render) or "dashboard" (the encrypted store, changed here)."""
    environ = os.environ if environ is None else environ
    if any(k in environ and k not in _FROM_REGISTRY for k in (_prefix(cid) + name, _prefix(cid) + "CFG_" + name)):
        return "Render variable"
    if name in _file_names(cid, environ):
        return "Secret File"
    return "dashboard"


def set_login(cid, name, value):
    """Changes one value of the clinic's practice-system login, kept encrypted, the others untouched. A clinic added
    here: its own settings; a clinic set up on Render: the encrypted store (used where Render doesn't set it).
    ValueError when it's set on Render (that one wins, so it's changed there) or empty."""
    value = str(value or "").strip()
    if not value:
        raise ValueError("it can't be empty")
    src = login_source(cid, name)
    if src != "dashboard":
        raise ValueError(f"it's set on Render ({src}), which wins: change it there")
    def both(stored):
        """Every spelling already kept gets the new value (Dec 7: a clinic moved from Render kept the Oryx password
        as CFG_ORYX_PASSWORD too, which the program reads first: changing only ORYX_PASSWORD left the old one used)."""
        names = [n for n in (name, "CFG_" + name) if n in stored] or [name]
        stored.update({n: value for n in names})
        return stored
    e = get(cid)
    if e:
        plain_names = {n for names in PMS_PLAIN.values() for n in names}
        st = e.get("settings") or {}
        if name in plain_names or "CFG_" + name in st or name in st:
            update_settings(cid, both({k: v for k, v in st.items() if k in (name, "CFG_" + name)}))
        stored = dict(vault.get(cid, SECRET) or {})
        if name not in plain_names or name in stored or "CFG_" + name in stored:
            vault.put(cid, SECRET, both(stored))
    else:
        vault.put(cid, KEYS, both(dict(vault.get(cid, KEYS) or {})))
    merge_into(os.environ)


def new_webhook_secret(cid):
    """A fresh WEBHOOK_SECRET in the vault (used once no Render variable / Secret File sets one). Takes effect at
    the clinic's next start."""
    s = vault.get(cid, SECRET) or {}
    s["WEBHOOK_SECRET"] = secrets.token_urlsafe(32)
    vault.put(cid, SECRET, s)
    merge_into(os.environ)


def merge_into(environ):
    """Puts the registered clinics into environ (CLINICS and <ID>__NAME). A real variable always wins."""
    try:
        reg = clinics()
    except Exception as e:
        log(f"WARNING: the clinics added from the dashboard couldn't be read ({str(e)[:150]}); only the clinics "
            f"set on Render start.")
        return []
    added = []
    with _LOCK:
        ids = [c.strip().lower() for c in str(environ.get("CLINICS", "")).replace(";", ",").replace(" ", ",").split(",")
               if c.strip()]
        for cid in reg:
            try:
                values = settings_of(cid)
            except Exception as e:
                log(f"WARNING: [{cid}] its settings couldn't be read ({str(e)[:150]}); not started.")
                continue
            if cid not in ids:
                ids.append(cid)
                added.append(cid)
            in_file = _file_names(cid, environ)
            for k, v in values.items():
                key = _prefix(cid) + k
                if k in in_file:                     # the clinic's Secret File (clinic_<id>.json) wins too
                    if key in _FROM_REGISTRY:
                        environ.pop(key, None)
                        _FROM_REGISTRY.discard(key)
                    continue
                if key not in environ or key in _FROM_REGISTRY:
                    environ[key] = str(v)
                    _FROM_REGISTRY.add(key)
        environ["CLINICS"] = ",".join(ids)
        _merge_keys(environ, ids, set(reg))
    return added


def _own(cid, environ):
    import launcher
    return launcher.split_environment(cid, launcher.clinic_ids(environ), environ)[1]


def key_sources(cid, environ=None):
    """For a clinic set up on Render: [(name, where it comes from)] for its keys: "Render variable", "Secret File",
    "encrypted store" or "missing". Values are never returned."""
    environ = os.environ if environ is None else environ
    own = _own(cid, environ)
    pms = str(own.get("CFG_PMS") or own.get("PMS") or "opendental").strip('"').lower()
    in_file = _file_names(cid, environ)
    try:
        stored = vault.get(cid, KEYS) or {}
    except Exception:
        stored = {}
    out = []
    for n in MOVABLE.get(pms, MOVABLE["opendental"]):
        key = _prefix(cid) + n
        if any(k in environ and k not in _FROM_REGISTRY for k in (key, _prefix(cid) + "CFG_" + n)):
            src = "Render variable"
        elif n in in_file:
            src = "Secret File"
        elif n in stored or "CFG_" + n in stored:
            src = "encrypted store"
        else:
            src = "missing"
        out.append((n, src))
    return out


def move_keys(cid, who):
    """Copies the clinic's keys (from its Secret File or Render variables) into the encrypted store. Nothing is
    deleted: once copied, the lines can be removed from the Secret File and the store supplies them at start.
    Returns the names copied."""
    import launcher
    own = _own(cid, os.environ)
    try:
        in_file = launcher.file_settings(cid, os.environ)[0] or {}
    except Exception:
        in_file = {}
    copied = {}
    for n, src in key_sources(cid):
        if src in ("Render variable", "Secret File"):
            where = in_file if src == "Secret File" else own        # the value from where it really comes from
            name = "CFG_" + n if where.get("CFG_" + n) not in (None, "") else n   # keep its spelling (CFG_ or not)
            v = where.get(name)
            if v not in (None, ""):
                copied[name] = str(v)
    if copied:
        vault.update(cid, KEYS, lambda old: dict(old or {}, **copied))
        log(f"[{cid}] {len(copied)} key(s) copied into the encrypted store by {who}: {', '.join(sorted(copied))}")
    return sorted(copied)


def _merge_keys(environ, ids, registered):
    """Render clinics' keys from the encrypted store, where neither a Render variable nor the Secret File has them."""
    for cid in ids:
        if cid in registered:
            continue
        try:
            stored = vault.get(cid, KEYS) or {}
        except Exception as e:
            log(f"WARNING: [{cid}] its keys in the encrypted store couldn't be read ({str(e)[:120]}).")
            continue
        in_file = _file_names(cid, environ)
        for k, v in stored.items():
            base = k[4:] if k.startswith("CFG_") else k
            if base in in_file:
                continue
            # both spellings: the program reads some keys as <NAME> (OPENDENTAL_CUSTOMER_KEY) and others only as
            # CFG_<NAME> (the Oryx login), so the store supplies both unless Render has either one
            names = [_prefix(cid) + base, _prefix(cid) + "CFG_" + base]
            if any(n in environ and n not in _FROM_REGISTRY for n in names):
                continue                                     # a Render variable wins
            for key in names:
                environ[key] = str(v)
                _FROM_REGISTRY.add(key)


def install(launcher, environ):
    """Called by the launcher before it builds the clinics."""
    added = merge_into(environ)
    if environ is not os.environ:
        merge_into(os.environ)
    if added:
        log(f"Clinics added from the dashboard: {', '.join(added)}.")
    original = launcher.missing_settings

    def missing_settings(own):
        miss = original(own)
        app_auth = str(own.get("CFG_GHL_AUTH") or own.get("GHL_AUTH") or "").strip().lower() == "app"
        return [m for m in miss if not (app_auth and m == "GHL_PRIVATE_TOKEN")]   # signs in with Connect GHL
    launcher.missing_settings = missing_settings
    _tap_output(launcher)
    return added


def _tap_output(launcher):
    """Every line a clinic prints also goes to the dashboard's Activity log (dashboard/activity.py)."""
    try:
        from dashboard import activity
        cls = launcher.Clinic
        if getattr(cls, "_activity_tapped", False):
            return

        def _pump(self, proc):
            try:
                for line in proc.stdout:
                    print(f"[{self.id}] {line.rstrip()}", flush=True)
                    activity.record(self.id, line)
            except Exception:
                pass
        cls._pump = _pump
        cls._activity_tapped = True
    except Exception as e:
        log(f"WARNING: the Activity log won't record ({str(e)[:120]}).")


def running(cid):
    import launcher
    c = launcher.CLINICS.get(cid)
    return bool(c and c.running())


def stopped(cid):
    """(Dec 17) Whether the clinic was stopped from the dashboard: a deploy (server start) leaves it stopped until
    someone presses Start."""
    try:
        return bool((get(cid) or {}).get("stopped"))
    except Exception:
        return False


def _mark_stopped(cid, on):
    def put(reg):
        reg = dict(reg or {})
        if cid in reg:
            entry = dict(reg[cid])
            if on:
                entry["stopped"] = True
            else:
                entry.pop("stopped", None)
            reg[cid] = entry
        return reg
    vault.update(*REG, put)


# ── a clinic being set up: its computer connects BEFORE it starts (Dec 22) ───────────────────────────────────────────
# The connection check and the preview read Open Dental through the clinic's computer, and the clinic only starts after
# them. So until then a small copy of its program runs that answers its computer and nothing else (CONNECT_ONLY): no
# sync, no booking form, no GHL.

_CONNECT_LOCK = threading.RLock()


def connect(cid):
    """Lets the computer of a clinic that isn't started connect (again, with its current token). True when it can."""
    import launcher
    with _CONNECT_LOCK:
        return _connect(cid, launcher)


def _connect(cid, launcher):
    disconnect(cid)
    c = launcher.CLINICS.get(cid)
    if not launcher.SERVING[0] or (c is not None and not c.problem):
        return False
    e = get(cid)
    if not e or e.get("pms") not in ("opendental", "oryx") or not agent_token(cid):
        return False
    merge_into(os.environ)
    data_root = os.environ.get("DATA_ROOT") or os.environ.get("DATA_DIR") or os.path.abspath("clinic_data")
    port = launcher.free_port()
    env = launcher.child_environment(cid, launcher.clinic_ids(os.environ), os.environ, port, data_root)
    clinic = launcher.Clinic(cid, port, dict(env, CONNECT_ONLY="1"))
    launcher.CONNECTING[cid] = clinic
    clinic.start()
    log(f"[{cid}] being set up: its computer can connect.")
    return True


def disconnect(cid):
    import launcher
    with _CONNECT_LOCK:
        c = launcher.CONNECTING.pop(cid, None)
    if c is not None:
        c.stop()
        for _ in range(50):                    # it writes in the clinic's folder: ended before the clinic itself starts
            if c.proc is None or c.proc.poll() is not None:
                break
            time.sleep(0.1)
        else:
            c.proc.kill()


def connect_all():
    """After a deploy: every clinic added here that didn't start (still being set up, or stopped)."""
    import launcher
    for cid in clinics():
        c = launcher.CLINICS.get(cid)
        if c is None or c.problem:
            try:
                connect(cid)
            except Exception as e:
                log(f"WARNING: [{cid}] its computer can't connect yet ({str(e)[:150]}).")


def stop(cid, reconnect=True):
    """Stops a clinic added from the dashboard. It stays stopped, also after a deploy, until Start (Dec 17).
    Returns "" or why it can't be stopped."""
    import launcher
    if not get(cid):
        return f"'{cid}' wasn't added from the dashboard"
    _mark_stopped(cid, True)
    c = launcher.CLINICS.get(cid)
    if c is None:
        return ""
    c.stop()
    for _ in range(100):                       # up to 10 s for the program to finish what it's doing
        if c.proc is None or c.proc.poll() is not None:
            break
        time.sleep(0.1)
    else:
        try:
            c.proc.kill()
        except Exception:
            pass
    launcher.CLINICS.pop(cid, None)
    log(f"[{cid}] stopped from the dashboard.")
    if reconnect:
        connect(cid)                           # the check and the preview before a new Start read through its computer
    return ""


def start(cid):
    """Starts a registered clinic now (no deploy). Returns "" or why it can't start."""
    import launcher
    if cid in launcher.CLINICS:
        return "it's already running: settings changes need a restart (Manual Deploy on Render)"
    merge_into(os.environ)
    ids = launcher.clinic_ids(os.environ)
    _shared, own = launcher.split_environment(cid, ids, os.environ)
    miss = launcher.missing_settings(own)
    if miss:
        return "still missing: " + ", ".join(miss)
    disconnect(cid)
    data_root = os.environ.get("DATA_ROOT") or os.environ.get("DATA_DIR") or os.path.abspath("clinic_data")
    port = launcher.free_port()
    clinic = launcher.Clinic(cid, port, launcher.child_environment(cid, ids, os.environ, port, data_root))
    launcher.CLINICS[cid] = clinic
    _mark_stopped(cid, False)
    clinic.start()
    for _ in range(100):                     # its program is started in the background: wait (up to 10 s) until it
        if clinic.running() or clinic.problem:   # runs, so the page right after shows it running
            break
        time.sleep(0.1)
    log(f"[{cid}] started from the dashboard.")
    return ""


def apply(cid):
    """After a save: restarts ONLY this clinic's program so it reads its new settings now (no deploy). The other
    clinics and the dashboard keep running. A clinic that isn't running isn't started by this.
    Returns (True, "") when it was restarted, (False, "") when it wasn't running, (False, why) on a problem."""
    import launcher
    with _APPLY_LOCK:
        if cid not in launcher.CLINICS or not get(cid):
            return False, ""
        why = stop(cid, reconnect=False)
        if why:
            return False, why
        why = start(cid)
        if why:
            log(f"[{cid}] WARNING: not started again after a settings change: {why}")
            return False, why
        log(f"[{cid}] restarted from the dashboard to use its new settings.")
        return True, ""


# ── the Profound Agent (Dec 15): its token and route, made and kept here, never typed on Render ─────────────────────
AGENT_ROUTES = {"cloud": "Open Dental's online service",
                "agent": "The clinic's computer",
                "agent_then_cloud": "The clinic's computer, and Open Dental's online service when it's off"}


def agent_settings(cid, environ=None):
    """{"has_token", "route", "token_from", "route_from"} for the clinic. *_from: where the value the clinic really
    uses comes from ("dashboard", "Render variable", "Secret File"). The token itself is never returned."""
    environ = os.environ if environ is None else environ
    route = str(effective(cid, "OPENDENTAL_ROUTE") or "cloud").strip().strip('"').lower()
    if is_oryx(cid):                    # through its computer, or not at all (pms/oryx/window.py)
        route = "agent" if agent_token(cid) else "cloud"
    return {"has_token": bool(str(effective(cid, "AGENT_TOKEN") or "").strip()),
            "route": route if route in AGENT_ROUTES else "cloud",
            "token_from": login_source(cid, "AGENT_TOKEN", environ),
            "route_from": login_source(cid, "OPENDENTAL_ROUTE", environ)}


def agent_token(cid):
    """The token the clinic's program checks (for its agent.json download). Empty when none."""
    return str(effective(cid, "AGENT_TOKEN") or "").strip()


def _save_agent(cid, values):
    """Keeps AGENT_TOKEN (secret) and OPENDENTAL_ROUTE (plain) encrypted / in the clinic's settings."""
    if get(cid):                                    # a clinic added here: its own settings
        if "OPENDENTAL_ROUTE" in values:
            update_settings(cid, {"CFG_OPENDENTAL_ROUTE": values["OPENDENTAL_ROUTE"]})
        if "AGENT_TOKEN" in values:
            vault.update(cid, SECRET, lambda old: dict(old or {}, AGENT_TOKEN=values["AGENT_TOKEN"]))
    else:                                           # a clinic set up on Render: the encrypted store, like its keys
        vault.update(cid, KEYS, lambda old: dict(old or {}, **values))
    merge_into(os.environ)
    if get(cid) and not running(cid):
        connect(cid)                                # with the new token


def needs_key(cid):
    """This Open Dental clinic uses an Open Dental customer key (added before Dec 22, or on Render)."""
    try:
        return bool(str(effective(cid, "OPENDENTAL_CUSTOMER_KEY") or "").strip())
    except Exception:
        return False


def prepare_agent(cid, who):
    """Gives the clinic an agent token if it has none (the route stays as it is, so nothing changes for the clinic
    until its agent is installed and the route is switched). A token already in use (e.g. set on Render during the
    pilot) is kept and copied here, so its agent keeps working. Returns True when something was saved."""
    st = agent_settings(cid)
    values = {}
    if not (st["token_from"] == "dashboard" and agent_token(cid)):
        values["AGENT_TOKEN"] = agent_token(cid) or secrets.token_urlsafe(32)
    if st["route_from"] != "dashboard" and not is_oryx(cid):             # the route set on Render is kept too, so deleting it there
        values["OPENDENTAL_ROUTE"] = st["route"]    # doesn't send the clinic back to the cloud
    if not values:
        return False
    had = agent_token(cid)
    _save_agent(cid, values)
    log(f"[{cid}] agent {'settings copied into the encrypted store' if had else 'token made'} by {who}.")
    return True


def new_agent_token(cid, who):
    """A fresh token: the agent installed with the old one is refused until it gets the new agent.json.
    ValueError when Render sets the token (that one wins)."""
    src = login_source(cid, "AGENT_TOKEN")
    if src != "dashboard":
        raise ValueError(f"the token is set on Render ({src}), which wins: remove it there first")
    _save_agent(cid, {"AGENT_TOKEN": secrets.token_urlsafe(32)})
    log(f"[{cid}] new agent token made by {who}.")


def set_agent_route(cid, route, who):
    """Where the clinic's Open Dental requests go. ValueError: an unknown route, no token yet, or set on Render."""
    route = str(route or "").strip().lower()
    if route not in AGENT_ROUTES:
        raise ValueError("pick one of the listed ways")
    if route != "cloud" and not agent_token(cid):
        raise ValueError("the clinic has no agent token yet")
    src = login_source(cid, "OPENDENTAL_ROUTE")
    if src != "dashboard":
        raise ValueError(f"the route is set on Render ({src}), which wins: remove it there first")
    _save_agent(cid, {"OPENDENTAL_ROUTE": route})
    log(f"[{cid}] Open Dental route set to '{route}' by {who}.")


_route_noted = set()


def use_connected_computers(cids, data_root, now=None):
    """Dec 20 (Patrice: "we are fully depending on the clinic's computer"): there's no choice on the dashboard any
    more. Once a clinic's computer has connected, its Open Dental requests go through it ("agent"), never Open
    Dental's online service; a dashboard clinic restarts once to use it. Returns the clinics switched. Never raises."""
    now = now or time.time()
    switched = []
    for cid in cids:
        try:
            with open(os.path.join(data_root, cid, "heartbeat.json")) as f:
                beat = json.load(f)
            agent = beat.get("agent") if isinstance(beat, dict) else None
            seen = agent.get("last_seen") if isinstance(agent, dict) else None
            if not isinstance(seen, (int, float)) or now - seen > 180:
                continue                                    # never connected, or off right now: nothing changes
            st = agent_settings(cid)
            if not st["has_token"] or st["route"] == "agent":
                continue
            if st["route_from"] != "dashboard":
                if cid not in _route_noted:
                    _route_noted.add(cid)
                    log(f"[{cid}] the clinic's computer is connected, but the Open Dental route is set on Render "
                        f"({st['route_from']}): remove it there so the clinic uses its computer only.")
                continue
            set_agent_route(cid, "agent", "Profound (the clinic's computer connected)")
            if get(cid):
                done, why = apply(cid)
                if not done and why:
                    log(f"[{cid}] couldn't restart to use the clinic's computer: {why}")
            switched.append(cid)
        except Exception as e:
            log(f"[{cid}] switching to the clinic's computer failed ({e.__class__.__name__}: {str(e)[:150]})")
    return switched
