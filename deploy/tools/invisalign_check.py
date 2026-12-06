"""READ-ONLY: where is the value of an Invisalign case in Oryx? Render Shell:

    python tools/invisalign_check.py mississauga
    python tools/invisalign_check.py mississauga --since 2026-11-01 --procs-since 2026-06-01

Why: the GHL cards of Invisalign cases moved to "Treatment Started" since November show $0 or a few hundred dollars,
while the cases are worth thousands. The card value is the fees of the visits completed in Oryx, so this checks
whether the Invisalign fee is there yet, only planned, or somewhere else.

1. The procedures report (procedures changed since --procs-since, default 2026-06-01): its field names, how many rows
   per status (completed, planned, ...), and the Invisalign / ortho procedures in it: their code and description
   (the procedure's own text, nothing about a patient), how many per status and their fees.
2. Report addresses that might hold treatment plans (GET only): answer code, rows, field names.
3. The GHL cards in "Treatment Started" made since --since (default 2026-11-01) that are Invisalign (the dashboard's
   rule: source, card name, contact tags, the Treatment / Message fields or the ad campaign say "invis"), each as
   "case 1, case 2 ...": card made / last moved / card value, and for the case's patient (contact_map.json) every
   procedure since the card was made: status, code, description, fee.
Prints no names, contact ids, patient numbers, phone numbers, emails or notes. Nothing is changed: every request is a GET.
"""
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))   # the program's files: one folder up from tools/
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict

CID = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else ""


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv and sys.argv.index(name) + 1 < len(sys.argv) else default


if os.environ.get("INVCHK_CHILD") != "1":
    if not CID:
        print(__doc__); sys.exit(1)
    sys.path.insert(0, os.getcwd())
    import launcher
    launcher.load_encrypted_store(os.environ)   # the keys kept in the encrypted store, as the server loads them
    ids = list(dict.fromkeys(launcher.clinic_ids(os.environ) + [CID]))
    env = launcher.child_environment(CID, ids, os.environ, 0, "/tmp/invchk_data")
    env["INVCHK_CHILD"] = "1"
    env["PYTHONPATH"] = os.getcwd()
    env["INVCHK_DATA"] = os.path.join(os.environ.get("DATA_ROOT", "/var/data"), CID)   # the clinic's real files (read only)
    sys.exit(subprocess.run([sys.executable, __file__] + sys.argv[1:], env=env).returncode)

INVIS = re.compile(r"invis|clear ?align|aligner", re.I)
ORTHO = re.compile(r"ortho|^D8\d{3}$|^8\d{4}$", re.I)
PRIVATE = re.compile(r"patient|provider|doctor|dentist|hygien|first|last|email|phone|address|birth|note|chart|user|staff|"
                     r"guarantor|employer|insurer|subscriber", re.I)
TEXTY = re.compile(r"code|desc|name|procedure|proc|treat|type|category|abbr|label|title", re.I)
PLAN_CANDIDATES = ["/api/dso/v2/report/treatment-plans/{f}/{t}", "/api/dso/v2/report/treatmentplans/{f}/{t}",
                   "/api/dso/v2/report/treatment-plan/{f}/{t}", "/api/dso/v2/report/treatment-plans/{f}",
                   "/api/dso/v2/report/planned-procedures/{f}/{t}", "/api/dso/v2/report/procedures-planned/{f}/{t}",
                   "/api/dso/v2/report/case-acceptance/{f}/{t}"]


def money(v):
    if isinstance(v, bool) or v is None:
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace("$", "").strip()
    return float(s) if re.fullmatch(r"-?\d+(\.\d+)?", s) else 0.0


def walk(row, prefix=""):
    for k, v in row.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            yield from walk(v, key + ".")
        else:
            yield key, v


def proc_text(r):
    """The procedure's own text fields (code, description ...), never anything about a patient or a person."""
    out = []
    for k, v in walk(r):
        leaf = k.split(".")[-1]
        if isinstance(v, str) and v.strip() and TEXTY.search(leaf) and not PRIVATE.search(k) and not leaf.lower().endswith("id"):
            out.append((k, v.strip()[:60]))
    return out


def day(v):
    if isinstance(v, dict) and v.get("year"):
        return f"{int(v['year']):04d}-{int(v.get('month') or 1):02d}-{int(v.get('day') or 1):02d}"
    s = str(v or "")
    return s[:10] if re.match(r"\d{4}-\d{2}-\d{2}", s) else ""


def main():
    import envconfig
    envconfig.apply()
    import requests
    import config
    import pms
    from pms.oryx import client as oc
    from ghl_client import GHLClient
    since = arg("--since", "2026-11-01")
    psince = arg("--procs-since", "2026-06-01")
    print(f'Clinic "{CID}"   {pms.capabilities().label}   READ-ONLY   cards since {since}, procedures since {psince}\n')
    od = pms.make_client()

    # 1. the procedures report
    print(f"1. The procedures report (changed since {psince})")
    t0, rows, page = time.time(), [], 1
    while True:
        got = oc._rows(od._get(f"/api/dso/v2/report/procedures/{psince}", {"json": "true", "page": page}))
        rows.extend(got)
        if len(got) < 100000 or page >= 20:
            break
        page += 1
    rows = [r for r in rows if isinstance(r, dict)]
    print(f"  {len(rows)} rows, read in {time.time() - t0:.1f} s")
    fields = Counter(k for r in rows for k, _ in walk(r))
    print("  Fields (rows with it): " + ", ".join(f"{k} ({n})" for k, n in sorted(fields.items())))
    st = Counter(str(r.get("status") or "(none)") for r in rows)
    print("  Rows per status: " + ", ".join(f"{k} {n}" for k, n in st.most_common()))
    groups = defaultdict(lambda: Counter())
    fees = defaultdict(float)
    for r in rows:
        txt = proc_text(r)
        vals = [v for _, v in txt]
        kind = "Invisalign" if any(INVIS.search(v) for v in vals) else ("Ortho" if any(ORTHO.search(v) for v in vals) else None)
        if not kind:
            continue
        label = f"{kind}: " + " | ".join(v for _, v in txt[:3])
        s = str(r.get("status") or "(none)")
        groups[label][s] += 1
        fees[(label, s)] += money(r.get("total"))
    if groups:
        print("  Invisalign / ortho procedures (code | description ...): rows and fees per status")
        for label, c in sorted(groups.items(), key=lambda kv: -sum(kv[1].values()))[:30]:
            print(f"    {label}")
            for s, n in c.most_common():
                print(f"        {s:28} {n:>5}   ${fees[(label, s)]:>12,.2f}")
    else:
        print("  No procedure whose code or description says Invisalign, aligner or ortho.")

    # 2. treatment plan reports
    print("\n2. Report addresses that might hold treatment plans (GET only)")
    from datetime import date
    for path in PLAN_CANDIDATES:
        p = path.format(f=psince, t=date.today().isoformat())
        try:
            data = od._get(p, {"json": "true"})
        except requests.HTTPError as e:
            print(f"  {p:66} -> {getattr(getattr(e, 'response', None), 'status_code', '?')}")
            continue
        except Exception as e:
            print(f"  {p:66} -> failed ({e.__class__.__name__})")
            continue
        got = [r for r in oc._rows(data) if isinstance(r, dict)]
        f2 = Counter(k for r in got for k, _ in walk(r))
        print(f"  {p:66} -> 200, {len(got)} rows; fields: " + ", ".join(sorted(f2))[:600])

    # 3. the Invisalign cards in Treatment Started
    print(f"\n3. Invisalign cards in Treatment Started, made since {since}")
    g = GHLClient()
    loc = config.GHL_LOCATION_ID

    def get(path, params):
        for _ in range(5):
            try:
                r = requests.get(f"{g.base_url}{path}", headers=g.headers, params=params, timeout=45)
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout):
                time.sleep(5); continue
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(8); continue
            return r.json() if r.status_code < 400 else {}
        return {}

    stages = []
    for p in get("/opportunities/pipelines", {"locationId": loc}).get("pipelines") or []:
        for s in p.get("stages") or []:
            if re.search(r"treatment started", str(s.get("name") or ""), re.I):
                stages.append((p.get("id"), s.get("id")))
    text_fields = [f.get("id") for f in (get(f"/locations/{loc}/customFields", {"model": "opportunity"}).get("customFields") or [])
                   if re.fullmatch(r"\s*(treatment|message)\s*", str(f.get("name") or ""), re.I)]

    def is_invis(o):
        has = lambda v: isinstance(v, str) and "invis" in v.lower()
        if has(o.get("source")) or has(o.get("name")):
            return True
        if any(has(t) for t in ((o.get("contact") or {}).get("tags") or [])):
            return True
        for f in o.get("customFields") or []:
            if text_fields and f.get("id") not in text_fields:
                continue
            if any(has(f.get(k)) for k in ("fieldValueString", "fieldValue", "value")):
                return True
        return any(has((a or {}).get(k)) for a in (o.get("attributions") or [])
                   for k in ("utmCampaign", "campaign", "utmContent", "utmTerm", "adName", "url"))

    cards = []
    for pid, sid in stages:
        page = 1
        while page <= 20:
            j = get("/opportunities/search", {"location_id": loc, "pipeline_id": pid, "pipeline_stage_id": sid,
                                              "order": "added_desc", "limit": 100, "page": page})
            got = j.get("opportunities") or []
            cards += [o for o in got if str(o.get("createdAt") or "")[:10] >= since and is_invis(o)]
            if len(got) < 100 or str(got[-1].get("createdAt") or "")[:10] < since:
                break
            page += 1
    try:
        cmap = json.load(open(os.path.join(os.environ["INVCHK_DATA"], "contact_map.json")))
    except (OSError, ValueError, KeyError):
        cmap = {}
    by_pat = defaultdict(list)
    for r in rows:
        if r.get("patientId") is not None:
            by_pat[str(r["patientId"])].append(r)
    print(f"  {len(cards)} card(s)")
    for i, o in enumerate(sorted(cards, key=lambda o: str(o.get("createdAt") or "")), 1):
        made = str(o.get("createdAt") or "")[:10]
        moved = str(o.get("lastStageChangeAt") or "")[:10]
        e = cmap.get(o.get("contactId") or (o.get("contact") or {}).get("id") or "") or {}
        pat = str(e.get("pat_num") or "")
        print(f"\n  Case {i}: card made {made}, moved to Treatment Started {moved or '?'}, card value ${money(o.get('monetaryValue')):,.2f}, "
              f"status {o.get('status')}, " + ("linked to an Oryx patient" if pat else "NOT linked to an Oryx patient (no value can come from Oryx)"))
        if not pat:
            continue
        ps = sorted((r for r in by_pat.get(pat, []) if (day(r.get("completedDate")) or day(r.get("date")) or day(r.get("procDate")) or "9999") >= made
                     or not done_status(r.get("status"))), key=lambda r: day(r.get("completedDate")) or "9999")
        if not ps:
            print("     no procedures in Oryx since the card was made")
        tot = Counter()
        for r in ps:
            s = str(r.get("status") or "(none)")
            tot[s] += money(r.get("total"))
            print(f"     {s:24} {day(r.get('completedDate')) or '—':10}  ${money(r.get('total')):>9,.2f}   " + " | ".join(v for _, v in proc_text(r)[:3]))
        if tot:
            print("     totals: " + ", ".join(f"{s} ${v:,.2f}" for s, v in tot.items()))
    return 0


def done_status(status):
    return re.sub(r"[^a-z]", "", str(status or "").lower()) in ("completed", "completedarchived")


if __name__ == "__main__":
    sys.exit(main())
