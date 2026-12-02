# Moving the Render clinics into the dashboard (and their booking forms): design

Date: 2026-12-02. Status: waiting for Patrice's approval.

## Why

Welland and Aroma (Open Dental) and Mississauga (Oryx) are set up on Render: a Secret File `clinic_<id>.json`
and `<ID>__NAME` variables. A Render value always wins over the dashboard, so their settings (hours, visit types,
lunch breaks) can only be changed by editing files on Render. Patrice wants every clinic managed from the
dashboard, the way the clinics added there are, including the booking forms built on Dec 1-2.

## Decisions (Patrice, Dec 2)

- After a move the **dashboard is the only place** the clinic's settings live: its Secret File and its Render
  variables are deleted by Patrice, by hand, after the move.
- Move Welland, Aroma and Mississauga (the Demo is already on the dashboard).
- Each clinic's **current booking form moves too**, as its first form; nothing changes for patients.
- Forms in Open Dental clinics **keep working as today**: they book into chairs, the GHL calendar follows the chair.
  Mississauga (Oryx, read-only) books into a GHL calendar, like booking-only clinics.
- "Do it carefully, make no mistakes": the move must not change what a live clinic does.

## Approaches considered

- **A. A "Move to the dashboard" page per Render clinic (picked).** Copies, shows, verifies; one clinic at a time.
- B. A one-time Render Shell script for all three: nothing to see on the dashboard, harder to check and redo.
- C. Let the dashboard win over Render: two places for settings stay; Patrice chose the dashboard only.

## Part 1: the move (this part ships first, tried on one clinic)

### What is copied

- Every setting the clinic has **of its own**: the lines of its Secret File, and its `<ID>__NAME` Render variables
  (a variable wins over the file, as the launcher does it). Names are kept exactly as written (`GHL_LOCATION_ID`
  and `CFG_GHL_LOCATION_ID` both stay as they are). Shared settings (no clinic prefix, e.g. the Open Dental
  developer key, `GHL_APP_CLIENT_ID`) are not the clinic's and stay on Render.
- Its keys already in the encrypted store ("move keys", `keys_secret`), where the file / variables don't have them.
- **Secret values** go to the clinic's encrypted settings (`settings_secret`), never to the plain settings: any name
  containing KEY, TOKEN, SECRET, PASSWORD or USERNAME (OPENDENTAL_CUSTOMER_KEY, WEBHOOK_SECRET, GHL_PRIVATE_TOKEN,
  ORYX_USERNAME, ORYX_PASSWORD...). Nothing is ever shown: the page shows names and where each came from only.
- **Nothing is added.** Unlike "Add a clinic", no default is written: no GHL_AUTH=app, no GHL_EVENTS=app, no empty
  calendar list, no Integration start, and no new webhook secret. A setting the clinic didn't have stays unset, so
  config.py's default keeps applying exactly as today.
- The GHL connection: a clinic on the private token keeps its token (copied as a secret); a clinic on the app
  (Aroma) keeps its stored connection (it is kept under the clinic's id, which doesn't change).
- Registry entry: name = its booking-form clinic name (SCHEDULER_CLINIC name) or its id; practice system = its
  PMS setting (default Open Dental); `moved_from_render` = who and when.

### The steps on the page

1. **Preview** (read-only): every setting name, where it comes from (Secret File / Render variable / encrypted
   store), plain or secret; and any problem that stops the move (a name the launcher wouldn't read, an unreadable
   Secret File, the clinic already moved).
2. **Move** (Profound admin, typing the clinic id to confirm): writes the registry entry and the encrypted settings.
   The clinic **keeps running unchanged**: Render still wins until its lines are deleted, and the copied values are
   identical. The audit log records it.
3. **What to delete on Render**: the Secret File name, the variable names, and the clinic's name in CLINICS
   (optional: a moved clinic starts from the dashboard anyway).
4. **Check**: compares, setting by setting, what the clinic will use from the dashboard with what it uses now; lists
   any difference (never values) and which Render lines are still there. "Ready: nothing left on Render" when done.
   After the lines are deleted, a Manual Deploy restarts it from the dashboard with the same values.

### Undo

Before the Render lines are deleted, the move can be undone (the registry entry and its encrypted settings are
removed; the clinic never stopped using Render). After deletion, the Secret File backup (Patrice's private copy) is
the way back.

### After the move

The clinic is a dashboard clinic: Setup, Online booking (its Visit types, hours, chairs, closed dates, now saved in
the dashboard), its usual tabs (Results, Numbers, Pipeline, Appointments, Contacts, ⚙ menu) unchanged.

## Part 2: booking forms for Open Dental and Oryx clinics (after Part 1)

- On the move, the clinic's current form becomes **Form 1** (title = clinic name, all its visit types, the clinic's
  hours). Its website code keeps opening it (a code without a form name opens the first form).
- Open Dental clinics: the Online booking tab keeps **Visit types** (chair preference and procedure codes per
  service, as today) and adds **Forms**: each form ticks services, picks its **chairs**, its hours (the clinic's,
  which may follow the Open Dental schedule, or its own) and an optional lunch break. The GHL calendar follows the
  chair, as today.
- Mississauga (Oryx): its forms pick a GHL calendar, as booking-only forms do.
- Its own design details are settled in its own plan, after Part 1 is live.

## Non-goals

Changing how any clinic syncs; moving shared Render settings; deleting anything on Render automatically.

## Left to the builder

The page layout and wording; how the comparison is shown.
