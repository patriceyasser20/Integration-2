"""
Reading Open Dental's database directly, with a READ-ONLY user, so the Profound Agent keeps working when Open
Dental's API Service can't (its key check needs Open Dental's servers every six hours).

Open Dental allows any third party to read its database ("as long as no writes are involved"). Writes are never done
here: bookings, moves and the like always go through the API Service.

Each supported read answers in the same shape as Open Dental's API (same field names; statuses as words like
"Scheduled"; dates as "yyyy-MM-dd HH:mm:ss"; true/false as "true"/"false"), so the server can't tell the difference.
A read this module doesn't know answers None, and the agent asks the API Service as before.

`ProfoundAgent.exe compare` puts both answers side by side on the clinic's real Open Dental and lists any field that
differs (names only, never patient data), so a difference is found before it matters.
"""
import datetime as _dt
import decimal
import re
from urllib.parse import parse_qsl, urlsplit

PAGE = 100

APT_STATUS = {0: "None", 1: "Scheduled", 2: "Complete", 3: "UnschedList", 4: "ASAP", 5: "Broken", 6: "Planned",
              7: "PtNote", 8: "PtNoteCompleted"}
APT_STATUS_NUM = {v.lower(): k for k, v in APT_STATUS.items()}
PROC_STATUS = {1: "TP", 2: "C", 3: "EC", 4: "EO", 5: "R", 6: "D", 7: "Cn", 8: "TPi"}
PAT_STATUS = {0: "Patient", 1: "NonPatient", 2: "Inactive", 3: "Archived", 4: "Deleted", 5: "Deceased",
              6: "Prospective"}
GENDER = {0: "Male", 1: "Female", 2: "Unknown", 3: "Other"}
SCHED_TYPE = {0: "Practice", 1: "Provider", 2: "Blockout", 3: "Employee", 4: "WebSchedASAP"}
SCHED_TYPE_NUM = {v.lower(): k for k, v in SCHED_TYPE.items()}
REF_TYPE = {0: "RefTo", 1: "RefFrom", 2: "RefCustom"}
PRIORITY = {0: "Normal", 1: "ASAP"}
PROV_STATUS = {0: "Active", 1: "Deleted"}
POSITION = {0: "Single", 1: "Married", 2: "Child", 3: "Widowed", 4: "Divorced"}
CONTACT_METHOD = {0: "None", 1: "DoNotContact", 2: "HmPhone", 3: "WkPhone", 4: "WirelessPh", 5: "Email",
                  6: "SeeNotes", 7: "Mail", 8: "TextMessage"}
YN = {0: "Unknown", 1: "Yes", 2: "No"}
PLACE_OF_SERVICE = {0: "Office", 1: "PatientsHome", 2: "InpatHospital", 3: "OutpatHospital", 4: "SkilledNursFac",
                    5: "CustodialCareFacility", 6: "OtherLocation", 7: "MobileUnit", 8: "School",
                    9: "MilitaryTreatFac", 10: "FederalHealthCenter", 11: "PublicHealthClinic",
                    12: "RuralHealthClinic", 13: "EmergencyRoomHospital", 14: "AmbulatorySurgicalCenter",
                    15: "TelehealthOutsideHome", 16: "TelehealthInHome", 17: "OutreachSiteOrStreet"}
DEF_CATEGORY = {2: "ApptConfirmed"}       # the only list the server reads (definitions?Category=2)


def _rgb(v):
    try:
        c = int(v) & 0xFFFFFF
        return f"{c >> 16 & 255},{c >> 8 & 255},{c & 255}"
    except (TypeError, ValueError):
        return "0,0,0"


def _enum(r, col, names):
    if isinstance(r.get(col), int):
        r[col] = names.get(r[col], r[col])

# Columns Open Dental's API shows as "true" / "false"
BOOL_COLUMNS = {"TimeLocked", "IsNewPatient", "IsHygiene", "IsMirrored", "IsHidden", "IsDoctor", "IsWebSched",
                "IsLocked", "IsPreferred", "IsTrustedDirect", "IsNotPerson", "IsInstructor",
                "IsCDAnet", "IsSecondary", "IsRadiology", "IsHygienist", "IsNewPatAppt", "SetPrompt",
                "IsCanadianLab", "IsDateProsthEst", "HideOnStatement", "SetProspective", "IsHiddenReport",
                "SigOnFile", "UsingTIN", "Premed", "HideGraphics", "IsNewPatAppt", "IsWebSchedNewPat"}
# Columns that never leave the clinic's computer through the agent
SECRET_COLUMNS = {"SSN", "Password", "PasswordHash", "WebPassword", "OnlinePassword"}


class Unsupported(Exception):
    """This read isn't answered from the database: ask the API Service."""


class NotFound(Exception):
    """Open Dental's API answers 404 here (for instance: a patient without any referral)."""


def _value(col, v):
    if isinstance(v, _dt.datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(v, _dt.date):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, _dt.timedelta):                     # MySQL TIME columns
        secs = int(v.total_seconds())
        return f"{secs // 3600:02d}:{secs % 3600 // 60:02d}:{secs % 60:02d}"
    if isinstance(v, decimal.Decimal):
        return f"{v:.2f}" if col in ("ProcFee", "PayAmt", "Discount", "InsEst", "EstBalance", "BalTotal") \
            else float(v)
    if isinstance(v, (bytes, bytearray)):
        return int.from_bytes(v, "little") if len(v) <= 8 else v.decode("utf-8", "replace")
    if col == "ProcFee" and isinstance(v, (int, float)) and not isinstance(v, bool):
        return f"{v:.2f}"                                # Open Dental keeps it as a DOUBLE; the API says "95.00"
    if col in BOOL_COLUMNS and isinstance(v, int):
        return "true" if v else "false"
    return v


def _row(row, now):
    out = {"serverDateTime": now}
    for k, v in row.items():
        if k in SECRET_COLUMNS:
            continue
        out[k] = _value(k, v)
    return out


def _int(v, name):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        raise Unsupported(f"{name} is not a number")


def _date(v, name):
    v = str(v or "").strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
        raise Unsupported(f"{name} is not a date")
    return v


def _stamp(v, name):
    v = str(v or "").strip().replace("T", " ")[:19]
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", v):
        raise Unsupported(f"{name} is not a date and time")
    return v


def _offset(params):
    try:
        return max(0, int(params.get("Offset") or 0))
    except (TypeError, ValueError):
        return 0


def digits(phone):
    d = "".join(ch for ch in str(phone or "") if ch.isdigit())
    return d[-10:] if len(d) > 10 else d


def same_phone(want, stored):
    """The searched digits and a stored phone are the same number: one ends with the other (at least 7 digits),
    so "4165550100" matches "(416) 555-0100" and "+1 416 555 0100"."""
    a, b = digits(want), digits(stored)
    if len(a) < 7 or len(b) < 7:
        return False
    return a.endswith(b) or b.endswith(a)


class Reader:
    """`connect` returns a DB-API connection (PyMySQL in the agent; a test database in the tests)."""

    def __init__(self, connect):
        self._connect = connect

    def _query(self, sql, args=()):
        con = self._connect()
        try:
            cur = con.cursor()
            # no arguments: None, so the driver leaves "%" in the query alone (DATE_FORMAT(..., '%Y-%m-%d'))
            cur.execute(sql, tuple(args) if args else None)
            cols = [c[0] for c in cur.description]
            rows = [dict(zip(cols, r)) for r in cur.fetchall()]
            cur.execute("SELECT NOW()")
            now = _value("", cur.fetchone()[0])
            return rows, now
        finally:
            con.close()

    # ── the entry point ──

    def answer(self, method, path, params=None, body=None):
        """(status, json) for a read this module knows, else raises Unsupported."""
        parts = urlsplit(str(path))
        p = dict(params or {})
        p.update(dict(parse_qsl(parts.query)))
        route = parts.path.rstrip("/")
        method = str(method).upper()
        if method == "PUT" and route == "/queries/ShortQuery":
            return self.short_query((body or {}).get("SqlCommand"), p)
        if method != "GET":
            raise Unsupported("only reads")
        m = re.fullmatch(r"/(appointments|patients|operatories|providers|definitions|procedurelogs|payments|"
                         r"referrals|referralattaches|schedules)(?:/(\d+|Simple))?", route)
        if not m:
            raise Unsupported(route)
        kind, one = m.group(1), m.group(2)
        if one and one.isdigit():
            return self.single(kind, int(one))
        if one == "Simple":
            if kind != "patients":
                raise Unsupported(route)
            return 200, self.patients_simple(p)
        try:
            return 200, getattr(self, kind)(p)
        except NotFound as e:
            return 404, {"message": str(e)}

    # ── appointments ──

    APPT_SQL = ("SELECT a.*, d.ItemName AS confirmed, pr.Abbr AS provAbbr, du.ItemName AS unschedStatus "
                "FROM appointment a LEFT JOIN definition d ON d.DefNum = a.Confirmed "
                "LEFT JOIN provider pr ON pr.ProvNum = a.ProvNum LEFT JOIN definition du ON du.DefNum = a.UnschedStatus")

    @staticmethod
    def _appt(r):
        r["AptStatus"] = APT_STATUS.get(r.get("AptStatus"), r.get("AptStatus"))
        if "Priority" in r and isinstance(r["Priority"], int):
            r["Priority"] = PRIORITY.get(r["Priority"], r["Priority"])
        r["confirmed"] = r.get("confirmed") or ""
        r["provAbbr"] = r.get("provAbbr") or ""
        r["unschedStatus"] = r.get("unschedStatus") or ""
        if "ColorOverride" in r:
            r["colorOverride"] = _rgb(r.pop("ColorOverride"))
        return r

    def appointments(self, p):
        where, args = [], []
        if p.get("PatNum") not in (None, ""):
            where.append("a.PatNum = %s")
            args.append(_int(p["PatNum"], "PatNum"))
        if p.get("Op") not in (None, ""):
            where.append("a.Op = %s")
            args.append(_int(p["Op"], "Op"))
        if p.get("ClinicNum") not in (None, ""):
            where.append("a.ClinicNum = %s")
            args.append(_int(p["ClinicNum"], "ClinicNum"))
        if p.get("AptStatus") not in (None, ""):
            st = APT_STATUS_NUM.get(str(p["AptStatus"]).lower())
            if st is None:
                raise Unsupported("AptStatus")
            where.append("a.AptStatus = %s")
            args.append(st)
        day = p.get("date")
        start, end = (day, day) if day else (p.get("dateStart"), p.get("dateEnd"))
        if start:
            where.append("a.AptDateTime >= %s")
            args.append(_date(start, "dateStart") + " 00:00:00")
        if end:
            where.append("a.AptDateTime <= %s")
            args.append(_date(end, "dateEnd") + " 23:59:59")
        if p.get("DateTStamp"):
            where.append("a.DateTStamp > %s")
            args.append(_stamp(p["DateTStamp"], "DateTStamp"))
        sql = self.APPT_SQL + (" WHERE " + " AND ".join(where) if where else "") + \
            f" ORDER BY a.AptNum LIMIT {PAGE} OFFSET {_offset(p)}"
        rows, now = self._query(sql, tuple(args))
        return [self._appt(_row(r, now)) for r in rows]

    # ── patients ──

    def patients(self, p):
        """GET /patients?Email= / ?Phone= (what the server asks). Other searches: the API Service."""
        allowed = {"Email", "Phone", "LName", "FName", "Offset"}
        if set(k for k, v in p.items() if v not in (None, "")) - allowed:
            raise Unsupported("patient search")
        where, args = ["p.PatStatus <> 4"], []
        if p.get("Email"):
            where.append("p.Email LIKE %s")
            args.append("%" + str(p["Email"]).strip() + "%")
        for k in ("LName", "FName"):
            if p.get(k):
                where.append(f"p.{k} LIKE %s")
                args.append("%" + str(p[k]).strip() + "%")
        want = digits(p.get("Phone"))
        if p.get("Phone") is not None and not want:
            return []
        if want:
            tail = want[-4:]
            where.append("(p.HmPhone LIKE %s OR p.WkPhone LIKE %s OR p.WirelessPhone LIKE %s)")
            args += ["%" + tail + "%"] * 3
        rows, now = self._query(self.PAT_SQL + " WHERE " + " AND ".join(where) +
                                " ORDER BY p.PatNum LIMIT 1000", tuple(args))
        if want:
            rows = [r for r in rows if any(same_phone(want, r.get(k)) for k in ("HmPhone", "WkPhone", "WirelessPhone"))]
        off = _offset(p)
        return [self._patient(_row(r, now)) for r in rows[off:off + PAGE]]

    PAT_SQL = ("SELECT p.*, bt.ItemName AS billingTypeName, pp.Abbr AS priProvAbbr, sp.Abbr AS secProvAbbr, "
               "cl.Abbr AS clinicAbbr, st.Description AS siteDesc FROM patient p "
               "LEFT JOIN definition bt ON bt.DefNum = p.BillingType LEFT JOIN provider pp ON pp.ProvNum = p.PriProv "
               "LEFT JOIN provider sp ON sp.ProvNum = p.SecProv LEFT JOIN clinic cl ON cl.ClinicNum = p.ClinicNum "
               "LEFT JOIN site st ON st.SiteNum = p.SiteNum")

    @staticmethod
    def _patient(r):
        _enum(r, "PatStatus", PAT_STATUS)
        _enum(r, "Gender", GENDER)
        _enum(r, "Position", POSITION)
        for col in ("PreferConfirmMethod", "PreferContactMethod", "PreferRecallMethod"):
            _enum(r, col, CONTACT_METHOD)
        _enum(r, "TxtMsgOk", YN)
        name = r.pop("billingTypeName", None)
        if "BillingType" in r and name is not None:
            r["BillingType"] = name
        for k in ("priProvAbbr", "secProvAbbr", "clinicAbbr", "siteDesc"):
            r[k] = r.get(k) or ""
        return r

    def patients_simple(self, p):
        where, args = ["PatStatus <> 4"], []
        if p.get("DateTStamp"):
            where.append("DateTStamp > %s")
            args.append(_stamp(p["DateTStamp"], "DateTStamp"))
        where = ["p." + w for w in where]
        rows, now = self._query(self.PAT_SQL + " WHERE " + " AND ".join(where) +
                                f" ORDER BY p.PatNum LIMIT {PAGE} OFFSET {_offset(p)}", tuple(args))
        return [self._patient(_row(r, now)) for r in rows]

    # ── procedures, payments ──

    PROC_SQL = ("SELECT pl.*, pc.ProcCode AS procCode, pc.Descript AS descript, pr.Abbr AS provAbbr, "
                "dx.ItemName AS dxName, pri.ItemName AS priority "
                "FROM procedurelog pl LEFT JOIN procedurecode pc ON pc.CodeNum = pl.CodeNum "
                "LEFT JOIN provider pr ON pr.ProvNum = pl.ProvNum LEFT JOIN definition dx ON dx.DefNum = pl.Dx "
                "LEFT JOIN definition pri ON pri.DefNum = pl.Priority")

    @staticmethod
    def _proc(r):
        if isinstance(r.get("ProcStatus"), int):
            r["ProcStatus"] = PROC_STATUS.get(r["ProcStatus"], r["ProcStatus"])
        r["procCode"] = r.get("procCode") or ""
        r["descript"] = r.get("descript") or ""
        r["provAbbr"] = r.get("provAbbr") or ""
        r["dxName"] = r.get("dxName") or ""
        r["priority"] = r.get("priority") or ""
        _enum(r, "PlaceService", PLACE_OF_SERVICE)
        return r

    def procedurelogs(self, p):
        where, args = [], []
        for k in ("PatNum", "AptNum", "PlannedAptNum", "CodeNum", "ClinicNum"):
            if p.get(k) not in (None, ""):
                where.append(f"pl.{k} = %s")
                args.append(_int(p[k], k))
        if p.get("ProcDate"):
            where.append("pl.ProcDate = %s")
            args.append(_date(p["ProcDate"], "ProcDate"))
        if p.get("ProcStatus"):
            num = {v.lower(): k for k, v in PROC_STATUS.items()}.get(str(p["ProcStatus"]).lower())
            if num is None:
                raise Unsupported("ProcStatus")
            where.append("pl.ProcStatus = %s")
            args.append(num)
        if p.get("DateTStamp"):
            where.append("pl.DateTStamp >= %s")
            args.append(_stamp(p["DateTStamp"], "DateTStamp"))
        if not where:
            raise Unsupported("every procedure")
        rows, now = self._query(self.PROC_SQL + " WHERE " + " AND ".join(where) +
                                f" ORDER BY pl.ProcNum LIMIT {PAGE} OFFSET {_offset(p)}", tuple(args))
        return [self._proc(_row(r, now)) for r in rows]

    def payments(self, p):
        if p.get("PatNum") in (None, ""):
            raise Unsupported("every payment")
        rows, now = self._query("SELECT * FROM payment WHERE PatNum = %s ORDER BY PayNum "
                                f"LIMIT {PAGE} OFFSET {_offset(p)}", (_int(p["PatNum"], "PatNum"),))
        return [_row(r, now) for r in rows]

    # ── lists ──

    def operatories(self, p):
        try:
            rows, now = self._query("SELECT o.*, d.ItemName AS operatoryType FROM operatory o "
                                    "LEFT JOIN definition d ON d.DefNum = o.OperatoryType "
                                    "ORDER BY o.ItemOrder, o.OperatoryNum")
        except Exception:      # an older Open Dental without operatory types: the chairs still matter
            rows, now = self._query("SELECT * FROM operatory ORDER BY ItemOrder, OperatoryNum")
        out = []
        for r in rows:
            r = _row(r, now)
            r["operatoryType"] = r.get("operatoryType") or ""
            out.append(r)
        return out

    def providers(self, p):
        rows, now = self._query("SELECT * FROM provider ORDER BY ItemOrder, ProvNum")
        out = []
        for r in rows:
            r = _row(r, now)
            _enum(r, "ProvStatus", PROV_STATUS)
            if "ProvColor" in r:
                r["provColor"] = _rgb(r.pop("ProvColor"))
            out.append(r)
        return out

    def definitions(self, p):
        where, args = [], []
        if p.get("Category") not in (None, ""):
            where.append("Category = %s")
            args.append(_int(p["Category"], "Category"))
        rows, now = self._query("SELECT * FROM definition" + (" WHERE " + " AND ".join(where) if where else "") +
                                " ORDER BY Category, ItemOrder, DefNum", tuple(args))
        out = []
        for r in rows:
            r = _row(r, now)
            if "IsHidden" in r:
                r["isHidden"] = r.pop("IsHidden")
            if r.get("Category") in DEF_CATEGORY:
                r["category"] = DEF_CATEGORY[r["Category"]]
            out.append(r)
        return out

    def referrals(self, p):
        rows, now = self._query("SELECT * FROM referral ORDER BY ReferralNum "
                                f"LIMIT {PAGE * 50} OFFSET {_offset(p)}")
        return [_row(r, now) for r in rows]

    def referralattaches(self, p):
        if p.get("PatNum") in (None, ""):
            raise Unsupported("every referral attach")
        rows, now = self._query("SELECT * FROM refattach WHERE PatNum = %s ORDER BY ItemOrder, RefAttachNum",
                                (_int(p["PatNum"], "PatNum"),))
        if not rows:
            raise NotFound("RefAttaches not found.")     # Open Dental's API answers 404 when there are none
        out = []
        for r in rows:
            r = _row(r, now)
            if isinstance(r.get("RefType"), int):
                r["RefType"] = REF_TYPE.get(r["RefType"], r["RefType"])
            out.append(r)
        return out

    def schedules(self, p):
        where, args = [], []
        day = p.get("date")
        start, end = (day, day) if day else (p.get("dateStart"), p.get("dateEnd"))
        if not start and not end:
            today = _dt.date.today().isoformat()
            start = end = today                          # Open Dental's default: today
        if start:
            where.append("SchedDate >= %s")
            args.append(_date(start, "dateStart"))
        if end:
            where.append("SchedDate <= %s")
            args.append(_date(end, "dateEnd"))
        if p.get("SchedType"):
            st = SCHED_TYPE_NUM.get(str(p["SchedType"]).lower())
            if st is None:
                raise Unsupported("SchedType")
            where.append("SchedType = %s")
            args.append(st)
        if p.get("ProvNum") not in (None, ""):
            where.append("ProvNum = %s")
            args.append(_int(p["ProvNum"], "ProvNum"))
        rows, now = self._query("SELECT * FROM schedule WHERE " + " AND ".join(where) +
                                f" ORDER BY SchedDate, StartTime, ScheduleNum LIMIT {PAGE} OFFSET {_offset(p)}",
                                tuple(args))
        out = []
        for r in rows:
            r = _row(r, now)
            if isinstance(r.get("SchedType"), int):
                r["SchedType"] = SCHED_TYPE.get(r["SchedType"], r["SchedType"])
            out.append(r)
        return out

    # ── single rows ──

    def single(self, kind, num):
        if kind == "appointments":
            rows, now = self._query(self.APPT_SQL + " WHERE a.AptNum = %s", (num,))
            conv = lambda r: self._appt(_row(r, now))  # noqa: E731
        elif kind == "patients":
            rows, now = self._query(self.PAT_SQL + " WHERE p.PatNum = %s", (num,))
            conv = lambda r: self._patient(_row(r, now))  # noqa: E731
        elif kind == "procedurelogs":
            rows, now = self._query(self.PROC_SQL + " WHERE pl.ProcNum = %s", (num,))
            conv = lambda r: self._proc(_row(r, now))  # noqa: E731
        else:
            raise Unsupported(kind)
        if not rows:
            return 404, {"message": f"{kind[:-1].capitalize()} not found."}
        return 200, conv(rows[0])

    # ── the server's own read-only report query (production) ──

    def short_query(self, sql, p):
        sql = str(sql or "").strip().rstrip(";")
        if not re.match(r"(?is)^\s*SELECT\b", sql) or ";" in sql:
            raise Unsupported("only a single SELECT")
        rows, now = self._query(f"SELECT * FROM ({sql}) q LIMIT {PAGE} OFFSET {_offset(p)}")
        return 200, [{k: _value(k, v) for k, v in r.items()} for r in rows]

    # ── for the agent's own change watcher ──

    def changed_since(self, since):
        """[(AptNum, DateTStamp text)] changed after `since`, and the database's own time now."""
        rows, now = self._query("SELECT AptNum, DateTStamp FROM appointment WHERE DateTStamp > %s "
                                "ORDER BY DateTStamp, AptNum LIMIT 5000", (_stamp(since, "since"),))
        return [(int(r["AptNum"]), _value("DateTStamp", r["DateTStamp"])) for r in rows], now

    def window(self, start, end):
        rows, _now = self._query("SELECT AptNum FROM appointment WHERE AptDateTime >= %s AND AptDateTime <= %s",
                                 (_date(start, "start") + " 00:00:00", _date(end, "end") + " 23:59:59"))
        return {int(r["AptNum"]) for r in rows}

    def exists(self, apt_num):
        rows, _now = self._query("SELECT AptNum FROM appointment WHERE AptNum = %s", (int(apt_num),))
        return bool(rows)

    def now(self):
        _rows, now = self._query("SELECT 1 AS x")
        return now

    def grants(self):
        con = self._connect()
        try:
            cur = con.cursor()
            cur.execute("SHOW GRANTS")
            return [str(r[0]) for r in cur.fetchall()]
        finally:
            con.close()


def read_only(grants):
    """True when the user can only read (SELECT, plus harmless USAGE / SHOW VIEW)."""
    text = " ".join(re.sub(r"(?i)IDENTIFIED\s+BY.*$", "", g) for g in grants).upper()
    for bad in ("ALL PRIVILEGES", "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "INDEX", "GRANT OPTION",
                "TRIGGER", "EXECUTE", "EVENT", "LOCK TABLES", "FILE", "SUPER", "PROCESS", "RELOAD", "SHUTDOWN"):
        if re.search(r"\b" + bad + r"\b", text):
            return False
    return "SELECT" in text
