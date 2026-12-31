"""Writing into Oryx (agent/oryx/oryx_page.js, "do"): find or create the patient, book, move, confirm, cancel. A pretend Oryx keeps
appointments the way the recorded one did (Dec 28): it double books without a word, and sends no error when it does.
python test_oryx_write.py"""
import copy
import json
import os
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote

HERE = os.path.dirname(os.path.abspath(__file__))
OX = os.path.join(HERE, "agent", "oryx")
sys.path.insert(0, HERE)
failed = 0


def check(name, ok, more=""):
    global failed
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else f"   {str(more)[:600]}"))
    failed += 0 if ok else 1


js = open(os.path.join(OX, "oryx_page.js"), encoding="utf-8").read()
cs = open(os.path.join(OX, "ProfoundOryx.cs"), encoding="utf-8").read()

# ---- the pretend Oryx
def button(n, name, *items, **more):
    """One of the clinic's own treatment buttons, as recorded: items are (code, its id, sub code, primary, where on the teeth, visit)."""
    return {"pc": {"pc": dict({"id": n, "name": name, "hidden": False, "inactive": False}, **more)},          # "pc" twice: so it is
            "pci": [{"pci": {"powerCodeId": n, "adaCodeId": i, "subCode": sub, "primary": prim, "site": None if site == "code only" else site, "phase": 1, "visit": visit, "inactive": False},
                     "code": {"id": i, "code": code, "status": "active", "cost": 191.0, "site": None if site == "x" else site, "cf": {"hasSurface": False}}} for code, i, sub, prim, site, visit in items]}


BUTTONS = [button(51, "Post Op", ("01204", 6, "nc", False, None, 1)), button(5, "Specific exam", ("01204", 6, None, True, None, None)),
           button(67, "NP COE", ("01103", 4, "COE adult", True, None, 1), ("02144", 35, "4 BWs", True, None, 1)), button(77, "TMD", ("01204", 6, "SPEC exam", True, None, 1), ("14712", 236, "Deprogrammer", True, "a", 2)),
           button(43, "Endo", ("33144", 700, "RCT", True, "t", 1)), button(24, "Whitening", ("97123", 800, "97123", True, "x", 1)), button(48, "Implant", ("29502", 801, "29502", False, "code only", 1)), button(91, "Virtual Consult"), button(12, "Old", ("09999", 9, "old", True, None, 1), inactive=True), {"pc": {"id": 92, "name": "odd"}}]
DAY = {"year": 2027, "month": 11, "day": 25}
A, P, POSTS = {}, {}, []                 # appointments, patients, what was sent
S = {}                                   # how it misbehaves: see Oryx.do_POST


def clock(h, m=0):
    return {"hour": h, "minute": m, "second": 0, "millis": 0}


def person(n, first, last, mobile="", email="", inactive=False):
    P[n] = {"id": n, "inactive": inactive, "created": "2026-12-28T10:00:00",
            "patientInfo": {"firstName": first, "lastName": last, "mobilePhone": mobile, "homePhone": "", "email": email, "dob": {"year": 1990, "month": 1, "day": 15}}}


def appt(n, patient, chair, h, m=0, mins=60, status="Unconfirmed", day=None, **more):
    end = h * 60 + m + mins
    A[n] = {"appointment": dict({"id": n, "version": 0, "apptInfo": {"operatoryId": chair, "patientId": patient, "date": dict(day or DAY), "startTime": clock(h, m), "endTime": clock(end // 60, end % 60), "realm": "x"},
                                 "reminderFlags": {"remindAgain": True, "dontSendReminders": False}, "status": {"i": 1, "name": status}, "deleted": False, "background": False,
                                 "visitType": "Treatment", "pending": False, "shortList": False, "apptCL": {"preCL": [{"name": "Appt Reminder"}]}, "tags": {"tag1": "kept"}, "userId": 51}, **more),
            "apptProviders": [{"id": 900 + n, "appointmentId": n, "providerId": 6, "order": 1, "mins": mins}], "procedures": [{"p": {"id": 5000 + n, "category": "Exam"}, "adaCode": {"code": "01103"}, "totalCharge": 10.0}],
            "patientMedicalHistory": {"x": "Metformin"}, "notes": [{"text": "secret note"}]}


def full(n):
    r = copy.deepcopy(A[n]); r["patient"] = copy.deepcopy(P.get(r["appointment"]["apptInfo"]["patientId"])); return r


def reset():
    A.clear(); P.clear(); POSTS.clear(); S.clear()
    S.update({"asked": [], "in": True, "next": 154100, "add": "", "update": "", "after": None, "slow": 0})
    person(18474, "Profound", "Test", "+14165550142", "profound.test@example.com")
    person(20, "Marguerite", "Oleander", "+14165550199", "m@example.com")


class Oryx(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a): pass

    def out(self, code, body, kind="application/json"):
        body = (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(code); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:                                 # the page didn't wait for it
            pass

    def do_GET(self):
        p = unquote(self.path)
        if p == "/kois/index.html":
            return self.out(200, "<html><body>Oryx</body></html>", "text/html")
        if not S["in"]:
            return self.out(401, "{}")
        if S.get("down"):
            return self.out(503, "x")
        m = re.fullmatch(r"/api/kois/appointment/all/(\d+)-(\d+)-(\d+)", p)
        if m:
            d = dict(zip(("year", "month", "day"), map(int, m.groups())))
            return self.out(200, [full(n) for n in A if A[n]["appointment"]["apptInfo"]["date"] == d])
        m = re.fullmatch(r"/api/kois/appointment/patientId/(\d+)", p)
        if m:
            return self.out(200, [full(n) for n in A if A[n]["appointment"]["apptInfo"]["patientId"] == int(m[1])])
        m = re.fullmatch(r"/api/kois/appointment/appointmentId/(\d+)", p)
        if m:
            return self.out(200, [full(int(m[1]))] if int(m[1]) in A else [])
        m = re.fullmatch(r"/api/kois/patient/info/patientId/(\d+)", p)
        if m:
            return self.out(200, {"success": int(m[1]) in P, "obj": {"patient": P.get(int(m[1]))}})
        if p == "/api/kois/appointment/scheduleCodes/":
            S["asked"].append("buttons")
            return self.out(500, "x") if S.get("nobuttons") else self.out(200, BUTTONS)
        m = re.fullmatch(r"/api/kois/tplan/selected/patientId/(\d+)", p)
        if m:                                           # asking for it makes one when the patient has none (Dec 28)
            S["asked"].append("plan"); time.sleep(S.get("slowplan", 0))
            return self.out(200, {"success": True, "obj": None if S.get("noplan") else {"id": 18555, "patientId": int(m[1]), "description": "secret plan"}})
        m = re.fullmatch(r"/api/kois/appointment/get/default/provider/patientId/(\d+)/powerCodeId/(\d+)", p)
        if m:
            S["asked"].append("provider " + m[2])
            return self.out(500, "x") if S.get("nodefault") else self.out(200, [{"adaCodeId": 4, "provider": {"id": 1, "lastName": "secret"}}, {"adaCodeId": 35, "provider": {"id": 11}}] if m[2] == "67" else [])
        m = re.fullmatch(r"/api/kois/patient/contactPreferences/patientId/(\d+)", p)
        if m:
            return self.out(200, {"id": 1, "confidentialCommunication": {"contactPhone": False, "contactEmail": True, "contactSMS": False}, "emergencyContact": {"emergencyContactName": "secret"}})
        m = re.fullmatch(r"/api/kois/patient/search/([^/]+)", p)
        if m:
            t = m[1].lower()
            S.setdefault("searched", []).append(t)
            if S.get("nosearch"):
                return self.out(500, "x")
            hit = lambda i: t in (i["firstName"] + " " + i["lastName"]).lower() or t in i["mobilePhone"] or t == i["email"].lower()
            return self.out(200, [x for x in P.values() if hit(x["patientInfo"])])
        self.out(404, "{}")

    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "{}")
        POSTS.append((self.path, b, self.headers.get("Content-Type", ""), self.headers.get("X-Client-UUID")))
        time.sleep(S["slow"])
        if not S["in"]:
            return self.out(401, "{}")
        if self.path == "/api/kois/appointment/addNote/":            # recorded Dec 31: only the number and the text
            if S.get("note") == "lost before": return self.out(502, "x")
            if S.get("note") == "400": return self.out(400, "{}")
            if S.get("note") == "slow": time.sleep(9)
            if b["appointmentId"] not in A: return
            A[b["appointmentId"]]["notes"].append({"id": 379925, "appointmentId": b["appointmentId"], "note": b["note"], "userId": 51})
            return self.out(502, "x") if S.get("note") == "lost after" else self.out(200, dict(full(b["appointmentId"]), result={"success": True}))
        kind = "add" if self.path.endswith("appointment/add") else "update" if "/update" in self.path else "patient"
        how = S.get(kind, "")
        if how == "refuse":
            return self.out(200, {"success": False, "message": "Marguerite Oleander is busy"})
        if how == "400":
            return self.out(400, "{}")
        if how == "lost before":                        # Oryx never got it
            return self.out(502, "x")
        if how == "refuse procs" and b.get("additionalProcs"):
            return self.out(200, {"success": False, "message": "x"})
        if how == "500 procs" and b.get("additionalProcs"):
            return self.out(500, "x")
        if kind == "add":
            n = S["next"]; S["next"] += 1
            st, en = b["startTime"], b["endTime"]
            appt(n, b["patientId"], b["operatoryId"], st["hour"], st["minute"], (en["hour"] - st["hour"]) * 60 + en["minute"] - st["minute"], b["status"]["name"], b["date"])
            A[n]["procedures"] = [{"p": {"id": 6000 + i, "category": "Exam"}, "adaCode": {"code": x["adaCode"]}, "totalCharge": 191.0} for i, x in enumerate(b["additionalProcs"])]; A[n]["appointment"]["tags"] = b["tags"]; ans = {"success": True, "obj": full(n)}
        elif kind == "update":
            old = A[b["id"]]["appointment"]
            if b["version"] != old["version"]:
                return self.out(200, {"success": False, "message": "changed"})
            new = {k: v for k, v in b.items() if k not in ("procedures", "baseProcedures", "providers", "calledfrom")}
            A[b["id"]]["appointment"] = dict(new, version=old["version"] + 1); ans = {"success": True, "obj": full(b["id"])}
        else:
            n = 30000 + len(P); person(n, b["patient"]["patientInfo"]["firstName"], b["patient"]["patientInfo"]["lastName"], b["patient"]["patientInfo"]["mobilePhone"], b["patient"]["patientInfo"]["email"])
            ans = {"success": True, "obj": P[n]}
        if S["after"]:
            S["after"]()                                # the front desk, at that very moment
        if how == "lost after":                         # saved, but the answer never arrives
            return self.out(502, "x")
        self.out(200, ans)


def part(pg, url):
    def do(job, wait=20, n=[100]):
        n[0] += 1
        pg.evaluate(f"window.__got = []; profound.give('{n[0]}', 'do', '{quote(json.dumps(job), safe='')}')")
        end = time.time() + wait
        while time.time() < end:
            hit = [g for g in pg.evaluate("window.__got") if g.startswith(f"profound:answer:{n[0]} ")]
            if hit:
                code, _, body = hit[0][len(f"profound:answer:{n[0]} "):].partition(" ")
                return dict({"why": None, "what": None}, **dict(json.loads(body) if body else {}, code=code))
            pg.wait_for_timeout(20)
        return {"code": "none"}
    book = lambda **k: dict({"job": "book", "patient": 18474, "date": "2027-11-25", "start": "09:00", "mins": 60, "chair": 4, "provider": 6, "status": "Unconfirmed", "new": True}, **k)
    live = lambda: [n for n in A if A[n]["appointment"]["status"]["name"] != "Cancelled"]
    at = lambda n: (A[n]["appointment"]["apptInfo"]["operatoryId"], A[n]["appointment"]["apptInfo"]["startTime"]["hour"], A[n]["appointment"]["status"]["name"])
    pg.goto(url + "/kois/index.html")

    print("--- booking")
    reset(); r = do(book())
    check("a free time is booked, and what it is comes back", r["code"] == "200" and r.get("ok") and r["what"] == "booked" and r["appt"]["id"] == 154100 and r["appt"]["chair"] == 4 and r["appt"]["start"] == [9, 0] and r["appt"]["end"] == [10, 0], r)
    check("sent once, the way Oryx's own page does", len(POSTS) == 1 and POSTS[0][0] == "/api/kois/appointment/add" and POSTS[0][2].startswith("application/json") and POSTS[0][3], POSTS)
    b = POSTS[0][1]
    check("the whole booking, as recorded", b["patientId"] == 18474 and b["operatoryId"] == 4 and b["date"] == DAY and b["startTime"] == clock(9) and b["endTime"] == clock(10) and b["apptInfo"] == {"providerId": -1, "date": DAY, "startTime": clock(9)}
          and b["providers"] == [{"appointmentId": 0, "providerId": 6, "mins": 60, "order": 1}] and b["status"] == {"name": "Unconfirmed"} and b["visitType"] == "Treatment" and b["tags"]["tag1"] == "new-patient", b)
    check("no procedure without a code (Patrice, Dec 29)", b["procedures"] == [] and b["additionalProcs"] == [], b)
    check("Oryx sends its reminders: never switched off", "dontSendReminders" not in b, b)
    r = do(book()); check("the same job again: nothing is sent, the first one comes back", r.get("ok") and r["what"] == "already" and r["appt"]["id"] == 154100 and len(POSTS) == 1, (r, len(POSTS)))
    reset(); r = do(book(new=False)); check("a known patient isn't marked as new", POSTS[0][1]["tags"]["tag1"] is None, POSTS)
    for what, kw in (("overlaps the end", dict(h=9, m=30)), ("overlaps the start", dict(h=8, m=30)), ("lies inside", dict(h=9, m=20, mins=10)), ("lies around it", dict(h=8, mins=180)), ("without a patient (an online request)", dict(h=9))):
        reset(); appt(1, None if "without" in what else 20, 4, **kw); r = do(book())
        check(f"taken, {what}: nothing is saved", r["code"] == "200" and r.get("ok") is False and r["why"] == "taken" and not POSTS, r)
    for what, kw in (("ends when ours starts", dict(chair=4, h=8)), ("starts when ours ends", dict(chair=4, h=10)), ("in another chair", dict(chair=5, h=9)), ("cancelled", dict(chair=4, h=9, status="Cancelled")),
                     ("rescheduled", dict(chair=4, h=9, status="Rescheduled")), ("deleted", dict(chair=4, h=9, deleted=True)), ("on a waiting list", dict(chair=4, h=9, shortList=True)), ("another day", dict(chair=4, h=9, day=dict(DAY, day=26)))):
        reset(); appt(1, 20, **kw); r = do(book()); check(f"not in the way: {what}", r.get("ok") and r["what"] == "booked", r)
    reset(); S["after"] = lambda: appt(2, 20, 4, 9, 30); r = do(book())
    check("the front desk took it at that very moment: ours goes, theirs stays", r.get("ok") is False and r["why"] == "taken" and r.get("undone") is True and at(154100)[2] == "Cancelled" and at(2)[2] == "Unconfirmed", (r, A.keys()))
    reset(); S["after"] = lambda: (appt(2, 20, 4, 9, 30), S.update(update="400", after=None)); r = do(book())
    check("... and when ours can't be taken away again, that is said", r.get("ok") is False and r["why"] == "double" and r["appt"]["id"] == 154100, r)
    reset(); S["add"] = "lost after"; r = do(book()); check("saved but the answer got lost: found again, not booked twice", r.get("ok") and r["what"] == "booked" and r["appt"]["id"] == 154100 and len(POSTS) == 1, r)
    reset(); S["add"] = "lost before"; r = do(book()); check("never arrived: not done, and it says so", r["code"] == "598" and not A and len(POSTS) == 1, r)
    S["add"] = ""; r = do(book()); check("... tried again: booked once", r.get("ok") and len(A) == 1, r)
    reset(); S["add"] = "lost after"; S["after"] = lambda: S.update(down=True); r = do(book()); S.update(down=False, add="", after=None)
    check("Oryx goes down right after saving: not known, never 'done'", r["code"] == "598", r)
    r = do(book()); check("... tried again later: the first one is found, no second", r.get("ok") and r["what"] == "already" and len(A) == 1, r)
    for how in ("refuse", "400"):
        reset(); S["add"] = how; r = do(book()); check(f"Oryx says no ({how}): said, without Oryx's words (they can hold a name)", r["code"] == "200" and r["why"] == "refused" and "Marguerite" not in json.dumps(r) and not A, r)
    reset(); S["in"] = False; r = do(book()); check("signed out: nothing is sent", r["code"] == "401" and not POSTS, r)
    reset(); S["down"] = True; r = do(book()); check("the day can't be read: nothing is sent", r["code"] == "503" and not POSTS, r)
    reset(); r = do(book(patient=20)); check("ONLY the test patient for now (Patrice): nobody else's appointment is made", r.get("ok") is False and r["why"] == "notours" and not POSTS, r)
    reset(); P[18474]["inactive"] = True; r = do(book()); check("a deactivated patient: not booked", r["why"] == "inactive" and not POSTS, r)
    reset(); r = do(book(patient=77)); check("a patient Oryx doesn't have", r["why"] == "gone" and not POSTS, r)
    reset(); S["slow"] = 0.3
    pg.evaluate("window.__got = []; ['1','2'].forEach(function (n) { profound.give(n, 'do', '%s'); })" % quote(json.dumps(book()), safe=""))
    pg.wait_for_timeout(1800); check("the same job twice at the same moment: one appointment", len(A) == 1 and len(POSTS) == 1, (len(A), len(POSTS)))
    for bad in (dict(start="9:00"), dict(start="24:00"), dict(start="23:30"), dict(mins=0), dict(mins="60"), dict(chair=None), dict(chair="4"), dict(date="2027-13-45"), dict(status="Arrived"), dict(patient="18474/x"), dict(provider="x"), dict(extra=1), dict(job="delete")):
        reset(); r = do(book(**bad)); check(f"a job that isn't right is refused: {bad}", r["code"] == "400" and not POSTS, r)

    reset(); appt(1, 20, 4, 9); r = do(book(beside=True)); check("a chair that allows two at once (or the clinic wants it so): next to the other one", r.get("ok") and r["what"] == "booked" and len(live()) == 2 and at(154100)[2] == "Unconfirmed", r)
    r = do(book(beside=True)); check("... the same job again: still one", r["what"] == "already" and len(live()) == 2, r)

    print("--- the treatment and a note (Dec 31)")
    exam = {"adaCode": "01103", "adaSubCode": "COE adult", "provider": 1, "recareName": "recare", "tPlanId": 18555, "surface": None, "area": None, "tooth": None, "isPrimary": True, "phase": 1, "visit": 1}
    reset(); r = do(book(codes=["01103"], note="Booked online: New Patient Exam")); b = POSTS[0][1]
    check("the code of the service goes along as the clinic's own button has it, exactly as recorded", b["additionalProcs"] == [exam] and b["procedures"] == [], b)
    check("... and Oryx has it", r.get("ok") and [p["code"] for p in r["appt"]["procs"]] == ["01103"] and "left" not in r and "secret" not in json.dumps(r), r)
    note = lambda n=154100: [x["note"] for x in A[n]["notes"] if "note" in x]
    check("... then the note, as Oryx's own page saves it (with the booking itself Oryx ignores it)", b["note"] == "" and [p[:2] for p in POSTS[1:]] == [("/api/kois/appointment/addNote/", {"appointmentId": 154100, "note": "Booked online: New Patient Exam"})]
          and note() == ["Booked online: New Patient Exam"] and r["noted"] is True, (POSTS[1:], r))
    r = do(book(codes=["01103"], note="Booked online: New Patient Exam")); check("... the same job again: no second note", r["what"] == "already" and r["noted"] is True and len(note()) == 1 and len(POSTS) == 2, r)
    A[154100]["notes"] = []; r = do(book(note="n")); check("... it was booked but the note didn't get there: it does now", r["what"] == "already" and note() == ["n"], r)
    for how, good in (("lost before", False), ("400", False), ("lost after", True), ("slow", False)):
        reset(); S["note"] = how; t0 = time.time(); r = do(book(note="n")); check(f"the note: {how}: the booking stays, and what became of the note is said", r["ok"] and r["what"] == "booked" and r["noted"] is good and len(A) == 1 and time.time() - t0 < 8, r)
    reset(); r = do(book()); check("no note asked: none sent", len(POSTS) == 1 and "noted" not in r, r)
    reset(); S["after"] = lambda: appt(2, 20, 4, 9, 30); do(book(note="n")); check("the time was just taken: no note on the one that's taken back", not [p for p in POSTS if "addNote" in p[0]], POSTS)
    reset()
    reset(); do(book(codes=["01103", "02144"])); b = POSTS[0][1]; check("two codes: each with the provider Oryx gives it", [(x["adaCode"], x["provider"]) for x in b["additionalProcs"]] == [("01103", 1), ("02144", 11)], b)
    reset(); do(book(codes=["01204"])); b = POSTS[0][1]; check("on several buttons: the ordinary one for a first visit, never the no-charge one", [x["adaSubCode"] for x in b["additionalProcs"]] == ["SPEC exam"], b)
    check("... no default provider in Oryx: the appointment's own", b["additionalProcs"][0]["provider"] == 6, b)
    reset(); r = do(book(codes=["12345", "01103"])); check("a code this clinic has no button for is left out, and said; the other goes in", r["ok"] and r["left"] == ["12345"] and [x["adaCode"] for x in POSTS[0][1]["additionalProcs"]] == ["01103"], r)
    for code, what in (("33144", "needs a tooth"), ("14712", "needs a place in the mouth"), ("97123", "only the button says it needs a place"), ("29502", "only the code says it needs a place"), ("09999", "a button that was switched off")):
        reset(); r = do(book(codes=[code], note="n")); check(f"left out: {what}; booked with the note alone", r["ok"] and r["left"] == [code] and POSTS[0][1]["additionalProcs"] == [] and note() == ["n"], r)
    for how in ("nobuttons", "noplan"):
        reset(); S[how] = True; pg.goto(url + "/kois/index.html"); r = do(book(codes=["01103"], note="n")); check(f"the treatment can't be looked up ({how}): the booking still goes in", r["ok"] and r["left"] == ["01103"] and len(A) == 1, r)
    pg.goto(url + "/kois/index.html"); reset(); S["nodefault"] = True; r = do(book(codes=["01103"])); check("only the default provider isn't known: the appointment's own", r["ok"] and POSTS[0][1]["additionalProcs"][0]["provider"] == 6, POSTS)
    reset(); S["slowplan"] = 9; t0 = time.time(); r = do(book(codes=["01103"])); check("Oryx is slow with it: a patient waits, so it's booked without", r["ok"] and r["left"] == ["01103"] and time.time() - t0 < 8, (r, time.time() - t0))
    for how in ("refuse procs", "500 procs"):
        reset(); S["add"] = how; r = do(book(codes=["01103"], note="n")); check(f"Oryx doesn't take the treatment ({how}): booked without it, once", r.get("ok") and r["left"] == ["01103"] and len(A) == 1 and len(POSTS) == 3 and note() == ["n"], (r, len(POSTS)))
    reset(); S["add"] = "refuse"; r = do(book(codes=["01103"])); check("Oryx takes neither: said", r["why"] == "refused" and not A, r)
    reset(); S["add"] = "lost before"; r = do(book(codes=["01103"])); check("the answer got lost on the way: not known, and not tried a second time in the same job", r["code"] == "598" and len(POSTS) == 1, (r, len(POSTS)))
    reset(); S["add"] = "lost after"; r = do(book(codes=["01103"])); check("saved, answer lost: once", r["ok"] and len(A) == 1 and len(POSTS) == 1, r)
    reset(); appt(1, 20, 4, 9); do(book(codes=["01103"])); check("a time that's taken: no treatment plan is made for nothing", "plan" not in S["asked"], S["asked"])
    reset(); do(book(patient=20, codes=["01103"])); check("... nor for anybody but the test patient", "plan" not in S["asked"], S["asked"])
    reset(); do(book()); check("no code: nothing more is asked", not S["asked"], S["asked"])
    for bad in (dict(codes="01103"), dict(codes=["01103"] * 11), dict(codes=["01 103"]), dict(codes=[1]), dict(note="x" * 101), dict(note=5)):
        reset(); r = do(book(**bad)); check(f"refused: {str(bad)[:40]}", r["code"] == "400" and not POSTS, r)
    pg.goto(url + "/kois/index.html")

    print("--- moving")
    move = lambda **k: dict({"job": "move", "id": 1, "date": "2027-11-25", "start": "11:00", "mins": 60, "chair": 5}, **k)
    reset(); appt(1, 18474, 4, 9, status="Confirmed"); before = copy.deepcopy(A[1]["appointment"]); r = do(move())
    check("moved, in time and chair; still confirmed", r.get("ok") and r["what"] == "moved" and at(1) == (5, 11, "Confirmed") and r["appt"]["start"] == [11, 0], (r, at(1)))
    b = dict(POSTS[0][1]); info = b.pop("apptInfo"); check("everything else goes back exactly as it was read", POSTS[0][0] == "/api/kois/appointment/update" and b.pop("calledfrom") == "DragAndDrop" and b == {k: v for k, v in before.items() if k != "apptInfo"}
          and {k: v for k, v in info.items() if k not in ("operatoryId", "startTime", "endTime")} == {k: v for k, v in before["apptInfo"].items() if k not in ("operatoryId", "startTime", "endTime")}, POSTS[0])
    r = do(move()); check("the same move again: nothing is sent", r["what"] == "already" and len(POSTS) == 1, r)
    reset(); appt(1, 18474, 4, 9); r = do(move(date="2027-11-26")); check("to another day", r.get("ok") and A[1]["appointment"]["apptInfo"]["date"]["day"] == 26, r)
    reset(); appt(1, 18474, 4, 9); r = do(move(chair=4, start="09:30")); check("half an hour later: it isn't in its own way", r.get("ok") and r["what"] == "moved", r)
    reset(); appt(1, 18474, 4, 9); appt(2, 20, 5, 11, 30); r = do(move()); check("the new time is taken: it stays where it was", r["why"] == "taken" and at(1) == (4, 9, "Unconfirmed") and not POSTS, r)
    reset(); appt(1, 18474, 4, 9); S["after"] = lambda: (appt(2, 20, 5, 11, 30), S.update(after=None)); r = do(move())
    check("taken at that very moment: ours goes back to where it was", r["why"] == "taken" and r.get("undone") and at(1) == (4, 9, "Unconfirmed"), (r, at(1)))
    reset(); appt(1, 18474, 4, 9); S["after"] = lambda: (appt(2, 20, 5, 11, 30), appt(3, 20, 4, 9), S.update(after=None)); r = do(move())
    check("... but not onto somebody who took the old time: said", r["why"] == "double" and at(1)[:2] == (5, 11), (r, at(1)))
    was = {"date": "2027-11-25", "start": "09:00", "chair": 4}
    reset(); appt(1, 18474, 4, 9); r = do(move(was=was)); check("still where we last saw it: moved", r.get("ok"), r)
    reset(); appt(1, 18474, 4, 10); r = do(move(was=was)); check("the front desk moved it meanwhile: theirs stays (Oryx wins)", r["why"] == "changed" and r["appt"]["start"] == [10, 0] and not POSTS, r)
    reset(); appt(1, 18474, 4, 9, status="Cancelled"); r = do(move()); check("cancelled meanwhile: not moved", r["why"] == "gone" and not POSTS, r)
    reset(); appt(1, 18474, 4, 9, status="Arrived"); r = do(move()); check("the patient is there already: not moved", r["why"] == "started" and not POSTS, r)
    reset(); r = do(move()); check("an appointment Oryx doesn't have", r["why"] == "gone", r)
    reset(); appt(1, 20, 4, 9); r = do(move()); check("somebody else's appointment is never touched", r["why"] == "notours" and not POSTS, r)
    reset(); appt(1, 18474, 4, 9); S["update"] = "lost after"; r = do(move()); check("moved, answer lost: found out by looking", r.get("ok") and r["what"] == "moved" and len(POSTS) == 1, r)
    reset(); appt(1, 18474, 4, 9); S["update"] = "lost before"; r = do(move()); check("never arrived: not known as done", r["code"] == "598" and at(1)[1] == 9, r)

    reset(); appt(1, 18474, 4, 9); appt(2, 20, 5, 11, 30); r = do(move(beside=True)); check("the clinic moved it onto a taken time itself: it goes there", r.get("ok") and r["what"] == "moved" and at(1)[:2] == (5, 11) and at(2)[2] == "Unconfirmed", r)

    print("--- confirming and cancelling")
    st = lambda to, **k: dict({"job": "status", "id": 1, "to": to}, **k)
    reset(); appt(1, 18474, 4, 9); r = do(st("Confirmed")); b = POSTS[0][1]
    check("confirmed", r.get("ok") and r["what"] == "confirmed" and at(1)[2] == "Confirmed", r)
    check("as Oryx's own window does it", POSTS[0][0] == "/api/kois/appointment/update?removeCompleted=true" and b["procedures"] == [5001] and b["baseProcedures"] == [5001] and b["providers"] == A[1]["apptProviders"] and b["calledfrom"] == "AddApptModal" and b["version"] == 0, b)
    check("... again: nothing is sent", do(st("Confirmed"))["what"] == "already" and len(POSTS) == 1)
    r = do(st("Cancelled", reason="Cancelled online")); check("cancelled, with a reason", r.get("ok") and r["what"] == "cancelled" and at(1)[2] == "Cancelled" and A[1]["appointment"]["apptInfo"]["cancellationReason"] == "Cancelled online", r)
    check("... again: nothing is sent", do(st("Cancelled"))["what"] == "already" and len(POSTS) == 2)
    check("a cancelled one can't be confirmed", do(st("Confirmed"))["why"] == "gone" and len(POSTS) == 2)
    for s in ("Arrived", "InTreatment", "CheckedoutCompleted", "NoShow"):
        reset(); appt(1, 18474, 4, 9, status=s); r = do(st("Cancelled")); check(f"never cancelled once it's {s}", r["why"] == "started" and not POSTS, r)
        r = do(st("Confirmed")); check(f"... nor set back to confirmed", r["what"] == "already" and not POSTS, r)
    reset(); appt(1, 20, 4, 9); check("somebody else's: never", do(st("Cancelled"))["why"] == "notours" and not POSTS)
    reset(); appt(1, 18474, 4, 9); S["update"] = "lost after"; check("answer lost: found out by looking", do(st("Cancelled"))["what"] == "cancelled")
    reset(); appt(1, 18474, 4, 9); check("only these two", do(st("Arrived"))["code"] == "400" and not POSTS)
    reset(); appt(1, 18474, 4, 9)
    real = Oryx.do_POST
    def stale(self): A[1]["appointment"]["version"] = 7; real(self)
    Oryx.do_POST = stale; r = do(st("Cancelled")); Oryx.do_POST = real; check("changed in Oryx at that moment: Oryx refuses the old version, and it's said", r["why"] == "refused" and at(1)[2] == "Unconfirmed", r)

    print("--- the patient")
    who = lambda **k: dict({"job": "patient", "first": "Profound", "last": "Run Two", "phone": "4165550177", "email": "run.two@example.com", "dob": "1991-02-03"}, **k)
    reset(); r = do(who()); b = POSTS[0][1]
    check("nobody by that name: created", r.get("ok") and r["what"] == "created" and r["patient"] in P and POSTS[0][0] == "/api/kois/patient/add", r)
    i = b["patient"]["patientInfo"]; check("as recorded", b["newPatient"] is True and i["mobilePhone"] == "+14165550177" and i["dob"] == dict(year=1991, month=2, day=3, hour=0, minute=0, second=0, millis=0) and i["firstName"] == "Profound" and i["email"] == "run.two@example.com" and b["address"]["country"] == "CA", b)
    check("how Oryx may reach them is said (yes or no only)", r["reach"] == {"phone": False, "email": True, "sms": False} and "secret" not in json.dumps(r), r)
    r2 = do(who()); check("again: found, no second one", r2["what"] == "found" and r2["patient"] == r["patient"] and len(POSTS) == 1, r2)
    r = do(who(first=" profound ", last="RUN  TWO", email="")); check("capitals and spaces don't matter; the phone is enough", r["what"] == "found" and len(POSTS) == 1, r)
    r = do(who(phone="")); check("... or the email", r["what"] == "found" and len(POSTS) == 1, r)
    r = do(who(phone="4165550111", email="other@example.com")); check("same name, another phone and email: another person", r["what"] == "created", r)
    reset(); person(50, "Marguerite", "Run Two", "+14165550177", "run.two@example.com"); r = do(who()); check("same phone and email, another name (a family): not that person", r["what"] == "created" and r["patient"] != 50, r)
    reset(); person(50, "Profound", "Run Two", "+14165550177"); person(51, "Profound", "Run Two", "+14165550177"); r = do(who()); check("two of them: a person has to choose", r["why"] == "several" and not POSTS, r)
    reset(); person(50, "Profound", "Run Two", "+14165550177", inactive=True); r = do(who()); check("only a deactivated one: no second one is made", r["why"] == "inactive" and not POSTS, r)
    person(51, "Profound", "Run Two", "+14165550177"); r = do(who()); check("... an active one beside it is taken", r["what"] == "found" and r["patient"] == 51, r)
    reset(); S["nosearch"] = True; r = do(who()); check("the search doesn't work: nobody is created", r["code"] == "500" and not POSTS, r)
    reset(); S["patient"] = "lost after"; r = do(who()); check("created, answer lost: found by looking", r.get("ok") and r["what"] == "created" and len(P) == 3, (r, len(P)))
    reset(); S["patient"] = "lost before"; r = do(who()); check("never arrived: said", r["code"] == "598" and len(P) == 2, r)
    reset(); r = do(who(look=True)); check("only looking: nobody is created", r.get("ok") is False and r["why"] == "gone" and not POSTS, r)
    reset(); person(50, "Profound", "Run Two", "+14165550177"); r = do(who(look=True)); check("only looking: found, and since when Oryx has them", r["what"] == "found" and r["patient"] == 50 and r["created"] == "2026-12-28T10:00:00" and not POSTS, r)
    reset(); do(who(sex="Male")); check("the sex from the booking form goes along", POSTS[0][1]["patient"]["patientInfo"]["sex"] == "Male", POSTS)
    reset(); check("... and nothing else in that field", do(who(sex="x"))["code"] == "400" and not POSTS)
    reset(); r = do(who(first="Marguerite")); check("ONLY test names for now", r["why"] == "notours" and not POSTS, r)
    reset(); do(who()); check("never a search for a short text (Oryx returns everybody)", S["searched"] and all(len(t) >= 3 for t in S["searched"]), S.get("searched"))
    for bad in (dict(phone="", email=""), dict(first=""), dict(phone="123"), dict(dob="x"), dict(email="no")):
        reset(); r = do(who(**bad)); check(f"refused: {bad}", r["code"] == "400" and not POSTS, r)

    print("--- the check that is run by hand on the real Oryx (tools/oryx_write_check.py)")
    from tools import oryx_write_check as wc
    said = []; patrows = lambda p: [json.loads(json.dumps(r)) for r in rows_of(p)]
    def rows_of(p):
        pg.evaluate(f"window.__got = []; profound.give('8', 'patient', '{p}')"); pg.wait_for_timeout(200)
        return json.loads(pg.evaluate("window.__got")[-1].split(" ", 2)[2])
    tried = lambda **k: (said.clear(), wc.steps(do, patrows, 18474, "2027-11-25", 4, 5, say=said.append, **k))[1]
    reset(); appt(1, 18474, 4, 9, status="Cancelled"); good = tried(new_patient=True)
    check("every step is right, and nothing is left behind", good and not live() and sum(1 for x in said if " OK " in x) == 13, said)
    first = next((b for p, b, *_ in POSTS if p.endswith("appointment/add")), {}); check("... it tries the treatment and the note too", [x["adaCode"] for x in first["additionalProcs"]] == ["01103"] and [b["note"] for p, b, *_ in POSTS if "addNote" in p] == ["Booked online: Test"], first)
    reset(); appt(1, 18474, 4, 9, status="Cancelled"); S["note"] = "400"; check("... a note that isn't there is WRONG", not tried() and not live(), said)
    reset(); appt(1, 18474, 4, 9, status="Cancelled"); looked = []; tried(pause=lambda: looked.append(live())); check("... and can wait, with the appointment in Oryx, so a person can look at it", looked == [[154100]] and not live(), looked)
    reset(); appt(1, 18474, 4, 9, status="Cancelled"); check("... a treatment that didn't go in is WRONG, not passed over", not tried(code="12345") and not live(), said)
    check("no name of a real patient, phone or email in what it says", not re.search(r"0142|@|Test,", " ".join(said)), said)
    reset(); appt(1, 18474, 4, 9, status="Cancelled"); appt(2, 20, 5, 11); good = tried()
    check("something isn't right: it stops, and cancels what it booked", not good and any("WRONG" in x for x in said) and live() == [2], (said, live()))
    reset(); appt(1, 18474, 4, 9); check("an appointment is still there: nothing is tried", not tried() and not POSTS, said)

    print("--- what leaves the page")
    reset(); r = do(book()); text = json.dumps(r); check("no medical history and no notes", "Metformin" not in text and "secret" not in text, text)
    for junk in ("%7B", "[]", "1", "'); alert(1); ('"):
        pg.evaluate("j => { window.__got = []; profound.give('9', 'do', j); }", junk); pg.wait_for_timeout(60)
        check(f"junk is refused: {junk}", pg.evaluate("window.__got") == ["profound:answer:9 400"], pg.evaluate("window.__got"))


print("--- the window's program")
check("a job is passed on only as percent-text: nothing in it can become a command", r"(do) ([A-Za-z0-9%._~-]{1,4000})" in cs)
check("a job may take longer than a question", "JOB_SECONDS" in cs)

print("--- the clinic program")
from agent import oryx_window as ow  # noqa: E402
w = ow.OryxWindow("abc.myoryx.ca"); asked = []
w.ask = lambda q, wait=0: (asked.append((q, wait)), '{"ok": true, "what": "booked"}')[1]
job = {"job": "book", "patient": 18474, "note": "é ' \" \n"}
r = w.answer({"id": 5, "method": "POST", "path": "/oryx/do", "json": job})
check("a job goes to the window in one line", r["status"] == 200 and json.loads(r["text"])["what"] == "booked" and json.loads(unquote(asked[0][0][3:])) == job and re.fullmatch(r"do [A-Za-z0-9%._~-]+", asked[0][0]), (r, asked))
check("and gets more time than a question", asked[0][1] > ow.WAIT_SECONDS)
for bad in ({"method": "GET", "path": "/oryx/do"}, {"method": "POST", "path": "/oryx/day/2026-12-29"}, {"method": "POST", "path": "/oryx/do", "json": [1]}, {"method": "POST", "path": "/oryx/do"}):
    check(f"refused: {bad}", w.answer(dict(bad, id=6))["status"] in (400, 501) and len(asked) == 1)
class Pipe:
    def write(self, b): threading.Thread(target=w2._heard, args=(b.decode().split(" ")[0] + " 400",)).start()
    def flush(self): pass
w2 = ow.OryxWindow("abc.myoryx.ca"); w2.state = "in"; w2.proc = type("P", (), {"stdin": Pipe()})()
r = w2.answer({"id": 8, "method": "POST", "path": "/oryx/do", "json": job})
check("a job that isn't right is our mistake: Oryx isn't left alone for it", r.get("status") == 400 and w2.quiet_until == 0, (r, w2.quiet_until))
def lost(q, wait=0): raise ow.NotReady("Oryx didn't answer in time")
w.ask = lost; r = w.answer({"id": 7, "method": "POST", "path": "/oryx/do", "json": job}); check("no answer: said as an error, never as done", "error" in r and "status" not in r, r)

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None
    print("(no browser here: the browser part is skipped)")
if sync_playwright:
    reset(); srv = ThreadingHTTPServer(("127.0.0.1", 0), Oryx); srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    with sync_playwright() as p:
        try:
            br = p.chromium.launch()
        except Exception as e:
            br = None
            print(f"(no browser here, skipped: {str(e)[:90]})".replace("\n", " "))
        if br:
            pg = br.new_page()
            pg.add_init_script("window.__got = []; window.chrome = window.chrome || {}; window.chrome.webview = {postMessage: function (t) { window.__got.push(t); }};\n" + js.replace("%OFFICE%", "127.0.0.1"))
            errors = []; pg.on("pageerror", lambda e: errors.append(str(e)))
            try:
                part(pg, f"http://127.0.0.1:{srv.server_port}")
            finally:
                br.close()
            check("no script errors", not errors, errors)

print("ALL ORYX WRITE TESTS PASSED" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
