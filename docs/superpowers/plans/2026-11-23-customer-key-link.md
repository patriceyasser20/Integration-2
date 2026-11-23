# Customer key link: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Profound admin makes a 48-hour link from a dashboard clinic's Setup page. The clinic opens it without
signing in and finds its Open Dental customer key, a 4-step picture guide for adding it, an eConnector guide with
pictures, and a **Test my key** button.

**Architecture:**
- **`dashboard/keylinks.py`:** keeps one link per clinic in `<DASHBOARD_DIR>/key_links.json`. Only the code's
  SHA-256 is stored.
- **`dashboard/odkey.py`:** asks Open Dental one small question to test a key.
- **`dashboard/app.py`:** gets 3 admin routes (make, cancel, plus the state shown on Setup) and 2 public routes
  (the guide page and its test).
- **Pictures:** 10 hand-drawn SVGs in `dashboard/static/keyguide/`.
- **Copy button:** `dashboard/static/keyguide.js`. There are no inline scripts, because of the dashboard's
  Content Security Policy.

**Tech Stack:** Flask blueprint `dashboard`, Jinja, `requests`, plain JS, SVG. Tests are plain-assert scripts run
with `python test_x.py`, like the rest of the project.

**Spec:** `docs/superpowers/specs/2026-11-23-customer-key-link-design.md`

## Global Constraints
- The link lasts **48 hours** (`LINK_HOURS = 48`). One live link per clinic; making a new one replaces the old.
- The code is `secrets.token_urlsafe(32)`. Only `hashlib.sha256(code).hexdigest()` is stored. Compare with
  `hmac.compare_digest`.
- Only Open Dental clinics added from the dashboard: `_added_here(cid)` and `pms == "opendental"`, with a customer
  key saved. Making or cancelling a link needs the screen `"connect"` (Profound admin).
- The key is read only at render time, with `clinic_registry.effective(cid, "OPENDENTAL_CUSTOMER_KEY")`. The
  developer key comes from `effective(cid, "OPENDENTAL_DEVELOPER_KEY")`. Neither key is ever logged, put in the
  audit log, or written to `key_links.json`.
- **Guide page headers:**
  - `X-Robots-Tag: noindex, nofollow`
  - `Referrer-Policy: no-referrer`
  - `Cache-Control: no-store` (already set for everything)
  - `<meta name="robots" content="noindex">`
- **When the link doesn't work:** expired, cancelled and unknown codes all get the same page with status 404:
  "This link has expired. Ask Profound for a new one."
- **Test my key** runs at most 5 times per minute per link. Past that it answers "Too many tries: wait a minute."
- **Audit actions, exactly:** `"made a key link"`, `"cancelled a key link"`, `"key link opened"`, `"key tested"`.
  The details hold the clinic id, plus "ok" / "failed" for a test.
- **Wording:** plain words, with no code names on any page (`test_ui`'s check applies).
- **Line endings:** files that already use CRLF keep it.

## Review Focus
1. **A link opened after the clinic was removed** shows the expired page with 404, never a 500 or an empty page.
   Test in Task 3.
2. **The key changed after the link was made** shows the key saved now. Test in Task 3.
3. **A code with odd characters or a very long one** gets the 404 page, never an error. Test in Task 1.
4. **An Open Dental timeout or no answer** gives a plain message ("Open Dental didn't answer: try again in a
   minute"), never a stack trace. Test in Task 2.
5. **A clinic admin, viewer or Profound staff member posting to make or cancel** gets 403, and nothing changes.
   Test in Task 3.

---

### Task 1: Link storage (`dashboard/keylinks.py`)

**Files:** Create `dashboard/keylinks.py`. Test in `test_keylinks.py`, which covers Tasks 1 to 3.

**Interfaces (Produces):**
- `make(cid: str, who: str, now: float | None = None) -> str`: returns the code and replaces any old link.
- `find(code: str, now: float | None = None) -> str | None`: returns the cid while the link is live, else None.
- `cancel(cid: str) -> bool`
- `state(cid: str, now: float | None = None) -> dict | None`: returns `{made, made_by, expires, opened, tested,
  test_ok, test_msg, live}`, all times in epoch seconds.
- `mark_opened(cid: str)` and `record_test(cid: str, ok: bool, msg: str)`
- `allow_test(cid: str, now: float | None = None) -> bool`: the 5-per-minute limit, kept in memory.
- `LINK_HOURS = 48`

- [ ] **Step 1: Write the failing tests** in `test_keylinks.py`, with the same environment setup as `test_ui.py`.
  The assertions:
  - `c = make("od1", "boss")`, `len(c) >= 40`, `find(c) == "od1"`;
  - `"key_links.json"` contains no `c`;
  - `find(c, now=time.time() + 48*3600 + 1) is None`;
  - `c2 = make("od1", "boss")` gives `find(c) is None` and `find(c2) == "od1"`;
  - `cancel("od1")` gives `find(c2) is None`;
  - `find("")`, `find("x"*5000)` and `find("../../etc")` are all None;
  - after `allow_test` is called 5 times at the same `now`, the 6th is False, and it is True at `now + 61`.
- [ ] **Step 2:** Run `python test_keylinks.py`. Expected: ImportError.
- [ ] **Step 3: Implement.** Save atomically (`.tmp` + `os.replace`). The file path comes from `store._path`.
- [ ] **Step 4:** Run the tests. Expected: Task 1's lines print "ok".

### Task 2: Testing a key against Open Dental (`dashboard/odkey.py`)

**Interfaces (Produces):** `check(dev_key: str, cust_key: str) -> tuple[bool, str]`. It sends
`GET https://api.opendental.com/api/v1/preferences?PrefName=PracticeTitle` with the header
`Authorization: ODFHIR {dev}/{cust}` and `timeout=20`. The module-level `requests` is replaceable in tests.

What it returns:
- **200:** `(True, "Connected to <PracticeTitle>.")`, or "Connected." when no title comes back;
- **401 or 403:** `(False, "Open Dental doesn't know this key yet: check steps 3 and 4 (Add Key, then Save) and that Enabled is ticked.")`;
- **400, or a body that mentions "eConnector":** `(False, "Open Dental can't reach your office: the eConnector isn't answering. See \"Keep the eConnector running\" below.")`;
- **a timeout or connection error:** `(False, "Open Dental didn't answer: try again in a minute.")`;
- **anything else:** `(False, "Open Dental answered with an error (HTTP <code>). Try again, or tell Profound.")`.

- [ ] **Step 1:** Add tests to `test_keylinks.py` with a fake `requests`, one per row above. Also assert that the
  sent header is exactly `ODFHIR DEV/CUST`.
- [ ] **Step 2:** Run the tests. Expected: they fail.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Run the tests. Expected: they pass.

### Task 3: Routes, the Setup card, the guide page

**Files:**
- **Modify:** `dashboard/app.py`, which gets these routes:
  - `POST /clinics/<cid>/key-link` and `POST /clinics/<cid>/key-link/cancel`: `@needs("connect")` and the CSRF check
    (the same one as the other Setup POSTs); both redirect to Setup;
  - `GET /key/<code>`: public;
  - `POST /key/<code>/test`: public; it shows the result on the same page.
- **Modify:** `dashboard/templates/clinic_setup.html`, in the step 1 card, for Open Dental only:
  - **with a key and no live link:** **Make a link for the clinic**;
  - **with a live link:** the link in a read-only box, **Copy**, the expiry in "in 47 h" form, Opened yes/no,
    Last test ok/failed and its message, and **Cancel link**;
  - **just after making a link:** the full URL shows only right then (it is passed through the redirect as a
    one-time flash). After that the card says "Link made: copy it now, it isn't shown again" and offers
    **Make a new link**.
- **Create:** `dashboard/templates/key_guide.html`. It does not extend `dash_base.html` (no sidebar, no user), but
  reuses its colour tokens with a light/dark `prefers-color-scheme`. It has:
  - a header with the Profound mark and the clinic name;
  - the key in a monospace box with a **Copy** button (`data-copy`);
  - "Steps 1–4" with pictures 01–04;
  - **Test my key**: a form POST, with the result shown;
  - "Keep the eConnector running" with pictures 05–10 and the text from the spec;
  - the expiry time.
- **Create:** `dashboard/templates/key_expired.html`.
- **Create:** `dashboard/static/keyguide.js`: the copy button (`navigator.clipboard.writeText`), which shows
  "Copied". If the clipboard is blocked, it selects the text instead.
- **Create:** `dashboard/static/keyguide/01-setup-menu.svg` … `10-install.svg`. These are simple window drawings:
  grey frame, title bar, the menu or buttons named in the spec. The control to click gets a 3 px `#3B82F6` outline
  and a numbered badge. Each is under 6 KB, with no external fonts.

**Interfaces (Consumes):** Task 1 (`make`, `find`, `cancel`, `state`, `mark_opened`, `record_test`, `allow_test`);
Task 2 (`check`).

- [ ] **Step 1: Write the failing tests** in `test_keylinks.py`, with a dashboard clinic registered through
  `clinic_registry.add` (as in `test_booking.py`):
  - the Setup page shows no button without a key, and shows the button once a key is saved;
  - a clinic admin, a viewer and Profound staff POSTing to make or cancel get 403, and `state()` stays None;
  - after the admin makes a link:
    - the URL is in the redirected page once, and not on a reload;
    - `GET /dashboard/key/<code>` is 200 and contains the key, "Setup", "Advanced Setup", "API", "Add Key",
      "eConnector Service" and `noindex`;
    - the headers have `X-Robots-Tag` and `Referrer-Policy: no-referrer`;
    - "key link opened" is in the audit log, and Setup then shows "Opened";
  - after the key is changed with `clinic_registry` settings, the page shows the new key;
  - Test with a stubbed `odkey.check` returning `(True, "Connected to X.")`: the page shows it, the audit log
    has "key tested" with "ok", and Setup shows "Connected to X.";
  - the 6th test inside a minute shows "Too many tries";
  - cancelling, an expired link (`time` moved forward) and a random code all give 404 with "has expired" and
    without the key;
  - a removed clinic (its registry entry deleted) gives the 404 page;
  - the key is not in `audit.jsonl` or `key_links.json`, and none of the 10 pictures returns a 404.
- [ ] **Step 2:** Run the tests. Expected: they fail.
- [ ] **Step 3: Implement** the routes, templates, JS and SVGs.
- [ ] **Step 4:** Run `python test_keylinks.py`, `test_ui.py`, `test_dashboard.py` and `test_clinic_form.py`.
  Expected: all PASSED.

### Task 4: Check and deliver
- [ ] **Step 1:** Run every dashboard test (`test_*.py`). All must say PASSED.
- [ ] **Step 2:** Use a browser with sample data (desktop 1366 px and phone 390 px, dark and light):
  - the Setup card before, during and after a link;
  - the guide page;
  - the expired page;
  - a click on Copy (the clipboard holds the key) and a click on Test (with the stub).
  There must be no console errors and no sideways scrolling on the phone.
- [ ] **Step 3:** Confirm each file's path in the user's project: `dashboard/…`, the tests at the root, and the
  spec and plan under `docs/superpowers/`. Build the zip and the full deploy commands. Give `git diff --stat`
  numbers for the files the user already has: `app.py` and `clinic_setup.html`.
