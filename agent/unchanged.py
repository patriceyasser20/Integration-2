"""For the build: is a program still the one built from this very code? Then it isn't built again (Dec 27).

Windows' C# compiler never makes the same file twice, and Microsoft Defender scans every file it hasn't seen before ("Security
scan required"): a new version of the clinic's program brought a "new" notification card each time, with the same code in it.

    python unchanged.py check <program> <source files>     exit code 0: unchanged, keep it; 1: build it
    python unchanged.py mark  <program> <source files>     after a build that worked (writes <program>.built)
"""
import hashlib
import os
import sys


def fingerprint(program, sources):
    h = hashlib.sha256()
    for path in [program, *sorted(sources, key=os.path.basename)]:
        with open(path, "rb") as f:
            data = f.read()
        if path != program and not path.lower().endswith((".png", ".ico")):
            data = data.replace(b"\r\n", b"\n")               # git may change the line endings
        h.update(os.path.basename(path).encode() + b"\0" + hashlib.sha256(data).digest())
    return h.hexdigest()


def main(args):
    what, program, sources = args[0], args[1], args[2:]
    try:
        now = fingerprint(program, sources)
        if what == "mark":
            with open(program + ".built", "w", encoding="ascii") as f:
                f.write(now)
            return 0
        with open(program + ".built", encoding="ascii") as f:
            return 0 if f.read().strip() == now else 1
    except OSError:
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
