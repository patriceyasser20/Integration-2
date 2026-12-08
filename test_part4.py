"""Booking setup, part 4 (Dec 2):  python test_part4.py
The clinic's location (shown on the booking form), hours excluded from a day's opening hours, an uploaded logo instead
of a web address, and the Bookings tab as one table with a Status (upcoming, complete, cancelled)."""
import io
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_od_screen.py"), encoding="utf-8").read()
exec(src.split("before = {k: st()[k]")[0])          # an Open Dental clinic (od100001) on the dashboard, boss signed in
import booking_card  # noqa: E402
from dashboard import booking  # noqa: E402

HOURS = dict(c_name="Welland", step="30", notice="4", window="60", closed="",
             open_0="1", from_0="09:00", to_0="17:00", open_1="1", from_1="09:00", to_1="17:00")


def cfg(name):
    v = st().get("CFG_" + name)
    return json.loads(v) if v else None


# ── 1. location ──
r = save(base, **HOURS, c_address="  320 Niagara St,  Welland, ON  ")
assert r.status_code == 200 and 'class="saved"' in r.get_data(as_text=True), r.get_data(as_text=True)[-400:]
assert cfg("SCHEDULER_CLINIC")["address"] == "320 Niagara St, Welland, ON"
page = a.get(base).get_data(as_text=True)
assert 'name="c_address"' in page and 'value="320 Niagara St, Welland, ON"' in page
save(base, **HOURS, c_address="")
assert "address" not in cfg("SCHEDULER_CLINIC")
r = save(base, **HOURS, c_address="<script>x</script>")
assert 'class="saved"' not in r.get_data(as_text=True) and "address" not in cfg("SCHEDULER_CLINIC")
widget = open(os.path.join(HERE, "scheduler_widget.js"), encoding="utf-8").read()
assert "https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent(cl.address)" in widget and "esc(cl.address)" in widget
top = widget.split("var meta = [];")[1].split("</header>")[0]   # (Dec 8: the line under the clinic's name)
assert "cl.address" in top                                          # with the clinic's details at the top (Dec 2)
print("ok  location: saved with the clinic details, shown on the booking form with a map link; odd text refused")

# ── 2. hours excluded from a day ──
r = save(base, **HOURS, ex_from_0="12:00", ex_to_0="13:00")
assert 'class="saved"' in r.get_data(as_text=True) and cfg("SCHEDULER_BREAKS") == {"0": [["12:00", "13:00"]]}, cfg("SCHEDULER_BREAKS")
page = a.get(base).get_data(as_text=True)
assert 'name="ex_from_0" value="12:00"' in page and 'name="ex_to_0" value="13:00"' in page and 'name="ex_from_1" value=""' in page
for bad, says in [(dict(ex_from_0="13:00", ex_to_0="12:00"), "before"), (dict(ex_from_0="08:00", ex_to_0="09:30"), "inside"),
                  (dict(ex_from_0="12:00", ex_to_0=""), "both")]:
    r = save(base, **HOURS, **bad)
    assert 'class="saved"' not in r.get_data(as_text=True) and says in r.get_data(as_text=True), (bad, says)
    assert cfg("SCHEDULER_BREAKS") == {"0": [["12:00", "13:00"]]}
clinic_registry.update_settings("od100001", {"CFG_SCHEDULER_BREAKS": json.dumps({"0": [["12:00", "13:00"], ["15:00", "15:30"]],
                                                                                 "5": [["12:00", "13:00"]]}),
                                             "CFG_SCHEDULER_OD_SCHEDULE_DAYS": json.dumps([5])})
page = a.get(base).get_data(as_text=True)
assert "15:00–15:30 (kept as is)" in page and 'name="ex_from_5" value="12:00"' in page   # an Open Dental schedule day too
save(base, **HOURS, ex_from_0="12:30", ex_to_0="13:30", ex_from_5="12:00", ex_to_5="13:00")
assert cfg("SCHEDULER_BREAKS") == {"0": [["12:30", "13:30"], ["15:00", "15:30"]], "5": [["12:00", "13:00"]]}
save(base, **HOURS, ex_from_0="", ex_to_0="", ex_from_5="", ex_to_5="")
assert cfg("SCHEDULER_BREAKS") == {"0": [["15:00", "15:30"]]}
clinic_registry.update_settings("od100001", {"CFG_SCHEDULER_OD_SCHEDULE_DAYS": json.dumps([])})
assert booking.minus_day_breaks({"0": [["09:00", "17:00"]], "1": [["09:00", "17:00"]]}, {"0": [["12:00", "13:00"]]}) == \
    {"0": [["09:00", "12:00"], ["13:00", "17:00"]], "1": [["09:00", "17:00"]]}
print("ok  excluded hours: one range per day (inside its hours), also on Open Dental schedule days; extra ranges kept")

# ── 3. the logo: uploaded, not a web address ──
PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def upload(data, name, **extra):
    d = dict(HOURS, csrf=csrf_of(a.get(base)), **extra)
    if data is not None:
        d["c_logo_file"] = (io.BytesIO(data), name)
    return a.post(base, data=d, content_type="multipart/form-data")


page = a.get(base).get_data(as_text=True)
assert 'enctype="multipart/form-data"' in page and 'name="c_logo_file"' in page and 'type="file"' in page
assert 'accept="image/png,image/jpeg,image/webp,image/gif"' in page and 'name="c_logo"' not in page
r = upload(PNG, "logo.png")
assert 'class="saved"' in r.get_data(as_text=True), r.get_data(as_text=True)[-300:]
logo = cfg("SCHEDULER_CLINIC")["logo"]
assert re.fullmatch(r"https://[^/]+/dashboard/logo/od100001-[0-9a-f]{12}\.png", logo), logo
anon = app.test_client()                                  # the booking form shows it to anyone: no sign-in
got = anon.get(logo.split("://", 1)[1].split("/", 1)[1].join(["/", ""]))
assert got.status_code == 200 and got.data == PNG and got.mimetype == "image/png"
assert got.headers.get("X-Content-Type-Options") == "nosniff" and "max-age" in got.headers.get("Cache-Control", "")
assert anon.get("/dashboard/logo/../users.json").status_code == 404 and anon.get("/dashboard/logo/x.svg").status_code == 404
page = a.get(base).get_data(as_text=True)
assert f'src="{logo}"' in page and 'name="c_logo_remove"' in page          # the current logo shown, and Remove
r = upload(None, "", c_address="Main St")                                    # saving without a file keeps it
assert cfg("SCHEDULER_CLINIC")["logo"] == logo
for data, name, says in [(b"<svg onload=alert(1)>", "x.svg", "PNG, JPG"), (b"GIF89a" + b"x" * 1_100_000, "big.gif", "1 MB"),
                         (b"not an image", "fake.png", "PNG, JPG")]:
    r = upload(data, name)
    assert 'class="saved"' not in r.get_data(as_text=True) and says in r.get_data(as_text=True), (name, says)
    assert cfg("SCHEDULER_CLINIC")["logo"] == logo
r = upload(None, "", c_logo_remove="1")
assert "logo" not in cfg("SCHEDULER_CLINIC")
clinic_registry.update_settings("od100001", {"CFG_SCHEDULER_CLINIC": json.dumps({"name": "Welland", "logo": "https://x.ca/l.png"})})
upload(None, "")                                                             # an older web-address logo is kept as it is
assert cfg("SCHEDULER_CLINIC")["logo"] == "https://x.ca/l.png"
print("ok  logo: uploaded (PNG, JPG, WebP, GIF up to 1 MB; never SVG), served to the booking form; kept, replaced or removed")

# ── 4. Bookings: one table with a Status ──
os.chdir(ROOT)
booking_card.BOOKINGS_FILE = os.path.join(ROOT, "bk.json")
from datetime import datetime, timedelta  # noqa: E402
now = datetime.now()
booking_card.record(now + timedelta(days=2), "Cleaning", "Ann Lee", "Main", event_id="EV1")
booking_card.record(now - timedelta(days=3), "Emergency", "Bo Chan", "Emergency", event_id="EV2")
booking_card.record(now + timedelta(days=5), "Consult", "Cy Diaz", "Main", event_id="EV3")
booking_card.record(now - timedelta(days=9), "Exam", "Old Row", "")          # booked before this change: no event id
rows = json.load(open(booking_card.BOOKINGS_FILE))
assert [r.get("event") for r in rows] == ["EV1", "EV2", "EV3", None]


class G:
    def __init__(self, status):
        self.status = status

    def get_calendar_appointment(self, event_id):
        return {"contactId": "", "appointmentStatus": self.status}


booking_card.card_for_event(G("cancelled"), "EV3")                      # GHL: EV3 was cancelled
assert json.load(open(booking_card.BOOKINGS_FILE))[2]["status"] == "cancelled"
booking_card.card_for_event(G("confirmed"), "EV3")                      # booked again (un-cancelled in GHL)
assert "status" not in json.load(open(booking_card.BOOKINGS_FILE))[2]
booking_card.card_for_event(G("cancelled"), "EV3")
from dashboard import clinics as cl_mod  # noqa: E402
bk_dir = cl_mod.data_dir("bk100001")
os.makedirs(bk_dir, exist_ok=True)
os.replace(booking_card.BOOKINGS_FILE, os.path.join(bk_dir, "bookings.json"))
b = cl_mod.bookings("bk100001")
assert [(x["name"], x["status"]) for x in b["rows"]] == [("Ann Lee", "upcoming"), ("Cy Diaz", "cancelled"),
                                                         ("Bo Chan", "complete"), ("Old Row", "complete")], b
clinic_registry.add("bk100001", "Demo Dental", "ghl_only", {}, {}, "test")
old_probe = clinics.PROBE
clinics.PROBE = lambda cid: {"system": "No practice system", "system_key": "ghl_only", "settings": {}} if cid == "bk100001" \
    else old_probe(cid)
page = a.get("/dashboard/ghl_only/bk100001/bookings").get_data(as_text=True)
assert "Coming up" not in page and ">Past<" not in page and page.count("<table") == 1
head = page.split("<table")[1].split("</tr>")[0]
assert re.findall(r"<th>([^<]+)</th>", head) == ["Date and time", "Visit", "Form", "Patient", "Booked on", "Status"], head
body = page.split("<table")[1]
assert body.count('class="status s-upcoming"') == 1 and body.count('class="status s-cancelled"') == 1 \
    and body.count('class="status s-complete"') == 2 and ">Cancelled<" in body
print("ok  Bookings: one table (upcoming first, then the latest past), Status upcoming / complete / cancelled (from GHL)")

# ── 5. booking-only: excluded hours are cut out of the GHL calendar's hours too ──
src_app = open(os.path.join(HERE, "dashboard", "app.py"), encoding="utf-8").read()
assert "booking.minus_day_breaks(values[\"SCHEDULER_HOURS\"], values.get(\"SCHEDULER_BREAKS\"))" in src_app
src_sch = open(os.path.join(HERE, "scheduler.py"), encoding="utf-8").read()
assert 'booking_card.record(start, type_name, name, (_cur_form() or {}).get("name", ""), event_id)' in src_sch
print("ok  booking-only clinics: the GHL calendars' hours leave the excluded hours out")
print("\nALL PART 4 TESTS PASSED")
