"""Prints everything Open Dental's API returns for one appointment, so you can
see the real name and value of the 'Confirmed' field.   python tools/show_appointment.py 84"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import json
import sys

from opendental_client import OpenDentalClient

a = OpenDentalClient().get_appointment(int(sys.argv[1]))
a = a[0] if isinstance(a, list) and a else a
print(json.dumps(a, indent=2))
print("\nConfirmed-like fields:", {k: v for k, v in a.items() if "confirm" in k.lower()})
