
A two-way sync between **Open Dental** (practice software) and **GoHighLevel (GHL)** (agency CRM), plus an
online booking form for the clinic's website. It runs as one small web server and reacts to changes as they
happen instead of polling.

How the parts fit together, and where to look when something goes wrong: [docs/how-it-works.md](docs/how-it-works.md).

## What it does

- **Leads and cards:** a new lead sits in a lead stage at $0. When the patient books, a new patient's card moves
  to *Appointment Booked*. When the appointment is *Arrived* or *Complete*, the card moves to *Treatment Started*
  and the procedure fees are added as its value. Cards never move backwards, except out of *No Show*.
  Existing patients get no value.
- **Calendars:** every Open Dental appointment appears in GHL as a "Busy (Open Dental)" block. A booking made
  in GHL creates the appointment in Open Dental. Missed, Cancelled and Showed statuses sync both ways, and a
  deleted appointment disappears on the other side too.
- **No double booking online:** an online booking can't take a time that's already taken, unless the clinic allows it for
  that chair. The clinic's own appointments are never moved, also when two share a time.
- **Patient identity:** the same first and last name plus a matching email *or* phone is the same patient.
  A phone or email on its own never identifies someone (family members often share them).
- **Online booking form:** a 3-step form (appointment type, date and time, details) that shows free times from
  Open Dental and the GHL calendar, greys out taken ones, supports several patients in one visit, and refreshes
  its times within seconds of a change.

## Files

| File | Purpose |
|---|---|
| `webhook_server.py` | The server: receives the Open Dental and GHL webhooks and runs the sync |
| `handlers.py` | Patient, appointment, opportunity and payment logic |
| `calendar_sync.py` | Calendar blocks, GHL bookings, overlap rules |
| `scheduler.py`, `scheduler_widget.js` | The online booking form (server side and the embeddable widget) |
| `opendental_client.py`, `ghl_client.py` | API clients for Open Dental and GoHighLevel |
| `reverse_sync.py` | Helpers for the GHL to Open Dental direction |
| `config_defaults.py` | The server's settings (what Render runs when a clinic doesn't set its own) |
| `config.example.py` | Settings template for your own computer: copy to `config.py` (never reaches the server) |
| `tools/` | Helper scripts run by hand (checking a clinic, looking up ids, fixing cards): see `tools/README.md` |
| `test_*.py` | Automated tests (no real Open Dental or GHL needed): run them all with `python run_tests.py` |

## Setup

1. Install Python 3.11 or newer, then the packages:
   ```
   pip install -r requirements.txt
   ```
2. Copy `config.example.py` to `config.py` and fill in your Open Dental key, GHL token and location id,
   pipeline and stage ids (`python tools/list_ids.py` prints them), calendar map and `WEBHOOK_SECRET`.
   `config.py` is ignored by git on purpose, because it holds secrets.
3. Start the server:
   ```
   python webhook_server.py
   ```
4. Expose it over HTTPS (for example `cloudflared tunnel --url http://localhost:8080`) and point the
   Open Dental API subscription at `/opendental` and a GHL workflow webhook at `/ghl?secret=...`.

## Online booking form

Open `https://YOUR-SERVER/scheduler` to try it, or put it on any page:

```html
<div id="od-scheduler"></div>
<script src="https://YOUR-SERVER/scheduler/widget.js"></script>
```

Opening hours, appointment types, colours and the thank-you page are optional settings in `config.py`
(`SCHEDULER_HOURS`, `SCHEDULER_TYPES`, `SCHEDULER_COLORS`, `SCHEDULER_THANK_YOU_URL`, and so on).
They are listed at the top of `scheduler.py`.

## Tests

```
python test_handlers.py
python test_calendar.py
python test_scheduler.py
```

## Notes

- The server writes small state files (`block_map.json`, `contact_map.json`, ...) while it runs. They contain
  patient names and ids, so they are git-ignored and must never be committed.
- Times are the clinic's local time (`GHL_TIMEZONE` in `config.py`).

## License

MIT, see [LICENSE](LICENSE).
