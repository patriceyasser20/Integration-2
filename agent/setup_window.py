"""The installer's window (Dec 22; Patrice: "we need a UI replacing this cmd window"). The installer (installer.py) does the
same work as ever and only asks through a "front": this window, or the plain text one (installer.TextFront) for the tests,
the install on another computer, and "ProfoundAgent.exe install --text".

The installer runs in a thread of its own; everything it says or asks goes through a queue to the window's thread.
Colours are the dashboard's. Tk comes with Python, so nothing more is installed.
"""
import math
import os
import queue
import sys
import threading
import time

INK, MUTED, LINE, PAGE, PANEL = "#13202a", "#5d6b76", "#dbe4ea", "#e9eef2", "#ffffff"
ICE, GREEN, RED, AMBER, HOVER = "#74c2ea", "#2f7d4f", "#c0322b", "#b25e09", "#24384a"
STEPS = [("copy", "Put the program on this computer"), ("data", "Reach Open Dental's data"),
         ("signin", "Sign in to Open Dental"), ("server", "Connect to Profound")]
EDGE, ACCENT = "#a9b8c3", "#1d6fa0"
MARK = {"waiting": ("\u2022", LINE), "working": ("\u2022", ICE), "done": ("\u2713", GREEN), "attention": ("!", RED),
        "skipped": ("\u2013", MUTED)}


def _file(name):
    here = os.path.dirname(os.path.abspath(__file__))
    for d in (getattr(sys, "_MEIPASS", ""), here, os.path.join(here, "..", "dashboard", "static")):
        if d and os.path.exists(os.path.join(d, name)):
            return os.path.join(d, name)
    return ""


class Circle:
    """The loading circle, like Windows' own (Patrice, Dec 30): six dots that chase each other around, slow at the top, quick at
    the bottom, and are gone for a moment after two rounds. Tk draws no smooth dots, so one is worked out here, point by point."""
    DOTS, BEHIND, EVERY = 6, 0.167, 16      # each dot starts 0.167 seconds after the one before it; milliseconds between moves
    #       until (s), angle there, how it gets there (a curve like Windows' own animations use)
    WAY = [(0.0, -110, None), (0.433, 10, (0.13, 0.21, 0.1, 0.7)), (1.2, 93, (0.02, 0.33, 0.38, 0.77)), (1.617, 205, (0.57, 0.17, 0.95, 0.75)),
           (2.017, 357, (0.0, 0.19, 0.07, 0.72)), (2.783, 439, (0.0, 0.0, 0.95, 0.37)), (3.217, 585, (0.0, 0.0, 0.95, 0.37))]
    ROUND = 3.217 + 5 * 0.167 + 0.1

    def __init__(self, tk, parent, size):
        self.size, d = size, max(8, round(size * 0.1))
        self.way = (size - d) / 2.0 - 1
        rgb = lambda c: tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))
        back, lit = rgb(PANEL), rgb(ACCENT)
        self.dot = tk.PhotoImage(width=d, height=d)                # what isn't put stays see-through
        for y in range(d):
            for x in range(d):
                holds = min(1.0, d / 2.0 - math.hypot(x + 0.5 - d / 2.0, y + 0.5 - d / 2.0) + 0.5)
                if holds > 0:
                    self.dot.put("#%02x%02x%02x" % tuple(round(a + (b - a) * holds) for a, b in zip(back, lit)), to=(x, y))
        self.canvas = tk.Canvas(parent, width=size, height=size, bg=PANEL, bd=0, highlightthickness=0)
        self.dots = [self.canvas.create_image(0, 0, image=self.dot, state="hidden") for _ in range(self.DOTS)]
        self.began = time.monotonic()
        self.turn()

    @staticmethod
    def curve(x, x1, y1, x2, y2):
        """How far along (0 to 1) after the part x (0 to 1) of the time."""
        at = lambda t, a, b: 3 * (1 - t) ** 2 * t * a + 3 * (1 - t) * t * t * b + t ** 3
        low, high = 0.0, 1.0
        for _ in range(20):
            t = (low + high) / 2
            low, high = (t, high) if at(t, x1, x2) < x else (low, t)
        return at((low + high) / 2, y1, y2)

    @classmethod
    def angle(cls, n, now):
        """Where dot n is, `now` seconds into a round (degrees, 0 at the top left), or None while it's hidden."""
        t = now - n * cls.BEHIND
        for (t0, a0, _), (t1, a1, how) in zip(cls.WAY, cls.WAY[1:]):
            if t0 <= t < t1:
                return a0 + (a1 - a0) * cls.curve((t - t0) / (t1 - t0), *how) - 6 * n
        return None

    def turn(self):
        if not self.canvas.winfo_exists():
            return
        now, half = (time.monotonic() - self.began) % self.ROUND, self.size / 2.0
        for n, dot in enumerate(self.dots):
            a = self.angle(n, now)
            if a is None:
                self.canvas.itemconfigure(dot, state="hidden")
                continue
            a = math.radians(a - 135)
            self.canvas.coords(dot, half + self.way * math.cos(a), half + self.way * math.sin(a))
            self.canvas.itemconfigure(dot, state="normal")
        self.canvas.after(self.EVERY, self.turn)


class WindowFront:
    """What the installer calls, from its own thread."""
    def __init__(self, window):
        self.w, self.user = window, ""
        self.ending = self.ending_title = ""
        self.undo = lambda: None              # what to do when the window is closed halfway (installer.py)
        window.front = self

    def say(self, line):
        self.w.post("say", line)

    def step(self, name, state, note=""):
        self.w.post("step", name, state, note)

    def about(self, name):
        self.w.post("about", name)

    def tell(self, text):
        self.w.post("tell", text)

    def box(self, text):
        """The place in this window where the Oryx window puts its sign-in (Patrice, Dec 30); "" = done."""
        self.w.post("box", text)

    def _ask(self, kind, *a):
        answer = queue.Queue()
        self.w.post(kind, answer, *a)
        return answer.get()

    def sign_in(self, names, wrong=""):
        """(user, password) of an Open Dental user."""
        got = self._ask("form", {
            "title": "Which Open Dental user should Profound work as?", "wrong": wrong, "button": "Sign in", "choices": list(names),
            "empty": True,
            "text": "Choose one of the users from Open Dental's Setup > Security. This isn't the MySQL user (\u201croot\u201d) of the "
                    "Choose Database window. The password stays encrypted on this computer and is never sent anywhere.",
            "user": "Open Dental user", "default": self.user, "password": "This user's password (leave empty if they have none)"})
        self.user = got[0] if got else ""
        return got

    def database(self, wrong=""):
        """(user, password) of the database's administrator."""
        return self._ask("form", {
            "title": "Open Dental's database password", "wrong": wrong, "button": "Continue", "choices": [],
            "text": "The MySQL password of Open Dental's Choose Database window. Your IT person or Open Dental support has it. "
                    "It's used once, now, and never saved or sent.",
            "user": "Database user", "default": "root", "password": "Database password"})

    def yes(self, title, text, yes, no):
        return self._ask("choice", {"title": title, "text": text, "yes": yes, "no": no})


class Window:
    def __init__(self, work):
        """work(front) runs in its own thread and returns True / False / None like installer.install."""
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        if os.name == "nt":
            import ctypes
            for f in (lambda: ctypes.windll.shcore.SetProcessDpiAwareness(1),
                      lambda: ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Profound.Setup")):
                try:
                    f()
                except Exception:
                    pass
        self.root = r = tk.Tk()
        r.withdraw()
        self.k = max(1.0, r.winfo_fpixels("1i") / 96.0)
        self.font = "Segoe UI" if os.name == "nt" else "DejaVu Sans"
        self.q, self.work, self.result, self.finished, self.lines = queue.Queue(), work, None, False, []
        r.title("Profound setup")
        r.configure(bg=PANEL)
        r.resizable(False, False)
        r.protocol("WM_DELETE_WINDOW", self.closing)
        tile = _file("profound-tile.png")
        if tile:
            self.icon = tk.PhotoImage(file=tile)
            r.iconphoto(True, self.icon)
            self.logo = self.icon.subsample(max(1, round(256 / (44 * self.k))))
        self.build()
        r.update_idletasks()
        w, h = self.px(560), self.px(640)
        r.geometry(f"{w}x{h}+{max(0, (r.winfo_screenwidth() - w) // 2)}+{max(0, (r.winfo_screenheight() - h) // 3)}")
        r.deiconify()

    def px(self, n):
        return int(round(n * self.k))

    def label(self, parent, text, size=10, color=INK, bold=False, wrap=496, bg=PANEL, **kw):
        return self.tk.Label(parent, text=text, bg=bg, fg=color, justify="left", anchor="w", wraplength=self.px(wrap),
                             font=(self.font, size, "bold" if bold else "normal"), **kw)

    def button(self, parent, text, command, main=True):
        tk = self.tk
        box = parent if main else tk.Frame(parent, bg=EDGE, padx=1, pady=1)     # Windows draws no border on a flat button
        b = tk.Button(box, text=text, command=command, relief="flat", bd=0, cursor="hand2", takefocus=1,
                      font=(self.font, 10, "bold" if main else "normal"), padx=self.px(18), pady=self.px(8),
                      bg=INK if main else PANEL, fg="#ffffff" if main else INK, disabledforeground=MUTED,
                      activebackground=HOVER if main else PAGE, activeforeground="#ffffff" if main else INK,
                      highlightthickness=2, highlightbackground=PANEL, highlightcolor=ICE)
        b.bind("<Return>", lambda e: b.invoke())
        if not main:
            b.pack()
            return box
        return b

    def build(self):
        tk, px = self.tk, self.px
        head = tk.Frame(self.root, bg=PANEL)
        head.pack(fill="x", padx=px(32), pady=(px(28), px(20)))
        if getattr(self, "logo", None):
            tk.Label(head, image=self.logo, bg=PANEL).pack(side="left", padx=(0, px(14)))
        words = tk.Frame(head, bg=PANEL)
        words.pack(side="left", fill="x")
        self.title = self.label(words, "Setting up Profound", 16, bold=True, wrap=420)
        self.title.pack(anchor="w")
        self.under = self.label(words, "This connects this computer's Open Dental to Profound.", 10, MUTED, wrap=420)
        self.under.pack(anchor="w")
        steps = tk.Frame(self.root, bg=PANEL)
        steps.pack(fill="x", padx=px(32))
        self.steps, self.rows, self.system = {}, {}, "Open Dental"
        for name, text in STEPS:
            row = tk.Frame(steps, bg=PANEL)
            row.pack(fill="x", pady=px(4))
            mark = tk.Label(row, text="\u2022", bg=PANEL, fg=LINE, width=2, font=(self.font, 13, "bold"))
            mark.pack(side="left")
            line = self.label(row, text, 10, MUTED, wrap=300)
            line.pack(side="left")
            note = self.label(row, "", 9, MUTED, wrap=190)
            note.pack(side="right")
            self.steps[name] = (mark, line, note)
            self.rows[name] = row
        tk.Frame(self.root, bg=LINE, height=1).pack(fill="x", padx=px(32), pady=(px(18), 0))
        self.area = tk.Frame(self.root, bg=PANEL)
        self.area.pack(fill="both", expand=True, padx=px(32), pady=(px(20), px(24)))
        self.quiet("This takes a minute or two. You can keep using the computer.")

    def clear(self):
        for c in self.area.winfo_children():
            c.destroy()

    def quiet(self, text):
        """The setup is working (or waits for something outside this window)."""
        self.clear()
        self.words = self.label(self.area, text, 10, MUTED)
        self.words.pack(anchor="w")
        self.circle()

    def circle(self):
        self.loading = Circle(self.tk, self.area, self.px(130))
        self.loading.canvas.pack(expand=True)

    # ── what the installer sends ──

    def post(self, *what):
        self.q.put(what)

    def pump(self):
        while True:
            try:
                kind, *a = self.q.get_nowait()
            except queue.Empty:
                break
            getattr(self, "on_" + kind)(*a)
        self.root.after(60, self.pump)

    def on_say(self, line):
        self.lines.append(str(line).strip())

    def on_step(self, name, state, note):
        mark, line, n = self.steps[name]
        text, color = MARK[state]
        mark.config(text=text, fg=color)
        line.config(fg=MUTED if state in ("waiting", "skipped") else INK,
                    font=(self.font, 10, "bold" if state == "working" else "normal"))
        n.config(text=note, fg=RED if state == "attention" else MUTED)

    def on_about(self, name):
        self.system = name
        self.under.config(text=f"This connects {name} to Profound." if name == "Oryx" else f"This connects this computer's {name} to Profound.")
        if name == "Oryx":
            self.rows["data"].pack_forget()
            self.steps["signin"][1].config(text="Sign in to Oryx")

    def on_tell(self, text):
        self.quiet(text)
        self.words.config(fg=INK, font=(self.font, 12, "bold"))

    # The Oryx window is another program, with fewer rights than this one: it can't be put inside. This window says where there's
    # room (four numbers Windows keeps with it, inside its frame), and the Oryx window lays itself there and moves along
    # (oryx/ProfoundOryx.cs, Dock). This window never sees what is typed.
    def on_box(self, text):
        if not text:
            self.no_place()
            return self.quiet("Signed in to Oryx. One moment \u2026")
        px = self.px
        self.clear()
        self.area.pack_configure(pady=(px(12), px(16)))
        self.label(self.area, text, 9, MUTED).pack(anchor="w", pady=(0, px(8)))
        self.place = self.tk.Frame(self.area, bg=PANEL, highlightthickness=1, highlightbackground=EDGE)
        self.place.pack(fill="both", expand=True)
        self.label(self.place, "Opening the sign-in \u2026\n\nIf it doesn't show here, it's in the small box at the bottom right of the "
                   "screen.", 9, MUTED, wrap=440).pack(padx=px(14), pady=px(14), anchor="w")
        self.root.update_idletasks()
        self.place.bind("<Configure>", lambda e: self.say_place())
        self.say_place()

    def say_place(self):
        p, r = self.place, self.root
        where = (p.winfo_rootx() - r.winfo_rootx() + 1, p.winfo_rooty() - r.winfo_rooty() + 1, p.winfo_width() - 2, p.winfo_height() - 2)
        if min(where[2:]) > 50:
            self._props(where)

    def no_place(self):
        self._props(None)

    def _props(self, where):
        self.said_place = where                                   # (the tests look at this)
        if os.name != "nt":
            return
        import ctypes
        from ctypes import wintypes as w
        u, h = ctypes.windll.user32, int(self.root.wm_frame(), 16)
        u.SetPropW.argtypes, u.RemovePropW.argtypes = (w.HWND, w.LPCWSTR, w.HANDLE), (w.HWND, w.LPCWSTR)
        for name, n in zip("WHXY" if where is None else "XYHW", where and (where[0], where[1], where[3], where[2]) or (0,) * 4):
            if where is None:
                u.RemovePropW(h, "ProfoundBox" + name)
            else:
                u.SetPropW(h, "ProfoundBox" + name, n)            # the width last: it says that the others are there

    def on_form(self, answer, f):
        tk, px = self.tk, self.px
        self.clear()
        a = self.area
        self.label(a, f["title"], 12, bold=True).pack(anchor="w")
        self.label(a, f["text"], 9, MUTED).pack(anchor="w", pady=(px(4), px(12)))
        self.label(a, f["user"], 9, bold=True).pack(anchor="w")
        user = tk.StringVar(value=f["default"])
        if f["choices"]:
            box = self.ttk.Combobox(a, textvariable=user, values=f["choices"], state="readonly", font=(self.font, 11), height=12)
            box.pack(fill="x", pady=(px(3), px(10)), ipady=px(4))
        else:
            box = tk.Entry(a, textvariable=user, font=(self.font, 11), relief="flat", bd=0, highlightthickness=1,
                           highlightbackground=EDGE, highlightcolor=ACCENT)
            box.pack(fill="x", pady=(px(3), px(10)), ipady=px(5))
        self.label(a, f["password"], 9, bold=True).pack(anchor="w")
        password, shown = tk.StringVar(), tk.BooleanVar(value=False)
        pw = tk.Entry(a, textvariable=password, show="\u2022", font=(self.font, 11), relief="flat", bd=0,
                      highlightthickness=1, highlightbackground=EDGE, highlightcolor=ACCENT)
        pw.pack(fill="x", pady=(px(3), 0), ipady=px(5))
        tk.Checkbutton(a, text="Show password", variable=shown, bg=PANEL, fg=MUTED, activebackground=PANEL, bd=0,
                       selectcolor=PANEL, font=(self.font, 9), highlightthickness=0,
                       command=lambda: pw.config(show="" if shown.get() else "\u2022")).pack(anchor="w", pady=(px(4), 0))
        wrong = self.label(a, f["wrong"], 9, RED)
        wrong.pack(anchor="w", pady=(px(4), px(8)))
        row = tk.Frame(a, bg=PANEL)
        row.pack(fill="x", side="bottom")

        def done(e=None):
            u, p = user.get().strip(), password.get()
            if not u or not p and not f.get("empty"):
                wrong.config(text="Choose the Open Dental user first." if not u and f["choices"]
                             else f"{f['user']} is missing." if not u else f"{f['password']} is missing.")
                return
            if '"' in u + p:
                wrong.config(text='A password with the " sign in it can\'t be used. Change it in Open Dental, then try again.')
                return
            self.quiet("Checking \u2026")
            answer.put((u, p))

        self.button(row, f["button"], done).pack(side="right")
        pw.bind("<Return>", done)
        self.fields = (user, password, done, wrong)      # the tests press the same things
        (pw if user.get() else box).focus_set()
        self.root.lift()

    def on_choice(self, answer, f):
        self.clear()
        a = self.area
        self.label(a, f["title"], 12, bold=True).pack(anchor="w")
        self.label(a, f["text"], 10, MUTED).pack(anchor="w", pady=(self.px(6), 0))
        row = self.tk.Frame(a, bg=PANEL)
        row.pack(fill="x", side="bottom")

        def give(v):
            self.quiet("One moment \u2026")
            answer.put(v)
        main = self.button(row, f["yes"], lambda: give(True))
        main.pack(side="right")
        self.button(row, f["no"], lambda: give(False), main=False).pack(side="left")
        self.choose = give
        main.focus_set()

    def on_end(self, ok, title, text):
        self.finished, self.result = True, ok
        self.no_place()
        self.title.config(text=title)
        self.under.config(text="")
        self.clear()
        self.label(self.area, text, 10, INK if ok else INK).pack(anchor="w")
        b = self.button(self.area, "Close", self.root.destroy)
        b.pack(side="bottom", anchor="e")
        b.focus_set()

    def closing(self):
        if self.finished:
            self.root.destroy()
            return
        from tkinter import messagebox
        if messagebox.askyesno("Profound setup", f"The setup isn't finished, so Profound won't work with {self.system} "
                               "yet. Stop it now?\n\nYou can open it again later."):
            try:
                self.front.undo()
            except Exception:
                pass
            self.root.destroy()
            os._exit(1)

    def run(self):
        def go():
            front = WindowFront(self)
            try:
                ok = self.work(front)
            except Exception as e:
                self.post("end", False, "Something went wrong",
                          f"{type(e).__name__}: {str(e)[:300]}\n\nTell Profound what this says, then close this window.")
                return
            said = [x for x in self.lines_now() if x]
            if ok:
                text = front.ending or "\n".join(said[-2:])
                self.post("end", True, front.ending_title or "Done", text)
            else:
                self.post("end", False, front.ending_title or "Not finished yet", front.ending or "\n".join(said[-4:]))
        threading.Thread(target=go, daemon=True).start()
        self.root.after(60, self.pump)
        self.root.mainloop()
        return self.result

    def lines_now(self):
        """Everything said so far, also what the window's thread hasn't taken from the queue yet."""
        done = threading.Event()
        out = []
        self.post("collect", out, done)
        done.wait(5)
        return out

    def on_collect(self, out, done):
        out.extend(self.lines)
        done.set()
