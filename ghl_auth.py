"""Which token the sync signs in to GHL with (phase 3, step 5).

    GHL_AUTH = private   (default) the private token copied into the settings, as before
    GHL_AUTH = app       the token from "Connect GHL" (Profound's GHL app, kept encrypted in the vault, renewed by
                         itself). If it can't be had (database down, GHL refused the renewal, not connected), the
                         private token is used instead and a WARNING is logged: the clinic never stops syncing.

Set it per clinic: <CLINIC>__CFG_GHL_AUTH=app on Render (or "GHL_AUTH": "app" in clinic_<id>.json).
ghl_client.GHLClient calls attach(self.headers): the "Authorization" in that dict is set here and kept current by a
small background check every minute, so nothing else in the program has to change. Which token is in use is written
to ghl_auth.json in the clinic's folder for the dashboard (never the token itself).
"""
import json
import os
import threading
import time
from datetime import datetime

import config

CHECK_SECONDS = 60
STATE_FILE = "ghl_auth.json"
_HEADERS = []                  # every GHLClient's headers dict in this program
_LOCK = threading.Lock()
_STATE = {"mode": None, "error": None}
_STARTED = []


def log(msg):
    print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def wanted():
    return str(getattr(config, "GHL_AUTH", "") or "private").strip().lower() == "app"


def clinic():
    return os.environ.get("CLINIC_ID", "") or "main"


def _private():
    """The private token set FOR THIS CLINIC. With several clinics on one server only the clinic's own setting
    counts: config.py's default belongs to another clinic and must never be used as a fallback."""
    if os.environ.get("CLINIC_CHILD"):
        return str(os.environ.get("GHL_PRIVATE_TOKEN") or os.environ.get("CFG_GHL_PRIVATE_TOKEN") or "")
    return str(getattr(config, "GHL_PRIVATE_TOKEN", "") or "")


def _app_token():
    import ghl_oauth
    import vault
    if not (ghl_oauth.app_configured() and vault.configured()):
        raise RuntimeError("the GHL app or the vault isn't set up on the server")
    return ghl_oauth.access_token(clinic())


def current():
    """(token, mode) to use right now; mode is "app" or "private" (also when "app" was wanted but failed), or "none"
    ("app" failed and there is no private token)."""
    if not wanted():
        _note("private", None)
        return _private(), "private"
    try:
        tok = _app_token()
        _note("app", None)
        return tok, "app"
    except Exception as e:
        if not _private():          # app only (no private token kept): nothing to fall back on
            _note("none", str(e)[:200])
            return "", "none"
        _note("private", str(e)[:200])
        return _private(), "private"


def _note(mode, error):
    """Logs a change (only a change: not every minute) and records it for the dashboard."""
    with _LOCK:
        if (_STATE["mode"], _STATE["error"]) == (mode, error):
            return
        _STATE.update(mode=mode, error=error)
    if wanted() and error and mode == "none":
        log(f"WARNING: GHL sign-in: the Connect GHL token can't be used ({error}) and there's no private token: "
            f"this clinic can't reach GHL. Connect GHL again on the dashboard (the clinic's Settings tab).")
    elif wanted() and error:
        log(f"WARNING: GHL sign-in: the Connect GHL token can't be used ({error}). Using the private token "
            f"from the settings meanwhile.")
    elif wanted():
        log("GHL sign-in: using the Connect GHL token (renewed by itself).")
    try:
        with open(STATE_FILE + ".tmp", "w") as f:
            json.dump({"wanted": "app" if wanted() else "private", "using": mode, "error": error,
                       "since": time.time()}, f)
        os.replace(STATE_FILE + ".tmp", STATE_FILE)
    except OSError:
        pass


def _apply(token):
    for h in list(_HEADERS):
        h["Authorization"] = f"Bearer {token}"


def attach(headers):
    """Called by GHLClient with its headers: puts the right token in, and keeps it current from now on."""
    token, _ = current()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if not wanted():
        return headers
    with _LOCK:
        _HEADERS.append(headers)
        if len(_HEADERS) > 200:             # short-lived clients (scripts): keep the newest only
            del _HEADERS[:100]
        start = not _STARTED
        _STARTED.append(1)
    if start:
        def loop():
            while True:
                time.sleep(CHECK_SECONDS)
                try:
                    tok, _ = current()
                    if tok:
                        _apply(tok)
                except Exception as e:      # never stops the sync
                    log(f"GHL sign-in check: {str(e)[:150]}")
        threading.Thread(target=loop, name="ghl-auth", daemon=True).start()
    return headers


def has_credentials():
    """GHLClient needs either a private token or (with GHL_AUTH=app) a working Connect GHL token."""
    return bool(_private()) or (wanted() and bool(current()[0]))
