"""The customer key link: one link per clinic, valid LINK_HOURS, that shows a new Open Dental clinic its customer key
and how to add it (the page itself is in app.py / key_guide.html).

    <DASHBOARD_DIR>/key_links.json   cid -> {hash, made, made_by, expires, opened, tested, test_ok, test_msg}

Only the SHA-256 of the link's code is kept: the file alone can't open a link. The key itself is never written here.
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

from . import store

LINK_HOURS = 48
TESTS_PER_MINUTE = 5
_LOCK = threading.Lock()
_tries = {}          # cid -> [epoch, ...] of recent key tests (memory only)


def _file():
    return store._path("key_links.json")


def _load():
    try:
        with open(_file()) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d):
    path = _file()
    with open(path + ".tmp", "w") as f:
        json.dump(d, f, indent=1)
    os.replace(path + ".tmp", path)


def _expires(e):
    """The entry's expiry time; anything unreadable counts as already expired."""
    try:
        return float(e.get("expires") or 0)
    except (TypeError, ValueError):
        return 0.0


def _hash(code):
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def make(cid, who, now=None):
    """A new link for the clinic (any older one stops working). Returns the code: shown once, never stored."""
    now = time.time() if now is None else now
    code = secrets.token_urlsafe(32)
    with _LOCK:
        d = _load()
        d[cid] = {"hash": _hash(code), "made": now, "made_by": who, "expires": now + LINK_HOURS * 3600,
                  "opened": None, "tested": None, "test_ok": None, "test_msg": ""}
        _save(d)
    return code


def find(code, now=None):
    """The clinic whose live link this is, or None (unknown, cancelled or expired)."""
    if not isinstance(code, str) or not 20 <= len(code) <= 100 or not code.isascii():
        return None
    now = time.time() if now is None else now
    h = _hash(code)
    for cid, e in _load().items():
        if isinstance(e, dict) and e.get("hash") and hmac.compare_digest(str(e["hash"]), h):
            return cid if now < _expires(e) else None
    return None


def cancel(cid):
    with _LOCK:
        d = _load()
        e = d.get(cid)
        if not e or not e.get("hash"):
            return False
        e["hash"], e["expires"] = None, time.time()
        _save(d)
    return True


def state(cid, now=None):
    e = _load().get(cid)
    if not isinstance(e, dict):
        return None
    now = time.time() if now is None else now
    out = {k: e.get(k) for k in ("made", "made_by", "expires", "opened", "tested", "test_ok", "test_msg")}
    out["live"] = bool(e.get("hash")) and now < _expires(e)
    return out


def _update(cid, **fields):
    with _LOCK:
        d = _load()
        if cid in d:
            d[cid].update(fields)
            _save(d)


def mark_opened(cid):
    _update(cid, opened=time.time())


def record_test(cid, ok, msg):
    _update(cid, tested=time.time(), test_ok=bool(ok), test_msg=str(msg)[:300])


def allow_test(cid, now=None):
    """At most TESTS_PER_MINUTE key tests per minute per clinic's link."""
    now = time.time() if now is None else now
    with _LOCK:
        recent = [t for t in _tries.get(cid, []) if now - t < 60]
        if len(recent) >= TESTS_PER_MINUTE:
            _tries[cid] = recent
            return False
        _tries[cid] = recent + [now]
        return True
