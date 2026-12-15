"""The Profound Agent reading Open Dental's database (agent/od_db.py), read-only, so reads keep working when Open
Dental's API Service can't answer. A stand-in Open Dental database (SQLite, no server needed).
Run: python test_agent_database.py            (MYSQL=1 runs the same checks on a local MariaDB/MySQL instead)
"""
import io
import json
import os
import sqlite3
import sys
import threading
import time
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "agent"))
import requests  # noqa: E402
import od_db  # noqa: E402
import profound_agent as pa  # noqa: E402

failed = 0
NOW = datetime.now().replace(microsecond=0)
TODAY = NOW.date()


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


SCHEMA = [
    "CREATE TABLE appointment (AptNum INTEGER PRIMARY KEY, PatNum INT, AptStatus INT, Pattern VARCHAR(255), "
    "Confirmed INT, TimeLocked INT, Op INT, Note TEXT, ProvNum INT, ProvHyg INT, AptDateTime DATETIME, "
    "IsNewPatient INT, ProcDescript VARCHAR(255), ClinicNum INT, IsHygiene INT, DateTStamp DATETIME, Priority INT, "
    "ColorOverride INT, SecDateTEntry DATETIME, UnschedStatus INT)",
    "CREATE TABLE definition (DefNum INTEGER PRIMARY KEY, Category INT, ItemOrder INT, ItemName VARCHAR(255), "
    "ItemValue VARCHAR(255), IsHidden INT)",
    "CREATE TABLE provider (ProvNum INTEGER PRIMARY KEY, Abbr VARCHAR(255), FName VARCHAR(255), LName VARCHAR(255), "
    "ItemOrder INT, IsHidden INT, ProvStatus INT, ProvColor INT, SigOnFile INT)",
    "CREATE TABLE patient (PatNum INTEGER PRIMARY KEY, LName VARCHAR(100), FName VARCHAR(100), PatStatus INT, "
    "Gender INT, Birthdate DATE, HmPhone VARCHAR(30), WkPhone VARCHAR(30), WirelessPhone VARCHAR(30), "
    "Email VARCHAR(100), SSN VARCHAR(20), DateTStamp DATETIME, SecDateEntry DATE, DateFirstVisit DATE, "
    "BillingType INT, PriProv INT, SecProv INT, ClinicNum INT, SiteNum INT, Position INT, PreferContactMethod INT, "
    "TxtMsgOk INT, Premed INT)",
    "CREATE TABLE procedurecode (CodeNum INTEGER PRIMARY KEY, ProcCode VARCHAR(15), Descript VARCHAR(255))",
    "CREATE TABLE procedurelog (ProcNum INTEGER PRIMARY KEY, PatNum INT, AptNum INT, PlannedAptNum INT, CodeNum INT, "
    "ProcStatus INT, ProcDate DATE, ProcFee DECIMAL(10,2), UnitQty INT, BaseUnits INT, ProvNum INT, ClinicNum INT, "
    "DateTStamp DATETIME, Dx INT, Priority INT, PlaceService INT, HideGraphics INT)",
    "CREATE TABLE payment (PayNum INTEGER PRIMARY KEY, PatNum INT, PayDate DATE, PayAmt DECIMAL(10,2))",
    "CREATE TABLE operatory (OperatoryNum INTEGER PRIMARY KEY, OpName VARCHAR(255), Abbrev VARCHAR(255), "
    "ItemOrder INT, IsHidden INT, ProvDentist INT, ProvHygienist INT, IsHygiene INT, OperatoryType INT)",
    "CREATE TABLE clinic (ClinicNum INTEGER PRIMARY KEY, Abbr VARCHAR(255))",
    "CREATE TABLE site (SiteNum INTEGER PRIMARY KEY, Description VARCHAR(255))",
    "CREATE TABLE referral (ReferralNum INTEGER PRIMARY KEY, LName VARCHAR(100), FName VARCHAR(100), IsDoctor INT)",
    "CREATE TABLE refattach (RefAttachNum INTEGER PRIMARY KEY, ReferralNum INT, PatNum INT, ItemOrder INT, "
    "RefType INT)",
    "CREATE TABLE schedule (ScheduleNum INTEGER PRIMARY KEY, SchedDate DATE, StartTime TIME, StopTime TIME, "
    "SchedType INT, ProvNum INT)",
]


def ts(minutes_ago=0):
    return (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S")


def at(day, hm):
    return f"{TODAY + timedelta(days=day)} {hm}:00"


def fill(cur, ph):
    def ins(table, **row):
        cur.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join([ph] * len(row))})",
                    tuple(row.values()))
    ins("definition", DefNum=19, Category=2, ItemOrder=0, ItemName="Unconfirmed", ItemValue="", IsHidden=0)
    ins("definition", DefNum=22, Category=2, ItemOrder=2, ItemName="Arrived", ItemValue="", IsHidden=0)
    ins("definition", DefNum=50, Category=1, ItemOrder=0, ItemName="Other list", ItemValue="", IsHidden=0)
    ins("definition", DefNum=60, Category=4, ItemOrder=0, ItemName="Standard Account", ItemValue="", IsHidden=0)
    ins("definition", DefNum=70, Category=1, ItemOrder=0, ItemName="Patient asked", ItemValue="", IsHidden=0)
    ins("provider", ProvNum=1, Abbr="DOC1", FName="Ann", LName="Lee", ItemOrder=0, IsHidden=0, ProvStatus=0,
        ProvColor=65280, SigOnFile=1)
    ins("provider", ProvNum=2, Abbr="HYG1", FName="Bo", LName="Ray", ItemOrder=1, IsHidden=0, ProvStatus=0,
        ProvColor=0, SigOnFile=0)
    for n, name in ((1, "Operatory 1"), (2, "Operatory 2"), (3, "Hygiene Op 1")):
        ins("operatory", OperatoryNum=n, OpName=name, Abbrev=f"OP{n}", ItemOrder=n, IsHidden=0, ProvDentist=1,
            ProvHygienist=2 if n == 3 else 0, IsHygiene=1 if n == 3 else 0)
    ins("patient", PatNum=22, LName="Franklin", FName="Micheal", PatStatus=0, Gender=0, Birthdate="1990-04-02",
        HmPhone="", WkPhone="", WirelessPhone="(416) 555-0100", Email="Micheal.F@example.com", SSN="123456789",
        DateTStamp=ts(60), SecDateEntry="2026-01-05", DateFirstVisit="2026-01-05", BillingType=60, PriProv=1,
        SecProv=0, ClinicNum=0, SiteNum=0, Position=1, PreferContactMethod=4, TxtMsgOk=1, Premed=0)
    ins("patient", PatNum=73, LName="Test", FName="Agent", PatStatus=0, Gender=1, Birthdate="0001-01-01",
        HmPhone="416-555-0177", WkPhone="", WirelessPhone="", Email="agent@test.com", SSN="",
        DateTStamp=ts(30), SecDateEntry="2026-12-14", DateFirstVisit="0001-01-01")
    ins("patient", PatNum=80, LName="Gone", FName="Deleted", PatStatus=4, Gender=2, Birthdate="0001-01-01",
        HmPhone="", WkPhone="", WirelessPhone="4165550100", Email="agent@test.com", SSN="",
        DateTStamp=ts(30), SecDateEntry="2026-12-01", DateFirstVisit="0001-01-01")
    ins("appointment", AptNum=104, PatNum=22, AptStatus=1, Pattern="//XXXX//", Confirmed=22, TimeLocked=0, Op=1,
        Note="", ProvNum=1, ProvHyg=0, AptDateTime=at(0, "10:00"), IsNewPatient=0, ProcDescript="Flo, Ex",
        ClinicNum=0, IsHygiene=0, DateTStamp=ts(90), Priority=0, ColorOverride=0, SecDateTEntry=ts(300))
    ins("appointment", AptNum=107, PatNum=73, AptStatus=1, Pattern="//XX//", Confirmed=19, TimeLocked=0, Op=2,
        Note="Booked online", ProvNum=1, ProvHyg=0, AptDateTime=at(1, "13:30"), IsNewPatient=1, ProcDescript="Ex",
        ClinicNum=0, IsHygiene=0, DateTStamp=ts(2), Priority=0, ColorOverride=16711680, SecDateTEntry=ts(2),
        UnschedStatus=70)
    ins("appointment", AptNum=105, PatNum=22, AptStatus=5, Pattern="//XX//", Confirmed=19, TimeLocked=0, Op=3,
        Note="", ProvNum=2, ProvHyg=2, AptDateTime=at(-3, "09:00"), IsNewPatient=0, ProcDescript="Pro",
        ClinicNum=0, IsHygiene=1, DateTStamp=ts(4000), Priority=0, ColorOverride=0, SecDateTEntry=ts(5000))
    for i in range(150):   # a busy day far ahead: paging
        ins("appointment", AptNum=1000 + i, PatNum=22, AptStatus=1, Pattern="//XX//", Confirmed=19, TimeLocked=0,
            Op=1, Note="", ProvNum=1, ProvHyg=0, AptDateTime=at(200, "08:00"), IsNewPatient=0, ProcDescript="",
            ClinicNum=0, IsHygiene=0, DateTStamp=ts(9000), Priority=0, ColorOverride=0, SecDateTEntry=ts(9000))
    ins("procedurecode", CodeNum=1, ProcCode="D0150", Descript="comprehensive oral evaluation")
    ins("procedurecode", CodeNum=2, ProcCode="D1110", Descript="prophylaxis - adult")
    ins("procedurelog", ProcNum=1, PatNum=73, AptNum=107, PlannedAptNum=0, CodeNum=1, ProcStatus=1,
        ProcDate=str(TODAY + timedelta(days=1)), ProcFee=95.0, UnitQty=1, BaseUnits=0, ProvNum=1, ClinicNum=0,
        DateTStamp=ts(2))
    ins("procedurelog", ProcNum=2, PatNum=22, AptNum=104, PlannedAptNum=0, CodeNum=2, ProcStatus=2,
        ProcDate=str(TODAY), ProcFee=120.5, UnitQty=1, BaseUnits=0, ProvNum=1, ClinicNum=0, DateTStamp=ts(60),
        PlaceService=0, HideGraphics=0)
    ins("procedurelog", ProcNum=3, PatNum=22, AptNum=104, PlannedAptNum=0, CodeNum=1, ProcStatus=6,
        ProcDate=str(TODAY), ProcFee=999, UnitQty=1, BaseUnits=0, ProvNum=1, ClinicNum=0, DateTStamp=ts(60))
    ins("payment", PayNum=1, PatNum=22, PayDate=str(TODAY), PayAmt=80.0)
    ins("payment", PayNum=2, PatNum=22, PayDate=str(TODAY), PayAmt=-10.0)
    ins("referral", ReferralNum=1, LName="Google", FName="", IsDoctor=0)
    ins("referral", ReferralNum=2, LName="Smith", FName="Dr", IsDoctor=1)
    ins("refattach", RefAttachNum=1, ReferralNum=1, PatNum=73, ItemOrder=0, RefType=1)
    ins("refattach", RefAttachNum=2, ReferralNum=2, PatNum=73, ItemOrder=1, RefType=1)
    for d in range(0, 10):
        ins("schedule", ScheduleNum=d + 1, SchedDate=str(TODAY + timedelta(days=d)), StartTime="08:00:00",
            StopTime="17:00:00", SchedType=1, ProvNum=1)
    ins("schedule", ScheduleNum=99, SchedDate=str(TODAY), StartTime="12:00:00", StopTime="13:00:00", SchedType=2,
        ProvNum=0)


# ── the stand-in database ──

if os.environ.get("MYSQL") == "1":
    import pymysql
    root = pymysql.connect(host="127.0.0.1", user="root", autocommit=True, unix_socket="/run/mysqld/mysqld.sock")
    c = root.cursor()
    c.execute("DROP DATABASE IF EXISTS od_agent_test")
    c.execute("CREATE DATABASE od_agent_test")
    c.execute("USE od_agent_test")
    for ddl in SCHEMA:
        c.execute(ddl)
    fill(c, "%s")
    c.execute("DROP USER IF EXISTS 'profound_ro'@'localhost'")
    c.execute("CREATE USER 'profound_ro'@'localhost' IDENTIFIED BY 'ro-test-pass'")
    c.execute("GRANT SELECT ON od_agent_test.* TO 'profound_ro'@'localhost'")

    def connect():
        return pymysql.connect(unix_socket="/run/mysqld/mysqld.sock", user="profound_ro", password="ro-test-pass",
                               database="od_agent_test")

    def write(sql, args=()):
        c.execute(sql, args)
    print("(on MariaDB/MySQL, as the read-only user)")
else:
    DB = sqlite3.connect(":memory:", check_same_thread=False)
    DB.create_function("NOW", 0, lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    DB.create_function("DATE_FORMAT", 2, lambda d, f: str(d)[:10])
    lock = threading.Lock()
    cur0 = DB.cursor()
    for ddl in SCHEMA:
        cur0.execute(ddl)
    fill(cur0, "?")
    DB.commit()

    class Cur:
        def __init__(self):
            self.c = DB.cursor()

        def execute(self, sql, args=None):
            # like PyMySQL: with arguments, %s are placeholders and %% is a %; without, the text is left alone
            if args is not None:
                sql = sql.replace("%s", "?").replace("%%", "%")
            with lock:
                self.c.execute(sql, tuple(args or ()))

        @property
        def description(self):
            return self.c.description

        def fetchall(self):
            return self.c.fetchall()

        def fetchone(self):
            return self.c.fetchone()

    class Con:
        def cursor(self):
            return Cur()

        def close(self):
            pass

    def connect():
        return Con()

    def write(sql, args=()):
        with lock:
            DB.execute(sql.replace("%s", "?"), tuple(args))
            DB.commit()

R = od_db.Reader(connect)

print("--- 1. appointments in Open Dental's API shape")
s, rows = R.answer("GET", "/appointments", {"dateStart": str(TODAY - timedelta(days=7)),
                                            "dateEnd": str(TODAY + timedelta(days=30)), "ClinicNum": 0, "Offset": 0})
by = {r["AptNum"]: r for r in rows}
check("the date range is inclusive and complete", s == 200 and set(by) == {104, 105, 107})
a = by[107]
check("statuses and names as the API gives them",
      a["AptStatus"] == "Scheduled" and by[105]["AptStatus"] == "Broken" and a["confirmed"] == "Unconfirmed"
      and by[104]["confirmed"] == "Arrived" and a["Confirmed"] == 19 and a["provAbbr"] == "DOC1")
check("dates as yyyy-MM-dd HH:mm:ss, true/false as words, colour as r,g,b",
      a["AptDateTime"] == at(1, "13:30") and a["IsNewPatient"] == "true" and a["TimeLocked"] == "false"
      and a["colorOverride"] == "255,0,0" and a["Priority"] == "Normal" and "serverDateTime" in a)
s, rows = R.answer("GET", "/appointments", {"PatNum": 73, "ClinicNum": 0, "Offset": 0})
check("by patient", [r["AptNum"] for r in rows] == [107])
s, rows = R.answer("GET", "/appointments", {"Op": 3, "Offset": 0})
check("by chair", [r["AptNum"] for r in rows] == [105])
s, rows = R.answer("GET", "/appointments", {"DateTStamp": ts(10)})
check("changed since (DateTStamp)", [r["AptNum"] for r in rows] == [107])
s, p1 = R.answer("GET", "/appointments", {"dateStart": str(TODAY + timedelta(days=200)),
                                          "dateEnd": str(TODAY + timedelta(days=200)), "Offset": 0})
s, p2 = R.answer("GET", "/appointments", {"dateStart": str(TODAY + timedelta(days=200)),
                                          "dateEnd": str(TODAY + timedelta(days=200)), "Offset": 100})
check("pages of 100, like the API", len(p1) == 100 and len(p2) == 50 and
      not {r["AptNum"] for r in p1} & {r["AptNum"] for r in p2})
s, one = R.answer("GET", "/appointments/107")
check("one appointment", s == 200 and one["AptNum"] == 107 and one["PatNum"] == 73)
s, none = R.answer("GET", "/appointments/999999")
check("a missing appointment answers 404 (the server reads that as deleted)", s == 404)

check("unschedStatus is the definition's name", a["unschedStatus"] == "Patient asked"
      and by[104]["unschedStatus"] == "")

print("--- 2. patients")
s, rows = R.answer("GET", "/patients", {"Email": "micheal.f@EXAMPLE.com"})
check("by email, not case-sensitive", [r["PatNum"] for r in rows] == [22])
s, rows = R.answer("GET", "/patients", {"Phone": "4165550100"})
check("by phone, whatever the formatting; a deleted patient never matches", [r["PatNum"] for r in rows] == [22])
s, rows = R.answer("GET", "/patients", {"Phone": "4165550177"})
check("the home phone counts too", [r["PatNum"] for r in rows] == [73])
s, p = R.answer("GET", "/patients/22")
check("one patient: words for status and gender", p["PatStatus"] == "Patient" and p["Gender"] == "Male"
      and p["Birthdate"] == "1990-04-02" and p["SecDateEntry"] == "2026-01-05")
check("Position, contact preference, TxtMsgOk, Premed and BillingType as the API words them",
      p["Position"] == "Married" and p["PreferContactMethod"] == "WirelessPh" and p["TxtMsgOk"] == "Yes"
      and p["Premed"] == "false" and p["BillingType"] == "Standard Account" and p["priProvAbbr"] == "DOC1"
      and p["secProvAbbr"] == "" and p["clinicAbbr"] == "" and p["siteDesc"] == "")
check("the SSN never leaves the clinic's computer", "SSN" not in p and all("SSN" not in r for r in rows))
s, rows = R.answer("GET", "/patients/Simple", {"Offset": 0})
check("the simple list (deleted ones left out)", sorted(r["PatNum"] for r in rows) == [22, 73])

print("--- 3. procedures, payments, lists")
s, rows = R.answer("GET", "/procedurelogs", {"AptNum": 104})
codes = {r["ProcNum"]: r for r in rows}
check("procedures of an appointment, with their code and status words",
      codes[2]["procCode"] == "D1110" and codes[2]["ProcStatus"] == "C" and codes[3]["ProcStatus"] == "D"
      and codes[2]["ProcFee"] == "120.50" and codes[2]["ProcDate"] == str(TODAY)
      and codes[2]["PlaceService"] == "Office" and codes[2]["HideGraphics"] == "false" and codes[2]["dxName"] == "")
s, rows = R.answer("GET", "/payments", {"PatNum": 22})
check("payments, refunds negative", sorted(float(r["PayAmt"]) for r in rows) == [-10.0, 80.0])
s, rows = R.answer("GET", "/operatories")
check("chairs", [r["OpName"] for r in rows] == ["Operatory 1", "Operatory 2", "Hygiene Op 1"]
      and rows[2]["IsHygiene"] == "true" and rows[0]["IsHidden"] == "false")
s, rows = R.answer("GET", "/providers")
check("providers (status word, colour r,g,b, true/false)", {r["Abbr"] for r in rows} == {"DOC1", "HYG1"}
      and rows[0]["ProvStatus"] == "Active" and rows[0]["provColor"] == "0,255,0" and rows[0]["SigOnFile"] == "true")
s, rows = R.answer("GET", "/definitions", {"Category": 2})
check("confirmation statuses only, with category and isHidden as the API names them",
      {r["ItemName"] for r in rows} == {"Unconfirmed", "Arrived"} and rows[0]["category"] == "ApptConfirmed"
      and rows[0]["isHidden"] == "false" and "IsHidden" not in rows[0])
s, none_ = R.answer("GET", "/referralattaches", {"PatNum": 22})
check("no patient source -> 404, as Open Dental's API answers", s == 404)
s, rows = R.answer("GET", "/referralattaches", {"PatNum": 73})
check("patient sources, RefType as a word", {r["RefType"] for r in rows} == {"RefFrom"} and len(rows) == 2)
s, rows = R.answer("GET", "/referrals")
check("the source list, IsDoctor as true/false", {r["LName"]: r["IsDoctor"] for r in rows} ==
      {"Google": "false", "Smith": "true"})
s, rows = R.answer("GET", "/schedules", {"dateStart": str(TODAY), "dateEnd": str(TODAY + timedelta(days=2)),
                                         "SchedType": "Provider", "Offset": 0})
check("provider schedules in a date range", len(rows) == 3 and rows[0]["StartTime"] == "08:00:00"
      and rows[0]["SchedType"] == "Provider")
s, rows = R.answer("PUT", "/queries/ShortQuery", {}, {"SqlCommand":
    "SELECT DATE_FORMAT(ProcDate,'%Y-%m-%d') AS ProdDay, COUNT(*) AS Procs, ROUND(SUM(ProcFee*(UnitQty+BaseUnits)),2) "
    f"AS Gross FROM procedurelog WHERE ProcStatus=2 AND ProcDate >= '{TODAY}' GROUP BY ProdDay ORDER BY ProdDay"})
check("the server's production report query", s == 200 and rows and rows[0]["ProdDay"] == str(TODAY)
      and float(rows[0]["Gross"]) == 120.5)

print("--- 4. what is never answered from the database")
for method, path, body in (("POST", "/appointments", {"PatNum": 1}), ("PUT", "/appointments/107", {}),
                           ("GET", "/claims", None), ("GET", "/procedurelogs", None),
                           ("PUT", "/queries/ShortQuery", {"SqlCommand": "DELETE FROM patient"}),
                           ("PUT", "/queries/ShortQuery", {"SqlCommand": "SELECT 1; DROP TABLE patient"})):
    try:
        R.answer(method, path, {}, body)
        check(f"{method} {path} {str(body)[:30]} -> the API Service", False)
    except od_db.Unsupported:
        check(f"{method} {path} {str(body)[:30]} -> the API Service", True)
try:
    R.answer("GET", "/patients", {"Birthdate": "1990-04-02"})
    check("a patient search the server never makes -> the API Service", False)
except od_db.Unsupported:
    check("a patient search the server never makes -> the API Service", True)

print("--- 5. the server's own Open Dental client, fed by the database (through the relay)")
import config  # noqa: E402
config.OPENDENTAL_DEVELOPER_KEY, config.OPENDENTAL_CUSTOMER_KEY = "DEV", "CUST"
config.OPENDENTAL_BASE_URL = "https://api.opendental.com/api/v1"
config.OPENDENTAL_ROUTE, config.AGENT_TOKEN = "agent", "tok"
from pms.opendental import relay  # noqa: E402
from pms.opendental.client import OpenDentalClient  # noqa: E402
relay._reset_for_tests()
stop = threading.Event()


def db_agent():
    while not stop.is_set():
        for job in relay.take_jobs(wait=1):
            try:
                st, data = R.answer(job["method"], job["path"], job["params"], job["json"])
                relay.give_results([{"id": job["id"], "status": st, "text": json.dumps(data), "headers": {}}])
            except od_db.Unsupported as e:
                relay.give_results([{"id": job["id"], "error": f"unsupported {e}"}])
th = threading.Thread(target=db_agent, daemon=True)
th.start()
od = OpenDentalClient()
appts = od.get_appointments(date_start=str(TODAY - timedelta(days=7)), date_end=str(TODAY + timedelta(days=30)))
check("get_appointments", {x["AptNum"] for x in appts} == {104, 105, 107})
check("find_patient_by_phone_or_email (same name + phone)",
      (od.find_patient_by_phone_or_email(phone="+1 416-555-0100", first_name="Micheal", last_name="Franklin")
       or {}).get("PatNum") == 22)
check("...a family member sharing the phone isn't taken for them",
      od.find_patient_by_phone_or_email(phone="4165550100", first_name="Sara", last_name="Franklin") is None)
check("get_procedures_for_appointment (deleted ones left out)",
      [x["ProcNum"] for x in od.get_procedures_for_appointment(104)] == [2])
check("patient_source_of (dentists aren't sources)", od.patient_source_of(73) == "Google")
check("patient_created_at", od.patient_created_at(73) == "2026-12-14")
check("get_payments", len(od.get_payments(22)) == 2)
check("get_operatories", len(od.get_operatories()) == 3)
check("confirmation_defnum (from the definitions list)", od.confirmation_defnum("Arrived") == 22)
check("production_by_day (the report query)", od.production_by_day(str(TODAY)) == {str(TODAY): {"count": 1,
                                                                                               "total": 120.5}})
try:
    od.get_appointment(999999)
    check("a deleted appointment raises 404 as with the API", False)
except requests.HTTPError as e:
    check("a deleted appointment raises 404 as with the API", e.response.status_code == 404)
import scheduler  # noqa: E402
rows = scheduler._schedule_rows(od, {"dateStart": str(TODAY), "dateEnd": str(TODAY + timedelta(days=9)),
                                     "SchedType": "Provider"}, str(TODAY), str(TODAY + timedelta(days=9)))
check("the booking form's provider hours (scheduler._schedule_rows)", len(rows) == 10)
stop.set()

print("--- 6. the agent: the database answers when the API Service can't")


class Api:
    """The API Service on the clinic's computer: up, down, or failing its key check."""
    def __init__(self):
        self.mode, self.calls, self.events = "up", [], []

    def request(self, method, url, params=None, json=None, headers=None, timeout=None):
        self.calls.append((method, url))
        if url.startswith("https://srv.test"):
            if "/opendental" in url:
                self.events.append((url, json))
            return R2(200, {"ok": True})
        if self.mode == "down":
            raise requests.ConnectionError("refused")
        if self.mode == "keycheck":
            return R2(401, {"message": "Unable to validate credentials."})
        if self.mode == "keycheck400":   # Dec 15: after a restart with Open Dental's servers blocked
            return R2(400, "Developer key could not be validated.")
        if self.mode == "bad400":
            return R2(400, "Invalid date format.")
        if method == "POST":
            return R2(201, {"AptNum": 500})
        return R2(200, [{"from": "api"}])

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)


class R2:
    def __init__(self, code, body):
        self.status_code, self._b, self.text = code, body, json.dumps(body)
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        return self._b


CFG = dict(pa.DEFAULTS, server="https://srv.test", clinic="demo", agent_token="T", developer_key="DEV",
           customer_key="CUST", _path="t")
api = Api()
ag = pa.Agent(dict(CFG), http=api)
ag.reader, ag.db_mode = R, "fallback"
job = {"id": "1", "method": "GET", "path": "/appointments/107", "params": {}, "json": None, "timeout": 30}
res = ag.run_job(job)
check("API Service up: the API answers (as today)", json.loads(res["text"]) == [{"from": "api"}])
api.mode = "down"
res = ag.run_job(dict(job, id="2"))
check("API Service down: the database answers the read", res["status"] == 200 and
      json.loads(res["text"])["AptNum"] == 107)
check("...and the next reads go to the database straight away for a while", ag.api_down_until > 0)
api.calls.clear()
ag.run_job(dict(job, id="3"))
check("...(no wait on the API Service)", not api.calls)
res = ag.run_job({"id": "4", "method": "POST", "path": "/appointments", "params": {}, "json": {"PatNum": 73},
                  "timeout": 30})
check("a booking is NEVER written another way: it fails as before (the server holds it)", "error" in res)
ag.api_down_until = 0
api.mode = "keycheck"
res = ag.run_job(dict(job, id="5"))
check("API Service failing its key check (401): the database answers the read", res["status"] == 200 and
      json.loads(res["text"])["AptNum"] == 107)
ag.api_down_until = 0
api.mode = "keycheck400"
res = ag.run_job(dict(job, id="5b"))
check("API Service answering 400 to every read after a restart (Dec 15): the database answers",
      res["status"] == 200 and json.loads(res["text"])["AptNum"] == 107)
check("...and the next reads go to the database straight away (its answer is about the keys)",
      ag.api_down_until > time.time())
res = ag.run_job({"id": "5c", "method": "POST", "path": "/appointments", "params": {}, "json": {"PatNum": 73},
                  "timeout": 30})
check("...a booking gets the API Service's own answer back (never written another way)",
      res.get("status") == 400 and "validated" in res.get("text", ""))
ag.api_down_until = 0
api.mode = "bad400"
res = ag.run_job(dict(job, id="5d"))
check("an ordinary 400 (not about keys): the database still answers that read",
      res["status"] == 200 and json.loads(res["text"])["AptNum"] == 107)
check("...but it doesn't switch every read to the database", ag.api_down_until == 0)
api.mode = "up"
ag.api_down_until = 0
ag.db_mode = "first"
api.calls.clear()
res = ag.run_job(dict(job, id="6"))
check("mode 'first': reads go to the database, not the API Service", not api.calls and
      json.loads(res["text"])["AptNum"] == 107)
res = ag.run_job({"id": "7", "method": "GET", "path": "/claims", "params": {}, "json": None, "timeout": 30})
check("...a read it doesn't know goes to the API Service", json.loads(res["text"]) == [{"from": "api"}])
ag.db_mode = "off"
api.calls.clear()
ag.run_job(dict(job, id="8"))
check("mode 'off': the database is never used", api.calls)

print("--- 7. the agent's change watcher reads the database (no API Service needed)")
api = Api()
api.mode = "down"
ag = pa.Agent(dict(CFG), http=api)
ag.reader, ag.db_mode = R, "fallback"
fresh = ag.changed_since()
check("first look: what changed in the last few minutes, read from the database", fresh == [107])
check("nothing new -> nothing", ag.changed_since() == [])
write("UPDATE appointment SET AptDateTime = %s, DateTStamp = %s WHERE AptNum = 104",
      (at(0, "11:00"), (datetime.now() + timedelta(seconds=3)).strftime("%Y-%m-%d %H:%M:%S")))
check("a move made in Open Dental is seen", ag.changed_since() == [104])
gone, moved = ag.deleted_since()
check("first scan only learns what's there", gone == [] and 104 in ag.known)
write("DELETE FROM appointment WHERE AptNum = 107")
write("UPDATE appointment SET AptDateTime = %s WHERE AptNum = 104", (at(400, "09:00"),))
gone, moved = ag.deleted_since()
check("a deletion is found, a move far ahead is a change", gone == [107] and moved == [104])
check("none of it needed the API Service", not [c for c in api.calls if "30223" in c[1]])

print("--- 8. check / compare")
check("the read-only test of the user's rights",
      od_db.read_only(["GRANT USAGE ON *.* TO `ro`@`localhost` IDENTIFIED BY PASSWORD '*ABC'",
                       "GRANT SELECT ON `opendental`.* TO `ro`@`localhost`"])
      and not od_db.read_only(["GRANT ALL PRIVILEGES ON *.* TO `root`@`localhost`"])
      and not od_db.read_only(["GRANT SELECT, INSERT ON `opendental`.* TO `x`@`localhost`"]))
notes = pa.compare_answers([{"AptNum": 1, "AptStatus": "Scheduled", "Note": "a"}],
                           [{"AptNum": 1, "AptStatus": "Scheduled", "Note": "a", "Extra": 1}])
check("compare: same answer (an extra field is harmless)", notes == ["only in the database's answer (harmless): Extra"])
notes = pa.compare_answers([{"AptNum": 1, "AptStatus": "Scheduled", "IsNewPatient": "true"}, {"AptNum": 2}],
                           [{"AptNum": 1, "AptStatus": "1"}])
check("compare: different values, missing fields and rows are named (never the values)",
      any("AptStatus (1)" in n for n in notes) and any("IsNewPatient" in n for n in notes)
      and any("rows differ" in n for n in notes) and not any("Scheduled" in n for n in notes))
notes = pa.compare_answers([{"ProcNum": 1, "AptNum": 9, "ProcFee": "10.00"}, {"ProcNum": 2, "AptNum": 9, "ProcFee": "20.00"}],
                           [{"ProcNum": 2, "AptNum": 9, "ProcFee": "20.00"}, {"ProcNum": 1, "AptNum": 9, "ProcFee": "10.00"}])
check("compare: rows sharing an AptNum are matched by their own ProcNum (no false difference)", notes == [])
check("compare: the SSN left out on purpose isn't reported", pa.compare_answers([{"PatNum": 1, "SSN": "x"}],
                                                                                [{"PatNum": 1}]) == [])
ag = pa.Agent(dict(CFG), http=Api())
ag.reader, ag.db_mode = R, "fallback"
ag.reader.grants = lambda: ["GRANT SELECT ON `opendental`.* TO `ro`@`localhost`"]
buf = io.StringIO()
with redirect_stdout(buf):
    pa.check(ag)
out = buf.getvalue()
check("check: says the database can be read, and that the user can only read",
      "database can be read" in out and "can only read" in out)
check("make_reader: no user -> no database (as before)", pa.make_reader(dict(CFG)) is None)
check("make_reader: with a user -> a reader", isinstance(pa.make_reader(dict(CFG, database={"user": "ro"})),
                                                        od_db.Reader))

print("--- 9. setup-database: makes a user that can ONLY read, and saves it")
import tempfile  # noqa: E402
said = []


class AdminCur:
    def execute(self, sql, args=None):
        said.append((sql, args))

    def fetchall(self):
        return [("appointment",)]


class AdminCon:
    def cursor(self):
        return AdminCur()

    def close(self):
        pass
tmpd = tempfile.mkdtemp()
path = os.path.join(tmpd, "agent.json")
cfg = dict(CFG, _path=path, database={"host": "127.0.0.1", "port": 3306, "name": "opendental", "user": "",
                                      "password": ""})
with open(path, "w") as f:
    json.dump({k: v for k, v in cfg.items() if k != "_path"}, f)
buf = io.StringIO()
with redirect_stdout(buf):
    ok = pa.setup_database(cfg, "root", "admin-secret", connect=lambda: AdminCon())
saved = json.load(open(path))
grants = [q for q, _a in said if q.startswith("GRANT")]
check("only SELECT is granted, on Open Dental's database, for both local addresses",
      ok and grants == ["GRANT SELECT ON `opendental`.* TO 'profound_ro'@'localhost'",
                        "GRANT SELECT ON `opendental`.* TO 'profound_ro'@'127.0.0.1'"])
check("the user and its long random password are saved in agent.json, reads on 'fallback'",
      saved["database"]["user"] == "profound_ro" and len(saved["database"]["password"]) >= 24
      and saved["database_reads"] == "fallback")
check("neither the administrator's password nor the new one is printed or saved as the admin's",
      "admin-secret" not in buf.getvalue() + json.dumps(saved) and saved["database"]["password"] not in buf.getvalue())
check("the new password goes to the database as a parameter, not inside the SQL text",
      all(saved["database"]["password"] not in q for q, _a in said))

print(f"\n{'AGENT DATABASE TESTS PASSED' if not failed else f'{failed} FAILED'}")
sys.exit(1 if failed else 0)
