"""Colours, type and icons: Freehand's own, light and dark."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QByteArray, QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap, QTransform
from PySide6.QtSvg import QSvgRenderer

from wingsuit import win32

SPECTRUM = ("#ffc42e", "#ff8a2a", "#ff4a4a", "#ff4d8d", "#d43dd0", "#7a4dff")
FONT = '"Segoe UI Variable Text", "Segoe UI", sans-serif'


@dataclass(frozen=True)
class Theme:
    """Colours by what they are for. Text and shapes on *back* and *raised* have a contrast of 4.5:1 or more, *edge* and
    *focus* 3:1. No state is told by its colour alone."""
    back: str
    raised: str  # a part that stands out from it
    ink: str
    muted: str  # text that matters less
    hair: str  # only decoration
    edge: str  # the border of something to press or fill in
    accent: str
    on_accent: str
    focus: str
    running: str
    waiting: str
    stop: str
    success: str
    plain: bool = False  # a contrast theme of Windows: its colours only, and no spectrum


DARK = Theme("#1a1b21", "#2b2c34", "#fafaff", "#b7b9c8", "#393941", "#7d8092", "#bdaaff", "#17131f", "#bdaaff", "#bdaaff",
             "#ffce83", "#ffa7a4", "#83e5bc")
LIGHT = Theme("#ffffff", "#f1f2f7", "#232332", "#5c6172", "#dcdde6", "#7c8095", "#6942bc", "#ffffff", "#6942bc", "#6942bc",
              "#885916", "#b3383c", "#177460")

SHAPES = {
    "mic": '<rect x="7.4" y="2.5" width="5.2" height="9" rx="2.6"/><path d="M4.4 9.4a5.6 5.6 0 0 0 11.2 0M10 15v2.6"/>',
    "send": '<path d="M10 16V4.4M5 9.2l5-5 5 5"/>',
    "stop": '<rect x="5.6" y="5.6" width="8.8" height="8.8" rx="2" fill="COLOR"/>',
    "close": '<path d="M5.6 5.6l8.8 8.8M14.4 5.6l-8.8 8.8"/>',
    "settings": '<path d="M3 6.5h7.2M15 6.5h2M3 13.5h2M9.8 13.5H17"/><circle cx="12.6" cy="6.5" r="2.2"/>'
                '<circle cx="7.4" cy="13.5" r="2.2"/>',
    "new": '<path d="M10 4.4v11.2M4.4 10h11.2"/>',
    "outside": '<path d="M11.8 3.8h4.4v4.4M16 4l-6.6 6.6M14 11.8v3.2a1.4 1.4 0 0 1-1.4 1.4H5.2a1.4 1.4 0 0 1-1.4-1.4'
               'V7.6a1.4 1.4 0 0 1 1.4-1.4h3.2"/>',
    "pause": '<path d="M7 5v10M13 5v10"/>',
    "check": '<path d="M4 10.6l4 4 8-9"/>',
    "alert": '<path d="M10 3l7.6 13.4H2.4z"/><path d="M10 8v4M10 14.2v.1"/>',
    "shield": '<path d="M10 2.6l6 2.2v4.6c0 3.8-2.5 6.6-6 8-3.5-1.4-6-4.2-6-8V4.8z"/>',
    "point": '<path d="M4.6 3.4l11.2 5.8-4.8 1.6-2 4.8z"/>',
    "window": '<rect x="3" y="4" width="14" height="12" rx="2"/><path d="M3 7.6h14"/>',
    "text": '<path d="M4 6h12M4 10h12M4 14h7"/>',
    "more": '<path d="M5 10v.1M10 10v.1M15 10v.1" stroke-width="2.4"/>',
    "down": '<path d="M6 8l4 4 4-4"/>',
}


def contrast(a: QColor, b: QColor) -> float:
    """From 1, the same, to 21, black on white."""
    def light(color: QColor) -> float:
        parts = (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
                 for v in (color.redF(), color.greenF(), color.blueF()))
        return sum(weight * v for weight, v in zip((0.2126, 0.7152, 0.0722), parts, strict=True)) + 0.05
    x, y = light(a), light(b)
    return max(x, y) / min(x, y)


def windows_contrast() -> Theme:
    """The colours of the contrast theme that the person chose."""
    window, text, chosen, on_chosen = (win32.system_color(i) for i in (5, 8, 13, 14))
    return Theme(window, window, text, text, text, text, chosen, on_chosen, chosen, text, text, text, text, plain=True)


def current() -> Theme:
    if win32.high_contrast():
        return windows_contrast()
    return LIGHT if QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Light else DARK


class Watch(QObject):
    """Tells when Windows changes to light, dark or a contrast theme. Qt tells the first two; the last is looked up."""

    changed = Signal()

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._last = current()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self.check)
        timer = QTimer(self, interval=1000)
        timer.timeout.connect(self.check)
        timer.start()

    def check(self, *_: object) -> None:
        if (now := current()) != self._last:
            self._last = now
            self.changed.emit()


def picture(name: str, color: str, size: int, ratio: float = 1.0) -> QPixmap:
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 20 20" fill="none" stroke="COLOR" stroke-width="1.6" '
           f'stroke-linecap="round" stroke-linejoin="round">{SHAPES[name]}</svg>').replace("COLOR", color)
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return pixmap


def icon(name: str, color: str, off: str = "") -> QIcon:
    """*off*: the colour while its button is disabled. What Qt makes of the other one can hardly be seen."""
    made = QIcon()
    for ratio in (1.0, 1.5, 2.0, 3.0):
        made.addPixmap(picture(name, color, 20, ratio))
        made.addPixmap(picture(name, off or color, 20, ratio), QIcon.Mode.Disabled)
    return made


def wing(size: float) -> QPainterPath:
    """Someone in a wingsuit, seen from above."""
    path = QPainterPath(QPointF(10, 2.2))
    path.cubicTo(11.6, 5.4, 15.4, 9.6, 19, 13.4)
    path.cubicTo(16.4, 13.1, 14, 13.0, 12.4, 13.4)
    path.cubicTo(11.8, 15.2, 11.0, 16.8, 10, 18)
    path.cubicTo(9.0, 16.8, 8.2, 15.2, 7.6, 13.4)
    path.cubicTo(6, 13.0, 3.6, 13.1, 1, 13.4)
    path.cubicTo(4.6, 9.6, 8.4, 5.4, 10, 2.2)
    return QTransform.fromScale(size / 20, size / 20).map(path)


def spectrum(x0: float, y0: float, x1: float, y1: float) -> QLinearGradient:
    gradient = QLinearGradient(x0, y0, x1, y1)
    for i, color in enumerate(SPECTRUM):
        gradient.setColorAt(i / (len(SPECTRUM) - 1), QColor(color))
    return gradient


def logo(size: int, ratio: float = 1.0) -> QPixmap:
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.fillPath(wing(size), spectrum(0, size, size, 0))
    painter.end()
    return pixmap


def logo_icon() -> QIcon:
    made = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 128, 256):
        made.addPixmap(logo(size))
    return made


def style(t: Theme) -> str:
    """Lengths go in steps of 4 pixels. Rings around what has the keyboard are drawn in controls.py."""
    return f"""
    * {{ font-family: {FONT}; font-size: 14px; color: {t.ink}; placeholder-text-color: {t.muted}; }}
    QToolTip {{ background: {t.raised}; color: {t.ink}; border: 1px solid {t.edge}; padding: 4px 8px; font-size: 12px; }}
    QPlainTextEdit#field {{ background: transparent; border: 0; font-size: 16px; selection-background-color: {t.accent};
        selection-color: {t.on_accent}; }}
    QTextBrowser#reply {{ background: transparent; border: 0; font-size: 15px; selection-background-color: {t.accent};
        selection-color: {t.on_accent}; }}
    QLabel#heard, QLabel#detail, QLabel#hint, QLabel#steps {{ color: {t.muted}; font-size: 13px; }}
    QLabel#doing {{ font-weight: 600; }}
    QLabel#fact, QLabel#claim {{ color: {t.muted}; font-size: 13px; }}
    QLabel#value {{ font-weight: 600; }}
    QScrollArea#facts, QScrollArea#facts > QWidget > QWidget {{ background: transparent; border: 0; }}
    QLabel#unknown, QLabel#ask {{ color: {t.waiting}; font-weight: 600; }}
    QLabel#note, QLabel#keys {{ color: {t.muted}; font-size: 12px; }}
    QLabel#question {{ font-size: 18px; font-weight: 600; }}
    QFrame#card {{ background: {t.raised}; border: 1px solid {t.accent}; border-radius: 16px; }}
    QPushButton {{ background: transparent; border: 0; border-radius: 8px; padding: 8px 12px; }}
    QPushButton:hover {{ background: {t.raised}; }}
    QPushButton:disabled {{ color: {t.muted}; }}
    QPushButton#main {{ background: {t.accent}; color: {t.on_accent}; font-weight: 600; padding: 8px 16px; }}
    QPushButton#main:hover {{ background: {t.ink}; color: {t.back}; }}
    QPushButton#main:disabled {{ background: {t.back if t.plain else t.hair}; color: {t.muted};
        border: {"1px dashed " + t.edge if t.plain else "0"}; }}
    QPushButton#quiet {{ border: 1px solid {t.edge}; padding: 8px 16px; }}
    QPushButton#quiet:disabled {{ border: 1px dashed {t.edge}; }}
    QPushButton#chip {{ color: {t.muted}; font-size: 12px; padding: 4px 8px; }}
    QPushButton#chip:hover {{ color: {t.ink}; }}
    QPushButton#chip::menu-indicator, QPushButton#icon::menu-indicator {{ image: none; width: 0; }}
    QMenu {{ background: {t.back}; border: 1px solid {t.edge}; padding: 4px; }}
    QMenu::item {{ padding: 8px 16px; border-radius: 8px; }}
    QMenu::item:selected {{ background: {t.accent if t.plain else t.raised}; color: {t.on_accent if t.plain else t.ink}; }}
    QMenu::separator {{ height: 1px; background: {t.hair}; margin: 4px 8px; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; }}
    QScrollBar::handle:vertical {{ background: {t.edge}; border-radius: 4px; min-height: 24px; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: none; }}
    """
