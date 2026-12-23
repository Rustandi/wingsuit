"""Points in a picture and on the desktop: arithmetic only."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import pytest

from wingsuit.observe import KEEP_S, Display, Observation, Outside, Place, Scene, Stale
from wingsuit.win32 import Rect

ME, NOW = "a", 1000.0


def scene(rect, displays=None, pid=1):
    return Scene((Place(7, pid, rect),), displays or (Display("one", Rect(-3840, -2160, 7680, 4320), 1.0),))


def picture(rect, size, seen=None, hwnd=7):
    return Observation(1, ME, hwnd, size, rect, seen or scene(rect), NOW)


@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5, 2.0])
@pytest.mark.parametrize("origin", [(0, 0), (-2561, -1441), (-100, 37)])
def test_every_pixel_leads_to_what_it_shows(scale, origin):
    real = Rect(*origin, round(1200 * scale), round(801 * scale))
    shrink = min(1.0, 1568 / real.w)
    size = round(real.w * shrink), round(real.h * shrink)
    seen = picture(real, size)
    for x in range(size[0]):
        px, py = seen.point(x, 0, ME, seen.scene, NOW)
        assert real.holds(px, py)
        assert int((px - real.x + 0.5) * size[0] / real.w) == x
    for y in range(size[1]):
        px, py = seen.point(size[0] - 1, y, ME, seen.scene, NOW)
        assert real.holds(px, py)
        assert int((py - real.y + 0.5) * size[1] / real.h) == y


def test_the_edges_are_half_open():
    seen = picture(Rect(-1000, 100, 1000, 500), (500, 250))
    assert seen.point(0, 0, ME, seen.scene, NOW) == (-999, 101)
    assert seen.point(499.9, 249.9, ME, seen.scene, NOW) == (-1, 599)
    for x, y in ((500, 0), (0, 250), (-0.1, 0), (0, -1), (float("nan"), 0), (0, float("inf"))):
        with pytest.raises(Outside):
            seen.point(x, y, ME, seen.scene, NOW)


def test_a_move_is_followed_also_across_zero():
    seen = picture(Rect(100, 100, 1000, 500), (500, 250))
    assert seen.point(0, 0, ME, scene(Rect(-300, -50, 1000, 500)), NOW) == (-299, -49)


def test_a_zoom_is_cut_off_at_the_picture_and_never_empty():
    seen = picture(Rect(-1000, 0, 1000, 500), (500, 250))
    assert seen.region(10, 20, 100, 50, ME, seen.scene, NOW) == Rect(-980, 40, 200, 100)
    assert seen.region(450, 200, 999, 999, ME, seen.scene, NOW) == Rect(-100, 400, 100, 100)
    assert seen.region(499, 249, 1, 1, ME, seen.scene, NOW) == Rect(-8, 492, 8, 8)
    for w, h in ((0, 5), (5, 0), (-5, 5), (float("nan"), 5), (float("inf"), 5)):
        with pytest.raises(Outside):
            seen.region(1, 1, w, h, ME, seen.scene, NOW)


def test_a_zoom_chain_adds_no_error():
    first = picture(Rect(-1333, 77, 1999, 1111), (1568, 871))
    part = first.region(700, 300, 200, 100, ME, first.scene, NOW)
    second = replace(first, rect=part, size=(part.w, part.h))
    x, y = second.point(0, 0, ME, first.scene, NOW)
    assert (x, y) == part[:2]
    near = first.point(700, 300, ME, first.scene, NOW)
    assert abs(near[0] - x) <= 1
    assert abs(near[1] - y) <= 1


LEFT, MAIN = Display("left", Rect(-1920, 0, 1920, 1080), 1.0), Display("main", Rect(0, 0, 3840, 2160), 2.0)


@pytest.mark.parametrize(("now", "why"), [
    (scene(Rect(-1000, 0, 801, 600), (LEFT, MAIN)), "another size"),
    (scene(Rect(-1000, 0, 800, 600), (LEFT, MAIN), pid=2), "closed"),
    (Scene((), (LEFT, MAIN)), "closed"),
    (scene(Rect(100, 0, 800, 600), (LEFT, MAIN)), "another scale"),
    (scene(Rect(-1000, 0, 800, 600), (MAIN,)), "displays have changed"),
    (scene(Rect(-1000, 0, 800, 600), (LEFT._replace(scale=1.25), MAIN)), "displays have changed"),
    (scene(Rect(-2700, 0, 800, 600), (LEFT, MAIN)), "outside the screen"),
])
def test_other_changes_need_a_new_picture(now, why):
    rect = Rect(-1000, 0, 800, 600)
    seen = picture(rect, (800, 600), scene(rect, (LEFT, MAIN)))
    with pytest.raises(Stale, match=why):
        seen.point(5, 5, ME, now, NOW)


def test_age_owner_and_no_changes():
    seen = picture(Rect(0, 0, 100, 100), (100, 100))
    assert seen.point(1, 1, ME, seen.scene, NOW + KEEP_S) == (1, 1)
    with pytest.raises(Stale, match="old"):
        seen.point(1, 1, ME, seen.scene, NOW + KEEP_S + 1)
    with pytest.raises(Stale, match="another conversation"):
        seen.point(1, 1, "b", seen.scene, NOW)
    with pytest.raises(FrozenInstanceError):
        seen.client = "b"
