"""Reading text from pictures. The pictures are drawn here with Windows' own fonts: nothing of the screen is used."""

from __future__ import annotations

import ctypes as C
import gc
import itertools
import subprocess
import sys
import threading
import time
import weakref
from collections.abc import Iterator
from ctypes import wintypes as W
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from wingsuit import ocr
from wingsuit.ocr import Eyes, Label, Unread, Word
from wingsuit.win32 import Rect

FONT = Path("C:/Windows/Fonts/segoeui.ttf")
LIGHT, DARK = ((20, 20, 20), (243, 243, 243)), ((220, 220, 220), (32, 32, 32))


@pytest.fixture(scope="module")
def eyes() -> Iterator[Eyes]:
    reader = Eyes()
    if why := reader.problem():
        pytest.skip(f"no recogniser on this PC: {why}")
    if not FONT.exists():
        pytest.skip(f"{FONT} is not there to draw test text with")
    yield reader
    reader.close()


def draw(size, texts, colours=LIGHT, pt: int = 12) -> tuple[Image.Image, list[Rect]]:
    """A picture with these (x, y, text) on it, and where each of them was drawn."""
    ink, paper = colours
    image = Image.new("RGB", size, paper)
    pen, font = ImageDraw.Draw(image), ImageFont.truetype(str(FONT), pt)
    where = []
    for x, y, text in texts:
        pen.text((x, y), text, font=font, fill=ink)
        left, top, right, bottom = map(int, pen.textbbox((x, y), text, font=font))
        where.append(Rect(left, top, right - left, bottom - top))
    return image, where


def word(text: str, left: float, top: float, width: float = 30, height: float = 9) -> Word:
    return Word(text, left, top, left + width, top + height)


# ---- without a recogniser -------------------------------------------------------------------------------------------
def test_importing_the_module_starts_nothing():
    code = ("import sys, threading; import wingsuit.ocr; "
            "print(threading.active_count(), 'PIL' in sys.modules, 'numpy' in sys.modules)")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30, check=True)
    assert done.stdout.split() == ["1", "False", "False"]


def test_words_a_space_apart_are_one_label_and_words_far_apart_are_two():
    words = [word("Save", 10, 10, 26), word("As", 40, 10, 14), word("Trim", 90, 10, 26)]
    assert ocr.labels(words, 200, 40) == [Label("Save As", Rect(10, 10, 44, 9)), Label("Trim", Rect(90, 10, 26, 9))]


def test_labels_come_row_by_row_and_each_row_from_the_left():
    words = [word("four", 100, 61), word("two", 100, 9), word("one", 10, 11), word("three", 10, 60)]
    assert [label.text for label in ocr.labels(words, 200, 100)] == ["one", "two", "three", "four"]


def test_one_space_beside_a_narrow_figure_does_not_split_a_name():
    words = [word("Track", 10, 10, 32), word("1", 48.5, 10, 4)]  # as far apart as Verdana sets them at 12 px
    assert [label.text for label in ocr.labels(words, 200, 40)] == ["Track 1"]


def test_a_dot_between_two_words_stays_with_them():
    words = [word("Scene", 10, 10, 33), word("•", 50, 13, 3, 3), word("Layer", 60, 10, 30)]
    assert [label.text for label in ocr.labels(words, 200, 40)] == ["Scene • Layer"]


def test_a_heading_beside_two_lines_does_not_mix_their_words():
    words = [word("Media", 10, 10, 90, 34), word("First", 105, 14, 28), word("line", 136, 14, 20),
             word("Second", 105, 34, 40), word("line", 148, 34, 20)]
    assert [label.text for label in ocr.labels(words, 300, 80)] == ["First line", "Media", "Second line"]


def test_chinese_characters_are_joined_without_spaces():
    words = [word("保", 10, 10, 12, 12), word("存", 24, 10, 12, 12)]
    assert [label.text for label in ocr.labels(words, 100, 40)] == ["保存"]


def test_a_box_never_leaves_the_picture():
    (label,) = ocr.labels([word("edge", -2.5, -1, 200, 60)], 100, 40)
    assert label.rect == Rect(0, 0, 100, 40)
    with pytest.raises(FrozenInstanceError):
        label.text = "other"  # type: ignore[misc]


def test_what_two_strips_both_saw_is_kept_once_and_as_the_one_that_saw_it_whole():
    strips = [(0, 132), (68, 200)]
    whole, cut = word("Timeline", 10, 61), word("Tirneline", 10, 68, 30, 2)
    found = ocr.merge([[word("top", 10, 5), whole, word("same", 50, 100)], [cut, word("same", 50, 100),
                                                                            word("end", 10, 180)]], strips, 200)
    assert sorted(w.text for w in found) == ["Timeline", "end", "same", "top"]


def test_two_words_that_one_strip_saw_on_top_of_each_other_are_both_kept():
    both = [word("a", 10, 100), word("b", 12, 101)]
    assert len(ocr.merge([both, []], [(0, 132), (68, 200)], 200)) == 2


def test_strips_cover_the_picture_and_share_enough_rows_for_a_line():
    for height, count in ((2160, 8), (1080, 6), (100, 8), (1, 1)):
        strips = ocr.split(height, count)
        assert strips[0][0] == 0 and strips[-1][1] == height and 1 <= len(strips) <= count
        assert all(upper[1] - lower[0] >= ocr.OVERLAP - 1 for upper, lower in itertools.pairwise(strips))


def test_small_pictures_are_doubled_and_large_ones_enlarged_less():
    assert ocr.enlargement(640, 360) == ocr.enlargement(1920, 1080) == 2.0
    assert 1.5 < ocr.enlargement(2560, 1440) < 2.0
    assert ocr.enlargement(3840, 2160) == ocr.LEAST
    assert ocr.enlargement(7680, 2160) == 1.0


def test_a_pc_without_a_recogniser_is_told_in_a_sentence(monkeypatch):
    def none() -> None:
        raise Unread(ocr.NO_RECOGNISER)

    monkeypatch.setattr(ocr, "_Engine", none)
    reader = Eyes()
    assert reader.problem() == ocr.NO_RECOGNISER
    with pytest.raises(Unread):
        reader.read(Image.new("RGB", (100, 100)))
    reader.close()


class NoEngine:
    largest = 10_000

    def close(self) -> None: ...


class Sizes(NoEngine):
    def __init__(self) -> None:
        self.seen: list[tuple[int, int]] = []

    def words(self, gray: bytes, width: int, height: int, deadline: float) -> list[Word]:
        self.seen.append((width, height))
        return []


@pytest.mark.parametrize("size", [(8000, 30), (20000, 100), (100_000, 2), (2, 100_000), (10_000, 10_000)])
def test_no_picture_is_handed_over_larger_than_the_recogniser_takes(size):
    engine = Sizes()
    ocr._strip(engine, Image.new("L", size), 0, size[1], ocr.enlargement(*size), time.monotonic() + 30)
    ((width, height),) = engine.seen
    assert ocr.SMALLEST <= min(width, height) and max(width, height) <= engine.largest


def test_a_thread_that_is_only_slow_is_not_taken_to_hang(monkeypatch):
    def strip(*args: object) -> list[Word]:
        time.sleep(max(0.0, args[-1] - time.monotonic()) + 0.02)  # notices just after the time limit
        raise ocr._Overdue("the recogniser did not finish in time")

    monkeypatch.setattr(ocr, "_Engine", NoEngine)
    monkeypatch.setattr(ocr, "_strip", strip)
    reader = Eyes()
    with pytest.raises(Unread, match="did not finish"):
        reader.read(Image.new("RGB", (100, 100)), timeout=0.2)
    with pytest.raises(Unread, match="no time left"):
        reader.read(Image.new("RGB", (100, 100)), timeout=0)
    assert not reader._stuck and len(reader._workers) == 1
    reader.close()


def test_a_busy_recogniser_is_not_said_to_be_one_that_cannot_start(monkeypatch):
    monkeypatch.setattr(ocr, "_Engine", NoEngine)
    reader = Eyes()
    reader._turn = type("Taken", (), {"acquire": lambda self, timeout: False})()
    assert reader.problem() == ocr.NOT_ANSWERING


def test_readers_dropped_unclosed_leave_no_threads_and_idle_ones_no_picture(monkeypatch):
    monkeypatch.setattr(ocr, "_Engine", NoEngine)
    monkeypatch.setattr(ocr, "_strip", lambda *_: [])
    reader, image = Eyes(), Image.new("L", (100, 100))
    reader.read(image)
    (thread,) = [worker.thread for worker in reader._workers]
    kept = weakref.ref(image)
    del image
    for _ in range(100):  # the thread lets go of it just after it hands over the result
        gc.collect()
        if kept() is None:
            break
        time.sleep(0.01)
    assert kept() is None
    del reader
    thread.join(2)
    assert not thread.is_alive()


def test_a_recogniser_that_hangs_is_left_behind_and_the_next_read_works(monkeypatch):
    release = threading.Event()
    hang = [True]

    def strip(*_: object) -> list[Word]:
        if hang[0]:
            release.wait(10)
        return [word("back", 10, 10)]

    monkeypatch.setattr(ocr, "_Engine", NoEngine)
    monkeypatch.setattr(ocr, "_strip", strip)
    reader = Eyes()
    started = time.monotonic()
    with pytest.raises(Unread, match="did not answer"):
        reader.read(Image.new("RGB", (100, 100)), timeout=0.2)
    assert time.monotonic() - started < 2
    hang[0] = False
    assert [label.text for label in reader.read(Image.new("RGB", (100, 100)))] == ["back"]
    monkeypatch.setattr(ocr, "STUCK", 1)
    with pytest.raises(Unread, match="stopped answering"):
        reader.read(Image.new("RGB", (100, 100)))  # no more threads while the first one is still out
    release.set()
    reader.close()


def test_one_strip_that_fails_fails_the_whole_read(monkeypatch):
    def strip(engine: object, gray: object, top: int, *_: object) -> list[Word]:
        if top:
            raise OSError("HRESULT 80004004")
        return [word("half", 10, 10)]

    monkeypatch.setattr(ocr, "_Engine", NoEngine)
    monkeypatch.setattr(ocr, "_strip", strip)
    reader = Eyes()
    reader._threads = 2
    with pytest.raises(Unread, match="80004004"):
        reader.read(Image.new("RGB", (1000, 1000)))
    reader.close()


# ---- with Windows' recogniser ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("colours", [LIGHT, DARK, ((125, 125, 125), (40, 40, 40)), ((75, 75, 75), (40, 40, 40)),
                                     ((205, 205, 205), (232, 232, 232))],
                         ids=["light", "dark", "dim", "faint on dark", "faint on light"])
def test_small_text_is_read_where_it_stands(eyes, colours):
    texts = [(20, 20, "Open recent project"), (20, 60, "Render settings"), (300, 100, "Delete marker")]
    image, where = draw((640, 160), texts, colours)
    labels = eyes.read(image)
    assert [label.text for label in labels] == [text for _x, _y, text in texts]
    for label, drawn in zip(labels, where, strict=True):
        assert drawn.grow(4).meet(label.rect) == label.rect, (label, drawn)
        assert label.rect.w >= drawn.w - 4


def test_a_menu_bar_is_split_into_its_menus(eyes):
    image, _ = draw((600, 90), [(10, 10, "File     Edit     Trim     Timeline"), (10, 50, "Save As")], pt=13)
    assert [label.text.casefold() for label in eyes.read(image)] == ["file", "edit", "trim", "timeline", "save as"]


def test_every_line_of_a_tall_picture_is_read_once(eyes, monkeypatch):
    texts = [(30 + i % 3, 6 + i * 23, f"Marker {1000 + i}") for i in range(60)]  # lines fall on every cut
    image, _ = draw((420, 1400), texts, pt=14)
    monkeypatch.setattr(ocr, "TILE", 100_000)
    monkeypatch.setattr(eyes, "_threads", 7)  # seven strips, whatever this PC has
    assert [label.text for label in eyes.read(image)] == [text for _x, _y, text in texts]


def test_a_picture_as_large_as_a_4k_screen_keeps_its_own_pixels(eyes):
    image, where = draw((3840, 2160), [(100, 80, "Project settings"), (3600, 2100, "Deliver")], DARK, pt=18)
    labels = eyes.read(image)
    assert [label.text for label in labels] == ["Project settings", "Deliver"]
    for label, drawn in zip(labels, where, strict=True):
        assert drawn.grow(5).meet(label.rect) == label.rect


def test_a_picture_smaller_than_a_word_needs_is_still_read(eyes):
    image, _ = draw((48, 18), [(1, 0, "Deliver")])
    assert [label.text for label in eyes.read(image)] == ["Deliver"]


def test_a_plain_picture_has_no_labels(eyes):
    assert eyes.read(Image.new("RGB", (320, 200), (30, 30, 30))) == []
    assert eyes.read(Image.new("RGBA", (1, 1))) == []


class _Memory(C.Structure):
    _fields_ = [("cb", W.DWORD), ("faults", W.DWORD)] + [(n, C.c_size_t) for n in (
        "peak_set", "set", "peak_paged", "paged", "peak_nonpaged", "nonpaged", "pagefile", "peak_pagefile", "private")]


def held() -> tuple[int, int]:
    """This process's private bytes and handles."""
    kernel = C.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = W.HANDLE
    kernel.K32GetProcessMemoryInfo.argtypes = [W.HANDLE, C.c_void_p, W.DWORD]
    kernel.GetProcessHandleCount.argtypes = [W.HANDLE, C.c_void_p]
    gc.collect()
    memory, handles = _Memory(cb=C.sizeof(_Memory)), W.DWORD()
    assert kernel.K32GetProcessMemoryInfo(kernel.GetCurrentProcess(), C.byref(memory), memory.cb)
    assert kernel.GetProcessHandleCount(kernel.GetCurrentProcess(), C.byref(handles))
    return memory.private, handles.value


def test_a_few_hundred_reads_hold_on_to_nothing(eyes):
    image, _ = draw((320, 60), [(10, 10, "Export the timeline now")])
    for _ in range(50):
        eyes.read(image)
    memory, handles = held()
    for _ in range(300):
        eyes.read(image)
    memory_after, handles_after = held()
    # One picture is 0.3 MB when enlarged: keeping even one in twenty of them would show.
    assert memory_after - memory < 5_000_000
    assert handles_after - handles < 20


def test_only_faint_places_are_made_stronger():
    image = Image.new("L", (160, 40), 100)
    ImageDraw.Draw(image).rectangle((10, 10, 12, 30), fill=115)  # faint
    assert ocr._lift(image).getpixel((11, 20)) > 180
    ImageDraw.Draw(image).rectangle((10, 10, 12, 30), fill=255)  # strong
    assert ocr._lift(image).tobytes() == image.tobytes()
