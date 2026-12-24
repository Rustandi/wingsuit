"""The bar: where the person types or talks, sees what is going on, and says yes, no or stop."""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field

from PySide6.QtCore import QPoint, QRect, QRectF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QAction,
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
    QScreen,
)
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMenu,
    QPlainTextEdit,
    QScrollArea,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from wingsuit import dock, theme, win32
from wingsuit.config import MODES, SCOPES
from wingsuit.controls import TARGET, Button, Check, Chip, Elided, Facts, IconButton, Status, announce, breakable
from wingsuit.dock import Place
from wingsuit.overlay import hide_from_capture
from wingsuit.review import Review
from wingsuit.win32 import Rect

MARGIN = 22  # room for the shadow
INSIDE = 16  # from its edge to what is in it
REPLY_MAX = 340
WORDS_LEAST = 150  # with less room than this beside the buttons, they get a row of their own
STEPS_SHOWN = 6
FACTS_LEAST = 72  # of a long question at least this much shows, and the rest scrolls
NOT_YET_MS = 450  # so that a click meant for what was there before does nothing
MODE_HELP = {"ask": "Asks you before it sends, pays or deletes", "show": "Points and explains, never clicks",
             "free": "Acts without asking you"}
SCOPE_HELP = {"none": "It only gets your words", "controls": "Names, text and values, but no pictures",
              "window": "Also pictures of the active window", "display": "Also pictures of everything on the screen"}
SCOPE_NOTE = ("What Wingsuit may see and pass on to your model. Text in controls leaves this PC too.\n"
              "Freehand's own shell is separate, and is not limited by this.")


@dataclass(eq=False)
class Question:
    review: Review
    answer: str = "late"
    done: threading.Event = field(default_factory=threading.Event)

    def settle(self, answer: str) -> None:
        if not self.done.is_set():  # it is answered once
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
            if not e.isAutoRepeat():  # held down, it would send what is written next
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
    edited = Signal()  # instead of an answer: they want to change something first
    resumed = Signal()
    talk = Signal()  # the microphone button: start, or stop and send
    mode_chosen = Signal(str)
    scope_chosen = Signal(str)
    chosen = Signal(str)  # "new", "outside", "settings"
    moved = Signal()  # the person has put it somewhere else

    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.NoDropShadowWindowHint)
        self.setWindowTitle("Wingsuit")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.hwnd = 0
        self.typing = False  # read from other threads: a message is being written here
        self.recordable = False
        self.question: Question | None = None
        self._answerable = False
        self.shortcut = ""
        self.places: dict[str, Place] = {}  # where the person has put it, by the name of the monitor
        self._edge: bool | None = None  # out of the way for now: at the upper edge or the lower one
        self._dragged = False
        self._ratio = 1.0
        self._base, self._words, self._note = "ready", "", ""
        self._active = False  # there is something to stop
        self._outside = False  # it is about a conversation outside the bar
        self._talk, self._talk_words, self._talk_since = "", "", 0.0
        self._target, self._count = "", 0
        self._build()
        self.retheme()
        theme.Watch(self).changed.connect(self.retheme)
        self._second = QTimer(self, interval=1000)
        self._second.timeout.connect(self._render)
        self._settle = QTimer(self, singleShot=True, interval=250)
        self._settle.timeout.connect(self._settled)
        self._refit = QTimer(self, singleShot=True, interval=0)
        self._refit.timeout.connect(lambda: self.fit() if self.isVisible() else None)
        for screen in QGuiApplication.screens():
            self._watch_screen(screen)
        QGuiApplication.instance().screenAdded.connect(self._watch_screen)
        QGuiApplication.instance().screenRemoved.connect(lambda _: self._refit.start())
        self._render()

    # ---- parts --------------------------------------------------------------------------------------------------------
    def _build(self) -> None:
        """Two halves: the strip with the state, the message and the choices, and above it, or below it at the upper edge
        of the screen, what comes and goes. So Stop stays in its place when that grows."""
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(MARGIN + INSIDE, MARGIN + 12, MARGIN + INSIDE, MARGIN + 8)
        self.column.setSpacing(8)
        self.column.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)  # fit() decides
        self.body, self.strip = QWidget(), QWidget()
        above, below = QVBoxLayout(self.body), QVBoxLayout(self.strip)
        for part, inside in ((self.body, above), (self.strip, below)):
            inside.setContentsMargins(0, 0, 0, 0)
            inside.setSpacing(8)
            self.column.addWidget(part)

        self.heard = Elided("heard")
        self.reply_box = QTextBrowser(objectName="reply")
        self.reply_box.setAccessibleName("Reply")
        self.reply_box.setOpenLinks(False)
        self.reply_box.anchorClicked.connect(open_link)
        self.reply_box.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.reply_box.document().setDocumentMargin(0)
        self.steps = QLabel(objectName="steps")
        self.steps.setTextFormat(Qt.TextFormat.PlainText)  # names in it come from the screen
        self.steps.setWordWrap(True)

        self.card = QFrame(objectName="card")
        inside = QVBoxLayout(self.card)
        inside.setContentsMargins(16, 12, 16, 12)
        inside.setSpacing(4)
        self.asked, self.detail = QLabel(objectName="question"), QLabel(objectName="detail")
        for label in (self.asked, self.detail):
            label.setWordWrap(True)
            label.setTextFormat(Qt.TextFormat.PlainText)  # part of it comes from the screen
            inside.addWidget(label)
        self.facts = Facts()
        self.claim, self.hint = QLabel(objectName="claim"), QLabel(objectName="ask")
        self.check = Check("")
        self.check.setMinimumHeight(TARGET)
        self.check.toggled.connect(lambda _: self._allow_yes())
        self.only = QLabel("This allows only the action above, once.", objectName="note")
        self.facts_area = QScrollArea(objectName="facts")
        self.facts_area.setAccessibleName("Details")
        self.facts_area.setWidgetResizable(True)
        self.facts_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.facts_area.setWidget(self.facts)
        inside.addWidget(self.facts_area)
        for part in (self.claim, self.check, self.hint, self.only):
            if isinstance(part, QLabel):
                part.setWordWrap(True)
                part.setTextFormat(Qt.TextFormat.PlainText)
            inside.addWidget(part)
        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 8, 0, 0)
        buttons.setSpacing(8)
        self.no, self.edit, self.yes = Button("Cancel"), Button("Edit first"), Button("Go ahead", "main")
        self.edit.setToolTip("You have control. It asks again after you resume")
        self.edit.clicked.connect(self.edited)
        self.no.clicked.connect(lambda: self.reply_to_question("no"))
        self.yes.clicked.connect(lambda: self.reply_to_question("yes"))
        buttons.addStretch(1)
        buttons.addWidget(self.no)
        buttons.addWidget(self.edit)
        buttons.addWidget(self.yes)
        inside.addLayout(buttons)

        self.status = QWidget()
        self.status.setMinimumHeight(40)
        self.row = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.status)
        self.row.setContentsMargins(0, 0, 0, 0)
        self.row.setSpacing(8)
        self.now = Status()
        self.doing = self.now.words
        self.buttons = QWidget()
        side = QHBoxLayout(self.buttons)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(8)
        self.stop_button = Button("Stop")
        self.stop_button.clicked.connect(lambda: (self.allowed if self._allowing() else self.stopped).emit())
        self.pause_button = Button("Pause")
        self.pause_button.clicked.connect(lambda: (self.resumed if self._base == "paused" else self.paused).emit())
        self.take_button = Button("Take over")
        self.take_button.setToolTip("You have control, and it looks again when you resume")
        self.take_button.clicked.connect(self.took)
        side.addStretch(1)
        for button in (self.pause_button, self.take_button, self.stop_button):
            side.addWidget(button)
        self.row.addWidget(self.now, 1)
        self.row.addWidget(self.buttons)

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
        self.keys = Elided("keys")
        self.steps_button = Button("Show steps", "chip")
        self.steps_button.clicked.connect(self._toggle_steps)
        self.more = IconButton("more", "More", 32)
        self.more.setMenu(self._more())
        foot.addWidget(self.mode_button)
        foot.addWidget(self.scope_button)
        foot.addWidget(self.keys, 1)
        foot.addWidget(self.steps_button)
        foot.addWidget(self.more)
        self.icons = [self.mic, self.more]

        self.past = QWidget()  # what was said and done before; a question takes its place
        before = QVBoxLayout(self.past)
        before.setContentsMargins(0, 0, 0, 0)
        before.setSpacing(8)
        for part in (self.heard, self.reply_box, self.steps):
            before.addWidget(part)
            part.hide()
        for part in (self.past, self.card):
            above.addWidget(part)
            part.hide()
        below.addWidget(self.status)
        below.addLayout(entry)
        below.addLayout(foot)
        self._written()

    def _more(self) -> QMenu:
        menu = QMenu(self)
        self.model_action = QAction("Model", menu)
        for action, what in ((QAction("New conversation", menu), "new"),
                             (QAction("See every step in Freehand", menu), "outside"), (self.model_action, "settings"),
                             (QAction("Settings", menu), "settings"), (QAction("Hide", menu), "")):
            action.triggered.connect(lambda _=False, w=what: self.chosen.emit(w) if w else self.put_away())
            menu.addAction(action)
        return menu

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
        self._edge = None
        self.record(self.recordable)
        self.fit()

    def record(self, recordable: bool) -> None:
        self.recordable = recordable
        if self.hwnd:
            hide_from_capture(self, not recordable)

    def _watch_screen(self, screen: QScreen) -> None:
        screen.availableGeometryChanged.connect(lambda _: self._refit.start())
        self._refit.start()

    def _screen(self) -> QScreen:
        here = self.screen() if self.isVisible() else QGuiApplication.screenAt(QCursor.pos())
        return here or QGuiApplication.primaryScreen()

    def area(self) -> Rect:
        """The part of its monitor that the taskbar leaves free."""
        area = self._screen().availableGeometry()
        return Rect(area.x(), area.y(), area.width(), area.height())

    def _place(self) -> Place:
        if self._edge is not None:
            return Place(top=self._edge)
        return self.places.get(self._screen().name(), Place())

    def fit(self) -> None:
        """Give every part the size it needs now. The edge that it holds on to stays where it is."""
        area = self.area()
        wide = dock.width(area)
        room = wide - 2 * INSIDE
        self.setFixedWidth(wide + 2 * MARGIN)
        self.facts.narrow(room < 400)
        narrow = self.stop_button.isVisibleTo(self) and room - self.buttons.sizeHint().width() - 32 < WORDS_LEAST
        self.row.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        self.field.setFixedHeight(self.field.lines() * self.field.fontMetrics().lineSpacing() + 6)
        document = self.reply_box.document()
        document.setTextWidth(room)
        self.reply_box.setFixedHeight(min(REPLY_MAX, round(area.h * 0.4), round(document.size().height()) + 4))
        past = not self.question and any(not p.isHidden() for p in (self.heard, self.reply_box, self.steps))
        self.past.setVisible(past)
        self.body.setVisible(past or bool(self.question))
        top = self._place().top
        self.column.setDirection(QBoxLayout.Direction.BottomToTop if top else QBoxLayout.Direction.TopToBottom)
        self.facts.layout().invalidate()
        needs = max(0, self.facts.layout().totalHeightForWidth(room - 34))  # the card's margins and border
        self.facts_area.setFixedHeight(needs)
        # A scroll bar takes width, so the text would wrap once more, and need the scroll bar only for that.
        self.facts_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        high = self._high()
        over = high - (area.h - 2 * dock.GAP + 2 * MARGIN) if self.question else 0
        if over > 0:
            self.facts_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self.facts_area.setFixedHeight(max(min(needs, FACTS_LEAST), needs - over))
            high = self._high()
        self.facts_area.setFocusPolicy(Qt.FocusPolicy.TabFocus if over > 0 else Qt.FocusPolicy.NoFocus)
        self.resize(self.width(), high)
        self._ratio = self.devicePixelRatioF()
        self.place()

    def _high(self) -> int:
        """The height that everything in it needs together."""
        # Qt would measure these anew only later, and the bar would have the size from before.
        for part in (self.buttons, self.status, self.past, self.facts, self.card, self.body, self.strip):
            part.layout().invalidate()
            part.updateGeometry()
        self.column.activate()
        # The least height that Qt knows is for text wrapped at its narrowest, and too much for this width.
        return (self.column.totalHeightForWidth(self.width()) if self.column.hasHeightForWidth()
                else self.column.totalSizeHint().height())

    def place(self) -> None:
        x, y = dock.corner(self.area(), self.width() - 2 * MARGIN, self.height() - 2 * MARGIN, self._place())
        self.move(x - MARGIN, y - MARGIN)
        self.update()

    def outline(self) -> Rect | None:
        """The part of the screen that it takes, in real pixels. Safe to call from any thread."""
        if not self.hwnd or not win32.user32.IsWindowVisible(self.hwnd):
            return None
        return win32.frame(self.hwnd).grow(-round(MARGIN * self._ratio))

    def covers(self, rect: Rect) -> bool:
        """Whether it is in front of that part of the screen. Safe to call from any thread."""
        mine = self.outline()
        if mine is None:
            return False
        if rect.w * rect.h > 200_000:  # a page or a canvas: only its middle is used
            rect = Rect(rect.center[0] - 30, rect.center[1] - 30, 60, 60)
        return mine.meet(rect.grow(10)) is not None

    def pointed_at(self) -> bool:
        """Whether the mouse is on one of its buttons, which must not run away then."""
        at = QCursor.pos()
        return any(b.isVisible() and QRect(b.mapToGlobal(QPoint(0, 0)), b.size()).contains(at)
                   for b in (self.stop_button, self.pause_button, self.take_button, self.no, self.edit, self.check, self.yes))

    def dodge(self, rect: Rect) -> None:
        """Out of the way of what is going to be used. What the person chose is kept for the next time it opens."""
        if not self.covers(rect) or self.pointed_at():
            return
        before, top = self._edge, self._place().top
        for edge in (None, not top, top):
            if edge != before or before is None:
                self._edge = edge
                self.fit()
                if not self.covers(rect):
                    return
        self._edge = before
        self.fit()

    def mousePressEvent(self, e: QMouseEvent) -> None:
        if e.button() == Qt.MouseButton.LeftButton and self.windowHandle():
            self._dragged = True
            self.windowHandle().startSystemMove()

    def moveEvent(self, _: object) -> None:
        if self._dragged:  # and not when Windows moves it, because a monitor was unplugged
            self._settle.start()

    def _settled(self) -> None:
        if any(win32.user32.GetAsyncKeyState(button) & 0x8000 for button in (1, 2)):  # still in their hand
            self._settle.start()
            return
        self._dragged, self._edge = False, None
        self.keep_place()

    def keep_place(self) -> None:
        body = Rect(self.x() + MARGIN, self.y() + MARGIN, self.width() - 2 * MARGIN, self.height() - 2 * MARGIN)
        self.places = {**self.places, self._screen().name(): dock.placed(self.area(), body)}
        self.fit()
        self.moved.emit()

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
    @property
    def state(self) -> str:
        """One of controls.STATES."""
        return self._talk or ("waiting" if self.question else self._base)

    def _allowing(self) -> bool:
        return self._base == "stopped" and not self.question and not self._talk

    def _set(self, base: str, words: str = "", note: str = "", active: bool = False, outside: bool = False) -> None:
        was = self._base == "paused"
        self._base, self._words, self._note, self._active, self._outside = base, words, note, active, outside
        if was != (base == "paused"):  # Pause and Resume are one button, so a double click must not press both
            self._not_yet(self.pause_button)
        self._render()

    def _not_yet(self, button: Button) -> None:
        button.setEnabled(False)
        QTimer.singleShot(NOT_YET_MS, button, lambda: button.setEnabled(True))

    def _render(self) -> None:
        """Everything that depends on the state, from how things are now."""
        state, base = self.state, self._base
        done = f"{self._count} action{'s' if self._count != 1 else ''}"
        about = " · ".join(filter(None, ["Another conversation" if self._outside else "", self._target,
                                         f"{done} so far" if self._count else ""]))
        if state == "listening":
            seconds = int(time.monotonic() - self._talk_since)
            words, note = "Listening", f"{seconds // 60}:{seconds % 60:02}"
        elif state == "transcribing":
            words, note = self._talk_words, ""
        elif state == "waiting":
            words, note = "Waiting for you", about
        elif base == "ready":
            words, note = self._target or "Ready", ""
        elif base == "done":  # that the model has finished says nothing about whether it worked
            words, note = "Finished", f"{done} in all" if self._count else "Nothing was clicked or typed"
        else:
            words, note = self._words, self._note or (about if self._active else "")
        self.now.tell(state, words, note)

        stop = self._active or bool(self.question) or bool(self._talk)
        allow = self._allowing()
        self.pause_button.setText("Resume" if base == "paused" else "Pause")
        self.pause_button.setToolTip("Let it use the mouse and keyboard again" if base == "paused" else
                                     "Nothing is clicked or typed until you resume")
        self.pause_button.setVisible(self._active)
        self.take_button.setVisible(self._active and base != "paused")
        if allow and self.stop_button.text() != "Allow again":
            self._not_yet(self.stop_button)
        elif not allow:
            self.stop_button.setEnabled(True)  # Stop is never kept waiting
        self.stop_button.setText("Allow again" if allow else "Stop")
        self.stop_button.setToolTip("Let it use the screen again" if allow else "Stop (Esc twice, anywhere)")
        self.stop_button.setVisible(stop or allow)
        self.buttons.setVisible(stop or allow)
        self.keys.setText("Esc twice to stop" if stop else f"Hold {self.shortcut} to talk" if self.shortcut else "")
        self.keys.setToolTip(self.keys.text())
        self.steps_button.setVisible(bool(self._count))
        self.field.setPlaceholderText({"listening": "Listening…", "transcribing": self._talk_words}.get(
            self._talk, "Correct it, or add something" if self._active else "What shall I do?"))
        self.field.viewport().update()  # Qt itself repaints only when a placeholder appears or goes, not for other words
        if self.isVisible():
            self.fit()

    def describe(self, mode: str, scope: str, model: str, effort: str, shortcut: str) -> None:
        self.mode_button.pick(mode)
        self.scope_button.pick(scope)
        self.model_action.setText("Model: " + "  ·  ".join(filter(None, [model or "Freehand's own", effort])))
        self.shortcut = " + ".join(k.capitalize() for k in shortcut.split("+"))
        self._render()

    def aim(self, target: str) -> None:
        """The window that it would work in."""
        if target != self._target:
            self._target = target
            self._render()

    def list_steps(self, steps: list[str], count: int) -> None:
        """*steps*: the latest of them; *count*: all."""
        shown = steps[-STEPS_SHOWN:]
        before = count - len(shown)
        self.steps.setText("\n".join([*([f"{before} before these"] if before else []), *shown]))
        self._count = count
        if not count:
            self._open_steps(False)
        self._render()

    def _toggle_steps(self) -> None:
        self._open_steps(self.steps.isHidden())
        self.fit()

    def _open_steps(self, shown: bool) -> None:
        self.steps.setVisible(shown)
        self.steps_button.setText("Hide steps" if shown else "Show steps")

    def listen(self, state: str) -> None:
        """*state*: "" for at rest, "listening", or what is going on with what was said."""
        self._talk = state if state in ("", "listening") else "transcribing"
        self._talk_words, self._talk_since = state, time.monotonic()
        self._second.start() if state == "listening" else self._second.stop()
        self.mic.level = 0.01 if state == "listening" else 0
        self.mic.tint(theme.current().accent if state == "listening" else theme.current().muted)
        self.mic.setToolTip("Stop and send" if state == "listening" else "Talk")
        self.mic.setAccessibleName(self.mic.toolTip())
        self._render()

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

    def working(self, text: str, outside: bool = False) -> None:
        self._set("running", text, active=True, outside=outside)

    def guiding(self, text: str, outside: bool = False) -> None:
        self._set("guiding", text, active=True, outside=outside)

    def held(self, text: str, note: str = "") -> None:
        """Paused, or the person has control."""
        self._set("paused", text, note, active=True)

    def halted(self, text: str, note: str = "") -> None:
        self._set("stopped", text, note)

    def trouble(self, text: str, note: str = "", active: bool = False) -> None:
        """*active*: the task may still be going on."""
        self._set("problem", text, note, active=active)

    def done(self) -> None:
        self._set("done")

    def rest(self) -> None:
        self._set("ready")

    # ---- questions ------------------------------------------------------------------------------------------------------
    def ask(self, question: Question) -> None:
        if self.question:
            self.withdraw(self.question)
        self.question, review = question, question.review
        self.asked.setText(breakable(review.question))
        self.detail.setText(breakable(f"in {review.where}"))
        self.detail.setVisible(bool(review.where))
        self.facts.tell([(f.name, f.value, f.known) for f in review.facts])
        self.claim.setText(breakable(f"The model says, unchecked: {review.claim}"))
        self.claim.setVisible(bool(review.claim))
        self.only.setText((f"{review.more} more filled-in fields are not shown. " if review.more else "")
                          + "This allows only the action above, once.")
        self.check.setText(review.check)
        self.check.setAccessibleName(review.check)
        self.check.setChecked(False)
        self.check.setVisible(bool(review.check))
        self.hint.hide()
        self.edit.setVisible(review.editable)
        self.yes.setText(review.verb)
        self.card.setAccessibleName(f"{review.question} " + ". ".join(f"{f.name}: {f.value}" for f in review.facts))
        self._answerable = False  # so that a click meant for something else is not a yes
        self._allow_yes()
        QTimer.singleShot(NOT_YET_MS, self, lambda: self._now_answerable(question))
        announce(self.card, self.card.accessibleName())
        self.card.show()
        self.open(focus=False)
        self._render()

    def _now_answerable(self, question: Question) -> None:
        if self.question is question:  # and not a later one
            self._answerable = True
            self._allow_yes()

    def _allow_yes(self) -> None:
        review = self.question.review if self.question else None
        self.yes.setEnabled(bool(review) and self._answerable and (not review.check or self.check.isChecked()))

    def tell_how(self, words: str) -> None:
        """Why what was said or written does not count as an answer."""
        self.hint.setText(words)
        self.hint.show()
        announce(self.card, words)
        self.fit()

    def reply_to_question(self, answer: str) -> None:
        question, self.question = self.question, None
        self.card.hide()
        self._render()
        if question:
            question.settle(answer)

    def withdraw(self, question: Question) -> None:
        if self.question is question:
            self.reply_to_question("late")


def open_link(url: QUrl) -> None:
    if url.scheme() in ("http", "https", "mailto"):
        QDesktopServices.openUrl(url)
