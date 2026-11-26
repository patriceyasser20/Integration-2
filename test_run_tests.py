"""Offline check of run_tests.py, the one command that runs every test.  Run: python test_run_tests.py

It runs run_tests.py on a made-up folder of tests (never on the real ones, so it can't call itself):
1. every test_*.py is run, each in its own Python; one line each and a summary; exit code 1 when one fails
2. a failing test shows the end of its output (the error), a test that hangs is stopped (TIMEOUT)
3. a file NOT named test_ is never run (live scripts like date_added_probe.py touch real accounts)
4. a known, harmless failure (test_launcher on Windows) is listed apart and doesn't fail the run
5. a word after the command runs only the tests with that word in their name
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
work = tempfile.mkdtemp()
files = {
    "test_good.py": 'print("all fine")\nprint("\\nGOOD TESTS PASSED")\n',
    "test_bad.py": 'print("step 1")\nassert 1 == 2, "the bad thing happened"\n',
    "test_slow.py": "import time\ntime.sleep(30)\n",
    "test_launcher.py": 'raise AssertionError("output cut short")\n',
    "probe_live.py": 'open("RAN_LIVE_SCRIPT", "w").write("oops")\n',
}
for name, body in files.items():
    with open(os.path.join(work, name), "w") as f:
        f.write(body)


def run(*args, platform=None):
    env = dict(os.environ)
    if platform:
        env["RUN_TESTS_PLATFORM"] = platform   # pretend to be Windows ("nt") or Linux ("posix")
    r = subprocess.run([sys.executable, os.path.join(HERE, "run_tests.py"), "--dir", work, "--timeout", "2", *args],
                       capture_output=True, text=True, env=env, timeout=120)
    return r.returncode, r.stdout + r.stderr


print("--- 1. every test is run, one line each and a summary; a failure fails the run")
code, out = run(platform="posix")
assert code == 1, out
lines = out.splitlines()
for name, word in (("test_good.py", "PASS"), ("test_bad.py", "FAIL"), ("test_slow.py", "TIMEOUT"),
                   ("test_launcher.py", "FAIL")):
    assert any(name in l and word in l for l in lines), (name, word, out)
assert "1 passed, 3 failed" in out, out

print("--- 2. a failing test shows its error, a hanging one is stopped")
assert "the bad thing happened" in out, out
assert "all fine" not in out, "a passing test's output stays quiet"

print("--- 3. a file not named test_ is never run")
assert not os.path.exists(os.path.join(work, "RAN_LIVE_SCRIPT")) and "probe_live" not in out

print("--- 4. on Windows, test_launcher's known failure is listed apart and doesn't fail the run")
os.remove(os.path.join(work, "test_bad.py")); os.remove(os.path.join(work, "test_slow.py"))
code, out = run(platform="nt")
assert code == 0, out
assert any("test_launcher.py" in l and "KNOWN" in l for l in out.splitlines()), out
assert "1 passed, 0 failed, 1 known Windows-only" in out, out
code, out = run(platform="posix")
assert code == 1 and "1 passed, 1 failed" in out, "on Linux (Render) it must pass: a failure counts"

print("--- 5. a word after the command runs only the matching tests")
code, out = run("good", platform="posix")
assert code == 0 and "test_good.py" in out and "test_launcher.py" not in out and "1 passed, 0 failed" in out, out
code, out = run("nothing_like_this", platform="posix")
assert code == 1 and "no test matches" in out.lower(), out

print("\nRUN_TESTS TESTS PASSED")
