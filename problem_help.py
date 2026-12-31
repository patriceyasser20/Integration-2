"""What a problem means and what to do about it, in plain words, from its real reason (Dec 23).

    explain(entry, pms="Open Dental", now="2026-12-23 10:50", computer={...}) ->
        {"title"  a few words for the coloured label,
         "what"   what happened: which change, for which appointment,
         "why"    the reason, from what the other side answered,
         "todo"   what to do about it,
         "who"    "clinic" (the front desk), "profound", or "itself" (nothing to do),
         "tech"   one more line for Profound's own people (may be "")}

entry is one problem of problems.json. Its "about" (kept by the sync, see webhook_server.gave_up) says which change it was:
job, new (a new online booking), when, contact, said (GHL's / Open Dental's own words), etype. Entries from before Dec 23
only have a text: what can be read from it is used.

Used by the dashboard's Problems page, the alert emails (server_alerts.py) and the log. Never raises. Rules for the texts:
short, no technical words (a clinic's front desk reads them), never a patient's name (names are shown apart, only to those
who may see them), and only advice that is true: a new online booking is tried again every 15 minutes until 12 hours after
its time (calendar_sync.catch_up_ghl); other changes are only sent again when they change again.
"""
import re
from datetime import datetime, timedelta

WHO = {"clinic": "Front desk", "profound": "Profound", "itself": "Nobody: it fixes itself"}
RETRY_HOURS = 12        # calendar_sync.catch_up_ghl looks at bookings from 12 hours ago on

# ── which change it was: (label, what happened, how to do it by hand) ──
# {at} is " for Wed Dec 23, 3:30 PM", {of} " (Wed Dec 23, 3:30 PM)" (or nothing), {pms} the practice system
NEW_BOOKING = ("Booking not in {pms}", "The online booking{at} is in GHL but not in {pms}.",
               "Add the appointment to {pms} by hand, at the same time and chair as in GHL.")
JOBS = {
    "ghl_appt": ("Change not in {pms}", "An appointment was moved, cancelled or confirmed in GHL{of}, and {pms} doesn't have "
                                        "that change.", "Make the same change in {pms} by hand."),
    "ghl_block": ("Move not in {pms}", "The gray time of an appointment was moved in GHL, and {pms} didn't take the move. The gray "
                                       "time is back where the appointment is{of}.", "Move the appointment in {pms} by hand."),
    "gray_many": ("Gray times out of place", "Many gray times are somewhere else in GHL than their appointments in {pms}. To be "
                                             "safe, no appointment was moved.",
                  "Compare the gray times in GHL with {pms}, and put the wrong ones back in GHL."),
    "ghl_opp": ("Change not in {pms}", "A patient's card was changed in GHL, and {pms} doesn't have that change{of}.",
                "Make the same change in {pms} by hand."),
    "ghl_details": ("Details not in {pms}", "A phone number, email or birth date was added in GHL, and {pms} doesn't have it.",
                    "Add it to the patient in {pms} by hand."),
    "ghl_contact": ("Contact not checked", "A new or changed contact in GHL couldn't be compared with the patients in {pms}.",
                    "Change anything on the contact in GHL (a tag, for example): it's then checked again."),
    "ghl_card": ("Card missing in GHL", "The card of an online booking{at} couldn't be made in GHL. The booking itself is fine.",
                 "Add the card in GHL by hand."),
    "od_apt": ("Change not in GHL", "An appointment was added or changed in {pms}{of}, and GHL doesn't show it.",
               "Check the patient's appointment and card in GHL and correct them by hand. The next change to the appointment in "
               "{pms} sends everything again."),
    "od_missed": ("Status not in GHL", "An appointment was broken in {pms} as missed or cancelled{of}, and GHL doesn't show it.",
                  "Set the appointment to No Show or Cancelled in GHL by hand."),
    "od_deleted": ("Still in GHL", "An appointment was deleted in {pms}{of}, and it's still in GHL.",
                   "Cancel it in GHL by hand."),
    "catchup": ("Check not finished", "The check for changes made while the sync was off didn't finish.",
                "Nothing by hand: new changes are still copied, and bookings from GHL are checked again every 15 minutes."),
    "payments": ("Check not finished", "The regular 15-minute check didn't finish.",
                 "Nothing by hand: it runs again in 15 minutes."),
}
OTHER = ("Change not copied", "A change couldn't be copied between {pms} and GHL{of}.",
         "Compare the patient's appointment in {pms} and in GHL, and correct the wrong one by hand.")

UNKNOWN = "It didn't go through, also not after trying again. The reason isn't one we know yet."
REFUSED = "{pms} can't do this as asked."
STOPPED = "{pms} showed something the program didn't expect, so it stopped before changing anything."
SETTING = "A setting in this Open Dental keeps the program from doing this safely: "
VIEWS = "In Open Dental, open Setup › Appointments › Appointment Views and add that chair to a view."
DONE = "Look at it in {pms}. If it's right there, press Mark resolved."
AT_CLINIC = "Nothing to do at the clinic: Profound fixes this. "
PROFOUND_FIXES = "Profound fixes this. Until then: {hand}"
SEND = "Send the details below to whoever maintains the connector."

# ── why: (what the raw reason looks like, the reason in plain words, what to do, who, for Profound, still worth waiting?) ──
# "what to do": {hand} is the by-hand way of that kind of change. wait: once fixed, a new booking goes in by itself.
REASONS = [
    # Oryx, through the clinic's computer (pms/oryx/window.py: REFUSALS; pms/oryx/bookings.py)
    (r"patient is already there, or the visit is over, in Oryx", "The patient is already at the clinic, or the visit is over, so Oryx keeps it as it is.",
     DONE, "clinic", "", False),
    (r"more than one patient in Oryx has this name", "More than one patient in Oryx has this name and phone or email, so the right one isn't clear.",
     "{hand} If it's one person twice, deactivate one of the two in Oryx.", "clinic", "", True),
    (r"patient is deactivated in Oryx", "The patient is deactivated in Oryx.", "Activate the patient in Oryx again.", "clinic", "", True),
    (r"Oryx didn't accept it", "Oryx didn't accept it.", "{hand}", "clinic", SEND, True),
    (r"no provider is known for that chair in Oryx", "It isn't known which provider works in that chair in Oryx.", PROFOUND_FIXES, "profound",
     "Give the calendar's chair its provider (\"prov\", the provider's number in Oryx) on the clinic's Setup page.", True),
    (r"isn't linked to one chair in Oryx", "The booking's calendar in GHL isn't linked to one chair in Oryx.", PROFOUND_FIXES, "profound",
     "Link that GHL calendar to a chair on the clinic's Setup page.", False),
    (r"only the test patients' bookings go into Oryx", "Bookings don't go into Oryx by themselves yet.", "{hand}", "clinic", "", False),
    # the program on the clinic's computer, about the request itself
    (r"the time is in the past or more than", "The Profound program on the clinic's computer is an older version. It went by that "
     "computer's clock and thought the time was over.", AT_CLINIC + "The booking is then added by itself.", "profound",
     "Admin › Clinic program: give this clinic version 0.6.6 or newer.", False),
    (r"day must be from|both days must be|days in the past", "The day is more than 60 days ago or more than 300 days ahead: further than "
     "the program goes.", "{hand}", "clinic", "", False),
    (r"isn't free for|time is taken|already occupied|isn't free\b.*minutes", "That time isn't free in {pms} for the whole appointment.",
     "Look at that time in {pms}. If this patient is already there, press Mark resolved. If someone else is, call the patient to "
     "agree on another time.", "clinic", "", False),
    (r"can't be told apart", "The patient is in {pms} twice at that time, in the same chair, so the program can't tell the two apart.",
     "Look at that time in {pms} and take one of the two off by hand. Keep the one with the right details.", "clinic", "", False),
    (r"on the Unscheduled List: say", "The appointment is on Open Dental's Unscheduled List, without a chair.",
     "Put it back on the schedule in Open Dental by hand.", "clinic", "", False),
    (r"no chair|no such chair|chair called|chair isn't shown|isn't in the view shown|line up with the picture|show different chairs|which chair",
     "Open Dental doesn't show the chair of this appointment on its schedule.", VIEWS, "clinic",
     "Check too that the calendar's chair on the clinic's Setup page exists in Open Dental.", True),
    (r"is archived", "The patient's record is archived in Open Dental, so it can't get appointments.",
     "In Open Dental, open the patient's information and set the status back to Patient.", "clinic", "", True),
    (r"is deleted", "The patient's record was deleted in Open Dental (or merged into another one).",
     "Find the patient's right record in Open Dental, then: {hand}", "clinic", "", False),
    (r"is deceased", "The patient is marked as deceased in Open Dental.",
     "Check the patient in Open Dental. If that's a mistake, set the status back to Patient; if not, cancel the appointment in GHL.",
     "clinic", "", True),
    (r"there's no patient|no patient$", "The patient isn't in Open Dental any more.",
     "Find the patient's right record in Open Dental, then: {hand}", "clinic", "", False),
    (r"requires more patient details", "This Open Dental asks for more details about a new patient than the booking form has.",
     "Add the patient and the appointment in Open Dental by hand. To avoid it next time, look at Setup › Required Fields there.",
     "clinic", "", False),
    (r"no Add Pt button", "Open Dental doesn't offer its Add Patient button to the user the program signs in with.",
     "In Open Dental, check the security settings of the user given to the Profound program: it must be allowed to add patients.",
     "clinic", "", True),
    (r"no confirmation status|no status", "Open Dental has no confirmation status with that name.",
     "Set the status in Open Dental by hand. The names are under Setup › Definitions › Appt Confirmed.", "clinic",
     "The status names of this clinic's settings must be the ones in its Open Dental.", False),
    (r"already \"|is already ", "It already has that status in Open Dental.", DONE, "clinic", "", False),
    (r"BrokenApptRequiredOnMove|charge a broken appointment on every move", SETTING + "it counts every move as a broken appointment.",
     "{hand}", "clinic", "", False),
    (r"BrokenApptProcedure is None|only asks \"?Break appointment", SETTING + "it doesn't note whether an appointment was missed or "
     "cancelled.", "{hand}", "clinic", "", False),
    (r"set to allow only", SETTING + "it only allows one kind of broken appointment (missed or cancelled).", "{hand}", "clinic", "", False),
    (r"broken-appointment adjustment", SETTING + "it adds a charge to every broken appointment.", "{hand}", "clinic", "", False),
    (r"broken-appointment commlog", SETTING + "it asks for a note with every broken appointment.", "{hand}", "clinic", "", False),
    (r"recall appointment", "It's a recall appointment, and this Open Dental keeps those off the Unscheduled List.", "{hand}", "clinic",
     "", False),
    (r"already has .* on the Unscheduled List", "The patient already has another appointment on Open Dental's Unscheduled List, so the program can't tell "
     "them apart.", "{hand} Then clear the old one from the Unscheduled List.", "clinic", "", False),
    (r"isn't scheduled", "The appointment isn't on Open Dental's schedule any more (completed, broken, or on the Unscheduled List).",
     DONE, "clinic", "", False),
    (r"there's no appointment|no appointment$|isn't in Open Dental|appointment not found", "The appointment isn't in {pms} any more "
     "(deleted there).", "If it was deleted on purpose, press Mark resolved. If not, add it again in {pms}.", "clinic", "", False),
    (r"minute steps", "The time doesn't fit the steps of Open Dental's schedule (every 10 minutes, for example).", "{hand}", "clinic",
     "Give the booking form start times that fit this Open Dental's steps.", False),
    (r"without a procedure|no codes", "It would leave the appointment without any procedure, which Open Dental doesn't allow.",
     "Set the right procedures on the appointment in Open Dental by hand.", "clinic", "", False),
    (r"codes aren't right|couldn't add|no procedure code|isn't a procedure|code .* isn't in", "One of the procedure codes isn't in this Open Dental, or it can't be "
     "added there.", "{hand}", "clinic", "Compare the clinic's codes in its settings with its Open Dental.", False),
    (r"first and a last name", "The booking has no full name: a new patient needs a first and a last name.",
     "Complete the name on the contact in GHL.", "clinic", "", True),
    (r"birthdate isn't right|not a date", "The birth date isn't a real date.", "Correct the birth date on the contact in GHL.", "clinic",
     "", True),
    (r"has clinics turned on", "This Open Dental holds several offices, which the program can't handle yet.",
     PROFOUND_FIXES, "profound", "Several offices in one Open Dental aren't built yet.", False),
    (r"unknown job|must be Missed or Cancelled|must be unscheduled or leave|pattern isn't right|must be Male or Female|no chair$|"
     r"date or time isn't right|whole jobs, not single|procedures change as a whole|together with an appointment|isn't test lewis",
     "The program on the clinic's computer didn't understand the request.", PROFOUND_FIXES, "profound",
     "Is this clinic's program the newest version (Admin › Clinic program)? " + SEND, False),
    (r"stopped halfway", "Open Dental stopped answering as expected halfway, so a part of it may already be done.",
     "Open the patient's appointments in Open Dental, check what's there and finish the rest by hand.", "clinic", SEND, False),
    # the connection's own services
    (r"rejected credentials|(401|403) .*opendental", "Open Dental refused the clinic's sign-in.",
     PROFOUND_FIXES, "profound", "The clinic's Open Dental key was refused: check it on the clinic's Setup page.", False),
    (r"rate-limited|429 .*opendental", "Open Dental was getting too many requests at that moment.", "{hand}", "clinic", "", True),
    (r"5\d\d .*opendental", "Open Dental had a problem on its side.", "{hand}", "clinic", "", True),
    (r"GHL app or the vault|invalid jwt|(401|403) .*(leadconnector|gohighlevel)|invalid_grant", "GHL refused our sign-in for this clinic.",
     PROFOUND_FIXES, "profound", "Open the clinic's Setup page and press Connect GHL again.", True),
    (r"404 .*(leadconnector|gohighlevel)", "It isn't in GHL any more (deleted there).",
     "If it was deleted on purpose, press Mark resolved. If not, add it again in GHL.", "clinic", "", False),
    (r"429 .*(leadconnector|gohighlevel)", "GHL was getting too many requests at that moment.", "{hand}", "clinic", "", True),
    (r"5\d\d .*(leadconnector|gohighlevel|GHL)", "GHL had a problem on its side at that moment.", "{hand}", "clinic", "", True),
    (r"(leadconnector|gohighlevel).*(timed out|timeout|max retries|connection|resolve)|"
     r"(timed out|timeout|connection aborted).*(leadconnector|gohighlevel)", "GHL didn't answer in time.", "{hand}", "clinic", "", True),
    (r"GHL didn't return", "GHL didn't confirm that it saved it.", "{hand}", "clinic", SEND, True),
    (r"Custom field .* not found", "A field on the card or the contact is missing in GHL.", PROFOUND_FIXES, "profound",
     "A custom field this clinic's settings name was deleted or renamed in its GHL.", False),
    (r"Oryx isn't set up|Oryx login|no session token|(401|403) .*oryx", "Oryx refused the clinic's sign-in.",
     AT_CLINIC + "If Oryx's password was changed, give Profound the new one.", "profound",
     "Check the clinic's Oryx user name and password (Practice login, or its Setup page).", False),
    (r"oryx.*(timed out|connection|isn't JSON)|5\d\d .*oryx|Oryx answered with something", "Oryx didn't answer as it should at that moment.",
     "{hand}", "clinic", "", True),
]
# GHL's own words when it refuses details (400 / 422)
SAID = [
    (r"email", "GHL didn't accept the email: it isn't a valid address.", "Correct the email in {pms} and in GHL."),
    (r"duplicat", "GHL didn't accept the phone or email: another contact already has it.",
     "Find the other contact in GHL. If it's the same person, merge the two; if not, give each their own phone or email."),
    (r"phone", "GHL didn't accept the phone number: it isn't a valid one.", "Correct the phone number in {pms} and in GHL."),
    (r"slot|no longer available|not available|overlap|conflict", "That time isn't free on GHL's calendar.",
     "Look at that time on the calendar in GHL, and make room or agree on another time."),
    (r"team ?member|assigned|user", "The calendar in GHL has nobody assigned to it for this appointment.",
     "In GHL, open the calendar's settings and check its team members."),
    (r"pipeline|stage", "The pipeline or one of its stages isn't in GHL any more.", "{hand}"),
]
OURS = {"KeyError", "TypeError", "AttributeError", "ValueError", "IndexError", "NameError", "UnboundLocalError", "JSONDecodeError",
        "ZeroDivisionError", "AssertionError", "FileNotFoundError", "OSError", "PermissionError"}

# ── problems that aren't a failed change ──
COMPUTER = {   # the clinic's computer is on, but Open Dental can't be written there: (why, what to do, who)
    "signin": ("Open Dental's user name or password, as given to the Profound program, doesn't work any more (was it changed?).",
               "On the clinic's computer, open the Profound program and enter Open Dental's user name and password again.", "clinic"),
    "start": ("Open Dental doesn't open on the clinic's computer.",
              "Restart that computer. If it still doesn't work after 10 minutes, tell Profound.", "clinic"),
    "database": ("Open Dental's data doesn't answer on the clinic's computer.",
                 "Check that Open Dental opens there. If not, restart the computer (and the server, if there is one).", "clinic"),
    "update": ("Open Dental is being updated on the clinic's computer.", "Let the update finish.", "itself"),
    "starting": ("Open Dental is still getting ready on the clinic's computer.", "This usually takes a few minutes.", "itself"),
}


# the computer is on and reports nothing wrong, but the last try said why it had to wait (about["reason"]):
# (what the reason looks like, the reason in plain words, what to do now)
WAITS = [
    (r"no Open Dental sign-in", COMPUTER["signin"][0], COMPUTER["signin"][1], "clinic"),
    (r"kept runni|hidden desktop|isn't idle|isn't answering; serve|Appointments module|main window",
     "The program's own Open Dental on the clinic's computer wasn't running at the last try.",
     "Nothing yet: the program starts it again by itself, usually within a few minutes.", "itself"),
    (r"another job has been running|waited too long", "The program on the clinic's computer was busy with other changes.",
     "Nothing yet: it's tried again by itself.", "itself"),
    (r"didn't pick up|no answer within|is restarting|is stopping|restarted meanwhile|couldn't be reached",
     "The program on the clinic's computer didn't answer at the last try.", "Nothing yet: it's tried again by itself.", "itself"),
    (r"data can't be read|data on the clinic's computer couldn't|database", COMPUTER["database"][0], COMPUTER["database"][1], "clinic"),
]
TOO_LONG = 30           # minutes after which "it fixes itself" isn't an answer any more
RESTART = ("On the clinic's computer, as administrator: Restart-Service ProfoundAgent. Its logs are in "
           "C:\\ProgramData\\ProfoundAgent (agent.log, od\\odbridge_serve.log).")


def _minutes_waited(entry):
    try:
        a, b = (datetime.fromisoformat(str(entry.get(k))[:19]) for k in ("first", "last"))
        return (b - a).total_seconds() / 60
    except ValueError:
        return 0


def plain_time(text):
    """"Wed Dec 23, 3:30 PM" from "2026-12-23 15:30..." ("" when it isn't a time)."""
    try:
        t = datetime.fromisoformat(str(text or "")[:19].replace("T", " ").strip())
    except ValueError:
        return ""
    return f"{t:%a %b} {t.day}, {t.hour % 12 or 12}:{t:%M %p}"


def hide_names(text, name):
    """The raw details without the patient's name, for someone who may not see names. What a window showed (in quotes) can
    hold anybody's: left out too."""
    text = re.sub(r'"[^"]*"', '"…"', text)
    for word in sorted(re.findall(r"[^\s,]{2,}", str(name or "")), key=len, reverse=True):
        text = re.sub(re.escape(word), "…", text, flags=re.I)
    return text


def _still_tried(when, now):
    """A new online booking is tried again until 12 hours after its time."""
    try:
        return datetime.fromisoformat(str(when)[:16].replace("T", " ")) + timedelta(hours=RETRY_HOURS) > \
            datetime.fromisoformat(str(now)[:16].replace("T", " "))
    except ValueError:
        return False


def _reason(raw, about):
    """(why, what to do, who, for Profound, worth waiting) of a failed change."""
    if about.get("etype") in OURS:
        for pattern, why, todo, who, tech, wait in REASONS:      # (some of our own checks raise with a clear text)
            if re.search(pattern, raw, re.I):
                return why, todo, who, tech, wait
        return "Something went wrong in our own program.", PROFOUND_FIXES, "profound", SEND, False
    if "on the clinic's computer" in raw:
        raw = re.sub(r'"[^"]*"', '""', raw)     # what a window or a list showed (it can hold anything) never decides the reason
    heard = str(about.get("said") or "")
    if re.search(r"\b(400|409|422)\b", raw) and re.search(r"leadconnector|gohighlevel|GHL", raw, re.I):
        for pattern, why, todo in SAID:
            if re.search(pattern, heard, re.I):
                return why, todo, "clinic", "", True
        return "GHL didn't accept what was sent.", "{hand}", "clinic", SEND, True
    for pattern, why, todo, who, tech, wait in REASONS:
        if re.search(pattern, raw, re.I):
            return why, todo, who, tech, wait
    if "can't be done as asked" in raw:
        return REFUSED, "{hand}", "clinic", SEND, False
    if "it stopped, nothing was changed" in raw:
        return STOPPED, "{hand}", "clinic", SEND, True
    return UNKNOWN, "{hand}", "clinic", SEND, True


def _failed(raw, about, pms, now):
    job = str(about.get("job") or "") or (raw.split(" ", 1)[0] if raw.split(" ", 1)[0] in JOBS else "")
    new = bool(about.get("new")) or raw.startswith("The online booking for")
    when = plain_time(about.get("when"))
    title, what, hand = NEW_BOOKING if new else JOBS.get(job, OTHER)
    why, todo, who, tech, wait = _reason(raw, about)
    if job in ("catchup", "payments") and not new:
        todo = "{hand}" if who != "profound" else AT_CLINIC.strip()
        who = "itself" if who == "clinic" else who
    todo = re.sub(r"(: )\{hand\}", lambda m: m.group(1) + hand[0].lower() + hand[1:], todo).replace("{hand}", hand)
    if new and wait and who == "clinic":
        if _still_tried(about.get("when"), now):
            todo = ("" if todo == hand else todo + " ") + ("The sync tries again every 15 minutes, so the booking then goes in by "
                    "itself. If you add it by hand, use the same time and chair, so it isn't there twice.")
        elif hand not in todo:
            todo += " The booking isn't tried any more: " + hand[0].lower() + hand[1:]
    return title, what.replace("{at}", f" for {when}" if when else "").replace("{of}", f" ({when})" if when else ""), why, todo, who, tech


def _waiting(text, about, computer, waited=0):
    job, when = str(about.get("job") or "ghl_appt"), plain_time(about.get("when"))
    at = f" for {when}" if when else ""
    booking = bool(about.get("new")) or (job == "ghl_appt" and "nline booking" in text)
    if booking:
        what = f"The online booking{at} is safe in GHL, but it isn't in {{pms}} yet."
    else:
        what = {"ghl_opp": "A change to a patient's card in GHL isn't in {pms} yet.",
                "ghl_contact": "A change to a contact in GHL isn't in {pms} yet.",
                "ghl_block": "The gray time of an appointment was moved in GHL. The appointment isn't moved in {pms} yet.",
                "ghl_details": "A phone number, email or birth date added in GHL isn't in {pms} yet."}.get(
                    job, f"An appointment moved, cancelled or confirmed in GHL{at} isn't changed in {{pms}} yet.")
    then = (" The booking then goes in by itself. If you add it by hand, use the same time and chair, so it isn't there twice."
            if booking else " The change then goes in by itself.")
    computer = computer if isinstance(computer, dict) else {}
    if computer.get("off"):
        why, todo, who = ("The clinic's computer is off or has no internet. " + str(computer["off"]),
                          "Turn that computer on and check its internet." + then, "clinic")
    elif computer.get("opendental") in COMPUTER:
        why, todo, who = COMPUTER[computer["opendental"]]
        todo += then
    else:
        why, todo, who = "{pms} can't take new entries right now.", "Nothing yet: it's tried again every 15 minutes.", "itself"
        for pattern, w, t, p in WAITS:
            if re.search(pattern, str(about.get("reason") or ""), re.I):
                why, todo, who = w, t, p
                break
        todo += then
    if who == "itself" and waited >= TOO_LONG and computer.get("opendental") != "update":
        return (("Booking waiting" if booking else "Change waiting"), what, why,
                "It has waited for more than half an hour, so it needs a hand. Restart the clinic's computer. If it's still waiting "
                "15 minutes after that, tell Profound." + then, "clinic", RESTART)
    return ("Booking waiting" if booking else "Change waiting"), what, why, todo, who, RESTART if about.get("reason") else ""


def _other(kind, text, about, pms="Open Dental"):
    when = plain_time(about.get("when"))
    if kind == "no_details":
        return ("No phone or email", "A patient has no phone number and no email in {pms}, so GHL doesn't have them.",
                "GHL needs at least one of the two for a contact.",
                "Add a cell phone or an email to the patient in {pms}. They're added to GHL at the next change to their appointment.",
                "clinic", "")
    if kind == "refused_detail":
        got = about.get("details") if isinstance(about.get("details"), list) else [
            k for k in ("phone", "email") if re.search(rf"patient's [^:]*\b{k}|refused the {k}", text)]
        got = " and ".join("phone number" if k == "phone" else str(k) for k in got) or "phone number or email"
        return (f"GHL refused the {got.replace('phone number', 'phone')}", f"GHL didn't accept the patient's {got}. The contact was made without it.",
                "It has a typo, or another contact in GHL already has it.",
                f"Correct the {got} of the patient in {{pms}}. If it's right, look for another contact with it in GHL.", "clinic", "")
    if kind == "waited_taken" and about.get("how") == "same":
        return ("Booking cancelled", f"The online booking{f' for {when}' if when else ''} was cancelled.",
                "The patient already has an appointment at that time in {pms}, so it wasn't added a second time.",
                "If it's the same visit, there's nothing to do: click Mark resolved. If not, call the patient to agree on a time.", "clinic", "")
    if kind == "waited_taken":
        return ("Booking cancelled", f"The online booking{f' for {when}' if when else ''} was cancelled.",
                {"just": "That time was just taken in {pms}, while the booking was being added.",
                 "both": "That time was just taken in {pms}, by an appointment saved at the same moment. That one stays.",
                 "moved": "It was moved in GHL to a time that's already taken in {pms}."}.get(
                    str(about.get("how")), "It was waiting to go into {pms}, and meanwhile someone else got that time there."),
                "Please call the patient to book another time: they think they are booked."
                + ("" if about.get("how") not in ("both", "moved") else " Their appointment is on {pms}'s Unscheduled List." if pms != "Oryx"
                   else " Their appointment is cancelled in Oryx."), "clinic", "")
    if kind == "double_booked":
        return ("Two at one time", f"The online booking{f' for {when}' if when else ''} shares its time and chair with another appointment in {{pms}}.",
                "This chair is set to one appointment at a time. Both are still on the schedule: nothing was moved.",
                "If it's on purpose, there's nothing to do: click Mark resolved. If not, move one of the two in {pms}.", "clinic", "")
    if kind == "move_stuck":
        frm, to = str(about.get("frm") or ""), str(about.get("to") or "")
        span = f" from {frm} to {to}" if frm and to else ""
        if not span:
            m = re.search(r"from (.{6,40}?) to (.{6,40}?) stopped halfway", text)
            span = f" from {m.group(1)} to {m.group(2)}" if m else ""
        return ("Move not finished", f"An appointment was being moved{span}, and it stopped halfway.",
                "It's on Open Dental's Unscheduled List now, so it isn't on the schedule.",
                "In Open Dental, take it from the Unscheduled List and put it at the new time. If the patient isn't coming, delete it there.",
                "clinic", "")
    title, what, hand = OTHER
    return title, what.replace("{of}", ""), UNKNOWN, hand, "clinic", SEND


def explain(entry, pms="Open Dental", now=None, computer=None):
    """See the top of this file."""
    entry = entry if isinstance(entry, dict) else {}
    kind, text = str(entry.get("kind") or ""), str(entry.get("text") or "")
    about = dict(entry["about"]) if isinstance(entry.get("about"), dict) else {}
    if not about.get("when"):
        m = re.search(r"\b(20\d\d-\d\d-\d\d[ T]\d\d:\d\d)", text)
        about["when"] = m.group(1) if m else ""
    now = now or datetime.now().strftime("%Y-%m-%d %H:%M")      # (the callers give the clinic's own time)
    pms = str(pms or "the practice system")
    try:
        got = (_failed(text, about, pms, now) if kind == "failed" else _waiting(text, about, computer, _minutes_waited(entry)) if kind == "waiting"
               else _other(kind, text, about, pms))
    except Exception:
        got = (OTHER[0], OTHER[1].replace("{of}", ""), UNKNOWN, OTHER[2], "clinic", SEND)
    title, what, why, todo, who, tech = (str(x).replace("{pms}", pms) for x in got)
    return {"title": title, "what": what, "why": why, "todo": todo.strip(), "who": who, "tech": tech}


def said_by(e):
    """The other side's own words in an error (GHL's "message"), without the names it may add. "" when there are none."""
    import json
    try:
        body = json.loads(e.response.text)
    except Exception:
        return ""
    msg = body.get("message") if isinstance(body, dict) else body if isinstance(body, str) else ""
    if isinstance(msg, list):
        msg = "; ".join(str(x) for x in msg)
    return str(msg or "")[:200]
