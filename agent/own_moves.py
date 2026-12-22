"""The program's own moves (Dec 22): Open Dental moves an appointment by way of its Unscheduled List, and for the server
an appointment on that list is a cancelled one. So while the program moves an appointment:

  - the change watcher keeps quiet about it, and tells the server once when the move is finished
  - the server's reads show it as it was before the move (status, time, chair, confirmation)

A move that stopped halfway (the appointment is still on the Unscheduled List) is "stuck": still not told as a
cancellation, but reported to the server, which shows it on the dashboard's Problems screen. It ends when the clinic puts
the appointment back on the schedule, breaks it or deletes it: whatever they did is then told as usual.

Kept in a file, written before the move starts, so a power cut in the middle is found at the next start. The file holds
appointment numbers, times and chairs only, never a name or a note.
"""
import json
import os
import threading

FILE = "own_moves.json"
AS_IT_WAS = ("AptStatus", "AptDateTime", "Op", "Confirmed", "confirmed", "UnschedStatus", "unschedStatus")


class OwnMoves:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.live = set()                    # moves running in this program right now
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            self.moves = {int(k): v for k, v in data["moves"].items()}
            self.fixed = [int(n) for n in data["fixed"]]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.moves, self.fixed = {}, []  # fixed: reported as stuck, now over, the server not told yet

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"moves": self.moves, "fixed": self.fixed}, f)
        os.replace(tmp, self.path)

    def begin(self, apt, row, to):
        """Before the first click. Raises when it can't be written down: then the move must not start."""
        with self.lock:
            if apt in self.live:
                raise RuntimeError(f"appointment {apt} is already being moved")
            old = self.moves.get(apt)
            # A stuck one tried again keeps how it was before the first try.
            self.moves[apt] = dict(old, to=str(to or "")) if old else {
                "was": {k: row[k] for k in AS_IT_WAS if k in row}, "to": str(to or ""), "pat": row.get("PatNum"),
                "stuck": False, "told": False}
            try:
                self._save()
            except OSError:
                if old:
                    self.moves[apt] = old
                else:
                    del self.moves[apt]
                raise
            self.live.add(apt)

    def ended(self, apt):
        with self.lock:
            self.live.discard(apt)

    def held(self, apt):
        with self.lock:
            return apt in self.moves

    def to_check(self):
        """Moves no longer running whose appointment must be looked at."""
        with self.lock:
            return sorted(set(self.moves) - self.live)

    def stuck(self, apt):
        with self.lock:
            if not self.moves[apt]["stuck"]:
                self.moves[apt]["stuck"] = True
                self._save()

    def release(self, apt):
        with self.lock:
            m = self.moves.pop(apt, None)
            if m and m["told"]:
                self.fixed.append(apt)
            self._save()

    def untold(self):
        """What the server must still hear: (state, appointment, the move)."""
        with self.lock:
            return ([("done", n, {}) for n in self.fixed]
                    + [("stuck", n, dict(m)) for n, m in self.moves.items() if m["stuck"] and not m["told"]])

    def told(self, state, apt):
        with self.lock:
            if state == "done":
                self.fixed.remove(apt)
            elif apt in self.moves:
                self.moves[apt]["told"] = True
            self._save()

    def as_it_was(self, data):
        """An answer to a read (one appointment or a list) with the held appointments as they were."""
        with self.lock:
            if not self.moves:
                return data
            for row in data if isinstance(data, list) else [data]:
                m = self.moves.get(row.get("AptNum")) if isinstance(row, dict) else None
                # Once the program has let go, only the Unscheduled List is hidden: what the clinic does is real.
                if m and (row.get("AptNum") in self.live or row.get("AptStatus") == "UnschedList"):
                    row.update({k: v for k, v in m["was"].items() if k in row})
            return data
