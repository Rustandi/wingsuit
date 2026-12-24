"""Who has the mouse and keyboard, Wingsuit or the person, and what may follow what.

Stop comes before everything. Pause and Take over last until the person ends them; no command and no timer does.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from enum import Enum


class State(Enum):
    READY = "ready"
    RUNNING = "running"
    YIELDING = "yielding"  # the person uses the mouse or keyboard; it goes on by itself when they rest
    REVIEWING = "reviewing"  # a question waits for them
    PAUSED = "paused"  # the task keeps its place, and nothing is pressed
    TAKEN = "taken"  # the person has control: what the task knew of the screen no longer counts
    STOPPED = "stopped"


WORK = {State.RUNNING, State.YIELDING, State.REVIEWING}
HELD = {State.PAUSED, State.TAKEN}
ALLOWED = {
    State.READY: {State.RUNNING, *HELD, State.STOPPED},
    State.RUNNING: {State.READY, State.YIELDING, State.REVIEWING, *HELD, State.STOPPED},
    State.YIELDING: {State.READY, State.RUNNING, *HELD, State.STOPPED},
    State.REVIEWING: {State.READY, State.RUNNING, *HELD, State.STOPPED},
    State.PAUSED: {State.READY, State.TAKEN, State.STOPPED},
    State.TAKEN: {State.READY, State.STOPPED},
    State.STOPPED: {State.READY},
}


@dataclass(frozen=True)
class View:
    state: State
    owner: str  # the kind of conversation that it is about, as in lease.KINDS, or ""
    asked: bool  # the person chose this themselves, and did not only touch the mouse


class Handoff:
    """The lock is only ever held for a moment, so that Stop never waits."""

    def __init__(self) -> None:
        self.halt = threading.Event()  # set for as long as it is stopped
        self.pauses = self.takeovers = 0  # a command compares these with what they were when it began
        self._view = View(State.READY, "", False)
        self._changed = threading.Condition()

    @property
    def view(self) -> View:
        return self._view

    @property
    def state(self) -> State:
        return self._view.state

    @property
    def held(self) -> bool:
        return self.state in HELD

    def _to(self, state: State, owner: str | None = None, asked: bool = False) -> bool:
        """Within the lock."""
        if state not in ALLOWED[self.state]:
            return False
        self._view = View(state, self._view.owner if owner is None else owner, asked)
        self._changed.notify_all()
        return True

    # ---- what commands do; none of it has an effect while the person has said otherwise --------------------------------
    def work(self, state: State, owner: str | None = None) -> bool:
        assert state in WORK
        with self._changed:
            return self._to(state, owner)

    def rest(self) -> None:
        with self._changed:
            if self.state in WORK:
                self._to(State.READY, "")

    # ---- what the person does ------------------------------------------------------------------------------------------
    def pause(self, asked: bool = True) -> bool:
        with self._changed:
            if self.state is State.PAUSED:
                if asked:  # they touched the mouse on the way to the button
                    self._view = View(State.PAUSED, self._view.owner, True)
                return True
            if not self._to(State.PAUSED, asked=asked):
                return False
            self.pauses += 1
            return True

    def take(self) -> bool:
        with self._changed:
            if not self._to(State.TAKEN, asked=True):
                return False
            self.takeovers += 1
            return True

    def give_back(self) -> bool:
        """Resume. False when there is nothing to resume, as for the second of two clicks."""
        with self._changed:
            return self.state in HELD and self._to(State.READY, "")

    def stop(self) -> None:
        self.halt.set()  # before the lock, however short
        with self._changed:
            self._to(State.STOPPED, "")

    def allow(self) -> None:
        with self._changed:
            if self.state is State.STOPPED:
                self._to(State.READY, "")
            self.halt.clear()

    def wait(self, seconds: float) -> None:
        """Until something changes, but no longer than that."""
        with self._changed:
            self._changed.wait(seconds)
