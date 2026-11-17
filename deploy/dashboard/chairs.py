"""Run INSIDE one clinic's environment (like probe.py): prints the clinic's chairs (Open Dental operatories) as JSON,
for the "Online booking" tab's chair lists. Only numbers and names: no patient data.

    python -m dashboard.chairs
"""
import json
import sys


def main():
    try:
        import envconfig
        envconfig.apply()
        try:
            from pms.opendental.client import OpenDentalClient
        except ImportError:
            from opendental_client import OpenDentalClient
        od = OpenDentalClient()
        if not hasattr(od, "get_operatories"):
            print(json.dumps({"error": "this version of the sync can't list chairs yet"}))
            return 0
        rows = od.get_operatories()
    except Exception as e:
        print(json.dumps({"error": f"{e.__class__.__name__}: {str(e)[:150]}"}))
        return 0
    out = []
    for o in rows or []:
        num = o.get("OperatoryNum", o.get("OpNum"))
        if num in (None, ""):
            continue
        hidden = str(o.get("IsHidden", "")).strip().lower() in ("true", "1")
        out.append({"num": str(num), "name": str(o.get("OpName") or o.get("Abbrev") or f"Operatory {num}").strip(),
                    "hidden": hidden})
    print(json.dumps({"chairs": out}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
