"""
Builds a SAFE copy of the project for GitHub / Render, in a new folder called  deploy/

    python prepare_deploy.py

What it does
  * copies the program files (not the tests, not your saved data, not scratch scripts),
  * writes the server's config.py from config_defaults.py (in git, what the server really runs). Your own config.py
    is only for your computer: its values (Demo's ids, a "1 minute" while testing, keys) never reach the server.
    Keys are entered on the host as environment variables,
  * writes requirements.txt and .gitignore,
  * prints the list of environment variables to enter on the host, with the real values of the secrets
    left for you to paste yourself (this script never prints a secret).
Your own config.py and files are not touched.
"""
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "deploy")

PROGRAM_FILES = ["webhook_server.py", "scheduler.py", "scheduler_widget.js", "calendar_sync.py", "handlers.py",
                 "reverse_sync.py", "opendental_client.py", "ghl_client.py", "envconfig.py", "launcher.py", "config.py",
                 "problems.py", "snapshots.py"]
# whole folders: the practice-system adapters (pms/opendental, pms/oryx, ...)
PROGRAM_DIRS = ["pms", "dashboard"]   # dashboard/: the Profound dashboard (pages + templates)
# copied when they exist; the program runs fine without them (the Oryx files and the clinic alert are optional)
OPTIONAL_FILES = ["CLINICS.md", "clinic_notify.py", "clinic_preflight.py", "fix_card_source.py","first_run_preview.py","oryx_dir_check.py","fill_creation_date.py","oryx_date_fields.py","import_cards.py","find_split_contacts.py","import_appointments.py","count_split_by_phone.py","oryx_no_details.py","fill_contact_source.py","restore_merged_cards.py","cards_recent.py","import_oryx_contacts.py","fill_patient_created.py","backup_cards.py","shared_details_check.py","dedupe_import_contacts.py","fix_claim_conflicts.py","merge_sync_dupes.py","same_name_report.py","cleanup_nonpatients.py","fix_lead_win.py","cards_check.py","sync_dupes_since.py","results_check.py","win_dates.py","win_dates_job.py","patient_check.py","vault.py", "ghl_oauth.py","ghl_auth.py","clinic_registry.py",
                  "oryx_client.py", "oryx_sync.py", "oryx_probe.py", "list_ids.py",
                  "list_clinic_setup.py", "show_appointment.py", "inspect_appointments.py"]
SECRETS = ["OPENDENTAL_DEVELOPER_KEY", "OPENDENTAL_CUSTOMER_KEY", "GHL_PRIVATE_TOKEN", "WEBHOOK_SECRET",
           "SMTP_PASSWORD", "ORYX_PASSWORD", "ORYX_USERNAME"]

REQUIREMENTS = "flask>=3.0\nrequests>=2.31\nwaitress>=3.0\ntzdata\ncryptography\npsycopg[binary]\n"
GITIGNORE = ("__pycache__/\n*.pyc\n*.json\n!package.json\n.env\n*.log\nlocal_data/\nclinic_data/\n"
             "# saved data (contact map, appointment map, ...) never goes to GitHub\n")


def strip_secrets(text):
    """Every statement that sets a secret becomes  NAME = os.environ.get("NAME", "") (indented statements too).
    Then every secret VALUE found in those statements is also removed wherever else it appears in the file
    (a comment like  # old token: pit-... , a second copy further down), so no copy of it survives."""
    lines, out, i, values = text.split("\n"), [], 0, set()
    while i < len(lines):
        m = re.match(r"^(\s*)(%s)\s*=" % "|".join(SECRETS), lines[i])
        if not m:
            out.append(lines[i]); i += 1; continue
        stmt = lines[i]
        while stmt.count("(") > stmt.count(")") and i + 1 < len(lines):   # a statement over several lines
            i += 1; stmt += "\n" + lines[i]
        values.update(v for v in re.findall(r"""["']([^"'\n]{8,})["']""", stmt) if v not in SECRETS)
        indent, name = m.group(1), m.group(2)
        out.append(f'{indent}{name} = os.environ.get("{name}", "")   # set on the host, never in the code')
        i += 1
    safe = "\n".join(out)
    for v in sorted(values, key=len, reverse=True):
        safe = safe.replace(v, "<removed>")
    return safe


def leaked(text):
    """Any secret-looking assignment that still holds a literal value."""
    bad = []
    for name in SECRETS:
        for m in re.finditer(r'^\s*%s\s*=\s*(.+)$' % name, text, re.M):
            rhs = m.group(1)
            if re.search(r'os\.environ\.get\("%s", ""\)' % name, rhs):
                continue
            bad.append(name)
    return bad


def main():
    if os.path.exists(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)
    missing = []
    for name in PROGRAM_FILES + OPTIONAL_FILES:
        src = os.path.join(HERE, "config_defaults.py" if name == "config.py" else name)
        if not os.path.exists(src):
            if name in PROGRAM_FILES:
                missing.append(name)
            continue
        if name == "config.py":
            with open(src, encoding="utf-8") as f:
                safe = strip_secrets(f.read())
            if leaked(safe):
                print("STOPPED: config.py still holds a secret for:", ", ".join(leaked(safe)))
                sys.exit(1)
            with open(os.path.join(OUT, name), "w", encoding="utf-8") as f:
                f.write(safe)
        else:
            shutil.copy(src, os.path.join(OUT, name))
    for name in PROGRAM_DIRS:
        src = os.path.join(HERE, name)
        if not os.path.isdir(src):
            missing.append(name + "/")
            continue
        shutil.copytree(src, os.path.join(OUT, name),
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.json", "test_*", ".env", "*.log"))
    with open(os.path.join(OUT, "requirements.txt"), "w") as f:
        f.write(REQUIREMENTS)
    with open(os.path.join(OUT, ".gitignore"), "w") as f:
        f.write(GITIGNORE)
    if missing:
        print("WARNING: these files were not found and are not in deploy/:", ", ".join(missing))
    print(f"\nDone: {OUT}\nPut the CONTENTS of that folder in a PRIVATE GitHub repository.\n")
    print("Environment variables to enter on Render (paste the real values yourself):")
    for name in SECRETS[:4]:
        print(f"  {name} = <your value>")
    print("  PYTHON_VERSION = 3.12.7\n  GHL_TIMEZONE = America/Toronto\n"
          "  DATA_DIR = /var/data         (only if you add a disk; the free plan has none)\n"
          "  any other setting:  CFG_<NAME> = <value>   e.g.  CFG_SCHEDULER_MIN_NOTICE_HOURS = 0")


if __name__ == "__main__":
    main()
