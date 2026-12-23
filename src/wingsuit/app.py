"""The app: the bar, the drawings, voice, and the conversation with Freehand, held together."""

from __future__ import annotations

import base64
import contextlib
import ctypes
import logging
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from wingsuit import cli, config, link, theme, win32
from wingsuit.bar import Bar, Question
from wingsuit.config import SHORTCUTS
from wingsuit.engine import Engine, Mark
from wingsuit.freehand import Freehand, FreehandError
from wingsuit.overlay import Overlay
from wingsuit.voice import Ear, Mouth, VoiceError
from wingsuit.watch import Watcher
from wingsuit.win32 import Rect

ASK_S = 90
TAP_MS = 170  # shorter than this, the shortcut opens the bar; longer, it is for talking
QUIET_AFTER_MS = 9000
YES = re.compile(r"(yes|yep|yeah|ok|okay|sure|go ahead|do it|send it|ya|iya|boleh|oui|ja|sí|si)[.! ]*", re.IGNORECASE)
NO = re.compile(r"(no|nope|don.?t|cancel|stop|tidak|jangan|batal|non|nein)[.! ]*", re.IGNORECASE)
READY = ("This message only sets things up, and the person does not see it. Their messages follow, each with what is on "
         "the screen at that moment. Reply now with the single word: ready")

log = logging.getLogger("wingsuit")


def first_message(settings: dict[str, Any]) -> str:
    parts = [cli.guide()]
    if settings["instructions"]:
        parts.append(f"## About the person, in their words\n\n{settings['instructions']}")
    return "\n\n".join([*parts, READY])


class Stage(QObject):
    """What the engine shows. It calls from its own threads; these signals bring each call to the windows' thread."""

    marked = Signal(object)
    cleared = Signal()
    spoke = Signal(str, bool)
    did = Signal(str)
    handed = Signal(bool)
    in_the_way = Signal(object, object)
    asked = Signal(object)
    dropped = Signal(object)

    def __init__(self, bar: Bar) -> None:
        super().__init__()
        self.bar = bar
        self.talking = False  # the person says something, or it is being written down

    def show(self, mark: Mark) -> None:
        self.marked.emit(mark)

    def clear(self) -> None:
        self.cleared.emit()

    def say(self, text: str, aloud: bool) -> None:
        self.spoke.emit(text, aloud)

    def doing(self, text: str) -> None:
        self.did.emit(text)

    def person(self, busy: bool) -> None:
        self.handed.emit(busy)

    def typing(self) -> bool:
        return self.bar.typing or self.talking

    def make_way(self, rect: Rect) -> None:
        if self.bar.covers(rect):
            moved = threading.Event()
            self.in_the_way.emit(rect, moved)
            moved.wait(0.6)

    def ask(self, question: str, detail: str, halted: Callable[[], bool]) -> str:
        asked = Question(question, detail)
        self.asked.emit(asked)
        end = time.monotonic() + ASK_S
        while not asked.done.wait(0.1):
            if halted() or time.monotonic() > end:
                self.dropped.emit(asked)
                return "late"
        return asked.answer


class App(QObject):
    event = Signal(object, dict)  # the conversation, and what happened in it
    pointer = Signal(int, int)
    failed = Signal(str, str)  # the message that was not sent, and why
    heard = Signal(str, str)  # what was said, or what went wrong
    level = Signal(float)
    note = Signal(str)
    hotkey = Signal(bool)
    esc_twice = Signal()
    wanted = Signal(str)
    visited = Signal()
    models = Signal(list)

    def __init__(self) -> None:
        super().__init__()
        self.settings = config.load()
        self.bar = Bar()
        self.stage = Stage(self.bar)
        self.watcher = Watcher(self.esc_twice.emit, self.hotkey.emit, [self.settings["shortcut"], *SHORTCUTS])
        self.engine = Engine(self.stage, self.watcher, self.settings)
        self.overlay = Overlay(self.engine.where, self.settings["recordable"])
        self.engine.hands.on_move = self.pointer.emit
        self.freehand = self.conversation()
        self.ear, self.mouth = Ear(self.level.emit), Mouth()
        self.pool = ThreadPoolExecutor(4, "wingsuit-work")
        self.post = ThreadPoolExecutor(1, "wingsuit-post")  # messages, in the order they were written
        self.voice = ThreadPoolExecutor(1, "wingsuit-ear")  # in order too: start, then stop
        self.starting: Future[str] | None = None
        self.busy = False  # Freehand is working on what the person asked here
        self.live = False  # and has begun with it: anything earlier belongs to a turn that was stopped
        self.unread: list[str] = []  # sent while it worked, and not with the model yet
        self.engine.unread = lambda session: bool(self.unread) and session == self.freehand.session
        self.stops = 0  # a message written before a stop is not sent after it
        self.named = False
        self.listening = False
        self.answer_so_far, self.new_text = "", True
        self.last_visit = 0.0
        self.settings_window: Any = None
        self._connect()
        self.watcher.start()
        self.watcher.ready.wait(3)
        self.bar.recordable = self.settings["recordable"]
        self.describe()

    def _connect(self) -> None:
        bar, stage = self.bar, self.stage
        stage.marked.connect(self.overlay.show)
        stage.cleared.connect(self.overlay.clear)
        stage.spoke.connect(self.say)
        stage.did.connect(self.doing)
        stage.handed.connect(lambda busy: self.doing("You have the mouse. I go on when you pause." if busy else "Going on"))
        stage.in_the_way.connect(lambda rect, moved: (bar.dodge(rect), moved.set()))
        stage.asked.connect(self.ask)
        stage.dropped.connect(bar.withdraw)
        bar.sent.connect(self.send)
        bar.stopped.connect(self.stop)
        bar.allowed.connect(self.allow)
        bar.talk.connect(self.talk)
        bar.mode_chosen.connect(lambda mode: self.change({**self.settings, "mode": mode}))
        bar.chosen.connect(lambda what: {"new": self.new, "outside": self.show_steps,
                                         "settings": self.open_settings}[what]())
        self.event.connect(self.on_event)
        self.pointer.connect(self.overlay.halo.follow)
        self.failed.connect(self.on_failed)
        self.heard.connect(self.on_heard)
        self.level.connect(bar.hear)
        self.note.connect(bar.listen)
        self.hotkey.connect(self.on_hotkey)
        self.esc_twice.connect(self.on_esc_twice)
        self.wanted.connect(self.on_wanted)
        self.visited.connect(self.on_visit)
        self.hold = QTimer(self, singleShot=True, interval=TAP_MS)
        self.hold.timeout.connect(self.listen)
        self.quiet = QTimer(self, singleShot=True, interval=QUIET_AFTER_MS)
        self.quiet.timeout.connect(self.leave)
        front = QTimer(self, interval=150)
        front.timeout.connect(self.engine.note_front)
        front.start()

        self.tray = QSystemTrayIcon(theme.logo_icon(), self)
        self.tray.setToolTip("Wingsuit")
        self.tray_menu = QMenu()
        for name, action in (("Open", lambda: self.on_wanted("show")), ("New conversation", self.new),
                             ("Settings", self.open_settings), ("Quit", lambda: self.on_wanted("quit"))):
            self.tray_menu.addAction(name).triggered.connect(lambda _=False, a=action: a())
        self.tray.setContextMenu(self.tray_menu)
        self.tray.activated.connect(lambda why: self.toggle() if why == QSystemTrayIcon.ActivationReason.Trigger else None)
        self.tray.show()

    # ---- commands from outside ----------------------------------------------------------------------------------------
    def answer(self, request: dict[str, Any], gone: Callable[[], bool]) -> dict[str, Any]:
        """A `wingsuit` command, from the conversation in the bar or from any other. Runs in its own thread."""
        if what := request.get("app"):
            self.wanted.emit(what)
            return {"ok": True, "text": ""}
        session = Path(request.get("session") or "").name
        if session != self.freehand.session or not session:
            self.last_visit = time.monotonic()
            self.visited.emit()
        reply = self.engine.run([str(a) for a in request["argv"]], session, gone)
        answer: dict[str, Any] = {"ok": reply.ok, "text": reply.text}
        if reply.picture:
            width, height = reply.picture.size
            answer["picture"] = {"jpeg": base64.b64encode(reply.picture.data).decode(),
                                 "caption": f"Picture taken at {time.strftime('%H:%M:%S')}, {width}x{height}: X,Y targets "
                                            "are pixels in it."}
        return answer

    def on_wanted(self, what: str) -> None:
        if what == "quit":
            self.engine.stop()
            self.overlay.clear()
            self.tray.hide()
            QApplication.quit()
        else:
            self.open()

    def on_visit(self) -> None:
        """Another conversation uses the screen: the person sees what it does, and can stop it."""
        self.quiet.stop()
        if not self.bar.isVisible():
            self.bar.open(focus=False)

    def leave(self) -> None:
        if not (self.busy or self.bar.question or self.bar.typing or self.engine.halt.is_set()):
            self.bar.rest()
            if not self.bar.reply_box.isVisible():
                self.bar.hide()

    # ---- the bar --------------------------------------------------------------------------------------------------------
    def describe(self) -> None:
        self.bar.describe(self.settings["mode"], self.settings["model"], self.settings["effort"], self.watcher.hotkey)

    def open(self) -> None:
        self.engine.note_front()
        self.bar.open()
        self.warm()

    def toggle(self) -> None:
        if self.bar.isVisible() and self.bar.isActiveWindow():
            self.bar.put_away()
        else:
            self.open()

    def say(self, text: str, aloud: bool) -> None:
        self.bar.reply(text)
        self.bar.open(focus=False)
        if aloud:
            self.mouth.say(text)

    def doing(self, text: str) -> None:
        if self.engine.halt.is_set():
            return  # from a command that was still under way: the bar goes on saying that everything is stopped
        if text:
            self.bar.working(text)
        elif self.busy:
            self.bar.working("Thinking")
        else:
            self.quiet.start()

    def ask(self, question: Question) -> None:
        self.bar.ask(question)
        if self.settings["speak"]:
            self.mouth.say(f"{question.text} {question.detail}")

    # ---- the conversation ---------------------------------------------------------------------------------------------
    def conversation(self) -> Freehand:
        return Freehand(config.home() / "workspace", self.event.emit)

    def warm(self) -> Future[str]:
        """Have a conversation ready, so that the first message does not wait for one to start."""
        if self.starting is None or (self.starting.done() and self.starting.exception()):
            self.starting = self.pool.submit(self.freehand.start, first_message(self.settings), self.settings["model"],
                                             self.settings["effort"])
        return self.starting

    def new(self) -> None:
        self.end_turn()
        self.freehand.close()
        self.freehand, self.starting, self.named = self.conversation(), None, False
        self.engine.resume()
        self.overlay.clear()
        self.bar.heard.hide()
        self.bar.reply("")
        self.bar.rest()
        self.open()

    def send(self, words: str) -> None:
        if self.bar.question:
            yes = bool(YES.fullmatch(words))
            self.bar.reply_to_question("yes" if yes else "no")
            if yes or NO.fullmatch(words):
                return  # anything else is a no that says what to do instead
        self.engine.resume()
        self.mouth.say("")
        steering, self.busy = self.busy, True
        self.bar.said(words)
        self.bar.working("Thinking" if self.freehand.session else "Starting")
        if not steering:
            self.answer_so_far = ""
            self.overlay.clear()
        if self.bar.isActiveWindow() and self.engine.last_front:
            win32.activate(self.engine.last_front)
        self.post.submit(self._send, self.freehand, self.warm(), words, steering, self.stops)

    def _send(self, freehand: Freehand, starting: Future[str], words: str, steering: bool, stops: int) -> None:
        try:
            session = starting.result(200)
            text, pictures = words, []
            if not steering:
                freehand.idle.wait(20)  # a turn that was just stopped takes a moment to end
                seen = self.engine.run(["look", "--picture"] if self.settings["picture"] else ["look"], session)
                text = f"{words}\n\n<screen>\n{seen.text}\n</screen>"
                pictures = [seen.picture.data] if seen.picture else []
            if stops != self.stops:
                return
            if steering:
                self.unread.append(words)
            if freehand.send(text, pictures) == "started":  # the turn it was meant for had just ended
                self.was_read(words)
            if stops != self.stops:
                self.was_read(words)
                freehand.interrupt()
            elif not self.named:
                self.named = True
                freehand.name(f"Wingsuit: {words[:80]}")
        except Exception as exc:
            self.was_read(words)
            if not isinstance(exc, FreehandError):
                log.exception("A message was not sent")
            if stops == self.stops:
                self.failed.emit(words, str(exc) if isinstance(exc, FreehandError) else
                                 f"Something went wrong in Wingsuit: {type(exc).__name__}: {exc}")

    def was_read(self, words: str) -> None:
        with contextlib.suppress(ValueError):
            self.unread.remove(words)

    def on_failed(self, words: str, why: str) -> None:
        self.busy = self.live = False
        self.bar.rest()
        self.bar.reply(why)
        self.bar.give_back(words)
        self.bar.open(focus=False)

    def on_event(self, freehand: Freehand, event: dict[str, Any]) -> None:
        if freehand is not self.freehand:
            return
        if event["type"] == "user" and not self.engine.halt.is_set():
            if not self.busy:  # it was written in Freehand's own window
                self.bar.open(focus=False)
            self.busy = self.live = True
            if "queue_id" in event and self.unread:  # one that waited, and they arrive in order
                self.unread.pop(0)
        if not (self.busy and self.live):
            return
        match event["type"]:
            case "hello" if not (event.get("state") or {}).get("busy", True):
                self.finished()  # it ended while the connection was down
            case "model_call":
                self.new_text = True
                self.bar.working("Thinking")
            case "text":
                self.answer_so_far = ("" if self.new_text else self.answer_so_far) + event.get("delta", "")
                self.new_text = False
                self.bar.reply(self.answer_so_far)
            case "tool_start":
                self.bar.working(str((event.get("args") or {}).get("description") or "Working"))
            case "retry":
                self.bar.working("The model service is busy. Trying again")
            case "turn_end" if event.get("status") not in ("replied", "done", "interrupted"):
                self.answer_so_far = f"Freehand could not finish: {event.get('summary') or event.get('status')}"
                self.bar.reply(self.answer_so_far)
            case "idle":
                self.finished()

    def finished(self) -> None:
        self.busy = self.live = False
        self.unread.clear()
        self.bar.rest()
        self.bar.open(focus=False)
        if self.settings["speak"]:
            self.mouth.say(re.sub(r"[*_`#]|\(https?://\S+\)", "", self.answer_so_far))

    # ---- stopping -----------------------------------------------------------------------------------------------------
    def on_esc_twice(self) -> None:
        """Esc twice means many things in other apps, so it counts only while there is something to stop."""
        if self.busy or self.overlay.drawn or self.engine.running() or time.monotonic() - self.last_visit < 60:
            self.stop()

    def stop(self) -> None:
        self.engine.stop()
        self.mouth.say("")
        self.overlay.clear()
        if self.bar.question:
            self.bar.reply_to_question("no")
        self.end_turn()
        self.bar.halted("Stopped. Write what to do instead, or allow it to go on using the screen.")
        self.bar.open(focus=False)

    def end_turn(self) -> None:
        """Stop Freehand's work here, and drop what has not been sent to it yet."""
        self.stops += 1
        if self.busy:
            self.pool.submit(self._interrupt, self.freehand)
        self.busy = self.live = False
        self.unread.clear()

    def _interrupt(self, freehand: Freehand) -> None:
        try:
            freehand.interrupt()
        except FreehandError:
            log.exception("Freehand was not stopped")

    def allow(self) -> None:
        self.engine.resume()
        self.bar.rest()

    # ---- voice ----------------------------------------------------------------------------------------------------------
    def on_hotkey(self, down: bool) -> None:
        if down:
            self.engine.note_front()
            self.hold.start()
        elif self.hold.isActive():
            self.hold.stop()
            self.toggle()
        elif self.listening:
            self.write_down()

    def talk(self) -> None:
        self.write_down() if self.listening else self.listen()

    def listen(self) -> None:
        self.listening = self.stage.talking = True
        self.mouth.say("")
        self.bar.open(focus=False)
        self.bar.listen("listening")
        self.warm()
        self.voice.submit(self._listen)

    def _listen(self) -> None:
        try:
            self.ear.start(self.settings["microphone"])
        except VoiceError as exc:
            self.heard.emit("", str(exc))
        else:
            self.pool.submit(self._get_ready_to_write)

    def _get_ready_to_write(self) -> None:
        """While the person still talks, so that the first words after a start do not wait for the speech model."""
        with contextlib.suppress(VoiceError):  # it is tried again, and told, when there is something to write down
            self.ear.load(self.settings["voice_model"])

    def write_down(self) -> None:
        self.listening = False
        self.bar.listen("Writing down what you said…")
        self.voice.submit(self._write_down)

    def _write_down(self) -> None:
        try:
            sound = self.ear.stop()
            self.ear.load(self.settings["voice_model"], self.note.emit)
            words = self.ear.write(sound)
            self.heard.emit(words, "" if words else "I heard nothing. Hold the shortcut while you talk.")
        except VoiceError as exc:
            self.heard.emit("", str(exc))
        except Exception as exc:
            log.exception("Speech was not turned into text")
            self.heard.emit("", f"That could not be turned into text: {exc}")

    def on_heard(self, words: str, problem: str) -> None:
        self.listening = False
        self.bar.listen("")
        if words:
            self.send(words)
        elif problem:
            self.bar.reply(problem)
        self.stage.talking = False

    # ---- settings -----------------------------------------------------------------------------------------------------
    def open_settings(self) -> None:
        from wingsuit.settings import Settings
        if self.settings_window:
            self.settings_window.activateWindow()
            return
        window = self.settings_window = Settings(self.settings)
        window.saved.connect(self.change)
        window.finished.connect(lambda _: QTimer.singleShot(0, self._drop_settings))  # not while it is still closing
        self.models.connect(window.offer_models)
        self.pool.submit(self._list_models)
        window.show()
        window.activateWindow()

    def _drop_settings(self) -> None:
        self.settings_window = None

    def _list_models(self) -> None:
        try:
            self.models.emit(self.freehand.models())
        except (FreehandError, OSError):
            log.exception("Models were not listed")

    def change(self, new: dict[str, Any]) -> None:
        old = dict(self.settings)
        self.settings.update(new)  # the engine reads the same dictionary
        config.save(self.settings)
        if new["shortcut"] != old["shortcut"]:
            self.watcher.use_hotkeys([new["shortcut"], *SHORTCUTS])
            QTimer.singleShot(200, self.describe)
        self.overlay.recordable = self.settings["recordable"]
        self.bar.record(self.settings["recordable"])
        self.describe()
        if any(new[k] != old[k] for k in ("model", "effort", "instructions")):
            self.new()

    def show_steps(self) -> None:
        if self.freehand.session:
            QDesktopServices.openUrl(QUrl(self.freehand.page()))


def main() -> int:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Wingsuit")
    config.home().mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(config.home() / "log.txt", maxBytes=400_000, backupCount=1, encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, handlers=[handler], format="%(asctime)s %(levelname)s %(message)s")
    sys.excepthook = lambda *e: log.error("Unexpected", exc_info=e)
    threading.excepthook = lambda e: log.error("Unexpected", exc_info=(e.exc_type, e.exc_value, e.exc_traceback))

    qt = QApplication(sys.argv[:1])
    qt.setApplicationName("Wingsuit")
    qt.setWindowIcon(theme.logo_icon())
    qt.setQuitOnLastWindowClosed(False)
    waiting: list[App] = []
    ready = threading.Event()

    def answer(request: dict[str, Any], gone: Callable[[], bool]) -> dict[str, Any]:
        ready.wait(15)
        return waiting[0].answer(request, gone)

    try:
        server = link.Server(answer)
    except PermissionError:  # it runs already
        if "--quiet" not in sys.argv:
            link.call({"app": "show"})
        return 0
    app = App()
    waiting.append(app)
    ready.set()
    if "--quiet" not in sys.argv:
        QTimer.singleShot(0, app.open)
    code = qt.exec()
    server.close()
    app.watcher.stop()
    logging.shutdown()
    os._exit(code)  # a thread that still waits for Freehand must not keep the app alive


if __name__ == "__main__":
    raise SystemExit(main())
