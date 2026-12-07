"""Opening hours as Work · Exclude · Work (Dec 7).

Each day is shown as a first work period, the time excluded between (a lunch break), and a second work period:
    Monday   Work 09:00 – 12:00   Exclude 12:00 – 13:00   Work 13:00 – 17:00
It is saved exactly as before: the day's hours from the first period's start to the last period's end, and the time
between the two periods as the day's excluded hours. So nothing already saved changes, and the booking form reads
the same settings.

The page sends w1f_<d>, w1t_<d> (first period), ex_from_<d>, ex_to_<d> (excluded) and w2f_<d>, w2t_<d> (second
period). to_old_fields() turns them into the fields the savers already read (from_<d>, to_<d>, ex_from_<d>, ex_to_<d>);
a page without them (opened before this change) is read as before.
"""
import re

HM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def rows(start, end, ex):
    """What the page shows for a saved day: (first period, excluded, second period), each [from, to] or ["", ""].
    start/end: the day's hours; ex: its first excluded range or None."""
    if ex and start and end and start <= ex[0] < ex[1] <= end:
        return [start, ex[0]], [ex[0], ex[1]], [ex[1], end]
    return [start or "", end or ""], ["", ""], ["", ""]


def to_old_fields(form):
    """The posted form with each day's three ranges turned into from_/to_/ex_from_/ex_to_. Returns (form, error)."""
    if not any(k.startswith("w1f_") for k in form.keys()):
        return form, None                                 # an older page: read as it was
    out = form.copy()
    for d in range(7):
        if f"w1f_{d}" not in form:
            continue                                      # (a day following the Open Dental schedule)
        w1f, w1t, w2f, w2t, exf, ext = (str(form.get(f"{k}_{d}", "") or "").strip()
                                       for k in ("w1f", "w1t", "w2f", "w2t", "ex_from", "ex_to"))
        day = DAYS[d]
        if not form.get(f"open_{d}"):
            out.setlist(f"from_{d}", [w1f]), out.setlist(f"to_{d}", [w2t or w1t])
            out.setlist(f"ex_from_{d}", [""]), out.setlist(f"ex_to_{d}", [""])
            continue                                      # closed that day: nothing to check
        if bool(w2f) != bool(w2t):
            return form, f"{day}: give both times of the second work period (or neither)"
        if not w2f:                                       # one work period, maybe a time excluded inside it
            out.setlist(f"from_{d}", [w1f]), out.setlist(f"to_{d}", [w1t])
            continue
        for v in (w1f, w1t, w2f, w2t):
            if not HM.match(v):
                return form, f"{day}: the work periods must be times (hh:mm)"
        if not (w1f < w1t <= w2f < w2t):
            return form, f"{day}: the second work period must start after the first one ends"
        if (exf or ext) and [exf, ext] != [w1t, w2f]:
            return form, (f"{day}: the excluded time must be the time between the two work periods "
                          f"({w1t}–{w2f}), or left empty")
        out.setlist(f"from_{d}", [w1f]), out.setlist(f"to_{d}", [w2t])
        gap = [w1t, w2f] if w1t < w2f else ["", ""]
        out.setlist(f"ex_from_{d}", [gap[0]]), out.setlist(f"ex_to_{d}", [gap[1]])
    return out, None
