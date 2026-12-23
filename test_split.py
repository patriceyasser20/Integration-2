"""Offline check of handlers.py's split into smaller files (no network).  Run: python test_split.py

A. the start-up catch-up does exactly what it did before it moved to its own file (catchup.py)
B. the moved parts live in their own files, and the old names in handlers still work for every caller
   (piece 1: od_outage.py, catchup.py; piece 2: payments.py, patient_status.py; piece 3: card_value.py)
C. every program file the server gets can find, on the server, every module it imports (also imports inside a
   function): a new file left off prepare_deploy.py's list would otherwise only fail on Render, at the moment it's used
"""
import ast
import os
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import clinic_time  # noqa: E402
import config  # noqa: E402
import handlers  # noqa: E402

config.GHL_PIPELINE_ID = "PIPE"


class OD:
    def __init__(self, fail=False):
        self.fail, self.asked = fail, []

    def get_appointments(self, date_start=None, date_end=None, offset=0, **kw):
        self.asked.append((date_start, date_end))
        if self.fail:
            raise RuntimeError("Open Dental down")
        return [{"AptNum": 1}, {"AptNum": 2}, {"AptNum": 3}, {"AptNum": 4}]


class GHL:
    def __init__(self, fail=False):
        self.fail, self.asked = fail, []

    def get_opportunities(self, pipeline_id=None):
        self.asked.append(pipeline_id)
        if self.fail:
            raise RuntimeError("GHL down")
        return [{"id": "O1"}, {"id": "O2"}]


def setup():
    """Every helper the catch-up uses is replaced on handlers, as the other tests do: a moved catch-up must still
    go through handlers for them."""
    calls = {"od": [], "ghl": [], "leads": 0, "payments": 0, "log": []}

    def od_event(n, od, ghl):
        calls["od"].append(n)
        if n == 4:
            raise ValueError("bad record")

    def ghl_event(oid, ghl, od):
        calls["ghl"].append(oid)
        if oid == "O2":
            raise ValueError("bad card")
    handlers.log = calls["log"].append
    handlers.load_map = lambda: {"2": {"opp": "X"}}          # appointment 2 is already linked
    handlers.synced_apt_nums = lambda: {3}                     # appointment 3 was made by the sync
    handlers.od_appointment_event = od_event
    handlers.ghl_opportunity_event = ghl_event
    handlers.check_leads = lambda od, ghl: calls.__setitem__("leads", calls["leads"] + 1)
    handlers.check_all_payments = lambda od, ghl: calls.__setitem__("payments", calls["payments"] + 1)
    return calls


print("--- A. the start-up catch-up does what it always did")
calls = setup()
od, ghl = OD(), GHL()
handlers.catch_up(od, ghl)
assert calls["log"][0] == "Catch-up: checking for changes made while the server was offline...", calls["log"]
start = (clinic_time.today() - timedelta(days=1)).isoformat()      # the clinic's day, not this computer's
end = (clinic_time.today() + timedelta(days=60)).isoformat()
assert od.asked == [(start, end)], od.asked
assert calls["od"] == [1, 4], "only appointments not linked yet and not made by the sync"
assert "Catch-up: appointment 4 failed: bad record" in calls["log"], "one bad appointment doesn't stop the rest"
assert ghl.asked == ["PIPE"] and calls["ghl"] == ["O1", "O2"]
assert "Catch-up: opportunity O2 failed: bad card" in calls["log"]
assert (calls["leads"], calls["payments"]) == (1, 1), "then the leads and the payments"
assert calls["log"][-1] == "Catch-up done.", calls["log"][-1]
print("    ... Open Dental down: its side is skipped (said once), the GHL side and the checks still run")
calls = setup()
handlers.catch_up(OD(fail=True), GHL())
assert "Catch-up (Open Dental side) failed: Open Dental down" in calls["log"] and calls["od"] == []
assert calls["ghl"] == ["O1", "O2"] and (calls["leads"], calls["payments"]) == (1, 1)
print("    ... GHL down: its side is skipped (said once), the checks still run")
calls = setup()
handlers.catch_up(OD(), GHL(fail=True))
assert "Catch-up (GHL side) failed: GHL down" in calls["log"] and calls["ghl"] == []
assert calls["od"] == [1, 4] and (calls["leads"], calls["payments"]) == (1, 1)

print("--- B. the moved parts live in their own files; the old names in handlers still work")
src = open(os.path.join(HERE, "handlers.py"), encoding="utf-8").read()
assert "Catch-up: checking for changes made while the server was offline" not in src, "catch_up is still in handlers.py"
assert "_OD_DOWN = " not in src, "the outage part is still in handlers.py"
import catchup  # noqa: E402
import od_outage  # noqa: E402
assert callable(catchup.catch_up) and callable(od_outage.od_outage_check) and callable(od_outage.od_event_received)
for name in ("catch_up", "od_outage_check", "od_event_received"):
    assert callable(getattr(handlers, name)), f"handlers.{name} is gone: webhook_server.py calls it"
calls = setup()
catchup.catch_up(OD(), GHL())                       # the same, called on the new file directly
assert calls["od"] == [1, 4] and calls["ghl"] == ["O1", "O2"] and (calls["leads"], calls["payments"]) == (1, 1)
assert calls["log"][-1] == "Catch-up done."

print("--- B2. payments and patient status live in their own files; every old name in handlers hands over to them")
MOVED2 = {"patient_status": ["_status_tag", "_tagged_statuses", "_merge_status", "remember_status", "contact_status"],
          "payments": ["check_payments_for_contact", "check_all_payments", "check_leads"]}
tree = ast.parse(src)
defs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
assert "_DEFAULT_STATUS_TAGS = " not in src, "the patient-status part is still in handlers.py"
for mod, names in MOVED2.items():
    m = __import__(mod)
    for name in names:
        assert callable(getattr(m, name)), f"{mod}.{name} missing"
        d = defs.get(name)
        assert d is not None, f"handlers.{name} is gone: it is used from outside"
        hands_over = any(isinstance(x, ast.Import) and any(a.name == mod for a in x.names) for x in ast.walk(d))
        assert hands_over and len(d.body) <= 3, f"handlers.{name} still holds the code instead of handing over to {mod}.py"
import patient_status  # noqa: E402
assert handlers._merge_status("existing", {"lead"}) == patient_status._merge_status("existing", {"lead"}) == "new"
assert handlers._tagged_statuses(["od new patient"]) == patient_status._tagged_statuses(["od new patient"]) == {"new"}
assert handlers._status_tag("lead") == patient_status._status_tag("lead") == "od lead"

print("--- B3. card value and stage moves live in card_value.py; every old name in handlers hands over to it")
MOVED3 = ["_arrived_total_from_od", "_value_after_arrivals", "check_stage_settings", "_no_show_stage", "_stage_order",
          "_should_move", "move_forward", "_in_other_pipeline", "_in_lead_stage", "_is_past", "_apt_span",
          "_default_minutes", "_patient_overlaps", "_ghl_booked_apts"]
import card_value  # noqa: E402
for name in MOVED3:
    assert callable(getattr(card_value, name)), f"card_value.{name} missing"
    d = defs.get(name)
    assert d is not None, f"handlers.{name} is gone"
    hands_over = any(isinstance(x, ast.Import) and any(a.name == "card_value" for a in x.names) for x in ast.walk(d))
    assert hands_over and len(d.body) <= 3, f"handlers.{name} still holds the code instead of handing over to card_value.py"
# the two constants stay in handlers (other code there uses them while the program is still starting)
assert handlers.APT_FMT == "%Y-%m-%d %H:%M:%S" and "GHL_STAGE_ID_NEW_APPOINTMENT" in handlers.STAGE_SETTINGS
assert not hasattr(card_value, "APT_FMT") and not hasattr(card_value, "STAGE_SETTINGS"), "one copy only: in handlers"
same_stage = {"pipelineStageId": "S1"}   # already in that stage: never moved again (needs no GHL)
assert handlers._should_move(None, same_stage, "S1") is card_value._should_move(None, same_stage, "S1") is False
assert handlers._default_minutes() == card_value._default_minutes()
print("    ... move_forward passes the extra values (the card's value, its fields) through to GHL")
class _G:
    def __init__(self): self.updates = []
    def update_opportunity(self, opp_id, **kw): self.updates.append((opp_id, kw))
g = _G()
card = {"id": "OPP1", "pipelineStageId": "S1", "pipelineId": "PIPE"}
assert handlers.move_forward(g, card, "S1", monetary_value=250.0) is False, "already there: not moved"
assert g.updates == [("OPP1", {"stage_id": None, "monetary_value": 250.0})], g.updates

print("--- C. every program file the server gets finds every module it imports, on the server")
work = tempfile.mkdtemp()
for f in os.listdir(HERE):
    if f.endswith((".py", ".js", ".md")) and not f.startswith("test_"):
        shutil.copy(os.path.join(HERE, f), work)
for d in ("pms", "dashboard", "tools"):
    shutil.copytree(os.path.join(HERE, d), os.path.join(work, d), ignore=shutil.ignore_patterns("__pycache__"))
r = subprocess.run([sys.executable, os.path.join(work, "prepare_deploy.py")], capture_output=True, text=True, cwd=work)
assert r.returncode == 0, r.stdout + r.stderr
dep = os.path.join(work, "deploy")
ours = {f[:-3] for f in os.listdir(HERE) if f.endswith(".py") and not f.startswith("test_")} | {"pms", "dashboard"}
missing = set()
for root, dirs, files in os.walk(dep):
    for f in files:
        if not f.endswith(".py"):
            continue
        path = os.path.join(root, f)
        for node in ast.walk(ast.parse(open(path, encoding="utf-8").read())):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module] if isinstance(node, ast.ImportFrom) and node.module and not node.level else []
            for n in names:
                top = n.split(".")[0]
                if top in ours and not (os.path.exists(os.path.join(dep, top + ".py")) or os.path.isdir(os.path.join(dep, top))):
                    missing.add(f"{os.path.relpath(path, dep)} imports {top}")
shutil.rmtree(work, ignore_errors=True)
assert not missing, sorted(missing)

print("\nSPLIT TESTS PASSED")
