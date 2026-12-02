# Booking Forms for Open Dental Clinics (Part 2) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax.

**Goal:** Open Dental clinics run from the dashboard get several booking forms that pick chairs, hours and a break.
**Spec:** docs/superpowers/specs/2026-12-02-move-render-clinics-design.md ("Part 2 in detail")

## Global Constraints
- A clinic with no forms behaves exactly as today. Form 1 (`main`, types "*", ops [], hours null) keeps today's form.
- Saving/deleting an Open Dental form writes only CFG_SCHEDULER_FORMS (never CALENDAR_MAP / SCHEDULER_TYPES / GHL hours).

## Review Focus
1. No forms: availability and booking identical to today for an Open Dental clinic.
2. Form 1 ("*", all chairs): identical to today (preferred chair first, OD schedule days).
3. A form's chairs: a busy chair of the form is never swapped for a free chair outside it.
4. Own hours override Open Dental schedule days; the clinic's hours keep them.
5. A Render (not moved) Open Dental clinic: no Forms section, editor 404.

### Task 1: scheduler — forms for Open Dental clinics
Files: scheduler.py; Test: test_booking_forms.py (new section).
- [ ] Tests for Review Focus 1-4 (+ "*" types, ops limits, want_op inside ops). Fail, implement, pass, suite.

### Task 2: model — chairs mode
Files: dashboard/booking_forms.py; Test: test_booking_forms_dash.py.
Produces: `parse(..., mode="calendar"|"chairs", bookable=[ops])`; `form1(name) -> dict`; `settings_for(forms, catalog, chairs=False)`.
- [ ] Tests: all types → "*"; ops subset of bookable (unknown refused); none ticked → []; no calendar needed; settings_for chairs → only CFG_SCHEDULER_FORMS. Fail, implement, pass.

### Task 3: screen
Files: dashboard/app.py, templates booking.html, booking_form.html; Test: test_booking_forms_od_screen.py.
- [ ] Tests: Forms card under Visit types (moved OD clinic), Form 1 shown with the current code; first new form saves [main, new];
  CALENDAR_MAP / SCHEDULER_TYPES unchanged, no GHL hours call; editor shows chairs not calendars, no new-service rows;
  edit Form 1; delete keeps others; Render OD clinic 404. Fail, implement, pass, suite, zip.
