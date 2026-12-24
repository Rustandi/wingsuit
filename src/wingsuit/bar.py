"""The bar: where the person types or talks, sees what is going on, and says yes, no or stop."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QCursor,
    QDesktopServices,
    QFocusEvent,
    QGuiApplication,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from wingsuit import theme, win32
from wingsuit.config import MODES, SCOPES
from wingsuit.controls import Button, Chip, Elided, IconButton, Status
from wingsuit.overlay import hide_from_capture
from wingsuit.win32 import Rect

MARGIN = 22  # room for the shadow
WIDTH = 600
REPLY_MAX = 340
MODEL_MAX = 125  # a longer name would squeeze the buttons beside it
MODE_HELP = {"ask": "Asks you before it sends, pays or deletes", "show": "Points and explains, never clicks",
             "free": "Acts without asking you"}
SCOPE_HELP = {"none": "It only gets your words", "controls": "Names, text and values, but no pictures",
              "window": "Also pictures of the active window", "display": "Also pictures of everything on the screen"}
SCOPE_NOTE = ("What Wingsuit may see and pass on to your model. Text in controls leaves this PC too.\n"
              "Freehand's own shell is separate, and is not limited by this.")


@dataclass(eq=False)
class Question:
    text: str
    detail: str
    answer: str = "late"
    done: threading.Event = field(default_factory=threading.Event)

    def settle(self, answer: str) -> None:
        self.answer = answer
        self.done.set()


class Field(QPlainTextEdit):
    """The message. It grows with what is written; Enter sends it."""

    entered = Signal()
    left = Signal()
    focused = Signal()  # it got the keyboard, or lost it

    def __init__(self) -> None:
        super().__init__(objectName="field")
        self.setAccessibleName("Message")
        self.setTabChangesFocus(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.setViewportMargins(0, 2, 0, 0)

    def lines(self) -> int:
        return min(6, max(1, int(self.document().size().height())))

    def focusInEvent(self, e: QFocusEvent) -> None:
        super().focusInEvent(e)
        self.focused.emit()

    def focusOutEvent(self, e: QFocusEvent) -> None:
        super().focusOutEvent(e)
        self.focused.emit()

    def keyPressEvent(self, e: QKeyEvent) -> None:
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.entered.emit()
        elif e.key() == Qt.Key.Key_Escape:
            self.left.emit()
        else:
            super().keyPressEvent(e)


class Bar(QWidget):
    sent = Signal(str)
    stopped = Signal()
    allowed = Signal()
    paused = Signal()
    took = Signal()  # the person wants control
    resumed = Signal()
    talk = Signal()  # the microphone button: start, or stop and send
    mode_chosen = Signal(str)
    scope_chosen = Signal(str)
    chosen = Signal(str)  # "new", "outside", "settings"

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setWindowTitle("Wingsuit")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedWidth(WIDTH + 2 * MARGIN)
        self.hwnd = 0
        self.typing = False  # read from other threads: a message is being written here
        self.recordable = False
        self.question: Question | None = None
        self.shortcut = ""
        self._top = False
        self._spot: QPoint | None = None  # middle of the bottom edge, once the person has moved the bar
        self._placing = False
        self._halted = False
        self._held = False
        self._build()
        self.retheme()
        theme.Watch(self).changed.connect(self.retheme)

    # ---- parts --------------------------------------------------------------------------------------------------------
    def _build(self) -> None:
        column = QVBoxLayout(self)
        column.setContentsMargins(MARGIN + 16, MARGIN + 14, MARGIN + 16, MARGIN + 8)
        column.setSpacing(8)
        self.heard = Elided("heard")
        self.reply_box = QTextBrowser(objectName="reply")
        self.reply_box.setAccessibleName("Reply")
        self.reply_box.setOpenLinks(False)
        self.reply_box.anchorClicked.connect(open_link)
        self.reply_box.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.reply_box.document().setDocumentMargin(0)

        self.status = QWidget()
        row = QHBoxLayout(self.status)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.now = Status()
        self.doing = self.now.words
        self.stop_button = Button("Stop")
        self.stop_button.setToolTip("Stop (Esc twice, anywhere)")
        self.stop_button.clicked.connect(lambda: (self.allowed if self._halted else self.stopped).emit())
        self.pause_button = Button("Pause")
        self.pause_button.clicked.connect(lambda: (self.resumed if self._held else self.paused).emit())
        self.take_button = Button("Take over")
        self.take_button.setToolTip("You have control, and it looks again when you resume")
        self.take_button.clicked.connect(self.took)
        for part, stretch in ((self.now, 1), (self.pause_button, 0), (self.take_button, 0), (self.stop_button, 0)):
            row.addWidget(part, stretch)

        self.card = QFrame(objectName="card")
        inside = QVBoxLayout(self.card)
        inside.setContentsMargins(16, 12, 16, 12)
        inside.setSpacing(4)
        self.asked, self.detail = QLabel(objectName="question"), QLabel(objectName="detail")
        for label in (self.asked, self.detail):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)  # part of it comes from the screen
            inside.addWidget(label)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 8, 0, 0)
        buttons.setSpacing(8)
        self.no, self.yes = Button("No"), Button("Yes", "main")
        self.no.clicked.connect(lambda: self.reply_to_question("no"))
        self.yes.clicked.connect(lambda: self.reply_to_question("yes"))
        buttons.addStretch(1)
        buttons.addWidget(self.no)
        buttons.addWidget(self.yes)
        inside.addLayout(buttons)

        entry = QHBoxLayout()
        entry.setSpacing(8)
        self.mic = IconButton("mic", "Talk")
        self.mic.clicked.connect(self.talk)
        self.field = Field()
        self.field.textChanged.connect(self._written)
        self.field.entered.connect(self._send)
        self.field.left.connect(self.put_away)
        self.field.focused.connect(self._note_typing)
        self.send_button = IconButton("send", "Send", kind="main")
        self.send_button.clicked.connect(self._send)
        entry.addWidget(self.mic, 0, Qt.AlignmentFlag.AlignBottom)
        entry.addWidget(self.field, 1, Qt.AlignmentFlag.AlignVCenter)
        entry.addWidget(self.send_button, 0, Qt.AlignmentFlag.AlignBottom)

        foot = QHBoxLayout()
        foot.setSpacing(4)
        self.mode_button = Chip("What it may do", MODES, MODE_HELP)
        self.mode_button.chosen.connect(self.mode_chosen)
        self.scope_button = Chip("What Wingsuit may see", SCOPES, SCOPE_HELP, SCOPE_NOTE, "Sees: ")
        self.scope_button.chosen.connect(self.scope_chosen)
        self.model_button = Button("", "chip")
        self.model_button.setToolTip("Model, voice and other settings")
        self.model_button.clicked.connect(lambda: self.chosen.emit("settings"))
        foot.addWidget(self.mode_button)
        foot.addWidget(self.scope_button)
        foot.addWidget(self.model_button)
        foot.addStretch(1)
        self.icons = [self.mic]
        for shape, label, what in (("new", "New conversation", "new"), ("outside", "See every step in Freehand", "outside"),
                                   ("settings", "Settings", "settings"), ("close", "Hide", "")):
            button = IconButton(shape, label, 32)
            button.clicked.connect(lambda _=False, w=what: self.chosen.emit(w) if w else self.put_away())
            foot.addWidget(button)
            self.icons.append(button)

        for part in (self.heard, self.reply_box, self.card, self.status):
            column.addWidget(part)
            part.hide()
        column.addLayout(entry)
        column.addLayout(foot)
        self._written()

    def retheme(self) -> None:
        t = theme.current()
        self.setStyleSheet(theme.style(t))
        for button in self.icons:
            button.tint(t.accent if button.level else t.muted)
        self.send_button.tint(t.on_accent)
        self.update()

    def paintEvent(self, _: object) -> None:
        t = theme.current()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        body = QRectF(self.rect()).adjusted(MARGIN, MARGIN, -MARGIN, -MARGIN)
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(MARGIN - 4, 0, -1):  # the shadow
            p.setBrush(QColor(0, 0, 0, 5))
            p.drawRoundedRect(body.adjusted(-i, -i + 4, i, i + 3), 18 + i, 18 + i)
        path = QPainterPath()
        path.addRoundedRect(body.adjusted(0.5, 0.5, -0.5, -0.5), 18, 18)
        p.fillPath(path, QColor(t.back))
        p.setPen(QPen(QColor(t.hair), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)

    # ---- where it is --------------------------------------------------------------------------------------------------
    def showEvent(self, _: object) -> None:
        self.hwnd = int(self.winId())
        self.record(self.recordable)
        self.fit()

    def record(self, recordable: bool) -> None:
        self.recordable = recordable
        if self.hwnd:
            hide_from_capture(self, not recordable)

    def fit(self) -> None:
        """Give every part the height it needs now. The bottom edge stays where it is."""
        self.field.setFixedHeight(self.field.lines() * self.field.fontMetrics().lineSpacing() + 6)
        document = self.reply_box.document()
        document.setTextWidth(WIDTH - 32)
        self.reply_box.setFixedHeight(min(REPLY_MAX, round(document.size().height()) + 4))
        self.layout().activate()
        self.resize(self.width(), self.layout().totalHeightForWidth(self.width()))
        self.place()

    def place(self) -> None:
        screen = self.screen() if self.isVisible() else QGuiApplication.screenAt(QCursor.pos())
        area = (screen or QGuiApplication.primaryScreen()).availableGeometry()
        self._placing = True
        if self._spot:
            x, y = self._spot.x() - self.width() // 2, self._spot.y() - self.height()
        else:
            x = area.center().x() - self.width() // 2
            y = area.top() + 14 - MARGIN if self._top else area.bottom() - 14 - self.height() + MARGIN
        self.move(max(area.left() - MARGIN, min(x, area.right() - self.width() + MARGIN)),
                  max(area.top() - MARGIN, min(y, area.bottom() - self.height() + MARGIN)))
        self._placing = False
        self.update()

    def covers(self, rect: Rect) -> bool:
        """Whether it is in front of that part of the screen. Safe to call from any thread."""
        if not self.hwnd or not win32.user32.IsWindowVisible(self.hwnd):
            return False
        mine = win32.frame(self.hwnd).grow(-MARGIN)
        if rect.w * rect.h > 200_000:  # a page or a canvas: only its middle is used
            rect = Rect(rect.center[0] - 30, rect.center[1] - 30, 60, 60)
        return mine.meet(rect.grow(10)) is not None

    def dodge(self, rect: Rect) -> None:
        for _ in range(2):  # to the other edge; and back when that is no better
            if not self.covers(rect):
                return
            self._spot, self._top = None, not self._top
            self.place()

    def mousePressEvent(self, e: QMouseEvent) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.windowHandle():
            self.windowHandle().startSystemMove()

    def moveEvent(self, _: object) -> None:
        if not self._placing and self.isVisible():
            self._spot = QPoint(self.x() + self.width() // 2, self.y() + self.height())

    # ---- opening and closing --------------------------------------------------------------------------------------------
    def open(self, focus: bool = True) -> None:
        self.show()
        self.raise_()
        if focus:
            win32.activate(self.hwnd)
            self.activateWindow()
            self.field.setFocus()

    def put_away(self) -> None:
        if self.question:
            self.reply_to_question("no")
        self.hide()

    # ---- the message ----------------------------------------------------------------------------------------------------
    def _written(self) -> None:
        self.send_button.setEnabled(bool(self.field.toPlainText().strip()))
        self._note_typing()
        if self.isVisible():
            self.fit()

    def _note_typing(self) -> None:
        self.typing = self.field.hasFocus() and bool(self.field.toPlainText().strip())

    def _send(self) -> None:
        if text := self.field.toPlainText().strip():
            self.field.clear()
            self.sent.emit(text)

    def give_back(self, text: str) -> None:
        """A message that could not be sent returns to the field, unless something else is being written there."""
        if not self.field.toPlainText().strip():
            self.field.setPlainText(text)

    # ---- what it shows --------------------------------------------------------------------------------------------------
    def describe(self, mode: str, scope: str, model: str, effort: str, shortcut: str) -> None:
        self.mode_button.pick(mode)
        self.scope_button.pick(scope)
        name = model or "Freehand's model"
        short = self.model_button.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, MODEL_MAX)
        self.model_button.setText("  ·  ".join(filter(None, [short, effort])))
        self.model_button.setToolTip(f"{name}\nModel, voice and other settings")
        self.model_button.setAccessibleName(f"Model: {name}. Opens the settings")
        self.shortcut = " + ".join(k.capitalize() for k in shortcut.split("+"))
        self.listen("")

    def listen(self, state: str) -> None:
        """*state*: "" for at rest, "listening", or what is going on with what was said."""
        rest = "What shall I do?" + (f"  Hold {self.shortcut} to talk." if self.shortcut else "")
        self.field.setPlaceholderText({"": rest, "listening": "Listening…"}.get(state, state))
        self.field.viewport().update()  # Qt itself repaints only when a placeholder appears or goes, not for other words
        self.mic.level = 0.01 if state == "listening" else 0
        self.mic.tint(theme.current().accent if state == "listening" else theme.current().muted)
        self.mic.setToolTip("Stop and send" if state == "listening" else "Talk")

    def hear(self, level: float) -> None:
        if self.mic.level:
            self.mic.level = max(0.01, level, self.mic.level * 0.8)
            self.mic.update()

    def said(self, words: str) -> None:
        self.heard.setText(" ".join(words.split()))
        self.heard.show()
        self.reply("")

    def reply(self, text: str) -> None:
        self.reply_box.setMarkdown(text)
        self.reply_box.setVisible(bool(text.strip()))
        self.fit()

    def _hold(self, held: bool, buttons: bool = True) -> None:
        """Pause and Resume are one button, so a double click must not press both."""
        if held != self._held:
            self.pause_button.setEnabled(False)
            QTimer.singleShot(400, lambda: self.pause_button.setEnabled(True))
        self._held = held
        self.pause_button.setText("Resume" if held else "Pause")
        self.pause_button.setToolTip("Let it use the mouse and keyboard again" if held else
                                     "Nothing is clicked or typed until you resume")
        self.pause_button.setVisible(buttons)
        self.take_button.setVisible(buttons and not held)

    def held(self, text: str) -> None:
        """Paused, or the person has control."""
        self._halted = False
        self._hold(True)
        self.now.tell("paused", text)
        self.stop_button.setText("Stop")
        self.status.show()
        self.fit()

    def working(self, text: str) -> None:
        self._halted = False
        self._hold(False)
        self.now.tell("running", text)
        self.stop_button.setText("Stop")
        if not self.status.isVisible():
            self.status.show()
            self.fit()

    def halted(self, text: str) -> None:
        self._halted = True
        self._hold(False, buttons=False)
        self.now.tell("stopped", text)
        self.stop_button.setText("Allow again")
        self.status.show()
        self.fit()

    def rest(self) -> None:
        self._halted = False
        self._hold(False)
        self.status.hide()
        self.fit()

    # ---- questions ------------------------------------------------------------------------------------------------------
    def ask(self, question: Question) -> None:
        self.question = question
        self.asked.setText(question.text)
        self.detail.setText(question.detail)
        self.detail.setVisible(bool(question.detail))
        self.yes.setEnabled(False)  # so that a click meant for something else is not a yes
        QTimer.singleShot(450, lambda: self.yes.setEnabled(self.question is question))  # not for a later one
        self.card.show()
        self.open(focus=False)
        self.fit()

    def reply_to_question(self, answer: str) -> None:
        question, self.question = self.question, None
        self.card.hide()
        self.fit()
        if question:
            question.settle(answer)

    def withdraw(self, question: Question) -> None:
        if self.question is question:
            self.reply_to_question("late")


def open_link(url: QUrl) -> None:
    if url.scheme() in ("http", "https", "mailto"):
        QDesktopServices.openUrl(url)
