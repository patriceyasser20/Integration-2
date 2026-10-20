"""Prints everything Open Dental's API returns for one appointment, so you can
see the real name and value of the 'Confirmed' field.   python show_appointment.py 84"""
import json
import sys

from opendental_client import OpenDentalClient

a = OpenDentalClient().get_appointment(int(sys.argv[1]))
a = a[0] if isinstance(a, list) and a else a
print(json.dumps(a, indent=2))
print("\nConfirmed-like fields:", {k: v for k, v in a.items() if "confirm" in k.lower()})
