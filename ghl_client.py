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

import re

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

    def upsert_contact(self, first_name, last_name, phone, email, tags=None, extra=None):
        """
        Create a contact, or update it if one already exists for this
        phone/email. Tags (e.g. "Open Dental Patient", "New Patient")
        let you trigger GHL workflows off of this sync.
        """
        existing = self._same_person_contact(first_name, last_name, phone, email)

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
        if extra:
            payload.update(extra)   # e.g. {"dateOfBirth": "1990-04-02"}

        if existing and existing.get("contact"):
            contact_id = existing["contact"]["id"]
            if existing.get("_keep_name"):
                # matched on BOTH email and phone but under another name: it is this person, but their name in GHL
                # is left as staff / the form wrote it (only a placeholder like "asmisharma710" is replaced)
                payload.pop("firstName", None)
                payload.pop("lastName", None)
            # GHL rejects "locationId" in an update body (422), and an update
            # REPLACES the tag list -- so drop locationId and merge in the
            # contact's current tags to avoid wiping e.g. "Sync to Open Dental".
            update_payload = {k: v for k, v in payload.items() if k != "locationId"}
            current_tags = existing["contact"].get("tags") or []
            update_payload["tags"] = list(
                dict.fromkeys(current_tags + (tags or []))
            )
            resp = requests.put(
                f"{self.base_url}/contacts/{contact_id}",
                headers=self.headers,
                json=update_payload,
                timeout=30,
            )
        else:
            # FAMILY_CHECK_TAG on: who else already has this phone / email (a family member), looked up before
            # creating, so the front desk can be told whatever GHL then does with the duplicate
            family = self._family_members(first_name, last_name, phone, email) if self._family_tag() else []
            dropped = ()
            resp = requests.post(
                f"{self.base_url}/contacts/",
                headers=self.headers,
                json=payload,
                timeout=30,
            )
            if resp.status_code == 400 and "duplicat" in resp.text.lower() and (phone or email):
                # The email or phone belongs to SOMEONE ELSE's contact (a family member sharing it): this person
                # still gets their own contact, without the field that is taken.
                for drop in (("phone",), ("email",), ("phone", "email")):
                    trimmed = {k: v for k, v in payload.items() if k not in drop}
                    if trimmed == payload:
                        continue
                    resp = requests.post(f"{self.base_url}/contacts/", headers=self.headers, json=trimmed, timeout=30)
                    if resp.status_code < 400:
                        dropped = drop
                        print(f"  NOTE - {first_name} {last_name}: their {' and '.join(drop)} already belongs to "
                              f"another GHL contact with a different name; created their own contact without it.",
                              flush=True)
                        break
            if resp.status_code < 400 and (family or dropped) and self._family_tag():
                self._flag_family(resp, first_name, last_name, phone, email, family, dropped)

        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        return resp.json()

    # ── Family members sharing a phone / email (FAMILY_CHECK_TAG) ─────
    @staticmethod
    def _family_tag():
        """The tag that tells the front desk to check a new contact (a GHL workflow on "tag added" emails them).
        Empty (the default) = off."""
        return str(getattr(config, "FAMILY_CHECK_TAG", "") or "").strip()

    def _family_members(self, first_name, last_name, phone, email):
        """[(field, value, contact)] of OTHER people's contacts that already hold this email or phone."""
        out = []
        for field, kw in (("email", {"email": email}), ("phone", {"phone": phone})):
            if not kw[field]:
                continue
            try:
                found = self.find_contact_by_phone_or_email(**kw)
            except requests.RequestException:
                found = None
            c = (found or {}).get("contact")
            if c and c.get("id") and not self._names_match(c, first_name, last_name):
                out.append((field, kw[field], c))
        return out

    def _flag_family(self, resp, first_name, last_name, phone, email, family, dropped):
        """Tag the new contact for the front desk and leave a note saying who shares what. Never fails the contact."""
        try:
            data = resp.json()
            cid = (data.get("contact") or {}).get("id") or data.get("id")
            if not cid:
                return
            lines = [f"Possible family member: {first_name} {last_name} shares contact details with another contact."]
            for field, value, c in family:
                other = f"{c.get('firstName') or ''} {c.get('lastName') or ''}".strip() or c.get("contactName") or "?"
                lines.append(f"- {field} {value} also belongs to {other} (contact {c.get('id')}).")
            if not family:
                lines.append(f"- their {' and '.join(dropped)} already belongs to another contact.")
            if dropped:
                lines.append(f"GHL doesn't allow the same {' / '.join(dropped)} twice, so this contact was created "
                             f"WITHOUT it.")
            else:
                lines.append("Both contacts now have it.")
            lines.append("Please check: if it is the same person, merge the two contacts. If it is a family member, "
                         "add their own phone/email here if they have one.")
            self.add_contact_note(cid, "\n".join(lines))
            self.add_contact_tags(cid, [self._family_tag()])
            print(f"  NOTE - {first_name} {last_name}: shares a phone/email with another contact -> tagged "
                  f"'{self._family_tag()}' for the front desk.", flush=True)
        except Exception as e:   # the contact itself is made: a missing tag or note never undoes that
            print(f"  WARNING - couldn't tag {first_name} {last_name} for the family check: {e}", flush=True)

    @staticmethod
    def _names_match(contact, first_name, last_name):
        """Same person = same first AND last name (case and spaces ignored). A contact with no name at all yet
        (a bare email or phone lead) is accepted and gets the name."""
        cf = str(contact.get("firstName") or "").strip().lower()
        cl = str(contact.get("lastName") or "").strip().lower()
        if not cf and not cl:
            name = str(contact.get("contactName") or contact.get("name") or "").strip().lower()
            if not name:
                return True
            return name == f"{first_name} {last_name}".strip().lower()
        return (cf, cl) == (str(first_name or "").strip().lower(), str(last_name or "").strip().lower())

    @staticmethod
    def _digits(v):
        return "".join(ch for ch in str(v or "") if ch.isdigit())[-10:]

    @staticmethod
    def _placeholder_match(contact, first_name, last_name):
        """A lead whose "name" is really their email or user name ("asmisharma710", no last name: what a form or ad
        fills in when nobody typed a name) is this patient when it contains their whole name ("asmi" + "sharma")."""
        cf = str(contact.get("firstName") or "").strip().lower()
        cl = str(contact.get("lastName") or "").strip().lower()
        if not cf and not cl:
            cf = str(contact.get("contactName") or contact.get("name") or "").strip().lower()
        if cl or not cf or " " in cf:
            return False
        local = str(contact.get("email") or "").split("@")[0].strip().lower()
        if not (cf == local or "@" in cf or any(ch.isdigit() for ch in cf)):
            return False
        whole = re.sub(r"[^a-z]", "", f"{first_name}{last_name}".lower())
        return len(whole) >= 4 and whole in re.sub(r"[^a-z]", "", cf)

    def _details_match(self, contact, phone, email):
        """The contact has BOTH this email and this phone. A family member may share one of them; sharing both,
        under another name, is taken to be the same person written differently (a lead's form name, a nickname)."""
        if not (phone and email) or str(contact.get("email") or "").strip().lower() != str(email).strip().lower():
            return False
        have = contact.get("phone")
        if not have and contact.get("id"):
            try:
                have = (self.get_contact(contact["id"]) or {}).get("phone")
            except Exception:
                have = None
        return bool(self._digits(have)) and self._digits(have) == self._digits(phone)

    def _same_person_contact(self, first_name, last_name, phone, email):
        """The existing contact for THIS person, found by email, then by phone:
          * the same name                                  -> this person
          * a placeholder name holding theirs ("asmisharma710") -> this person (and it gets the real name)
          * BOTH the same email and the same phone         -> this person (their name in GHL is kept)
        A family member who shares only the email or only the phone is never picked (and so never renamed)."""
        for kw in ({"email": email} if email else None, {"phone": phone} if phone else None):
            if not kw:
                continue
            try:
                found = self.find_contact_by_phone_or_email(**kw)
            except requests.HTTPError:
                found = None
            c = (found or {}).get("contact")
            if not (c and c.get("id")):
                continue
            if self._names_match(c, first_name, last_name) or self._placeholder_match(c, first_name, last_name):
                return found
            if self._details_match(c, phone, email):
                found["_keep_name"] = True
                return found
        return None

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

    def get_custom_field_defs(self, model="opportunity"):
        """
        Full custom field definitions for a model, as {key: definition}.
        A definition includes "id", "name", "dataType" and, for dropdown
        fields, "picklistOptions" (the exact option labels GHL accepts).
        """
        resp = requests.get(
            f"{self.base_url}/locations/{config.GHL_LOCATION_ID}/customFields",
            headers=self.headers,
            params={"model": model},
            timeout=30,
        )
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        defs = {}
        for f in resp.json().get("customFields", []):
            key = (f.get("fieldKey") or "").split(".", 1)[-1]
            if key and f.get("id"):
                defs[key] = f
        return defs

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

    def update_contact_name(self, contact_id, first_name, last_name):
        """Rename a contact (Open Dental's spelling of a linked patient's name)."""
        resp = requests.put(f"{self.base_url}/contacts/{contact_id}", headers=self.headers,
                            json={"firstName": first_name, "lastName": last_name}, timeout=30)
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        return resp.json()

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

    def update_opportunity(self, opp_id, name=None, monetary_value=None, custom_fields=None,
                           stage_id=None, pipeline_id=None, source=None):
        """Update an opportunity's name, value, stage, source and/or custom fields (only
        what is given). custom_fields: [{"id": field_id, "field_value": ...}]
        pipeline_id: moves the card into that pipeline too (with stage_id).
        source: what GHL's own reporting attributes the card to ("Google search", "Instagram", ...)."""
        payload = {}
        if pipeline_id is not None:
            payload["pipelineId"] = pipeline_id
        if source is not None:
            payload["source"] = source
        if stage_id is not None:
            payload["pipelineStageId"] = stage_id
        if name is not None:
            payload["name"] = name
        if monetary_value is not None:
            payload["monetaryValue"] = monetary_value
        if custom_fields:
            payload["customFields"] = custom_fields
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

    def delete_opportunity(self, opp_id):
        """Permanently delete an opportunity (DELETE /opportunities/{id})."""
        resp = requests.delete(
            f"{self.base_url}/opportunities/{opp_id}",
            headers=self.headers,
            timeout=30,
        )
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()

    def ensure_dropdown_options(self, field_id, labels):
        """Make sure every label exists as an option on a dropdown field.
        GHL only accepts dropdown values that already exist (exact match).
        Returns the labels that could NOT be added (empty list = all good);
        that happens when the token isn't allowed to edit custom fields."""
        cache = self.__dict__.setdefault("_option_cache", {})
        known = cache.get(field_id)
        if known is not None and all(l in known for l in labels):
            return []
        field = next(
            (d for d in self.get_custom_field_defs("opportunity").values()
             if d.get("id") == field_id),
            None,
        )
        if not field:
            raise RuntimeError(f"Custom field {field_id} not found")
        existing = list(field.get("picklistOptions") or [])
        missing = [l for l in labels if l not in existing]
        if missing:
            if self.__dict__.get("_cannot_edit_options"):
                cache[field_id] = existing
                return missing
            resp = requests.put(
                f"{self.base_url}/locations/{config.GHL_LOCATION_ID}/customFields/{field_id}",
                headers=self.headers,
                json={"name": field.get("name"), "options": existing + missing},
                timeout=30,
            )
            if resp.status_code in (401, 403):
                print(f"  DEBUG - GHL response body: {resp.text}")
                self.__dict__["_cannot_edit_options"] = True
                cache[field_id] = existing
                return missing
            if resp.status_code >= 400:
                print(f"  DEBUG - GHL response body: {resp.text}")
            resp.raise_for_status()
            existing += missing
        cache[field_id] = existing
        return []

    def create_opportunity(self, contact_id, name, monetary_value=0, source=None, custom_fields=None,
                           stage_id=None):
        """
        Create an opportunity (a card on the pipeline board) linked to
        a contact. `source` should carry attribution info when known
        (e.g. "Open Dental Sync") so reporting isn't blank.
        """
        payload = {
            "pipelineId": config.GHL_PIPELINE_ID,
            "locationId": config.GHL_LOCATION_ID,
            "pipelineStageId": stage_id or config.GHL_STAGE_ID_NEW_APPOINTMENT,
            "name": name,
            "status": "open",
            "contactId": contact_id,
            "monetaryValue": monetary_value,
            "source": source or "Open Dental Sync",
        }
        if custom_fields:
            payload["customFields"] = custom_fields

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

    # ── Calendar (availability sync) ────────────────────────────────
    # Calendar endpoints use their own API version header.
    def _cal_headers(self):
        h = dict(self.headers)
        h["Version"] = getattr(config, "GHL_CALENDAR_API_VERSION", "2021-04-15")
        return h

    def _cal(self, method, path, **kw):
        resp = requests.request(
            method, f"{self.base_url}{path}", headers=self._cal_headers(), timeout=30, **kw
        )
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        return resp.json() if resp.content else {}

    def _block_body(self, calendar_id, user_id, start_iso, end_iso, title):
        """A block slot is tied to a calendar OR to a team member (not both).
        "Service" calendars can't take block slots directly -- blocking the
        team member's time works for those."""
        body = {"locationId": config.GHL_LOCATION_ID, "title": title,
                "startTime": start_iso, "endTime": end_iso}
        if user_id:
            body["assignedUserId"] = user_id
        else:
            body["calendarId"] = calendar_id
        return body

    def create_block_slot(self, calendar_id, start_iso, end_iso, title="Busy (Open Dental)", user_id=None):
        """Block a time so it can't be booked."""
        return self._cal("POST", "/calendars/events/block-slots",
                         json=self._block_body(calendar_id, user_id, start_iso, end_iso, title))

    def update_block_slot(self, event_id, calendar_id, start_iso, end_iso, title="Busy (Open Dental)", user_id=None):
        return self._cal("PUT", f"/calendars/events/block-slots/{event_id}",
                         json=self._block_body(calendar_id, user_id, start_iso, end_iso, title))

    def delete_calendar_event(self, event_id):
        return self._cal("DELETE", f"/calendars/events/{event_id}")

    def get_calendar_appointment(self, event_id):
        data = self._cal("GET", f"/calendars/events/appointments/{event_id}")
        return data.get("appointment") or data.get("event") or data

    def get_calendar_events(self, calendar_id, start_ms, end_ms, user_id=None):
        """Every event (bookings AND blocked slots) on one calendar in a time range.
        With user_id: the events of that team member instead (a blocked slot made for a team member is listed
        under the member, not under the calendar)."""
        params = {"locationId": config.GHL_LOCATION_ID, "startTime": int(start_ms), "endTime": int(end_ms)}
        if user_id:
            params["userId"] = user_id
        else:
            params["calendarId"] = calendar_id
        data = self._cal("GET", "/calendars/events", params=params)
        return data.get("events") or []

    def get_blocked_slots(self, calendar_id, start_ms, end_ms, user_id=None):
        """The blocked slots in a time range. GHL lists these separately from bookings
        (GET /calendars/blocked-slots): get_calendar_events never returns them.
        With user_id: the team member's blocked slots instead of the calendar's."""
        params = {"locationId": config.GHL_LOCATION_ID, "startTime": int(start_ms), "endTime": int(end_ms)}
        if user_id:
            params["userId"] = user_id
        else:
            params["calendarId"] = calendar_id
        data = self._cal("GET", "/calendars/blocked-slots", params=params)
        return data.get("events") or []

    def update_calendar_appointment_time(self, event_id, calendar_id, start_iso, end_iso, user_id=None):
        """Move / resize a booking on the GHL calendar (the time was changed in Open Dental)."""
        body = {"calendarId": calendar_id, "startTime": start_iso, "endTime": end_iso,
                "ignoreFreeSlotValidation": True, "toNotify": False}
        if user_id:
            body["assignedUserId"] = user_id
        return self._cal("PUT", f"/calendars/events/appointments/{event_id}", json=body)

    def set_calendar_appointment_status(self, event_id, status):
        """status: cancelled | confirmed | showed | noshow | invalid"""
        return self._cal("PUT", f"/calendars/events/appointments/{event_id}",
                         json={"appointmentStatus": status})

    def add_contact_tags(self, contact_id, tags):
        return self._cal("POST", f"/contacts/{contact_id}/tags", json={"tags": tags})

    def create_calendar_appointment(self, calendar_id, contact_id, start_iso, end_iso, title,
                                    user_id=None, notify=True):
        """Book a patient into a GHL calendar (used by the online scheduler). Returns the new event id."""
        body = {"calendarId": calendar_id, "locationId": config.GHL_LOCATION_ID, "contactId": contact_id,
                "startTime": start_iso, "endTime": end_iso, "title": title,
                "appointmentStatus": "confirmed", "ignoreFreeSlotValidation": True, "toNotify": bool(notify)}
        if user_id:
            body["assignedUserId"] = user_id
        data = self._cal("POST", "/calendars/events/appointments", json=body)
        return (data.get("id") or (data.get("appointment") or {}).get("id")
                or (data.get("event") or {}).get("id"))

    def add_contact_note(self, contact_id, text):
        return self._cal("POST", f"/contacts/{contact_id}/notes", json={"body": text})

    def get_calendar(self, calendar_id):
        data = self._cal("GET", f"/calendars/{calendar_id}")
        return data.get("calendar") or data

    def get_pipeline_stage_ids(self, pipeline_id):
        """Stage ids of one pipeline, in board order (left to right)."""
        resp = requests.get(
            f"{self.base_url}/opportunities/pipelines",
            headers=self.headers,
            params={"locationId": config.GHL_LOCATION_ID},
            timeout=30,
        )
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        for p in resp.json().get("pipelines", []):
            if p.get("id") == pipeline_id:
                stages = sorted(p.get("stages", []), key=lambda s: s.get("position", 0))
                return [s["id"] for s in stages if s.get("id")]
        return []