"""
Thin client for the GoHighLevel API v2.

Docs: https://marketplace.gohighlevel.com/docs
Auth: "Authorization: Bearer {PRIVATE_TOKEN}" plus a required
      "Version: 2021-07-28" header on every request.

Uses a Private Integration token (Settings -> Private Integrations
in the clinic's sub-account), not the old OAuth Marketplace App
flow -- appropriate here since this is a one-off internal build for
a single client, not a public app.
"""

import requests
import config


class GHLClient:
    def __init__(self):
        if not config.GHL_PRIVATE_TOKEN or not config.GHL_LOCATION_ID:
            raise ValueError(
                "Missing GHL credentials. Set GHL_PRIVATE_TOKEN and "
                "GHL_LOCATION_ID as environment variables."
            )
        self.base_url = config.GHL_BASE_URL
        self.headers = {
            "Authorization": f"Bearer {config.GHL_PRIVATE_TOKEN}",
            "Version": config.GHL_API_VERSION,
            "Content-Type": "application/json",
        }

    def find_contact_by_phone_or_email(self, phone=None, email=None):
        """
        Search for an existing contact to avoid creating duplicates.
        Always search before creating -- this is the standard GHL
        integration pattern, since a lead may already exist from a
        marketing funnel (with valuable attribution data attached)
        before they ever show up in Open Dental.
        """
        params = {"locationId": config.GHL_LOCATION_ID}
        if email:
            params["email"] = email
        elif phone:
            params["number"] = phone
        else:
            return None

        resp = requests.get(
            f"{self.base_url}/contacts/search/duplicate",
            headers=self.headers,
            params=params,
            timeout=30,
        )
        if resp.status_code == 400:
            return None  # not found
        resp.raise_for_status()
        return resp.json()

    def upsert_contact(self, first_name, last_name, phone, email, tags=None):
        """
        Create a contact, or update it if one already exists for this
        phone/email. Tags (e.g. "Open Dental Patient", "New Patient")
        let you trigger GHL workflows off of this sync.
        """
        existing = self.find_contact_by_phone_or_email(phone=phone, email=email)

        payload = {
            "locationId": config.GHL_LOCATION_ID,
            "firstName": first_name,
            "lastName": last_name,
            "tags": tags or [],
        }
        # GHL rejects an empty-string email/phone as invalid rather than
        # treating it as "not provided" -- so only include these fields
        # when Open Dental actually has a value for this patient.
        if phone:
            payload["phone"] = phone
        if email:
            payload["email"] = email

        if existing and existing.get("contact"):
            contact_id = existing["contact"]["id"]
            resp = requests.put(
                f"{self.base_url}/contacts/{contact_id}",
                headers=self.headers,
                json=payload,
                timeout=30,
            )
        else:
            resp = requests.post(
                f"{self.base_url}/contacts/",
                headers=self.headers,
                json=payload,
                timeout=30,
            )

        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        return resp.json()

    def get_opportunities(self, pipeline_id=None):
        """
        List open opportunities in the pipeline (or a specific pipeline
        if given). Used by the reverse sync to scan for opportunities
        carrying the trigger tag -- filtering by tag happens client-side
        in reverse_sync.py, since tag filtering isn't a documented query
        param on this endpoint.
        """
        params = {"location_id": config.GHL_LOCATION_ID}
        if pipeline_id:
            params["pipeline_id"] = pipeline_id

        resp = requests.get(
            f"{self.base_url}/opportunities/search",
            headers=self.headers,
            params=params,
            timeout=30,
        )
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        return resp.json().get("opportunities", [])

    def get_custom_field_ids(self, model=None):
        """
        Map custom field key -> internal ID for this location.
        GHL returns custom field VALUES keyed by a random internal ID,
        not by the key you see in Settings -> Custom Fields, so the
        reverse sync needs this lookup to find the right value.
        Keys are returned without the "opportunity."/"contact." prefix.
        """
        params = {}
        if model:
            params["model"] = model  # "opportunity" or "contact"
        resp = requests.get(
            f"{self.base_url}/locations/{config.GHL_LOCATION_ID}/customFields",
            headers=self.headers,
            params=params,
            timeout=30,
        )
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        mapping = {}
        for f in resp.json().get("customFields", []):
            key = (f.get("fieldKey") or "").split(".", 1)[-1]
            if key and f.get("id"):
                mapping[key] = f["id"]
        return mapping

    def get_contact(self, contact_id):
        """
        Fetch full details for a contact, including custom fields --
        needed by the reverse sync to read the appointment date/time
        the clinic staff entered in GHL.
        """
        resp = requests.get(
            f"{self.base_url}/contacts/{contact_id}",
            headers=self.headers,
            timeout=30,
        )
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        return resp.json().get("contact", {})

    def get_opportunity(self, opp_id):
        """Fetch one opportunity by ID (including its custom fields)."""
        resp = requests.get(
            f"{self.base_url}/opportunities/{opp_id}",
            headers=self.headers,
            timeout=30,
        )
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        data = resp.json()
        return data.get("opportunity", data)

    def search_opportunities_by_contact(self, contact_id, pipeline_id=None):
        """All opportunities belonging to one contact (used when the
        sync tag is added to a contact rather than an opportunity)."""
        params = {"location_id": config.GHL_LOCATION_ID, "contact_id": contact_id}
        if pipeline_id:
            params["pipeline_id"] = pipeline_id
        resp = requests.get(
            f"{self.base_url}/opportunities/search",
            headers=self.headers,
            params=params,
            timeout=30,
        )
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        return resp.json().get("opportunities", [])

    def update_opportunity(self, opp_id, name=None, monetary_value=None):
        """Update an opportunity's name and/or value (only the fields given)."""
        payload = {}
        if name is not None:
            payload["name"] = name
        if monetary_value is not None:
            payload["monetaryValue"] = monetary_value
        if not payload:
            return None
        resp = requests.put(
            f"{self.base_url}/opportunities/{opp_id}",
            headers=self.headers,
            json=payload,
            timeout=30,
        )
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        return resp.json()

    def update_opportunity_status(self, opp_id, status):
        """status: open | won | lost | abandoned"""
        resp = requests.put(
            f"{self.base_url}/opportunities/{opp_id}/status",
            headers=self.headers,
            json={"status": status},
            timeout=30,
        )
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        return resp.json()

    def create_opportunity(self, contact_id, name, monetary_value=0, source=None):
        """
        Create an opportunity (a card on the pipeline board) linked to
        a contact. `source` should carry attribution info when known
        (e.g. "Open Dental Sync") so reporting isn't blank.
        """
        payload = {
            "pipelineId": config.GHL_PIPELINE_ID,
            "locationId": config.GHL_LOCATION_ID,
            "pipelineStageId": config.GHL_STAGE_ID_NEW_APPOINTMENT,
            "name": name,
            "status": "open",
            "contactId": contact_id,
            "monetaryValue": monetary_value,
            "source": source or "Open Dental Sync",
        }

        resp = requests.post(
            f"{self.base_url}/opportunities/",
            headers=self.headers,
            json=payload,
            timeout=30,
        )
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        return resp.json()