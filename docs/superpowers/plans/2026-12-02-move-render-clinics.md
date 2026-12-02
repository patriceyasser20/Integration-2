# Moving the Render Clinics into the Dashboard — Part 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Profound admin can move a Render clinic (Secret File + `<ID>__` variables) into the dashboard's registry
without changing anything the clinic does, then see what to delete on Render and check nothing differs.

**Architecture:** A new module `clinic_move.py` (next to `clinic_registry.py`) collects the clinic's own settings
exactly as the launcher does, copies them (plain vs secret) into the registry without adding defaults, compares,
lists leftovers and can undo. A dashboard page `/dashboard/clinics/<cid>/move` drives it.

**Tech Stack:** Python 3.12, Flask/Jinja, the vault (SQLite in tests). Tests: plain scripts via `run_tests.py`.

**Spec:** docs/superpowers/specs/2026-12-02-move-render-clinics-design.md

## Global Constraints

- Never show, log or return a setting's value: names and sources only.
- Secret = a name containing KEY, TOKEN, SECRET, PASSWORD or USERNAME → `settings_secret`; the rest → plain.
- Nothing added on a move: no default, no new webhook secret; names kept exactly as written.
- Undo never deletes the clinic's GHL connection (`ghl_oauth`), and is refused once the Render lines are gone.
- Profound admin only (`needs("connect")`); the move needs the clinic id typed to confirm.

## Review Focus

1. The clinic's process environment is identical before the move, after it, and after the Render lines are deleted.
2. A key only in the encrypted store ("move keys") is carried over.
3. A Render variable that differs from the Secret File: the variable's value is the one copied (it wins today).
4. Shared settings (no prefix) never copied; another clinic's prefixed variables never copied.
5. A clinic already moved, unknown, or with an unreadable Secret File: refused with the reason.

---

### Task 1: `clinic_move.py`

**Files:** Create `clinic_move.py`; Test `test_clinic_move.py`.

**Interfaces (produces):**
`is_secret(name) -> bool`; `collect(cid, environ) -> {name: (value, source)}` (source "Secret File" | "Render
variable" | "encrypted store"); `preview(cid, environ) -> {"rows": [{"name","source","secret"}], "problems": [str]}`;
`move(cid, who, environ) -> str` ("" or why not); `leftovers(cid, environ) -> {"file": path|None, "variables": [names]}`;
`differences(cid, environ) -> [names]`; `undo(cid, who, environ) -> str`.

- [ ] Tests (temp vault + CLINIC_SETTINGS_DIR): the Review Focus 1-5 lines; preview rows/sources/secret flags and no
  value anywhere in its output; move writes pms/name/moved_from_render, plain vs secret split, WEBHOOK_SECRET unchanged,
  no CFG_GHL_AUTH / CFG_CALENDAR_MAP / CFG_INTEGRATION_START added; differences() == [] after the move; leftovers
  lists the file and the variables, then none after they're deleted; undo works before deletion (ghl_oauth kept),
  refused after; Oryx clinic: pms oryx, its login secret.
- [ ] Fail, implement, pass; full suite.

### Task 2: the dashboard page

**Files:** Modify `dashboard/app.py`, `dashboard/templates/clinic_tabs.html` (⚙ "Move to the dashboard" for a Render
clinic, Profound admin); create `dashboard/templates/clinic_move.html`. Test `test_clinic_move.py`.

- [ ] Tests: GET shows names/sources, never values; a clinic admin gets 403; POST without the typed id changes
  nothing; POST with it moves, then the page lists what to delete on Render and "Check"; undo button works before
  deletion; a dashboard clinic's page says it's already on the dashboard.
- [ ] Fail, implement, pass; full suite; docs; zip.
