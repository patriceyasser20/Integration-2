"""The chair switches on the dashboard (Dec 14, Patrice):  python test_chair_switches_dash.py
Per service, on a form's editor: "Only this chair" (on by default) and, when it's off, "If busy, move to" (a chair, or
any free chair). Per clinic, on Booking rules: "Allow double booking" (saved as PREVENT_DOUBLE_BOOKING)."""
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
src = open(os.path.join(HERE, "test_booking_forms_od_screen.py"), encoding="utf-8").read()
exec(src.split("before = {k: st()[k]")[0])   # an Open Dental clinic (od100001: chairs 3 and 2) on the dashboard


def types():
    return {t["id"]: t for t in json.loads(st()["CFG_SCHEDULER_TYPES"])}


ed = a.get(base + "/forms/main").get_data(as_text=True)
print("--- the form editor")
check("each service with a preferred chair has 'Only this chair', on by default",
      re.search(r'<input type="checkbox" name="svc_only_np-exam" value="1"[^>]*checked', ed) is not None
      and 'name="svc_rule_np-exam" value="1"' in ed)
m = re.search(r'name="svc_else_np-exam"[^>]*>(.*?)</select>', ed, re.S)
check("...and 'If busy, move to': any free chair, or one of the other chairs (not its own)",
      m is not None and '<option value="">Any free chair</option>' in m.group(1)
      and 'value="2"' in m.group(1) and 'value="3"' not in m.group(1))
check("a new service row has them too", 'name="new_only___i__"' in ed and 'name="new_else___i__"' in ed)
check("the move-to box shows only when 'Only this chair' is off, and neither shows for Any chair",
      ".chairrule:has(input[type=checkbox]:checked) .movebox{display:none}" in ed
      and "td:has(>select option[value=\"\"]:checked) .chairrule{display:none}" in ed)


def form_save(**extra):
    data = {"title": "", "hours_mode": "clinic", "type_np-exam": "1", "type_emergency-exam": "1",
            "svc_op_np-exam": "3", "svc_op_emergency-exam": "2"}
    data.update(extra)
    return save(base + "/forms/main", **data)


r = form_save(**{"svc_rule_np-exam": "1", "svc_else_np-exam": "2", "svc_rule_emergency-exam": "1",
                 "svc_only_emergency-exam": "1"})
t = types()
check("saved: switch off + move to chair 2", r.status_code == 302 and t["np-exam"].get("op_only") is False
      and t["np-exam"].get("op_else") == 2)
check("saved: switch on: only its chair (nothing to move to kept)",
      t["emergency-exam"].get("op_only", True) is True and "op_else" not in t["emergency-exam"])
r = form_save(**{"svc_rule_np-exam": "1", "svc_else_np-exam": ""})
check("switch off + Any free chair", types()["np-exam"].get("op_only") is False and "op_else" not in types()["np-exam"])
ed = a.get(base + "/forms/main").get_data(as_text=True)
check("shown again: the switch off", re.search(r'name="svc_only_np-exam" value="1"[^>]*checked', ed) is None)
r = form_save(**{"svc_rule_np-exam": "1", "svc_else_np-exam": "9"})
check("a chair that isn't bookable online: refused", r.status_code == 200 and "move to" in r.get_data(as_text=True)
      and types()["np-exam"].get("op_else") is None)
r = form_save()   # an older page (no switch fields): the switches are left as they were
check("an older page without the switches changes nothing", types()["np-exam"].get("op_only") is False)
r = form_save(**{"svc_op_np-exam": "", "svc_rule_np-exam": "1"})
check("Any chair: the switches are dropped", "op_only" not in types()["np-exam"] and "op_else" not in types()["np-exam"])
r = form_save(**{"new_name_0": "Whitening", "new_min_0": "30", "new_icon_0": "tooth", "new_op_0": "3",
                 "new_rule_0": "1", "new_else_0": "2"})
w = next(x for x in types().values() if x["name"] == "Whitening")
check("a new service: its switches saved too", w.get("op") == 3 and w.get("op_only") is False and w.get("op_else") == 2)

print("--- Allow double booking (Dec 17: per chair, on each form's page; an older page's clinic switch still saves)")
page = a.get(base).get_data(as_text=True)
fpage = a.get(base + "/forms/main").get_data(as_text=True)
check("not on Booking rules any more; each chair has it on the form's page, off by default",
      'name="double"' not in page and 'name="dbl_shown" value="1"' in fpage
      and re.search(r'name="dbl_3" value="1"(?![^>]*checked)', fpage) is not None and "Allow double booking" in fpage)
rules = dict(c_name="Welland", open_0="1", from_0="09:00", to_0="17:00", step="30", notice="4", window="60",
             double_shown="1")
r = save(base, double="1", **rules)
check("on: saved as PREVENT_DOUBLE_BOOKING false", r.status_code == 200 and st().get("CFG_PREVENT_DOUBLE_BOOKING") == "false")
check("shown on, for each chair (no chair of its own set yet: the clinic's switch)", re.search(
    r'name="dbl_3" value="1"[^>]*checked', a.get(base + "/forms/main").get_data(as_text=True)) is not None)
r = save(base, **rules)
check("off: saved as true", st().get("CFG_PREVENT_DOUBLE_BOOKING") == "true")
check("the activity log names it", "double booking" in __import__("dashboard.ui", fromlist=["x"]).setting_label(
    "PREVENT_DOUBLE_BOOKING").lower())

print("\n" + ("all passed" if not failed else f"{failed} FAILED"))
sys.exit(1 if failed else 0)
