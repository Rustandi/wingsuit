"""Where the pixels of a picture came from, and whether a point in it still means the same thing.

Only arithmetic: what is on the screen now is passed in, so all of it can be tested without a screen. Coordinates in a
picture start at 0 and end before its width and height; those of the desktop are real pixels, and can be negative.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import NamedTuple

from wingsuit.win32 import Rect

KEEP_S = 300  # a picture older than this says too little about what is there now
ZOOM_MIN = 8


class Outside(Exception):
    """The point or part was never in the picture."""


class Stale(Exception):
    """The picture no longer shows what is there, and why."""


class Place(NamedTuple):
    hwnd: int
    pid: int  # Windows gives the number of a closed window to a new one
    rect: Rect

    def shifted(self, dx: int, dy: int) -> Place:
        return self._replace(rect=Rect(self.rect.x + dx, self.rect.y + dy, self.rect.w, self.rect.h))


class Display(NamedTuple):
    name: str
    rect: Rect
    scale: float


@dataclass(frozen=True)
class Scene:
    places: tuple[Place, ...]  # front to back: a window's open menus and the window itself, or all windows
    displays: tuple[Display, ...]

    def at(self, x: int, y: int) -> Place | None:
        return next((p for p in self.places if p.rect.holds(x, y)), None)

    def of(self, hwnd: int) -> Place | None:
        return next((p for p in self.places if p.hwnd == hwnd), None)

    def scale(self, rect: Rect) -> float:
        """Of the display that shows most of *rect*."""
        shown = [(seen.w * seen.h, d.scale) for d in self.displays if (seen := rect.meet(d.rect))]
        return max(shown)[1] if shown else 0.0


@dataclass(frozen=True)
class Observation:
    id: int
    client: str  # the conversation it was made for
    hwnd: int  # the window it is of, or 0 for a display
    size: tuple[int, int]  # of the picture
    rect: Rect  # what it shows, in desktop pixels
    scene: Scene
    taken: float

    @property
    def scale(self) -> tuple[float, float]:
        """Desktop pixels for each pixel of the picture."""
        return self.rect.w / self.size[0], self.rect.h / self.size[1]

    def expired(self, now: float) -> bool:
        return now - self.taken > KEEP_S

    def moved(self, client: str, scene: Scene, now: float) -> tuple[int, int]:
        """How far the window has moved since. Raises Stale when more than that has changed."""
        if client != self.client:
            raise Stale("That picture belongs to another conversation.")
        if self.expired(now):
            raise Stale(f"The picture is more than {KEEP_S // 60} minutes old.")
        if scene.displays != self.scene.displays:
            raise Stale("The displays have changed since the picture was taken.")
        if not self.hwnd:
            return 0, 0
        old, new = self.scene.of(self.hwnd), scene.of(self.hwnd)
        if old is None or new is None or old.pid != new.pid:
            raise Stale("The window in the picture is closed or minimized.")
        if old.rect[2:] != new.rect[2:]:
            raise Stale("The window has another size than in the picture.")
        if self.scene.scale(old.rect) != scene.scale(new.rect):
            raise Stale("The window is on a display with another scale than in the picture.")
        return new.rect.x - old.rect.x, new.rect.y - old.rect.y

    def point(self, x: float, y: float, client: str, scene: Scene, now: float) -> tuple[int, int]:
        """The desktop pixel in the middle of what that pixel of the picture shows."""
        self._inside(x, y)
        dx, dy = self.moved(client, scene, now)
        across, down = self.scale
        # floor and not int, which rounds towards zero: the other way on a display left of the main one
        px = self.rect.x + math.floor((math.floor(x) + 0.5) * across)
        py = self.rect.y + math.floor((math.floor(y) + 0.5) * down)
        then, there = self.scene.at(px, py), (px + dx, py + dy)
        if self.hwnd and then and then.hwnd != self.hwnd and then.shifted(dx, dy) not in scene.places:
            raise Stale("The menu or list in the picture is no longer there.")
        if not self.hwnd and then != scene.at(px, py):
            raise Stale("Another window is at that point now, or it has moved.")
        if not any(d.rect.holds(*there) for d in scene.displays):
            raise Stale("That part of the window is outside the screen now.")
        return there

    def region(self, x: float, y: float, w: float, h: float, client: str, scene: Scene, now: float) -> Rect:
        """The part of the desktop to enlarge. What reaches beyond the picture is cut off."""
        self._inside(x, y)
        if not (math.isfinite(w) and math.isfinite(h) and w > 0 and h > 0):
            raise Outside("The width and height to enlarge must be more than 0.")
        dx, dy = self.moved(client, scene, now)
        left, wide = _span(x, w, self.size[0], self.rect.w)
        top, high = _span(y, h, self.size[1], self.rect.h)
        return Rect(self.rect.x + left + dx, self.rect.y + top + dy, wide, high)

    def _inside(self, x: float, y: float) -> None:
        if not (math.isfinite(x) and math.isfinite(y) and 0 <= x < self.size[0] and 0 <= y < self.size[1]):
            raise Outside(f"is outside the picture ({self.size[0]}x{self.size[1]}).")


def _span(start: float, length: float, pixels: int, real: int) -> tuple[int, int]:
    """Every desktop pixel that the part touches, and at least ZOOM_MIN of them, without leaving the picture."""
    first = math.floor(start * real / pixels)
    last = math.ceil(min(start + length, pixels) * real / pixels)
    wide = min(real, max(ZOOM_MIN, last - first))
    return min(first, real - wide), wide
