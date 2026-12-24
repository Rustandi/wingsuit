"""Where a label goes beside what it is about. Only arithmetic, in real pixels, which can be negative."""

from __future__ import annotations

import math
from collections.abc import Sequence

from wingsuit.win32 import Monitor, Rect


def overlap(a: Rect, b: Rect) -> int:
    both = a.meet(b)
    return both.w * both.h if both else 0


def apart(a: Rect, b: Rect) -> float:
    """The distance between their nearest edges."""
    return math.hypot(max(0, a.x - b.right, b.x - a.right), max(0, a.y - b.bottom, b.y - a.bottom))


def clamp(box: Rect, area: Rect, edge: int) -> Rect:
    """Moved into the area. What is too large for it begins at its upper left."""
    return Rect(max(area.x + edge, min(box.x, area.right - edge - box.w)),
                max(area.y + edge, min(box.y, area.bottom - edge - box.h)), box.w, box.h)


def home(rect: Rect, monitors: Sequence[Monitor]) -> Monitor | None:
    """The monitor that shows most of it, or the nearest one."""
    rect = Rect(rect.x, rect.y, max(1, rect.w), max(1, rect.h))
    return max(monitors, key=lambda m: (overlap(rect, m.rect), -apart(rect, m.rect)), default=None)


def sides(target: Rect, w: int, h: int, gap: int) -> list[Rect]:
    x, y = target.center
    return [Rect(x - w // 2, target.bottom + gap, w, h), Rect(x - w // 2, target.y - gap - h, w, h),
            Rect(target.right + gap, y - h // 2, w, h), Rect(target.x - gap - w, y - h // 2, w, h)]


def beside(target: Rect, w: int, h: int, area: Rect, avoid: Sequence[Rect] = (), gap: int = 16, edge: int = 8,
           before: int = -1) -> tuple[Rect, int]:
    """The best place, and its number. Not over the target, then not over what is to be avoided, then near. *before*: the
    number of the last time, so that it does not jump to and fro between places that are equally good."""
    places = [*sides(target, w, h, gap), *(p for other in avoid for p in sides(other, w, h, edge))]

    def cost(i: int, box: Rect) -> float:
        size = max(1, w * h)
        return (100 * overlap(box, target) / size + 10 * sum(overlap(box, a) for a in avoid) / size
                + apart(box, target) / 500 + 0.01 * min(i, 4) - (0.1 if i == before else 0))

    boxes = [clamp(p, area, edge) for p in places]
    best = min(range(len(boxes)), key=lambda i: cost(i, boxes[i]))
    return boxes[best], best
