"""Profound's email sending through Resend (Dec 5): the bookings' BCC copies (booking_bcc.py).

The Resend API key is set on the dashboard (Admin > Email sending, Profound admins only) and kept encrypted in the
vault, under a Profound-wide entry (not a clinic's): never in a file, a setting or a page. With it, the From address
(notification@profoundconnector.com by default: Resend has the domain) and the sender's name.
"""
import re
import time

VAULT_OWNER, VAULT_NAME = "_profound", "email_sending"
API = "https://api.resend.com/emails"
DEFAULT_FROM, DEFAULT_NAME = "notification@profoundconnector.com", "Profound Connector"
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")


def settings():
    """{"key", "from", "name", "saved_at", "saved_by"}; {} when nothing is saved or the vault can't be read."""
    try:
        import vault
        d = vault.get(VAULT_OWNER, VAULT_NAME) if vault.configured() else None
    except Exception:
        d = None
    return d if isinstance(d, dict) else {}


def configured():
    return bool(settings().get("key"))


def save(key, from_email, from_name, who):
    """Saves the From (and the key when one is given: empty keeps the current one). ValueError for a bad From."""
    from_email, from_name, key = (from_email or "").strip(), (from_name or "").strip()[:80], (key or "").strip()
    if not EMAIL.match(from_email):
        raise ValueError("The From address doesn't look like an email address.")
    import vault
    old = settings()
    d = {"key": key or old.get("key") or "", "from": from_email, "name": from_name,
         "saved_at": time.strftime("%Y-%m-%d %H:%M", time.gmtime()), "saved_by": who}
    vault.put(VAULT_OWNER, VAULT_NAME, d)
    return d


def remove():
    import vault
    vault.delete(VAULT_OWNER, VAULT_NAME)


def send(to, subject, text, cc=None, bcc=None):
    """One email through Resend: to one address (or a list), with CC / BCC when given (Dec 7). (True, "") or
    (False, Resend's reason). Never raises."""
    s = settings()
    if not s.get("key"):
        return False, "no Resend key saved"
    import requests
    sender = f"{s['name']} <{s['from']}>" if s.get("name") else s.get("from") or DEFAULT_FROM
    try:
        body = {"from": sender, "to": list(to) if isinstance(to, (list, tuple)) else [to], "subject": subject, "text": text}
        if cc:
            body["cc"] = list(cc)
        if bcc:
            body["bcc"] = list(bcc)
        r = requests.post(API, json=body,
                          headers={"Authorization": f"Bearer {s['key']}", "Content-Type": "application/json"},
                          timeout=20)
    except Exception as e:
        return False, f"{e.__class__.__name__}"
    if r.status_code < 300:
        return True, ""
    try:
        why = (r.json() or {}).get("message") or r.text
    except Exception:
        why = r.text
    return False, f"HTTP {r.status_code}: {str(why)[:200]}"
