"""One conversation at a time uses the screen.

Whoever runs the first command gets a lease. It lasts while their commands run and a while after the last one; anybody
else is told that the screen is busy, and nothing of theirs is kept to run later. When a lease ends, what its owner had
been told about the screen is forgotten.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import NamedTuple

IDLE_S = 120  # a model may think for a while between two commands
BARRED_S = 60  # a conversation that was stopped must have been quiet for this long before it may begin again
KINDS = {"bar": "the conversation in Wingsuit's bar", "session": "a Freehand conversation",
         "terminal": "a program outside Freehand"}


class Process(NamedTuple):
    pid: int
    born: int  # Windows gives the number of an ended process to a new one


@dataclass(frozen=True)
class Caller:
    id: str
    kind: str = "bar"
    lineage: tuple[Process, ...] = ()  # the process that called, what started it, and so on, as Windows tells it
    trusted: bool = False  # the app itself


class Busy(Exception):
    """Somebody else has the screen."""


class Barred(Exception):
    """The person stopped this conversation."""


@dataclass(eq=False)
class Lease:
    owner: str
    kind: str
    lineage: tuple[Process, ...]
    used: float
    running: int = 0  # commands under way
    over: str = ""  # why it has ended

    def is_of(self, caller: Caller) -> bool:
        """The name of a conversation is only a claim: a process that it shares with the earlier commands proves it."""
        if caller.id != self.owner:
            return False
        if caller.trusted:
            return True
        return bool(caller.lineage) and (not self.lineage or not set(self.lineage).isdisjoint(caller.lineage))


class Leases:
    """The lock is only ever held for a moment, so that Stop never waits."""

    def __init__(self, alive: Callable[[Process], bool], lost: Callable[[str, str], None],
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.alive, self.lost, self.clock = alive, lost, clock
        self._lock = threading.Lock()
        self._lease: Lease | None = None
        self._barred: dict[str, float] = {}  # who was stopped, and when they last tried
        self._frozen = False  # the person paused: that takes as long as they like

    def enter(self, caller: Caller) -> Lease:
        """For one command; `leave` follows. Raises at once when it cannot be."""
        with self._lock:
            now = self.clock()
            self._barred = {who: at for who, at in self._barred.items() if now - at < BARRED_S}
            if caller.id in self._barred and not caller.trusted:
                self._barred[caller.id] = now
                raise Barred(f"The person stopped this conversation. Do nothing more on the screen until they ask you to. "
                             f"If they just did, run no command for {BARRED_S} seconds and then try again.")
            lease = self._current()
            if lease is None:
                if not (caller.trusted or caller.lineage):
                    raise Busy("Windows did not tell which program this command came from, so nothing was done.")
                lease = self._lease = Lease(caller.id, caller.kind, caller.lineage, now)
            elif not lease.is_of(caller):
                raise Busy(self._refusal(lease, caller))
            lease.lineage = lease.lineage or caller.lineage  # the app began it, and this is the first command
            lease.running += 1  # the wait begins when it leaves
            return lease

    def leave(self, lease: Lease) -> None:
        with self._lock:
            lease.running -= 1
            lease.used = self.clock()

    def renew(self, owner: str) -> None:
        """Its model is at work. This does not bring back a lease that has ended."""
        with self._lock:
            if (lease := self._current()) and lease.owner == owner:
                lease.used = self.clock()

    def release(self, owner: str, why: str) -> None:
        """The task is done. A command that is still under way keeps the lease until it is idle."""
        with self._lock:
            if (lease := self._lease) and lease.owner == owner and not lease.running:
                self._end(why)

    def end(self, lease: Lease, why: str) -> None:
        with self._lock:
            if self._lease is lease:
                self._end(why)

    def freeze(self, frozen: bool) -> None:
        with self._lock:
            if self._frozen and not frozen and self._lease:
                self._lease.used = self.clock()
            self._frozen = frozen

    def stop(self) -> None:
        """Also for a conversation that Wingsuit cannot interrupt: that one goes on, but not on the screen."""
        with self._lock:
            self._frozen = False
            if lease := self._lease:
                self._end("The person pressed stop.")
                if lease.kind != "bar":  # the app itself knows when the turn of that one has ended
                    self._barred[lease.owner] = self.clock()

    def pardon(self) -> None:
        with self._lock:
            self._barred.clear()

    def current(self) -> Lease | None:
        with self._lock:
            return self._current()

    def _current(self) -> Lease | None:
        lease = self._lease
        if lease and not lease.running:
            if self.clock() - lease.used > IDLE_S and not self._frozen:
                self._end(f"You did not use the screen for {IDLE_S} seconds.")
            elif lease.lineage and not self.alive(lease.lineage[-1]):
                self._end("The program you ran in before has ended.")
        return self._lease

    def _end(self, why: str) -> None:
        lease, self._lease = self._lease, None
        if lease:
            lease.over = why
            self.lost(lease.owner, why)

    def _refusal(self, lease: Lease, caller: Caller) -> str:
        if lease.owner == caller.id:
            return ("This command says it is from the conversation that uses the screen, but it came from another program, "
                    "so nothing was done. Run `wingsuit` directly, not through a script or another shell.")
        return (f"The screen is busy: {KINDS[lease.kind]} uses it. Nothing was done, and nothing waits to be done later. "
                f"It is free {IDLE_S} seconds after the last command there, or sooner. Try again then, or tell the person: "
                "Stop in Wingsuit's bar ends it.")
