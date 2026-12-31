# tools/

Scripts you run by hand. The program itself never runs them. Start them from the project folder (on Render:
`cd ~/project/src/deploy` first), for example:

    python tools/clinic_preflight.py welland

Most take the clinic id first and only READ until you add `--apply`. Each file's first lines say exactly how to use
it. Never paste their output into chat when it shows patient names.

## Checking a clinic
- `clinic_preflight.py`: checks a clinic's whole setup before (or after) it goes live; `--book` makes and removes a test booking
- `patient_check.py`: one patient in the practice system: appointments, procedures, fees
- `show_appointment.py`: everything Open Dental returns for one appointment
- `inspect_appointments.py`: Open Dental appointments for a date range and where each came from
- `list_clinic_setup.py`: the clinic's Open Dental chairs (operatories) and providers
- `list_ids.py`: the GHL ids a clinic needs (calendars, pipeline, stages, team members)
- `check_ghl.py`: checks the GHL token and location in use
- `register_subscriptions.py`: lists / adds / removes the Open Dental event subscriptions
- `set_od_subscription.py`: points Open Dental's events at a new address (the dashboard's "add" does this too)
- `results_check.py`: recounts the dashboard's Results numbers a second way

## Looking at cards and contacts (read-only)
- `cards_recent.py`: what happened on the pipeline in the last few hours
- `cards_check.py`: every card GHL has for the contacts given
- `same_name_report.py`: names with 2+ contacts and no phone or email, for the front desk
- `sync_dupes_since.py`: contacts the sync made since a day that have a same-name twin
- `find_split_contacts.py`: patients split into two contacts (`--apply` merges or tags them)

## Fixing (dry run first, then `--apply --limit 1`, then `--apply`)
- `backup_cards.py`: saves every card before an import, and can put them back (run this BEFORE any import or fix)
- `merge_sync_dupes.py`: merges duplicate contacts the sync made for one patient
- `fix_card_source.py`: writes the patient source on the cards the program made
- `fill_contact_source.py`: writes the patient source on contacts
- `fill_patient_created.py`: fills "Patient Created Date / Time" on contacts
- `fix_lead_win.py`: after a lead was merged into a patient's contact by hand, makes it a marketing win
- `dedupe_blocks.py`: removes duplicate "Busy" blocks on the GHL calendars

## Setting up a new Oryx clinic
- `import_oryx_contacts.py`: ONE TIME: every Oryx patient with a phone or email becomes a GHL contact
- `import_cards.py`: gives the imported patients a card in the pipeline
- `oryx_date_fields.py`, `oryx_dir_check.py`, `shared_details_check.py`: read-only checks of what Oryx sends
- `oryx_window_check.py`: on your own PC (not Render): reads Oryx through the hidden window, as the server will. Read-only, counts only
- `oryx_write_check.py`: on your own PC (not Render): tries every kind of writing into Oryx on the TEST PATIENT only (find, book, move, confirm, cancel) and cleans up after itself
- `oryx_booking_check.py`: on your own PC (not Render): the server's whole booking path (book, move, confirm, cancel, moved in Oryx) on the TEST PATIENT only, with a pretend GHL; the clinic doesn't have to be started
- `oryx_statuses.py`, `oryx_visits.py`, `oryx_check_fees.py`: read-only checks of statuses, visits and fees
- `oryx_production_fields.py`: read-only: which procedure field gives the month a procedure was done (total production)
- `oryx_payments_check.py`: read-only: does Oryx's API give payments (money collected)? Lists the procedures report's fields and tries likely payments / collections reports
- `invisalign_check.py`: read-only: where an Invisalign case's value is in Oryx. The procedures report's Invisalign / ortho codes per status (completed, planned) with fees, likely treatment-plan reports, and each Invisalign card in Treatment Started (as case 1, 2 ...) with its patient's procedures since the card was made. No names or ids.

## GHL
- `workflow_api_check.py`: read-only: can each clinic's GHL keys use GHL's Workflows API (a private beta)? `python tools/workflow_api_check.py` (every clinic), `... aroma` (one), `... --key` (a key typed hidden, e.g. a test account's). Prints no key.

## On your own computer
- `run_dashboard_local.py`: the dashboard with made-up sample clinics (no real patients, no keys)
- `make_keyguide_svgs.py`: draws the pictures for the customer-key guide
