"""
GoHighLevel -> Open Dental sync (Phase 2, reverse direction).

When staff tag an Opportunity in GHL with config.GHL_SYNC_TAG, this
script creates (or reuses) the matching patient in Open Dental and
books a real appointment for them, using a date/time read from a
custom field on the opportunity.

ASSUMPTIONS -- confirm these with your team before relying on this
against a real clinic:
  - The trigger tag lives directly on the Opportunity object. If your
    GHL setup actually tags the CONTACT instead, this script falls
    back to checking the contact's tags too (see has_sync_tag()).
  - The appointment date/time is stored in a GHL custom field in
    "YYYY-MM-DD HH:MM" format (24-hour). You must create this field in
    GHL and set its key in config.GHL_CUSTOM_FIELD_APPT_DATETIME.
  - Every new appointment books under one fixed provider/operatory
    (config.OPENDENTAL_DEFAULT_PROV_NUM / OPENDENTAL_DEFAULT_OPERATORY)
    and gets the procedures selected in the opportunity's "Procedures"
    dropdown (config.GHL_CUSTOM_FIELD_PROCEDURES) attached. Labels look
    like "T1356 Exam - $55.00"; the code is the first word. The fee
    actually charged comes from Open Dental's fee schedule, not the
    label. If nothing is selected, config.OPENDENTAL_DEFAULT_PROC_CODE
    is attached instead so Open Dental's "at least one procedure must
    be attached" rule is still satisfied.
  - Like sync.py, this needs real network access to both APIs and the
    clinic's eConnector running -- run it locally, not in a sandbox.

USAGE:
  python reverse_sync.py            # run once
  python reverse_sync.py --loop     # run continuously
"""

import json
import os
import sys
import time
from datetime import datetime

import config
from pms.opendental.client import OpenDentalClient
from ghl_client import GHLClient
from pms.base import booking, whole_jobs

REVERSE_STATE_FILE = "reverse_sync_state.json"


def load_synced_opp_ids():
    if os.path.exists(REVERSE_STATE_FILE):
        with open(REVERSE_STATE_FILE) as f:
            return set(json.load(f).get("synced_opp_ids", []))
    return set()


def save_synced_opp_ids(synced_opp_ids):
    with open(REVERSE_STATE_FILE, "w") as f:
        json.dump({"synced_opp_ids": list(synced_opp_ids)}, f)


def has_sync_tag(opp, contact):
    """Check the tag on the opportunity first; fall back to the
    contact's tags, in case your GHL setup tags contacts instead."""
    opp_tags = opp.get("tags") or []
    contact_tags = contact.get("tags") or []
    target = config.GHL_SYNC_TAG.lower()
    return any(t.lower() == target for t in opp_tags) or any(
        t.lower() == target for t in contact_tags
    )


def find_custom_field(config_key, opp, contact, field_ids):
    """Locate a custom field on the opportunity (preferred) or the
    contact. GHL stores values under the field's internal ID, and the
    opportunity and contact versions of a field can share the same key
    but have different IDs -- so IDs are looked up per model and matched
    against the matching source. Returns the field dict, or None."""
    key = config_key.split(".", 1)[-1]
    for model, source in (("opportunity", opp), ("contact", contact)):
        target_id = field_ids.get(model, {}).get(key)
        for field in source.get("customFields") or []:
            if (
                (target_id and field.get("id") == target_id)
                or field.get("key") == key
                or field.get("id") == key
            ):
                return field
    return None


def get_appt_datetime_raw(opp, contact, field_ids):
    """Find the appointment date/time custom field value. Returns None
    if unset."""
    field = find_custom_field(
        config.GHL_CUSTOM_FIELD_APPT_DATETIME, opp, contact, field_ids
    )
    if not field:
        return None
    for name in ("fieldValueString", "fieldValue", "value", "fieldValueDate"):
        val = field.get(name)
        if val not in (None, ""):
            return val
    return None


def get_selected_proc_codes(opp, contact, field_ids):
    """Read the multi-select "Procedures" field and return a list of
    procedure codes. Each option label looks like "T1356 Exam - $55.00",
    so the code is the first word. Returns [] if nothing is selected."""
    field = find_custom_field(
        config.GHL_CUSTOM_FIELD_PROCEDURES, opp, contact, field_ids
    )
    if not field:
        return []
    for name in ("fieldValueArray", "fieldValue", "value", "fieldValueString"):
        val = field.get(name)
        if val in (None, "", []):
            continue
        labels = val if isinstance(val, list) else [val]
        codes = []
        for label in labels:
            parts = str(label).split()
            if parts and parts[0] not in codes:
                codes.append(parts[0])
        if codes:
            return codes
    return []


def parse_appt_datetime(raw):
    """Accept 'YYYY-MM-DD HH:MM', ISO strings, or epoch milliseconds
    (what GHL date fields return). Returns Open Dental's format."""
    if isinstance(raw, (int, float)) or (isinstance(raw, str) and raw.isdigit()):
        return datetime.fromtimestamp(int(raw) / 1000).strftime("%Y-%m-%d %H:%M:%S")
    raw = str(raw).strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    raise ValueError(raw)


def mark_apt_as_synced(apt_num):
    """Tell the forward sync (sync.py) about this appointment, otherwise
    it will see the appointment we just created and push it back into
    GHL as a duplicate opportunity."""
    data = {}
    if os.path.exists(config.STATE_FILE):
        with open(config.STATE_FILE) as f:
            data = json.load(f)
    nums = set(data.get("synced_apt_nums", []))
    nums.add(apt_num)
    data["synced_apt_nums"] = list(nums)
    with open(config.STATE_FILE, "w") as f:
        json.dump(data, f)


def unmark_apt_as_synced(apt_num):
    """The appointment was deleted in Open Dental: forget it, so if the same number comes back later it is
    treated as a new appointment (linked to a card) instead of an old one that must not be touched."""
    if not os.path.exists(config.STATE_FILE):
        return
    with open(config.STATE_FILE) as f:
        data = json.load(f)
    nums = [n for n in data.get("synced_apt_nums", []) if str(n) != str(apt_num)]
    if len(nums) == len(data.get("synced_apt_nums", [])):
        return
    data["synced_apt_nums"] = nums
    with open(config.STATE_FILE, "w") as f:
        json.dump(data, f)


def run_reverse_sync_once():
    ghl = GHLClient()
    od = OpenDentalClient()

    synced_opp_ids = load_synced_opp_ids()

    print(f"[{datetime.now()}] Checking GHL for opportunities tagged '{config.GHL_SYNC_TAG}'...")

    try:
        opportunities = ghl.get_opportunities(pipeline_id=config.GHL_PIPELINE_ID)
        # Kept separate per model: the opportunity field and the contact
        # field can share the same key but have different IDs.
        field_ids = {"opportunity": {}, "contact": {}}
        for model in ("opportunity", "contact"):
            try:
                field_ids[model] = ghl.get_custom_field_ids(model)
            except Exception as e:
                print(
                    f"  WARNING: couldn't look up {model} custom fields ({e}). "
                    "Add the 'View Custom Fields' scope to your Private "
                    "Integration, or set GHL_CUSTOM_FIELD_APPT_DATETIME to the "
                    "field's ID instead of its key."
                )
    except Exception as e:
        print(f"  ERROR reaching GHL: {e}")
        return

    processed_count = 0
    for opp in opportunities:
        opp_id = opp.get("id")
        if not opp_id or opp_id in synced_opp_ids:
            continue

        try:
            contact_id = opp.get("contactId")
            if not contact_id:
                continue
            contact = ghl.get_contact(contact_id)

            if not has_sync_tag(opp, contact):
                continue  # not tagged for sync -- ignore, don't mark as processed

            appt_datetime_raw = get_appt_datetime_raw(opp, contact, field_ids)
            if not appt_datetime_raw:
                print(
                    f"  SKIPPED opportunity {opp_id}: tagged for sync but no "
                    f"appointment date/time set in custom field "
                    f"'{config.GHL_CUSTOM_FIELD_APPT_DATETIME}'."
                )
                continue  # don't mark as synced -- retry once staff fill it in

            # Normalize to the "YYYY-MM-DD HH:MM:SS" format Open Dental expects.
            try:
                apt_datetime = parse_appt_datetime(appt_datetime_raw)
            except ValueError:
                print(
                    f"  FAILED opportunity {opp_id}: couldn't parse date "
                    f"'{appt_datetime_raw}' (expected format: YYYY-MM-DD HH:MM)"
                )
                continue

            first_name = contact.get("firstName", "")
            last_name = contact.get("lastName", "")
            phone = contact.get("phone", "")
            email = contact.get("email", "")

            # The procedures staff picked in GHL; the default code if none were selected.
            proc_codes = get_selected_proc_codes(opp, contact, field_ids)
            if not proc_codes:
                proc_codes = [config.OPENDENTAL_DEFAULT_PROC_CODE]
                print("  No procedures selected in GHL -- using default procedure code.")

            slot = {"prov_num": config.OPENDENTAL_DEFAULT_PROV_NUM, "op": config.OPENDENTAL_DEFAULT_OPERATORY}
            with booking(od, apt_datetime, codes=proc_codes, **slot):
                patient = od.create_patient(first_name, last_name, phone, email)
                pat_num = patient.get("PatNum")
                appointment = od.create_appointment(pat_num=pat_num, apt_datetime=apt_datetime, **slot)
            apt_num = appointment.get("AptNum")

            # Record this opportunity as handled the moment the appointment
            # exists, so a failure in the next step can't cause a retry that
            # books a second appointment.
            synced_opp_ids.add(opp_id)
            save_synced_opp_ids(synced_opp_ids)
            mark_apt_as_synced(apt_num)

            for code in ([] if whole_jobs(od) else proc_codes):   # a whole booking has them already
                try:
                    od.attach_procedure(
                        pat_num,
                        apt_num,
                        code,
                        proc_date=apt_datetime[:10],
                    )
                except Exception as e:
                    print(
                        f"  WARNING: appointment {apt_num} created but attaching "
                        f"procedure {code} failed: {e} -- add it manually in Open Dental."
                    )

            processed_count += 1
            print(
                f"  Booked: {first_name} {last_name} on {apt_datetime} "
                f"(opportunity {opp_id} -> Open Dental appt {apt_num})"
            )

        except Exception as e:
            print(f"  FAILED to process opportunity {opp_id}: {e}")

    print(f"[{datetime.now()}] Done. Booked {processed_count} new appointment(s).")
    save_synced_opp_ids(synced_opp_ids)


def main():
    if "--loop" in sys.argv:
        print(f"Starting continuous reverse sync, polling every {config.POLL_INTERVAL_SECONDS}s. Ctrl+C to stop.")
        try:
            while True:
                run_reverse_sync_once()
                time.sleep(config.POLL_INTERVAL_SECONDS)
        except KeyboardInterrupt:
            print("\nStopped by user. Goodbye.")
    else:
        run_reverse_sync_once()


if __name__ == "__main__":
    main()
