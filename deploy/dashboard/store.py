"""The dashboard's own small store: user accounts and the audit log, as files on the persistent disk.

    <DASHBOARD_DIR>/users.json    email -> {role, hash, must_change, created, disabled, clinic, failed, locked_until}
    <DASHBOARD_DIR>/audit.jsonl   one line per event: who signed in, who looked at what, who changed an account

DASHBOARD_DIR defaults to <DATA_ROOT>/dashboard (DATA_ROOT: /var/data, the disk the sync already uses). Passwords are
stored only as salted hashes (werkzeug's scrypt); a password is never written anywhere.
"""
import json
import re
import os
import secrets
import string
import threading
import time
from datetime import datetime, timezone

from werkzeug.security import check_password_hash, generate_password_hash

DATA_ROOT = os.environ.get("DATA_ROOT", "/var/data")
LOCK = threading.Lock()

ROLES = {
    "profound_admin": "Profound admin",
    "profound_staff": "Profound staff",
    "clinic_admin": "Clinic admin",
    "clinic_viewer": "Clinic viewer (front desk)",
}
PROFOUND = {"profound_admin", "profound_staff"}
MIN_PASSWORD = 12
MAX_FAILED = 5            # wrong passwords in a row ...
LOCK_MINUTES = 15         # ... lock the account this long


def dash_dir():
    d = os.environ.get("DASHBOARD_DIR") or os.path.join(DATA_ROOT, "dashboard")
    os.makedirs(d, exist_ok=True)
    return d


def _path(name):
    return os.path.join(dash_dir(), name)


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_users():
    try:
        with open(_path("users.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write_users(users):
    tmp = _path("users.json.tmp")
    with open(tmp, "w") as f:
        json.dump(users, f, indent=2)
    os.replace(tmp, _path("users.json"))
    try:
        os.chmod(_path("users.json"), 0o600)
    except OSError:
        pass


def norm_email(email):
    return str(email or "").strip().lower()


def temp_password(n=16):
    """A random first password (shown once, to the admin who made the account)."""
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(n))


def get_user(email):
    return _read_users().get(norm_email(email))


def list_users():
    return sorted(_read_users().items())


def add_user(email, role, clinic=None):
    """Make an account with a generated first password; returns that password. The user must change it at first
    sign-in."""
    email = norm_email(email)
    if "@" not in email:
        raise ValueError("that isn't an email address")
    if role not in ROLES:
        raise ValueError(f"role must be one of: {', '.join(ROLES)}")
    if role in ("clinic_admin", "clinic_viewer") and not clinic:
        raise ValueError("a clinic user needs --clinic")
    pw = temp_password()
    with LOCK:
        users = _read_users()
        if email in users:
            raise ValueError("that account already exists")
        users[email] = {"role": role, "hash": generate_password_hash(pw), "must_change": True,
                        "created": now_iso(), "disabled": False, "clinic": clinic or None}
        _write_users(users)
    return pw


def reset_password(email):
    email = norm_email(email)
    pw = temp_password()
    with LOCK:
        users = _read_users()
        if email not in users:
            raise ValueError("no such account")
        users[email].update(hash=generate_password_hash(pw), must_change=True, failed=0, locked_until=None)
        _write_users(users)
    return pw


def set_disabled(email, disabled=True):
    email = norm_email(email)
    with LOCK:
        users = _read_users()
        if email not in users:
            raise ValueError("no such account")
        users[email]["disabled"] = bool(disabled)
        _write_users(users)


def remove_user(email):
    """Deletes an account for good: the email can't sign in any more (an open session ends on its next page)."""
    email = norm_email(email)
    with LOCK:
        users = _read_users()
        if email not in users:
            raise ValueError("no such account")
        if users[email].get("role") == "profound_admin" and \
                sum(1 for u in users.values() if u.get("role") == "profound_admin") <= 1:
            raise ValueError("this is the last Profound admin account; it can't be removed")
        del users[email]
        _write_users(users)


def check_login(email, password):
    """(user dict, None) when right; (None, reason) otherwise. Counts wrong passwords and locks the account for a
    while after MAX_FAILED in a row. The reason shown to the person is always the same vague one."""
    email = norm_email(email)
    with LOCK:
        users = _read_users()
        u = users.get(email)
        if not u or u.get("disabled"):
            check_password_hash(generate_password_hash("x"), "y")   # same work either way: no timing hint
            return None, "wrong email or password"
        if u.get("locked_until") and u["locked_until"] > time.time():
            return None, "locked"
        if not check_password_hash(u["hash"], password or ""):
            u["failed"] = int(u.get("failed") or 0) + 1
            if u["failed"] >= MAX_FAILED:
                u["locked_until"] = time.time() + LOCK_MINUTES * 60
                u["failed"] = 0
            _write_users(users)
            return None, "wrong email or password"
        u["failed"], u["locked_until"], u["last_login"] = 0, None, now_iso()
        _write_users(users)
        return dict(u, email=email), None


def change_password(email, old, new):
    email = norm_email(email)
    if len(new or "") < MIN_PASSWORD:
        raise ValueError(f"the new password needs at least {MIN_PASSWORD} characters")
    if new == old:
        raise ValueError("the new password must be different")
    with LOCK:
        users = _read_users()
        u = users.get(email)
        if not u or not check_password_hash(u["hash"], old or ""):
            raise ValueError("the current password is wrong")
        u.update(hash=generate_password_hash(new), must_change=False, changed=now_iso())
        _write_users(users)


def change_email(email, new_email, password):
    """Moves an account to a new email (Dec 2): needs its password; the new email must be free. Returns the new
    email (normalised)."""
    email, new_email = norm_email(email), norm_email(new_email)
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]{2,}", new_email):
        raise ValueError("that isn't an email address")
    with LOCK:
        users = _read_users()
        u = users.get(email)
        if not u or not check_password_hash(u["hash"], password or ""):
            raise ValueError("the password is wrong")
        if new_email == email:
            raise ValueError("that's already your email")
        if new_email in users:
            raise ValueError("an account with that email already exists")
        users[new_email] = dict(u, email_changed=now_iso())
        del users[email]
        _write_users(users)
    return new_email


AUDIT_DAYS = 90             # the Activity log keeps 90 days (Dec 2)
_PRUNED = [0.0]             # when old entries were last removed (this program run)


def audit(who, action, detail=""):
    """One line in the audit log. Never pass patient details or passwords here."""
    line = json.dumps({"at": now_iso(), "who": who or "-", "action": action, "detail": detail})
    with LOCK:
        with open(_path("audit.jsonl"), "a") as f:
            f.write(line + "\n")
    if time.time() - _PRUNED[0] > 86400:      # at most once a day
        try:
            prune_audit()
        except OSError:
            pass


def _audit_time(e):
    try:
        return datetime.strptime(e["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (KeyError, TypeError, ValueError):
        return None


def prune_audit(now=None):
    """Removes the audit entries older than AUDIT_DAYS (unreadable lines are kept as they are)."""
    now = now if now is not None else time.time()
    cut = now - AUDIT_DAYS * 86400
    with LOCK:
        try:
            with open(_path("audit.jsonl")) as f:
                lines = f.readlines()
        except OSError:
            _PRUNED[0] = time.time()
            return
        keep = []
        for ln in lines:
            try:
                t = _audit_time(json.loads(ln))
            except ValueError:
                t = None
            if t is None or t >= cut:
                keep.append(ln)
        if len(keep) != len(lines):
            tmp = _path("audit.jsonl") + ".tmp"
            with open(tmp, "w") as f:
                f.writelines(keep)
            os.replace(tmp, _path("audit.jsonl"))
        _PRUNED[0] = time.time()


def audit_between(start, end, q="", who=""):
    """The audit entries between two times (epochs), newest first; q: words in what / detail / who; who: one person."""
    q, who = (q or "").lower(), norm_email(who) if who else ""
    out = []
    try:
        with open(_path("audit.jsonl")) as f:
            lines = f.readlines()
    except OSError:
        return []
    for ln in lines:
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        t = _audit_time(e)
        if t is None or not (start <= t < end):
            continue
        if who and e.get("who") != who:
            continue
        if q and q not in f"{e.get('who', '')} {e.get('action', '')} {e.get('detail', '')}".lower():
            continue
        out.append(dict(e, t=t))
    out.reverse()
    return out


def read_audit(limit=200):
    try:
        with open(_path("audit.jsonl")) as f:
            lines = f.readlines()[-limit:]
    except OSError:
        return []
    out = []
    for ln in reversed(lines):
        try:
            out.append(json.loads(ln))
        except ValueError:
            pass
    return out
