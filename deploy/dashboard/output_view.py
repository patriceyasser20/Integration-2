"""The Setup page's output (the first-start preview, an import), shown as a summary instead of a console (Dec 17,
Patrice: "make the output preview more UX view, don't display as CMD view").

The programs print lines like:
    [2026-12-14 14:53:02] GHL sign-in: using the Connect GHL token (renewed by itself).
    First-run preview for "od230196"   GHL location Hb...   timezone America/Toronto
    A. What the first start reads
    --------------------------------
           1  appointments the startup reads (2026-12-13 to 2027-02-12, one page)
           0    ... of which the GHL phone would be REPLACED by Open Dental's
      !! PREVENT_DOUBLE_BOOKING is ON: overlapping appointments WOULD be moved to the Unscheduled List
summarize() turns them into {"intro": [lines], "sections": [{"title", "rows": [...]}]}; a row is
{"n": "1", "label": "...", "sub": bool, "zero": bool, "warn": bool} or {"text": "...", "warn": bool}. The whole text
stays available under "Show the full log".
"""
import re

_STAMP = re.compile(r"^\[\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2})?\]\s*")
_SECTION = re.compile(r"^\s*([A-Z])\.\s+(\S.*)$")
_COUNT = re.compile(r"^(\s*)(-?\d[\d,]*(?:\.\d+)?)\s{2,}(\S.*)$")
_RULE = re.compile(r"^\s*[-=_]{6,}\s*$")
_SETTING = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")   # PREVENT_DOUBLE_BOOKING and the like
NAMES = {"PREVENT_DOUBLE_BOOKING": "the double-booking clean-up", "CARDS_FOR_EXISTING_PATIENTS": "cards for existing patients"}


def _plain(text):
    """(Dec 17, Patrice: "hide codes") A program's setting names in words; ids and quoted clinic ids left out."""
    text = _SETTING.sub(lambda m: NAMES.get(m.group(0), m.group(0).replace("_", " ").lower()), text)
    text = text.replace("->", "→")
    return re.sub(r"\s{2,}", " ", text).strip()


def _intro(line):
    """An intro line for people, or None to leave it out (settings dumps, ids)."""
    if re.search(r"\b[A-Z][A-Z0-9_]{3,}\s*=", line):
        return None
    if line.startswith("GHL sign-in"):
        return "Signed in to GHL"
    m = re.search(r"timezone\s+(\S+)", line)
    if line.lower().startswith(("first-run preview", "import")) and m:
        return f"Time zone: {m.group(1)}"
    if re.search(r"GHL location \S+|\"[a-z]{2}\d{6}\"", line):
        return None
    return _plain(line)


def summarize(text):
    intro, sections = [], []
    cur = None
    for raw in str(text or "").splitlines():
        line = raw.rstrip()
        if not line.strip() or _RULE.match(line):
            continue
        sec = _SECTION.match(line)
        if sec and not _COUNT.match(line):
            cur = {"title": _plain(sec.group(2)), "rows": []}
            sections.append(cur)
            continue
        warn = "!!" in line or "ERROR" in line or "Traceback" in line
        clean = _STAMP.sub("", line).replace("!!", "").strip()
        m = _COUNT.match(line)
        if m and cur is not None:
            label = m.group(3).strip()
            sub = label.startswith("...") or len(m.group(1)) > 9
            label = label.lstrip(". ").strip()
            n = m.group(2)
            cur["rows"].append({"n": n, "label": _plain(label), "sub": sub, "warn": warn,
                                "zero": n.replace(",", "") in ("0", "0.0")})
        elif cur is None:
            t = _intro(clean)
            if t:
                intro.append({"text": t, "warn": warn})
        else:
            cur["rows"].append({"text": _plain(clean), "warn": warn})
    return {"intro": intro, "sections": sections}


# ── (Dec 17, Patrice) The import's output: what happens to the patients, in words ───────────────────────────────
_GHL_CONTACT = "https://app.gohighlevel.com/v2/location/{loc}/contacts/detail/{cid}"
_IMPORT_COUNT = re.compile(r"^\s+(\d+)\s{2}(\S.*)$")
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def _day(s):
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})$", str(s or ""))
    return f"{_MONTHS[int(m.group(2)) - 1]} {int(m.group(3))}, {m.group(1)}" if m else str(s or "")


def _arg(args, name):
    args = list(args or [])
    return args[args.index(name) + 1] if name in args and args.index(name) + 1 < len(args) else ""


def _pl(n, one, many):
    return one if n == 1 else many


# label printed by import_appointments.py -> (group, words). Groups: change, left, you, skip.
_PLAN = {
    "card already in GHL: left exactly as it is": ("left", "already have a card in GHL. Their card is left exactly as it is."),
    "card only in another pipeline: left": ("left", "have a card in another pipeline. It's left as it is."),
    "lead card from a batch day, maybe a lead first: left as it is":
        ("left", "have a lead card made on a day many cards were made at once (not known if they were a lead first). "
                 "Left as it is."),
    "new contact + card": ("change", "aren't in GHL yet: a contact and a card in Existing Patient are made for each."),
    "came through us: new card in Treatment Started":
        ("change", "came through your marketing and had a visit: they get a card in Treatment Started with what they spent."),
    "came through us: new card in Appointment Booked":
        ("change", "came through your marketing and have an appointment coming: they get a card in Appointment Booked."),
    "came to the clinic directly: new card in Existing Patient":
        ("change", "came to the clinic directly: they get a card in Existing Patient."),
    "patient has no phone and no email: not imported":
        ("you", "have no phone and no email in Open Dental, so they can't be added to GHL. Add a phone or email in "
                "Open Dental, then run it again."),
    "contact is another patient's (a family sharing one contact): skipped, check by hand":
        ("you", "share one GHL contact with another patient (a family). Skipped: check them by hand."),
    "couldn't read the contact's cards: skipped (run again later)":
        ("you", "couldn't be checked because GHL didn't answer. Run it again later."),
    'record marked as a duplicate in the practice system ("_dup"): skipped':
        ("skip", "are marked as duplicates in Open Dental (_dup). Skipped."),
    "patient has no first/last name: skipped": ("skip", "have no first or last name in Open Dental. Skipped."),
}
_TWIN = "another contact with the same name already has a card: no card made, check by hand"
_GROUPS = (("change", "Will change in GHL"), ("you", "Needs you"), ("left", "Left as they are"), ("skip", "Skipped"),
           ("other", "Other"))
_DONE = {"failed": "couldn't be done", "contacts created": "contacts created",
         "skipped: has a card now": "skipped: they have a card now",
         "contact Source set to the patient source": "contacts got the patient's source",
         "contact Source not set (error)": "contacts whose source couldn't be set",
         "abandoned / lost cards opened again (the patient has 2026 visits)": "lost / abandoned cards opened again"}


def _one(text):
    """The words for a single patient: "have" -> "has", "are" -> "is", ... (Dec 17: "1 patient are marked")."""
    for many, one in (("already have ", "already has "), ("have ", "has "), ("aren't ", "isn't "), ("are ", "is "),
                      ("share ", "shares "), ("were ", "was ")):
        if text.startswith(many):
            text = one + text[len(many):]
            break
    return text.replace("as duplicates in", "as a duplicate in").replace("a contact and a card in Existing Patient are "
                                                                          "made for each", "a contact and a card in "
                                                                          "Existing Patient are made")


def _plan_words(label):
    """Words for a label of the (older) mode that also moves existing cards; None when unknown."""
    who = "came through your marketing" if label.startswith("came through us") else \
        "were a lead, then came to the clinic directly" if label.startswith("lead, then") else \
        "came to the clinic directly" if label.startswith("direct patient") else None
    if not who:
        return None
    if "-> Treatment Started" in label:
        return "change", f"{who} and had a visit: their card moves to Treatment Started with what they spent."
    if "-> Appointment Booked" in label:
        return "change", f"{who} and have an appointment coming: their card moves to Appointment Booked."
    if "-> Existing Patient" in label:
        return "change", f"{who}: their card moves to Existing Patient."
    if "value written" in label:
        return "change", f"{who}: their card in Treatment Started gets what they spent."
    stays = re.search(r"card left in (Treatment Started|Existing Patient)", label)
    return "left", f"{who}: their card stays " + (f"in {stays.group(1)}." if stays else "as it is.")


def _tested(do, desc, loc, cid):
    m = re.search(r"NEW card in ([A-Za-z ]+?), value ([\d,]+\.\d\d)", desc or "")
    stage, value = (m.group(1), m.group(2)) if m else ("", "0.00")
    money = f", ${value}" if value.replace(",", "") not in ("0.00", "0") else ""
    if do == "new contact + card":
        text = f"New contact and a card in {stage or 'Existing Patient'}"
    elif do.startswith("came through us: new card in"):
        text = f"Came through your marketing: a card in {stage}{money}"
    elif do.startswith("came to the clinic directly: new card in"):
        text = f"Came to the clinic directly: a card in {stage}{money}"
    else:
        text = (_plan_words(do) or ("", do))[1].rstrip(".")
        text = text[:1].upper() + text[1:]
    return {"text": text, "link": _GHL_CONTACT.format(loc=loc, cid=cid) if loc and cid and cid != "(new)" else None}


def _ghl_reason(msg):
    low = msg.lower()
    for what in ("phone", "email"):
        if what in low and "invalid" in low:
            return f"GHL said the {'phone number' if what == 'phone' else 'email'} isn't valid."
    m = re.search(r'"message"\s*:\s*"([^"]+)"', msg)
    return f"GHL said: {(m.group(1) if m else msg)[:140]}"


def import_summary(job, text):
    """{title, mode, headline, step, looked, groups: [{key, title, items: [{n, text, links}]}], notes, tested, done,
    problems, acts} for an import job's output (import_appointments.py), in plain words."""
    job = job or {}
    args = job.get("args") or []
    frm, to = _day(_arg(args, "--from")), _day(_arg(args, "--to"))
    limit = _arg(args, "--limit")
    applying = "--apply" in args
    mode = (f"Test on {limit} patients" if limit else "Applied to everyone") if applying else "Dry run"
    lines = str(text or "").splitlines()
    loc = next((m.group(1) for m in (re.search(r"GHL location (\S+)", x) for x in lines) if m), "")
    looked, notes, problems, tested, twins = [], [], [], [], []
    blocks, cur, acts, step = [], None, None, "Reading the appointments…"
    for raw in lines:
        line = _STAMP.sub("", raw).rstrip()
        m = _IMPORT_COUNT.match(line)
        if m:
            if cur is None:
                cur = []
                blocks.append(cur)
            cur.append((int(m.group(1)), m.group(2).strip()))
            continue
        cur = None
        s = line.strip()
        if not s:
            continue
        if (m := re.match(r"(\d+) real appointment\(s\) for (\d+) patient", s)):
            looked.append(f"{m.group(1)} {_pl(int(m.group(1)), 'appointment', 'appointments')} of {m.group(2)} "
                          f"{_pl(int(m.group(2)), 'patient', 'patients')}" + (f", {frm} to {to}" if frm and to else ""))
        elif (m := re.match(r"(\d+) patient\(s\) linked by the sync", s)):
            if int(m.group(1)):
                looked.append(f"{m.group(1)} of them {_pl(int(m.group(1)), 'was', 'were')} already linked to GHL by the sync")
        elif (m := re.match(r"(\d+) of these patients have an UPCOMING", s)):
            n = int(m.group(1))
            if n:
                looked.append(f"{n} {_pl(n, 'has an upcoming appointment', 'have upcoming appointments')}")
        elif (m := re.match(r"(\d+) lead card\(s\) came AFTER", s)):
            n = int(m.group(1))
            if n:
                notes.append(f"{n} {_pl(n, 'patient got a lead card after they were', 'patients got lead cards after they were')} "
                             f"already a patient: counted as the clinic's own {_pl(n, 'patient', 'patients')}, "
                             f"not a marketing win.")
        elif (m := re.match(r"(\d+) phone\(s\)/email\(s\) shared by 10\+ patients", s)):
            notes.append(f"{m.group(1)} phone numbers / emails are shared by 10 or more patients (the clinic's own): "
                         f"not used to find contacts.")
        elif (m := re.match(r"'Existing Patient' box: ticked on (\d+) .*cleared on (\d+)", s)):
            if int(m.group(1)):
                notes.append(f"The 'Existing Patient' box is ticked on {m.group(1)} {_pl(int(m.group(1)), 'card', 'cards')}.")
            if int(m.group(2)):
                notes.append(f"The 'Existing Patient' box is cleared on {m.group(2)} lead "
                             f"{_pl(int(m.group(2)), 'card', 'cards')}.")
        elif (m := re.match(r"(\S+)\s+->\s+(\S+)$", s)) and not s.startswith("--"):
            twins.append((m.group(1), m.group(2)))
        elif (m := re.match(r"Would act on (\d+) patient", s)):
            acts = int(m.group(1))
        elif (m := re.match(r"--limit: contact (\S+): \[[^\]]*\] (.*?) \| (.*)$", s)):
            tested.append(_tested(m.group(2), m.group(3), loc, m.group(1)))
        elif (m := re.match(r"FAILED patient #\d+ \(([^)]*)\): (.*)$", s)):
            problems.append(("One patient couldn't be added: " if m.group(1) == "new contact + card" else
                             "One patient's card couldn't be updated: ") + _ghl_reason(m.group(2)))
        elif s.startswith("Finding the first appointment"):
            step = "Finding each patient's first appointment…"
        elif s.startswith("Reading their visits"):
            step = "Working out what each patient needs…"
        elif s.startswith("Checking for a card on ANOTHER"):
            step = "Checking GHL for other contacts with the same name…"
        elif (m := re.match(r"\.\.\. (\d+)/(\d+)$", s)):
            step = f"Applying: {m.group(1)} of {m.group(2)} patients…"
    done_block = blocks[-1] if applying and len(blocks) > 1 else []
    plan = [x for b in (blocks[:-1] if done_block else blocks) for x in b]
    items = {}
    for n, label in plan:
        if label == _TWIN:
            new_only = twins and all(a == "(new)" for a, _b in twins)
            words = ("have no contact yet, but another GHL contact with the same name already has a card. No card is "
                     "made: check if it's the same person.") if new_only else \
                ("have another GHL contact with the same name that already has a card. No card is made: check if "
                 "it's the same person.")
            links = [(f"Contact {i}", _GHL_CONTACT.format(loc=loc, cid=b)) for i, (_a, b) in enumerate(twins, 1)] if loc else []
            items.setdefault("you", []).append({"n": n, "text": words, "links": links})
            continue
        group, words = _PLAN.get(label) or _plan_words(label) or ("other", label)
        items.setdefault(group, []).append({"n": n, "text": words, "links": []})
    for its in items.values():
        for i in its:
            if i["n"] == 1:
                i["text"] = _one(i["text"])
    groups = [{"key": k, "title": t, "items": sorted(items[k], key=lambda i: -i["n"])} for k, t in _GROUPS if items.get(k)]
    done = []
    for n, label in done_block:
        m = re.match(r"cards created \((.+)\)$", label)
        done.append((n, f"cards created in {m.group(1)}" if m else _DONE.get(label) or
                     ("cards updated where they are" if label.startswith("cards left in their column") else label)))
    failed = sum(n for n, label in done_block if label == "failed")
    if job.get("state") == "running":
        headline = ""
    elif applying and limit:
        k = len(tested) or int(limit)
        headline = (f"Done for {k} {_pl(k, 'patient', 'patients')}. Check them in GHL; if they look right, apply it to "
                    f"everyone (nothing done is done twice).")
    elif applying:
        headline = (f"Done, with {failed} {_pl(failed, 'patient', 'patients')} that couldn't be done (below). Running it "
                    f"again only does what's missing.") if failed else "Done. Running it again only does what's missing."
    elif acts is not None:
        headline = "Nothing was changed. " + ("Applying it now would change nothing in GHL." if acts == 0 else
                                              f"Applying it would change {acts} {_pl(acts, 'patient', 'patients')} in GHL (below).")
    else:
        headline = ""
    if job.get("state") == "done" and job.get("code") not in (0, None) and not done_block and not problems:
        last = next((x.strip() for x in reversed(lines) if x.strip()), "")
        if last:
            problems.append(_STAMP.sub("", last))
    return {"kind": "import", "title": "Import past appointments" + (f": {frm} to {to}" if frm and to else ""),
            "mode": mode, "headline": headline, "step": step if job.get("state") == "running" else "",
            "looked": [{"text": x} for x in looked], "groups": groups, "notes": [{"text": x} for x in notes],
            "tested": tested, "done": done, "problems": problems, "acts": acts}


def view(job, text):
    """What the output card shows for the clinic's last job: the import's own summary, or the preview's sections."""
    if (job or {}).get("kind") == "import":
        return import_summary(job, text)
    out = summarize(text)
    out["kind"] = "preview"
    return out
