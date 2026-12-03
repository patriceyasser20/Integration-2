"""A clinic's comments on its booking forms, for Profound (Dec 3): kept in <DASHBOARD_DIR>/form_comments.json.

Each comment: {"id", "cid", "form", "form_name", "by", "at" ("YYYY-MM-DD HH:MM", UTC), "text", "done_at", "done_by"}.
A clinic account sends one from the Online booking tab; Profound admins see it on that form and on the Overview
("Comments from clinics") until they mark it done. Patients never see them.
"""
import json
import os
import re
import secrets
import time

from . import store

MAX = 2000           # characters in one comment
KEEP = 500           # comments kept in all (the oldest done ones go first)


def _file():
    return store._path("form_comments.json")


def _read():
    try:
        with open(_file()) as f:
            data = json.load(f)
        return [x for x in data if isinstance(x, dict) and x.get("id")] if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write(items):
    tmp = _file() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(items, f, indent=1)
    os.replace(tmp, _file())


def _now():
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime())


def clean(text):
    """The comment as typed: line breaks kept (one kind), other control characters dropped, trimmed."""
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", text).strip()


def add(cid, form_id, form_name, who, text):
    """Keeps a clinic's comment on one form. ValueError (the reason for the person) when it's empty or too long."""
    text = clean(text)
    if not text:
        raise ValueError("Write your comment first.")
    if len(text) > MAX:
        raise ValueError(f"Keep the comment under {MAX:,} characters.")
    item = {"id": secrets.token_hex(6), "cid": cid, "form": form_id, "form_name": str(form_name or form_id)[:120],
            "by": who, "at": _now(), "text": text, "done_at": "", "done_by": ""}
    with store.LOCK:
        items = _read() + [item]
        if len(items) > KEEP:   # the oldest done ones make room
            done = [x for x in items if x.get("done_at")]
            drop = {x["id"] for x in done[:len(items) - KEEP]}
            items = [x for x in items if x["id"] not in drop]
        _write(items)
    return item


def for_clinic(cid):
    """A clinic's comments, oldest first."""
    return [x for x in _read() if x.get("cid") == cid]


def open_all():
    """Every clinic's comments Profound hasn't marked done yet, oldest first."""
    return [x for x in _read() if not x.get("done_at")]


def done(comment_id, who):
    """Marks a comment done (by a Profound admin). The comment, or None when there is no such comment."""
    with store.LOCK:
        items = _read()
        hit = next((x for x in items if x["id"] == comment_id), None)
        if hit is None:
            return None
        if not hit.get("done_at"):
            hit.update(done_at=_now(), done_by=who)
            _write(items)
        return hit
