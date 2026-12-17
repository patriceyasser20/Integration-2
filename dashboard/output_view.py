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
