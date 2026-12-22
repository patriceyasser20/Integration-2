"""Phone number check on the booking form (Dec 15, Patrice): a 6-digit code texted to the cell number typed.

The code is made and checked here; scheduler.py texts it through the clinic's GHL. Codes live in memory only (a
restart just means "Resend code"), stored as a hash, never sent back to the browser.

    new_code(phone)        -> the code to text. TooSoon (wait N s) or TooMany (too many for that number this hour)
    check(phone, code)     -> "ok" | "wrong" | "expired" | "tries" | "none"   ("ok" only once per code)
    token(phone, verified) -> a signed proof for the booking: verified, or "the text couldn't be sent"
    read(token, phone)     -> True (verified) | False (couldn't be texted) | None (no / wrong / old proof)
    remember(cid, phone)   -> (Dec 15) the server made this GHL contact only to text a code (GHL texts contacts)
    claim(cid, phone)      -> True once, within a day: the booking for that number takes that contact over (renamed
                              to the booking's name) instead of seeing "someone else's number" and making a second one.
                              Also used up by a booking under the name it already has, so nobody else takes it later
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

CODE_SECONDS = 600         # a code lasts 10 minutes
RESEND_SECONDS = 30        # at most one code every 30 s for a number
SENDS_PER_HOUR = 5         # and 5 an hour
MAX_TRIES = 5              # wrong codes before a new one is needed
TOKEN_SECONDS = 4 * 3600   # a proof is good for 4 hours (time to finish the booking)

MADE_SECONDS = 86400      # a contact made for a code can be taken over by its booking for a day
MADE_FILE = "verify_contacts.json"   # in the clinic's own folder: contact id -> {phone, at} (no names)

_lock = threading.Lock()
_made = {}
_codes = {}   # phone -> {"hash", "exp", "tries", "sends": [times]}


def _secret():
    """The key that signs the proofs: from the server's own secret, so it survives a restart; else random."""
    base = (os.environ.get("VAULT_KEY") or os.environ.get("DASHBOARD_SECRET_KEY") or "").strip()
    if base:
        return hashlib.sha256(("phone-verify|" + base).encode()).digest()
    return secrets.token_bytes(32)


_SECRET = _secret()


class TooSoon(Exception):
    def __init__(self, wait):
        super().__init__(f"wait {wait} s")
        self.wait = wait


class TooMany(Exception):
    pass


def _h(phone, code):
    return hmac.new(_SECRET, f"{phone}|{code}".encode(), hashlib.sha256).hexdigest()


def new_code(phone, now=None):
    now = time.time() if now is None else now
    with _lock:
        e = _codes.get(phone) or {}
        sends = [t for t in e.get("sends", []) if now - t < 3600]
        if sends and now - sends[-1] < RESEND_SECONDS:
            raise TooSoon(int(RESEND_SECONDS - (now - sends[-1])) + 1)
        if len(sends) >= SENDS_PER_HOUR:
            raise TooMany()
        code = f"{secrets.randbelow(10 ** 6):06d}"
        _codes[phone] = {"hash": _h(phone, code), "exp": now + CODE_SECONDS, "tries": 0, "sends": sends + [now]}
        if len(_codes) > 5000:   # keep memory small
            for k in [k for k, v in _codes.items() if v["sends"] and now - v["sends"][-1] > 3600]:
                _codes.pop(k, None)
        return code


def forget(phone):
    """The text couldn't be sent: that code is dropped (its send still counts against the hour)."""
    with _lock:
        e = _codes.get(phone)
        if e:
            e["hash"] = None


def check(phone, code, now=None):
    now = time.time() if now is None else now
    code = "".join(ch for ch in str(code or "") if ch.isdigit())
    with _lock:
        e = _codes.get(phone)
        if not e or not e.get("hash"):
            return "none"
        if e["tries"] >= MAX_TRIES:
            return "tries"
        if now > e["exp"]:
            return "expired"
        if len(code) == 6 and hmac.compare_digest(e["hash"], _h(phone, code)):
            e["hash"] = None   # used: it can't verify again
            return "ok"
        e["tries"] += 1
        return "tries" if e["tries"] >= MAX_TRIES else "wrong"


def _sig(phone, v, exp):
    return hmac.new(_SECRET, f"proof|{phone}|{v}|{exp}".encode(), hashlib.sha256).hexdigest()[:40]


def token(phone, verified, now=None):
    now = time.time() if now is None else now
    v, exp = ("1" if verified else "0"), int(now + TOKEN_SECONDS)
    return f"{v}.{exp}.{_sig(phone, v, exp)}"


def read(tok, phone, now=None):
    now = time.time() if now is None else now
    try:
        v, exp, sig = str(tok).split(".")
        exp = int(exp)
    except (ValueError, TypeError):
        return None
    if v not in ("0", "1") or now > exp or not phone or not hmac.compare_digest(sig, _sig(phone, v, exp)):
        return None
    return v == "1"


def _load_made():
    if _made:
        return
    try:
        with open(MADE_FILE, encoding="utf-8") as fh:
            _made.update(json.load(fh) or {})
    except (OSError, ValueError):
        pass


def _save_made(now):
    for k in [k for k, v in _made.items() if now - float(v.get("at", 0)) > MADE_SECONDS]:
        _made.pop(k, None)
    try:
        tmp = MADE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(_made, fh)
        os.replace(tmp, MADE_FILE)
    except OSError:
        pass


def remember(cid, phone, now=None):
    now = time.time() if now is None else now
    if not cid or not phone:
        return
    with _lock:
        _load_made()
        _made[str(cid)] = {"phone": phone, "at": now}
        _save_made(time.time())


def claim(cid, phone, now=None):
    now = time.time() if now is None else now
    with _lock:
        _load_made()
        e = _made.get(str(cid))
        if not e or e.get("phone") != phone or now - float(e.get("at", 0)) > MADE_SECONDS:
            return False
        _made.pop(str(cid), None)
        _save_made(now)
        return True
