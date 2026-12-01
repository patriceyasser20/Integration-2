# Booking-only clinics (no practice system) — design

Date: 2026-12-01. Asked by Patrice: "some clinics don't want to sync their CRM system … create a calendar in GHL and
in the form with certain times so booking is available for these times, and an alert is sent to the clinic to add them
in their CRM. Make the dashboard support clinics that don't want the integration."

## Intent

Some clinics want Profound's online booking form and GHL, but no connection to their practice system (PMS). Patients
book on the clinic's website; the booking lands in a GHL calendar; the clinic is told and types it into its own system.
Profound manages these clinics from the dashboard like the others.

## Goals

- A third clinic type, **"No practice system (booking form only)"**, chosen in Add a clinic.
- Bookable times = exactly the hours Profound enters for the clinic (days, times, closed dates, notice, step), e.g.
  1-5 PM. The SAME hours apply to the booking form AND the GHL calendar: saving them writes them into the GHL
  calendar's availability (open hours), so GHL's own booking page offers the same times (Patrice, Dec 1).
- A time booked online (form or GHL calendar) is no longer offered (Patrice, Dec 1: "don't offer these times again").
  The clinic doesn't mind overlapping with its OWN system's appointments, which the program can't see anyway: only the
  GHL calendar's bookings are removed from the free times. The GHL calendar keeps one appointment per slot.
- Every booking creates/updates the GHL contact, the appointment in the GHL calendar AND an opportunity in the clinic's
  pipeline in "Appointment Booked" (Patrice, Dec 1). A booking made directly in the GHL calendar gets its card too.
  Nothing is read from or written to any PMS.
- **The alert is sent by GHL** (Patrice, Dec 1): the GHL calendar's own appointment notification (email/SMS to the clinic's
  staff), set up in the clinic's GHL sub-account. Our program sends no email for these clinics.
- Dashboard: added from Add a clinic; booking settings editable in the dashboard (no Render step); shown in the menu and
  Overview in their own group; tabs that make sense without a PMS.

## Non-goals

- Reading or writing any practice system for these clinics.
- Production, arrivals, payments, treatment value (no data without a PMS): Results and Numbers are hidden for them.
- Our own email alert (clinic_notify.py stays as it is, unused by these clinics unless someone sets it up).
- Changing how Open Dental and Oryx clinics work.

## Anti-goals (a failure even if it "works")

- An Open Dental / Oryx clinic changing behaviour because of this (e.g. a misspelt PMS falling into the new type).
- A booking-only clinic's server crashing or logging errors every few seconds because it has no PMS keys.
- A booking without its opportunity card, or a card in the wrong pipeline/stage.

## Constraints

- PMS name handling: today `pms.name()` turns "", "none" and "null" into "opendental" (old default). The new type gets
  its own explicit name, **"ghl_only"** ("No practice system"), so that default is unchanged.
- The launcher requires each PMS's keys (pms.REQUIRED_SETTINGS); the new type requires none.
- Dashboard routes are /dashboard/<system>/<cid>/...; the new system key is "ghl_only".

## Approaches considered

1. **A new "ghl_only" PMS adapter (chosen).** A tiny adapter like pms/oryx: Capabilities(label "No practice system",
   writes_appointments False, pushes_events True so nothing polls), a client whose reads return nothing. Everything
   that already handles a read-only PMS (booking into GHL, no write-back) works unchanged; the start-up jobs that need
   a PMS are skipped by checking one new capability flag. Smallest change, reuses tested paths.
2. A separate "booking-only" server mode with its own code path: more code, duplicates the booking form logic.
3. GHL's own booking widget, no program at all: no dashboard support, which is what was asked for.

## The design

### Program
- `pms/ghl_only/__init__.py`: CAPABILITIES(label="No practice system", writes_appointments=False, pushes_events=True,
  has_pms=False — a new field, default True for the others); `make_client()` returns a client whose
  get_appointments/get_appointment/get_patient/get_procedures_for_appointment return empty results (get_appointment
  raises the usual 404 HTTPError).
- `pms/__init__.py`: ADAPTERS["ghl_only"]; REQUIRED_SETTINGS["ghl_only"] = []; aliases "ghlonly", "nopms", "booking".
- `webhook_server.main`: when `not PMS.has_pms`, skip: the start-up catch-up, the 15-minute payments/leads/outage check,
  win dates, production job, Open Dental routes answer 404. Keep: the queue, the GHL routes, the booking form, the stage
  check (only if a pipeline is set), heartbeat, pipeline snapshots, keep-alive.
- Booking form: the read-only path, plus: for ghl_only, times come from SCHEDULER_HOURS only (OD schedule days ignored)
  minus the GHL calendar's bookings (no PMS appointments to read). CALENDAR_MAP: one or more entries {"op": "*", "ghl_calendar_id",
  "name"[, "ghl_user_id"]}. After the GHL appointment, the contact's opportunity is created (or an open one reused) in the
  clinic's pipeline at GHL_STAGE_ID_NEW_APPOINTMENT.
- GHL route (/ghl) for ghl_only: a calendar booking event whose contact has no open card in the pipeline gets one in
  "Appointment Booked" (bookings made directly in GHL). Cancelled/moved events change nothing else.
- Saving the hours (dashboard) also writes them to each booking calendar in GHL (open hours per weekday). Closed dates stay form-only unless GHL's API offers
  date overrides; the page says so.

### Dashboard
- Add a clinic: a third choice "No practice system (booking form only)"; asks for no keys. Setup page: GHL connect,
  the booking calendar(s) (picked from the GHL location's calendars), the pipeline and its "Appointment Booked" stage
  (required); the existing Online booking tab
  for hours, closed dates, visit types (no chair / procedure-code columns for this type).
- Menu and Overview: a "Booking-only clinics" group; Overview columns that need a PMS show "–".
- Tabs for this type: Overview row, Online booking, Bookings (online bookings made, from the form's own log), Pipeline
  (if set), Activity, Problems. Hidden: Results, Numbers, Appointments (PMS), Contacts (patient links).
- The GHL alert: the setup page shows a short checklist "In GHL: Calendars → this calendar → Notifications → turn on
  the booking notification to the clinic's email/phone" (we can't switch it on for them; we can check the calendar
  exists and is the one bookings go to).

## Left to the builder
- Exact wording on pages; which existing templates get an `if system_key != "ghl_only"`.
- Where the "Bookings" list reads from (the form already logs each booking; a small bookings.json per clinic is fine).

## Calls I made (Patrice can change)
- Name "ghl_only" / label "No practice system".
- Results and Numbers hidden for these clinics (no PMS data).
- Closed dates are applied by the form; written to GHL too only if its API supports date overrides.

## Tests
- pms.name/adapter for "ghl_only" and its aliases; "none"/"" still mean Open Dental.
- Launcher: a ghl_only clinic starts with no PMS keys.
- webhook_server: no catch-up/payments/production/win-dates jobs for ghl_only; Open Dental routes 404.
- Booking form: times = the set hours minus the GHL calendar's bookings; a booking creates the GHL appointment AND the
  opportunity in Appointment Booked, and never calls a PMS.
- GHL route: a booking made in GHL gets a card; an existing open card is reused, never duplicated.
- Saving hours writes the GHL calendar's open hours (fake GHL client).
- Dashboard: Add a clinic with the new type; menu/Overview group; hidden tabs; Online booking editable.
- Regression: every existing test still passes (Open Dental and Oryx unchanged).
