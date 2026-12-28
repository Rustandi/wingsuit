"""What an app only draws, by name. Video editors, 3D programs, games and remote desktops tell Windows little about their
controls, so their text is read from the picture and listed with the controls, to be clicked and waited for like them.

It is what a reader made of some pixels: it can be misread, and it says nothing about whether a click there does anything.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from itertools import pairwise
from typing import Protocol

import numpy as np

from wingsuit.uia import Control, shorten
from wingsuit.win32 import Rect

DRAWN = "drawn"  # the role of these
SAYS_LITTLE = 5  # an app with fewer named controls than this draws the rest itself
LARGE = 250_000  # square pixels: a question with two buttons has few controls as well, and that is all there is
TITLE_BAR = 48
NEAR = 6
COLUMN = 150  # pixels: those that say the same and are no further to the side than this stand above each other
# How far around it something is known by, at the most. To the sides that is all there is: the name in a list is often far
# from its button, and what is near it, such as `2 KB`, can be the same in the next row.
FAR_X, FAR_Y, ALONE_Y = 100_000, 120, 30
MANY = 300  # alike: too many to tell apart, such as the zeros in a sheet
TIME = re.compile(r"\d{1,2}(?:[:;]\d{2}){1,3}")
READ_TIME = re.compile(TIME.pattern.replace(r"\d", "[0-9ol]"))  # the same in what same() has made of it
RUNS = re.compile(r"\d{1,3}(?:[.,]\d+)?\s?%|\d+(?:[.,]\d+)?\s?(?:[kmgt]?i?b/s|fps)\b", re.IGNORECASE)  # never known by


class Label(Protocol):
    @property
    def text(self) -> str: ...
    @property
    def rect(self) -> Rect: ...


def inside(window: Rect) -> Rect:
    """A window without its title bar and its edges, by which it is moved and resized."""
    return Rect(window.x + 8, window.y + TITLE_BAR, max(0, window.w - 16), max(0, window.h - TITLE_BAR - 8))


def is_drawn(c: Control | None) -> bool:
    return c is not None and c.role == DRAWN


def says_little(found: Iterable[Control], window: Rect) -> bool:
    """Whether the app has hardly told what is in this window. The buttons of the title bar do not count. A small window
    may have two or three controls and no more; one that names none at all, such as an error message, is always read."""
    named = sum(1 for c in found if c.name and c.rect.y >= window.y + TITLE_BAR)
    return not named or (named < SAYS_LITTLE and window.w * window.h > LARGE)


def bare(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


@lru_cache(4096)
def same(text: str) -> str:
    """For comparing two readings: the letters that a reader takes for each other are made the same, as `OK` is often read as
    `0K`. Signs count: `+10` is not `-10`, and `1.5` is not `15`."""
    text = re.sub(r"[\u2010-\u2015\u2212]", "-", " ".join(text.casefold().split())).rstrip(" .,:;\u2026")
    return text.translate({ord("0"): "o", ord("1"): "l", ord("i"): "l"})


Texts = Sequence[tuple[str, Rect]]
Lines = list[tuple[int, int, int, str]]  # from by_height()
Near = tuple[tuple[str, int, int], ...]  # texts, and where they begin as seen from the middle of the one they are around


@dataclass(frozen=True)
class Row:
    """By what a drawn one is known again: what stands around it, up to half way to the next one that says the same. In a
    list that is the rest of its row."""
    cell: tuple[int, int, int, int]  # how far that goes to the left, up, right and down of its middle
    times: bool = False  # whether times count: a column of them does, and a clock does not, as that runs
    near: Near = ()
    crowd: tuple[tuple[int, int], ...] = ()  # when nothing tells it from the others: where all of them are
    # Of the only one, which most are, this is worked out when it is wanted: all texts at that time, and where it was.
    alone: tuple[Lines, tuple[int, int]] | None = field(default=None, repr=False, compare=False)


def by_height(texts: Texts) -> Lines:
    """As around() wants them: their middles, where they begin, and what they say."""
    return sorted((r.center[1], r.center[0], r.x, text) for text, r in texts)


def around(lines: Lines, name: str, middle: tuple[int, int], cell: tuple[int, int, int, int], times: bool) -> Near:
    """What else stands there. Not what says the same as *name*: that tells nothing apart."""
    (x, y), (left, up, right, down), own = middle, cell, same(name)
    found = []
    for cy, cx, begins, text in lines[bisect_left(lines, (y - up + 1,)):bisect_left(lines, (y + down,))]:
        if x - left <= cx < x + right and same(text) != own:
            text = RUNS.sub("~", text)  # that something runs there is known, and not how far it is
            found.append((same(text if times else TIME.sub("~:", text)), begins - x, cy - y))
    return tuple(sorted(found))


def agree(a: Near, b: Near) -> bool:
    return len(a) == len(b) and all(p[0] == q[0] and abs(p[1] - q[1]) <= NEAR and abs(p[2] - q[2]) <= NEAR
                                    for p, q in zip(a, b, strict=True))


def cells(rects: Sequence[Rect]) -> list[tuple[int, int, int, int]]:
    """Around each of these, which say the same, how far it is half way to the next one."""
    xs, ys = (np.array(n) for n in zip(*(r.center for r in rects), strict=True))
    found = []
    for r in rects:
        dx, dy = xs - r.center[0], ys - r.center[1]
        level = np.abs(dy) <= max(r.h // 2, 4)
        column, aside = ~level & (np.abs(dx) < COLUMN), (dx != 0) & (level | (np.abs(dx) >= COLUMN) & (np.abs(dy) < FAR_Y))
        gaps = []
        for steps, those, far, least in ((dx, aside, FAR_X, r.w // 2), (dy, column, FAR_Y, r.h // 2)):
            before, after = (int(np.abs(steps[those & side]).min()) // 2 if (those & side).any() else 0
                             for side in (steps < 0, steps > 0))
            # At the end of a list, as far as on the other side.
            gaps.append([min(far, max(least + 2, gap or other or far)) for gap, other in ((before, after), (after, before))])
        (left, right), (up, down) = gaps
        found.append((left, up, right, down))
    return found


def rows(texts: Texts) -> dict[Rect, Row]:
    """By what each of these is known again."""
    lines, groups = by_height(texts), {}
    for text, rect in texts:
        groups.setdefault(same(text), []).append((text, rect))
    found: dict[Rect, Row] = {}
    for twins in groups.values():
        if len(twins) == 1:
            rect = twins[0][1]
            found[rect] = Row((FAR_X, max(ALONE_Y, rect.h), FAR_X, max(ALONE_Y, rect.h)), alone=(lines, rect.center))
            continue
        crowd = tuple(sorted(rect.center for _, rect in twins))
        if len(twins) <= MANY:
            near = cells([rect for _, rect in twins])
            said = [around(lines, text, rect.center, cell, True) for (text, rect), cell in zip(twins, near, strict=True)]
            begins = sorted(dx for one in said for text, dx, _ in one if READ_TIME.search(text))
            times = any(b - a <= NEAR for a, b in pairwise(begins))
            if begins and not times:
                said = [around(lines, text, rect.center, cell, False) for (text, rect), cell in zip(twins, near, strict=True)]
            often = Counter(tuple(text for text, _, _ in one) for one in said)
            for (_, rect), cell, one in zip(twins, near, said, strict=True):
                alike = not one or often[tuple(text for text, _, _ in one)] > 1
                found[rect] = Row(cell, times, one, crowd if alike else ())
        for _, rect in twins:
            found.setdefault(rect, Row((0, 0, 0, 0), crowd=crowd))
    return found


def again(c: Control, texts: Texts, whole: bool = False) -> Rect | None:
    """Where that drawn one is in these, which were read just now, or None. *whole*: they are all that the window has."""
    row, name, lines = c.row, same(c.name), by_height(texts)
    there = [rect for text, rect in texts if same(text) == name]
    if row.crowd:  # nothing tells it from the others, so not after one of them has come, gone or moved
        now = sorted(rect.center for rect in there)
        still = whole and len(now) == len(row.crowd) and all(
            abs(p[0] - q[0]) <= NEAR and abs(p[1] - q[1]) <= NEAR for p, q in zip(now, row.crowd, strict=True))
        now_near = around(lines, c.name, c.rect.center, row.cell, row.times)
        return c.rect if still and agree(row.near, now_near) else None
    near = around(row.alone[0], c.name, row.alone[1], row.cell, row.times) if row.alone else row.near
    fits = [rect for rect in there if agree(near, around(lines, c.name, rect.center, row.cell, row.times))]
    if any(rect.grow(NEAR).holds(*c.rect.center) for rect in fits):
        return c.rect
    if whole and len(fits) == 1:
        return fits[0]
    # The rest of the row of the only one may well change: a file name, a state.
    return there[0] if whole and row.alone and len(there) == 1 else None


def alike(a: str, b: str) -> bool:
    """Whether two readings can be of the same text, for what is waited for. In a longer word one letter may differ. Another
    number, a short word or a part more is another text: "Track 1" and "Track 2", "Mute" and "Unmute", "Camera A" and "B"."""
    one, two = same(a).split(), same(b).split()
    return len(one) == len(two) and all(
        p == q or (len(p) == len(q) > 4 and p.isalpha() and q.isalpha() and sum(m != n for m, n in zip(p, q, strict=True)) == 1)
        for p, q in zip(one, two, strict=True))


def controls(labels: Iterable[Label], area: Rect, hwnd: int, known: Sequence[Control] = ()) -> list[Control]:
    """These labels, read from a picture of *area*, as controls. Not those that a known control has already said."""
    found = []
    said = [(c, bare(f"{c.name} {c.value}")) for c in known if c.name or c.value]
    kept = [(text, label.rect._replace(x=label.rect.x + area.x, y=label.rect.y + area.y)) for label in labels
            if (text := shorten(label.text)) and bare(text)]
    known_by, used = rows(kept), set()
    for text, rect in kept:
        if any(bare(text) in name and c.rect.grow(NEAR).holds(*rect.center) for c, name in said):
            continue
        # The same number for as long as it says the same. One of several alike is known by what is around it, so that its
        # number goes along when the list moves; where that tells nothing, by its place.
        row = known_by[rect]
        key = (DRAWN, hwnd, text) if row.alone else (DRAWN, hwnd, text, *(rect[:2] if row.crowd else [t for t, _, _ in row.near]))
        key = (*key, *rect[:2]) if key in used else key
        used.add(key)
        found.append(Control(key, DRAWN, text, rect, hwnd, row=row))  # type: ignore[arg-type]
    return found


def at(labels: Iterable[Label], x: int, y: int) -> str:
    """The text at that point of the picture that these were read from."""
    return next((label.text for label in labels if label.rect.grow(NEAR).holds(x, y)), "")
