"""A lock that is first come, first served (and, like threading.RLock, may be taken again by the thread that has it).

Dec 23: the start-up check of every appointment takes handlers.LOCK once per appointment. Python's own lock isn't fair: the
check let go and had it back before a waiting online booking got its turn, so the booking waited until the WHOLE check was
done (about half a minute). Now it goes in after the one appointment being checked.
"""
import threading
from collections import deque


class FairRLock:
    def __init__(self):
        self._own = threading.Lock()        # guards the fields below; held for a moment only
        self._owner, self._depth, self._waiting = None, 0, deque()

    def acquire(self):
        me = threading.get_ident()
        with self._own:
            if self._owner == me:
                self._depth += 1
                return True
            if self._owner is None:         # (nobody can be waiting then: release hands it straight to the next one)
                self._owner, self._depth = me, 1
                return True
            turn = threading.Event()
            self._waiting.append((me, turn))
        turn.wait()
        return True

    def release(self):
        with self._own:
            if self._owner != threading.get_ident():
                raise RuntimeError("cannot release a lock another thread has")
            self._depth -= 1
            if self._depth:
                return
            if self._waiting:
                self._owner, turn = self._waiting.popleft()
                self._depth = 1
                turn.set()
            else:
                self._owner = None

    __enter__ = acquire

    def __exit__(self, *_):
        self.release()
