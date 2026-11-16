"""Tests for win_dates_job.py (when it runs, and what it runs). No GHL, no clinic."""
import os
import sys
import tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(tempfile.mkdtemp())
import win_dates_job as j

assert j.what_to_run({}, "2026-11-17") == "all"                                   # never ran: everything
assert j.what_to_run({"last_run": "2026-11-17"}, "2026-11-17") is None             # once a night
assert j.what_to_run({"last_run": "2026-11-17", "last_full": "2026-11-17"}, "2026-11-18") == "new"
assert j.what_to_run({"last_run": "2026-12-16", "last_full": "2026-11-17"}, "2026-12-17") == "all"   # 30 days on
assert j.what_to_run({"last_full": "nonsense"}, "2026-11-18") == "all"
c = j.command("welland", "2026-11-03", "new")
assert c[1].endswith("win_dates.py") and c[2:] == ["welland", "--start", "2026-11-03", "--save"]
assert j.command("welland", "2026-11-03", "all")[-1] == "--all"
j._save({"last_run": "2026-11-17"}); assert j._load() == {"last_run": "2026-11-17"}
j.config.INTEGRATION_START = ""
assert j.start() is None and j.run_once("new") is False                           # no start date: off
print("ALL WIN DATES JOB TESTS PASSED")
