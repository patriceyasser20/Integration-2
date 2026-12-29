"""Run the dashboard on YOUR computer with made-up sample clinics (no real patients, no keys, no GHL / Oryx calls).

    python tools/run_dashboard_local.py

Then open  http://127.0.0.1:8765/dashboard  and sign in with the demo admin printed below.
Stop it with Ctrl+C. The sample data lives in local_data/dashboard_demo/ and is made fresh every time.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import json
import os
import random
import shutil
import webbrowser

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # the project folder (this file is in tools/)
ROOT = os.path.join(HERE, "local_data", "dashboard_demo")
shutil.rmtree(ROOT, ignore_errors=True)
os.makedirs(ROOT)
os.environ.update(DATA_ROOT=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"),
                  DASHBOARD_SECRET_KEY=os.urandom(32).hex(), DASHBOARD_INSECURE_COOKIES="1",
                  DASHBOARD_CLINICS="mississauga,aroma,welland,ox900001,bk900001",
                  # Dec 7: two sample clinics "added from the dashboard" too, to see their Setup page: a local
                  # encrypted store with a throwaway key (local_data/, made fresh every run, never a real key)
                  VAULT_SQLITE=os.path.join(ROOT, "vault.db"), DATABASE_URL="", DATA_DIR=ROOT)
for _k in ("CLINICS", "GHL_APP_CLIENT_ID", "GHL_APP_CLIENT_SECRET"):
    os.environ.pop(_k, None)
import vault  # noqa: E402
os.environ["VAULT_KEY"] = vault.make_key()

from werkzeug.security import generate_password_hash  # noqa: E402

from dashboard import clinics, create_app, store  # noqa: E402

DEMO_EMAIL, DEMO_PASSWORD = "demo@profound.local", "demo-password-123"
SAMPLE = {"mississauga": ("Oryx", "oryx", 7, 60), "aroma": ("Oryx", "oryx", 10, 15),
          "welland": ("Open Dental", "opendental", 5, 35)}


ADDED = {"ox900001": ("Sample Oryx clinic (Setup)", "oryx"), "bk900001": ("Sample booking-only clinic (Setup)", "ghl_only")}


def probe(cid):
    """Made-up settings, in the same shape the real probe reads from a clinic."""
    if cid in ADDED:   # a clinic added from the dashboard: its saved settings, as the clinic would read them
        import clinic_registry
        st = clinic_registry.settings_of(cid)
        key = ADDED[cid][1]
        s = {k[4:]: {"secret": False, "value": json.loads(v) if str(v)[:1] in "[{" else v}
             for k, v in st.items() if k.startswith("CFG_")}
        return {"system": {"oryx": "Oryx", "ghl_only": "No practice system"}[key], "system_key": key,
                "value_mode": "fees", "settings": s}
    label, key, _, _ = SAMPLE[cid]
    s = {"GHL_PRIVATE_TOKEN": {"secret": True, "set": True},
         "GHL_LOCATION_ID": {"secret": False, "value": f"SAMPLE-{cid.upper()}"},
         "GHL_PIPELINE_ID": {"secret": False, "value": "SAMPLE-PIPELINE"},
         "GHL_STAGE_ID_NEW_APPOINTMENT": {"secret": False, "value": "SAMPLE-BOOKED"},
         "GHL_STAGE_ID_TREATMENT_STARTED": {"secret": False, "value": "SAMPLE-TREATMENT"},
         "GHL_STAGE_ID_EXISTING_PATIENT": {"secret": False, "value": "SAMPLE-EXISTING"},
         "INTEGRATION_START": {"secret": False, "value": "2026-10-01" if cid == "mississauga" else None},
         "VALUE_MODE": {"secret": False, "value": "fees"},
         "LEAD_FIRST_IS_WIN": {"secret": False, "value": True}}
    if key == "oryx":
        s.update({"ORYX_OFFICE": {"secret": False, "value": f"{cid}-office"},
                  "ORYX_USERNAME": {"secret": True, "set": True}, "ORYX_PASSWORD": {"secret": True, "set": True},
                  "ORYX_PATIENTS_SINCE": {"secret": False, "value": "2000-01-01"}})
    else:
        s.update({"OPENDENTAL_CUSTOMER_KEY": {"secret": True, "set": True},
                  "OPENDENTAL_DEVELOPER_KEY": {"secret": True, "set": True},
                  "OPENDENTAL_DEFAULT_PROV_NUM": {"secret": False, "value": 1},
                  "OPENDENTAL_DEFAULT_OPERATORY": {"secret": False, "value": 3}})
    return {"system": label, "system_key": key, "value_mode": "fees", "settings": s}


def sample_data():
    random.seed(4)
    for cid, (_, _, start, n) in SAMPLE.items():
        os.makedirs(os.path.join(ROOT, cid))
        cm, am, k = {}, {}, 0
        for i in range(n):
            mo = random.randint(start, 11)
            cm[f"C{i}"] = {"status": "new", "since": f"2026-{mo:02d}-{random.randint(1, 27):02d}",
                           "lead_first": random.random() < .3}
            for j in range(random.randint(0, 3)):
                m2 = min(11, mo + j)
                am[str(k)] = {"contact_id": f"C{i}", "datetime": f"2026-{m2:02d}-{random.randint(1, 27):02d} 10:00:00",
                              "arrived": m2 < 11 or random.random() < .4,
                              "fee": random.choice([120, 180, 250, 900, 1800, 3200])}
                k += 1
        for i in range(n * 3):
            cm[f"E{i}"] = {"status": random.choice(["existing", "existing", "lead"])}
        for name, data in (("contact_map.json", cm), ("apt_map.json", am)):
            with open(os.path.join(ROOT, cid, name), "w") as f:
                json.dump(data, f)
        stages = [("L1", "All Marketing Calls"), ("L2", "Urgent - Website Form Submissions"), ("B", "Appointment Booked"),
                  ("T", "Treatment Started"), ("E", "Existing Patient"), ("N", "No Show/Missed Appt")]
        from datetime import date, timedelta
        days, moves, new = {}, {}, {}
        for back in range(40, -1, -1):
            d = (date.today() - timedelta(days=back)).isoformat()
            days[d] = {}
            for sid, _ in stages:
                st = {"open": random.randint(5, 90), "won": random.randint(0, 20), "lost": random.randint(0, 5),
                      "abandoned": random.randint(0, 5)}
                vals = {f"value_{k}": float(n * random.choice([0, 0, 250, 900])) for k, n in st.items()}
                days[d][sid] = dict(st, cards=sum(st.values()), value=sum(vals.values()), **vals)
            moves[d] = {"L1>B": random.randint(0, 4), "B>T": random.randint(0, 3), "B>N": random.randint(0, 1)}
            new[d] = random.randint(0, 6)
        with open(os.path.join(ROOT, cid, "pipeline_daily.json"), "w") as f:
            json.dump({"stages": [{"id": s, "name": nm} for s, nm in stages], "days": days, "moves": moves, "new": new}, f)
        with open(os.path.join(ROOT, cid, "problems.json"), "w") as f:
            json.dump({"no_details:9001": {"kind": "no_details", "text": "No phone and no email in Oryx: no contact or card in GHL until the clinic adds one",
                                           "first": "2026-11-10 09:12:00", "last": "2026-11-14 16:40:00", "count": 3,
                                           "patient": {"pat_num": 9001, "name": "Sample Patient"}},
                       "failed:od_apt:77": {"kind": "failed", "text": "od_apt 77: 422 Client Error: Unprocessable Entity for url: "
                                                                      "https://services.leadconnectorhq.com/contacts/",
                                            "about": {"job": "od_apt", "when": "2026-11-20 14:00", "contact": "SAMPLE1",
                                                      "said": "email must be an email"},
                                            "patient": {"pat_num": 9002, "name": "Sample Two"},
                                            "first": "2026-11-13 11:00:00", "last": "2026-11-13 11:01:00", "count": 1},
                       **sample_problems(cid)}, f)
        if cid != "aroma":     # aroma shows the "no heartbeat" state
            import time
            with open(os.path.join(ROOT, cid, "heartbeat.json"), "w") as f:
                json.dump({"at": time.time() - (0 if cid == "mississauga" else 30 * 60), "queued": 0}, f)


def sample_problems(cid):
    """Dec 23: one of each kind, so the Problems page can be looked at (problem_help.py writes the words)."""
    if cid == "mississauga":
        return {}
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("America/Toronto")).replace(tzinfo=None)
    soon, seen = (now + timedelta(days=1)).strftime("%Y-%m-%d 15:30"), datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    clinic = "ghl_appt x: Open Dental on the clinic's computer: "
    new = {"job": "ghl_appt", "new": True, "when": soon, "contact": "SAMPLE2"}

    def p(n):
        return {"name": f"Sample {n}", "detail": "(905) 555-0100 / sample@example.com"}
    return {"waiting:1": {"kind": "waiting", "text": "waits", "first": seen, "last": seen, "count": 4, "about": new, "patient": p("Three")},
            "failed:ghl_appt:2": {"kind": "failed", "text": clinic + "it can't be done as asked (patient 90 is archived in Open Dental)",
                                  "first": seen, "last": seen, "count": 1, "about": new, "patient": p("Four")},
            "failed:ghl_appt:3": {"kind": "failed", "text": clinic + "it can't be done as asked (the time is in the past or more than "
                                  "300 days ahead)", "first": seen, "last": seen, "count": 1, "about": new, "patient": p("Five")},
            "failed:ghl_opp:4": {"kind": "failed", "text": "ghl_opp 4: 401 Client Error: Unauthorized for url: "
                                 "https://services.leadconnectorhq.com/opportunities/4", "first": seen, "last": seen, "count": 1,
                                 "about": {"job": "ghl_opp", "when": soon}, "patient": p("Six")},
            "move_stuck:5": {"kind": "move_stuck", "text": "stuck", "first": seen, "last": seen, "count": 1, "patient": p("Seven"),
                             "about": {"frm": "Wed Jan 13, 9:00 AM", "to": "Wed Jan 13, 11:00 AM"}},
            "waited_taken:6": {"kind": "waited_taken", "text": "taken", "first": seen, "last": seen, "count": 1, "about": new,
                               "patient": p("Eight")},
            "double_booked:7": {"kind": "double_booked", "text": "shares", "first": seen, "last": seen, "count": 1,
                                "about": {"when": soon}, "patient": p("Nine")}}


def sample_form(app):
    """Dec 8: the booking form as patients see it, on this computer: the real scheduler_widget.js, with made-up times
    for the next days. Booking only pretends (nothing is saved, nothing is sent)."""
    from datetime import date, timedelta
    from flask import Response, jsonify
    logo = ("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 60'><rect width='100' height='60' "
            "fill='%231a2533'/><path d='M20 48 L50 12 L80 48 Z' fill='%2378c4ef'/></svg>")
    cfg = {"clinic": {"name": "Sample Dental", "phone": "(905) 555-0123", "address": "320 Niagara St, Welland, ON", "logo": logo},
           "title": "Emergency", "colors": {"main": "#1f3a68"}, "step": 30,
           "types": [{"id": "emergency", "name": "Dental Emergency", "minutes": 60, "icon": "tooth"},
                     {"id": "cleaning", "name": "Cleaning", "minutes": 30, "icon": "tooth"}]}
    page = ("<!doctype html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>Book an appointment</title></head><body style='margin:0;background:#eef1f5'>"
            "<div id='od-scheduler' data-standalone></div><script src='/sample-form/scheduler/widget.js'></script></body></html>")

    def days():
        t = date.today()
        return {(t + timedelta(days=d)).isoformat(): ([] if (t + timedelta(days=d)).weekday() >= 5 else
                ["09:30", "10:00", "10:30", "11:00", "11:30", "12:00", "14:00", "14:30", "15:00", "15:30"])
                for d in range(1, 61)}

    app.add_url_rule("/sample-form/", "sample_form", lambda: Response(page, mimetype="text/html"))
    app.add_url_rule("/sample-form/scheduler/widget.js", "sample_widget", lambda: Response(
        open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8").read(), mimetype="application/javascript"))
    app.add_url_rule("/sample-form/scheduler/config", "sample_config", lambda: jsonify(cfg))
    app.add_url_rule("/sample-form/scheduler/availability", "sample_times", lambda: jsonify(version=1, days=days()))
    app.add_url_rule("/sample-form/scheduler/version", "sample_version", lambda: jsonify(version=1))
    app.add_url_rule("/sample-form/scheduler/book_many", "sample_book", lambda: jsonify(ok=True), methods=["POST"])


def main():
    clinics.PROBE = probe
    sample_data()
    store.add_user(DEMO_EMAIL, "profound_admin")
    users = json.load(open(os.path.join(ROOT, "dashboard", "users.json")))
    users[DEMO_EMAIL].update(hash=generate_password_hash(DEMO_PASSWORD), must_change=False)
    json.dump(users, open(os.path.join(ROOT, "dashboard", "users.json"), "w"))
    store.add_user("staff@profound.local", "profound_staff")
    import clinic_registry
    clinic_registry.add("ox900001", ADDED["ox900001"][0], "oryx", {"ORYX_OFFICE": "sample-office"},
                        {"ORYX_USERNAME": "sample@profound.local", "ORYX_PASSWORD": "sample-pass-123"}, DEMO_EMAIL)
    clinic_registry.add("bk900001", ADDED["bk900001"][0], "ghl_only", {}, {}, DEMO_EMAIL)
    clinic_registry.update_settings("ox900001", {"CFG_SCHEDULER_HOURS": json.dumps({str(d): [["09:00", "17:00"]] for d in range(5)}),
                                                 "CFG_SCHEDULER_BREAKS": json.dumps({"0": [["12:00", "13:00"]]})})
    clinic_registry.merge_into(os.environ)
    url = "http://127.0.0.1:8765/dashboard"
    print("\n  Dashboard (sample data only):  " + url)
    print(f"  Sign in:  {DEMO_EMAIL}  /  {DEMO_PASSWORD}")
    print("  The Setup page (with Online booking): open 'Sample Oryx clinic (Setup)' or 'Sample booking-only clinic (Setup)'")
    print("  Stop:     Ctrl+C\n")
    in_docker = os.environ.get("DASHBOARD_IN_DOCKER") == "1"   # docker-dashboard.cmd: open it there in your browser
    if not in_docker:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    # In Docker it listens on the container's own network, which docker-dashboard.cmd connects to YOUR computer only
    # (127.0.0.1:8765); run directly, it stays on 127.0.0.1 as before.
    app = create_app()
    sample_form(app)
    print("  The booking form (sample times, nothing is booked):  http://127.0.0.1:8765/sample-form/\n")
    app.run(host="0.0.0.0" if in_docker else "127.0.0.1", port=8765, debug=False)


if __name__ == "__main__":
    main()
