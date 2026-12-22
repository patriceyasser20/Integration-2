"""The clinics' guide (How to install.pdf) says what the setup window really says:  python test_install_guide.py
Its text is docs/install-guide/guide.html (make.py there makes the PDF). A message or button changed in the program and not
in the guide fails here."""
import html
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))


def read(*p):
    with open(os.path.join(HERE, *p), encoding="utf-8") as f:
        return f.read()


g = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", read("docs", "install-guide", "guide.html").split("</style>")[1])))
program = read("agent", "installer.py") + read("agent", "setup_window.py")
flat = program.replace("\\'", "'")
for words in ("Open this on ", "The install file isn't next to this program.", "Windows didn't give administrator rights.",
              "That password didn't work.", "Open Dental didn't accept that user name and password.", "Almost done", "All set",
              "The install file looks damaged", "Profound's server refused this install file",
              "Installed, but it hasn't reached Profound's server yet.", "Extract All"):
    assert words in g, f"not in the guide: {words}"
    assert words in flat, f"the program doesn't say this any more, but the guide does: {words}"
    print("ok  both say:", words)
for button in ("Continue", "Sign in", "Close"):
    assert f'"{button}"' in program and button in g, button
for old in ("API Service", "black window", "to skip", "Press Enter", "Answer Y"):
    assert old not in g, f"no longer true: {old}"
pdf = os.path.join(HERE, "dashboard", "files", "How to install.pdf")
assert open(pdf, "rb").read(5) == b"%PDF-"
print("\nALL INSTALL GUIDE TESTS PASSED")
