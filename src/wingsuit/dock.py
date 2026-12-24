"""Where the bar is and how wide. Only arithmetic, in the logical pixels of one monitor's work area.

The bar holds on to its upper or lower edge and grows away from it, so that Stop stays where it is.
"""

from __future__ import annotations

import math
from typing import Any, NamedTuple

from wingsuit.win32 import Rect

GAP = 12  # to the edges of the work area
USUAL, WIDEST = 520, 620


class Place(NamedTuple):
    x: float = 0.5  # the middle of the bar, as a part of the width of the work area
    away: int = GAP  # from the edge that it holds on to
    top: bool = False


def width(area: Rect) -> int:
    return min(area.w - 2 * GAP, max(USUAL, min(WIDEST, round(area.w * 0.27))))


def corner(area: Rect, w: int, h: int, place: Place) -> tuple[int, int]:
    """The upper left corner, moved as far as needed to be in the work area."""
    x = area.x + round(place.x * area.w) - w // 2
    y = area.y + place.away if place.top else area.bottom - place.away - h
    least, most = area.y + GAP, area.bottom - GAP - h
    # When it is too high for the monitor, the edge that it holds on to stays in view: Stop is there.
    y = max(least, min(y, most)) if place.top else min(most, max(y, least))
    return max(area.x + GAP, min(x, area.right - GAP - w)), y


def placed(area: Rect, body: Rect) -> Place:
    """Where the person has put it. In the upper half it grows downwards."""
    top = body.center[1] < area.center[1]
    away = body.y - area.y if top else area.bottom - body.bottom
    return Place(round((body.x + body.w / 2 - area.x) / area.w, 4), max(GAP, away), top)


def read(saved: Any) -> dict[str, Place]:
    """From the settings: the monitors' names, and a place for each. What is damaged is left out."""
    places = {}
    for name, value in saved.items() if isinstance(saved, dict) else ():
        if (isinstance(value, list) and len(value) == 3 and type(value[0]) in (int, float) and math.isfinite(value[0])
                and type(value[1]) is int and type(value[2]) is bool):
            places[name] = Place(min(1.0, max(0.0, float(value[0]))), min(100_000, max(GAP, value[1])), value[2])
    return places


def write(places: dict[str, Place]) -> dict[str, list[Any]]:
    return {name: list(place) for name, place in places.items()}
