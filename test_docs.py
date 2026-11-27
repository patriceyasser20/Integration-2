"""docs/how-it-works.md must stay true: every file it names must exist in the project.

    python test_docs.py

A file named in the doc is any `name.py`, `name.js`, `name.md` (or a path like `pms/oryx/sync.py`) written
between backticks. Files that live only on a clinic's disk or only on your computer (the .json files,
config.py) are not checked, because they are not in git on purpose.
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DOC = os.path.join(HERE, "docs", "how-it-works.md")
NAMED = re.compile(r"`([A-Za-z0-9_./<>-]+\.(?:py|js|md))`")
NOT_IN_GIT = {"config.py", "CLAUDE.md"}   # your own files on your computer, never committed


def named_files(text):
    out = set()
    for name in NAMED.findall(text):
        if "<" in name or name in NOT_IN_GIT:
            continue
        out.add(name)
    return out


def main():
    failed = 0
    if not os.path.exists(DOC):
        print("FAIL: docs/how-it-works.md is missing")
        return 1
    text = open(DOC, encoding="utf-8").read()
    names = named_files(text)
    if len(names) < 20:
        print(f"FAIL: the doc names only {len(names)} files; expected the file map (20 or more)")
        failed += 1
    for name in sorted(names):
        if not os.path.exists(os.path.join(HERE, name)):
            print(f"FAIL: the doc names `{name}`, which does not exist")
            failed += 1
    if failed:
        print(f"{failed} failed")
        return 1
    print(f"OK: all {len(names)} files named in docs/how-it-works.md exist")
    return 0


if __name__ == "__main__":
    sys.exit(main())
