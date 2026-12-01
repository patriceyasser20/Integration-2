# Several Booking Forms per Booking-Only Clinic Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A booking-only clinic can have any number of booking forms, each with its own services, GHL calendar,
hours, title and colour, made by the Profound admin on the Online booking tab, each with its own website code.

**Architecture:** One clinic setting `SCHEDULER_FORMS`. The widget names its form (`widget.js?form=<id>`) and sends
`form` on every call; `scheduler.py` resolves the form per request and limits types, hours and calendar to it.
The dashboard edits the forms through a small model module (`dashboard/booking_forms.py`) and new routes.

**Tech Stack:** Python 3.12, Flask, Jinja, vanilla JS widget (shadow DOM). Tests: plain `python test_x.py` scripts run
by `run_tests.py`.

**Spec:** docs/superpowers/specs/2026-12-01-booking-forms-design.md

## Global Constraints

- Only clinics with no practice system (`not pms.capabilities().has_pms`) use forms; Open Dental / Oryx unchanged.
- Form record: `{"id","name","title","color","types":[type ids],"calendar":{"ghl_calendar_id","name","ghl_user_id"},"hours": null|{"0":[["HH:MM","HH:MM"]],...}}`; `hours` null = the clinic's `SCHEDULER_HOURS`.
- Unknown / missing `form` → the clinic's first form; no forms → "Online booking isn't set up yet."
- `CALENDAR_MAP` = the forms' calendars, each `{"op":"*","name","ghl_calendar_id","ghl_user_id"}`, rewritten on every save.
- Forms screens: Profound admin only (`needs("connect")`). Website code: `<div id="od-scheduler-<id>"></div><script src="<base>/c/<cid>/scheduler/widget.js?form=<id>"></script>`.
- Icons: exactly the widget's four: tooth, user-plus, alert, clipboard.

## Review Focus

1. A form whose calendar was deleted in GHL → its times come back empty and booking says the time is taken; never a 500.
2. Two forms on one website page → each mounts in its own div; the old `id="od-scheduler"` still works for an old embed.
3. A service ticked on two forms → one service (same id, same minutes), offered by both.
4. Deleting a form whose code is on the website → the old link falls back to the first form (or "not set up").
5. A form id typed into a URL that doesn't exist → first form, not an error page.

---

## Part A — the booking form

### Task 1: scheduler resolves the form

**Files:** Modify `scheduler.py`, `booking_card.py`. Test: `test_booking_forms.py` (new).

**Interfaces:**
- Produces: `scheduler._forms() -> list[dict]`; `scheduler._form(form_id: str|None) -> dict|None` (first form when unknown; None when the clinic has a PMS or no forms); `_types()`, `_windows(day)`, `_free_calendar(...)` honour the current request's form (`flask.g.booking_form`, set by `_use_form(form_id)` at the start of config / availability / book / book_many); `/scheduler/config` adds `title`, `form`, and `colors.main` = the form's colour; `booking_card.record(start, type_name, name, form_name="")` adds `"form"`.

- [ ] Step 1: tests in `test_booking_forms.py` (config.PMS="ghl_only", two forms, a fake busy dict):
  `_form("emergency")["id"]=="emergency"`; `_form("nope")["id"]==first`; `_form(None)["id"]==first`;
  with no forms: config answers `error` "Online booking isn't set up yet." and availability 503;
  under form "emergency": `[t["id"] for t in _types()]==["emergency"]`; `_windows(Tue)` = its own hours;
  under form "services" (hours null): `_windows(Tue)` = `SCHEDULER_HOURS`;
  `_free_calendar(busy, s, e)` returns the form's calendar only, None when that calendar is busy even if the
  other form's calendar is free; `/scheduler/config?form=emergency` → its title, colour, only its types;
  a booking with `form` "emergency" is created on CAL-EM with its `ghl_user_id`; a type not on the form → 400;
  bookings.json line has `"form": "Emergencies"`; Open Dental clinic: `_form(...)` is None and `_types()` unchanged.
- [ ] Step 2: run `python3 test_booking_forms.py` → FAIL.
- [ ] Step 3: implement in `scheduler.py` (form read from `request.args["form"]` or the JSON body's `"form"`).
- [ ] Step 4: run it → `all passed`; `python3 run_tests.py` → 0 failed.

### Task 2: the widget names its form

**Files:** Modify `scheduler_widget.js`, `scheduler.py` (`/scheduler` page passes `?form=` to its script). Test: `test_booking_forms.py`.

**Interfaces:** Produces: widget reads `form` from its script's `?form=`; mounts in `#od-scheduler-<form>` else `#od-scheduler`; sends `form` on `/config`, `/availability`, `/book_many`; shows `cfg.title` as the heading when set.

- [ ] Step 1: tests (source checks): widget has `searchParams.get("form")`, `"od-scheduler-" + FORM`, `"&form="` on
  availability, `form: FORM` in the book body, `cfg.title`; `/scheduler?form=emergency` page's script src ends `widget.js?form=emergency`; an unsafe form value is dropped from the page (`[a-z0-9-]` only).
- [ ] Step 2–4: fail, implement, pass; full suite 0 failed. Zip Part A.

## Part B — the dashboard

### Task 3: the forms model

**Files:** Create `dashboard/booking_forms.py`. Test: `test_booking_forms_dash.py` (new).

**Interfaces:** Produces:
`load(settings: dict) -> list[dict]`; `make_id(name: str, taken: set) -> str` (lowercase a-z0-9 and "-", ≤30, "form" if empty, "-2".. when taken);
`parse(form: MultiDict, catalog: list[dict], calendars: dict[id->{name,user,team}], old: dict|None) -> (record, catalog, error)`
— ticks `type_<id>`, new services `new_name_<i>`/`new_min_<i>`/`new_icon_<i>`, `hours_mode` "clinic"|"own" with `open_<d>/from_<d>/to_<d>`, `calendar`, `title`, `color`, `name`;
`settings_for(forms, catalog) -> dict` → `{"CFG_SCHEDULER_FORMS","CFG_SCHEDULER_TYPES","CFG_CALENDAR_MAP"}`;
`embed(base: str, cid: str, form_id: str) -> {"link","code"}`.

- [ ] Step 1: tests: make_id("Emergencies!",{})=="emergencies", taken → "emergencies-2"; parse refuses: no name, no
  service, no calendar, a calendar with no team member, own hours with none open, minutes outside 5–480, an icon
  not of the four; a new service gets a fresh id and joins the catalog; a ticked existing service keeps its id;
  editing keeps the form id; settings_for builds CALENDAR_MAP from the forms (one entry per calendar); embed code exact.
- [ ] Step 2–4: fail, implement, pass.

### Task 4: the Forms screen

**Files:** Modify `dashboard/app.py`, `dashboard/templates/booking.html`; create `dashboard/templates/booking_form.html`. Test: `test_booking_forms_dash.py`.

**Interfaces:** Consumes Task 3. Produces routes (Profound admin, ghl_only clinics added from the dashboard):
`GET/POST /<system>/<cid>/booking/forms/new`, `GET/POST /<system>/<cid>/booking/forms/<fid>`, `POST …/<fid>/delete`.

- [ ] Step 1: tests: booking-only Online booking tab shows "Forms" + "Add form" and no "Visit types"; Open Dental tab unchanged; editor shows the four icon SVGs as radio choices, the calendars, "Create a new calendar", clinic/own hours; saving creates the form, restarts the clinic, sets its hours on its calendar (own hours or the clinic's), shows the link and code with Copy; edit keeps the id; delete removes it and rewrites CALENDAR_MAP; a clinic admin gets 403 on the editor; "new calendar" option creates it in GHL with the chosen user.
- [ ] Step 2–4: fail, implement, pass; full suite.

### Task 5: Bookings tab shows the form; docs

- [ ] Bookings table gets a "Form" column (blank for old lines); `docs/how-it-works.md` paragraph; full suite; zip Part B.
