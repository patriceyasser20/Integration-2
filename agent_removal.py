"""A clinic removed from the dashboard: the Profound program on its computer takes itself off (Dec 27).

    in the vault:  ("_registry", "removed_programs")   {fingerprint of the program's token: {"clinic", "name", "computer",
                    "version", "by", "asked_at", "heard_at", "done_at"}}

ask() is called by the dashboard's "Remove this clinic", only then. The program that was installed for that clinic still has
the clinic's token: when it calls, the front door (launcher.forward) finds no such clinic any more and answer() says
410 {"removed": true, "clinic": id}. The program asks once more, takes itself off (agent/installer.py), and says so with
POST /agent/removed. When the computer is off, that happens when it's on again.

Never a program that should stay:
  * a clinic that exists (added in the dashboard or set on the server) is never answered for, whatever this list says;
  * only the program with that very token is told (its SHA-256 is kept here, not the token);
  * when anything can't be read (the database is away), nobody is told anything.
"""
import hashlib
import hmac
import os
import threading
import time

KEY = ("_registry", "removed_programs")
FIRST_VERSION = "0.7.6"           # programs before this one don't understand the answer
READ_AGAIN = 60                   # seconds; a removed program asks about once a minute
SILENT = 15 * 60                  # it said it would go, and nothing was heard since: gone, only its last word got lost
_seen = {"at": 0.0, "list": {}}
_LOCK = threading.Lock()


def fingerprint(token):
    return hashlib.sha256(str(token or "").strip().encode()).hexdigest()


def _forget():
    _seen["at"] = 0.0


def _list():
    """The list, read again at most once a minute (anyone can call these addresses)."""
    import vault
    with _LOCK:
        if time.time() - _seen["at"] > READ_AGAIN:
            _seen["list"] = (vault.get(*KEY) or {}) if vault.configured() else {}
            _seen["at"] = time.time()
        return _seen["list"]


def _set(key, **values):
    import vault

    def put(old):
        old = dict(old or {})
        if key in old:
            old[key] = dict(old[key], **values)
        return old
    vault.update(*KEY, put)
    _forget()


def ask(cid, name, token, by, computer="", version=""):
    """The clinic is being removed: its program is to go too. Returns the key for cancel(), "" when it has no program."""
    import vault
    if not str(token or "").strip():
        return ""
    key = fingerprint(token)
    entry = {"clinic": cid, "name": name, "computer": computer, "version": version, "by": by, "asked_at": time.time()}
    vault.update(*KEY, lambda old: dict(old or {}, **{key: entry}))
    _forget()
    return key


def cancel(key):
    """The clinic wasn't removed after all."""
    import vault

    def drop(old):
        old = dict(old or {})
        old.pop(key, None)
        return old
    vault.update(*KEY, drop)
    _forget()


def _exists(cid):
    import clinic_registry
    import launcher
    return (cid in launcher.CLINICS or cid in launcher.CONNECTING or cid in launcher.clinic_ids(os.environ)
            or cid in clinic_registry.clinics())


def answer(cid, path, token, version="", computer=""):
    """For a call to a clinic that isn't there: (what to say, status), or None for the usual "no such clinic"."""
    if not str(token or "").strip() or not path.startswith("/agent/"):
        return None
    try:
        key = fingerprint(token)
        entry = next((e for k, e in _list().items() if hmac.compare_digest(k, key)), None)
        if not entry or entry.get("clinic") != cid or _exists(cid):
            return None
        if path == "/agent/removed":
            if not entry.get("done_at"):
                _set(key, done_at=time.time())
            return {"ok": True}, 200
        if not entry.get("heard_at") or (version and version != entry.get("version")):
            _set(key, heard_at=entry.get("heard_at") or time.time(), version=version or entry.get("version") or "",
                 computer=computer or entry.get("computer") or "")
        return {"removed": True, "clinic": cid}, 410
    except Exception as e:                       # never by mistake: silence keeps the program where it is
        print(f"WARNING: couldn't look up a removed clinic's program: {type(e).__name__}", flush=True)
        return None


def too_old(version):
    from agent_release import version_tuple
    return bool(version) and version_tuple(version) < version_tuple(FIRST_VERSION)


def rows(now=None):
    """For the Clinic program page, the newest first: [{"clinic", "name", "computer", "state", "asked_at", "done_at"}].
    state: waiting (its computer wasn't heard from since) / going / gone / old (must be taken off by hand)."""
    import vault
    now = now or time.time()
    out = []
    for e in (vault.get(*KEY) or {}).values() if vault.configured() else ():
        if not e.get("computer") and not e.get("heard_at"):
            continue                             # never installed anywhere, as far as is known: nothing to wait for
        done = e.get("done_at") or (e["heard_at"] + SILENT if e.get("heard_at") and now - e["heard_at"] > SILENT else None)
        state = "old" if too_old(e.get("version")) and not e.get("done_at") else "gone" if done else "going" if e.get("heard_at") else "waiting"
        if state == "gone" and now - done > 30 * 86400:
            continue
        out.append(dict(e, state=state, done_at=done if state == "gone" else None))
    return sorted(out, key=lambda e: -float(e.get("asked_at") or 0))
