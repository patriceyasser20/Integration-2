"""Check, preview and import for a clinic added from the dashboard (Setup page, Profound admins only).

  * check(cid): the read-only connection check (dashboard/check.py, run in the clinic's own environment).
  * the first-start PREVIEW (first_run_preview.py) and the past-appointments IMPORT (import_appointments.py) run in
    the background, one at a time per clinic; their output (ids and counts only: those scripts never print names)
    is kept in DATA_ROOT/dashboard/runs/<clinic>.txt and shown on the Setup page.
  * the clinic can only be started after a passed check (from the last 24 hours) and a finished preview.
State per clinic: DATA_ROOT/dashboard/golive.json.
"""
import json
import os
import subprocess
import sys
import threading
import time

CHECK_VALID_HOURS = 24
_LOCK = threading.Lock()
_PROCS = {}
SCRIPTS = {"preview": "first_run_preview.py", "import": "import_appointments.py"}
SCRIPT_DIR = None          # where those scripts are (None = the program folder); tests point it elsewhere


def _dir():
    root = os.environ.get("DATA_ROOT") or os.environ.get("DATA_DIR") or "."
    d = os.path.join(os.environ.get("DASHBOARD_DIR") or os.path.join(root, "dashboard"), "runs")
    os.makedirs(d, exist_ok=True)
    return d


def _state_file():
    return os.path.join(os.path.dirname(_dir()), "golive.json")


def load(cid=None):
    try:
        with open(_state_file()) as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    return data.get(cid, {}) if cid else data


def _replace(tmp, dst, tries=50):
    """os.replace, tried again for up to a second: Windows refuses it ("Access is denied") while another thread has
    the file open for reading (the page polls it; found Dec 4 in test_clinic_form.py). Linux never refuses."""
    for i in range(tries):
        try:
            return os.replace(tmp, dst)
        except PermissionError:
            if i == tries - 1:
                raise
            time.sleep(0.02)


def _save(cid, **parts):
    with _LOCK:
        data = load()
        data.setdefault(cid, {}).update(parts)
        tmp = _state_file() + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        _replace(tmp, _state_file())


def _now():
    return time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())


def _env(cid):
    import launcher
    from .clinics import PROJECT
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [cid]))
    env = launcher.child_environment(cid, ids, os.environ, 0, "/tmp/dashboard_check")
    env["PYTHONPATH"] = PROJECT
    return env


def run_check(cid):
    """[{what, ok, detail}] (read-only, about 10-30 s)."""
    from .clinics import PROJECT
    try:
        r = subprocess.run([sys.executable, "-m", "dashboard.check"], env=_env(cid), cwd=PROJECT,
                           capture_output=True, text=True, timeout=120)
        lines = [ln for ln in (r.stdout or "").splitlines() if ln.startswith("{")]
        items = json.loads(lines[-1])["items"] if lines else [
            {"what": "Check", "ok": False, "detail": f"no answer (exit {r.returncode})"}]
    except Exception as e:
        items = [{"what": "Check", "ok": False, "detail": str(e)[:200]}]
    return items


CHECK = run_check          # tests replace this


def check(cid, who):
    items = CHECK(cid)
    ok = bool(items) and all(i["ok"] for i in items)
    _save(cid, check={"at": _now(), "t": time.time(), "by": who, "ok": ok, "items": items})
    return ok, items


def check_passed(cid):
    c = load(cid).get("check") or {}
    return bool(c.get("ok")) and time.time() - float(c.get("t") or 0) < CHECK_VALID_HOURS * 3600


def preview_done(cid):
    p = load(cid).get("preview") or {}
    return p.get("state") == "done" and p.get("code") == 0


def _booking_only(cid):
    try:
        import clinic_registry
        return ((clinic_registry.get(cid) or {}).get("pms")) == "ghl_only"
    except Exception:
        return False


def can_start(cid):
    """"" or why the clinic can't be started yet."""
    if not check_passed(cid):
        return "run the connection check first (it must be all green, from the last 24 hours)"
    if _booking_only(cid):
        return ""   # no practice system: the first start syncs nothing, so there is nothing to preview
    if not preview_done(cid):
        return "preview the first start first"
    return ""


def job(cid):
    """The clinic's current / last background job: {kind, args, state: running|done|interrupted, code, ...}."""
    j = load(cid).get("job")
    if j and j.get("state") == "running":
        p = _PROCS.get(cid)
        if p is None:                                   # the server restarted while it ran
            j = dict(j, state="interrupted")
            _save(cid, job=j)
    return j


def output(cid, last=400):
    try:
        with open(os.path.join(_dir(), f"{cid}.txt"), encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
        return "\n".join(lines[-last:])
    except OSError:
        return ""


def start_job(cid, kind, args, who):
    """Starts the preview or an import in the background. Returns "" or why not."""
    from .clinics import PROJECT
    j = job(cid)
    if j and j.get("state") == "running":
        return f"a {j.get('kind')} is still running for this clinic"
    script = os.path.join(SCRIPT_DIR or PROJECT, SCRIPTS[kind])
    if not os.path.exists(script):
        return f"{SCRIPTS[kind]} isn't on the server"
    out = open(os.path.join(_dir(), f"{cid}.txt"), "w", encoding="utf-8")
    env = dict(os.environ, PYTHONUNBUFFERED="1")
    p = subprocess.Popen([sys.executable, script, cid] + list(args), cwd=PROJECT, env=env, stdout=out,
                         stderr=subprocess.STDOUT)
    _PROCS[cid] = p
    info = {"kind": kind, "args": list(args), "by": who, "at": _now(), "state": "running"}
    _save(cid, job=info)

    def wait():
        code = p.wait()
        out.close()
        _PROCS.pop(cid, None)
        done = dict(info, state="done", code=code, ended=_now())
        parts = {"job": done}
        if kind == "preview":
            parts["preview"] = done
        if kind == "import" and "--apply" not in args:
            parts["import_dry"] = dict(done, range=_range(args))
        if kind == "import" and "--apply" in args and "--limit" in args:
            parts["import_three"] = dict(done, range=_range(args))       # step 2 of the import stepper
        _save(cid, **parts)
    threading.Thread(target=wait, daemon=True).start()
    return ""


def _range(args):
    a = list(args)
    get = lambda n: a[a.index(n) + 1] if n in a and a.index(n) + 1 < len(a) else ""
    return [get("--from"), get("--to")]


def reset(cid):
    """A removed clinic starts over: its check, preview and import history are forgotten."""
    with _LOCK:
        data = load()
        data.pop(cid, None)
        tmp = _state_file() + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        _replace(tmp, _state_file())


def three_done(cid, frm, to):
    """Step 2 (applied to 3 patients) finished cleanly for these exact dates: step 3 may run."""
    d = load(cid).get("import_three") or {}
    return d.get("code") == 0 and d.get("range") == [frm, to]


def dry_run_matches(cid, frm, to):
    d = load(cid).get("import_dry") or {}
    return d.get("code") == 0 and d.get("range") == [frm, to]


def public_base(request=None):
    """The server's public https address (Render gives it as RENDER_EXTERNAL_URL)."""
    base = os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or ""
    if not base and request is not None:
        base = "https://" + request.host
    return base.rstrip("/")


def run_odsubs(cid, action, base):
    """{"rows": [...], "ok": bool, "done": [...], "failed": [...]} or {"error": ...}"""
    from .clinics import PROJECT
    try:
        live = ",".join(sorted(live_clinics() or []))
        r = subprocess.run([sys.executable, "-m", "dashboard.odsubs", action, base, cid, live], env=_env(cid), cwd=PROJECT,
                           capture_output=True, text=True, timeout=120)
        lines = [ln for ln in (r.stdout or "").splitlines() if ln.startswith("{")]
        return json.loads(lines[-1]) if lines else {"error": f"no answer (exit {r.returncode})"}
    except Exception as e:
        return {"error": str(e)[:200]}


ODSUBS = run_odsubs        # tests replace this


def has_key(cid):
    try:
        import clinic_registry
        return clinic_registry.needs_key(cid)
    except Exception:
        return True


def od_events(cid, action, base, who=None):
    if not has_key(cid):                    # Dec 22: its own computer tells the server; nothing to set in Open Dental
        return {"ok": True, "own_computer": True}
    res = ODSUBS(cid, action, base)
    _save(cid, od_events=dict(res, at=_now(), action=action))
    return res


def live_clinics():
    """Every clinic this server runs: the launcher's list AND the clinics added from the dashboard. None when that
    list can't be trusted (the dashboard's clinic list can't be read): then nothing is ever cleaned."""
    from .clinics import clinic_ids
    try:
        import clinic_registry
        if not clinic_registry.available():
            return None
        return {c.lower() for c in clinic_ids()} | {c.lower() for c in clinic_registry.clinics()}
    except Exception:
        return None


def od_events_auto(cid, base):
    """Automatic, nothing for anyone to click (Patrice, Nov 19): Open Dental sends this clinic's appointment changes
    to its address (added when missing), and addresses of clinics REMOVED from this server are taken out of the same
    Open Dental database. A clinic that still runs here is never touched. -> the "add" result (ok / error)."""
    res = od_events(cid, "add", base)
    live = live_clinics()
    if not res.get("error") and live and cid.lower() in live:      # a list we can trust, or no cleaning at all
        od_events(cid, "clean", base)
    return res


def od_events_all(base):
    """Every running Open Dental clinic added from the dashboard: od_events_auto (nightly and after a deploy)."""
    import clinic_registry
    from .clinics import clinic_ids
    for cid in clinic_ids():
        try:
            e = clinic_registry.get(cid)
            if e and (e.get("settings") or {}).get("CFG_PMS", "opendental") == "opendental" and clinic_registry.running(cid):
                od_events_auto(cid, base)
        except Exception:
            pass


_AFTER_DEPLOY = []


def od_events_after_deploy(delay=120):
    """A few minutes after the server starts (the clinics are running by then): od_events_all, once per process."""
    if _AFTER_DEPLOY or os.environ.get("DASHBOARD_NIGHTLY_SCAN", "1") == "0" or not public_base():
        return
    _AFTER_DEPLOY.append(True)

    def later():
        time.sleep(delay)
        od_events_all(public_base())
    threading.Thread(target=later, daemon=True, name="od-events-after-deploy").start()
