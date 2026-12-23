"""Pictures of the screen, sized for a model. What their pixels stand for is in observe.py."""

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


@dataclass(frozen=True)
class Picture:
    data: bytes  # JPEG
    size: tuple[int, int]
    rect: Rect  # what it shows, in screen pixels


def grab(rect: Rect) -> Image.Image:
    return ImageGrab.grab(bbox=(rect.x, rect.y, rect.right, rect.bottom), all_screens=True).convert("RGB")


def take(rect: Rect, max_side: int = MAX_SIDE, marks: Iterable[tuple[int, Rect]] = (),
         layers: Iterable[tuple[Rect, bool]] | None = None) -> Picture:
    """*layers*: parts of the screen, back to front, and whether each may be seen. What is in none of them is black.
    Without layers everything may be seen."""
    rect = rect.meet(win32.virtual_screen()) or rect
    image = grab(rect)
    if layers is not None:  # before anything is made smaller, which would mix a pixel with its neighbours
        mask = Image.new("L", image.size, 0)
        for part, shown in layers:
            if seen := part.meet(rect):
                mask.paste(255 if shown else 0,
                           (seen.x - rect.x, seen.y - rect.y, seen.right - rect.x, seen.bottom - rect.y))
        image = Image.composite(image, Image.new("RGB", image.size), mask)
    scale = min(1.0, max_side / max(image.size))
    if scale < 1:
        image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    marks = list(marks)
    if marks:
        draw_marks(image, rect, scale, marks)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=84)
    return Picture(out.getvalue(), image.size, rect)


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
