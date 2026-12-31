"""
Tells the clinic when someone books online, so the front desk can enter it in their own system (a read-only PMS such as Oryx can't be
written to). Two optional channels, both best-effort: a failure is logged and NEVER affects the patient's booking.

  config.py settings (all optional):
    SCHEDULER_ALERT_EMAILS        ["front-desk@clinic.com", ...]
    SMTP_HOST, SMTP_PORT (587), SMTP_USER, SMTP_PASSWORD, SMTP_FROM     the mailbox the alert is sent from
    SCHEDULER_ALERT_WEBHOOK_URL   "https://..." gets a JSON POST (a GHL inbound-webhook workflow, Slack, Zapier...)
    SCHEDULER_ALERT_DETAILS       "standard" (default: name, phone, email, visit, note) or "full" (+ birth date, gender)
"""

import smtplib
import threading
from email.message import EmailMessage

import requests

import config
from handlers import log


def _lines(b, full):
    out = [f"{b['name']}  -  {b['type']} ({b['minutes']} min)", f"   When:  {b['when']}",
           f"   Phone: {b['phone'] or '-'}", f"   Email: {b['email'] or '-'}"]
    if full:
        out += [f"   Birth date: {b['dob']}", f"   Gender: {b['gender']}"]
    if b.get("notes"):
        out.append(f"   Patient's note: {b['notes']}")
    if b.get("shares"):
        out.append(f"   Booked in the same visit as {b['shares']}")
    return out


def _message(bookings):
    full = str(getattr(config, "SCHEDULER_ALERT_DETAILS", "standard")).lower() == "full"
    try:
        import pms
        caps = pms.capabilities()
        read_only, label = not caps.writes_appointments, caps.label
        some = pms.writing()                    # Oryx takes some bookings (pms/oryx/bookings.py)
        if read_only and some and all(some.takes(b["name"]) for b in bookings):
            read_only = False
    except Exception:
        read_only, label = False, "the practice software"
    first = bookings[0]
    subject = (f"New online booking: {first['name']} - {first['when']}" if len(bookings) == 1
               else f"New online booking: {len(bookings)} patients - {first['when']}")
    body = ["A patient booked online.", ""]
    for b in bookings:
        body += _lines(b, full) + [""]
    body.append("It is on the GHL calendar now. " + (f"It is NOT in {label} yet: please add it there." if read_only
                else f"It is also being added to {label} automatically."))
    return subject, "\n".join(body)


def _email(subject, text):
    to = list(getattr(config, "SCHEDULER_ALERT_EMAILS", []) or [])
    host = getattr(config, "SMTP_HOST", "")
    if not (to and host):
        return
    msg = EmailMessage()
    sender = getattr(config, "SMTP_FROM", "") or getattr(config, "SMTP_USER", "")
    msg["Subject"], msg["From"], msg["To"] = subject, sender, ", ".join(to)
    msg.set_content(text)
    with smtplib.SMTP(host, int(getattr(config, "SMTP_PORT", 587)), timeout=20) as s:
        s.starttls()
        if getattr(config, "SMTP_USER", ""):
            s.login(config.SMTP_USER, getattr(config, "SMTP_PASSWORD", ""))
        s.send_message(msg)
    log(f"Clinic alert emailed to {', '.join(to)}.")


def _webhook(subject, text, bookings):
    url = getattr(config, "SCHEDULER_ALERT_WEBHOOK_URL", "")
    if not url:
        return
    full = str(getattr(config, "SCHEDULER_ALERT_DETAILS", "standard")).lower() == "full"
    keep = ("name", "type", "minutes", "when", "phone", "email", "notes") + (("dob", "gender") if full else ())
    r = requests.post(url, json={"subject": subject, "message": text,
                                 "bookings": [{k: b.get(k) for k in keep} for b in bookings]}, timeout=15)
    r.raise_for_status()
    log("Clinic alert sent to the webhook.")


def send(bookings, email=True):
    """bookings: [{name,type,minutes,when,phone,email,dob,gender,notes,shares}] that were just booked. email=False
    (Dec 11): the clinic's GHL workflow emails it about the booking, so this email would be a second one."""
    if not bookings:
        return
    subject, text = _message(bookings)
    for name, fn in (("email", lambda: _email(subject, text) if email else None),
                     ("webhook", lambda: _webhook(subject, text, bookings))):
        try:
            fn()
        except Exception as e:
            log(f"Clinic alert ({name}) failed: {e}")


def send_in_background(bookings, email=True):
    threading.Thread(target=send, args=(bookings, email), name="clinic-alert", daemon=True).start()
