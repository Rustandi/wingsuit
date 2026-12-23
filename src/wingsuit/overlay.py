"""Draws over the screen: rings, arrows and words that the mouse goes straight through."""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen, QScreen
from PySide6.QtWidgets import QWidget

from wingsuit import win32
from wingsuit.engine import Mark
from wingsuit.theme import DARK, spectrum
from wingsuit.win32 import Monitor, Rect

ACCENT = "#ff4d8d"
THROUGH = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
           | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus
           | Qt.WindowType.NoDropShadowWindowHint)
APPEAR_S = 0.4
GONE_AFTER_S = 0.7  # apps drop and rebuild their controls while they redraw
TEXT = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop


@dataclass
class Drawn:
    mark: Mark
    born: float = field(default_factory=time.monotonic)
    rect: Rect | None = None  # where the thing it belongs to is now
    shift: tuple[int, int] = (0, 0)
    missing: float = 0  # since when that thing cannot be found
    hidden: bool = False


class Overlay(QObject):
    """*where* finds the thing a mark belongs to. It asks the app, which can take long, so a thread of its own does."""

    moved = Signal()

    def __init__(self, where: Callable[[Mark], Rect | None], recordable: bool = False) -> None:
        super().__init__()
        self.where, self.recordable = where, recordable
        self.drawn: list[Drawn] = []
        self.sheets: list[Sheet] = []
        self.halo = Halo(self)
        self._timer = QTimer(self, interval=33)
        self._timer.timeout.connect(self._tick)
        self.moved.connect(self._tick)
        self._work = threading.Event()
        threading.Thread(target=self._follow, name="wingsuit-overlay", daemon=True).start()

    def show(self, mark: Mark) -> None:
        # The next arrow replaces the last one; words and shapes are kept until `clear`, to build up a drawing.
        if mark.kind in ("point", "spotlight"):
            self.drawn = [d for d in self.drawn if d.mark.kind not in ("point", "spotlight")]
        self.drawn.append(Drawn(mark, rect=mark.rect))
        if not self.sheets:
            by_name = {m.name: m for m in win32.monitors()}
            for screen in QGuiApplication.screens():
                if monitor := by_name.get(screen.name()):
                    self.sheets.append(Sheet(self, screen, monitor))
        for sheet in self.sheets:
            hide_from_capture(sheet, not self.recordable)
            sheet.show()
        self._timer.start()
        self._work.set()

    def clear(self) -> None:
        self.drawn = []
        self._timer.stop()
        self._work.clear()
        for sheet in self.sheets:
            sheet.close()
            sheet.deleteLater()
        self.sheets = []

    def _tick(self) -> None:
        now = time.monotonic()
        self.drawn = [d for d in self.drawn if not (d.mark.seconds and now - d.born > d.mark.seconds)
                      and not (d.missing and now - d.missing > GONE_AFTER_S)]
        if not self.drawn:
            self.clear()
        for sheet in self.sheets:
            sheet.refresh()

    def _follow(self) -> None:
        while True:
            self._work.wait()
            for d in list(self.drawn):
                at = self.where(d.mark)
                if at is None:
                    d.missing = d.missing or time.monotonic()
                    d.hidden = True
                    continue
                d.missing, d.hidden = 0, False
                if d.mark.control:
                    d.rect = at
                elif d.mark.frame:
                    d.shift = (at.x - d.mark.frame.x, at.y - d.mark.frame.y)
            time.sleep(0.08)


class Sheet(QWidget):
    """A see-through window over one monitor, there only while something is drawn."""

    def __init__(self, overlay: Overlay, screen: QScreen, monitor: Monitor) -> None:
        super().__init__(None, THROUGH)
        self.overlay, self.monitor = overlay, monitor
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setScreen(screen)
        self.setGeometry(screen.geometry())
        self._painted = QRectF()

    def refresh(self) -> None:
        """Repaint only what is drawn: a whole 4K sheet thirty times a second would cost a processor core."""
        area = QRectF()
        for d in self.overlay.drawn:
            if d.mark.kind == "spotlight":
                area = QRectF(*self.monitor.rect)
                break
            area = area.united(outline(d, self.monitor))
        both = area.united(self._painted)
        self._painted = area
        ratio = self.devicePixelRatioF()
        x, y = both.x() - self.monitor.rect.x, both.y() - self.monitor.rect.y
        self.update(QRect(math.floor(x / ratio) - 2, math.floor(y / ratio) - 2, math.ceil(both.width() / ratio) + 4,
                          math.ceil(both.height() / ratio) + 4))

    def paintEvent(self, _: object) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(1 / self.devicePixelRatioF(), 1 / self.devicePixelRatioF())  # from here on: screen pixels
        painter.translate(-self.monitor.rect.x, -self.monitor.rect.y)
        for d in self.overlay.drawn:
            if not d.hidden:
                paint(painter, d, self.monitor)


def hide_from_capture(widget: QWidget, hide: bool) -> None:
    """So that a picture shows the model the app itself, without the arrows and the bar on top of it."""
    win32.user32.SetWindowDisplayAffinity(int(widget.winId()), 0x11 if hide else 0)


# ---- painting ---------------------------------------------------------------------------------------------------------
def color_of(text: str, otherwise: str) -> QColor:
    color = QColor(text) if text else QColor(otherwise)
    return color if color.isValid() else QColor(otherwise)


def shape(d: Drawn, scale: float) -> QRectF:
    """The rectangle around what the mark goes around."""
    r = d.rect if d.mark.control and d.rect else d.mark.rect
    if r is None:
        xs, ys = [p[0] for p in d.mark.points], [p[1] for p in d.mark.points]
        r = Rect(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
    if not d.mark.control:
        r = Rect(r.x + d.shift[0], r.y + d.shift[1], r.w, r.h)
    if d.mark.kind == "point":
        size = min(max(min(r.w, r.h) + 18 * scale, 40 * scale), 110 * scale)
        x, y = r.center
        return QRectF(x - size / 2, y - size / 2, size, size)
    if d.mark.kind == "circle":
        dx, dy = r.w * 0.07 + 14 * scale, r.h * 0.2 + 11 * scale
        return QRectF(r.x - dx, r.y - dy, r.w + 2 * dx, r.h + 2 * dy)
    if d.mark.kind in ("box", "spotlight"):
        return QRectF(r.x, r.y, r.w, r.h).adjusted(-6 * scale, -6 * scale, 6 * scale, 6 * scale)
    return QRectF(r.x, r.y, r.w, r.h)


def outline(d: Drawn, monitor: Monitor) -> QRectF:
    s = monitor.scale
    area = shape(d, s)
    if d.mark.text:
        area = area.united(label_place(d, monitor)[0])
    return area.adjusted(-60 * s, -60 * s, 60 * s, 60 * s)


def points_of(d: Drawn) -> list[QPointF]:
    return [QPointF(x + d.shift[0], y + d.shift[1]) for x, y in d.mark.points]


def arrow_path(start: QPointF, end: QPointF) -> QPainterPath:
    dx, dy = end.x() - start.x(), end.y() - start.y()
    path = QPainterPath(start)
    path.quadTo(QPointF((start.x() + end.x()) / 2 - dy * 0.16, (start.y() + end.y()) / 2 + dx * 0.16), end)
    return path


def smooth_path(points: list[QPointF]) -> QPainterPath:
    path = QPainterPath(points[0])
    for i in range(len(points) - 1):
        before, a, b = points[max(i - 1, 0)], points[i], points[i + 1]
        after = points[min(i + 2, len(points) - 1)]
        path.cubicTo(a + (b - before) / 6, b - (after - a) / 6, b)
    return path


def pen_circle(area: QRectF) -> QPainterPath:
    """Drawn as by hand: it starts and ends at the top left and overlaps itself a little."""
    path = QPainterPath()
    for i in range(101):
        turn = math.radians(-120 + 3.8 * i)
        grow = 1 + 0.05 * (i / 100 - 0.5)
        point = QPointF(area.center().x() + area.width() / 2 * grow * math.cos(turn),
                        area.center().y() + area.height() / 2 * grow * math.sin(turn))
        path.lineTo(point) if i else path.moveTo(point)
    return path


def part(path: QPainterPath, done: float) -> QPainterPath:
    if done >= 1:
        return path
    cut = QPainterPath(path.pointAtPercent(0))
    steps = max(2, round(60 * done))
    for i in range(1, steps + 1):
        cut.lineTo(path.pointAtPercent(path.percentAtLength(path.length() * done * i / steps)))
    return cut


def stroke(p: QPainter, path: QPainterPath, color: QColor, width: float) -> None:
    """A light edge under the colour keeps it visible on any background."""
    for tint, wide in ((QColor(255, 255, 255, 170), width + 3), (color, width)):
        p.setPen(QPen(tint, wide, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)


def paint(p: QPainter, d: Drawn, monitor: Monitor) -> None:
    m, s, age = d.mark, monitor.scale, time.monotonic() - d.born
    done = min(1.0, age / APPEAR_S)
    done = 1 - (1 - done) ** 3
    color, width = color_of(m.color, ACCENT), 4 * s
    area = shape(d, s)
    if m.kind == "point":
        for offset in (0.0, 0.5):  # two rings that spread out and fade
            wave = (age / 1.6 + offset) % 1
            ring = QColor(color)
            ring.setAlphaF(0.55 * (1 - wave))
            p.setPen(QPen(ring, 3 * s))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(area.center(), area.width() / 2 + 26 * s * wave, area.height() / 2 + 26 * s * wave)
        start = 1 + 0.6 * (1 - done)
        path = QPainterPath()
        path.addEllipse(area.center(), area.width() / 2 * start, area.height() / 2 * start)
        stroke(p, path, color, width)
    elif m.kind == "circle":
        stroke(p, part(pen_circle(area), done), color, width)
    elif m.kind in ("box", "spotlight"):
        path = QPainterPath()
        path.addRoundedRect(area, 9 * s, 9 * s)
        if m.kind == "spotlight":
            dark = QPainterPath()
            dark.addRect(QRectF(*monitor.rect))
            p.fillPath(dark.subtracted(path), QColor(8, 8, 12, round(165 * done)))
        stroke(p, path, color, 3 * s)
    elif m.kind == "arrow":
        path = arrow_path(*points_of(d)[:2])
        shown = part(path, done)
        end, angle = shown.currentPosition(), math.radians(path.angleAtPercent(min(0.999, done)))
        for side in (2.6, -2.6):
            shown.moveTo(end)
            shown.lineTo(end + QPointF(math.cos(angle + side) * 20 * s, -math.sin(angle + side) * 20 * s))
        stroke(p, shown, color, width)
    elif m.kind == "draw":
        stroke(p, part(smooth_path(points_of(d)), done), color, width)
    if m.text:
        paint_label(p, d, monitor, done)


def label_font(d: Drawn, scale: float) -> QFont:
    font = QFont("Segoe UI Variable Text")
    font.setStyleHint(QFont.StyleHint.SansSerif)
    font.setPixelSize(round((d.mark.size or (24 if d.mark.kind == "text" else 17)) * scale))
    font.setWeight(QFont.Weight.DemiBold if d.mark.kind == "text" else QFont.Weight.Medium)
    return font


def label_place(d: Drawn, monitor: Monitor) -> tuple[QRectF, QRectF]:
    """The label and the words in it: beside the shape, where there is room for it on the screen."""
    s, screen = monitor.scale, QRectF(*monitor.work)
    pad, gap = 12 * s, 16 * s
    room = QRectF(0, 0, (620 if d.mark.kind == "text" else 360) * s, 4000 * s)
    words = QFontMetricsF(label_font(d, s)).boundingRect(room, TEXT, d.mark.text)
    w, h = math.ceil(words.width()) + 2 * pad, math.ceil(words.height()) + 1.5 * pad
    if d.mark.kind == "text":
        at = points_of(d)[0]
        places = [QRectF(at.x(), at.y(), w, h)]
    elif d.mark.kind in ("arrow", "draw"):
        start = points_of(d)[0]
        end = points_of(d)[-1]
        away = -1 if end.y() > start.y() else 1
        places = [QRectF(start.x() - w / 2, start.y() + (gap if away > 0 else -gap - h), w, h)]
    else:
        a = shape(d, s)
        middle = a.center()
        places = [QRectF(middle.x() - w / 2, a.bottom() + gap, w, h), QRectF(middle.x() - w / 2, a.top() - gap - h, w, h),
                  QRectF(a.right() + gap, middle.y() - h / 2, w, h), QRectF(a.left() - gap - w, middle.y() - h / 2, w, h)]
    inside = [clamp(place, screen) for place in places]
    blocked = shape(d, s) if d.mark.kind not in ("text", "arrow", "draw") else QRectF()
    box = next((b for b in inside if not b.intersects(blocked)), inside[0])
    return box, box.adjusted(pad, 0.75 * pad, -pad + 1, -0.75 * pad + 1)


def clamp(box: QRectF, screen: QRectF) -> QRectF:
    x = max(screen.left() + 8, min(box.x(), screen.right() - box.width() - 8))
    y = max(screen.top() + 8, min(box.y(), screen.bottom() - box.height() - 8))
    return QRectF(x, y, box.width(), box.height())


def paint_label(p: QPainter, d: Drawn, monitor: Monitor, done: float) -> None:
    box, words = label_place(d, monitor)
    back = color_of(d.mark.back, DARK.back)
    p.setOpacity(done)
    path = QPainterPath()
    path.addRoundedRect(box, 10 * monitor.scale, 10 * monitor.scale)
    p.setPen(QPen(QColor(255, 255, 255, 60), 1.2 * monitor.scale))
    p.setBrush(back)
    p.drawPath(path)
    light = back.lightnessF() > 0.6
    ink = QColor("#18181b" if light else "#ffffff")
    if d.mark.kind == "text" and d.mark.color:
        ink = color_of(d.mark.color, ink.name())
    p.setPen(ink)
    p.setFont(label_font(d, monitor.scale))
    p.drawText(words, TEXT, d.mark.text)
    p.setOpacity(1)


class Halo(QWidget):
    """A ring around the pointer while Wingsuit moves it, so nobody wonders why the mouse moves by itself."""

    SIZE = 54

    def __init__(self, overlay: Overlay) -> None:
        super().__init__(None, THROUGH)
        self.overlay = overlay
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.resize(self.SIZE, self.SIZE)
        self._away = QTimer(self, singleShot=True, interval=700)
        self._away.timeout.connect(self.hide)

    def follow(self, x: int, y: int) -> None:
        if not self.isVisible():
            self.show()
            hide_from_capture(self, not self.overlay.recordable)
        ratio = self.devicePixelRatioF()
        half = round(self.SIZE * ratio / 2)
        win32.user32.SetWindowPos(int(self.winId()), -1, x - half, y - half, 0, 0, 0x0001 | 0x0010)  # size, no focus
        self._away.start()

    def paintEvent(self, _: object) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ring = QRectF(self.rect()).adjusted(7, 7, -7, -7)
        p.setPen(QPen(QColor(255, 255, 255, 150), 6))
        p.drawEllipse(ring)
        p.setPen(QPen(spectrum(0, self.SIZE, self.SIZE, 0), 3.4))
        p.drawEllipse(ring)
