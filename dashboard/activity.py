"""The Activity log: what each clinic's sync did and when (proposal: "without patient details by default").

Every line a clinic's program prints (the same lines Render's log shows) is also kept here, per clinic, in
DATA_ROOT/dashboard/activity/<clinic>.log (the newest ~2 MB, the older half dropped when it grows past that).

Shown REDACTED by default: emails and phone numbers are replaced, and every word that isn't one of the program's
OWN words (taken from the text in the program's source files) becomes "…". The program's messages ("Appointment
40497: status Scheduled -> already linked", "Updated opportunity ... for appointment ...") stay readable; a patient's
name, a procedure description or anything else that came from a clinic's data doesn't. A Profound admin can show the
full lines (recorded in the audit log).
"""
import io
import os
import re
from datetime import datetime
import threading
import tokenize

MAX_BYTES = 2_000_000
_LOCK = threading.Lock()
_VOCAB = None
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE = re.compile(r"(?<![\w-])\+?1?[\s.(-]*\d{3}[\s.)-]*\d{3}[\s.-]*\d{4}(?![\w-])")
WORD = re.compile(r"[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'’]*")
ID_LIKE = re.compile(r"^(?=.*\d)[A-Za-z0-9]{8,}$")          # GHL ids (letters and digits) stay


def _dir():
    root = os.environ.get("DATA_ROOT") or os.environ.get("DATA_DIR") or "."
    d = os.path.join(os.environ.get("DASHBOARD_DIR") or os.path.join(root, "dashboard"), "activity")
    os.makedirs(d, exist_ok=True)
    return d


def record(cid, line):
    """Called by the launcher for every line a clinic prints. Never raises."""
    try:
        path = os.path.join(_dir(), f"{cid}.log")
        with _LOCK:
            with open(path, "a", encoding="utf-8", errors="replace") as f:
                f.write(line.rstrip("\n") + "\n")
            if os.path.getsize(path) > MAX_BYTES:
                with open(path, encoding="utf-8", errors="replace") as f:
                    keep = f.read()[-MAX_BYTES // 2:]
                with open(path + ".tmp", "w", encoding="utf-8") as f:
                    f.write(keep[keep.find("\n") + 1:])
                os.replace(path + ".tmp", path)
    except Exception:
        pass


def lines(cid, last=400, search=""):
    """The newest lines first (raw)."""
    try:
        with open(os.path.join(_dir(), f"{cid}.log"), encoding="utf-8", errors="replace") as f:
            rows = f.read().splitlines()
    except OSError:
        return []
    if search:
        s = search.lower()
        rows = [r for r in rows if s in r.lower()]
    return rows[-last:][::-1]


def since(cid, offset):
    """Lines added after byte position `offset` (oldest first) and the new position. reset=True when the file was
    trimmed or replaced since (the page then gets the newest lines again)."""
    path = os.path.join(_dir(), f"{cid}.log")
    try:
        size = os.path.getsize(path)
    except OSError:
        return [], 0, offset > 0
    if offset > size or offset < 0:
        return [], size, True
    with open(path, "rb") as f:
        f.seek(offset)
        data = f.read(min(size - offset, 512_000))
    end = data.rfind(b"\n") + 1                       # only whole lines; a half-written one waits for the next call
    rows = data[:end].decode("utf-8", errors="replace").splitlines()
    return rows, offset + end, False


def size(cid):
    try:
        return os.path.getsize(os.path.join(_dir(), f"{cid}.log"))
    except OSError:
        return 0


STAMP = re.compile(r"^\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]")


def local(line, tz=None):
    """The line's [time] in the clinics' time zone. The program prints the server's clock (UTC on Render, the PC's
    own zone when run locally), so the time is read as the server's local time and converted."""
    m = STAMP.match(line)
    if not m:
        return line
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        tz = tz or ZoneInfo(os.environ.get("DASHBOARD_TIMEZONE") or os.environ.get("GHL_TIMEZONE") or "America/Toronto")
        t = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").astimezone().astimezone(tz)
        return f"[{t:%Y-%m-%d %H:%M:%S}]" + line[m.end():]
    except Exception:
        return line


def vocab(project=None):
    """Every word that appears in a text literal of the program's own source files (lower case)."""
    global _VOCAB
    if _VOCAB is not None and project is None:
        return _VOCAB
    if project is None:
        from .clinics import PROJECT
        project = PROJECT
    words = set()
    for root, dirs, files in os.walk(project):
        dirs[:] = [d for d in dirs if d not in ("deploy", "local_data", "__pycache__", ".git", "node_modules")]
        for name in files:
            if not name.endswith(".py") or name.startswith("test_"):
                continue
            try:
                src = open(os.path.join(root, name), encoding="utf-8", errors="replace").read()
                for tok in tokenize.generate_tokens(io.StringIO(src).readline):
                    if tok.type == tokenize.STRING or getattr(tokenize, "FSTRING_MIDDLE", -1) == tok.type:
                        words.update(w.lower() for w in WORD.findall(tok.string))
            except (tokenize.TokenError, SyntaxError, IndentationError, OSError, UnicodeDecodeError):
                continue
    _VOCAB = words
    return words


PERSONAL_KEYS = re.compile(r'(["\']?(?:\w*name|first\w*|last\w*|email\w*|phone\w*|dob|birth\w*|address\w*|'
                           r'city|postal\w*|zip|gender|notes?)["\']?\s*[:=]\s*)(["\'])[^"\']*\2', re.I)


def redact(line, words=None):
    words = vocab() if words is None else words
    if "response body:" in line:                          # a raw answer from GHL / the practice system
        line = line[:line.index("response body:") + len("response body:")] + " \x03"
    line = PERSONAL_KEYS.sub(lambda m: m.group(1) + m.group(2) + "…" + m.group(2), line)
    line = EMAIL.sub("\x01", line)                        # placeholders put back after the word check
    line = PHONE.sub("\x02", line)

    def one(m):
        w = m.group(0)
        core = w.strip("'’")
        if not core or core.isdigit() or core.lower() in words or ID_LIKE.match(core):
            return w
        return w[:len(w) - len(w.lstrip("'’"))] + "…" + w[len(w.rstrip("'’")):]
    out = re.sub(r"[A-Za-z0-9À-ÿ'’]+", one, line)
    out = re.sub(r"…(\s*…)+", "…", out)
    return out.replace("\x01", "[email]").replace("\x02", "[phone]").replace("\x03", "[hidden]")


# ── Friendly events for the Activity page ─────────────────────────────────────────────────────────────────────────
# (pattern, kind, title). The first match wins. kind: "error" (something went wrong), "synced" (a change made in GHL or
# the practice system) or "info" (the sync checking things: shown under All only).
EVENTS = [
    # First: GHL's raw answer, printed before the sync decides what to do with it. A "not found" there is often
    # expected (a card deleted in GHL; the sync moves on to the current one); a real failure gets its own ERROR line.
    (r"DEBUG", "info", "Technical detail"),
    # Nov 30 (Patrice): allowed situations, not errors -- two appointments sharing a time (clinics do that on purpose)
    # and a clinic without a Procedures / Existing Patient field in GHL. Old lines said WARNING; new ones say Note.
    (r"appointments \d+ and \d+ (overlap at|share the time)|no '(Procedures|Existing Patient)' (custom )?field",
     "info", "Note (nothing wrong)"),
    (r"Open Dental isn't answering", "error", "Open Dental not answering"),
    (r"Open Dental answers again", "synced", "Open Dental is back, catching up"),
    (r"Traceback|Exception|(?-i:Error:|ERROR|FAILED)|failed after|couldn't (update|create|add|move|book)", "error",
     "Couldn't complete a change in GHL"),
    (r"\b4\d\d Client Error|Bad Request|Unauthorized|Forbidden", "error", "GHL refused a change"),
    (r"WARNING: couldn't|WARNING", "error", "Something needs a look"),
    (r"marked as a duplicate", "info", "Skipped a duplicate record"),
    (r"marketing win|is on lead", "synced", "Lead matched to a patient (marketing win)"),
    (r"Created contact|created their own contact|Contact created", "synced", "Contact created in GHL"),
    (r"moved to Treatment Started", "synced", "Card moved to Treatment Started"),
    (r"moved to Appointment Booked|-> Appointment Booked", "synced", "Card moved to Appointment Booked"),
    (r"moved to Existing Patient|-> Existing Patient", "synced", "Card moved to Existing Patient"),
    (r"Added opportunity|new card|card created", "synced", "Card created in GHL"),
    (r"added to .*opportunity|Updated opportunity", "synced", "Card updated"),
    # checks that changed nothing, though their sentence says "cancelled": before the cancel rule
    (r"Arrived check", "info", "Checked whether the patient arrived"),
    (r"already booked and cancelled", "info", "Card checked"),
    (r"cancel", "synced", "Appointment cancelled"),
    (r"blocked on GHL calendar|blocked slot|Calendar: ", "synced", "Calendar updated"),
    (r"linking it to the contact|already linked", "info", "Appointment checked"),
    (r"Pipeline count", "info", "Pipeline counted"),
    (r"Incoming POST|Open Dental event|GHL event|sent \d+ appointment", "info", "Change received"),
]
_EVENTS = [(re.compile(p, re.I), k, t) for p, k, t in EVENTS]
ICONS = {"error": "⚠", "synced": "✓", "info": "·"}


def event(line):
    """One log line -> {"kind", "icon", "title", "at" (epoch or None), "raw"}. The raw line is shown under
    "Show details" (already hidden / redacted by the caller)."""
    m = STAMP.match(line)
    at = None
    if m:
        try:
            at = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
        except ValueError:
            at = None
    body = line[m.end():].strip() if m else line.strip()
    for rx, kind, title in _EVENTS:
        if rx.search(body):
            break
    else:
        kind, title = "info", "Sync update"
    return {"kind": kind, "icon": ICONS[kind], "title": title, "at": at, "raw": line}


def keep(ev, show):
    """The filter chips: "errors", "synced" or "all"."""
    return show == "all" or (show == "errors" and ev["kind"] == "error") or (show == "synced" and ev["kind"] == "synced")
