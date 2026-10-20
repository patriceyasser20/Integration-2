"""
Diagnostic: show exactly what GHL returns for custom fields, so we can
see why the appointment date/time isn't being found.
Run: python debug_ghl_fields.py
"""

import json
import config
from ghl_client import GHLClient

ghl = GHLClient()

print("=== Custom field definitions (key -> id) ===")
for model in ("opportunity", "contact"):
    try:
        print(model, json.dumps(ghl.get_custom_field_ids(model), indent=2))
    except Exception as e:
        print(model, "ERROR:", e)

print("\nLooking for key:", config.GHL_CUSTOM_FIELD_APPT_DATETIME)

print("\n=== Opportunities (customFields + tags only) ===")
for opp in ghl.get_opportunities(pipeline_id=config.GHL_PIPELINE_ID):
    print("\nOpportunity:", opp.get("id"), opp.get("name"))
    print("  tags:", opp.get("tags"))
    print("  customFields:", json.dumps(opp.get("customFields"), indent=2))
    cid = opp.get("contactId")
    if cid:
        contact = ghl.get_contact(cid)
        print("  contact tags:", contact.get("tags"))
        print("  contact customFields:", json.dumps(contact.get("customFields"), indent=2))
