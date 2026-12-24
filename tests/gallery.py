"""Every control in every state, with invented words. As a program it paints them into a picture, without a window:

    uv run python tests/gallery.py controls.png
"""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from wingsuit import theme
from wingsuit.config import MODES, SCOPES
from wingsuit.controls import STATES, Button, Chip, IconButton, Status

WORDS = {
    "running": "Choosing Large in New parcel",
    "guiding": "Klicken Sie hier, um die Geschenkverpackung zur Paketanforderung hinzuzufügen, bevor Sie sie absenden",
    "listening": "Listening…",
    "waiting": "Kirim permintaan paket ini? Periksa kembali nama penerima, ukuran, dan pembungkus kado sebelum mengirim",
    "paused": "Paused. Nothing is clicked or typed.",
    "stopped": "Stopped. Write what to do instead.",
    "problem": "تعذر الاتصال بالخدمة المحلية",
    "done": "Saved the draft",
}
YELLOW = theme.Theme("#000000", "#000000", "#ffffff", "#ffffff", "#ffffff", "#ffffff", "#ffff00", "#000000", "#ffff00",
                     "#ffffff", "#ffffff", "#ffffff", "#ffffff", plain=True)
THEMES = {"light": theme.LIGHT, "dark": theme.DARK, "contrast": YELLOW}


class Focused(Button):
    def hasFocus(self) -> bool:
        return True


def gallery(width: int = 480) -> QWidget:
    """Painted in whatever theme.current() says."""
    page = QWidget(objectName="page")
    page.setStyleSheet(theme.style(theme.current()) + f"#page {{ background: {theme.current().back}; }}")
    page.setFixedWidth(width)
    column = QVBoxLayout(page)
    column.setContentsMargins(20, 16, 20, 16)
    column.setSpacing(12)

    def row(*parts: QWidget) -> None:
        line = QHBoxLayout()
        line.setSpacing(8)
        for part in parts:
            line.addWidget(part)
        line.addStretch(1)
        column.addLayout(line)

    column.addWidget(QLabel("Send this parcel request?", objectName="question"))
    for make in (Button, Focused):
        row(make("Send request", "main"), make("Edit draft"), make("Model", "chip"))
    off = [Button("Send request", "main"), Button("Edit draft"), Button("Model", "chip")]
    for button in off:
        button.setEnabled(False)
    row(*off)
    icons = [IconButton(s, s) for s in ("mic", "new", "outside", "settings", "close")]
    for icon in icons:
        icon.tint(theme.current().muted)
    send = IconButton("send", "Send", kind="main")
    send.tint(theme.current().on_accent)
    waiting = IconButton("send", "Send", kind="main")
    waiting.tint(theme.current().on_accent)
    waiting.setEnabled(False)
    row(*icons, send, waiting)
    mode, scope = Chip("What it may do", MODES, MODES), Chip("What it may see", SCOPES, SCOPES, before="Sees: ")
    mode.pick("ask")
    scope.pick("window")
    row(mode, scope)
    for state in STATES:
        status = Status()
        status.tell(state, WORDS[state])
        column.addWidget(status)
    return page


def main() -> None:
    from PySide6.QtGui import QPainter, QPixmap
    app = QApplication([])
    shots = []
    for look in THEMES.values():
        theme.current = lambda look=look: look
        page = gallery()
        page.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        page.show()
        app.processEvents()
        shots.append(page.grab())
        page.hide()
    whole = QPixmap(sum(s.width() for s in shots), max(s.height() for s in shots))
    p, x = QPainter(whole), 0
    for shot in shots:
        p.drawPixmap(x, 0, shot)
        x += shot.width()
    p.end()
    whole.save(sys.argv[1])


if __name__ == "__main__":
    main()
