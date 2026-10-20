"""
Diagnostic: list procedure codes that exist in this Open Dental database,
so we can pick a valid OPENDENTAL_DEFAULT_PROC_CODE.
Run: python debug_proc_codes.py
"""

import requests
import config

headers = {
    "Authorization": f"ODFHIR {config.OPENDENTAL_DEVELOPER_KEY}/{config.OPENDENTAL_CUSTOMER_KEY}",
    "Content-Type": "application/json",
}

resp = requests.get(
    f"{config.OPENDENTAL_BASE_URL}/procedurecodes",
    headers=headers,
    params={"Offset": 0},
    timeout=30,
)
print("Status:", resp.status_code)
if resp.status_code != 200:
    print(resp.text)
else:
    codes = resp.json()
    print(f"{len(codes)} codes returned (first page). Exam-type codes first:\n")
    exams = [c for c in codes if str(c.get("ProcCode", "")).startswith("D01")]
    for c in exams or codes[:40]:
        print(f"  {c.get('ProcCode'):<8} {c.get('Descript') or c.get('AbbrDesc')}")
