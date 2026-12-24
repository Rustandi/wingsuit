"""Every control in every state, with invented words. As a program it paints them into a picture, without a window:

    uv run python tests/gallery.py controls.png bars.png drawings.png
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QTextBrowser, QVBoxLayout, QWidget

from wingsuit import theme, win32
from wingsuit.bar import MARGIN, Bar, Question
from wingsuit.config import MODES, SCOPES
from wingsuit.controls import STATES, Button, Chip, IconButton, Status
from wingsuit.review import Fact, Review
from wingsuit.win32 import Rect

WORDS = {
    "ready": "New parcel",
    "running": "Choosing Large in New parcel",
    "guiding": "Klicken Sie hier, um die Geschenkverpackung zur Paketanforderung hinzuzufügen, bevor Sie sie absenden",
    "listening": "Listening…",
    "transcribing": "Writing down what you said…",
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


# ---- the bar -----------------------------------------------------------------------------------------------------------------
STEPS = ['Typed 8 characters into "Recipient"', 'Clicked "Size"', 'Clicked "Large"', "Pressed ctrl+s"]
LONG = "Die Paketanforderung mit Geschenkverpackung und Expresszustellung wird jetzt vorbereitet"


def _steps(b: Bar) -> None:
    b.list_steps(STEPS, 12)
    b._open_steps(True)


def _ask(b: Bar, review: Review) -> None:
    b.working("Clicking Send")
    b.ask(Question(review))
    b._now_answerable(b.question)


BARS = {
    "ready": lambda b: b.rest(),
    "listening": lambda b: b.listen("listening"),
    "transcribing": lambda b: b.listen("Writing down what you said…"),
    "running": lambda b: b.working("Choosing Large"),
    "running, with steps": lambda b: (b.working("Saving the draft"), _steps(b)),
    "running, outside": lambda b: (b.list_steps(STEPS, 4), b.working(LONG, outside=True)),
    "guiding": lambda b: b.guiding('Your turn: click "Gift wrap"'),
    "waiting": lambda b: _ask(b, Review("send", 'Click "Send request"', "New parcel", (
        Fact("Action", 'Click "Send request"'), Fact("Recipient", "Rustandi"), Fact("Size", "Large"),
        Fact("Gift wrap", "On")), editable=True)),
    "waiting, not readable": lambda b: _ask(b, Review("send", 'Click "Absenden"', LONG, (
        Fact("Action", 'Click "Absenden"'), Fact("Who gets it", "Not readable", False),
        Fact("Reply to", "paketanforderungen.geschenkverpackung@expresszustellung.example.test"),
        Fact("Message", f"{LONG}. " * 3)), 4,
        "Send the parcel request to Rustandi", "I have checked who gets it", True)),
    "waiting, dialog": lambda b: _ask(b, Review("delete", 'Click "OK"', "Files", (
        Fact("Action", 'Click "OK"'), Fact("The dialog says", "This permanently deletes 3 files.")))),
    "paused": lambda b: b.held("You have control", "The model is still working"),
    "stopped": lambda b: b.halted("Stopped", "Write what to do instead, or allow it again"),
    "problem": lambda b: b.trouble("Freehand cannot be reached", "Trying again. Its task may still go on", active=True),
    "done": lambda b: (b.list_steps(STEPS, 4), b.done(), b.reply("The size is **Large**, and the draft is saved.")),
}


def bar_in(name: str, wide: int = 1920, target: str = "New parcel") -> Bar:
    b = Bar()
    b.recordable = True
    b.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    b.area = lambda: Rect(0, 0, wide, 1040)
    b.describe("show", "controls", "openrouter/anthropic/claude-opus-5-6", "medium", "ctrl+shift+alt+space")
    b.aim(target)
    b.show()
    BARS[name](b)
    b.fit()
    return b


def real_fonts() -> None:
    """Without a screen Qt has only a stand-in font, that is much wider than the one people see."""
    for file in ("segoeui.ttf", "seguisb.ttf"):
        QFontDatabase.addApplicationFont(str(Path(os.environ["WINDIR"]) / "Fonts" / file))


def cut_off(b: Bar) -> list[str]:
    """What does not fit in the bar, or lies on top of something else."""
    room = b.rect().adjusted(MARGIN, MARGIN, -MARGIN, -MARGIN)
    bad, seen = [], []
    if b.facts_area.isVisible() and b.facts_area.verticalScrollBar().maximum() > 0:
        bad.append("the details scroll")
    for w in b.findChildren(QWidget):
        if not w.isVisible() or w.window() is not b or not isinstance(w, (Button, QLabel, QTextBrowser)):
            continue
        at, name = QRect(w.mapTo(b, QPoint(0, 0)), w.size()), w.objectName() + ":" + getattr(w, "text", str)()[:30]
        if not room.contains(at):
            bad.append(f"outside {name}")
        if w.objectName() in ("main", "quiet") and w.width() < w.sizeHint().width():
            bad.append(f"cut {name}")
        least = w.sizeHint().height() if isinstance(w, Button) else w.fontMetrics().height()
        if w.height() < least:
            bad.append(f"flat {name}")
        if isinstance(w, QLabel) and w.wordWrap():
            words = w.fontMetrics().boundingRect(QRect(0, 0, w.width(), 9999), Qt.TextFlag.TextWordWrap, w.text())
            if words.width() > w.width():
                bad.append(f"too long {name}")
        if isinstance(w, QLabel) and w.wordWrap() and w.height() < w.heightForWidth(w.width()):
            bad.append(f"cut {name}")
        bad += [f"{name} on {other}" for r, other in seen if r.intersects(at)]
        seen.append((at, name))
    return bad


def check(widths: tuple[int, ...] = (340, 384, 500, 800, 1920, 3840)) -> list[str]:
    found = []
    for wide in widths:
        for name in BARS:
            for target in ("New parcel", LONG * 2):
                b = bar_in(name, wide, target)
                found += [f"{name} at {wide}: {what}" for what in cut_off(b)]
                size = b.size()
                QApplication.processEvents()  # Qt arranges some of it later, which must not change anything
                found += [f"{name} at {wide}, later: {what}" for what in cut_off(b)]
                column = b.column
                needs = (column.totalHeightForWidth(b.width()) if column.hasHeightForWidth()
                         else column.totalSizeHint().height())
                if b.size() != size or b.height() != needs:
                    found.append(f"{name} at {wide}: not the height that it needs")
                b.hide()
                b.deleteLater()
    return found


# ---- drawings over the screen ------------------------------------------------------------------------------------------------
def drawings(page: str) -> object:
    """An invented form in the colour *page*, with marks at its corners and in the middle."""
    from PySide6.QtGui import QColor, QPainter, QPixmap

    from wingsuit import overlay
    from wingsuit.engine import Mark
    from wingsuit.win32 import Monitor
    area = Rect(0, 0, 900, 560)
    things = {"Gift wrap": Rect(380, 250, 140, 28), "Size": Rect(20, 30, 120, 28), "Save": Rect(790, 510, 90, 32),
              "Send request": Rect(560, 120, 130, 34)}
    marks = [Mark("point", things["Gift wrap"], text="Click here to add gift wrap"),
             Mark("circle", things["Size"], text="Wählen Sie hier die Größe der Paketanforderung"),
             Mark("box", things["Save"], text="Then save it"),
             Mark("arrow", points=((640, 330), (630, 158)), text="And this sends it"),
             Mark("text", points=((60, 440),), text="Words can stand anywhere", color=page)]
    drawn = [overlay.Drawn(m, rect=m.rect) for m in marks]
    overlay.arrange(drawn, [Monitor("one", area, area, True, 1.0)], [Rect(200, 500, 420, 60)])
    picture = QPixmap(area.w, area.h)
    picture.fill(QColor(page))
    p = QPainter(picture)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    ink = QColor("#444444" if QColor(page).lightnessF() > 0.5 else "#cccccc")
    p.setPen(ink)
    for name, r in {**things, "(the bar)": Rect(200, 500, 420, 60)}.items():
        p.drawRect(*r)
        p.drawText(QRect(*r), Qt.AlignmentFlag.AlignCenter, name)
    for d in drawn:
        overlay.paint(p, d, area)
    p.end()
    return picture


def side_by_side(shots: list, columns: int) -> object:
    from PySide6.QtGui import QPainter, QPixmap
    ratio = shots[0].devicePixelRatio()
    piles = [shots[i::columns] for i in range(columns)]
    wide = max(s.width() for s in shots)
    whole = QPixmap(wide * columns, max(sum(s.height() for s in pile) for pile in piles))
    whole.fill(Qt.GlobalColor.gray)
    p = QPainter(whole)
    for i, pile in enumerate(piles):
        y = 0
        for shot in pile:
            p.drawPixmap(round(i * wide / ratio), round(y / ratio), shot)
            y += shot.height()
    p.end()
    return whole


def main() -> None:
    app = QApplication([])
    win32.activate = lambda hwnd, timeout=0: True
    if sys.argv[1:] == ["--check"]:
        print("\n".join(check()) or "all fits")
        return
    shots, bars = [], []
    for look in THEMES.values():
        theme.current = lambda look=look: look
        page = gallery()
        page.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        page.show()
        app.processEvents()
        shots.append(page.grab())
        page.hide()
    side_by_side(shots, len(shots)).save(sys.argv[1])
    for name in BARS:
        for look in (theme.LIGHT, theme.DARK):
            theme.current = lambda look=look: look
            b = bar_in(name)
            app.processEvents()
            bars.append(b.grab())
            b.hide()
    if sys.argv[2:]:
        side_by_side(bars, 4).save(sys.argv[2])
    if sys.argv[3:]:
        win32.reduced_motion = lambda: True  # so that all of it is there at once
        shots = []
        for look, page in ((theme.LIGHT, "#ffffff"), (theme.DARK, "#202020"), (YELLOW, "#ffffff"), (YELLOW, "#000000")):
            theme.current = lambda look=look: look
            shots.append(drawings(page))
        side_by_side(shots, 2).save(sys.argv[3])


if __name__ == "__main__":
    main()
