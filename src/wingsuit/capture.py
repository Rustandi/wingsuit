"""Pictures of the screen, sized for a model, that remember where each of their pixels came from."""

from __future__ import annotations

import io
import time
from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageGrab

from wingsuit import win32
from wingsuit.win32 import Rect

MAX_SIDE = 1568


@dataclass
class Picture:
    data: bytes  # JPEG
    size: tuple[int, int]
    rect: Rect  # what it shows, in screen pixels
    hwnd: int = 0  # the window it is of, and where that window was
    frame: Rect | None = None

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        sx = self.rect.x + (x + 0.5) * self.rect.w / self.size[0]
        sy = self.rect.y + (y + 0.5) * self.rect.h / self.size[1]
        if self.hwnd and self.frame:
            now = win32.frame(self.hwnd)  # the window may have been moved since
            sx, sy = sx + now.x - self.frame.x, sy + now.y - self.frame.y
        return int(sx), int(sy)


def grab(rect: Rect) -> Image.Image:
    return ImageGrab.grab(bbox=(rect.x, rect.y, rect.right, rect.bottom), all_screens=True).convert("RGB")


def take(rect: Rect, hwnd: int = 0, max_side: int = MAX_SIDE, marks: Iterable[tuple[int, Rect]] = (),
         hide: Iterable[Rect] = ()) -> Picture:
    """*hide*: parts of the screen that are blacked out."""
    rect = rect.meet(win32.virtual_screen()) or rect
    image = grab(rect)
    for part in hide:
        if seen := part.meet(rect):
            image.paste((0, 0, 0), (seen.x - rect.x, seen.y - rect.y, seen.right - rect.x, seen.bottom - rect.y))
    scale = min(1.0, max_side / max(image.size))
    if scale < 1:
        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    marks = list(marks)
    if marks:
        draw_marks(image, rect, scale, marks)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=84)
    return Picture(out.getvalue(), image.size, rect, hwnd, win32.frame(hwnd) if hwnd else None)


def draw_marks(image: Image.Image, area: Rect, scale: float, marks: list[tuple[int, Rect]]) -> None:
    """Each control's number, on its top left corner."""
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(12)
    for n, rect in marks:
        seen = rect.meet(area)
        if not seen:
            continue
        x, y = (seen.x - area.x) * scale, (seen.y - area.y) * scale
        draw.rectangle((x, y, x + seen.w * scale - 1, y + seen.h * scale - 1), outline=(255, 77, 46))
        _left, top, right, bottom = draw.textbbox((x + 2, y), str(n), font=font)
        draw.rectangle((x, top - 1, right + 2, bottom + 1), fill=(255, 77, 46))
        draw.text((x + 2, y), str(n), font=font, fill="white")


def settle(rect: Rect, timeout: float = 1.5, step: float = 0.07, calm: int = 2) -> bool:
    """Wait until that part of the screen stops changing. A blinking caret or a small spinner does not count."""
    rect = rect.meet(win32.virtual_screen()) or rect
    last, still, end = None, 0, time.monotonic() + timeout
    while time.monotonic() < end:
        now = np.asarray(grab(rect))[::6, ::6].astype(np.int16)
        if last is not None and last.shape == now.shape:
            moved = float((np.abs(now - last).max(axis=2) > 12).mean())
            still = still + 1 if moved < 0.002 else 0
            if still >= calm:
                return True
        last = now
        time.sleep(step)
    return False
