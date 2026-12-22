"""Events from Profound's GHL app: GHL sends every subscribed event (a card created / moved, a contact
or an appointment changed) for EVERY sub-account that installed the app to ONE address:

    POST /events/crm          (GHL refuses addresses with "ghl" / "highlevel" in them)

Every event is checked and counted (below). A clinic with GHL_EVENTS = app (<CLINIC>__CFG_GHL_EVENTS=app) also gets
it passed on to its own /ghl address, exactly as its GHL workflows did, with the same filters (forward()):
  card created / changed / status / stage / value     -> opportunity_id (+ contact_id)   (was: no filter)
  contact created / changed WITH the sync tag          -> contact_id   (was: "Contact Tag added Sync to Open Dental")
  appointment created / changed WITH a patient          -> appointment_id   (a "Busy" block has no patient)
  deleted cards and appointments are not passed on (the workflows didn't either).
Only events with a valid signature are passed on.
  * the signature: X-GHL-Signature (Ed25519) checked with GHL's public key, GHL_WEBHOOK_PUBLIC_KEY on the server
    (copied from GHL's webhook documentation). Without the key, events are counted as "not checked". While GHL
    switches keys (Dec 21, 2026), GHL_WEBHOOK_PUBLIC_KEY_2 holds the next one: either passes. Refused events are
    counted (refused_since) and 5+ in an hour email the owner (server_alerts.py).
  * which clinic: the event's locationId compared with each clinic's GHL_LOCATION_ID.
  * per clinic: how many of each type, when the last came, and the NAMES of the fields an event has (never the
    values: no names, phones or emails are kept), in DATA_ROOT/dashboard/app_events.json.
"""
import base64
import json
import os
import threading
import time
from collections import deque

from flask import Blueprint, jsonify, request

events_bp = Blueprint("crm_events", __name__)
_LOCK = threading.Lock()
_SEEN = deque(maxlen=2000)            # webhook ids already counted (GHL may send one twice)
KEEP_LAST = 30


def _file():
    root = os.environ.get("DATA_ROOT") or os.environ.get("DATA_DIR") or "."
    d = os.environ.get("DASHBOARD_DIR") or os.path.join(root, "dashboard")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "app_events.json")


def load():
    try:
        with open(_file()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(data):
    tmp = _file() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, _file())


def _keys():
    """GHL's public keys: GHL_WEBHOOK_PUBLIC_KEY (the one in use) and GHL_WEBHOOK_PUBLIC_KEY_2 (the next one, while
    GHL switches keys: Dec 21, 2026). Each as PEM or the bare base64 GHL's email shows; one setting may hold several
    PEM blocks. A key that can't be read is skipped (the others still work)."""
    import re
    from cryptography.hazmat.primitives.serialization import load_pem_public_key
    out = []
    for name in ("GHL_WEBHOOK_PUBLIC_KEY", "GHL_WEBHOOK_PUBLIC_KEY_2"):
        text = os.environ.get(name, "").replace("\\n", "\n").strip()
        if not text:
            continue
        blocks = re.findall(r"-----BEGIN PUBLIC KEY-----.*?-----END PUBLIC KEY-----", text, re.S) or [
            "-----BEGIN PUBLIC KEY-----\n" + re.sub(r"\s+", "", text) + "\n-----END PUBLIC KEY-----"]
        for block in blocks:
            try:
                out.append(load_pem_public_key(block.encode()))
            except Exception:
                continue
    return out


def verify(raw, signature):
    """True / False when GHL's public key is set (either key passes, during a key switch); None when none is set
    (can't tell)."""
    if not (os.environ.get("GHL_WEBHOOK_PUBLIC_KEY", "").strip() or os.environ.get("GHL_WEBHOOK_PUBLIC_KEY_2", "").strip()):
        return None
    if not signature:
        return False
    try:
        sig = base64.b64decode(signature)
    except Exception:
        return False
    # GHL's guide signs the body as JSON.stringify() writes it: usually the very bytes sent, else the compact form
    tries = [raw]
    try:
        tries.append(json.dumps(json.loads(raw), separators=(",", ":"), ensure_ascii=False).encode())
    except ValueError:
        pass
    for key in _keys():
        for body in tries:
            try:
                key.verify(sig, body)
                return True
            except Exception:
                continue
    return False


_REFUSED = deque(maxlen=500)    # when events were refused for their signature (the alert email counts them)


def refused_since(t):
    """How many events were refused for their signature since t (epoch seconds)."""
    return sum(1 for x in list(_REFUSED) if x >= t)


def clinic_for(location_id):
    """The clinic whose GHL_LOCATION_ID is this location, or ""."""
    if not location_id:
        return ""
    try:
        import launcher
        ids = launcher.clinic_ids(os.environ)
        for cid in ids:
            _s, own = launcher.split_environment(cid, ids, os.environ)
            if str(own.get("GHL_LOCATION_ID") or own.get("CFG_GHL_LOCATION_ID") or "") == str(location_id):
                return cid
    except Exception:
        pass
    return ""


def clinic_settings(cid):
    import launcher
    _s, own = launcher.split_environment(cid, launcher.clinic_ids(os.environ), os.environ)
    return own


def _get(own, name, default=""):
    return str(own.get("CFG_" + name) or own.get(name) or default).strip().strip('"')


def forward_payload(ev, own):
    """What the clinic's /ghl gets for this event, or None (not passed on, like the workflows' filters)."""
    kind = str(ev.get("type") or "")
    if kind.startswith("Opportunity") and kind != "OpportunityDelete" and ev.get("id"):
        out = {"opportunity_id": ev["id"]}
        if ev.get("contactId"):
            out["contact_id"] = ev["contactId"]
        return out
    if kind in ("ContactCreate", "ContactUpdate", "ContactTagUpdate") and ev.get("id"):
        tag = _get(own, "GHL_SYNC_TAG", "Sync to Open Dental").lower()
        tags = {str(t).strip().lower() for t in ev.get("tags") or []}
        if tag in tags:
            return {"contact_id": ev["id"]}
        # Dec 22: a phone / email added in GHL fills an empty one in Open Dental, for clinics synced by their computer
        if kind == "ContactUpdate" and _get(own, "OPENDENTAL_ROUTE").lower() == "agent":
            return {"contact_id": ev["id"], "only_details": True}
        return None
    if kind in ("AppointmentCreate", "AppointmentUpdate"):
        a = ev.get("appointment") if isinstance(ev.get("appointment"), dict) else {}
        if a.get("id") and a.get("contactId"):
            return {"appointment_id": a["id"], "contact_id": a["contactId"]}
    return None


def _send(cid, payload):
    """Passes one event to the clinic's own /ghl (in the background, so GHL gets its answer at once)."""
    import requests
    import launcher
    ok = False
    try:
        own = clinic_settings(cid)
        clinic = launcher.CLINICS.get(cid)
        if clinic is not None and _get(own, "WEBHOOK_SECRET"):
            r = requests.post(f"http://127.0.0.1:{clinic.port}/ghl", params={"secret": _get(own, "WEBHOOK_SECRET")},
                              json=payload, timeout=30)
            ok = r.status_code < 300
    except Exception:
        ok = False
    with _LOCK:
        data = load()
        c = data.setdefault(cid, {"counts": {}, "fields": {}, "last": []})
        key = "forwarded" if ok else "forward_failed"
        c[key] = c.get(key, 0) + 1
        _save(data)


def _field_names(obj, prefix="", out=None, depth=0):
    out = set() if out is None else out
    if isinstance(obj, dict) and depth < 3:
        for k, v in obj.items():
            name = f"{prefix}{k}"
            out.add(name)
            _field_names(v, name + ".", out, depth + 1)
    return out


@events_bp.route("/events/crm", methods=["POST"])
def receive():
    raw = request.get_data() or b""
    ok = verify(raw, request.headers.get("X-GHL-Signature", ""))
    if ok is False:
        _REFUSED.append(time.time())
        return jsonify(error="bad signature"), 401
    try:
        ev = json.loads(raw or b"{}")
    except ValueError:
        return jsonify(error="not JSON"), 400
    if not isinstance(ev, dict):
        return jsonify(error="not an event"), 400
    wid = str(ev.get("webhookId") or request.headers.get("X-Webhook-Id") or "")
    kind = str(ev.get("type") or "unknown")[:60]
    loc = ev.get("locationId") or ""
    if not loc and isinstance(ev.get("location"), dict):
        loc = ev["location"].get("id") or ""
    loc = str(loc)
    cid = clinic_for(loc) or "(unknown location)"
    with _LOCK:
        if wid and wid in _SEEN:
            return jsonify(ok=True, repeat=True), 200
        if wid:
            _SEEN.append(wid)
        data = load()
        c = data.setdefault(cid, {"counts": {}, "fields": {}, "last": []})
        c["counts"][kind] = c["counts"].get(kind, 0) + 1
        c["fields"][kind] = sorted(set(c["fields"].get(kind, [])) | _field_names(ev))[:80]
        c["last"] = ([{"at": time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), "type": kind,
                       "location": loc, "id": str(ev.get("id") or "")[:40],
                       "checked": {True: "signature OK", None: "not checked (no public key)"}[ok]}]
                     + c["last"])[:KEEP_LAST]
        data["_total"] = data.get("_total", 0) + 1
        _save(data)
    if ok is True and cid in _clinic_ids():
        try:
            own = clinic_settings(cid)
            if _get(own, "GHL_EVENTS").lower() == "app":
                payload = forward_payload(ev, own)
                if payload:
                    threading.Thread(target=_send, args=(cid, payload), daemon=True).start()
        except Exception:
            pass                               # never fails GHL's delivery: it would only send it again
    return jsonify(ok=True), 200


def _clinic_ids():
    try:
        import launcher
        return launcher.clinic_ids(os.environ)
    except Exception:
        return []
