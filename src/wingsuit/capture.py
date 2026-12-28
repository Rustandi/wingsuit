"""Pictures of the screen, sized for a model, and when the screen has come to rest. What the pixels of a picture stand for
is in observe.py."""

from __future__ import annotations

import ctypes as C
import io
import math
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from ctypes import wintypes as W
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from wingsuit import win32
from wingsuit.win32 import Rect, declare, user32

MAX_SIDE = 1568
PATCH, PATCHES = 28, 1568  # models see squares of so many pixels, and older ones shrink a picture that has more of them

gdi32 = C.WinDLL("gdi32", use_last_error=True)
declare(user32, "GetDC", W.HDC, W.HWND)
declare(user32, "ReleaseDC", C.c_int, W.HWND, W.HDC)
declare(gdi32, "CreateCompatibleDC", W.HDC, W.HDC)
declare(gdi32, "CreateDIBSection", W.HBITMAP, W.HDC, C.c_void_p, W.UINT, C.POINTER(C.c_void_p), W.HANDLE, W.DWORD)
declare(gdi32, "SelectObject", W.HGDIOBJ, W.HDC, W.HGDIOBJ)
declare(gdi32, "SetStretchBltMode", C.c_int, W.HDC, C.c_int)
declare(gdi32, "StretchBlt", W.BOOL, W.HDC, *[C.c_int] * 4, W.HDC, *[C.c_int] * 4, W.DWORD)
declare(gdi32, "GdiFlush", W.BOOL)
declare(gdi32, "DeleteObject", W.BOOL, W.HGDIOBJ)
declare(gdi32, "DeleteDC", W.BOOL, W.HDC)


class BITMAPINFOHEADER(C.Structure):
    _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD), ("biBitCount", W.WORD),
                ("biCompression", W.DWORD), ("_rest", W.DWORD * 5)]


@dataclass(frozen=True)
class Picture:
    data: bytes  # JPEG
    size: tuple[int, int]
    rect: Rect  # what it shows, in screen pixels


# ---- reading the screen ------------------------------------------------------------------------------------------------
@contextmanager
def reading(rect: Rect, size: tuple[int, int]) -> Iterator[np.ndarray]:
    """That part of the screen at *size*, as one number for each pixel, that is the same for the same colour. It is read
    into the same memory each time that `next` is called on what this gives. Only this part is read: copying all of a
    large screen takes ten times as long as copying a window."""
    screen = user32.GetDC(None)
    memory = gdi32.CreateCompatibleDC(screen)
    bits, width, height = C.c_void_p(), *size
    header = BITMAPINFOHEADER(C.sizeof(BITMAPINFOHEADER), width, -height, 1, 32)
    bitmap = gdi32.CreateDIBSection(memory, C.byref(header), 0, C.byref(bits), None, 0)
    before = gdi32.SelectObject(memory, bitmap) if bitmap else None

    def frames() -> Iterator[np.ndarray]:
        pixels = np.frombuffer((C.c_uint32 * (width * height)).from_address(bits.value), np.uint32).reshape(height, width)
        while True:
            if not gdi32.StretchBlt(memory, 0, 0, width, height, screen, *rect, 0x00CC0020):  # copy
                raise OSError("Windows did not let the screen be read; it may be locked")
            gdi32.GdiFlush()
            yield pixels

    try:
        if not bitmap:
            raise OSError("there is no memory for a picture of the screen")
        gdi32.SetStretchBltMode(memory, 3)  # leave pixels out, and do not mix them
        yield frames()
    finally:
        if bitmap:
            gdi32.SelectObject(memory, before)
            gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(memory)
        user32.ReleaseDC(None, screen)


def grab(rect: Rect) -> Image.Image:
    with reading(rect, (rect.w, rect.h)) as frames:
        return Image.frombuffer("RGB", (rect.w, rect.h), next(frames), "raw", "BGRX", 0, 1)


# ---- pictures ----------------------------------------------------------------------------------------------------------
def shot(rect: Rect, layers: Iterable[tuple[Rect, bool]] | None = None) -> tuple[Image.Image, Rect]:
    """The pixels as they are, and which part of the screen they show. *layers*: parts of the screen, back to front, and
    whether each may be seen. What is in none of them is black. Without layers everything may be seen."""
    rect = rect.meet(win32.virtual_screen()) or rect
    image = grab(rect)
    if layers is not None:  # before anything is made smaller, which would mix a pixel with its neighbours
        mask = Image.new("L", image.size, 0)
        for part, shown in layers:
            if seen := part.meet(rect):
                mask.paste(255 if shown else 0,
                           (seen.x - rect.x, seen.y - rect.y, seen.right - rect.x, seen.bottom - rect.y))
        image = Image.composite(image, Image.new("RGB", image.size), mask)
    return image, rect


def fits(width: int, height: int, max_side: int = MAX_SIDE) -> tuple[int, int]:
    """The size to send. A picture that a model still makes smaller itself would shift every X,Y that it names."""
    longer = max(width, height)
    for side in range(min(max_side, longer), 0, -1):
        w, h = max(1, round(width * side / longer)), max(1, round(height * side / longer))
        if math.ceil(w / PATCH) * math.ceil(h / PATCH) <= PATCHES:
            return w, h
    raise AssertionError


def smaller(image: Image.Image, size: tuple[int, int]) -> Image.Image:
    if size == image.size:
        return image
    if (whole := min(image.width // size[0], image.height // size[1])) > 1:
        image = image.reduce(whole)  # an average, three times as quick as doing all of it with the good filter
    return image.resize(size, Image.Resampling.LANCZOS)


def take(rect: Rect, max_side: int = MAX_SIDE, marks: Iterable[tuple[int, Rect]] = (),
         layers: Iterable[tuple[Rect, bool]] | None = None) -> Picture:
    image, rect = shot(rect, layers)
    image = smaller(image, fits(*image.size, max_side))
    marks = list(marks)
    if marks:
        draw_marks(image, rect, image.width / rect.w, marks)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=84)
    return Picture(out.getvalue(), image.size, rect)


def draw_marks(image: Image.Image, area: Rect, scale: float, marks: list[tuple[int, Rect]]) -> None:
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=11)
    for n, rect in marks:
        seen = rect.meet(area)
        if not seen:
            continue
        x, y = (seen.x - area.x) * scale, (seen.y - area.y) * scale
        draw.rectangle((x, y, x + seen.w * scale - 1, y + seen.h * scale - 1), outline=(255, 77, 46))
        _left, top, right, bottom = draw.textbbox((x + 2, y), str(n), font=font)
        draw.rectangle((x, top - 1, right + 2, bottom + 1), fill=(255, 77, 46))
        draw.text((x + 2, y), str(n), font=font, fill="white")


# ---- coming to rest ----------------------------------------------------------------------------------------------------
GLANCE = 640  # the longer side that is enough to see that something moves
TILE = 8
FEW, SHARE = 4, 0.002  # so many tiles, or of a large part this share of them: a blinking caret or a small spinner is no more
QUIET_S = 0.065  # nothing has changed for so long: an app draws again sooner than this while it is at it
RESTLESS_S = 0.45  # what has changed all this time is a video or an animation, and will not stop
GAP_S = 0.2  # and a video may show the same picture twice
FRAME_S = 0.02
REMEMBERED_S = 30.0


class Motion:
    """Where a part of the screen has changed, and when. Only arithmetic on the pictures that it is given."""

    def __init__(self, first: np.ndarray, now: float, restless: np.ndarray | None = None) -> None:
        self.last = first.copy()
        self.rows, self.columns = (np.arange(0, n, TILE) for n in first.shape)
        shape = len(self.rows), len(self.columns)
        self.changed = np.full(shape, -math.inf)  # when each tile last changed
        self.since = np.full(shape, math.inf)  # and since when it has not stopped doing so
        if restless is not None and restless.shape == shape:
            self.since[restless] = -math.inf  # it was so a moment ago: no need to find out again
            self.changed[restless] = now
        self.few = max(FEW, SHARE * self.changed.size)

    def see(self, frame: np.ndarray, now: float) -> None:
        differs = frame != self.last
        if differs.any():
            tiles = np.add.reduceat(np.add.reduceat(differs, self.rows, 0, np.uint32), self.columns, 1) > 1
            begins = tiles & (now - self.changed > GAP_S)
            self.since[begins] = now
            self.changed[tiles] = now
            np.copyto(self.last, frame)

    def restless(self, now: float) -> np.ndarray:
        return (now - self.changed <= GAP_S) & (now - self.since >= RESTLESS_S)

    def calm(self, now: float) -> bool:
        moving = (now - self.changed < QUIET_S) & ~self.restless(now)
        return int(moving.sum()) <= self.few


_restless: tuple[Rect, float, np.ndarray] | None = None  # what would not stop, the last time that this part was looked at


def _glance(rect: Rect) -> tuple[Rect, tuple[int, int]]:
    rect = rect.meet(win32.virtual_screen()) or rect
    scale = min(1.0, GLANCE / max(rect.w, rect.h, 1))
    return rect, (max(1, round(rect.w * scale)), max(1, round(rect.h * scale)))


def settle(rect: Rect, timeout: float = 1.5, react: float = 0.12) -> bool:
    """Wait until that part of the screen has stopped changing, and at least for *react*, so that the app can begin. A
    caret, a small spinner, and what goes on moving by itself, such as a video, do not count."""
    global _restless
    rect, size = _glance(rect)
    began = now = time.monotonic()
    known = _restless[2] if _restless and _restless[0] == rect and began - _restless[1] < REMEMBERED_S else None
    try:
        with reading(rect, size) as frames:
            motion, calm = Motion(next(frames), began, known), False
            while not calm and now - began < timeout:
                time.sleep(max(0.0, FRAME_S - (time.monotonic() - now)))
                now = time.monotonic()
                motion.see(next(frames), now)
                calm = now - began >= max(react, QUIET_S) and motion.calm(now)
            _restless = (rect, now, motion.restless(now))
            return calm
    except OSError:  # nothing can be seen now, as while Windows asks for permission: then only time can pass
        time.sleep(min(timeout, 0.3))
        return False


def stirs(rect: Rect, timeout: float) -> bool:
    """Whether anything more than a caret changes there before the time is up. Returns as soon as it does."""
    rect, size = _glance(rect)
    began = now = time.monotonic()
    known = _restless[2] if _restless and _restless[0] == rect and began - _restless[1] < REMEMBERED_S else None
    try:
        with reading(rect, size) as frames:
            motion = Motion(next(frames), began, known)
            while now - began < timeout:
                time.sleep(max(0.0, FRAME_S - (time.monotonic() - now)))
                now = time.monotonic()
                motion.see(next(frames), now)
                if not motion.calm(now):
                    return True
    except OSError:
        time.sleep(min(timeout, 0.3))
    return False


def watch(rect: Rect, timeout: float, quiet: float, meanwhile: Callable[[], None],
          hidden: Callable[[], bool] = lambda: False) -> bool | None:
    """Until nothing there has changed for *quiet* seconds, or with 0 until something changes. False when the time is up.
    Everything counts, also a small spinner or a number that goes up: what waits for a render must not take that for the
    end. Only a blinking caret does not. *meanwhile* runs between two looks and may raise. *hidden*: whether something else
    shows there now. That is not looked at, rest begins anew after it, and None says that it was so when the time was up."""
    rect, size = _glance(rect)
    began = back = time.monotonic()
    with reading(rect, size) as frames:
        changes, clear = None, not hidden()
        while True:
            frame = next(frames) if clear and time.monotonic() >= back else None
            was, clear, now = clear, not hidden(), time.monotonic()
            if clear and not was:
                back = now + FADES_S
                if changes:
                    changes.at = back
            if frame is not None and clear:
                if changes is None:
                    changes = Changes(frame, now)
                else:
                    changes.see(frame, now)
                if now - changes.at >= quiet if quiet else changes.sure:
                    return True
            if now - began >= timeout:
                if changes is None or not clear or now < back:
                    return None
                if quiet or not changes.doubt:  # what is in doubt is known in a moment
                    return False
            time.sleep(0.05)
            meanwhile()


FADES_S = 0.4  # a window that closes can still be seen for a moment
CELL = 12, 24  # pixels: a caret is no larger than this, also the kind that covers a whole letter
BLINK_S = 1.3  # and how long it takes to come back


class Changes:
    """When a part of the screen last changed. A caret is told by this: something small that goes, and comes back just as
    it was. A bar that grows, a spinner or a number that counts is as small, and does not come back."""

    def __init__(self, first: np.ndarray, now: float) -> None:
        self.last, self.at, self.sure = first.copy(), now, False
        self.caret: tuple[slice, slice] | None = None
        self.doubt: tuple[np.ndarray, tuple[slice, slice], float, float] | None = None  # before it, where, when, and `at`

    def see(self, frame: np.ndarray, now: float) -> None:
        differs = frame != self.last
        if self.caret:
            differs[self.caret] = False
        if differs.any():
            rows, columns = (np.flatnonzero(differs.any(axis=n)) for n in (1, 0))
            where = slice(int(rows[0]), int(rows[-1]) + 1), slice(int(columns[0]), int(columns[-1]) + 1)
            if self.doubt and self.doubt[1] == where and np.array_equal(frame, self.doubt[0]):
                self.caret, self.at, self.doubt = where, self.doubt[3], None
            else:
                small = columns[-1] - columns[0] < CELL[0] and rows[-1] - rows[0] < CELL[1]
                small = small and self.caret is None and self.doubt is None
                self.sure = self.sure or not small
                self.doubt = (self.last, where, now, self.at) if small else None
                self.at = now
            self.last = frame.copy()
        elif self.doubt and now - self.doubt[2] > BLINK_S:
            self.sure, self.doubt = True, None
