"""Where the time of the latest commands went, in Wingsuit itself. Only durations are kept, and only in memory."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from statistics import median

KEPT = 400
STAGES = {"person": "waiting for the person", "find": "finding what is meant", "hands": "moving, clicking and typing",
          "rest": "waiting until the app had answered", "list": "listing what is there", "read": "reading drawn text",
          "picture": "taking pictures", "other": "everything else"}


class Clock:
    """Each command runs in a thread of its own. A stage inside another one is counted only for itself."""

    def __init__(self, now: Callable[[], float] = time.perf_counter) -> None:
        self.now = now
        self.rows: deque[tuple[str, dict[str, float]]] = deque(maxlen=KEPT)
        self._here = threading.local()

    @contextmanager
    def command(self, name: str) -> Iterator[None]:
        if getattr(self._here, "spent", None) is not None:  # a step of `do` belongs to it
            yield
            return
        self._here.spent, self._here.inner = {}, [0.0]
        try:
            with self.stage("other"):
                yield
        finally:
            self.rows.append((name, self._here.spent))
            self._here.spent = None

    @contextmanager
    def stage(self, name: str) -> Iterator[None]:
        spent = getattr(self._here, "spent", None)
        if spent is None:
            yield
            return
        began = self.now()
        self._here.inner.append(0.0)
        try:
            yield
        finally:
            took, inner = self.now() - began, self._here.inner.pop()
            spent[name] = spent.get(name, 0.0) + took - inner
            self._here.inner[-1] += took

    def table(self) -> str:
        rows = list(self.rows)
        if not rows:
            return "No command has run yet."
        totals = sorted(sum(spent.values()) for _, spent in rows)
        lines = [f"The latest {len(rows)} commands, in milliseconds. The model's own time is not in this.",
                 f"{'a whole command':36} median {median(totals) * 1000:6.0f}   95% within {late(totals) * 1000:6.0f}"]
        for stage, what in STAGES.items():
            took = sorted(spent[stage] for _, spent in rows if stage in spent)
            if took:
                lines.append(f"{what:36} median {median(took) * 1000:6.0f}   95% within {late(took) * 1000:6.0f}   "
                             f"in {len(took)} of them")
        return "\n".join(lines)


def late(took: list[float]) -> float:
    return took[min(len(took) - 1, int(len(took) * 0.95))]
