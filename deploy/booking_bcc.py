"""BCC on booking alerts (Dec 4): a hidden copy of each online booking, to the BCC addresses of its calendar.

GHL's own booking alert (the calendar's notification) can't BCC, so the server sends these copies itself, from its
own mailbox (BOOKING_SMTP_*; Dec 5: never the alert Gmail, which is only for server problems). Those settings live
only in the front door's process (launcher.py drops them from the clinics'), so:
  - the clinic's booking form (scheduler.py) leaves one small note per booking in its folder, booking_bcc/<id>.json:
    who, the service, when, which calendar, and (Dec 7) the phone and email (never a birth date);
  - the front door's watchdog (server_alerts.look, every minute) sends each note, then deletes it. Dec 7 (option a): a
    calendar whose team member's email is kept (CFG_GHL_BOOKING_TO) gets ONE email from Profound, To the team member,
    CC the card's CC list (everyone sees who else got it), BCC the hidden copies and the Profound team, with GHL's
    details; GHL's own email to them is switched off. Other calendars: a hidden copy to each BCC address and the
    Profound team, without the phone or email (GHL still emails the team member itself).
A calendar with nobody to send to: the note is deleted, nothing sent. The mailbox not set or not taking it: kept and
tried again, for a day.
"""
import json
import os
import smtplib
import time
import uuid
from email.message import EmailMessage

FOLDER = "booking_bcc"
KEEP_HOURS = 24
FIELDS = ("cal", "cal_name", "name", "type", "when", "phone", "email", "server", "new", "message", "belongs")   # phone / email: Dec 7, for the one email


def log(msg):
    print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] booking BCC: {msg}", flush=True)


def queue(entry, folder=None):
    """The clinic's booking form: a note for this booking (never raises: a booking is never held up by it). Only in a
    clinic started by the front door (CLINIC_CHILD, its folder DATA_DIR): elsewhere nobody would send it."""
    if folder is None:
        if os.environ.get("CLINIC_CHILD") != "1":
            return
        folder = os.environ.get("DATA_DIR") or os.getcwd()
    try:
        d = os.path.join(folder, FOLDER)
        os.makedirs(d, exist_ok=True)
        note = {k: str(entry.get(k) or "") for k in FIELDS}
        note["at"] = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime())
        path = os.path.join(d, f"{time.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}.json")
        with open(path + ".tmp", "w") as f:
            json.dump(note, f)
        os.replace(path + ".tmp", path)
    except Exception as e:
        log(f"couldn't leave the note ({e.__class__.__name__})")


def pending(folder):
    """[(path, note)] of the notes in a clinic's folder, oldest first."""
    d = os.path.join(folder, FOLDER)
    try:
        names = sorted(n for n in os.listdir(d) if n.endswith(".json"))
    except OSError:
        return []
    out = []
    for n in names:
        p = os.path.join(d, n)
        try:
            with open(p) as f:
                note = json.load(f)
        except (OSError, ValueError):
            note = None
        out.append((p, note if isinstance(note, dict) else None))
    return out


def lists(cid):
    """{calendar id: [BCC emails]} of a clinic added from the dashboard (CFG_GHL_BOOKING_BCC)."""
    import clinic_registry
    raw = ((clinic_registry.get(cid) or {}).get("settings") or {}).get("CFG_GHL_BOOKING_BCC")
    data = json.loads(raw or "{}")
    return data if isinstance(data, dict) else {}


PROFOUND = ("_profound", "booking_bcc")   # Dec 7: the Profound team's emails, a hidden copy of every booking


# Dec 11 (Patrice): the Profound team's list until it's changed on a Booking alerts card
DEFAULT_PROFOUND = ("fadi@profoundom.com", "lina@profoundom.com", "john.tayab@gmail.com",
                    "amir.kamal.business@gmail.com")


def profound_list():
    """The Profound team's emails that get a hidden copy of every online booking, at every clinic (set once, on any
    clinic's Booking alerts card). Never saved, or not readable: DEFAULT_PROFOUND (Dec 11). Saved empty: nobody."""
    try:
        import vault
        if not vault.configured():
            return list(DEFAULT_PROFOUND)
        data = vault.get(*PROFOUND)
        return [str(x) for x in data if x] if isinstance(data, list) else list(DEFAULT_PROFOUND)
    except Exception:
        return list(DEFAULT_PROFOUND)


SKIP = "CFG_GHL_PROFOUND_SKIP"   # Dec 11: [emails] of the Profound team removed for ONE clinic (e.g. Demo Dental)


def profound_skip(cid):
    """The Profound team's emails removed for this clinic on its Booking alerts card ([] when none)."""
    try:
        import clinic_registry
        raw = ((clinic_registry.get(cid) or {}).get("settings") or {}).get(SKIP)
        data = json.loads(raw or "[]")
        return [str(x) for x in data] if isinstance(data, list) else []
    except Exception:
        return []


def profound_for(cid, team=None):
    """The Profound team's emails that get this clinic's bookings: the list, minus the ones removed for it."""
    skip = set(profound_skip(cid))
    return [x for x in (profound_list() if team is None else team) if x not in skip]


WORKFLOW = "CFG_GHL_WORKFLOW_EMAIL"   # Dec 11: a GHL workflow sends the clinic's booking email; "0" = no (default: yes)


def workflow_sends(cid):
    """Dec 11: the clinic's booking email is sent by its GHL workflow (on by default, Patrice; "0" switches a clinic
    back): the Profound server sends nothing of its own for it, and GHL's calendar email stays off."""
    try:
        import clinic_registry
        return str(((clinic_registry.get(cid) or {}).get("settings") or {}).get(WORKFLOW) or "").strip() != "0"
    except Exception:
        return True


def save_profound_list(emails):
    import vault
    vault.put(*PROFOUND, [str(x).strip().lower() for x in emails if str(x).strip()])


def _setting(cid, name):
    import clinic_registry
    raw = ((clinic_registry.get(cid) or {}).get("settings") or {}).get(name)
    data = json.loads(raw or "{}")
    return data if isinstance(data, dict) else {}


def to_lists(cid):
    """Dec 7: {calendar id: its team member's email} of the calendars whose booking email the Profound server sends
    (CFG_GHL_BOOKING_TO, kept when the Booking alerts card is saved). A calendar not in it: GHL sends its own."""
    return {k: v for k, v in _setting(cid, "CFG_GHL_BOOKING_TO").items() if isinstance(v, str) and v}


def wf_to_lists(cid):
    """(Dec 11) {calendar id: its team member's email} of a workflow clinic (CFG_GHL_BOOKING_WF_TO, kept on Save): the
    To of its GHL workflow's "Booking To - <calendar>", and of the server's email for a booking the workflow can't
    see (a patient with no phone / email of their own and nobody of the visit to share an email with)."""
    return {k: v for k, v in _setting(cid, "CFG_GHL_BOOKING_WF_TO").items() if isinstance(v, str) and v}


def cc_lists(cid):
    """{calendar id: [CC emails]}: the card's CC boxes (CFG_GHL_BOOKING_ALERTS)."""
    return {k: [x for x in v if x] for k, v in _setting(cid, "CFG_GHL_BOOKING_ALERTS").items() if isinstance(v, list)}


def full_message(note, clinic):
    """(subject, text) of the one email (Dec 7): GHL's details, the phone and email included."""
    who = note.get("name") or "a patient"
    subject = f"New appointment: {who} - {note.get('type') or 'online booking'} ({clinic})"
    lines = [f"A new appointment was booked online with {clinic}.", "",
             f"Appointment:    {note.get('type') or '-'}",
             f"Date and time:  {note.get('when') or '-'}",
             f"Contact name:   {who}",
             f"Phone:          {note.get('phone') or '-'}",
             f"Email:          {note.get('email') or '-'}",
             f"Calendar:       {note.get('cal_name') or note.get('cal') or '-'}"]
    return subject, "\n".join(lines)


def clinic_message(note, clinic):
    """(Dec 12) (subject, text) of the server's email to a workflow clinic about a booking its workflow can't see,
    worded like that workflow's email (Patrice's Rose City format)."""
    who = note.get("name") or "-"
    lines = [f"Hi {clinic} Team,", "There is a new Appointment Form", "",
             f"New Patient? {note.get('new') or '-'}",
             f"Patient Name: {who}",
             f"Patient Email: {note.get('email') or '-'}",
             f"Patient Phone: {note.get('phone') or '-'}",
             f"Patient Treatment: {note.get('type') or '-'}",
             f"Date and Time: {note.get('when') or '-'}",
             f"Message: {note.get('message') or '-'}"]
    if note.get("belongs"):   # (Dec 12) why the email / phone aren't on the patient's contact
        lines += ["", note["belongs"]]
    return "New Website Appointment Form Opportunity in CRM - Immediate Attention Required", "\n".join(lines)


def can_send(environ=None):
    """The Profound server can send emails (Resend saved on the dashboard, or the booking mailbox on Render)."""
    try:
        import email_sender
        if email_sender.configured():
            return True
    except Exception:
        pass
    s = mailbox(environ)
    return bool(s["user"] and s["password"])


def send_mail(to, cc, bcc, subject, text, environ=None):
    """One email To / CC / BCC (Dec 7). True when it was taken; never raises. Resend first, else the booking mailbox."""
    try:
        import email_sender
        if email_sender.configured():
            ok, why = email_sender.send(to, subject, text, cc=cc, bcc=bcc)
            if not ok:
                log(f"Resend didn't take the booking email ({why})")
            return ok
    except Exception as e:
        log(f"Resend: {e.__class__.__name__}")
        return False
    s = mailbox(environ)
    if not (s["user"] and s["password"]):
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"{s['name']} <{s['from']}>" if s["name"] else s["from"]
    msg["To"] = ", ".join(to)
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg.set_content(text)
    try:
        with smtplib.SMTP(s["host"], s["port"], timeout=20) as smtp:
            smtp.starttls()
            smtp.login(s["user"], s["password"])
            smtp.send_message(msg, to_addrs=list(dict.fromkeys(list(to) + list(cc) + list(bcc))))
        return True
    except Exception as e:
        log(f"the booking mailbox didn't take the booking email ({e.__class__.__name__}: {str(e)[:120]})")
        return False


def clinic_name(cid):
    try:
        import clinic_registry
        return (clinic_registry.get(cid) or {}).get("name") or cid
    except Exception:
        return cid


def message(note, clinic):
    """(subject, text) of the hidden copy."""
    subject = f"New online booking: {note.get('name') or 'a patient'} - {clinic}"
    lines = ["A patient booked online.", "",
             f"Patient:  {note.get('name') or '-'}",
             f"Service:  {note.get('type') or '-'}",
             f"When:     {note.get('when') or '-'}",
             f"Calendar: {note.get('cal_name') or note.get('cal') or '-'}",
             f"Clinic:   {clinic}"]
    return subject, "\n".join(lines)


BOOKING_SETTINGS = ("BOOKING_SMTP_USER", "BOOKING_SMTP_PASSWORD", "BOOKING_SMTP_HOST", "BOOKING_SMTP_PORT",
                    "BOOKING_SMTP_FROM", "BOOKING_SMTP_FROM_NAME")


def mailbox(environ=None):
    """The mailbox that sends the copies: BOOKING_SMTP_* on Render, its own (Dec 5, Patrice: never the alert Gmail,
    which is only for server problems). Not set: no copies are sent."""
    env = os.environ if environ is None else environ
    try:
        port = int(env.get("BOOKING_SMTP_PORT") or 587)
    except ValueError:
        port = 587
    return {"user": str(env.get("BOOKING_SMTP_USER") or "").strip(),
            "password": str(env.get("BOOKING_SMTP_PASSWORD") or "").replace(" ", ""),
            "host": str(env.get("BOOKING_SMTP_HOST") or "smtp.gmail.com").strip(), "port": port,
            "name": str(env.get("BOOKING_SMTP_FROM_NAME") or "").strip(),
            # the address it's sent from (Dec 5: e.g. notification@profoundconnector.com through a sending service,
            # whose sign-in user is often not an address, like "apikey"); not set: the sign-in user
            "from": str(env.get("BOOKING_SMTP_FROM") or env.get("BOOKING_SMTP_USER") or "").strip()}


def send_one(to, subject, text, environ=None):
    """One email to one address. True when it was taken; never raises.
    Resend first (the key saved on the dashboard, Admin > Email sending); without one, the booking mailbox on Render."""
    try:
        import email_sender
        if email_sender.configured():
            ok, why = email_sender.send(to, subject, text)
            if not ok:
                log(f"Resend didn't take a copy ({why})")
            return ok
    except Exception as e:
        log(f"Resend: {e.__class__.__name__}")
        return False
    s = mailbox(environ)
    if not (s["user"] and s["password"]):
        return False
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = f"{s['name']} <{s['from']}>" if s["name"] else s["from"]
    msg["To"] = to
    msg.set_content(text)
    try:
        with smtplib.SMTP(s["host"], s["port"], timeout=20) as smtp:
            smtp.starttls()
            smtp.login(s["user"], s["password"])
            smtp.send_message(msg)
        return True
    except Exception as e:
        log(f"the booking mailbox didn't take a copy ({e.__class__.__name__}: {str(e)[:120]})")
        return False


def send_pending(clinics, data_root, now=None, lists_for=None, name_of=None, send=None, everyone=None, to_for=None,
                 cc_for=None, send_mail=None, workflow_for=None, wf_to_for=None):
    """The front door: every clinic's notes sent. A calendar whose email the Profound server sends (Dec 7): one email
    To its team member, CC the others, BCC the hidden copies and the Profound team. Otherwise (GHL emails the team
    member itself): a hidden copy to each BCC address and to the Profound team, each address once, without the
    phone or email. A clinic whose GHL workflow sends its booking email (Dec 11): nothing sent, its notes (with the
    phone and email) deleted. Returns the emails sent."""
    now = time.time() if now is None else now
    lists_for, name_of, send = lists_for or lists, name_of or clinic_name, send or send_one
    to_for, cc_for, mail = to_for or to_lists, cc_for or cc_lists, send_mail or globals()["send_mail"]
    team = None
    total = 0
    for cid in clinics:
        notes = pending(os.path.join(data_root, cid))
        if not notes:
            continue
        wf = (workflow_for or workflow_sends)(cid)
        if wf:   # Dec 11: its GHL workflow emails everyone, except about a note marked "server" (no form went to GHL)
            for path, note in notes:
                if not (note and note.get("server") == "1"):
                    try:
                        os.remove(path)
                    except OSError:
                        pass
            notes = [(p, n) for p, n in notes if n and n.get("server") == "1"]
            if not notes:
                continue
        try:
            bcc = lists_for(cid) or {}
            tos, ccs = (wf_to_for or wf_to_lists)(cid) if wf else to_for(cid), cc_for(cid) or {}
            tos = tos or {}
        except Exception as e:      # the lists can't be read right now: the notes wait for the next look
            log(f"{cid}: couldn't read its BCC lists ({e.__class__.__name__})")
            continue
        if team is None:   # read once per look, only when there is something to send
            team = list((everyone or profound_list)() or [])
        mine = profound_for(cid, team)   # Dec 11: minus the ones removed for this clinic
        for path, note in notes:
            to = [x for x in (bcc.get((note or {}).get("cal")) or []) if x] if note else []
            to = list(dict.fromkeys(to + mine)) if note else []
            ok = True
            main = tos.get(note.get("cal")) if note else None
            if wf and not main:   # no team member known: the first CC address is the To
                main = next((x for x in ccs.get(note.get("cal")) or [] if x), None)
            if main:   # Dec 7: the one email, with a real CC
                cc = [x for x in dict.fromkeys(ccs.get(note.get("cal")) or []) if x and x != main]
                hidden = [x for x in to if x != main and x not in cc]
                subject, text = (clinic_message if wf else full_message)(note, name_of(cid))
                ok = bool(mail([main], cc, hidden, subject, text))
                total += 1 if ok else 0
                to = []
            if to:
                subject, text = message(note, name_of(cid))
                for addr in to:
                    if send(addr, subject, text):
                        total += 1
                    else:
                        ok = False
                        break
            old = now - os.path.getmtime(path) > KEEP_HOURS * 3600 if os.path.exists(path) else True
            if ok or old:
                try:
                    os.remove(path)
                except OSError:
                    pass
    return total
