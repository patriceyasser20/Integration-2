"""Moving a clinic set up on Render (its Secret File clinic_<id>.json and its <ID>__NAME variables) into the
dashboard's registry (clinic_registry.py), without changing anything it does.

The copy is exact: the same names (as written), the same values, the secrets in its encrypted settings, and nothing
added (unlike "Add a clinic": no default, no new webhook secret). Render keeps winning until Patrice deletes the
clinic's lines there; then it starts from the dashboard with the same settings. No value is ever returned or logged:
names and where they come from only.

Spec: docs/superpowers/specs/2026-12-02-move-render-clinics-design.md
"""
import json
import time

import clinic_registry as reg
import vault

SECRET_WORDS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "USERNAME")


def log(msg):
    reg.log(msg)


def is_secret(name):
    """A key, token, password or login: kept in the clinic's encrypted settings, never in the plain ones."""
    up = str(name).upper()
    return any(w in up for w in SECRET_WORDS)


def _owner(cid, ids, key):
    import launcher
    prefixes = sorted(((launcher.env_prefix(i), i) for i in ids), key=lambda pi: -len(pi[0]))
    return next((i for p, i in prefixes if key.startswith(p) and len(key) > len(p)), None)


def _own_variables(cid, environ):
    """{name without prefix: value}: the clinic's own <ID>__NAME variables really on Render (not the ones the
    dashboard put in)."""
    import launcher
    ids = launcher.clinic_ids(environ)
    pre = launcher.env_prefix(cid)
    return {k[len(pre):]: v for k, v in environ.items()
            if k not in reg._FROM_REGISTRY and _owner(cid, ids, k) == cid}


def collect(cid, environ):
    """{name: (value, source)}: everything the clinic has of its own, as the launcher gives it to the clinic today.
    The Secret File first; a Render variable wins over it; then the keys kept in the encrypted store ("move keys"),
    under both spellings, where neither the file nor a variable has them (as the launcher supplies them)."""
    import launcher
    file_values, problem = launcher.file_settings(cid, environ)
    if problem:
        raise ValueError(problem)
    out = {k: (v, "Secret File") for k, v in file_values.items()}
    for k, v in _own_variables(cid, environ).items():
        out[k] = (v, "Render variable")
    in_file = reg._file_names(cid, environ)
    pre = launcher.env_prefix(cid)
    for k, v in (vault.get(cid, reg.KEYS) or {}).items():
        base = k[4:] if k.startswith("CFG_") else k
        if base in in_file:
            continue
        names = [base, "CFG_" + base]
        if any(pre + n in environ and pre + n not in reg._FROM_REGISTRY for n in names):
            continue
        for n in names:
            out.setdefault(n, (str(v), "encrypted store"))
    return out


def _problems(cid, environ):
    import launcher
    if reg.get(cid):
        return ["it is already on the dashboard"]
    try:
        ids = launcher.clinic_ids(environ)
    except ValueError as e:
        return [str(e)]
    if cid not in ids:
        return [f"'{cid}' isn't a clinic set up on Render (it isn't in CLINICS)"]
    try:
        values = collect(cid, environ)
    except ValueError as e:
        return [f"its Secret File can't be used: {e}"]
    if not values:
        return ["it has no settings of its own on Render"]
    return []


def preview(cid, environ):
    """{"rows": [{"name", "source", "secret"}], "problems": [why it can't be moved]}: names only, never values."""
    probs = _problems(cid, environ)
    if probs:
        return {"rows": [], "problems": probs}
    return {"rows": [{"name": n, "source": src, "secret": is_secret(n)}
                     for n, (_v, src) in sorted(collect(cid, environ).items())], "problems": []}


def _pms(values):
    for n in ("CFG_PMS", "PMS"):
        if n in values:
            v = str(values[n]).strip().strip('"').lower().replace(" ", "")
            return {"": "opendental", "od": "opendental", "open_dental": "opendental"}.get(v, v)
    return "opendental"   # config.py's default


def _name(cid, values):
    for n in ("CFG_SCHEDULER_CLINIC", "SCHEDULER_CLINIC"):
        try:
            name = (json.loads(values[n]) or {}).get("name")
            if name:
                return str(name)[:80]
        except (KeyError, ValueError, AttributeError, TypeError):
            continue
    return cid


def move(cid, who, environ, name=None):
    """Copies the clinic into the dashboard. "" when done, else why not. The clinic keeps running unchanged.
    name: the name the dashboard shows for it now (kept); default its booking-form clinic name, else its id."""
    import launcher
    probs = _problems(cid, environ)
    if probs:
        return probs[0]
    values = {n: v for n, (v, _src) in collect(cid, environ).items()}
    pms = _pms(values)
    if pms not in reg.PMS_SECRETS:
        return f"its practice system '{pms}' isn't one the dashboard knows"
    plain = {n: v for n, v in values.items() if not is_secret(n)}
    secret = {n: v for n, v in values.items() if is_secret(n)}
    had_file = bool(launcher.settings_file(cid, environ))
    vault.put(cid, reg.SECRET, secret)

    def put(r):
        r = dict(r or {})
        if cid in r:
            raise ValueError("it is already on the dashboard")
        r[cid] = {"name": str(name or _name(cid, values))[:80], "pms": pms, "created_by": who,
                  "created_at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
                  "moved_from_render": {"by": who, "at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
                                        "had_file": had_file},
                  "settings": plain}
        return r
    try:
        vault.update(*reg.REG, put)
    except ValueError as e:
        return str(e)
    reg.merge_into(environ)
    log(f"[{cid}] moved from Render to the dashboard by {who}: {len(plain)} setting(s), {len(secret)} key(s) "
        f"(names only: {', '.join(sorted(values))}).")
    return ""


def leftovers(cid, environ):
    """What is still on Render for this clinic: {"file": its Secret File's path or None, "variables": [names]}."""
    import launcher
    pre = launcher.env_prefix(cid)
    return {"file": launcher.settings_file(cid, environ),
            "variables": sorted(pre + n for n in _own_variables(cid, environ))}


def differences(cid, environ):
    """[names] whose value from the dashboard alone would differ from what the clinic uses now (never values)."""
    import launcher
    _shared, now = launcher.split_environment(cid, launcher.clinic_ids(environ), environ)
    dash = reg.settings_of(cid)
    return sorted(n for n in set(now) | set(dash) if str(now.get(n, "")) != str(dash.get(n, "")))


def undo(cid, who, environ):
    """Takes a moved clinic off the dashboard again, while its Render lines are still all there (it never stopped
    using them). Its GHL connection is kept. "" when done, else why not."""
    import launcher
    e = reg.get(cid) or {}
    moved = e.get("moved_from_render")
    if not moved:
        return "it wasn't moved from Render"
    left = leftovers(cid, environ)
    if (moved.get("had_file") and not left["file"]) or not (left["file"] or left["variables"]):
        return ("its lines on Render were deleted, so the dashboard is what it runs on now: to go back, put its "
                "Secret File back from your backup first")

    def take(r):
        r = dict(r or {})
        r.pop(cid, None)
        return r
    vault.update(*reg.REG, take)
    vault.delete(cid, reg.SECRET)
    pre = launcher.env_prefix(cid)
    with reg._LOCK:
        for key in [k for k in reg._FROM_REGISTRY if k.startswith(pre)]:
            environ.pop(key, None)
            reg._FROM_REGISTRY.discard(key)
    reg.merge_into(environ)   # its keys in the encrypted store are supplied again, as before the move
    log(f"[{cid}] move to the dashboard undone by {who}: it runs on its Render settings, as before.")
    return ""
