"""Draws over the screen: rings, arrows and words that the mouse goes straight through."""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QGuiApplication, QPainter, QPainterPath, QPen, QScreen
from PySide6.QtWidgets import QWidget

from wingsuit import placement, theme, win32
from wingsuit.controls import breakable
from wingsuit.engine import Mark, Unseen, around
from wingsuit.theme import DARK, spectrum
from wingsuit.win32 import Monitor, Rect

ACCENT = "#ff4d8d"
THROUGH = (Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
           | Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus
           | Qt.WindowType.NoDropShadowWindowHint)
APPEAR_S = 0.4
GONE_AFTER_S = 0.7  # apps drop and rebuild their controls while they redraw
STALE_S = 3.0  # an app that does not answer for so long may show something else at that place
UNSEEN_S = 30  # for so long it may be out of sight and come back
SCREENS_S = 0.5
FREE = ("text", "arrow", "draw")  # these go from point to point, and not around something
TEXT = Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop


@dataclass
class Drawn:
    mark: Mark
    born: float = field(default_factory=time.monotonic)
    rect: Rect | None = None  # where the thing it belongs to is now
    shift: tuple[int, int] = (0, 0)
    missing: float = 0  # since when that thing is gone
    unseen: float = 0  # since when it is out of sight, or the app does not answer
    checked: float = field(default_factory=time.monotonic)  # when the app last answered
    home: Monitor | None = None  # the monitor that it is on
    label: Rect | None = None
    side: int = -1  # where the label was put

    @property
    def scale(self) -> float:
        return self.home.scale if self.home else 1.0

    def hidden(self, now: float) -> bool:
        return bool(self.missing or self.unseen) or now - self.checked > STALE_S

    def over(self, now: float) -> bool:
        return bool((self.mark.seconds and now - self.born > self.mark.seconds)
                    or (self.missing and now - self.missing > GONE_AFTER_S)
                    or (self.unseen and now - self.unseen > UNSEEN_S) or now - self.checked > UNSEEN_S)


def pair(screens: Sequence[QScreen], monitors: Sequence[Monitor]) -> list[tuple[QScreen, Monitor]]:
    """Qt's screens and those of Windows. Both begin at the same pixel; the names can differ."""
    found = []
    for screen in screens:
        at = screen.geometry()
        if monitor := next((m for m in monitors if (m.rect.x, m.rect.y) == (at.x(), at.y())),
                           next((m for m in monitors if m.name == screen.name()), None)):
            found.append((screen, monitor))
    return found


class Overlay(QObject):
    """*where* finds the thing a mark belongs to. It asks the app, which can take long, so a thread of its own does."""

    moved = Signal()

    def __init__(self, where: Callable[[Mark], Rect | None], recordable: bool = False,
                 bar: Callable[[], Rect | None] = lambda: None) -> None:
        super().__init__()
        self.where, self.recordable, self.bar = where, recordable, bar
        self.monitors: list[Monitor] = []
        self._screens_at = 0.0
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
        self._lay_sheets()
        for sheet in self.sheets:
            hide_from_capture(sheet, not self.recordable)
            sheet.show()
        self._timer.start()
        self._work.set()

    def _lay_sheets(self) -> bool:
        """One for each monitor. Laid anew when a monitor came, went, or has another size or scale."""
        self._screens_at, monitors = time.monotonic(), win32.monitors()
        if self.sheets and monitors == self.monitors:
            return False
        self._drop_sheets()
        self.monitors = monitors
        self.sheets = [Sheet(self, screen, monitor) for screen, monitor in pair(QGuiApplication.screens(), monitors)]
        return True

    def _drop_sheets(self) -> None:
        for sheet in self.sheets:
            sheet.close()
            sheet.deleteLater()
        self.sheets = []

    def clear(self) -> None:
        self.drawn = []
        self._timer.stop()
        self._work.clear()
        self._drop_sheets()

    def shown(self) -> list[Drawn]:
        now = time.monotonic()
        return [d for d in self.drawn if not d.hidden(now)]

    def _tick(self) -> None:
        now = time.monotonic()
        self.drawn = [d for d in self.drawn if not d.over(now)]
        if not self.drawn:
            self.clear()
        elif now - self._screens_at > SCREENS_S and self._lay_sheets():
            for sheet in self.sheets:
                hide_from_capture(sheet, not self.recordable)
                sheet.show()
        bar = self.bar()
        arrange(self.shown(), self.monitors, [bar] if bar else [])
        for sheet in self.sheets:
            sheet.refresh()

    def _follow(self) -> None:
        while True:
            self._work.wait()
            for d in list(self.drawn):
                try:
                    at = self.where(d.mark)
                except Unseen:
                    d.unseen, d.checked = d.unseen or time.monotonic(), time.monotonic()
                    continue
                except Exception:  # noqa: BLE001  (the app is busy, or closing: this thread has to go on for the others)
                    d.unseen = d.unseen or time.monotonic()
                    continue
                d.checked = time.monotonic()
                if at is None:
                    d.missing = d.missing or time.monotonic()
                    continue
                if d.mark.control:
                    d.rect = at
                elif d.mark.frame:
                    d.shift = (at.x - d.mark.frame.x, at.y - d.mark.frame.y)
                d.missing = d.unseen = 0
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
        for d in self.overlay.shown():
            if d.mark.kind == "spotlight":
                area = QRectF(*self.monitor.rect)
                break
            area = area.united(outline(d))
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
        for d in self.overlay.shown():
            paint(painter, d, self.monitor.rect)


def hide_from_capture(widget: QWidget, hide: bool) -> None:
    """So that a picture shows the model the app itself, without the arrows and the bar on top of it."""
    win32.user32.SetWindowDisplayAffinity(int(widget.winId()), 0x11 if hide else 0)


# ---- painting ---------------------------------------------------------------------------------------------------------
def color_of(text: str, otherwise: str) -> QColor:
    color = QColor(text) if text else QColor(otherwise)
    return color if color.isValid() else QColor(otherwise)


def extent(d: Drawn) -> Rect:
    """The thing itself, where it is now."""
    r = d.rect if d.mark.control and d.rect else d.mark.rect
    if r is None:
        xs, ys = [p[0] for p in d.mark.points], [p[1] for p in d.mark.points]
        r = Rect(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
    return r if d.mark.control else Rect(r.x + d.shift[0], r.y + d.shift[1], r.w, r.h)


def shape(d: Drawn) -> QRectF:
    """The rectangle around what the mark goes around."""
    r, scale = extent(d), d.scale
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


def outline(d: Drawn) -> QRectF:
    area, s = shape(d), d.scale
    if d.label:
        area = area.united(QRectF(*d.label))
    return area.adjusted(-60 * s, -60 * s, 60 * s, 60 * s)


def whole(r: QRectF) -> Rect:
    x, y = math.floor(r.left()), math.floor(r.top())
    return Rect(x, y, math.ceil(r.right()) - x, math.ceil(r.bottom()) - y)


def taken_by(d: Drawn) -> Rect:
    """The mark and the thing itself, as a ring is often smaller than its button. Of a page or a canvas only the ring:
    a label beside all of that would be far away."""
    ring, thing, s = whole(shape(d)), extent(d), d.scale
    return around(ring, thing) if thing.w <= 600 * s and thing.h <= 120 * s else ring


def arrange(drawn: list[Drawn], monitors: Sequence[Monitor], taken: Sequence[Rect]) -> None:
    """Give each label its place, on the one monitor that its mark is on. *taken*: where the bar is."""
    for d in drawn:
        d.home = placement.home(extent(d), monitors)
    labels, obstacles = list(taken), {id(d): in_the_way(d) for d in drawn}
    for d in sorted(drawn, key=lambda d: d.mark.kind != "text"):  # words of their own stay where they were put
        d.label = None
        if not d.mark.text or not d.home:
            continue
        s = d.scale
        (w, h), edge = label_size(d, d.home), round(8 * s)
        if d.mark.kind == "text":
            x, y = d.mark.points[0]
            d.label = placement.clamp(Rect(x + d.shift[0], y + d.shift[1], w, h), d.home.work, edge)
        else:
            target = taken_by(d)
            if d.mark.kind in FREE:
                start = points_of(d)[0]
                target = Rect(round(start.x()), round(start.y()), 1, 1).grow(round(6 * s))
            others = [r for o in drawn if o is not d or d.mark.kind in FREE for r in obstacles[id(o)]]
            d.label, d.side = placement.beside(target, w, h, d.home.work, [*labels, *others], round(16 * s), edge, d.side)
        labels.append(d.label)


def in_the_way(d: Drawn) -> list[Rect]:
    """What no label should cover: the thing a mark is around, or the line that it draws."""
    if d.mark.kind == "text":
        return []
    if d.mark.kind not in FREE:
        return [taken_by(d)]
    points = points_of(d)
    path = arrow_path(*points[:2]) if d.mark.kind == "arrow" else smooth_path(points)
    length = path.length()
    # All along it, and close together at its start: its own label goes there, and would fit between two of the others.
    along = [length * i / 6 for i in range(1, 7)] + [24 * d.scale * i for i in range(1, 7)]
    line = [path.pointAtPercent(path.percentAtLength(min(at, length))) for at in along]
    return [Rect(round(p.x()), round(p.y()), 1, 1).grow(round(8 * d.scale)) for p in line]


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
    """A light and a dark edge under the colour keep it visible on any background."""
    t = theme.current()
    edges = (((QColor(t.back), width + 6), (QColor(t.accent), width + 1)) if t.plain else
             ((QColor(0, 0, 0, 90), width + 5), (QColor(255, 255, 255, 210), width + 3), (color, width)))
    for tint, wide in edges:
        p.setPen(QPen(tint, wide, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)


def paint(p: QPainter, d: Drawn, sheet: Rect) -> None:
    m, s, age, still = d.mark, d.scale, time.monotonic() - d.born, win32.reduced_motion()
    done = 1.0 if still else min(1.0, age / APPEAR_S)
    done = 1 - (1 - done) ** 3
    color, width = color_of("" if theme.current().plain else m.color, ACCENT), 4 * s
    area = shape(d)
    if m.kind == "point":
        for offset in () if still else (0.0, 0.5):  # two rings that spread out and fade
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
            dark.addRect(QRectF(*sheet))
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
    if d.label:
        paint_label(p, d, d.label, done)


def label_font(d: Drawn, scale: float) -> QFont:
    font = QFont("Segoe UI Variable Text")
    font.setStyleHint(QFont.StyleHint.SansSerif)
    font.setPixelSize(round((d.mark.size or (24 if d.mark.kind == "text" else 17)) * scale))
    font.setWeight(QFont.Weight.DemiBold if d.mark.kind == "text" else QFont.Weight.Medium)
    return font


def label_size(d: Drawn, monitor: Monitor) -> tuple[int, int]:
    """Wider than usual when it would be too high for the monitor otherwise."""
    s, area = monitor.scale, monitor.work
    pad, most = 12 * s, area.w - 16 * s
    metrics = QFontMetricsF(label_font(d, s))
    w = h = 0
    for wide in ((620 if d.mark.kind == "text" else 360) * s, 620 * s, most):
        room = QRectF(0, 0, min(wide, most) - 2 * pad, 100_000)
        words = metrics.boundingRect(room, TEXT, breakable(d.mark.text))
        w, h = math.ceil(words.width() + 2 * pad) + 1, math.ceil(words.height() + 1.5 * pad) + 1
        if h <= area.h - 16 * s:
            break
    return w, h


def label_colors(mark: Mark) -> tuple[QColor, QColor, QColor]:
    """The background, the words and the edge. A colour that could not be read on the background is not used."""
    t = theme.current()
    if t.plain:
        return QColor(t.back), QColor(t.ink), QColor(t.ink)
    back = color_of(mark.back, DARK.back)
    ink = max((QColor("#18181b"), QColor("#ffffff")), key=lambda c: theme.contrast(c, back))
    if mark.kind == "text" and mark.color and theme.contrast(wanted := color_of(mark.color, ink.name()), back) >= 4.5:
        ink = wanted
    edge = QColor(ink)
    edge.setAlpha(90)
    return back, ink, edge


def paint_label(p: QPainter, d: Drawn, at: Rect, done: float) -> None:
    s, box, (back, ink, edge) = d.scale, QRectF(*at), label_colors(d.mark)
    p.setOpacity(done)
    path = QPainterPath()
    path.addRoundedRect(box, 10 * s, 10 * s)
    p.setPen(QPen(edge, (2 if theme.current().plain else 1.2) * s))
    p.setBrush(back)
    p.drawPath(path)
    p.setPen(ink)
    p.setFont(label_font(d, s))
    p.drawText(box.adjusted(12 * s, 9 * s, -12 * s + 1, -9 * s + 1), TEXT, breakable(d.mark.text))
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
