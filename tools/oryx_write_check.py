"""Tries writing into Oryx, on the TEST PATIENT ONLY, through the hidden Oryx window on THIS computer: finds the patient, books, tries
to double book, moves (also to another day and back), confirms, cancels. No Oryx API, no GHL, and the live server isn't touched.
The page part itself refuses every other patient (MINE in agent/oryx/oryx_page.js).

    python tools/oryx_write_check.py abc.myoryx.ca --patient 18474
    options: --date 2027-11-25   the day it uses, far away and empty (the day after it too)
             --chair 4 --other-chair 5
             --code 01103        the treatment it books (one of the clinic's own buttons in Oryx)
             --look              waits after booking, so you can look at the appointment in Oryx
             --new-patient       also creates one new test patient ("Profound Run" and a number). It stays in Oryx: deactivate it there

Stops at the first thing that isn't as it should be, and cancels what it booked. Build the window first: agent\\oryx\\build.cmd
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import argparse
import json
import os
import re
import sys
import threading
import time
from datetime import date, timedelta


class Wrong(Exception):
    pass


def steps(do, rows, patient, day, chair, other, new_patient=False, say=print, code="01103", pause=None):
    """do(job) -> its answer as a dict; rows(patient) -> that patient's appointments. True when every step was right.
    pause(): called while the first booking is in Oryx."""
    n, mine = [0], [None]
    next_day = (date.fromisoformat(day) + timedelta(days=1)).isoformat()

    def step(name, job, **want):
        n[0] += 1
        t0 = time.time()
        got = do(job)
        if job["job"] == "book" and (got.get("appt") or {}).get("id"):
            mine[0] = got["appt"]["id"]
        ok = all(got.get(k) == v for k, v in want.items())
        say(f"{n[0]:2}. {'OK   ' if ok else 'WRONG'} {name} ({time.time() - t0:.1f} s)")
        if not ok:
            raise Wrong("Oryx's side said: " + (got.get("error") or ", ".join(f"{k}: {got[k]}" for k in ("ok", "what", "why", "undone") if k in got) or "nothing"))
        return got
    had = [r for r in rows(patient) if r["status"] not in ("Cancelled", "CancelledShortNotice", "Rescheduled") and r["date"]
           and "%04d-%02d-%02d" % tuple(r["date"]) in (day, next_day)]
    every = rows(patient)
    if had:
        say(f"The test patient still has {len(had)} appointment(s) on {day} or {next_day}. Cancel them in Oryx first, or use another --date.")
        return False
    who = next((r["who"] for r in every if r.get("who")), None)
    provider = next((p for r in every for p in r["providers"]), None)
    if not who or not provider:
        say("The test patient has no earlier appointment to take the phone, email and provider from. Nothing was tried.")
        return False
    book = {"job": "book", "patient": patient, "date": day, "start": "09:00", "mins": 60, "chair": chair, "provider": provider,
            "status": "Unconfirmed", "new": False, "codes": [code], "note": "Booked online: Test"}
    good = False
    try:
        step("the test patient is found by name and phone or email", {"job": "patient", "first": who["first"], "last": who["last"],
             "phone": who["mobile"] or who["home"], "email": who["email"], "dob": None}, ok=True, what="found", patient=patient)
        r = step(f"booked: {day}, 9:00, 60 minutes, with {code} and a note", book, ok=True, what="booked")
        apt = mine[0]
        if [p["code"] for p in r["appt"]["procs"]] != [code] or r.get("left"):
            raise Wrong(f"the treatment {code} isn't on it")
        if r.get("noted") is not True:
            raise Wrong("the note isn't on it")
        if pause:
            pause()
        step("the same booking again: no second one", book, ok=True, what="already")
        step("another one at 9:30 in that chair: refused, taken", dict(book, start="09:30"), ok=False, why="taken")
        go = {"job": "move", "id": apt, "mins": 60}
        step("moved to 11:00 in the other chair", dict(go, date=day, start="11:00", chair=other), ok=True, what="moved")
        step("moved to the next day, 10:00", dict(go, date=next_day, start="10:00", chair=chair), ok=True, what="moved")
        step("moved back", dict(go, date=day, start="14:00", chair=chair), ok=True, what="moved")
        step("confirmed", {"job": "status", "id": apt, "to": "Confirmed"}, ok=True, what="confirmed")
        r = step("moved once more: it stays confirmed", dict(go, date=day, start="15:00", chair=chair), ok=True, what="moved")
        if r["appt"]["status"] != "Confirmed":
            raise Wrong(f"after the move it is {r['appt']['status']}")
        step("cancelled", {"job": "status", "id": apt, "to": "Cancelled", "reason": "Test"}, ok=True, what="cancelled")
        step("cancelled again: nothing happens", {"job": "status", "id": apt, "to": "Cancelled"}, ok=True, what="already")
        mine[0] = None
        if new_patient:
            tag = time.strftime("%m%d%H%M")
            job = {"job": "patient", "first": "Profound", "last": "Run" + tag, "phone": "41655501" + tag[-2:], "email": f"profound.run{tag}@example.com", "dob": "1990-01-15"}
            r = step("a new test patient is created", job, ok=True, what="created")
            step("the same again: found, no second one", job, ok=True, what="found", patient=r["patient"])
            reach = r.get("reach")
            say(f"    It is #{r['patient']}, Profound Run{tag}. Oryx may reach them by: "
                + (", ".join(k for k, v in reach.items() if v) or "nothing" if reach else "not known"))
        good = True
    except Wrong as e:
        say(f"    {e}")
    finally:
        if mine[0]:
            got = do({"job": "status", "id": mine[0], "to": "Cancelled", "reason": "Test"})
            say("    The test appointment was cancelled." if got.get("ok") else
                f"    THE TEST APPOINTMENT #{mine[0]} IS STILL THERE: cancel it in Oryx.")
    say("\nEverything was as it should be." if good else "\nNot everything was right, see above. Nothing else was tried.")
    return good


def with_window(office, work, wait=300):
    """Starts the hidden window, waits until somebody is signed in, and runs work(ask, window, stop)."""
    from agent.oryx_window import OryxWindow
    window, stop = OryxWindow(office), threading.Event()
    keep = threading.Thread(target=window.keep_loop, args=(stop,), daemon=True)
    keep.start()

    def ask(method, path, body=None):
        r = window.answer({"id": 1, "method": method, "path": path, "json": body})
        if r.get("error") or r.get("status") != 200:
            return {"error": r.get("error") or f"refused ({r.get('status')})"}
        return json.loads(r["text"])
    try:
        print("Starting the hidden Oryx window. If a small box opens at the bottom right, sign in there.")
        end = time.time() + wait
        while window.state != "in" and time.time() < end:
            if window.state == "off" and time.time() > end - wait + 10:
                print("The Oryx window doesn't stay open. The installed program is probably still running: stop it first (PowerShell as\n"
                      "administrator):   Stop-Service ProfoundAgent")
                return False
            time.sleep(0.2)
        if window.state != "in":
            print("Nobody signed in. Run this again when you can sign in.")
            return False
        print("Signed in.\n")
        return work(ask, window, stop)
    except Wrong as e:
        print(f"The test patient couldn't be read: {e}")
        return False
    finally:
        stop.set()
        keep.join(15)


def look_now():
    input("    Look at it in Oryx now (the treatment and the note), then press Enter here to go on. ")


def run(office, patient, day, chair, other, new_patient, code="01103", pause=None):
    def work(ask, _window, _stop):
        def rows(p):
            r = ask("GET", f"/oryx/patient/{p}")
            if "rows" not in r:
                raise Wrong(r.get("error") or "no answer")
            return r["rows"]
        return steps(lambda job: ask("POST", "/oryx/do", job), rows, patient, day, chair, other, new_patient, code=code, pause=pause)
    return with_window(office, work)


def arguments(what, *extra):
    """The command's options, or None when something is wrong with them (it says what)."""
    p = argparse.ArgumentParser(description=what)
    p.add_argument("office", help="the address the clinic opens Oryx at, e.g. abc.myoryx.ca")
    p.add_argument("--patient", type=int, required=True, help="the test patient's number")
    p.add_argument("--date", default="2027-11-25")
    p.add_argument("--chair", type=int, default=4)
    p.add_argument("--other-chair", type=int, default=5)
    p.add_argument("--code", default="01103")
    for name in extra:
        p.add_argument(name, action="store_true")
    a = p.parse_args()
    if not re.fullmatch(r"[a-z0-9-]+\.myoryx\.(ca|com)", a.office.lower()):
        print("Write the address like this: abc.myoryx.ca")
        return None
    try:
        far = date.fromisoformat(a.date) > date.today() + timedelta(days=180)
    except ValueError:
        far = False
    if not far:
        print("--date takes a day at least half a year away, e.g. 2027-11-25")
        return None
    if not os.path.exists(os.path.join(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "agent", "oryx", "ProfoundOryx.exe")):
        print("The window isn't built yet. Run this first:   agent\\oryx\\build.cmd")
        return None
    return a


def main():
    a = arguments("Tries writing into Oryx, on the test patient only.", "--new-patient", "--look")
    return 1 if a is None else 0 if run(a.office.lower(), a.patient, a.date, a.chair, a.other_chair, a.new_patient, a.code, look_now if a.look else None) else 1


if __name__ == "__main__":
    sys.exit(main())
