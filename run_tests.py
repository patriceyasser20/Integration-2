"""Runs every test and prints one summary. Run it before every deploy:

    python run_tests.py                 every test_*.py in this folder
    python run_tests.py scheduler       only the tests with "scheduler" in their name

Each test runs in its own Python (they set settings for themselves and must not affect each other), one after the
other. A passing test is one line; a failing one also shows the end of its output, so you see the error. The full
output of every test is kept in test_logs/ (not in git).

Only files named test_*.py are run: a one-off script that changes real accounts (date_added_probe.py) never is.
Exit code 0 = everything passed, 1 = something failed.
"""
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))

# A failure that is known and harmless where it happens: listed apart, it doesn't fail the run. Only on that platform:
# on Linux (Render) test_launcher must pass like any other test.
KNOWN = {
    "test_launcher.py": ("nt", "Windows-only: the test reads the server's output too early on Windows; "
                               "it passes on Linux, which is what Render runs"),
}
TAIL = 15   # lines of a failing test's output shown


def arg(name, default):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv and sys.argv.index(name) + 1 < len(sys.argv) else default


def main():
    try:   # a test's error text may hold characters a Windows console can't show: never let that stop the summary
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    folder = os.path.abspath(arg("--dir", HERE))
    timeout = float(arg("--timeout", 300))
    platform = os.environ.get("RUN_TESTS_PLATFORM") or os.name
    skip = {sys.argv[i + 1] for i, a in enumerate(sys.argv[:-1]) if a in ("--dir", "--timeout")}
    words = [a for a in sys.argv[1:] if not a.startswith("--") and a not in skip]
    tests = sorted(f for f in os.listdir(folder) if f.startswith("test_") and f.endswith(".py"))
    if words:
        tests = [t for t in tests if any(w.lower() in t.lower() for w in words)]
    if not tests:
        print(f"No test matches {' '.join(words)!r}." if words else f"No test_*.py in {folder}.")
        return 1
    logs = os.path.join(folder, "test_logs")
    os.makedirs(logs, exist_ok=True)
    passed, failed, known = [], [], []
    started = time.time()
    width = max(len(t) for t in tests)
    for t in tests:
        s = time.time()
        try:
            r = subprocess.run([sys.executable, t], cwd=folder, capture_output=True, text=True, timeout=timeout,
                               env=dict(os.environ, PYTHONIOENCODING="utf-8"), encoding="utf-8", errors="replace")
            out, state = (r.stdout or "") + (r.stderr or ""), "PASS" if r.returncode == 0 else "FAIL"
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or "") if isinstance(e.stdout, str) else (e.stdout or b"").decode("utf-8", "replace")
            state = "TIMEOUT"
        took = time.time() - s
        with open(os.path.join(logs, t[:-3] + ".log"), "w", encoding="utf-8") as f:
            f.write(out)
        if state != "PASS" and KNOWN.get(t, ("",))[0] == platform:
            known.append(t)
            print(f"  KNOWN    {t:<{width}}  {took:5.1f} s   {KNOWN[t][1]}", flush=True)
            continue
        print(f"  {state:<8} {t:<{width}}  {took:5.1f} s", flush=True)
        if state == "PASS":
            passed.append(t)
            continue
        failed.append(t)
        tail = out.rstrip().splitlines()[-TAIL:]
        if state == "TIMEOUT":
            tail.append(f"(stopped after {timeout:g} s)")
        print("\n".join("      | " + line for line in tail), flush=True)
    summary = f"{len(passed)} passed, {len(failed)} failed"
    if known:
        summary += f", {len(known)} known Windows-only"
    print(f"\n{summary}  ({time.time() - started:.0f} s; full output in {os.path.relpath(logs)})")
    if failed:
        print("FAILED: " + ", ".join(failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
