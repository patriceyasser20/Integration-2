# How the Profound Connector works

One page for whoever looks after this program next. It says what each part does and where to look
when something goes wrong. The code is the final word; `test_docs.py` checks that every file named
here still exists.

## What it is

The Profound Connector keeps each dental clinic's practice system and its GoHighLevel (GHL) account
in step:

- Appointments made in the practice system show up in GHL: the patient's contact, a pipeline card,
  and a blocked slot on the GHL calendar, so GHL never offers a time that is already taken.
- Bookings made in GHL (a GHL calendar, or the clinic's online booking form) become real
  appointments in Open Dental.
- The card's value is the total of the fees of the procedures on the patient's appointments
  (`VALUE_MODE` "fees", the default; existing patients get none). With `VALUE_MODE` "payments" it is
  the payments collected in Open Dental instead.

Practice systems today:

- **Open Dental**: two-way. Open Dental sends an event to the server for every change, and the
  server writes bookings back into it.
- **Oryx**: read-only (its API only reports). The server reads it every few seconds; bookings stay
  in GHL.

## The picture

```
 Open Dental ──event──►  /c/<id>/opendental ─┐
 GHL workflow ─────────► /c/<id>/ghl ────────┤          ┌── work queue ──────► worker ──► Open Dental
 Booking form ─────────► /c/<id>/scheduler/* ┤ clinic's │   (live changes)          └──► GHL
 Oryx (read every 5 s) ◄─── pms/oryx/sync.py ┘ own copy └── slow_work queue ─► worker   (catch-up, 15-min check)

                launcher.py (front door) ── one copy of the sync per clinic ── /dashboard (read-only)
```

## Multi-clinic setup

- Render starts `python webhook_server.py`. With `CLINICS` set, that starts the front door,
  `launcher.py`, instead of a single clinic.
- The front door runs one separate copy of the sync per clinic, on internal ports from 9101. A crash
  in one clinic restarts that clinic only. Each clinic has its own settings, keys and folder
  (`DATA_DIR/<id>/`, on Render `/var/data/<id>/`).
- Addresses: `/c/<id>/opendental`, `/c/<id>/ghl?secret=...`, `/c/<id>/scheduler/widget.js`,
  `/health` and `/dashboard`. An address without `/c/<id>` goes to `DEFAULT_CLINIC` (otherwise the
  first clinic).
- The dashboard is served by the front door, never by a clinic. It only reads the files the clinics
  save, so it can't stop the sync.

- Moving a clinic set up on Render into the dashboard (`clinic_move.py`, ⚙ › Move to the
  dashboard, Profound admin): its own settings (Secret File and `<ID>__` variables, plus keys already
  in the encrypted store) are copied exactly, keys into its encrypted settings, nothing added. Render
  still wins until its lines there are deleted, so the clinic runs unchanged; the page lists what to
  delete, checks nothing differs, and can undo while the Render lines are there.

## How each kind of change flows

**An appointment is added or changed in Open Dental.** Open Dental calls `/c/<id>/opendental`.
`webhook_server.py` pulls out the appointment numbers and queues one `od_apt` job each (a repeat
within 30 s is checked once, later). The worker then:

1. checks the slot isn't already taken (`calendar_sync.od_overlap_guard`); if it is, this
   appointment yields;
2. adds or moves its blocked slot on the GHL calendar (`calendar_sync.od_block_event`);
3. updates the contact and the pipeline card (`handlers.od_appointment_event`). A broken
   appointment is asked about once more after 20 s, for Missed or Cancelled.

A deleted appointment is an `od_deleted` job: the card is updated and the block removed. An event
with no appointment number in it starts a catch-up instead, so nothing is lost.

**A booking is made, moved or cancelled in a GHL calendar.** A GHL workflow calls `/c/<id>/ghl`,
which queues `ghl_appt`. `calendar_sync.ghl_appointment_event` books the same chair and length in
Open Dental. A contact who isn't a patient yet is created as one. If the time is no longer free, the
GHL booking is cancelled instead of double-booking the chair.

**A card or contact changes in GHL.** `ghl_opp` and `ghl_contact` jobs run
`handlers.ghl_opportunity_event` and `handlers.ghl_contact_event`.

**A patient books on the clinic's website.** The widget (`scheduler_widget.js`) asks `scheduler.py`
for free times (`/scheduler/availability`) and books with `/scheduler/book` (one person) or
`/scheduler/book_many` (a family). Free times come from Open Dental's schedule and appointments and
the GHL calendar. They are cached for 20 s and refreshed in the background. A visit type's chair is a
preference: if it is full, the booking can go to another bookable chair. Any Open Dental event clears
the cache, so open forms refresh.

**Oryx (Mississauga).** `pms/oryx/sync.py` reads the next 14 days every 5 s (`ORYX_POLL_SECONDS`)
and the whole booking window every 300 s (`ORYX_FULL_SECONDS`), and mirrors what changed into GHL.

**A clinic with no practice system (booking-only, `PMS=ghl_only`).** Nothing is synced: bookings
stay in GHL and the clinic enters them in its own system. `pms/ghl_only/__init__.py` is an empty
practice system. The form's free times are the hours set for it (`SCHEDULER_HOURS`) minus the
bookings already on the GHL calendar. Every booking gets the contact's card in the pipeline, in
Appointment Booked (`booking_card.py`): a form booking at once, a booking made in the GHL calendar
through a `ghl_card` job. An open card the contact already has is reused. Catch-up, the 15-minute
timer, win dates and production don't run, and `/opendental` and `/pms` answer 404.

On the dashboard such a clinic is added with "No practice system" and listed under "Booking-only
clinics". Its Setup page picks the pipeline and its Appointment Booked column; each booking
form picks its own calendar and who its bookings are assigned to. GHL tells the clinic about
each booking (the calendar's own notifications, set up in GHL).
It has no Results, Numbers, Appointments or Contacts tabs. Its Online booking tab sets the form's
hours and also sets them on the GHL booking calendar (`dashboard/calendars.py`). Its Bookings tab
lists the form's bookings (`bookings.json` in its folder: time, visit type, name and form only).

Such a clinic can have several booking forms (`SCHEDULER_FORMS`), made by the Profound admin in
the Forms section of its Online booking tab (`dashboard/booking_forms.py`). Each form has its own
services, GHL calendar, title, colour, and either the clinic's hours or its own. The website code
names its form (`widget.js?form=<id>`), and the booking form then offers only that form's services,
in its hours, from its calendar's free times, and books into that calendar. An old link with no
form opens the first form; a clinic with no form yet shows "Online booking isn't set up yet."

An Open Dental clinic run from the dashboard has booking forms too, under Visit types on its
Online booking tab. Its Form 1 (`main`) is its current form: every visit type, every bookable
chair, the clinic's hours, and the website code without a form name keeps opening it. A new form
ticks its visit types (or all), its chairs (none = every bookable chair), its hours (the clinic's,
Open Dental schedule days included, or its own) and an optional lunch break. Saving a form changes
only `SCHEDULER_FORMS`: never the chairs' calendars (`CALENDAR_MAP`) nor the visit types. A clinic
with no saved form works exactly as before.

## Background jobs

- **Catch-up**: once at start-up, and when Open Dental comes back after not answering.
  `catchup.py` then `calendar_sync.catch_up`. Finds anything missed while the server was off. On
  Welland and Aroma it has taken 16–21 minutes, because it re-checks hundreds of unlinked appointments.
- **The 15-minute check** (`PAYMENT_CHECK_MINUTES`, default 15): is Open Dental answering
  (`od_outage.py`)? If yes: leads and payments (`payments.py`), GHL bookings still missing in Open
  Dental (`calendar_sync.catch_up_ghl`), and two appointments in one slot (`calendar_sync.overlap_sweep`).
- **Stage check** at start-up: every stage in the settings is a stage of the clinic's GHL pipeline;
  a wrong one is named in the log.
- **Heartbeat**: every minute `heartbeat.json` says the clinic's copy is alive.
- **Win dates** (`win_dates_job.py`): new wins every night, all wins every 30 days.
- **Production** (`production_job.py`): the clinic's total production per month, saved in `production.json`.
  At start-up if missing or over a day old, then every night at 2 AM. Oryx: completed procedures by the month of
  their completed date, adding up their total (charge + lab fee), as Oryx's reporting API gives it. Open Dental: one
  read-only query (completed procedures, fee x units, by procedure date: the "Production" column of Open Dental's
  Production and Income report). Saved per day and per month. Shown on each clinic's Numbers tab, for any dates
  (This month, Last month, Last 3 months, This year, since the start, or From/To), by day, week or month.
- **Cohorts** (`cohort_job.py`, Oryx): patient value by acquisition month, saved in `cohorts.json` (no patient
  ids). 10 minutes after start-up if missing or over a day old, then every night at 5 AM. A patient's acquisition
  month is the lead's day for a marketing win, else their first real appointment (kept in `first_visits.json`);
  before `COHORT_SINCE` (default 2025-01-01) they are existing patients. Production is net (total minus write-off)
  of completed procedures by completed date, kept per procedure in `cohort_procs.json`: a night reads only what
  changed, Sunday nights read it all again. Read by the report feed (`dashboard/feed.py`).
- **Keep-alive**: calls `/health` every 10 minutes (`KEEPALIVE_MINUTES`) so Render doesn't put the
  service to sleep.

Two queues: live changes go on `work`; the catch-up and the 15-minute check go on `slow_work`, so a
long job never holds up a live change. A failed job is retried 2 more times, 30 s apart; after that
the log says `GAVE UP` and it shows as "Sync failed" on the dashboard. When Open Dental itself answers "An
unexpected error occurred" or "eConnector is not running" (short outages, often at night), the job is tried
again after 2, 5 and 15 minutes instead, and never shows on the dashboard. If a worker can't sign in at
start, it retries every 60 s.

## File map

The server's program:

- `webhook_server.py`: the clinic's web server, the queues, the worker and the timers.
- `launcher.py`: the front door; one copy per clinic.
- `handlers.py`: contacts, pipeline cards and statuses (the core rules).
- `catchup.py`, `od_outage.py`, `payments.py`, `patient_status.py`, `card_value.py`: parts moved out
  of `handlers.py`. `handlers.py` keeps a small stand-in for each moved function, so older code and
  tests that call `handlers.X` still work.
- `calendar_sync.py`: GHL calendar ↔ Open Dental (blocked slots, GHL bookings, overlaps).
- `reverse_sync.py`: helpers for reading booking details off a GHL card (used by `handlers.py` and
  `calendar_sync.py`).
- `scheduler.py` and `scheduler_widget.js`: the online booking form. `booking_card.py`: the card for
  each booking at a booking-only clinic.
- `opendental_client.py` and `ghl_client.py`: the two APIs. `ghl_auth.py`: which GHL token to use.
- `pms/base.py`, `pms/opendental/client.py`, `pms/oryx/client.py`, `pms/oryx/sync.py`: one folder
  per practice system.
- `snapshots.py` (pipeline counts), `problems.py` (what the sync couldn't do), `win_dates_job.py`,
  `production_job.py` (production per month).
- `config_defaults.py`: the server's settings. `envconfig.py`: lets Render change any setting.
  `clinic_registry.py` and `vault.py`: clinics added from the dashboard, and their encrypted keys.

The dashboard (`dashboard/`): `dashboard/app.py` (pages), `dashboard/clinics.py` (reads the clinics'
files), `dashboard/store.py` (accounts and audit log), plus one file per tab (`dashboard/booking.py`,
`dashboard/activity.py`, `dashboard/sources.py`, ...).
`dashboard/feed.py`: a read-only JSON feed for Profound's agency dashboard (clients.profoundmarketing.com),
`/dashboard/feed/<id>` with the key in the `Authorization: Bearer` header: production by day and month, the
marketing results and the appointment counts (no patient details). Off unless the Render environment variable
`<ID>__REPORT_FEED_KEY` (or the shared `REPORT_FEED_KEY`, 24+ characters) is set.

Not part of the server:

- `tools/`: scripts run by hand (see `tools/README.md`), for example `tools/clinic_preflight.py`.
- `prepare_deploy.py`: builds the `deploy/` folder. `run_tests.py`: runs every `test_*.py`.

## Files each clinic keeps (in its own folder)

`contact_map.json` (GHL contact ↔ patient, with status), `apt_map.json`, `block_map.json` (blocked
slots and GHL bookings), `heartbeat.json`, `problems.json`, `pipeline_last.json`,
`pipeline_daily.json`, `production.json`, `cohorts.json`, `cohort_procs.json`, `first_visits.json`, `ghl_auth.json`, `reverse_sync_state.json`, `win_dates_job.json`; for Oryx,
`oryx_state.json` and `oryx_contacts_done.json`. Backups go in `backups/`. None of these ever go into
git.

## Settings

- `config_defaults.py` is in git and is what the server runs: `prepare_deploy.py` copies it to
  `deploy/config.py`. Your own `config.py` is only for your computer and never reaches the server.
- On Render, any setting can be set as `CFG_<NAME>`. For one clinic only, use
  `<ID>__CFG_<NAME>` or `<ID>__<NAME>` (if both are set, `CFG_` wins).
- Per-clinic keys are in Render's Secret Files (`/etc/secrets/clinic_<id>.json`) or in the vault for
  clinics added from the dashboard. A setting in an `<ID>__` variable wins over the file.
- A script run by hand in the Render Shell must call `launcher.load_encrypted_store(os.environ)` after
  `import launcher`, or it won't see the vault's keys (and gets 401s).

## Changing the code

1. `python run_tests.py`. Expect "N passed, 0 failed" (plus `test_launcher` as known on Windows).
2. `python prepare_deploy.py`, then `git diff deploy/requirements.txt` must print nothing, then
   `copy source_check.py deploy\source_check.py`.
3. A new program file must be added to `PROGRAM_FILES` in `prepare_deploy.py`, or the server won't
   have it (`test_split.py` checks this).
4. `git add` the files and their `deploy/` copies, commit, `git push origin main`,
   `git push profound main`, then Manual Deploy on Render.
5. Deploy changes to the sync after the clinics close (after about 6:30 PM Toronto time). A restart
   runs the long catch-up.

## When something looks wrong

Search the Render log for:

- `FAILED` / `GAVE UP`: a job failed (retried 2 more times, then given up).
- `Open Dental isn't answering`: a short Open Dental outage; the job is tried again later by itself.
- `No module named`: a file is missing on the server (step 3 above).
- `Catch-up done.`: the catch-up finished after a restart.
- `Stage check`: the pipeline stages found in GHL.
- `401`: a key is wrong or not loaded (see Settings).

Then:

- The dashboard: the clinic's Problems, Activity and Pipeline tabs.
- `tools/clinic_preflight.py <id>` in the Render Shell: checks a clinic's settings and keys without
  showing them.
- `/health`: each clinic is `running`, `restarting` or `not started`. `/c/<id>/health` shows how many
  jobs that clinic has queued.

## Rules

- Never paste or commit a token, password, key or webhook secret. Never commit your own `config.py`,
  the clinic `.json` files, `local_data/` or backups.
- In the Render Shell, only `ls /etc/secrets/`; never print a secret file.
- Blur patient details in screenshots.
- Check which GHL location a script will change before running it with `--apply`.
