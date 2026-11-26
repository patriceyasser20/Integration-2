"""Patient status kept in GHL (lead / new patient / existing patient), so a restart never forgets it.

Moved out of handlers.py unchanged. handlers.contact_status, handlers.remember_status, ... still work for every caller
(handlers.py itself, first_run_preview.py, the tests). What comes from the rest of handlers (handlers.log,
handlers.load_contacts, ...) is looked up at the moment it is used, so a test or the server that replaces one of them
is still followed.
"""
from datetime import datetime

import config
import handlers

# The server's own notes (contact_map.json) are lost whenever the host wipes its files. The status is therefore
# also written as a tag on the GHL contact, and read back from there whenever the notes don't have it.

def _status_tag(status):
    return {"lead": getattr(config, "GHL_TAG_LEAD", "od lead"),
            "new": getattr(config, "GHL_TAG_NEW_PATIENT", "od new patient"),
            "existing": getattr(config, "GHL_TAG_EXISTING_PATIENT", "od existing patient")}.get(status)


_DEFAULT_STATUS_TAGS = {"lead": "od lead", "new": "od new patient", "existing": "od existing patient"}


def _tagged_statuses(tags):
    """The statuses a contact's tags show. A clinic can rename the tags (CFG_GHL_TAG_LEAD / CFG_GHL_TAG_NEW_PATIENT /
    CFG_GHL_TAG_EXISTING_PATIENT); the original "od ..." names are still recognised, so no contact loses its status."""
    have = {str(t).strip().lower() for t in (tags or [])}
    return {st for st in ("lead", "new", "existing")
            if str(_status_tag(st) or "").strip().lower() in have or _DEFAULT_STATUS_TAGS[st] in have}


def _merge_status(local, tagged):
    """What the patient really is, from our notes (local) and the contact's tags (tagged, a set).
    Once a lead or a new patient, always a new patient: the tags of a lead or new patient win over a note saying
    "existing" (that note is what a restart produces when a new patient is found already in Open Dental)."""
    if "new" in tagged:
        return "new"
    if "lead" in tagged:
        return "new" if local in ("new", "existing") else (local or "lead")
    if "existing" in tagged:
        return local or "existing"
    return local


def remember_status(ghl, contact_id, status, tags=None):
    """Write the status as a tag on the GHL contact (skipped when tags shows it's already there)."""
    tag = _status_tag(status)
    if not tag or ghl is None or not contact_id or not hasattr(ghl, "add_contact_tags"):
        return
    if tags is not None and status in _tagged_statuses(tags):
        return
    try:
        ghl.add_contact_tags(contact_id, [tag])
    except Exception as e:
        handlers.log(f"WARNING: couldn't tag contact {contact_id} '{tag}' ({e}); the status is only in the server's notes.")


def contact_status(ghl, contact_id, tags=None):
    """lead / new / existing for a contact: our notes, corrected or restored from the contact's tags in GHL.
    Saves what it found, so the notes are right again after a restart."""
    contacts = handlers.load_contacts()
    known = contacts.get(contact_id) or {}
    local = known.get("status")
    if tags is None and ghl is not None and contact_id:
        try:
            tags = (ghl.get_contact(contact_id) or {}).get("tags")
        except Exception:
            tags = None
    if tags is None:
        return local
    merged = _merge_status(local, _tagged_statuses(tags))
    if merged and merged != local:
        known["status"] = merged
        if merged == "new":
            known.setdefault("since", datetime.now().strftime("%Y-%m-%d"))   # the day we learned it's a win
        contacts[contact_id] = known
        handlers.save_contacts(contacts)
        handlers.log(f"Contact {contact_id}: status restored from GHL -> {merged} (the server's notes said {local or 'nothing'}).")
    if merged:
        remember_status(ghl, contact_id, merged, tags)
    return merged
