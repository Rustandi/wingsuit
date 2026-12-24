"""What the bar and the settings are made of: buttons, chips, and a line that says how things stand.

Each has a name for a screen reader and a ring while the keyboard is on it, and is large enough to hit. Colours come from
theme.current() while painting, so a change of the theme shows at once.
"""

from __future__ import annotations

import re

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent, QAction, QColor, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from wingsuit import theme, win32

TARGET = 32  # the least height and width of something to press
# For each state: the shape, the colour's role in the theme, and what a screen reader says. Never the colour alone.
STATES = {
    "ready": ("window", "muted", "Ready"),
    "running": ("", "running", "Working"),
    "guiding": ("point", "accent", "Showing you"),
    "listening": ("mic", "accent", "Listening"),
    "transcribing": ("text", "accent", "Writing down"),
    "waiting": ("shield", "waiting", "Waiting for you"),
    "paused": ("pause", "waiting", "Paused"),
    "stopped": ("stop", "stop", "Stopped"),
    "problem": ("alert", "stop", "Problem"),
    "done": ("check", "success", "Done"),
}


def announce(widget: QWidget, words: str) -> None:
    """Have a screen reader say it, when one runs."""
    if QAccessible.isActive():
        QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(widget, words))


def ring(widget: QWidget, area: QRectF, radius: float = 8) -> None:
    """Around what has the keyboard. The gap inside it keeps it visible on a button of the same colour."""
    t = theme.current()
    p = QPainter(widget)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    for color, inset in ((t.back, 3), (t.focus, 1)):
        p.setPen(QPen(QColor(color), 2))
        p.drawRoundedRect(area.adjusted(inset, inset, -inset, -inset), radius - inset + 1, radius - inset + 1)
    p.end()


class Elided(QLabel):
    """One line that ends in … when it does not fit."""

    def __init__(self, name: str) -> None:
        super().__init__(objectName=name)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def paintEvent(self, _: object) -> None:
        p = QPainter(self)
        p.setPen(self.palette().color(self.foregroundRole()))
        text = self.fontMetrics().elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width())
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, text)


class Button(QPushButton):
    """*kind*: "main" for the one thing to do, "quiet" for the others, "chip" for a small one."""

    def __init__(self, text: str, kind: str = "quiet") -> None:
        super().__init__(text, objectName=kind)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)  # a click leaves the keyboard where it was

    def sizeHint(self) -> QSize:
        return super().sizeHint().expandedTo(QSize(TARGET, TARGET))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, _: object) -> None:
        option = QStyleOptionButton()
        self.initStyleOption(option)
        metrics = self.fontMetrics()
        around = QPushButton.sizeHint(self).width() - metrics.horizontalAdvance(self.text())
        option.text = metrics.elidedText(self.text(), Qt.TextElideMode.ElideRight, self.width() - around)
        QStylePainter(self).drawControl(QStyle.ControlElement.CE_PushButton, option)
        if self.hasFocus():
            ring(self, QRectF(self.rect()))


class IconButton(Button):
    def __init__(self, shape: str, label: str, size: int = 36, kind: str = "icon") -> None:
        super().__init__("", kind)
        self.shape, self.level = shape, 0.0  # level: how loud the person talks, for the microphone
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.setFixedSize(max(size, TARGET), max(size, TARGET))
        self.setIconSize(QSize(20, 20) if size > TARGET else QSize(17, 17))
        self.setStyleSheet("padding: 0;")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def tint(self, color: str) -> None:
        self.setIcon(theme.icon(self.shape, color, theme.current().muted))

    def paintEvent(self, e: object) -> None:
        if self.level > 0:
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            glow = QColor(theme.current().accent)
            glow.setAlphaF(0.35)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            size = self.width() * (0.62 + 0.38 * min(1.0, self.level))
            p.drawEllipse(QRectF(self.rect()).center(), size / 2, size / 2)
            p.end()
        super().paintEvent(e)


class Check(QCheckBox):
    """Drawn here, because the Windows style ticks in the system's accent colour whatever the style sheet says."""

    def paintEvent(self, _: QPaintEvent) -> None:
        t, on = theme.current(), self.isChecked()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(4.5, (self.height() - 17) / 2, 17, 17)
        if self.hasFocus():
            p.setPen(QPen(QColor(t.focus), 2))
            p.drawRoundedRect(box.adjusted(-3.5, -3.5, 3.5, 3.5), 8, 8)
        p.setPen(QPen(QColor(t.accent if on else t.edge), 1.2))
        p.setBrush(QColor(t.accent if on else t.raised))
        p.drawRoundedRect(box, 4.5, 4.5)
        if on:
            p.setPen(QPen(QColor(t.on_accent), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                          Qt.PenJoinStyle.RoundJoin))
            x, y = box.x(), box.y()
            p.drawPolyline([QPointF(x + 4.4, y + 8.8), QPointF(x + 7.3, y + 11.7), QPointF(x + 12.8, y + 5.6)])
        p.setPen(QColor(t.ink))
        p.drawText(self.rect().adjusted(30, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, self.text())
        p.end()


def breakable(text: str) -> str:
    """With places to break in long words: the end of an address that is cut off could be the part that matters."""
    return re.sub(r"\S{21,}", lambda long: re.sub(r"(\S{16})(?=\S)", "\\1\u200b", long[0]), text)


class Facts(QWidget):
    """Names and what is known of each. What is not known is said in words, and not only by its colour."""

    def __init__(self) -> None:
        super().__init__()
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 4, 0, 4)
        self.grid.setHorizontalSpacing(12)
        self.grid.setVerticalSpacing(4)
        self.grid.setColumnStretch(1, 1)
        self.labels: list[QLabel] = []
        self._names = 112

    def narrow(self, narrow: bool) -> None:
        self._names = 72 if narrow else 112
        for label in self.labels[::2]:
            label.setFixedWidth(self._names)

    def tell(self, rows: list[tuple[str, str, bool]]) -> None:
        for label in self.labels:
            self.grid.removeWidget(label)
            label.hide()
            label.deleteLater()
        self.labels = []
        for i, (name, value, known) in enumerate(rows):
            for column, (text, look) in enumerate(((name, "fact"), (value, "value" if known else "unknown"))):
                label = QLabel(breakable(text), objectName=look)
                label.setTextFormat(Qt.TextFormat.PlainText)  # it comes from the screen
                label.setWordWrap(True)
                if column == 0:
                    label.setFixedWidth(self._names)
                self.grid.addWidget(label, i, column, Qt.AlignmentFlag.AlignTop)
                label.show()
                self.labels.append(label)


class Chip(Button):
    """A choice that is always in view. *label* says what is chosen here, *names* and *helps* what there is."""

    chosen = Signal(str)

    def __init__(self, label: str, names: dict[str, str], helps: dict[str, str], tip: str = "", before: str = "") -> None:
        super().__init__("", "chip")
        self.label, self.names, self.before = label, names, before
        self.setToolTip(tip or label)
        self.setMinimumWidth(2 * TARGET)  # it may be cut off, as the menu and the tooltip say it in full
        menu = QMenu(self)
        for key, name in names.items():
            action = QAction(f"{name}  ·  {helps[key]}", menu)
            action.triggered.connect(lambda _=False, k=key: self.chosen.emit(k))
            menu.addAction(action)
        self.setMenu(menu)

    def pick(self, key: str) -> None:
        self.setText(f"{self.before}{self.names[key]} ▾")
        self.setAccessibleName(f"{self.label}: {self.names[key]}")


class Spinner(QWidget):
    """Work is going on. The spectrum is for this and nothing else. It stands still for who turned animations off."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(16, 16)
        self._turn = 0
        self._timer = QTimer(self, interval=40)
        self._timer.timeout.connect(self._next)

    def _next(self) -> None:
        if win32.reduced_motion():  # turned off meanwhile
            self._timer.stop()
        self._turn = (self._turn + 14) % 360
        self.update()

    def moving(self) -> bool:
        return self._timer.isActive()

    def showEvent(self, _: object) -> None:
        if not win32.reduced_motion():
            self._timer.start()

    def hideEvent(self, _: object) -> None:
        self._timer.stop()

    def paintEvent(self, _: object) -> None:
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        paint = QColor(t.running) if t.plain else theme.spectrum(0, 16, 16, 0)
        p.setPen(QPen(paint, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(2, 2, 12, 12), -self._turn * 16, 270 * 16)


class Sign(QWidget):
    """The shape of a state."""

    def __init__(self) -> None:
        super().__init__()
        self.setFixedSize(16, 16)
        self.state = ""

    def paintEvent(self, _: object) -> None:
        shape, role, _name = STATES[self.state]
        QPainter(self).drawPixmap(0, 0, theme.picture(shape, getattr(theme.current(), role), 16, self.devicePixelRatioF()))


class Status(QWidget):
    """How things stand: a shape, one line of words, and under it what else matters."""

    def __init__(self) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.state = ""
        self.spinner, self.sign, self.words, self.note = Spinner(), Sign(), Elided("doing"), Elided("note")
        lines = QVBoxLayout()
        lines.setSpacing(0)
        lines.addWidget(self.words)
        lines.addWidget(self.note)
        row.addWidget(self.spinner)
        row.addWidget(self.sign)
        row.addLayout(lines, 1)
        self.tell("running", "")

    def tell(self, state: str, words: str, note: str = "") -> None:
        name, before = STATES[state][2], self.state
        self.state = self.sign.state = state
        self.spinner.setVisible(state == "running")
        self.sign.setVisible(state != "running")
        self.sign.update()
        self.words.setText(words)
        self.note.setText(note)
        self.note.setVisible(bool(note))
        for part in (self.words, self.note):
            part.setToolTip(part.text())  # it may not all fit
        self.setAccessibleName(f"{name}: {words}" + (f". {note}" if note else ""))
        if before and before != state:  # once for each change, and not for every action or second
            announce(self, self.accessibleName())
