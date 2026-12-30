"""Reads Oryx through the hidden Oryx window on THIS computer, exactly as our server will: the server's own Oryx reader, the
clinic program's part and agent/oryx/ProfoundOryx.exe, all here. READ-ONLY. No Oryx API, no GHL, and the live server isn't
touched. Prints counts only: never a name, phone or email.

    python tools/oryx_window_check.py abc.myoryx.ca
    options: --patient 18474   also asks for one patient's appointments (use the test patient)
             --service         the same, but started by Windows itself (its SYSTEM account, which has no screen), as at a clinic: the
                               window then has to find the screen of whoever is signed in. Needs PowerShell "as administrator".
                               Nothing is installed: a one-time task and a folder "Profound Oryx test" in
                               Program Files are made, used and deleted.
             --minutes 10      keeps looking every 5 seconds for so long, and says when something changed (default 0)

Build the window first (once): agent\\oryx\\build.cmd
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import argparse
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import timedelta


def look(c, first, last):
    t0 = time.time()
    apts = c.get_appointments(first.isoformat(), last.isoformat())
    return apts, time.time() - t0


def run(office, patient=None, minutes=0.0, command=None, wait=300, service=None):
    """True when everything could be read. command: the window to start (the test's stand-in)."""
    import config
    config.PMS, config.AGENT_TOKEN = "oryx", "only-on-this-computer"       # never sent anywhere
    config.ORYX_API = False
    import clinic_time
    from agent.oryx_window import OryxWindow
    from pms.opendental import relay
    from pms.oryx.window import OryxWindowClient
    window, stop = OryxWindow(office, command=command), threading.Event()
    if service:                                   # started by Windows, not from here
        window._open = service
    keep = threading.Thread(target=window.keep_loop, args=(stop,), daemon=True)
    keep.start()

    def work():
        while not stop.is_set():
            for job in relay.take_jobs(1):
                threading.Thread(target=lambda j=job: relay.give_results([window.answer(j)]), daemon=True).start()
    threading.Thread(target=work, daemon=True).start()
    try:
        print("Starting the hidden Oryx window. If a small box opens at the bottom right, sign in there.")
        end, told = time.time() + wait, False
        while window.state != "in" and time.time() < end:
            if window.state == "off" and time.time() > end - wait + 10:
                print("The Oryx window doesn't stay open. Is one still running? End it, then run this again:\n"
                      "    agent\\oryx\\ProfoundOryx.exe stop")
                return False
            if window.state in ("nobody", "runtime") and not told:
                told = True
                print("Nobody is signed in to Windows on this computer." if window.state == "nobody" else "This computer has no WebView2.")
            if window.state == "box" and not told:
                told = True
                print("Waiting for you to sign in, in the box at the bottom right...")
            time.sleep(0.2)
        if window.state != "in":
            print("Nobody signed in. Run this again when you can sign in.")
            return False
        print("Signed in.\n")
        c, today = OryxWindowClient(), clinic_time.today()
        last = today + timedelta(days=60)
        chairs = c.get_operatories()
        print(f"Chairs: {len(chairs)}")
        apts, took = look(c, today, last)
        per = Counter(a["AptDateTime"][:10] for a in apts)
        print(f"The next 60 days: {len(apts)} appointments that hold a chair, read in {took:.1f} seconds")
        for n in range(7):
            d = (today + timedelta(days=n)).isoformat()
            print(f"    {d}   {per.get(d, 0)}")
        print("    their status: " + ", ".join(f"{k} {v}" for k, v in Counter(a["OryxStatus"] for a in apts).most_common()))
        with_pat = [a for a in apts if a.get("PatNum")]
        people = {a["PatNum"] for a in with_pat}
        reach = sum(1 for p in people if any((c._directory.get(p) or {}).get(k) for k in ("WirelessPhone", "HmPhone", "Email")))
        print(f"    without a patient: {len(apts) - len(with_pat)}, without a chair: {sum(1 for a in apts if not a.get('Op'))}")
        print(f"    patients: {len(people)}, with a phone or email: {reach}")
        print(f"    with procedures: {sum(1 for a in apts if a.get('ProcIds'))}")
        _again, took = look(c, today, last)
        print(f"Asked again right away: {took:.2f} seconds, nothing was asked of Oryx a second time\n")
        if patient:
            mine = c.get_appointments("2000-01-01", "2100-01-01", pat_num=patient)
            print(f"Patient #{patient}: {len(c._people[str(int(patient))]['rows'])} appointments in Oryx, {len(mine)} of them not cancelled\n")
        troubles, said, was, end = 0, "", {a["AptNum"]: a for a in _again}, time.time() + minutes * 60
        if minutes:
            print(f"Looking every 5 seconds for {minutes:g} minutes. What changes in Oryx is said here, by number only.")
        while time.time() < end:
            time.sleep(5)
            try:
                now = {a["AptNum"]: a for a in look(c, today, last)[0]}
            except Exception as e:
                if str(e) != said:
                    said = str(e)
                    troubles += 1
                    print(f"{time.strftime('%H:%M:%S')}  {e} (said once; it goes on by itself)")
                continue
            if said:
                said = ""
                print(f"{time.strftime('%H:%M:%S')}  It can be read again.")
            for k in sorted(set(was) | set(now), key=int):
                a, b = was.get(k), now.get(k)
                if a is None or b is None:
                    print(f"{time.strftime('%H:%M:%S')}  #{k} {'added' if a is None else 'gone (cancelled, or moved away)'}")
                elif a["_version"] != b["_version"] or a["OryxStatus"] != b["OryxStatus"] or a["AptDateTime"] != b["AptDateTime"]:
                    print(f"{time.strftime('%H:%M:%S')}  #{k} changed: {b['OryxStatus']}" + ("" if a["AptDateTime"] == b["AptDateTime"] else ", moved"))
            was = now
        print("Everything could be read." if not troubles else f"Oryx couldn't be read {troubles} time(s) while looking, see above.")
        return not said
    except Exception as e:
        print(f"It couldn't be read: {e}")
        return False
    finally:
        stop.set()
        keep.join(15)


TASK = "Profound Oryx test"


class FromWindows:
    """ProfoundOryx.exe host, started by Windows' SYSTEM account (a one-time task) instead of by this program. Its lines come and
    go through two pipes of ours. Looks like the subprocess that agent/oryx_window.py expects."""

    def __init__(self, exe, office, start, wait=40):
        import _winapi
        import msvcrt
        import uuid
        self.ended, self.d = threading.Event(), os.path.dirname(exe)      # a folder only administrators can change
        name = r"\\.\pipe\profound-check-" + uuid.uuid4().hex
        # PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE; no security given: only administrators, Windows and this person write
        ends = [_winapi.CreateNamedPipe(name + x, 3 | 0x00080000, 0, 1, 65536, 65536, 0, 0) for x in ("-in", "-out")]
        self.err = os.path.join(self.d, "said.txt")
        cmd = os.path.join(self.d, "run.cmd")
        with open(cmd, "w", encoding="ascii", errors="replace") as f:
            f.write(f'@"{exe}" host --office {office} < {name}-in > {name}-out 2> "{self.err}"\n')
        ready = []

        def join():
            for h in ends:
                try:
                    _winapi.ConnectNamedPipe(h, False)
                except OSError as e:
                    if e.winerror != 535:            # 535: it was quicker than us, and is connected already
                        return
                ready.append(h)
        threading.Thread(target=join, daemon=True).start()
        start(cmd)
        end = time.time() + wait
        while len(ready) < 2:
            if time.time() > end:
                raise OSError("Windows didn't start it. On a laptop: plug it in, Windows doesn't start such a task on battery")
            time.sleep(0.1)
        self.stdin = open(msvcrt.open_osfhandle(ends[0], 0), "wb", buffering=0)
        self._out = open(msvcrt.open_osfhandle(ends[1], os.O_RDONLY), "rb")
        self.stdout = self._lines()

    def _lines(self):
        try:
            for line in self._out:
                yield line
        except OSError:                              # it ended
            pass
        finally:
            self.ended.set()

    def poll(self):
        return 0 if self.ended.is_set() else None

    def wait(self, timeout=None):
        if not self.ended.wait(timeout):
            raise subprocess.TimeoutExpired("host", timeout)
        return 0

    def kill(self):
        subprocess.run(["schtasks", "/end", "/tn", TASK], capture_output=True)


def by_task(cmd):
    """Windows runs `cmd` as SYSTEM, now, once."""
    r = subprocess.run(["schtasks", "/create", "/tn", TASK, "/tr", f'"{cmd}"', "/sc", "ONCE", "/st", "00:00", "/ru", "SYSTEM", "/f"],
                       capture_output=True, text=True)
    if r.returncode:
        raise OSError("Windows didn't take the task: " + (r.stderr or r.stdout).strip()[:300])
    subprocess.run(["schtasks", "/run", "/tn", TASK], capture_output=True)


def is_admin():
    import ctypes
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def service_place(src):
    """The window's files in a folder of their own in Program Files, as at a clinic. The caller removes it."""
    from agent.oryx_window import FILES
    place = os.path.join(os.environ.get("ProgramW6432") or os.environ["ProgramFiles"], "Profound Oryx test")
    os.makedirs(place, exist_ok=True)
    for n in FILES:
        shutil.copyfile(os.path.join(src, n), os.path.join(place, n))
    return place


def as_service(exe, office, patient, minutes, start=by_task):
    if not is_admin():
        print("This window doesn't have administrator rights (the terminal inside VS Code doesn't either).\n"
              "Start menu > type PowerShell > right-click Windows PowerShell > Run as administrator. Then:\n"
              f"    cd \"{os.path.dirname(os.path.dirname(os.path.abspath(__file__)))}\"\n"
              "and run this again there.")
        return False
    place = service_place(os.path.dirname(exe))
    print("Windows' SYSTEM account starts it, as at a clinic.")
    try:
        return run(office, patient, minutes, service=lambda: FromWindows(os.path.join(place, os.path.basename(exe)), office, start))
    finally:
        if start is by_task:
            subprocess.run(["schtasks", "/delete", "/tn", TASK, "/f"], capture_output=True)
        for _ in range(20):                          # its files stay in use for a moment
            shutil.rmtree(place, ignore_errors=True)
            if not os.path.exists(place):
                break
            time.sleep(0.5)


def main():
    p = argparse.ArgumentParser(description="Reads Oryx through the hidden window on this computer, as our server will. Read-only.")
    p.add_argument("office", help="the address the clinic opens Oryx at, e.g. abc.myoryx.ca")
    p.add_argument("--patient")
    p.add_argument("--minutes", type=float, default=0)
    p.add_argument("--service", action="store_true", help="started by Windows' SYSTEM account, as at a clinic")
    a = p.parse_args()
    import re
    if not re.fullmatch(r"[a-z0-9-]+\.myoryx\.(ca|com)", a.office.lower()):
        print("Write the address like this: abc.myoryx.ca")
        return 1
    exe = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "agent", "oryx", "ProfoundOryx.exe")
    if not os.path.exists(exe):
        print("The window isn't built yet. Run this first:   agent\\oryx\\build.cmd")
        return 1
    if a.patient and not a.patient.isdigit():
        print("--patient takes the patient's number, e.g. 18474")
        return 1
    if a.service:
        return 0 if as_service(exe, a.office.lower(), a.patient, a.minutes) else 1
    return 0 if run(a.office.lower(), a.patient, a.minutes) else 1


if __name__ == "__main__":
    sys.exit(main())
