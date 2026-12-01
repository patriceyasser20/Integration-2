# Booking-only clinics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A clinic type with no practice system: patients book on the form or in the GHL calendar within hours set in
the dashboard; each booking gets a GHL contact, appointment and an "Appointment Booked" card; GHL alerts the clinic.

**Architecture:** A new PMS adapter `ghl_only` (reads nothing, writes nothing) plugs into the existing read-only paths.
A new capability flag `has_pms` lets the server skip PMS-only jobs. The booking form uses the set hours and the GHL
calendar's bookings; a small new module makes the card. The dashboard learns a third system key, `ghl_only`.

**Tech Stack:** Python 3.12, Flask, requests; the project's own `run_tests.py` (plain-assert test files).

**Spec:** `docs/superpowers/specs/2026-12-01-booking-only-clinics-design.md`

## Global Constraints

- System key `ghl_only`; label "No practice system". `pms.name("")`, `"none"`, `"null"` keep meaning `opendental`.
- Bookable times = the set hours (SCHEDULER_HOURS, closed dates, notice, step). A time booked in the GHL calendar is not
  offered again; the window itself never changes (Patrice: 1–5 PM set, 2 PM booked → 1, 3, 4 PM offered).
- No PMS appointments are read; overlap with the clinic's own system is not checked.
- Every booking (form or GHL calendar) → contact + calendar appointment + opportunity in GHL_PIPELINE_ID at
  GHL_STAGE_ID_NEW_APPOINTMENT; an open card of that contact in that pipeline is reused, never duplicated.
- The alert is GHL's own calendar notification; the program sends no email for these clinics.
- Saving hours writes them to each booking calendar's GHL open hours (GHL weekday = (ours + 1) % 7; ours 0 = Monday).
- Open Dental and Oryx clinics: no behaviour change; every existing test still passes.
- Deploy routine and secrets rules as in docs/how-it-works.md (each part ships as a zip; deploy after clinics close).

## Review Focus

1. A ghl_only clinic with no pipeline/stage set: booking must still succeed (card skipped, one log line), not crash.
2. A contact that already has an open card in another stage (e.g. Treatment Started): reuse it, don't move it back.
3. GHL calendar events that are blocked slots or cancelled: not counted as booked; a cancelled time is offered again.
4. A GHL booking event arriving twice (GHL retries): still one card.
5. Hours saved with a day removed: that day's GHL open hours removed too (not left from before).

Each has a test in the task that owns it (Tasks 3, 3, 2, 4, 5).

---

## Part 1 — the program (one zip)

### Task 1: the `ghl_only` adapter and the `has_pms` capability

**Files:**
- Create: `pms/ghl_only/__init__.py`
- Modify: `pms/base.py` (Capabilities), `pms/__init__.py` (ADAPTERS, REQUIRED_SETTINGS, ALIASES), `prepare_deploy.py`
  (ship `pms/ghl_only` — check PROGRAM_DIRS already covers `pms`)
- Test: `test_ghl_only.py` (new)

**Interfaces:**
- Produces: `Capabilities(..., has_pms: bool = True)`; `pms.adapter("ghl_only").CAPABILITIES ==
  Capabilities(label="No practice system", writes_appointments=False, pushes_events=True, has_pms=False)`;
  `make_client()` → object with `get_appointments(date_start, date_end, offset=0, **kw) -> []`,
  `get_appointment(n)` raising `requests.HTTPError` with a 404 response, `get_patient(n) -> {}`,
  `get_procedures_for_appointment(n) -> []`.

- [ ] Step 1: tests — `pms.name("ghl_only") == pms.name("GHL only") == pms.name("no pms") == "ghl_only"`;
  `pms.name("") == pms.name("none") == "opendental"`; capabilities as above; `pms.REQUIRED_SETTINGS["ghl_only"] == []`;
  client reads empty / 404; Open Dental and Oryx capabilities have `has_pms is True`.
- [ ] Step 2: run `python test_ghl_only.py` → fails (no module).
- [ ] Step 3: implement. Aliases: "ghlonly", "nopms", "nopracticesystem", "bookingonly".
- [ ] Step 4: `python test_ghl_only.py` passes; `python run_tests.py` all green.

### Task 2: the booking form for ghl_only (set hours, GHL bookings only)

**Files:**
- Modify: `scheduler.py` (`_od_schedule_days`, `_read_busy`)
- Test: `test_ghl_only.py`

**Interfaces:**
- Consumes: `pms.capabilities().has_pms` (Task 1).
- Produces: for ghl_only, `_od_schedule_days() == set()` whatever the setting; `_read_busy` reads no PMS appointments
  (only the GHL calendars in CALENDAR_MAP); `_free_calendar` already accepts `"op": "*"` for a read-only PMS.

- [ ] Step 1: tests with a fake GHL client (two events Tue 2026-12-08 14:00–15:00 confirmed, 15:00–16:00 cancelled, one
  blocked slot titled with `calendar_sync.BLOCK_TITLE`), CALENDAR_MAP `[{"op": "*", "ghl_calendar_id": "CAL"}]`,
  SCHEDULER_HOURS `{1: [("13:00","17:00")]}`, step 60, SCHEDULER_OD_SCHEDULE_DAYS `[1]`: the day's offered starts are
  13:00, 15:00, 16:00 (14:00 booked; cancelled and blocked-slot events don't count; OD schedule days ignored); the PMS
  client's `get_appointments` is never called.
- [ ] Step 2: run → fails. Step 3: implement (`if not _caps().has_pms`: no OD days, `ops = []` and skip od reads).
- [ ] Step 4: passes; full suite green.

### Task 3: the card for every booking (form)

**Files:**
- Create: `booking_card.py`
- Modify: `scheduler.py` (`scheduler_book`, `scheduler_book_many`: call it for ghl_only after the GHL appointment),
  `prepare_deploy.py` (PROGRAM_FILES += `booking_card.py`)
- Test: `test_ghl_only.py`

**Interfaces:**
- Produces: `booking_card.ensure_card(ghl, contact_id: str, name: str) -> str | None` — the open card's id in
  `config.GHL_PIPELINE_ID` (reused if any open one exists, in whatever stage), else a new one via
  `ghl.create_opportunity(contact_id, name, stage_id=config.GHL_STAGE_ID_NEW_APPOINTMENT, source="Online booking")`;
  `None` with one log line when the pipeline or stage isn't set; never raises (errors logged).

- [ ] Step 1: tests (fake GHL): no card → one created at the new-appointment stage; an open card in Treatment Started
  → reused, not moved, none created; pipeline unset → None, no GHL call, booking still returns 200; create_opportunity
  raising → booking still 200, a log line; an Oryx/Open Dental clinic's booking never calls ensure_card.
- [ ] Step 2: fails. Step 3: implement. Step 4: passes; full suite green.

### Task 4: the card for bookings made in the GHL calendar

**Files:**
- Modify: `webhook_server.py` (`/ghl` route: for `not PMS.has_pms` and an appointment id, enqueue `"ghl_card"`; worker
  kind `"ghl_card"` → `booking_card.card_for_event(ghl, event_id)`), `booking_card.py`
- Test: `test_ghl_only.py`

**Interfaces:**
- Produces: `booking_card.card_for_event(ghl, event_id: str) -> str | None`: reads the event
  (`ghl.get_calendar_appointment`), ignores cancelled / blocked slots / no contact, else `ensure_card(ghl, contactId,
  contact name)`.

- [ ] Step 1: tests: a confirmed event → one card; the same event twice → still one (reused); cancelled → none; blocked
  slot → none; for an Open Dental clinic the route behaves as before (ghl_appt enqueued).
- [ ] Step 2–4: fail, implement, pass; full suite green.

### Task 5: skip PMS-only jobs; package Part 1

**Files:**
- Modify: `webhook_server.py` (`main`: when `not PMS.has_pms` skip catch-up, the 15-minute payments/leads/outage
  timer, win dates, production job; `/opendental` and `/pms` routes return 404), `docs/how-it-works.md`
- Test: `test_ghl_only.py` (AST/structure checks like test_production_job section 7), `test_docs.py`

- [ ] Step 1: tests: main's start-up for a ghl_only capability starts none of: catchup enqueue, payments timer,
  win_dates_job.start, production_job.start (patched to record); the GHL route, heartbeat, snapshots still start.
- [ ] Step 2–4: fail, implement, pass; `python prepare_deploy.py`, `python run_tests.py` green.
- [ ] Step 5: zip Part 1 with commands (deploy after closing). Live check on the Demo is not possible (it's Open
  Dental); first live check = the first ghl_only clinic added in Part 2.

## Part 2 — the dashboard (one zip)

### Task 6: Add a clinic + menu + Overview for ghl_only

**Files:** `dashboard/clinics.py` (SYSTEMS["ghl_only"] = "No practice system"), `clinic_registry.py`
(PMS_SECRETS/PMS_PLAIN ["ghl_only"] = []), `dashboard/templates/clinic_new.html` (third option, no keys fieldset),
`dashboard/app.py` (menu/Overview group "Booking-only clinics"; Overview PMS columns "–"), `test_ghl_only_dashboard.py`.

- [ ] Tests: adding "No practice system" clinic needs only a name; it appears under "Booking-only clinics" in the menu
  and Overview; Open Dental / Oryx groups unchanged.

### Task 7: tabs and the setup page for ghl_only

**Files:** `dashboard/templates/clinic_tabs.html` (hide Results, Numbers, Appointments, Contacts for ghl_only),
`dashboard/app.py` (setup: pipeline + Appointment Booked stage required; booking calendar(s) chosen from the location's
GHL calendars → CALENDAR_MAP entries with `"op": "*"`; the GHL-notification checklist text), tests.

- [ ] Tests: hidden tabs 404 for ghl_only; setup refuses to finish without pipeline/stage/calendar; CALENDAR_MAP saved.

### Task 8: Online booking tab editable for ghl_only + write hours to GHL

**Files:** `dashboard/app.py` (allow the Booking tab's save for registered ghl_only clinics, not only opendental),
`dashboard/booking.py` (no chair / procedure-code columns for ghl_only), `ghl_client.py`
(`set_calendar_open_hours(calendar_id, hours: dict[int, list[tuple[str,str]]]) -> None`: PUT /calendars/{id} with
`openHours` = [{"daysOfTheWeek": [(d + 1) % 7], "hours": [{"openHour", "openMinute", "closeHour", "closeMinute"}]}],
days absent → not listed), tests.

- [ ] Step 0 (before coding the GHL call): a read-only Render Shell check of one ghl_only calendar's current shape
  (`get_calendar`, print field names only) to confirm `openHours` is the field this calendar type uses.
- [ ] Tests: save → hours saved for the form AND set_calendar_open_hours called once per booking calendar with the
  converted days; a removed day isn't sent; a GHL failure shows an error on the page but the form's hours are saved.

### Task 9: Bookings list; package Part 2

**Files:** `scheduler.py` (append each online booking to `bookings.json` in the clinic folder: when, type, name only),
`dashboard/clinics.py`, a "Bookings" tab for ghl_only, tests; zip with commands.
