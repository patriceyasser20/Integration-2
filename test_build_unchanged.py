"""A program whose code didn't change keeps its file (Dec 27): Microsoft Defender showed "Security scan required" at the first
notification of every new version, because each build made a new, never seen ProfoundNotice.exe.  python test_build_unchanged.py"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "agent", "unchanged.py")
failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


tmp = tempfile.mkdtemp()
exe, a, b = (os.path.join(tmp, n) for n in ("P.exe", "a.cs", "b.cs"))


def put(path, data):
    with open(path, "wb") as f:
        f.write(data)


def run(what, *sources):
    return subprocess.run([sys.executable, TOOL, what, exe, *(sources or (a, b))]).returncode


put(a, b"one\r\ntwo\r\n"); put(b, b"three")
check("nothing built yet: build", run("check") == 1)
put(exe, b"MZ first")
check("a file nobody marked: build", run("check") == 1)
check("marked after the build", run("mark") == 0)
check("nothing changed: the file is kept", run("check") == 0)
put(a, b"one\ntwo\n")
check("only the line endings (git): kept", run("check") == 0)
put(a, b"one\ntwo!\n")
check("its code changed: build", run("check") == 1)
put(a, b"one\ntwo\n")
check("another list of files: build", run("check", a) == 1)
put(exe, b"MZ other")
check("the file itself is another one: build", run("check") == 1)
os.remove(exe)
check("the file is gone: build", run("check") == 1)

for name in ("screen", "odbridge"):
    text = open(os.path.join(HERE, "agent", name, "build.cmd"), encoding="utf-8").read()
    look, build, mark = text.index("unchanged.py\" check"), text.index('"%CSC%" /nologo'), text.index("unchanged.py\" mark")
    check(f"{name}: looked at before the build, marked only after it worked", look < build < text.index("Build FAILED") < mark)
screen = open(os.path.join(HERE, "agent", "screen", "build.cmd"), encoding="utf-8").read()
check("an open message isn't closed for nothing", screen.index("unchanged.py\" check") < screen.index("taskkill"))
check("the marks aren't committed", "*.exe.built" in open(os.path.join(HERE, ".gitignore"), encoding="utf-8").read())
print("ALL BUILD CHECKS PASSED" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
