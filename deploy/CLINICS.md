# Running many clinics on one server

One Render service runs the sync for every clinic. Each clinic still has its own settings, its own keys and its own saved files, and one clinic can never read, change or slow down another. A single deploy updates all of them.

## How it works

- With the environment variable `CLINICS` set, `python webhook_server.py` starts the **front door** (`launcher.py`) instead of a single clinic.
- The front door runs one copy of the sync per clinic, as a separate process. If one crashes, only that one is restarted.
- The front door listens on Render's port and passes each request to the right clinic, using the clinic id in the address.
- Without `CLINICS`, nothing changes: the server runs one clinic exactly as before.

| What | Address |
|---|---|
| Open Dental API Event subscription | `https://YOUR-SERVER/c/<id>/opendental` |
| GHL workflow webhook | `https://YOUR-SERVER/c/<id>/ghl?secret=<that clinic's WEBHOOK_SECRET>` |
| Booking widget embed | `<div id="od-scheduler"></div><script src="https://YOUR-SERVER/c/<id>/scheduler/widget.js"></script>` |
| Ready-made booking page | `https://YOUR-SERVER/c/<id>/scheduler` |
| Calendar auto-refresh script | `https://YOUR-SERVER/c/<id>/calendar-version?secret=...` |
| Is everything up? | `https://YOUR-SERVER/health` (lists every clinic: running / restarting / not started) |

An address **without** `/c/<id>` goes to the default clinic (`DEFAULT_CLINIC`, otherwise the first one in `CLINICS`). Demo Dental's current addresses therefore keep working.

## Naming the settings

Every setting a clinic needs is a Render environment variable:

- **`<ID>__<NAME>`** belongs to one clinic only. The prefix is the id in capitals plus two underscores. Anything that isn't a letter or digit becomes `_`, so `north-york` becomes `NORTH_YORK__`.
- **`<NAME>`** with no prefix is shared by all clinics. Use this for the Open Dental developer key, `PYTHON_VERSION`, or `GHL_TIMEZONE` if every clinic is in the same zone.
- Any setting from config.py works as `<ID>__CFG_<NAME>`. The value is read as JSON when it is valid JSON, otherwise as plain text. If you're not sure whether a setting needs `CFG_`, use the `CFG_` form: it always works.

Example:

```
CLINICS                          = demo,smile
OPENDENTAL_DEVELOPER_KEY         = <shared>
PYTHON_VERSION                   = 3.12.7
DATA_DIR                         = /var/data

DEMO__OPENDENTAL_CUSTOMER_KEY    = <demo's key>
DEMO__GHL_PRIVATE_TOKEN          = <demo's token>
DEMO__GHL_LOCATION_ID            = HbEcv6yEQtfVJEqIf7rJ
DEMO__GHL_PIPELINE_ID            = jP4RghpAO5NLpTaNLOZ3
DEMO__GHL_STAGE_ID_NEW_APPOINTMENT = ...
DEMO__WEBHOOK_SECRET             = <long random text>
DEMO__CFG_CALENDAR_MAP           = [{"ghl_calendar_id":"rYRvUpM8KrgkblcUbbdT","op":1,"prov":1,"ghl_user_id":"6mYnA3v0JZTl9lCYd6o7"}, ...]

SMILE__OPENDENTAL_CUSTOMER_KEY   = ...
SMILE__GHL_PRIVATE_TOKEN         = ...
...
```

### Settings every clinic MUST give itself

A shared value doesn't count for these. A clinic missing one is **not started**: the log says `[id] NOT STARTED: ...` and names what's missing, and the other clinics carry on. This is what stops one clinic from writing into another clinic's GHL or Open Dental.

| Setting | Where to find it |
|---|---|
| `<ID>__GHL_PRIVATE_TOKEN` | GHL sub-account → Settings → Private Integrations |
| `<ID>__GHL_LOCATION_ID` | GHL sub-account → Settings → Business Profile (Location ID) |
| `<ID>__GHL_PIPELINE_ID`, `<ID>__GHL_STAGE_ID_NEW_APPOINTMENT` | `python tools/list_ids.py` |
| `<ID>__WEBHOOK_SECRET` | Make one up: long and random, different for each clinic |
| `<ID>__OPENDENTAL_CUSTOMER_KEY` | Open Dental developer portal. Not needed for an Oryx clinic, nor for a clinic whose computer runs the Profound program (its `AGENT_TOKEN`; clinics added on the dashboard since Dec 22 work this way). |

### Settings each clinic SHOULD give itself

If one of these isn't set, the clinic uses the value in config.py, which is Demo Dental's. The log shows a `note:` line at startup.

- `<ID>__CFG_CALENDAR_MAP`: its own GHL calendars and Open Dental chairs.
- `<ID>__CFG_SCHEDULER_CLINIC`: the name, phone and email shown on its booking form.
- `<ID>__GHL_STAGE_ID_TREATMENT_STARTED` and `<ID>__GHL_STAGE_ID_NO_SHOW`: its own pipeline stages.

## Adding a new clinic

1. In Open Dental at the clinic, enter the Customer Key (Setup → Advanced Setup → API).
2. Run `tools/list_clinic_setup.py` and `tools/list_ids.py` against that clinic to get its operatory, provider, calendar, pipeline and stage ids.
3. On Render, add the clinic's id to `CLINICS` (for example `demo,smile`). Then add its required settings and the ones it should set (see above), plus anything from the guide below that it wants different.
4. Save. Render restarts the service. In the log, check for `[smile] Listening on port ...` and no `NOT STARTED` line.
5. Point the clinic's systems at its own address:
   - Open Dental subscription → `https://YOUR-SERVER/c/smile/opendental`
   - GHL workflow webhook → `https://YOUR-SERVER/c/smile/ghl?secret=<SMILE__WEBHOOK_SECRET>`
   - Website embed → `https://YOUR-SERVER/c/smile/scheduler/widget.js`
6. Test it: book once on the clinic's website and make one appointment in its Open Dental.

## Moving Demo Dental to this setup

1. Add `CLINICS = demo`.
2. Rename the current per-clinic variables by putting `DEMO__` in front: `OPENDENTAL_CUSTOMER_KEY`, `GHL_PRIVATE_TOKEN`, `GHL_LOCATION_ID`, `GHL_PIPELINE_ID`, `GHL_STAGE_ID_NEW_APPOINTMENT`, `WEBHOOK_SECRET`, the `GHL_STAGE_ID_*` variables, and every `CFG_...` variable that is Demo-specific. `OPENDENTAL_DEVELOPER_KEY` stays shared.
3. Nothing else is needed. The old addresses without `/c/demo` still reach Demo because it's the default clinic. Change them to `/c/demo/...` when convenient.
4. With a disk, Demo's saved files now live in `/var/data/demo/`. The first start after the move re-links everything from Open Dental and GHL, which the code is built to do without duplicates.

## Too many variables? One secret file per clinic

Render caps a service at about 150 environment variables, which is roughly 10 clinics' worth. To go past that, or just to keep things tidy, put a clinic's settings in one **Secret File** instead (Render → Environment → Secret Files → Add). Render secret files can total up to 1 MB.

- **File name:** `clinic_<id>.json`, for example `clinic_smile.json`.
- **Contents:** the same names as the `SMILE__...` variables, without the prefix. Lists, numbers and true/false are written as plain JSON.

```json
{
  "OPENDENTAL_CUSTOMER_KEY": "...",
  "GHL_PRIVATE_TOKEN": "...",
  "GHL_LOCATION_ID": "...",
  "GHL_PIPELINE_ID": "...",
  "GHL_STAGE_ID_NEW_APPOINTMENT": "...",
  "GHL_STAGE_ID_TREATMENT_STARTED": "...",
  "GHL_STAGE_ID_NO_SHOW": "...",
  "WEBHOOK_SECRET": "...",
  "CFG_CALENDAR_MAP": [{"ghl_calendar_id": "...", "op": 1, "prov": 1, "ghl_user_id": "..."}],
  "CFG_SCHEDULER_CLINIC": {"name": "Smile Dental", "phone": "...", "email": "..."},
  "CFG_SCHEDULER_MIN_NOTICE_HOURS": 24,
  "CFG_BLOCK_SHOW_OPERATORY": true
}
```

- The clinic still has to be listed in `CLINICS`. That stays a normal variable.
- A `SMILE__NAME` variable wins over the same name in the file. This is handy for a quick change without editing the file.
- A clinic one of whose files isn't valid JSON is **not started**. The log says `clinic_smile.json can't be read as JSON (...)`, and the other clinics carry on. On startup the log shows how many settings came from the file, never the values.
- One clinic's file is never read by another clinic.
- **Never put these files in your project folder or in GitHub.** They hold keys. Create them only in Render's Secret Files.

## Plan size

Each clinic uses about 40 MB idle and roughly 60 to 80 MB when busy.

| Clinics | Render plan |
|---|---|
| 1 to 5 | Starter, 512 MB |
| up to about 25 | Standard, 2 GB |

With the disk mounted at `/var/data`, each clinic keeps its files in its own folder.

---

# What each clinic can choose

Write each setting as `<ID>__<NAME>` for one clinic, or `<NAME>` to set it for all. The examples use the prefix `SMILE__`. JSON values are written exactly as shown.

## Calendars and chairs

| The clinic wants... | Setting |
|---|---|
| Its GHL calendars linked to its Open Dental chairs | `SMILE__CFG_CALENDAR_MAP = [{"ghl_calendar_id":"...","op":1,"prov":1,"ghl_user_id":"..."}, ...]`. Use one entry per chair. `ghl_user_id` is needed when GHL says *"The calendar is not an event calendar"*. |
| A chair NOT bookable online (still synced and blocked) | Add `"online": false` to that chair's entry |
| A custom chair name on the grey blocks | Add `"name": "Chair A"` to the entry. Without it, Open Dental's own chair name is used (Operatory 3, Hygiene Op 1). |
| No chair name on the grey blocks | `SMILE__CFG_BLOCK_SHOW_OPERATORY = false` |
| No patient names on the grey blocks (privacy) | `SMILE__CFG_BLOCK_DETAIL = minimal` (shows just "Busy (Open Dental) - Operatory 3") |
| Online bookings allowed on a time that's already taken | `SMILE__CFG_PREVENT_DOUBLE_BOOKING = false` (per chair: "Allow double booking" on the booking form's page). The clinic's own appointments are never moved, whatever this says |
| Moving a grey block in GHL must NOT move the appointment in Open Dental | `SMILE__CFG_GRAY_BLOCK_MOVES = false` (by default it does, usually within seconds; the block's length and chair too) |
| Leftover grey blocks never removed | `SMILE__CFG_CLEAN_STRAY_BLOCKS = false` |
| Clinic time zone | `SMILE__GHL_TIMEZONE = America/Vancouver` |

## Pipeline and card value

| The clinic wants... | Setting |
|---|---|
| Its pipeline and stages | `SMILE__GHL_PIPELINE_ID`, `SMILE__GHL_STAGE_ID_NEW_APPOINTMENT`, `SMILE__GHL_STAGE_ID_TREATMENT_STARTED`, `SMILE__GHL_STAGE_ID_NO_SHOW`, `SMILE__GHL_STAGE_ID_EXISTING_PATIENT`. Leave one empty to skip that move. |
| Card Value = fees of the visits the patient came to (default) | `SMILE__CFG_VALUE_MODE = fees` |
| Card Value = money actually paid in Open Dental | `SMILE__CFG_VALUE_MODE = payments` |
| How often payments and leads are re-checked | `SMILE__CFG_PAYMENT_CHECK_MINUTES = 15` (0 = never) |
| Nothing for the confirmation numbers (Arrived, Confirmed, ...) | Read from each clinic's Open Dental automatically. Only if that fails: `SMILE__CFG_OPENDENTAL_CONFIRMED_DEFNUMS = {"Arrived": 22}`. Never set it in config.py, because it would then apply to every clinic. |
| A different "arrived" word in Open Dental | `SMILE__CFG_TREATMENT_CONFIRMED_VALUE = Here` (whatever that clinic's Confirmed list says) |
| A broken appointment NOT marked No Show | `SMILE__CFG_NOSHOW_IF_BROKEN_AFTER_START = false` |
| The card kept when its appointment is deleted | `SMILE__CFG_DELETE_OPPORTUNITY_WHEN_APPOINTMENT_DELETED = false` |
| A different "Existing Patient" checkbox label | `SMILE__CFG_GHL_EXISTING_PATIENT_LABEL = "Returning Patient"` |

## Patient status tags

The server tags each GHL contact `od lead`, `od new patient` or `od existing patient`. These tags are how it still knows a new patient is new after a restart. Don't remove them. To correct a contact, add `od new patient`. To use other words, set `CFG_GHL_TAG_LEAD`, `CFG_GHL_TAG_NEW_PATIENT` and `CFG_GHL_TAG_EXISTING_PATIENT`.

## Open Dental defaults

| The clinic wants... | Setting |
|---|---|
| Default provider and chair for bookings with no calendar | `SMILE__CFG_OPENDENTAL_DEFAULT_PROV_NUM = 2`, `SMILE__CFG_OPENDENTAL_DEFAULT_OPERATORY = 3` |
| Default procedure attached to a booking | `SMILE__CFG_OPENDENTAL_DEFAULT_PROC_CODE = D0150` |
| Broken appointments NOT sent to the Unscheduled List | `SMILE__CFG_OPENDENTAL_BREAK_SEND_TO_UNSCHEDULED = false` |

## Online booking form

| The clinic wants... | Setting |
|---|---|
| Its name, phone, email and logo on the form | `SMILE__CFG_SCHEDULER_CLINIC = {"name":"Smile Dental","phone":"416-555-0100","email":"hi@smile.ca","logo":"https://..."}` |
| Its own appointment types | `SMILE__CFG_SCHEDULER_TYPES = [{"id":"cleaning","name":"Cleaning","minutes":60,"icon":"tooth"}, ...]`. Icons: tooth, alert, clipboard, user-plus. |
| Its opening hours (0 = Monday, a missing day = closed) | `SMILE__CFG_SCHEDULER_HOURS = {"0":[["09:00","17:00"]],"5":[["09:00","13:00"]]}` |
| Closed days | `SMILE__CFG_SCHEDULER_CLOSED_DATES = ["2026-12-25","2027-01-01"]` |
| Minimum notice before a booking | `SMILE__CFG_SCHEDULER_MIN_NOTICE_HOURS = 24` |
| How far ahead people can book | `SMILE__CFG_SCHEDULER_WINDOW_DAYS = 90` |
| Start times every 15 minutes instead of 30 | `SMILE__CFG_SCHEDULER_STEP_MINUTES = 15` |
| Its brand colour | `SMILE__CFG_SCHEDULER_COLORS = {"main":"#0a7d5a"}` |
| A thank-you page after booking | `SMILE__CFG_SCHEDULER_THANK_YOU_URL = https://smile.ca/thank-you` |
| "with Dr. Lee" on the review card | `SMILE__CFG_SCHEDULER_PROVIDER_NAME = Dr. Lee` |
| No GHL confirmation message to the patient | `SMILE__CFG_SCHEDULER_NOTIFY = false` |
| The form only working on its own website | `SMILE__CFG_SCHEDULER_ALLOWED_ORIGINS = ["https://smile.ca"]` |

## Telling the front desk about online bookings

| The clinic wants... | Setting |
|---|---|
| An email for each booking | `SMILE__CFG_SCHEDULER_ALERT_EMAILS = ["frontdesk@smile.ca"]`, plus the mailbox it is sent from: `SMILE__CFG_SMTP_HOST`, `SMILE__CFG_SMTP_PORT` (587), `SMILE__CFG_SMTP_USER`, `SMILE__CFG_SMTP_PASSWORD`, `SMILE__CFG_SMTP_FROM` |
| A message to Slack, Zapier or a GHL workflow | `SMILE__CFG_SCHEDULER_ALERT_WEBHOOK_URL = https://...` |
| Online bookings that use another patient's phone or email flagged | Automatic. The booking always goes through as its own contact (tag **Shared contact details**). The alert email starts with **[Please check]**, and the GHL contact note says **PLEASE CHECK**. The patient is never told anything about other patients. Without alert emails, a GHL workflow on the tag "Shared contact details" can send staff an internal notification. |
| Birth date and gender included in the alert | `SMILE__CFG_SCHEDULER_ALERT_DETAILS = full` |

## A clinic on Oryx instead of Open Dental

Times taken in Oryx are blocked in GHL, and online bookings stay in GHL and alert the front desk (except with `CFG_ORYX_WRITES`, below). Its busy blocks are titled `Busy (Oryx)` (Open Dental clinics keep `Busy (Open Dental)`).

New Oryx patients are added to GHL as contacts with the tag `Oryx patient`. Before going live, check the clinic's GHL workflows: one that starts on "contact created" or on a tag would now also run for these patients.

```
SMILE__CFG_PMS = oryx
SMILE__CFG_ORYX_USERNAME = ...    SMILE__CFG_ORYX_PASSWORD = ...    SMILE__CFG_ORYX_OFFICE = ...
```

No `OPENDENTAL_CUSTOMER_KEY` is needed for that clinic, but its **own Oryx login is required**: a clinic missing `ORYX_OFFICE`, `ORYX_USERNAME` or `ORYX_PASSWORD` is not started. Use the dedicated API user the office creates for Profound, never a staff member's login. The other required settings still apply.

In a secret file the same settings are `"CFG_PMS": "oryx"`, `"CFG_ORYX_OFFICE": "..."`, `"CFG_ORYX_USERNAME": "..."` and `"CFG_ORYX_PASSWORD": "..."`.

`ORYX_OFFICE` can be the whole address the clinic logs in at, copied from the browser (for example `https://abc.myoryx.ca/`). Canadian offices are on `.myoryx.ca`, others on `.myoryx.com`.

### Oryx pipeline (cards, stages and values)

Off by default. `"CFG_ORYX_PIPELINE": true` runs every Oryx appointment through the same pipeline code as Open Dental, so the same rules apply: one card per contact, cards never move backwards, existing patients go to the Existing Patient stage, values come from fees.

| Oryx | Card |
|---|---|
| Booked (Unconfirmed, Preconfirmed, Confirmed, Call, Left message, …) | A lead's card moves to **Appointment Booked** |
| Arrived, Ready To Be Seated, Seated, Ready For Doctor, In Treatment, Ready For Checkout | A new patient's card moves to **Treatment Started** (value $0 until checkout: Oryx only lists procedures once they change) |
| Checked out complete / incomplete | **Treatment Started**, value = the procedures completed at checkout |
| Removed after its start time (Oryx leaves No Show / Cancelled out of its report), or status No Show | A new patient's first visit: **No Show** |
| Removed before its start time (cancelled, rescheduled) | The card stays where it is |

- **Switching it on never floods the pipeline:** what is already booked at that moment is only followed for patients who already have a card (a lead). Every booking made after that gets a card, as with Open Dental.
- **Phones and emails** come from Oryx's patients report, read once a day plus the newest patients every 10 minutes. They stay in memory only. A booking whose patient was created minutes ago waits until the patient list has them, so no contact is made without phone and email.
- **Card value** = every checked-out visit since the card was created, up to 60 days back (`CFG_ORYX_PROC_LOOKBACK_DAYS`), including visits from before the pipeline was switched on. It is filled in at checkout (Oryx lists a visit's procedures once they're completed).
- New contacts get the tag `Oryx patient`. Check the clinic's GHL workflows first (contact created / tag added).
- `python tools/oryx_check_fees.py` checks against the real Oryx that each appointment's procedures and value are found.
- The busy blocks can be switched off with `"CFG_ORYX_BLOCKS": false`; our blocks are then taken off the calendar.
- **Follow-up pipelines** (any clinic): if the clinic's workflows move a lead's card to another pipeline (e.g. "No Answer (Follow-up)"), list it in `"CFG_GHL_FOLLOWUP_PIPELINE_IDS": ["<pipeline id>"]`. When that lead books, their card is found there and moved back to Appointment Booked in the main pipeline, instead of a second card being made.

### Oryx calendars: chairs, providers, or both

Oryx's appointments report has no chair field. The program works out the chair from the operatory schedule: the one chair where one of the appointment's providers is scheduled at that time. When it can't tell (a doctor scheduled in two chairs at once), the chair is shown as `Provider <id>`.

`CALENDAR_MAP` can hold two kinds of entry, and a clinic can use both:

```json
"CFG_CALENDAR_MAP": [
  {"op": "2",          "name": "Operatory 2", "ghl_calendar_id": "..."},
  {"op": "Provider 1", "name": "Operatory 2", "ghl_calendar_id": "<same as Operatory 2>"},
  {"provider": "1",    "name": "Dr. Mohamad", "ghl_calendar_id": "..."}
]
```

- **Chair** (`"op"`): the Oryx operatory ID. Run `python oryx_probe.py` to see them. An `"op": "Provider <id>"` entry decides where appointments go when their chair can't be worked out.
- **Provider** (`"provider"`, no `"op"`): every appointment of that provider is also blocked on this calendar. An appointment with two providers blocks both. Provider calendars are never used by the booking form to book into; the form books chairs only.

Every block moves and is removed together with its appointment. A provider taken off an appointment frees only that provider's calendar.

**A single calendar for the whole clinic:** give every chair the same `ghl_calendar_id`, and add a catch-all `"op": "*"` for any chair without its own entry (including appointments shown as `Provider <id>`):

```json
"CFG_CALENDAR_MAP": [
  {"op": "1",  "name": "Operatory 1", "ghl_calendar_id": "<the one calendar>"},
  {"op": "16", "name": "Operatory 6", "ghl_calendar_id": "<the one calendar>"},
  {"op": "*",  "ghl_calendar_id": "<the one calendar>"}
]
```

Each appointment is one block on that calendar, titled with its chair (`Busy (Open Dental) - Operatory 6 | ...`). The catch-all alone (`[{"op": "*", "ghl_calendar_id": "..."}]`) also works, but chairs then show only their number. With one calendar the booking form offers a time only when nothing in Oryx is booked at that time. The `"*"` entry is for Oryx clinics; Open Dental needs a real chair to write a booking into.

## How the code is organised: one folder per practice system

The GHL side is shared by every clinic: busy blocks, the booking form, the pipeline, contact matching and the multi-clinic server. Each practice management system (PMS) has its own adapter folder:

| Folder | System | How it works |
|---|---|---|
| `pms/opendental/` | Open Dental | Two-way. Open Dental sends events; bookings are written into it. |
| `pms/oryx/` | Oryx | Read-only (Oryx's API can't create appointments). Oryx is read every few seconds; online bookings stay in GHL and the front desk gets an alert. |

Each adapter declares what its system can do: whether it can write appointments, and whether it sends its own events. The shared code decides from that, never from the system's name. A clinic picks its system with `CFG_PMS` (`opendental` by default, or `oryx`).

**Adding another system later** (Dentrix, Eaglesoft, …) means adding one folder `pms/<name>/`, plus its name and required settings in `pms/__init__.py`. `pms/base.py` lists what an adapter must provide. Nothing else changes.

The old file names (`opendental_client.py`, `oryx_client.py`, `oryx_sync.py`, `oryx_probe.py`) still work, so scripts like `tools/list_ids.py` run as before.

## Oryx: bookings that go into it

Off by default. `"CFG_ORYX_WRITES": "test"` puts bookings made in GHL or on the booking form into Oryx, through the clinic's computer (the Profound program there must be 0.7.18 or newer), **only for the test patients** "Profound Test" and "Profound Run ...". Moving, confirming, cancelling or deleting such a booking in GHL then does the same in Oryx. Everybody else's bookings stay in GHL, exactly as without it. No other value switches it on.

- The GHL calendar must be linked to one chair (`"op"` in `CFG_CALENDAR_MAP`). The provider is the entry's `"prov"`, else whoever works in that chair that day in Oryx.
- A time the front desk took meanwhile stays theirs: the online booking is cancelled in GHL and the Problems page says to call the patient.
- The booking goes in as Unconfirmed, with a note that says what was booked ("Booked online: Dental Implants").
- The treatment goes in too when the service has a code (the Codes box on the booking form's page; it shows for an Oryx clinic only with this setting on). Use codes that are on the clinic's own treatment buttons in Oryx. A service without a code, or a code that needs a tooth: only the note, and the front desk adds the treatment.

## Oryx: how quickly changes appear

Oryx can't announce changes, so the server checks it itself:

| Setting | Default | What it does |
|---|---|---|
| `CFG_ORYX_POLL_SECONDS` | 2 | How often the server looks at the next few days |
| `CFG_ORYX_FAST_DAYS` | 14 | How many days ahead that quick check covers |
| `CFG_ORYX_FULL_SECONDS` | 60 | How often the whole booking window is checked |
| `CFG_ORYX_SLOWER` | 1 | 3 = everything three times slower: for when Oryx complains or the clinic's internet is slow |

Every look goes through the clinic's computer. Between 7 AM and 9 PM (clinic time) today is read every 3 seconds, tomorrow every 5, the rest of the week every 10, the second week every 20 and later days every minute; at night much less. That's about 30 MB a minute on the clinic's internet.

A new, moved or cancelled Oryx appointment reaches GHL within about 5 seconds for today and tomorrow, and within a minute for a day further ahead. The booking form refreshes about 3 seconds after that, and it also checks Oryx straight away when someone opens it. An appointment that seems to have disappeared is checked against the whole window before its busy block is removed, so a move to a later date is never mistaken for a deletion.

If Oryx answers "too many requests" (429) or "unavailable" (502/503/504), the server slows down: 30 s, 1, 2, 5, then 10 minutes between looks (longer if Oryx's Retry-After asks), and returns to every 5 seconds as soon as Oryx answers normally. To check less often all the time, set `"CFG_ORYX_SLOWER": 3`.

If Oryx can ever call an address when something changes, point it at `https://profound-connector.onrender.com/c/<id>/pms?secret=<that clinic's secret>` and changes will be copied at once.

## Whole-server settings (no prefix)

| Setting | What it does |
|---|---|
| `CLINICS` | The clinic ids, e.g. `demo,smile`. Remove it to go back to single-clinic mode. |
| `DEFAULT_CLINIC` | Which clinic answers addresses without `/c/<id>` |
| `DATA_DIR` | The disk folder. Each clinic gets `DATA_DIR/<id>/`. |
| `KEEPALIVE_MINUTES` | 10 by default, 0 = off. Done once for all clinics. |
| `OPENDENTAL_DEVELOPER_KEY` | Profound's developer key, shared |
| `PYTHON_VERSION` | 3.12.7 |
