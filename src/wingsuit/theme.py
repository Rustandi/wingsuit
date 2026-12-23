"""Colours, type and icons: Freehand's own, light and dark."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QLinearGradient, QPainter, QPainterPath, QPixmap, QTransform
from PySide6.QtSvg import QSvgRenderer

SPECTRUM = ("#ffc42e", "#ff8a2a", "#ff4a4a", "#ff4d8d", "#d43dd0", "#7a4dff")
FONT = '"Segoe UI Variable Text", "Segoe UI", sans-serif'


@dataclass(frozen=True)
class Theme:
    back: str
    raised: str
    ink: str
    muted: str
    hair: str
    accent: str
    on_accent: str


DARK = Theme("#18181c", "#24242a", "#ededef", "#9b9ba4", "#303038", "#a48bff", "#17131f")
LIGHT = Theme("#ffffff", "#f1f1f3", "#18181b", "#666670", "#dcdce1", "#6b3ff2", "#ffffff")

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
    "down": '<path d="M6 8l4 4 4-4"/>',
}


def current() -> Theme:
    return LIGHT if QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Light else DARK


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


def icon(name: str, color: str) -> QIcon:
    made = QIcon()
    for ratio in (1.0, 1.5, 2.0, 3.0):
        made.addPixmap(picture(name, color, 20, ratio))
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
    return f"""
    * {{ font-family: {FONT}; font-size: 14px; color: {t.ink}; }}
    QToolTip {{ background: {t.raised}; color: {t.ink}; border: 1px solid {t.hair}; padding: 4px 6px; font-size: 12px; }}
    QPlainTextEdit#field {{ background: transparent; border: 0; font-size: 16px; selection-background-color: {t.accent};
        selection-color: {t.on_accent}; }}
    QTextBrowser#reply {{ background: transparent; border: 0; font-size: 15px; selection-background-color: {t.accent};
        selection-color: {t.on_accent}; }}
    QLabel#heard, QLabel#doing, QLabel#detail, QLabel#hint {{ color: {t.muted}; font-size: 13px; }}
    QLabel#question {{ font-size: 16px; font-weight: 600; }}
    QFrame#card {{ background: {t.raised}; border: 1px solid {t.accent}; border-radius: 12px; }}
    QPushButton {{ background: transparent; border: 0; border-radius: 8px; padding: 6px 10px; }}
    QPushButton:hover, QPushButton:focus {{ background: {t.raised}; }}
    QPushButton:disabled {{ color: {t.muted}; }}
    QPushButton#main {{ background: {t.accent}; color: {t.on_accent}; font-weight: 600; padding: 8px 18px; }}
    QPushButton#main:hover, QPushButton#main:focus {{ background: {t.ink}; color: {t.back}; }}
    QPushButton#main:disabled {{ background: {t.hair}; color: {t.muted}; }}
    QPushButton#quiet {{ border: 1px solid {t.hair}; padding: 7px 16px; }}
    QPushButton#chip {{ color: {t.muted}; font-size: 12px; padding: 4px 8px; }}
    QPushButton#chip:hover, QPushButton#chip:focus {{ color: {t.ink}; }}
    QPushButton#chip::menu-indicator {{ image: none; width: 0; }}
    QMenu {{ background: {t.back}; border: 1px solid {t.hair}; padding: 5px; }}
    QMenu::item {{ padding: 7px 14px; border-radius: 6px; }}
    QMenu::item:selected {{ background: {t.raised}; }}
    QMenu::separator {{ height: 1px; background: {t.hair}; margin: 5px 8px; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; }}
    QScrollBar::handle:vertical {{ background: {t.hair}; border-radius: 4px; min-height: 24px; }}
    QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ height: 0; background: none; }}
    """
