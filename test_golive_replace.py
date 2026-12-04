"""The go-live state file on Windows (Dec 4, part 37):  python test_golive_replace.py
Found Dec 4 (test_clinic_form.py on Windows): saving golive.json swaps a temporary file in, and Windows refuses the
swap ("Access is denied", PermissionError) while another thread has the file open for reading (the page polls it).
The job's thread died, its "done" was never saved. Now the swap is tried again for a moment; Linux never refuses."""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = tempfile.mkdtemp()
os.environ.update(DATA_ROOT=ROOT, DASHBOARD_DIR=os.path.join(ROOT, "dashboard"))
from dashboard import golive  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


real = os.replace
refusals = {"left": 3}


def windows_replace(src, dst):
    if refusals["left"] > 0:
        refusals["left"] -= 1
        raise PermissionError(5, "Access is denied")
    return real(src, dst)


os.replace = windows_replace
try:
    golive._save("newsmile", job={"state": "done", "code": 0})
    check("refused a few times (a reader had it open): saved anyway", golive.load("newsmile").get("job", {}).get("state")
          == "done" and refusals["left"] == 0)
    refusals["left"] = 10 ** 6
    try:
        golive._save("newsmile", job={"state": "x"})
        ok = False
    except PermissionError:
        ok = True
    check("refused for good: the error is raised (not hidden), the file as it was",
          ok and golive.load("newsmile")["job"]["state"] == "done")
    refusals["left"] = 2
    golive.reset("newsmile") if hasattr(golive, "reset") else None
    check("the other save (reset) is tried again too", refusals["left"] == 0)
finally:
    os.replace = real

if failed:
    print(f"{failed} failed")
    sys.exit(1)
print("\nALL GO-LIVE FILE TESTS PASSED")
