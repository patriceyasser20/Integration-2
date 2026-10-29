"""
Lets a host (Render, etc.) set ANY config.py setting without editing the file:

    CFG_<NAME>=<value>      sets config.<NAME>

The value is read as JSON when it is valid JSON, otherwise it is used as plain text. Examples:
    CFG_PMS=oryx
    CFG_SCHEDULER_MIN_NOTICE_HOURS=0
    CFG_SCHEDULER_ALERT_EMAILS=["frontdesk@clinic.com"]
    CFG_CALENDAR_MAP=[{"ghl_calendar_id":"abc","op":1,"prov":1}]
    CFG_SCHEDULER_HOURS={"0":[["08:30","17:00"]],"1":[["08:30","17:00"]]}      (day numbers become numbers)

Plain environment variables that config.py already reads (OPENDENTAL_CUSTOMER_KEY, GHL_PRIVATE_TOKEN, ...) keep working.
"""

import json
import os

import config

PREFIX = "CFG_"


def _fix(value):
    """JSON gives string keys and lists; config.py wants day numbers as ints and (open, close) pairs as tuples."""
    if isinstance(value, dict):
        return {(int(k) if str(k).isdigit() else k): _fix(v) for k, v in value.items()}
    if isinstance(value, list) and value and all(isinstance(x, list) and len(x) == 2 and all(isinstance(y, str) for y in x)
                                                  for x in value):
        return [tuple(x) for x in value]
    if isinstance(value, list):
        return [_fix(v) for v in value]
    return value


def apply(environ=None):
    """Copies every CFG_* variable onto config. Returns the names it set (never the values: they can be secrets)."""
    env = os.environ if environ is None else environ
    done = []
    for key, raw in env.items():
        if not key.startswith(PREFIX) or len(key) == len(PREFIX):
            continue
        name = key[len(PREFIX):]
        if not str(raw).strip():
            continue   # left empty = not set: config.py's value stays
        try:
            value = _fix(json.loads(raw))
        except ValueError:
            value = raw
        setattr(config, name, value)
        done.append(name)
    return done
