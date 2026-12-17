"""Holidays a clinic closes on (Dec 17, Patrice: "closed dates: redesign it and add the default holidays").

A clinic keeps {"region": "CA-ON", "on": ["christmas", ...]} as SCHEDULER_HOLIDAYS: which holidays of its country (and
Canadian province) it is closed on. The dates are worked out for any year here, so nothing has to be typed again next
year. Weekend holidays move to the weekday they're observed on (US: Saturday -> Friday, Sunday -> Monday; Canada: the
next weekday that isn't already a holiday).

    holidays.listing("CA-ON", 2026)   -> [(key, name, date, on_by_default)]
    holidays.closed_on(day, setting)  -> True when that day is one of the clinic's holidays
"""
from datetime import date, timedelta

PROVINCES = [("AB", "Alberta"), ("BC", "British Columbia"), ("MB", "Manitoba"), ("NB", "New Brunswick"),
             ("NL", "Newfoundland and Labrador"), ("NS", "Nova Scotia"), ("ON", "Ontario"),
             ("PE", "Prince Edward Island"), ("QC", "Quebec"), ("SK", "Saskatchewan"), ("NT", "Northwest Territories"),
             ("NU", "Nunavut"), ("YT", "Yukon")]
REGIONS = [("US", "United States")] + [(f"CA-{p}", f"Canada · {n}") for p, n in PROVINCES]
DEFAULT_REGION = "CA-ON"


def _nth(year, month, weekday, n):
    """The n-th weekday (Mon=0) of the month; n=-1: the last one."""
    if n > 0:
        d = date(year, month, 1)
        d += timedelta(days=(weekday - d.weekday()) % 7)
        return d + timedelta(weeks=n - 1)
    d = date(year, month + 1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _easter(year):
    """Western Easter Sunday (Anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    day = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def _victoria(year):
    """The Monday before May 25."""
    d = date(year, 5, 24)
    return d - timedelta(days=d.weekday())


def _us(year):
    # (key, name, date, on by default): dental offices commonly close on the six big ones
    return [("new_year", "New Year's Day", date(year, 1, 1), True),
            ("mlk", "Martin Luther King Jr. Day", _nth(year, 1, 0, 3), False),
            ("presidents", "Presidents' Day", _nth(year, 2, 0, 3), False),
            ("memorial", "Memorial Day", _nth(year, 5, 0, -1), True),
            ("juneteenth", "Juneteenth", date(year, 6, 19), False),
            ("independence", "Independence Day", date(year, 7, 4), True),
            ("labor", "Labor Day", _nth(year, 9, 0, 1), True),
            ("columbus", "Columbus Day", _nth(year, 10, 0, 2), False),
            ("veterans", "Veterans Day", date(year, 11, 11), False),
            ("thanksgiving", "Thanksgiving", _nth(year, 11, 3, 4), True),
            ("black_friday", "Day after Thanksgiving", _nth(year, 11, 3, 4) + timedelta(days=1), False),
            ("christmas_eve", "Christmas Eve", date(year, 12, 24), False),
            ("christmas", "Christmas Day", date(year, 12, 25), True),
            ("new_years_eve", "New Year's Eve", date(year, 12, 31), False)]


def _ca(year, prov):
    easter = _easter(year)
    feb = _nth(year, 2, 0, 3)
    aug = _nth(year, 8, 0, 1)
    family = {"AB": "Family Day", "BC": "Family Day", "NB": "Family Day", "ON": "Family Day", "SK": "Family Day",
              "MB": "Louis Riel Day", "PE": "Islander Day", "NS": "Heritage Day"}
    civic = {"ON": "Civic Holiday", "BC": "British Columbia Day", "AB": "Heritage Day", "SK": "Saskatchewan Day",
             "NB": "New Brunswick Day", "MB": "Terry Fox Day", "NS": "Natal Day", "NT": "Civic Holiday",
             "NU": "Civic Holiday"}
    out = [("new_year", "New Year's Day", date(year, 1, 1), True)]
    if prov in family:
        out.append(("family", family[prov], feb, True))
    out.append(("good_friday", "Good Friday", easter - timedelta(days=2), True))
    out.append(("easter_monday", "Easter Monday", easter + timedelta(days=1), prov == "QC"))
    out.append(("victoria", "National Patriots' Day" if prov == "QC" else "Victoria Day", _victoria(year), True))
    if prov == "QC":
        out.append(("st_jean", "Saint-Jean-Baptiste Day", date(year, 6, 24), True))
    out.append(("canada", "Canada Day", date(year, 7, 1), True))
    if prov in civic:
        out.append(("civic", civic[prov], aug, True))
    out.append(("labour", "Labour Day", _nth(year, 9, 0, 1), True))
    out.append(("truth", "National Day for Truth and Reconciliation", date(year, 9, 30),
                prov in ("BC", "MB", "PE", "NT", "NU", "YT")))
    out.append(("thanksgiving", "Thanksgiving", _nth(year, 10, 0, 2), prov not in ("NB", "NS", "PE", "NL")))
    out.append(("remembrance", "Remembrance Day", date(year, 11, 11), prov not in ("ON", "QC", "MB", "NS")))
    out.append(("christmas_eve", "Christmas Eve", date(year, 12, 24), False))
    out.append(("christmas", "Christmas Day", date(year, 12, 25), True))
    out.append(("boxing", "Boxing Day", date(year, 12, 26), prov != "QC"))
    out.append(("new_years_eve", "New Year's Eve", date(year, 12, 31), False))
    return out


_FIXED_WEEKEND = {"new_year", "juneteenth", "independence", "veterans", "christmas", "canada", "boxing",
                  "remembrance", "truth", "st_jean"}   # dates that move when they fall on a weekend


def _observed(rows, us):
    out, taken = [], set()
    for key, name, d, on in rows:
        if key in _FIXED_WEEKEND and d.weekday() >= 5:
            if us:
                d = d - timedelta(days=1) if d.weekday() == 5 else d + timedelta(days=1)
            else:
                while d.weekday() >= 5 or d in taken:
                    d += timedelta(days=1)
        taken.add(d)
        out.append((key, name, d, on))
    return out


def norm_region(region):
    region = str(region or "").strip().upper()
    return region if region in dict(REGIONS) else DEFAULT_REGION


def listing(region, year):
    """[(key, name, date, on by default)] of the region's holidays in that year, by date."""
    region = norm_region(region)
    rows = _observed(_us(year), True) if region == "US" else _observed(_ca(year, region[3:]), False)
    return sorted(rows, key=lambda r: r[2])


def defaults(region):
    return [k for k, _n, _d, on in listing(region, date.today().year) if on]


def upcoming(region, today=None, days=366):
    """The region's holidays from today on, for about a year: [(key, name, date, on by default)], one per key."""
    today = today or date.today()
    seen, out = set(), []
    for y in (today.year, today.year + 1):
        for row in listing(region, y):
            if row[0] not in seen and today <= row[2] <= today + timedelta(days=days):
                seen.add(row[0])
                out.append(row)
    return out


def closed_on(day, setting):
    """True when day is one of the clinic's holidays. setting: {"region", "on": [keys]} (None / {}: none)."""
    if not isinstance(setting, dict) or not setting.get("on"):
        return False
    on = {str(k) for k in setting.get("on") or []}
    return any(k in on and d == day for k, _n, d, _o in listing(setting.get("region"), day.year))


def region_from(country, state):
    """A region from GHL's location (country "US" / "CA", state "Ontario" / "ON"); None when it can't tell."""
    country = str(country or "").strip().upper()
    if country in ("US", "USA", "UNITED STATES"):
        return "US"
    if country in ("CA", "CAN", "CANADA"):
        st = str(state or "").strip()
        for code, name in PROVINCES:
            if st.upper() == code or st.lower() == name.lower():
                return f"CA-{code}"
        return DEFAULT_REGION
    return None
