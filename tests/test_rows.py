"""That a number never goes over to another row, on many made-up lists that lose, gain and scroll rows."""

from __future__ import annotations

import os
import random
from collections import Counter

import pytest

from wingsuit import sight
from wingsuit.ocr import Label
from wingsuit.win32 import Rect

WINDOW = Rect(0, 0, 1920, 1080)
ROUNDS = int(os.environ.get("WINGSUIT_ROUNDS", "150"))
NAMES = ("Camera A", "Camera B", "Track 1", "Track 10", "Track l1", "IMG_1000", "IMG_1010", "alice", "bob", "bobby", "-10.00",
         "+10.00", "1000", "1.5x", "15x", "Intro.mov", "Intro.mp4", "v1", "v2", "C", "C#")


class List:
    """Rows with a button each: one or two lines of text, columns, and names that are easily confused."""

    def __init__(self, r: random.Random) -> None:
        self.r = r
        self.gap, self.top, self.lines = r.choice((20, 24, 32, 48, 96, 150)), r.randrange(60, 200), r.choice((1, 1, 2, 3))
        if self.lines * 14 > self.gap:
            self.lines = 1
        self.name_x, self.button_x = r.randrange(20, 300), r.choice((400, 700, 1300, 1800))
        self.columns = r.sample((450, 560, 840, 1000, 1150), r.randrange(3))
        self.shows = r.randrange(3, 9)
        self.few = r.random() < 0.3  # many rows that say nearly the same
        self.ids = iter(range(10_000))
        self.rows = [self.row() for _ in range(r.randrange(2, 14))]
        self.first = 0

    def row(self) -> tuple[int, tuple[str, ...]]:
        r = self.r
        texts = [r.choice(NAMES) if self.few else f"{r.choice(NAMES)} {r.randrange(200)}",
                 *(r.choice(("2 KB", "12 KB", "today", "00:01:10:00", "00:01:20:00", "45%", "")) for _ in self.columns),
                 *(r.choice(("from bob", "from alice", "ready", "-3 dB")) for _ in range(self.lines - 1))]
        return next(self.ids), tuple(texts)

    def change(self) -> None:
        r = self.r
        for _ in range(r.randrange(1, 3)):
            what = r.choice(("remove", "insert", "scroll", "replace", "nothing"))
            at = r.randrange(len(self.rows)) if self.rows else 0
            if what == "remove" and self.rows:
                del self.rows[at]
            elif what == "insert":
                self.rows.insert(at, self.row())
            elif what == "replace" and self.rows:
                self.rows[at] = self.row()
            elif what == "scroll":
                self.first = r.randrange(max(1, len(self.rows) - 1))

    def drawn(self) -> tuple[list[Label], dict[tuple[int, int], tuple[int, tuple[str, ...]]]]:
        """What can be read now, and whose button is where."""
        labels, buttons = [Label("Name", Rect(self.name_x, self.top - 40, 50, 12)), Label("Size", Rect(900, 30, 40, 12))], {}
        for n, (row, texts) in enumerate(self.rows[self.first:self.first + self.shows]):
            y = self.top + n * self.gap
            middle = Rect(self.button_x, y, 50, 12)
            labels.append(Label("Delete", middle))
            buttons[middle.center] = row, texts
            name, *rest = texts
            step = 14
            labels.append(Label(name, Rect(self.name_x, y - step * (self.lines - 1) // 2, 9 * len(name), 12)))
            for x, text in zip(self.columns, rest, strict=False):
                labels += [Label(text, Rect(x, y, 9 * len(text), 12))] if text else []
            for k, text in enumerate(rest[len(self.columns):], 1):
                labels.append(Label(text, Rect(self.name_x, y - step * (self.lines - 1) // 2 + step * k, 9 * len(text), 12)))
        return labels, buttons


def find(c, labels: list[Label]) -> Rect | None:
    """As the engine does it: a small part around it first, then the whole window."""
    (x, y), (left, up, right, down) = c.rect.center, c.row.cell
    part = Rect(x - left - 60, y - up - 12, left + right + 120, up + down + 24)
    small = [(label.text, label.rect) for label in labels if label.rect.meet(part) == label.rect]
    return ((None if c.row.crowd else sight.again(c, small))
            or sight.again(c, [(label.text, label.rect) for label in labels], whole=True))


def telling(texts: tuple[str, ...], times: bool) -> tuple[str, ...]:
    """What of a row can tell it from another: not how far something is. When there is only one time in the whole list, it
    could as well be a clock that runs, so that one does not tell either."""
    return tuple(sight.same(sight.RUNS.sub("~", text if times else sight.TIME.sub("~:", text))) for text in texts)


@pytest.mark.parametrize("part", range(4))
def test_a_number_never_goes_over_to_another_row(part):
    outcomes: Counter[str] = Counter()
    for seed in range(part * ROUNDS, (part + 1) * ROUNDS):
        table = List(random.Random(seed))
        labels, buttons = table.drawn()
        listed = [c for c in sight.controls(labels, WINDOW, 7) if c.name == "Delete"]
        assert len({c.key for c in listed}) == len(listed) == len(buttons)
        assert [find(c, labels) for c in listed] == [c.rect for c in listed]  # nothing has changed, so nothing is refused
        table.change()
        labels, now = table.drawn()
        for c in listed:
            meant, rect = buttons[c.rect.center], find(c, labels)
            if rect is None:
                outcomes["refused, though it was there"] += meant in now.values()
                continue
            got = now[rect.center]
            alone = len(buttons) == len(now) == 1  # the only one there was, and the only one there is
            if got[0] != meant[0] and not alone and telling(got[1], c.row.times) != telling(meant[1], c.row.times):
                raise AssertionError(f"seed {seed}: {c.name} of {meant} went to {got}, known by {c.row}")
            outcomes["found"] += 1
    assert outcomes["found"] > 5 * outcomes["refused, though it was there"], outcomes
