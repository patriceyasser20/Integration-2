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
        import ghl_auth
        if not ghl_auth.has_credentials() or not config.GHL_LOCATION_ID:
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
        ghl_auth.attach(self.headers)   # GHL_AUTH=app: the Connect GHL token, kept current (ghl_auth.py)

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
            if resp.status_code == 400 and "duplicat" in resp.text.lower() and (phone or email):
                # The phone or email belongs to SOMEONE ELSE's contact (e.g. a family member): GHL refuses the whole
                # update. Update everything else and leave the taken field off, same as when creating a contact.
                for drop in (("phone",), ("email",), ("phone", "email")):
                    trimmed = {k: v for k, v in update_payload.items() if k not in drop}
                    if trimmed == update_payload:
                        continue
                    retry = requests.put(f"{self.base_url}/contacts/{contact_id}", headers=self.headers,
                                         json=trimmed, timeout=30)
                    if retry.status_code < 400:
                        resp = retry
                        print(f"  NOTE - {first_name} {last_name}: their {' and '.join(drop)} already belongs to "
                              f"another GHL contact; updated their contact without it.", flush=True)
                        tag = self._family_tag()
                        if tag and tag not in current_tags:      # tagged and noted once, not on every update
                            family = self._family_members(first_name, last_name, phone, email)
                            self._flag_family(resp, first_name, last_name, phone, email, family, drop)
                        break
        else:
            # Who else already has this phone / email (a family member, or the same person under another name in
            # GHL), looked up before creating, so the second contact can be tagged and say who has them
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
    SHARED_DETAILS_TAG = "phone number or email belongs to another contact"

    @staticmethod
    def _family_tag():
        """The tag a SECOND contact gets when its phone number or email already belongs to another contact (a family
        member, or the same person under another name in GHL). FAMILY_CHECK_TAG changes the wording; "off"
        switches it off. Empty or unset = this default."""
        v = str(getattr(config, "FAMILY_CHECK_TAG", "") or "").strip()
        if v.lower() in ("off", "none", "false", "no"):
            return ""
        return v or GHLClient.SHARED_DETAILS_TAG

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
            if c and c.get("id") and not self.same_person(c, first_name, last_name):
                out.append((field, kw[field], c))
        return out

    def _flag_family(self, resp, first_name, last_name, phone, email, family, dropped):
        """Tag the new contact for the front desk and leave a note saying who shares what. Never fails the contact."""
        try:
            data = resp.json()
            cid = (data.get("contact") or {}).get("id") or data.get("id")
            if not cid:
                return
            lines = ["Phone number or email belongs to another contact."]
            for field, value, c in family:
                other = f"{c.get('firstName') or ''} {c.get('lastName') or ''}".strip() or c.get("contactName") or "?"
                lines.append(f"First contact: {other} (contact {c.get('id')}) already has this {field}: {value}.")
            if not family:
                lines.append(f"Their {' and '.join(dropped)} already belongs to another contact.")
            if dropped:
                lines.append(f"GHL doesn't allow the same {' / '.join(dropped)} twice, so this contact was created "
                             f"WITHOUT it.")
            self.add_contact_note(cid, "\n".join(lines))
            self.add_contact_tags(cid, [self._family_tag()])
            print(f"  NOTE - {first_name} {last_name}: phone/email already on another contact -> tagged "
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

    CALLER_ID_WORDS = ("wireless", "caller", "unknown", "unavailable", "private", "cell phone", "cellular", "mobile",
                       "toll free", "anonymous", "restricted", "name not", "no name")
    PROVINCES = ("on", "qc", "bc", "ab", "mb", "sk", "ns", "nb", "nl", "pe", "yt", "nt", "nu", "canada")

    @staticmethod
    def _no_real_name(contact):
        """A contact whose "name" isn't a person's name: only a phone number or a dash ("(437) 829-7976", "-"), or the
        caller ID a phone call left ("TORONTO ON", "WIRELESS CALLER", "MISSISSAUGA ON"). Whoever's phone it holds is
        that person."""
        raw = " ".join(str(contact.get(k) or "") for k in ("firstName", "lastName")).strip() \
            or str(contact.get("contactName") or contact.get("name") or "").strip()
        if not re.search(r"[A-Za-z]", raw):
            return True                       # a phone number, a dash, or nothing
        low = re.sub(r"\s+", " ", raw.lower())
        if any(w in low for w in GHLClient.CALLER_ID_WORDS):
            return True
        words = low.replace(",", " ").split()
        return raw.upper() == raw and len(words) >= 2 and words[-1] in GHLClient.PROVINCES   # "TORONTO ON"

    @staticmethod
    def same_person(contact, first_name, last_name):
        """Whether a contact that ALREADY HOLDS this patient's phone (or email) is this patient. The phone / email
        decide which contact it is; the name only keeps two different people of one family apart:
          * the same name, or no name at all                                   -> yes
          * no real name: a phone number, "-", a caller ID ("TORONTO ON")     -> yes
          * the whole name typed in one field ("Patrice Yasser" as first name) -> yes
          * a placeholder holding their name ("asmisharma710")                 -> yes
          * the same first name ("Patrice" vs "Patrice Yasser", "Maria Lopez" vs "Maria Garcia") -> yes
          * one first name the start of the other, 3+ letters ("Pat" vs "Patrice") -> yes
          * first names that clearly differ ("John Lee" vs "Mary Lee")         -> no: a family member"""
        if GHLClient._names_match(contact, first_name, last_name) or \
                GHLClient._placeholder_match(contact, first_name, last_name) or GHLClient._no_real_name(contact):
            return True
        sq = lambda v: re.sub(r"[^a-z]", "", str(v or "").lower())
        cf, cl = sq(contact.get("firstName")), sq(contact.get("lastName"))
        if not cf and not cl:
            cf = sq(contact.get("contactName") or contact.get("name"))
        pf, pl = sq(first_name), sq(last_name)
        if not cf or not pf:
            return False
        if cf == pf or cf == pf + pl:
            return True
        short, long_ = sorted((cf, pf), key=len)
        return len(short) >= 3 and long_.startswith(short)

    def _same_person_contact(self, first_name, last_name, phone, email):
        """The existing contact for THIS person. The PHONE is the identifier, then the EMAIL: the contact holding the
        phone (else the email) is taken when same_person() says the names fit; a website lead who typed only
        "Patrice" is the clinic's "Patrice Yasser". A contact holding them under a clearly different first name is a
        family member: never picked, never renamed (this person then gets their own contact, tagged
        SHARED_DETAILS_TAG, with a note naming the first one)."""
        for kw in ({"phone": phone} if phone else None, {"email": email} if email else None):
            if not kw:
                continue
            try:
                found = self.find_contact_by_phone_or_email(**kw)
            except requests.HTTPError:
                found = None
            c = (found or {}).get("contact")
            if c and c.get("id") and self.same_person(c, first_name, last_name):
                return found
        return None

    # Tags only a PATIENT's contact carries (the sync, the imports): a contact with one of these isn't a lead.
    PATIENT_CONTACT_TAGS = {"oryx import", "open dental import", "open dental patient", "oryx patient",
                            "sync existing patient", "od new patient"}
    DUP_NAME = re.compile(r"(?i)(_dup\d*\b|\bdup(licate)?\d*\b)")

    @staticmethod
    def is_dup_record(first_name, last_name):
        """A record the clinic marked as a DUPLICATE in the practice system ("Al-Rawi_dup2", "Dup", "duplicate"):
        not a real patient, never put in GHL. Real names like "Dupont" don't match."""
        return bool(GHLClient.DUP_NAME.search(f"{first_name or ''} {last_name or ''}"))

    # Common nicknames (both ways): a lead who typed "Mike" on a form is the clinic's "Michael".
    NICKNAMES = [
        ("michael", "mike", "mikey", "mick"), ("robert", "bob", "rob", "bobby", "robbie"), ("william", "bill", "will", "billy", "liam"),
        ("james", "jim", "jimmy", "jamie"), ("joseph", "joe", "joey"), ("john", "jack", "johnny", "jon"),
        ("elizabeth", "liz", "beth", "betty", "eliza", "lisa"), ("katherine", "kate", "katie", "kathy", "kat"),
        ("catherine", "cathy", "cat", "kate"), ("anthony", "tony"), ("david", "dave"), ("christopher", "chris"),
        ("christina", "chris", "tina"), ("matthew", "matt"), ("nicholas", "nick"), ("alexander", "alex", "sasha"),
        ("alexandra", "alex", "sasha"), ("samuel", "sam"), ("samantha", "sam"), ("benjamin", "ben"), ("daniel", "dan", "danny"),
        ("thomas", "tom", "tommy"), ("stephen", "steve"), ("steven", "steve"), ("richard", "rick", "dick", "rich"),
        ("andrew", "andy", "drew"), ("patrick", "pat"), ("patricia", "pat", "trish", "patty"), ("jennifer", "jen", "jenny"),
        ("susan", "sue", "suzy"), ("margaret", "maggie", "peggy", "meg"), ("edward", "ed", "eddie", "ted"),
        ("charles", "charlie", "chuck"), ("timothy", "tim"), ("gregory", "greg"), ("jonathan", "jon"), ("joshua", "josh"),
        ("abigail", "abby"), ("rebecca", "becky", "becca"), ("victoria", "vicky", "tori"), ("deborah", "deb", "debbie"),
        ("kimberly", "kim"), ("jessica", "jess"), ("mohammed", "mo", "moe"), ("muhammad", "mo", "moe"),
        ("mohamed", "mo", "moe"), ("abdullah", "abdul"), ("francis", "frank"), ("frances", "fran"), ("henry", "hank"),
        ("lawrence", "larry"), ("leonard", "leo", "len"), ("raymond", "ray"), ("ronald", "ron"), ("donald", "don"),
        ("kenneth", "ken"), ("gerald", "gerry", "jerry"), ("peter", "pete"), ("phillip", "phil"), ("philip", "phil"),
    ]

    @staticmethod
    def close_names(contact, first_name, last_name):
        """The lead's name is a NICKNAME or SHORT FORM of the patient's (Patrice, Nov 19: "Mike" = "Michael", "Joo" =
        "John"), not a whole different name:
          * last name: the same, or empty on the lead (a form that asked only the first name)
          * first name: a known nickname pair, or SHORTER and starting with the same two letters.
        Same-length different names ("Mary" / "Mark": a couple sharing a phone) don't count."""
        sq = lambda v: re.sub(r"[^a-z]", "", str(v or "").lower())
        cf, cl = sq(contact.get("firstName")), sq(contact.get("lastName"))
        if not cf and not cl:
            parts = str(contact.get("contactName") or contact.get("name") or "").split()
            cf, cl = (sq(parts[0]) if parts else ""), (sq(" ".join(parts[1:])) if len(parts) > 1 else "")
        pf, pl = sq(first_name), sq(last_name)
        if not cf or not pf or (cl and cl != pl):
            return False
        if any(cf in group and pf in group for group in GHLClient.NICKNAMES):
            return True
        return len(cf) < len(pf) and len(cf) >= 2 and cf[:2] == pf[:2]

    def lead_holding(self, phone, email, first_name, last_name, taken=None):
        """The LEAD (a form, an ad, a call: a marketing win) that holds this patient's phone (first) or email under a
        NICKNAME or short form of their name ("Mike" on the form, "Michael" on his ID at the clinic; close_names). The
        phone / email find them, the name only has to be close (Patrice, Nov 19). Not a lead, so never taken:
          * a contact taken(contact_id) says belongs to another patient (the sync's links, the imports' lists),
          * a contact with a patient tag (made by the sync or an import for a patient).
        Contacts whose names already fit (same_person) are left to the usual matching. None if there's no such lead."""
        for kw in ({"phone": phone} if phone else None, {"email": email} if email else None):
            if not kw:
                continue
            try:
                found = self.find_contact_by_phone_or_email(**kw)
            except requests.HTTPError:
                found = None
            c = (found or {}).get("contact") or {}
            if not c.get("id") or self.same_person(c, first_name, last_name) or \
                    not self.close_names(c, first_name, last_name):
                continue
            tags = {str(t).strip().lower() for t in c.get("tags") or []}
            if (taken and taken(c["id"])) or tags & self.PATIENT_CONTACT_TAGS:
                continue                       # a family member's contact: this one stays theirs
            return c
        return None

    def fill_contact_details(self, contact_id, phone, email, first_name="", last_name=""):
        """A linked contact that lacks the phone / email the practice system now has (the clinic added it later):
        put it on. A detail GHL refuses because another contact holds it is left off; when that other contact is a
        family member this contact gets the tag and the note. Returns what was added, e.g. ["phone"]."""
        c = self.get_contact(contact_id) or {}
        add = {}
        if phone and not self._digits(c.get("phone")):
            add["phone"] = phone
        if email and not str(c.get("email") or "").strip():
            add["email"] = email
        done = []
        for k, v in add.items():
            resp = requests.put(f"{self.base_url}/contacts/{contact_id}", headers=self.headers, json={k: v}, timeout=30)
            if resp.status_code < 400:
                done.append(k)
                continue
            holder = ((self.find_contact_by_phone_or_email(**{k: v}) or {}).get("contact") or {})
            tagged = self._family_tag() and self._family_tag().lower() in \
                {str(t).strip().lower() for t in c.get("tags") or []}
            if holder.get("id") and holder["id"] != contact_id and self._family_tag() and not tagged and \
                    not self.same_person(holder, first_name, last_name):
                other = f"{holder.get('firstName') or ''} {holder.get('lastName') or ''}".strip() or "?"
                try:
                    self.add_contact_note(contact_id, f"Phone number or email belongs to another contact.\n"
                                                      f"First contact: {other} (contact {holder['id']}) already has "
                                                      f"this {k}: {v}.")
                    self.add_contact_tags(contact_id, [self._family_tag()])
                except Exception:
                    pass
            print(f"  NOTE - contact {contact_id}: couldn't add the {k} (GHL: {resp.status_code}); "
                  f"another contact holds it.", flush=True)
        return done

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

    def set_contact_fields(self, contact_id, values):
        """(Dec 11) Writes contact custom fields BY NAME ({"Booking Treatment": "Cleaning", ...}), making a text field
        on the contact for any name the clinic's GHL doesn't have yet. The ids are looked up once per run."""
        ids = self.__dict__.setdefault("_contact_field_ids", {})
        if any(n not in ids for n in values):
            resp = requests.get(f"{self.base_url}/locations/{config.GHL_LOCATION_ID}/customFields",
                                headers=self.headers, params={"model": "contact"}, timeout=30)
            resp.raise_for_status()
            for fd in resp.json().get("customFields", []):
                if fd.get("name") and fd.get("id"):
                    ids.setdefault(fd["name"], fd["id"])
            for name in values:
                if name in ids:
                    continue
                resp = requests.post(f"{self.base_url}/locations/{config.GHL_LOCATION_ID}/customFields",
                                     headers=self.headers, json={"name": name, "dataType": "TEXT", "model": "contact"},
                                     timeout=30)
                if resp.status_code >= 400:
                    print(f"  DEBUG - GHL response body: {resp.text}")
                resp.raise_for_status()
                body = resp.json() or {}
                fd = body.get("customField") or body
                if fd.get("id"):
                    ids[name] = fd["id"]
        fields = [{"id": ids[n], "field_value": v} for n, v in values.items() if n in ids]
        if not fields:
            return
        resp = requests.put(f"{self.base_url}/contacts/{contact_id}", headers=self.headers,
                            json={"customFields": fields}, timeout=30)
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()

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

    # Contact sources this program (or an import) wrote: only these are ever replaced by the patient source.
    # Anything else is GHL's own attribution of a lead (a form, an ad, a call) and is kept.
    OUR_SOURCES = {"", "oryx import", "oryx sync", "open dental sync", "open dental import", "oryx patient",
                   "open dental patient"}

    def set_contact_source(self, contact_id, source, current=None):
        """Put the PATIENT SOURCE in the contact's Source when it is empty or one of ours. Returns True if written."""
        source = str(source or "").strip()[:255]
        if not source:
            return False
        if current is None:
            current = (self.get_contact(contact_id) or {}).get("source")
        if str(current or "").strip().lower() not in self.OUR_SOURCES or str(current or "").strip() == source:
            return False
        resp = requests.put(f"{self.base_url}/contacts/{contact_id}", headers=self.headers,
                            json={"source": source}, timeout=30)
        if resp.status_code >= 400:
            print(f"  DEBUG - GHL response body: {resp.text}")
        resp.raise_for_status()
        return True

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

    def search_opportunities_by_contact(self, contact_id, pipeline_id=None, status=None):
        """All opportunities belonging to one contact (used when the
        sync tag is added to a contact rather than an opportunity).
        status="all": also won / lost / abandoned cards (GHL leaves those out by default)."""
        params = {"location_id": config.GHL_LOCATION_ID, "contact_id": contact_id}
        if pipeline_id:
            params["pipeline_id"] = pipeline_id
        if status:
            params["status"] = status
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

    def patient_email_on(self, calendar_id):
        """Whether the calendar's own "Appointment confirmed" email to the patient (the contact) is on in GHL (Dec 4)."""
        d = self._cal("GET", f"/calendars/{calendar_id}/notifications")
        rows = d if isinstance(d, list) else (d or {}).get("notifications") or []
        return any(isinstance(n, dict) and n.get("receiverType") == "contact" and n.get("channel") == "email"
                   and n.get("notificationType") == "confirmation" and n.get("isActive") and not n.get("deleted")
                   for n in rows)

    def send_sms(self, contact_id, text):
        """(Dec 15) A text to the contact from the clinic's GHL number (the booking form's phone check). Needs a
        texting number on the sub-account (in the US also its A2P registration) and conversations/message.write."""
        return self._cal("POST", "/conversations/messages", json={"type": "SMS", "contactId": contact_id, "message": text})

    def list_workflows(self):
        """(Dec 16) The sub-account's workflows [{id, name, status}] (workflows.readonly)."""
        data = self._cal("GET", "/workflows/", params={"locationId": config.GHL_LOCATION_ID})
        return data.get("workflows") or []

    def add_to_workflow(self, contact_id, workflow_id):
        """(Dec 16) Starts a workflow for the contact, as if its trigger had fired (contacts.write)."""
        return self._cal("POST", f"/contacts/{contact_id}/workflow/{workflow_id}", json={})

    def send_email(self, contact_id, subject, html):
        """An email to the contact from the clinic's GHL (it shows in their conversation). GHL needs the app's
        conversations/message.write permission (Dec 4: a clinic connected before then connects GHL again)."""
        return self._cal("POST", "/conversations/messages",
                         json={"type": "Email", "contactId": contact_id, "subject": subject, "html": html})

    def create_calendar_appointment(self, calendar_id, contact_id, start_iso, end_iso, title,
                                    user_id=None, notify=True, description=None):
        """Book a patient into a GHL calendar (used by the online scheduler). Returns the new event id.
        description (Dec 4): the phone and email typed on the form, for the team's booking email."""
        body = {"calendarId": calendar_id, "locationId": config.GHL_LOCATION_ID, "contactId": contact_id,
                "startTime": start_iso, "endTime": end_iso, "title": title,
                "appointmentStatus": "confirmed", "ignoreFreeSlotValidation": True, "toNotify": bool(notify)}
        if user_id:
            body["assignedUserId"] = user_id
        if description:
            body["description"] = description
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