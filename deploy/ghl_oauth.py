"""Connecting a clinic's GHL sub-account through Profound's GHL Marketplace app (phase 3), instead of copying a
private token into the server's settings.

    GHL_APP_CLIENT_ID, GHL_APP_CLIENT_SECRET   from the app's Auth page (on the server only)
    GHL_APP_INSTALL_URL                        optional: the app's "Install link" from its Auth page; without it the
                                               link is built from the client id and SCOPES
    GHL_APP_VERSION_ID                         optional: the app's id (Manage -> Versions); without it, taken from
                                               the client id

How it works: Profound clicks "Connect GHL" for a clinic -> GHL asks which sub-account and to approve -> GHL sends
the browser back to /dashboard/connect/crm/callback with a one-time code -> exchange() turns it into an access token
(about 24 h) and a refresh token (single use, a year) -> both are saved ENCRYPTED in the vault for that clinic.
access_token() gives a working token, refreshing it first when it has less than 10 minutes left; the refresh is
done inside a locked vault step, so two copies of the program never use the same single-use refresh token.
"""
import time
from urllib.parse import urlencode

import vault

TOKEN_URL = "https://services.leadconnectorhq.com/oauth/token"
API = "https://services.leadconnectorhq.com"
CHOOSE_URL = "https://marketplace.gohighlevel.com/oauth/chooselocation"
VAULT_NAME = "ghl_oauth"
REFRESH_BEFORE = 600          # seconds left when the token is refreshed ahead of time
SCOPES = ("contacts.readonly contacts.write opportunities.readonly opportunities.write calendars.readonly "
          "calendars.write calendars/events.readonly calendars/events.write locations.readonly "
          "locations/customFields.readonly locations/customFields.write users.readonly "
          # the calls and numbers: where a contact with no source came from (the number it called)
          "conversations.readonly conversations/message.readonly phonenumbers.read numberpools.read "
          # (Dec 4) the confirmation for a patient booked with an email another contact has (scheduler.py)
          "conversations/message.write "
          # (Dec 11) the booking email: its CC / BCC lists go to the clinic's custom values booking_cc / booking_bcc,
          # and the workflow itself (only once GHL turns its Workflows API on for the clinic)
          "locations/customValues.readonly locations/customValues.write "
          "workflows.readonly workflows.write workflows.publish").split()


_CACHE = {}                   # clinic -> (access token, expires_at), in this process only


class OAuthError(RuntimeError):
    pass


def _env(name):
    import os
    return os.environ.get(name, "").strip()


def app_configured():
    return bool(_env("GHL_APP_CLIENT_ID") and _env("GHL_APP_CLIENT_SECRET"))


def install_url(redirect_uri, state):
    """Where the "Connect GHL" button sends the browser. state comes back unchanged (checked on the way back)."""
    base = _env("GHL_APP_INSTALL_URL")
    if base:
        return base + ("&" if "?" in base else "?") + urlencode({"state": state})
    return CHOOSE_URL + "?" + urlencode({"response_type": "code", "redirect_uri": redirect_uri,
                                         "client_id": _env("GHL_APP_CLIENT_ID"), "scope": " ".join(SCOPES),
                                         "version_id": app_version_id(), "state": state})


def app_version_id():
    """GHL's newer apps need version_id in the install link, or GHL answers "noAppVersionIdFound". It's the app's id:
    GHL_APP_VERSION_ID if set, else the part of the client id before the "-" (client ids look like <app id>-<code>)."""
    return _env("GHL_APP_VERSION_ID") or _env("GHL_APP_CLIENT_ID").split("-")[0]


def _post_token(form, http):
    r = http.post(TOKEN_URL, data=dict(form, client_id=_env("GHL_APP_CLIENT_ID"),
                                       client_secret=_env("GHL_APP_CLIENT_SECRET")),
                  headers={"Accept": "application/json"}, timeout=30)
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code >= 400 or not body.get("access_token"):
        # never include the request (it holds the secret) or the tokens in the message
        why = body.get("error_description") or body.get("error") or body.get("message") or f"HTTP {r.status_code}"
        raise OAuthError(f"GHL refused: {str(why)[:200]}")
    return body


def _record(body, old=None):
    old = old or {}
    return {"access_token": body["access_token"],
            "refresh_token": body.get("refresh_token") or old.get("refresh_token"),
            "expires_at": time.time() + float(body.get("expires_in") or 86400),
            "location_id": body.get("locationId") or old.get("location_id"),
            "company_id": body.get("companyId") or old.get("company_id"),
            "scope": body.get("scope") or old.get("scope"),
            "connected_at": old.get("connected_at") or time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()),
            "connected_by": old.get("connected_by"),
            "refreshed_at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), "error": None}


def exchange(code, redirect_uri, http=None):
    """The one-time code from the callback -> a token record (not saved yet: the caller checks the location first)."""
    http = http or __import__("requests")
    body = _post_token({"grant_type": "authorization_code", "code": code, "user_type": "Location",
                        "redirect_uri": redirect_uri}, http)
    if not body.get("locationId"):
        raise OAuthError("GHL didn't say which sub-account was connected (was an agency-level install chosen?)")
    return _record(body)


def save(clinic, record, who):
    _CACHE.pop(clinic, None)
    vault.put(clinic, VAULT_NAME, dict(record, connected_by=who))


def disconnect(clinic):
    _CACHE.pop(clinic, None)
    vault.delete(clinic, VAULT_NAME)


def status(clinic):
    """What the dashboard shows: never a token."""
    try:
        r = vault.get(clinic, VAULT_NAME)
    except Exception as e:
        return {"connected": False, "error": str(e)[:200]}
    if not r:
        return {"connected": False}
    granted = str(r.get("scope") or "").split()   # (Dec 4) a clinic connected before a permission was added
    return {"connected": True, "location_id": r.get("location_id"), "connected_at": _toronto(r.get("connected_at")),
            "connected_by": r.get("connected_by"), "refreshed_at": _toronto(r.get("refreshed_at")),
            "expires_in_min": int((float(r.get("expires_at") or 0) - time.time()) // 60), "error": r.get("error"),
            "missing": [x for x in SCOPES if x not in granted] if granted else []}


def _toronto(utc_text):
    """"2026-11-17 11:37:55" (saved in UTC) -> "2026-11-17 06:37" Toronto time, for the dashboard."""
    try:
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo
        t = datetime.strptime(str(utc_text), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        return t.astimezone(ZoneInfo("America/Toronto")).strftime("%Y-%m-%d %H:%M")
    except Exception:
        return utc_text


def access_token(clinic, http=None):
    """A working access token for the clinic's sub-account, refreshed first if it's about to run out.
    Raises OAuthError when the clinic isn't connected or GHL refuses the refresh (then: Connect GHL again)."""
    http = http or __import__("requests")
    hit = _CACHE.get(clinic)
    if hit and hit[1] - time.time() > REFRESH_BEFORE:
        return hit[0]                                             # no database trip for every GHL call
    stored = vault.get(clinic, VAULT_NAME)
    if stored and float(stored.get("expires_at") or 0) - time.time() > REFRESH_BEFORE:
        _CACHE[clinic] = (stored["access_token"], float(stored["expires_at"]))
        return stored["access_token"]

    def refresh(old):
        if not old:
            raise OAuthError("this clinic isn't connected to GHL yet")
        if float(old.get("expires_at") or 0) - time.time() > REFRESH_BEFORE:
            return old                          # another copy refreshed it while we waited for the lock
        try:
            body = _post_token({"grant_type": "refresh_token", "refresh_token": old.get("refresh_token"),
                                "user_type": "Location"}, http)
        except OAuthError as e:
            raise OAuthError(f"{e} - connect GHL again for this clinic")
        return _record(body, old)

    new = vault.update(clinic, VAULT_NAME, refresh)
    _CACHE[clinic] = (new["access_token"], float(new["expires_at"]))
    return new["access_token"]


def check(token, location_id, http=None):
    """Reads the sub-account's name with a fresh token: proves the token works for that location."""
    http = http or __import__("requests")
    r = http.get(f"{API}/locations/{location_id}", headers={"Authorization": f"Bearer {token}",
                                                             "Version": "2021-07-28", "Accept": "application/json"},
                 timeout=30)
    if r.status_code >= 400:
        raise OAuthError(f"the new token can't read the sub-account (HTTP {r.status_code})")
    loc = (r.json() or {}).get("location") or {}
    return loc.get("name") or location_id
