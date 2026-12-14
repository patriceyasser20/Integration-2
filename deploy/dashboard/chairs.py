"""Run INSIDE one clinic's environment (like probe.py): prints the clinic's chairs (Open Dental operatories) and its
providers as JSON, for the "Online booking" tab. Only numbers and names: no patient data.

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
        prov = o.get("ProvDentist")
        out.append({"num": str(num), "name": str(o.get("OpName") or o.get("Abbrev") or f"Operatory {num}").strip(),
                    "hidden": hidden, "prov": str(prov) if prov not in (None, "", 0, "0") else ""})
    provs = []
    try:                                       # GET /providers: the dentists / hygienists (for each chair's default)
        import requests
        r = getattr(od, "_http", requests).get(f"{od.base_url}/providers", headers=od.headers, timeout=30)
        if r.status_code < 300:
            for p in r.json() or []:
                if str(p.get("IsHidden", "")).strip().lower() in ("true", "1") or not p.get("ProvNum"):
                    continue
                name = " ".join(str(p.get(k) or "").strip() for k in ("FName", "LName")).strip() or p.get("Abbr") or ""
                provs.append({"num": str(p["ProvNum"]), "name": str(name or f"Provider {p['ProvNum']}")})
    except Exception:
        provs = []
    print(json.dumps({"chairs": out, "providers": provs}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
