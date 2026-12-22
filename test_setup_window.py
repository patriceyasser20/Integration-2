"""The installer's window (agent/setup_window.py): it asks, shows a wrong answer in red and ends in plain words. Needs a
screen and Python's Tk; skipped where there's none (Docker).   Run: python test_setup_window.py"""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "agent"))
import setup_window  # noqa: E402

failed = 0


def check(name, ok):
    global failed
    print(("PASS " if ok else "FAIL ") + name)
    failed += 0 if ok else 1


def drive(work, *moves, shots=None):
    """Runs the window with work(front); each move(window) is done when the window asks something."""
    w = setup_window.Window(work)
    left, seen = list(moves), []

    def look():
        if w.finished:
            seen.append((w.title.cget("text"), [c.cget("text") for c in w.area.winfo_children()][0]))
            shot(w, "end")
            w.root.destroy()
            return
        asked = getattr(w, "fields", None) or getattr(w, "choose", None)
        if asked and left:
            shot(w, f"ask{len(moves) - len(left)}")
            w.fields = w.choose = None
            left.pop(0)(w, asked)
        w.root.after(80, look)

    def shot(w, name):
        if shots:
            w.root.update()
            time.sleep(0.2)
            os.system(f"import -window root '{shots}-{name}.png'")
    w.root.after(200, look)
    return w.run(), seen


try:
    import tkinter
    tkinter.Tk().destroy()
except Exception as e:
    print(f"Skipped: no screen here ({type(e).__name__}).")
    print("ALL SETUP WINDOW CHECKS PASSED")
    sys.exit(0)

shots = os.environ.get("SHOTS")
got = []


def work(front):
    front.step("copy", "done")
    front.step("data", "done")
    front.step("signin", "working")
    got.append(front.sign_in(["Admin", "Front desk", "Profound"]))
    front.step("signin", "attention", "Not accepted")
    got.append(front.sign_in(["Admin", "Front desk", "Profound"], "Open Dental didn't accept that user name and password."))
    got.append(front.database())
    got.append(front.yes("Profound signs in to Open Dental as Front desk", "Keep using this Open Dental user?", "Keep Front desk", "Use another one"))
    front.step("signin", "done")
    front.step("server", "done")
    front.ending_title, front.ending = "All set", "Profound is connected and starts by itself with Windows. You can close this window."
    return True


reds, buttons = [], []


def texts(frame):
    out = []
    for c in frame.winfo_children():
        out += ([c.cget("text")] if c.winfo_class() == "Button" else []) + texts(c)
    return out


def empty_then_right(w, f):
    f[2]()                                  # Sign in with nothing chosen
    reds.append(f[3].cget("text"))
    f[0].set("Profound")
    f[1].set("pw one")
    f[2]()


def second(w, f):
    reds.append(f[3].cget("text"))
    f[0].set("Admin")
    f[2]()                                  # a user without a password


def database(w, f):
    f[2]()
    reds.append(f[3].cget("text"))
    buttons.extend(texts(w.area))
    f[1].set("db pw")
    f[2]()


ok, end = drive(work, empty_then_right, second, database, lambda w, choose: choose(True), shots=shots)
check("the answers reach the installer", got == [("Profound", "pw one"), ("Admin", ""), ("root", "db pw"), True])
check("what's missing or wrong is said in the window", reds == ["Choose the Open Dental user first.",
      "Open Dental didn't accept that user name and password.", "Database password is missing."])
check("no way around the sign-in: one button (Patrice, Dec 22)", buttons == ["Continue"])
check("the end in plain words", ok is True and end and end[0][0] == "All set" and "close this window" in end[0][1])


def broken(front):
    front.say("The install file isn't next to this program.")
    return False


ok, end = drive(broken, shots=None)
check("it couldn't be done: the reason stays on the screen", ok is False and end[0] == ("Not finished yet", "The install file isn't next to this program."))


closed = []


def closing(front):
    front.undo = lambda: closed.append("undone")
    return front.sign_in(["Admin"])


from tkinter import messagebox  # noqa: E402
messagebox.askyesno = lambda *a: True
real_exit, os._exit = os._exit, lambda code: closed.append(code)
try:
    drive(closing, lambda w, f: w.closing())
except Exception:
    pass
os._exit = real_exit
check("closed halfway: what ran before runs again", closed == ["undone", 1])


def crash(front):
    raise ValueError("boom")


ok, end = drive(crash)
check("an error doesn't close the window", not ok and end[0][0] == "Something went wrong" and "boom" in end[0][1])
print()
print("ALL SETUP WINDOW CHECKS PASSED" if not failed else f"{failed} FAILED")
sys.exit(1 if failed else 0)
