"""Events from Profound's GHL app (OBSERVE MODE): GHL sends every subscribed event (a card created / moved, a contact
or an appointment changed) for EVERY sub-account that installed the app to ONE address:

    POST /events/crm          (GHL refuses addresses with "ghl" / "highlevel" in them)

For now nothing is passed on to the clinics (their GHL workflows still do that). This only checks and counts what
arrives, so we can see the real events before relying on them:
  * the signature: X-GHL-Signature (Ed25519) checked with GHL's public key, GHL_WEBHOOK_PUBLIC_KEY on the server
    (copied from GHL's webhook documentation). Without the key, events are counted as "not checked".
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


def verify(raw, signature):
    """True / False when GHL's public key is set; None when it isn't (can't tell)."""
    pem = os.environ.get("GHL_WEBHOOK_PUBLIC_KEY", "").strip()
    if not pem:
        return None
    if not signature:
        return False
    try:
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
        if "BEGIN" not in pem:
            pem = "-----BEGIN PUBLIC KEY-----\n" + pem + "\n-----END PUBLIC KEY-----"
        key = load_pem_public_key(pem.replace("\\n", "\n").encode())
        key.verify(base64.b64decode(signature), raw)
        return True
    except Exception:
        return False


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
    return jsonify(ok=True), 200
