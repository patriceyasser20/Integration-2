# Several booking forms per booking-only clinic: design

Date: 2026-12-01. Status: waiting for Patrice's approval.

## Why

A clinic with no practice system (booking-only, `PMS=ghl_only`) wants more than one booking form on its
website. Example: an **emergency** form placed in one spot, whose bookings go to an "Emergencies" calendar in GHL,
and a **services** form placed elsewhere and looking different, whose bookings go to another calendar. Patrice
(Profound admin) sets the forms up himself from the dashboard, then pastes each form's code into the website.

## Goals

- Any number of forms per booking-only clinic. Each form has: a staff name, a patient-facing title, an accent
  colour, its services (visit types), one GHL calendar, and its hours: the clinic's opening hours or its own.
- A **Forms** section on the clinic's Online booking tab: **Add form**, **Edit**, **Delete**, and for each form
  its link and its two lines of website code with **Copy** buttons.
- Services: tick a service already on the clinic, or type a new one (name, minutes) and choose its icon by
  clicking the real pictures the form shows (tooth, new patient, emergency, consultation).
- Calendar: pick one of the clinic's GHL calendars, or create one on the spot (as on Setup step 3).
- A form's times are its own calendar's free times within its hours: an emergency booking never blocks a
  services time, and the other way round.
- Each booking still gets its card in Appointment Booked and its line on the Bookings tab (which shows the form).

## Non-goals

- Open Dental and Oryx clinics: unchanged (one form, as today).
- Different booking rules per form (notice, how far ahead, step between times): the clinic's, for all forms.
- Patients moving between forms on one page.

## Anti-goals

- A website that already uses the clinic's link must not break.
- No form's bookings may land in another form's calendar.

## Decisions (Patrice)

- Forms screen in the dashboard (not a JSON setting), for the **Profound admin** only (Dec 1).
- Hours per form: chosen when the form is made: the clinic's opening hours, or its own (Dec 1).
- Icons: chosen from the real pictures (Dec 1).
- **No default form:** the "Visit types" section is replaced by "Forms" for booking-only clinics (Dec 1).

## Approaches considered

1. **Forms as one clinic setting, the widget names its form (picked).** `SCHEDULER_FORMS` holds the forms; the
   website code is `widget.js?form=<id>`; the widget passes `form=<id>` on config, availability and booking; the
   server limits types, calendar and hours to that form. One clinic process, one set of settings, every existing
   rule (notice, holds, overlaps, the card) reused.
2. One clinic per form (a "Bright Smile – Emergency" clinic): no new code, but two GHL connections, two
   pipelines' settings, two Bookings lists for one clinic. Rejected: it splits one clinic in the dashboard.
3. One form with a service picker that routes by service to a calendar: no second form on the website, so it
   can't sit in two places with two looks. Rejected: not what the clinic asked for.

## Design (approach 1)

- Setting `SCHEDULER_FORMS` (JSON list, saved in the clinic's settings like `CALENDAR_MAP`):
  `{"id": "emergency", "name": "Emergencies", "title": "Book an emergency visit", "color": "#c0392b",
    "types": ["emergency"], "calendar": {"ghl_calendar_id": "...", "name": "...", "ghl_user_id": "..."},
    "hours": null | {"0": [["08:00", "11:00"]], ...}}`
  `id`: made from the name, unique in the clinic, never changes (it is in the website code).
- `SCHEDULER_TYPES` stays the clinic's list of services; a form lists the ids it offers. A service on two forms is
  the same service. `CALENDAR_MAP` = the forms' calendars (kept in step on every save), so everything that reads
  it (busy times, the connection check) keeps working.
- The booking form: `/scheduler/config?form=…`, `/availability?form=…`, `/book(_many)` with `form` →
  the form's types only, its calendar only (busy times and the calendar booked into), its hours (`hours` null =
  the clinic's), its title and colour. Unknown or missing `form`: the clinic's **first** form (so an old link
  keeps working); no forms yet: "Online booking isn't set up yet."
- Links: page `…/c/<id>/scheduler?form=<form id>`; website code
  `<div id="od-scheduler"></div><script src="…/c/<id>/scheduler/widget.js?form=<form id>"></script>`.
  Two forms on one page: each gets its own `div` id (the code shown already has it).
- Saving a form restarts only that clinic (as saving Online booking does now); the hours are also set on the
  form's GHL calendar (as Online booking does now).
- Bookings list (`bookings.json`): each line also records the form's name.

## Left to the builder

The editor's exact layout, the colour picker (a plain colour input), the wording of messages, how the form id is
made from the name.
