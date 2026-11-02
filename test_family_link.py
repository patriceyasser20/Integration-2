"""Offline check (no network): an Open Dental patient that a GHL booking created is linked back to THAT contact,
never to a second, new one -- even a family member booked without a phone or email (shared with another patient).
Run:  python test_family_link.py
"""
import json
import os
import tempfile

import requests

import config
import handlers

tmp = tempfile.mkdtemp()
handlers.CONTACTS_FILE = os.path.join(tmp, "contact_map.json")
logs = []
handlers.log = lambda msg: logs.append(msg)


def http_error(code):
    r = requests.Response(); r.status_code = code; r._content = b"{}"
    return requests.HTTPError(response=r)


class GHL:
    def __init__(self, contacts): self.contacts = contacts
    def get_contact(self, cid):
        if cid not in self.contacts:
            raise http_error(404)
        return self.contacts[cid]


# the booking form made Khaled (with the family phone/email) and Joo (without), and created both patients
handlers.save_contacts({"C_KHALED": {"pat_num": 501, "status": "new", "name": ["Khaled", "Salim"]},
                        "C_JOO": {"pat_num": 502, "status": "new", "name": ["Joo", "Salim"]}})
g = GHL({"C_KHALED": {"id": "C_KHALED"}, "C_JOO": {"id": "C_JOO"}})

print("--- 1. the patient a booking created is linked back to its own contact")
assert handlers._linked_contact(g, 502, "Joo", "Salim") == "C_JOO"
assert handlers._linked_contact(g, "502", "JOO", " salim ") == "C_JOO", "number as text, name case and spaces ignored"
assert handlers._linked_contact(g, 501, "Khaled", "Salim") == "C_KHALED"

print("--- 2. never another person's contact")
assert handlers._linked_contact(g, 502, "Mia", "Salim") is None, "linked under another name: not reused"
assert handlers._linked_contact(g, 999, "Joo", "Salim") is None, "a patient with no saved link: looked up as before"
assert handlers._linked_contact(g, None, "Joo", "Salim") is None

print("--- 3. a contact deleted in GHL since is skipped")
g2 = GHL({"C_KHALED": {"id": "C_KHALED"}})
assert handlers._linked_contact(g2, 502, "Joo", "Salim") is None

print("--- 4. a link saved without a name still counts")
handlers.save_contacts({"C_OLD": {"pat_num": 600, "status": "existing"}})
assert handlers._linked_contact(GHL({"C_OLD": {}}), 600, "Any", "Name") == "C_OLD"

print("--- 5. GHL failing (not a 404) is not hidden")
class Down(GHL):
    def get_contact(self, cid): raise http_error(500)
try:
    handlers._linked_contact(Down({}), 600, "Any", "Name"); raise SystemExit("should have raised")
except requests.HTTPError:
    pass
print("\nFAMILY LINK TESTS PASSED")
