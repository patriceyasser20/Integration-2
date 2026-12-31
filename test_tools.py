"""Offline check of the tools/ folder (no network, nothing is run for real).  Run: python test_tools.py

1. the one-off scripts live in tools/, the finished ones are gone, the program's own modules stay at the top
2. every tool finds the program's files from tools/ (whatever folder it is started from)
3. the server gets tools/ as a whole; local-only and deleted scripts never reach it
4. no guide or help text still tells you to run a tool from its old place
"""
import ast
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(HERE, "tools")
MOVED = ["clinic_preflight", "patient_check", "show_appointment", "inspect_appointments", "list_clinic_setup", "list_ids",
         "check_ghl", "register_subscriptions", "set_od_subscription", "results_check", "cards_recent", "cards_check",
         "same_name_report", "sync_dupes_since", "find_split_contacts", "backup_cards", "merge_sync_dupes",
         "fix_card_source", "fill_contact_source", "fill_patient_created", "dedupe_blocks", "import_oryx_contacts",
         "import_cards", "oryx_date_fields", "oryx_dir_check", "shared_details_check", "oryx_statuses", "oryx_visits",
         "oryx_check_fees", "run_dashboard_local", "fix_lead_win"]
ALREADY = ["make_keyguide_svgs"]   # was in tools/ before: draws the customer-key guide's pictures (no program files)
ADDED = ["oryx_production_fields", "oryx_payments_check", "invisalign_check", "workflow_api_check", "oryx_window_check", "oryx_write_check", "oryx_booking_check"]   # new tools written in tools/ since the move (Nov 28: production field check; Dec 5: payments check; Dec 11: GHL Workflows API check)
DELETED = ["debug_by_patient", "restore_merged_cards", "fix_claim_conflicts", "cleanup_nonpatients",
           "dedupe_import_contacts", "date_added_probe", "debug_ghl_fields", "debug_proc_codes"]
STAY = ["clinic_notify", "clinic_registry", "vault", "ghl_auth", "ghl_oauth", "win_dates", "win_dates_job",
        "first_run_preview", "import_appointments", "fill_creation_date", "oryx_client", "oryx_sync", "oryx_probe",
        "source_check"]
LOCAL_ONLY = ["count_split_by_phone", "oryx_no_details"]

print("--- 1. one-off scripts in tools/, finished ones gone, the program's modules at the top")
assert os.path.isdir(TOOLS), "no tools/ folder"
assert sorted(f[:-3] for f in os.listdir(TOOLS) if f.endswith(".py")) == sorted(MOVED + ALREADY + ADDED), \
    set(f[:-3] for f in os.listdir(TOOLS) if f.endswith(".py")) ^ set(MOVED + ALREADY + ADDED)
assert not [m for m in MOVED if os.path.exists(os.path.join(HERE, m + ".py"))], "left at the top as well"
assert not [m for m in DELETED if os.path.exists(os.path.join(HERE, m + ".py")) or os.path.exists(os.path.join(TOOLS, m + ".py"))]
assert not [m for m in STAY if not os.path.exists(os.path.join(HERE, m + ".py"))], "a program module was moved"
assert os.path.isfile(os.path.join(TOOLS, "README.md"))
readme = open(os.path.join(TOOLS, "README.md"), encoding="utf-8").read()
assert not [m for m in MOVED + ALREADY + ADDED if m + ".py" not in readme], [m for m in MOVED + ALREADY + ADDED if m + ".py" not in readme]

print("--- 2. every tool finds the program's files from tools/, whatever folder it is started from")


def imported(path):
    tree = ast.parse(open(path, encoding="utf-8").read())
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names.add(node.module.split(".")[0])
    return names


project = {f[:-3] for f in os.listdir(HERE) if f.endswith(".py")} | {"pms", "dashboard"}
checker = r'''
import importlib.util, json, sys
path, names = sys.argv[1], json.loads(sys.argv[2])
src = open(path, encoding="utf-8").read().split("\n")
end = next(i for i, l in enumerate(src) if "_sys.path.insert(" in l)
exec("\n".join(src[:end + 1]), {"__file__": path, "__name__": "header_only"})   # only the tool's first lines
missing = [n for n in names if importlib.util.find_spec(n) is None]
print(json.dumps(missing))
'''
import json
for m in MOVED + ALREADY + ADDED:
    path = os.path.join(TOOLS, m + ".py")
    src = open(path, encoding="utf-8").read()
    needed = sorted(imported(path) & project)
    if not needed:
        continue   # uses no program file: nothing to find
    head = src.find("_sys.path.insert(")
    assert head > 0, f"{m}: no line that finds the program's files"
    first_program_import = min((mt.start() for n in imported(path) & project
                                for mt in re.finditer(r"^\s*(import|from)\s+%s\b" % n, src, re.M)), default=len(src))
    assert head < first_program_import, f"{m}: the program is imported before its files can be found"
    r = subprocess.run([sys.executable, "-I", "-c", checker, path, json.dumps(needed)], capture_output=True, text=True,
                       cwd=tempfile.gettempdir())
    assert r.returncode == 0 and json.loads(r.stdout.strip().splitlines()[-1]) == [], (m, r.stdout, r.stderr)

print("--- 3. the server gets tools/ whole; local-only and deleted scripts never reach it")
work = tempfile.mkdtemp()
for f in os.listdir(HERE):
    if f.endswith((".py", ".js", ".md")) and not f.startswith("test_"):
        shutil.copy(os.path.join(HERE, f), work)
for d in ("pms", "dashboard", "tools"):
    shutil.copytree(os.path.join(HERE, d), os.path.join(work, d), ignore=shutil.ignore_patterns("__pycache__"))
for m in LOCAL_ONLY + DELETED:                     # as if they were still in your folder
    with open(os.path.join(work, m + ".py"), "w") as f:
        f.write("print('local only')\n")
r = subprocess.run([sys.executable, os.path.join(work, "prepare_deploy.py")], capture_output=True, text=True, cwd=work)
assert r.returncode == 0, r.stdout + r.stderr
dep = os.path.join(work, "deploy")
assert sorted(f[:-3] for f in os.listdir(os.path.join(dep, "tools")) if f.endswith(".py")) == sorted(MOVED + ALREADY + ADDED)
assert os.path.isfile(os.path.join(dep, "tools", "README.md"))
shipped = set(os.listdir(dep))
assert not [m for m in LOCAL_ONLY + DELETED + MOVED if m + ".py" in shipped], \
    [m for m in LOCAL_ONLY + DELETED + MOVED if m + ".py" in shipped]
assert not [m for m in STAY if m != "source_check" and m + ".py" not in shipped], \
    [m for m in STAY if m != "source_check" and m + ".py" not in shipped]
assert "WARNING" not in r.stdout, r.stdout
shutil.rmtree(work, ignore_errors=True)

print("--- 4. no guide or help text still says to run a tool from its old place")
# only the files in git: your own local files (CLAUDE.md, a downloaded "prepare_deploy (1).py", ...) aren't checked
r = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], capture_output=True, text=True, cwd=HERE)
assert r.returncode == 0, r.stderr
tracked = subprocess.run(["git", "ls-files"], capture_output=True, text=True, cwd=HERE).stdout.split()
new_files = [f for f in r.stdout.split() if f in ("test_tools.py", "tools/README.md")]   # new in this change
stale = []
for rel in sorted(set(tracked) | set(new_files)):
    if not rel.endswith((".py", ".md", ".html")) or rel.startswith("deploy/") \
            or rel in ("test_tools.py", "tools/README.md") or not os.path.exists(os.path.join(HERE, rel)):
        continue   # (deploy/ is rebuilt by prepare_deploy; tools/README.md names them inside tools/)
    text = open(os.path.join(HERE, rel), encoding="utf-8", errors="ignore").read()
    for m in MOVED:
        for hit in re.finditer(r"(?<![\w/])%s\.py" % m, text):
            stale.append(f"{rel}: {m}.py")
assert not stale, sorted(set(stale))

print("--- 5. every script run by hand loads the encrypted store before it builds a clinic's settings")
# (the server and the dashboard load it at start; a script started on the Render Shell must do it itself, or the
#  keys kept there -- a clinic's Open Dental key, its webhook secret -- are missing and every check fails)
by_hand = [os.path.join("tools", f) for f in os.listdir(TOOLS) if f.endswith(".py")] + \
          ["win_dates.py", "fill_creation_date.py", "import_appointments.py", "first_run_preview.py"]
gaps = []
for rel in by_hand:
    src = open(os.path.join(HERE, rel), encoding="utf-8").read()
    build = src.find("child_environment(")
    if build < 0:
        continue
    load = min([i for i in (src.find("load_encrypted_store("), src.find("merge_into(")) if i >= 0] or [len(src)])
    first_ids = src.find("clinic_ids(")
    if not load < build or (first_ids >= 0 and not load < first_ids):
        gaps.append(rel)
assert not gaps, f"these don't load the encrypted store first: {gaps}"
print("    ... and loading it never stops a script: without the store, Render's settings are used alone")
import types, io, contextlib
sys.path.insert(0, HERE)
import launcher
fake = types.ModuleType("clinic_registry")
fake.merge_into = lambda env: (env.update({"WELLAND__OPENDENTAL_CUSTOMER_KEY": "from-store"}), ["welland"])[1]
saved = sys.modules.get("clinic_registry")
sys.modules["clinic_registry"] = fake
env = {"CLINICS": "welland"}
assert launcher.load_encrypted_store(env) == ["welland"] and env["WELLAND__OPENDENTAL_CUSTOMER_KEY"] == "from-store"
def boom(env): raise RuntimeError("no database")
fake.merge_into = boom
out = io.StringIO()
with contextlib.redirect_stdout(out):
    assert launcher.load_encrypted_store({}) == []
assert "encrypted store couldn't be read" in out.getvalue() and "no database" in out.getvalue(), out.getvalue()
if saved is not None:
    sys.modules["clinic_registry"] = saved
else:
    del sys.modules["clinic_registry"]

print("\nTOOLS TESTS PASSED")
