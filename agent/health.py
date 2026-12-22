"""The computer's health, reported to Profound (Dec 20): "if something happened to the computer, we can identify it
from our side".

Every minute the agent sends a short snapshot (Open Dental's API Service running, Open Dental's data readable, disk and
memory, a Windows restart waiting, its clock) and anything that happened since the last one:

  shutdown         stopped properly, then the computer was off (shut down or restarted) until it came back
  program_stopped  the program was stopped (an update, or someone stopped it) with the computer staying on
  power_lost       no proper stop, and Windows recorded an unexpected shutdown (power cut, a crash, held power button)
  restart_unclean  no proper stop, and the computer restarted (no unexpected shutdown recorded)
  program_crashed  the program ended by itself without a proper stop; the computer stayed on
  asleep           the computer was asleep (or paused) for a while
  no_internet      Profound's server couldn't be reached for a while
  stopping         sent while stopping, so the dashboard can say "shut down properly at ..." at once
  installed        the first start
  updated          the newest program took over

What happened while it was off is worked out at the next start, from what it wrote to disk just before (a clean stop
or not) and when Windows started. Events wait in a small file until the server has them, so nothing is lost while
there's no internet. Nothing here holds patient details: error lines are cut short and emails / long numbers removed.
"""
import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from collections import deque

STATE_FILE = "health_state.json"
OUTBOX_FILE = "health_outbox.json"
SNAPSHOT_SECONDS = 60
TICK_SECONDS = 30
ASLEEP_AFTER = 180          # a gap this long between two ticks: the computer was asleep (or paused)
NO_INTERNET_AFTER = 120     # the server unreachable this long is worth reporting
MAX_EVENTS = 200


def scrub(text, n=160):
    """An error line without anything that could be a patient's: emails and long numbers removed, cut short."""
    t = re.sub(r"[\w.+-]+@[\w-]+\.[\w.-]+", "[email]", str(text or ""))
    t = re.sub(r"(?<![\w/])\(?\+?\d[\d\s().-]{6,}\d", "[number]", t)
    t = re.sub(r"([?&](?:Email|Phone|WirelessPhone|HmPhone|LName|FName)=)[^&\s]*", r"\1[hidden]", t, flags=re.I)
    return " ".join(t.split())[:n]


log = logging.getLogger("health")


class Probe:
    """The real checks on Windows. Every one answers None when it can't tell (or off Windows)."""

    def service_state(self, name):
        try:
            r = subprocess.run(["sc", "query", name], capture_output=True, text=True, timeout=20,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            return None
        if r.returncode != 0:
            return "MISSING"
        for word in ("RUNNING", "STOPPED", "START_PENDING", "STOP_PENDING", "PAUSED"):
            if word in r.stdout:
                return word
        return None

    def disk(self, path="C:\\"):
        try:
            u = shutil.disk_usage(path if os.name == "nt" else "/")
            return round(u.free / 2**30, 1), round(100 * u.free / u.total, 1)
        except OSError:
            return None, None

    def memory_free_pct(self):
        if os.name != "nt":
            return None
        try:
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return float(100 - m.dwMemoryLoad)
        except Exception:
            return None

    def restart_pending(self):
        if os.name != "nt":
            return None
        try:
            import winreg
            for key in (r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
                        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending"):
                try:
                    winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key))
                    return True
                except OSError:
                    continue
            return False
        except Exception:
            return None

    def boot_time(self):
        """When Windows started (a time.time() value)."""
        if os.name != "nt":
            return None
        try:
            import ctypes
            ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
            return time.time() - ctypes.windll.kernel32.GetTickCount64() / 1000.0
        except Exception:
            return None

    def unexpected_shutdowns(self, since):
        """True when Windows recorded an unexpected shutdown (event 41 or 6008 in its System log) after `since`."""
        if os.name != "nt":
            return False
        iso = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(since))
        q = f"*[System[(EventID=41 or EventID=6008) and TimeCreated[@SystemTime>='{iso}']]]"
        try:
            r = subprocess.run(["wevtutil", "qe", "System", f"/q:{q}", "/c:3", "/rd:true", "/f:text"],
                               capture_output=True, text=True, timeout=30,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return r.returncode == 0 and "Event ID:" in r.stdout
        except (OSError, subprocess.TimeoutExpired):
            return False

    def windows(self):
        import platform
        return platform.platform()[:80]


class Health:
    def __init__(self, agent, probe=None, folder=None, version="", now=time.time):
        self.agent, self.probe, self.version, self.now = agent, probe or Probe(), version, now
        self.folder = folder or os.path.dirname(os.path.abspath(__file__))
        self.events = self._read(OUTBOX_FILE, [])
        self.state = self._read(STATE_FILE, {})
        self.errors = deque(maxlen=8)
        self.net_down_since = None
        self.last_tick = None
        self.bad_since = {}           # check name -> when it went wrong (the server alerts after 10 minutes)
        self.lock = threading.Lock()

    # ── files ──
    def _read(self, name, default):
        try:
            with open(os.path.join(self.folder, name), encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, type(default)) else default
        except (OSError, ValueError):
            return default

    def _write(self, name, data):
        path = os.path.join(self.folder, name)
        try:
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(data, f)
            os.replace(path + ".tmp", path)
        except OSError:
            pass

    def event(self, kind, **kw):
        with self.lock:
            self.events.append(dict({"kind": kind, "at": self.now()}, **{k: v for k, v in kw.items() if v is not None}))
            self.events = self.events[-MAX_EVENTS:]
            self._write(OUTBOX_FILE, self.events)

    # ── what happened while it was off ──
    def on_start(self):
        now, prev = self.now(), self.state
        boot = self.probe.boot_time()
        if not prev:
            # a computer that had the program before these reports (its last self-update left the old copy)
            old = any(n.lower().endswith(".old.exe") for n in os.listdir(self.folder)) if os.path.isdir(
                self.folder) else False
            self.event("updated" if old else "installed")
        elif prev.get("clean"):
            stop = prev.get("stopped_at") or prev.get("last_alive")
            if boot and stop and boot > stop:
                self.event("shutdown", **{"from": stop, "to": boot})
            elif prev.get("version") and self.version and prev["version"] != self.version:
                self.event("updated", **{"from": stop, "to": now})
            else:
                self.event("program_stopped", **{"from": stop, "to": now})
        else:
            last = prev.get("last_alive")
            if boot and last and boot > last:
                kind = "power_lost" if self.probe.unexpected_shutdowns(last) else "restart_unclean"
                self.event(kind, **{"from": last, "to": boot})
            else:
                self.event("program_crashed", **{"from": last, "to": now})
        self.state = {"clean": False, "last_alive": now, "boot": boot, "version": self.version}
        self._write(STATE_FILE, self.state)
        self.last_tick = now

    def tick(self):
        now = self.now()
        if self.last_tick and now - self.last_tick >= ASLEEP_AFTER:
            self.event("asleep", **{"from": self.last_tick, "to": now})
        self.last_tick = now
        self.state["last_alive"] = now
        self._write(STATE_FILE, self.state)

    def goodbye(self):
        """A proper stop (Windows shutting down, a restart, an update, someone stopping it): written first, so the next
        start knows, then sent if the server answers within 3 seconds."""
        now = self.now()
        self.state.update(clean=True, stopped_at=now, last_alive=now)
        self._write(STATE_FILE, self.state)
        self.event("stopping")
        try:
            self.send(timeout=3, with_snapshot=False)
        except Exception:
            pass

    # ── the server reachable or not ──
    def net_failed(self):
        if self.net_down_since is None:
            self.net_down_since = self.now()

    def net_ok(self):
        if self.net_down_since is not None:
            if self.now() - self.net_down_since >= NO_INTERNET_AFTER:
                self.event("no_internet", **{"from": self.net_down_since, "to": self.now()})
            self.net_down_since = None

    def error(self, text):
        self.errors.append({"at": self.now(), "text": scrub(text)})

    # ── the checks ──
    def _flag(self, name, bad):
        if bad and name not in self.bad_since:
            self.bad_since[name] = self.now()
        elif not bad:
            self.bad_since.pop(name, None)
        return self.bad_since.get(name)

    def snapshot(self):
        p, a = self.probe, self.agent
        api = p.service_state("OpenDentalAPIService")
        writes = a.hidden.state() if getattr(a, "writes_itself", False) else None    # Open Dental itself does the writes
        db = "off"
        if getattr(a, "reader", None):
            try:
                a.reader.now()
                db = "ok"
            except Exception as e:
                db = "failed"
                self.error(f"Open Dental's data couldn't be read: {type(e).__name__}: {e}")
        free_gb, free_pct = p.disk()
        snap = {"api_service": api, "opendental": writes, "database": db, "disk_free_gb": free_gb, "disk_free_pct": free_pct,
                "memory_free_pct": p.memory_free_pct(), "restart_pending": p.restart_pending(),
                "clock": self.now(), "boot": self.state.get("boot"), "windows": p.windows(),
                "api_ok_at": getattr(a, "api_ok_at", None), "api_error": scrub(getattr(a, "api_error", "") or ""),
                "errors": list(self.errors), "version": self.version}
        snap["bad_since"] = {
            "api_service": self._flag("api_service", not writes and api not in (None, "RUNNING", "MISSING")),
            "opendental": self._flag("opendental", writes not in (None, "ready")),
            "database": self._flag("database", db == "failed"),
            "disk": self._flag("disk", free_gb is not None and (free_gb < 2 or (free_pct or 100) < 5)),
        }
        return snap

    def send(self, timeout=20, with_snapshot=True):
        """The snapshot and the events not delivered yet. The server may ask for the details (the dashboard's
        'Send details to Profound')."""
        with self.lock:
            events = list(self.events)
        body = {"events": events}
        if with_snapshot:
            body["snapshot"] = self.snapshot()
        r = self.agent.http.post(self.agent.server + "/agent/health", json=body, headers=self.agent.agent_headers,
                                 timeout=timeout)
        if r.status_code != 200:
            return False
        with self.lock:
            self.events = self.events[len(events):]
            self._write(OUTBOX_FILE, self.events)
        try:
            answer = r.json() or {}
        except ValueError:
            answer = {}
        wanted = bool(answer.get("send_details"))
        if answer.get("update") and getattr(self.agent, "update_now", None) is not None:
            self.agent.update_now.set()      # Dec 20: a newer program is waiting: take it now, not within the hour
        if wanted:
            self.send_details()
        return True

    def send_details(self, lines=200):
        """The last lines of the program's log and its settings, without keys, passwords or patient details."""
        log_lines = []
        try:
            with open(os.path.join(self.folder, "agent.log"), encoding="utf-8", errors="replace") as f:
                log_lines = [scrub(x, 240) for x in deque(f, maxlen=lines)]
        except OSError:
            pass
        cfg = getattr(self.agent, "cfg", {}) or {}
        db = cfg.get("database") or {}
        settings = {"version": self.version, "clinic": cfg.get("clinic"), "server": cfg.get("server"),
                    "opendental": cfg.get("opendental"), "database_reads": cfg.get("database_reads"),
                    "database": {"host": db.get("host"), "name": db.get("name"), "user": db.get("user"),
                                 "password_set": bool(db.get("password"))},
                    "windows": self.probe.windows(), "computer": self.agent.agent_headers.get("X-Agent-Computer")}
        self.agent.http.post(self.agent.server + "/agent/details", json={"settings": settings, "log": log_lines},
                             headers=self.agent.agent_headers, timeout=30)

    def loop(self, stop):
        self.on_start()
        last_sent = 0.0
        while not stop.is_set():
            self.tick()
            if self.now() - last_sent >= SNAPSHOT_SECONDS:
                try:
                    self.send()
                    last_sent = self.now()
                except Exception as e:
                    last_sent = self.now() - SNAPSHOT_SECONDS + 15   # try again soon
                    if not self.net_down_since:
                        log.info("Health report not sent (tries again shortly): %s: %s", type(e).__name__, e)
            stop.wait(TICK_SECONDS)
