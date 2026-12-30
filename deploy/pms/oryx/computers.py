"""Several computers at one Oryx clinic (Patrice, Dec 30). Every computer has the Profound program and its own Oryx sign-in; ONE is in
charge and answers the server's questions, the others are idle.

    * It stays in charge as long as it's heard from and signed in to Oryx, whoever else is there.
    * Something happens to it (off, no internet, asleep, signed out of Oryx or of Windows): the next one that is ready takes over.
    * It comes back: it's idle. No going back and forth.
    * Nobody is ready: a computer that is on keeps it, so the clinic hears what is wrong.
One name is one computer: an older entry of it that is silent leaves the list.
Kept in oryx_computers.json in the clinic's folder (names and times only), so a restart of the server changes nothing.
Open Dental has one computer, the one with its database: none of this is used there (pms/opendental/relay.py).
"""
import json
import os
import threading
import time

FILE = "oryx_computers.json"
CALLS = 5                      # the one in charge calls the server every 5 seconds, the idle ones every 20
MISSING = 15                   # seconds the one in charge isn't heard from: something happened to it, the next one takes over
AWAY = 45                      # the same for an idle one; also what the one in charge gets to call after a server restart
MONTH = 30 * 86400             # not heard from for so long: no longer one of the clinic's computers


class Computers:
    def __init__(self, path=FILE, now=time.time):
        self.path, self.now, self.away, self.missing = path, now, AWAY, MISSING
        self.since = 0.0       # when the one in charge took over
        self.lock = threading.RLock()
        self.began = now()
        self.all = {}          # id -> {"name", "version", "last", "oryx", "heard"}, in the order they came
        self.charge = ""
        self.saved = 0.0
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            for k, v in d["all"].items():
                self.all[str(k)] = {"name": str(v.get("name") or ""), "version": str(v.get("version") or ""), "last": float(v.get("last") or 0),
                                    "oryx": "", "heard": False}
            self.charge = str(d.get("charge") or "") if d.get("charge") in self.all else ""
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.all, self.charge = {}, ""

    def seen(self, who, name="", version="", oryx=""):
        """A computer called. True when it wasn't there before."""
        who = str(who or "")[:120]
        with self.lock:
            c = self.all.get(who)
            back = c is None or not self._on(c)
            if c is None:
                c = self.all[who] = {"name": "", "version": "", "last": 0.0, "oryx": "", "heard": True}
            c.update(last=self.now(), heard=True, name=str(name or c["name"])[:80], version=str(version or c["version"])[:40], oryx=str(oryx or "")[:20])
            # The same computer under an older number (its setup calls with a number of its own, and a new installation gets a
            # new one): once that one is silent it's no second computer. The one in charge goes only after turn() passed it on.
            old = [i for i, o in self.all.items() if i not in (who, self.charge) and o["name"] and o["name"] == c["name"] and not self._on(o)]
            for i in old:
                self.all.pop(i)
            if back or old or self.now() - self.saved > 600:
                self._save()
            return back

    def _on(self, c):
        if c is self.all.get(self.charge):
            return c["heard"] and self.now() - max(c["last"], self.since) < self.missing
        return c["heard"] and self.now() - c["last"] < self.away

    def _ready(self, c):
        return self._on(c) and c["oryx"] in ("in", "")          # "": a program that doesn't say

    def turn(self):
        """The computer in charge now ("" when there never was one)."""
        with self.lock:
            has = self.all.get(self.charge)
            if has and (self._ready(has) or not has["heard"] and self.now() - self.began < self.away):
                return self.charge                             # after a server restart it gets a moment to call
            ids = list(self.all)
            at = ids.index(self.charge) + 1 if has else 0
            line = ids[at:] + ids[:at]                         # the next one first
            pick = next((i for i in line if self._ready(self.all[i])), "")
            if not pick and not (has and self._on(has)):
                pick = next((i for i in line if self._on(self.all[i])), "")
            if pick and pick != self.charge:
                self.charge, self.since = pick, self.now()
                self._save()
            return self.charge

    def rows(self):
        with self.lock:
            return [{"name": c["name"], "version": c["version"], "last_seen": c["last"] or None, "on": self._on(c), "oryx": c["oryx"] if self._on(c) else "",
                     "charge": i == self.charge} for i, c in self.all.items() if self.now() - c["last"] < MONTH]

    def _save(self):
        self.saved = self.now()
        self.all = {i: c for i, c in self.all.items() if self.now() - c["last"] < MONTH or i == self.charge}
        try:
            with open(self.path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"charge": self.charge, "all": {i: {k: c[k] for k in ("name", "version", "last")} for i, c in self.all.items()}}, f)
            os.replace(self.path + ".tmp", self.path)
        except OSError:
            pass
