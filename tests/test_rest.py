"""When the screen has come to rest, on made-up pictures and a made-up clock, and the size of pictures for a model."""

from __future__ import annotations

import math
import types
from contextlib import contextmanager

import numpy as np
import pytest
from PIL import Image

from wingsuit import capture
from wingsuit.capture import Motion, fits
from wingsuit.win32 import Rect

STILL = np.zeros((360, 640), np.uint32)


def play(paint, seconds=2.0, restless=None, step=0.02):
    """When it is first calm, for a screen on which *paint* draws what is there at a time."""
    def frame(at):
        picture = STILL.copy()
        paint(picture, at)
        return picture

    motion, at = Motion(frame(0.0), 0.0, restless), 0.0
    while at < seconds:
        at = round(at + step, 3)
        motion.see(frame(at), at)
        if at >= capture.QUIET_S and motion.calm(at):
            return at, motion
    return math.inf, motion


def test_a_still_screen_is_calm_at_once():
    assert play(lambda picture, at: None)[0] <= 0.1


def test_a_dialog_that_fades_in_is_waited_for():
    def paint(picture, at):
        picture[100:250, 150:450] = min(10, int(at / 0.02))  # for 0.2 seconds

    calm, _ = play(paint)
    assert 0.2 + capture.QUIET_S <= calm <= 0.32


def test_a_caret_and_a_small_spinner_are_not_waited_for():
    def paint(picture, at):
        picture[100:116, 300:302] = int(at / 0.02) % 2
        picture[8:16, 600:608] = int(at / 0.02)

    assert play(paint)[0] <= 0.1


def test_a_video_does_not_hold_up_everything_else():
    def paint(picture, at):
        picture[40:240, 100:500] = int(at * 24)  # its pictures come more slowly than ours

    calm, motion = play(paint)
    assert capture.RESTLESS_S <= calm <= capture.RESTLESS_S + 0.1
    again, _ = play(paint, restless=motion.restless(calm))
    assert again <= 0.1  # the next time it is known


def test_a_change_beside_a_video_is_still_waited_for():
    def paint(picture, at):
        picture[40:240, 100:300] = int(at * 30)
        picture[40:240, 400:600] = min(15, int(at / 0.02))  # a panel that slides in for 0.3 seconds

    video = np.zeros((45, 80), bool)
    video[5:30, 12:38] = True
    calm, _ = play(paint, restless=video)
    assert 0.3 + capture.QUIET_S <= calm <= 0.45


def test_what_was_a_video_and_has_stopped_counts_again():
    def paint(picture, at):
        picture[40:240, 100:300] = 0 if at < 0.4 else int(at / 0.02)

    video = np.zeros((45, 80), bool)
    video[5:30, 12:38] = True
    motion = Motion(STILL, 0.0, video)
    for step in range(1, 25):
        picture = STILL.copy()
        paint(picture, step * 0.02)
        motion.see(picture, step * 0.02)
    assert not motion.calm(0.48)


def test_pictures_of_any_shape_can_be_watched():
    for shape in ((1, 1), (3, 640), (357, 5), (361, 639)):
        motion = Motion(np.zeros(shape, np.uint32), 0.0)
        motion.see(np.ones(shape, np.uint32), 0.02)
        motion.see(np.ones(shape, np.uint32), 0.5)
        assert motion.calm(0.5)


@pytest.fixture
def screen(monkeypatch):
    """Frames that a test decides, in place of the real screen."""
    asked = []

    def show(paint):
        @contextmanager
        def reading(rect, size):
            asked.append((rect, size))

            def frames():
                began = capture.time.monotonic()
                while True:
                    picture = np.zeros((size[1], size[0]), np.uint32)
                    paint(picture, capture.time.monotonic() - began)
                    yield picture
            yield frames()
        monkeypatch.setattr(capture, "reading", reading)
        monkeypatch.setattr(capture, "_restless", None)
        monkeypatch.setattr(capture.win32, "virtual_screen", lambda: Rect(0, 0, 3840, 2160))
        return asked

    return show


def follow(paint, seconds, step=0.05):
    """What `wait --still` and `wait --change` go by, for a screen on which *paint* draws what is there at a time."""
    def frame(at):
        picture = STILL.copy()
        paint(picture, at)
        return picture

    changes, at, sure = capture.Changes(frame(0.0), 0.0), 0.0, math.inf
    while at < seconds:
        at = round(at + step, 3)
        changes.see(frame(at), at)
        sure = min(sure, at) if changes.sure else sure
    return changes.at, sure


@pytest.mark.parametrize("where", [(slice(100, 116), slice(300, 301)), (slice(100, 116), slice(300, 308)),
                                   (slice(114, 116), slice(300, 308))])
def test_a_caret_of_any_kind_is_no_change_and_does_not_keep_a_window_from_rest(where):
    last, sure = follow(lambda p, at: p.__setitem__(where, int(at / 0.53) % 2), 6)
    assert last == 0 and sure == math.inf


@pytest.mark.parametrize("paint", [
    lambda p, at: p.__setitem__((slice(100, 104), slice(50, 51 + int(at * 5))), 1),  # a bar that grows by a pixel or two
    lambda p, at: p.__setitem__((slice(8, 16), slice(600, 608)), int(at / 0.1)),  # a spinner
    lambda p, at: p.__setitem__((slice(8, 16), slice(600, 604)), int(at)),  # a number that counts
])
def test_small_things_that_go_on_are_changes(paint):
    last, sure = follow(paint, 6)
    assert last > 4.5 and sure <= 1 + capture.BLINK_S


def test_something_thin_that_stays_is_a_change_too():
    assert follow(lambda p, at: p.__setitem__((slice(0, 300), slice(9, 10)), int(at > 1)), 3)[1] < 1 + capture.BLINK_S + 0.2


def test_a_change_beside_a_caret_is_noticed():
    def paint(p, at):
        p[100:116, 300:301] = int(at / 0.53) % 2
        p[200:220, 100:200] = int(at > 3)

    assert 3 < follow(paint, 5)[1] < 3.2


def test_settle_gives_an_app_time_to_begin_and_no_more(screen):
    asked = screen(lambda picture, at: None)
    began = capture.time.monotonic()
    assert capture.settle(Rect(-50, 0, 3850, 2160), react=0.12)
    assert 0.12 <= capture.time.monotonic() - began < 0.25
    assert asked == [(Rect(0, 0, 3800, 2160), (640, 364))]  # only what is on the screen, and small


def test_settle_gives_up_in_time(screen):
    screen(lambda picture, at: picture.__setitem__(slice(None), int(at / 0.35) * 1000 + int(at * 200) % 7))
    began = capture.time.monotonic()
    assert capture.settle(Rect(0, 0, 800, 600), timeout=0.3) is False
    assert capture.time.monotonic() - began < 0.45


def test_stirs_tells_a_late_answer_from_none(screen):
    screen(lambda picture, at: picture.__setitem__((slice(100, 200), slice(100, 200)), int(at > 0.1)))
    began = capture.time.monotonic()
    assert capture.stirs(Rect(0, 0, 640, 480), 1.0)
    assert capture.time.monotonic() - began < 0.3
    screen(lambda picture, at: None)
    assert not capture.stirs(Rect(0, 0, 640, 480), 0.1)


def test_a_screen_that_cannot_be_read_is_not_called_calm(monkeypatch):
    @contextmanager
    def locked(rect, size):
        raise OSError("locked")
        yield

    monkeypatch.setattr(capture, "reading", locked)
    assert capture.settle(Rect(0, 0, 100, 100), timeout=0.05) is False
    assert capture.stirs(Rect(0, 0, 100, 100), 0.05) is False


@pytest.mark.parametrize("size", [(3840, 2160), (2560, 1440), (1920, 1080), (1080, 1920), (3440, 1440), (4000, 2000),
                                  (1600, 1600), (300, 200), (7680, 900), (20, 3000)])
def test_no_model_has_to_make_a_picture_smaller(size):
    """Models look at squares of 28 pixels. Some shrink a picture of more than 1568 of them, and then name X,Y in that."""
    w, h = fits(*size)
    assert max(w, h) <= capture.MAX_SIDE and math.ceil(w / 28) * math.ceil(h / 28) <= 1568
    assert abs(w / h - size[0] / size[1]) / (size[0] / size[1]) < 0.06 or min(w, h) < 20
    assert (w, h) == size or w * h > 0.8 * 1568 * 28 * 28 or max(w, h) > 1500


def test_a_small_picture_keeps_what_is_where(monkeypatch):
    image = Image.new("RGB", (3840, 2160), "white")
    image.paste("red", (3000, 1500, 3400, 1800))
    small = capture.smaller(image, fits(3840, 2160))
    assert small.size == (1456, 819)
    across, down = 3840 / 1456, 2160 / 819
    assert small.getpixel((round(3200 / across), round(1650 / down)))[1] < 40
    assert small.getpixel((round(2900 / across), round(1650 / down)))[1] > 215


# ---- watching a part of the screen ---------------------------------------------------------------------------------------------
@pytest.fixture
def film(monkeypatch):
    """What shows on the screen by the time, in a clock that only runs while the code sleeps."""
    now, paint, frames = [100.0], [lambda p, at: None], []
    monkeypatch.setattr(capture, "time", types.SimpleNamespace(
        monotonic=lambda: now[0], perf_counter=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)))

    @contextmanager
    def reading(rect, size):
        def each():
            while True:
                picture = STILL.copy()
                paint[0](picture, now[0] - 100)
                frames.append(now[0] - 100)
                yield picture

        yield each()

    monkeypatch.setattr(capture, "reading", reading)

    def watch(draw, timeout, quiet=0.0, hidden=lambda at: False):
        frames.clear()
        paint[0], now[0] = draw, 100.0
        done = capture.watch(Rect(0, 0, 640, 400), timeout, quiet, lambda: None, lambda: hidden(now[0] - 100))
        return done, now[0] - 100

    watch.frames = frames
    return watch


def mark(since):
    return lambda p, at: p.__setitem__((slice(50, 60), slice(50, 60)), int(at >= since))


def test_a_small_change_at_the_last_moment_is_not_missed(film):
    done, took = film(mark(1.5), 2)
    assert done is True and took < 2 + capture.BLINK_S + 0.2
    done, took = film(lambda p, at: p.__setitem__((slice(50, 66), slice(50, 51)), int(at / 0.53) % 2), 2)
    assert done is False and took < 2 + capture.BLINK_S + 0.2


def test_what_lies_over_it_is_neither_looked_at_nor_a_change(film):
    def draw(p, at):
        if 1 <= at < 3.2:  # it fades for a moment after it has closed
            p[:] = 9

    def over(at):
        return 1 <= at < 3

    assert film(draw, 5, hidden=over)[0] is False
    assert not [at for at in film.frames if 1.06 < at < 3.3]
    done, took = film(draw, 9, quiet=1.5, hidden=over)
    assert done is True and 4.8 < took < 5.1  # rest begins anew when it can be seen again
    assert film(draw, 2, hidden=over)[0] is None and film(draw, 2, quiet=1.5, hidden=lambda at: True)[0] is None


def test_what_changed_behind_another_window_is_noticed_afterwards(film):
    done, took = film(lambda p, at: p.__setitem__(slice(0, 90), int(at > 2)), 9, hidden=lambda at: 1 <= at < 3)
    assert done is True and 3.3 < took < 3.6
