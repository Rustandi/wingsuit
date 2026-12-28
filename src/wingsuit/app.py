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
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from concurrent.futures import wait as wait_for
from dataclasses import dataclass
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from wingsuit import callers, cli, config, dock, instant, link, theme, win32
from wingsuit.bar import Bar, Question
from wingsuit.config import SHORTCUTS
from wingsuit.engine import STOPPED, Engine, Mark, Reply
from wingsuit.freehand import Freehand, FreehandError
from wingsuit.handoff import State
from wingsuit.instant import Instant
from wingsuit.notes import BROWSERS
from wingsuit.overlay import Overlay
from wingsuit.policy import Policy
from wingsuit.review import Review
from wingsuit.voice import Ear, Mouth, VoiceError
from wingsuit.watch import Watcher
from wingsuit.win32 import Rect

ASK_S = 90
STEPS_KEPT = 20
BAR = "bar"  # stands for the conversation until there is one
NOT_DONE = {"declined": "It was not done.", "no_answer": "It was not done: the question was not answered."}
TAP_MS = 170  # shorter than this, the shortcut opens the bar; longer, it is for talking
QUIET_AFTER_MS = 9000
YES = re.compile(r"(yes|yep|yeah|ok|okay|sure|go ahead|do it|send it|ya|iya|boleh|oui|ja|sí|si)[.! ]*", re.IGNORECASE)
# Of what was heard, only this is a yes: "okay" and "sure" are also what noise is often written down as.
SAID_YES = re.compile(r"(yes|yes,? please|yes,? (?:do|send|delete) it|send it|do it|go ahead|ya|iya|oui|ja|sí|si)[.! ]*",
                      re.IGNORECASE)
NO = re.compile(r"(no|nope|don.?t|cancel|stop|tidak|jangan|batal|non|nein)[.! ]*", re.IGNORECASE)
READY = ("This message only sets things up, and the person does not see it. Their messages follow, each with what is on "
         "the screen at that moment. Reply now with the single word: ready")

log = logging.getLogger("wingsuit")


def about(settings: dict[str, Any]) -> str:
    """What the model is told before the person's first message: how to use Wingsuit, and who they are."""
    parts = [cli.guide()]
    if settings["instructions"]:
        parts.append(f"## About the person, in their words\n\n{settings['instructions']}")
    return "\n\n".join(parts)


@dataclass
class Untold:
    words: str
    ok: bool
    came: str  # what came of it, which can name windows and buttons


def earlier(untold: list[Untold], policy: Policy) -> str:
    """What was done at once since the model was last here. It would wonder otherwise, and may be asked to undo it."""
    if not untold:
        return ""
    lines = [f'- "{u.words}": {"" if u.ok else "failed. "}'
             + (u.came if policy.sees and not policy.hides(u.came) else "").replace("\n", " ") for u in untold[-20:]]
    return ("\n\n<done_before>\nThe person asked for this before, and Wingsuit tried it without you. Each line says what came "
            "of it, as far as you may see that:\n" + "\n".join(lines) + "\n</done_before>")


@dataclass(eq=False)
class Take:
    """One time that the person talks, from the microphone to the words."""
    stops: int  # how often they had pressed stop when they began
    question: Question | None = None  # what was asked then: their words are no answer to a later one


class Stage(QObject):
    """What the engine shows. It calls from its own threads; these signals bring each call to the windows' thread. The
    last value of each is the count of stops when its command began: a stop can overtake a signal on its way."""

    marked = Signal(object, int)
    cleared = Signal(int)
    spoke = Signal(str, bool, int)
    did = Signal(str, int)
    stepped = Signal(str, str, int)
    guided = Signal(str, int)
    handed = Signal(bool, int)
    paused = Signal()
    in_the_way = Signal(object, object, int)
    asked = Signal(object, int)
    dropped = Signal(object)

    def __init__(self, bar: Bar) -> None:
        super().__init__()
        self.bar = bar
        self.talking = False  # the person says something, or it is being written down
        self.began: Callable[[], int] = lambda: 0

    def show(self, mark: Mark) -> None:
        self.marked.emit(mark, self.began())

    def clear(self) -> None:
        self.cleared.emit(self.began())

    def say(self, text: str, aloud: bool) -> None:
        self.spoke.emit(text, aloud, self.began())

    def doing(self, text: str) -> None:
        self.did.emit(text, self.began())

    def person(self, busy: bool) -> None:
        self.handed.emit(busy, self.began())

    def step(self, text: str, owner: str) -> None:
        self.stepped.emit(text, owner, self.began())

    def guiding(self, text: str) -> None:
        self.guided.emit(text, self.began())

    def held(self) -> None:
        self.paused.emit()

    def typing(self) -> bool:
        return self.bar.typing or self.talking

    def make_way(self, rect: Rect) -> None:
        if self.bar.covers(rect):
            moved = threading.Event()
            self.in_the_way.emit(rect, moved, self.began())
            moved.wait(0.6)

    def ask(self, review: Review, halted: Callable[[], bool]) -> str:
        asked = Question(review)
        self.asked.emit(asked, self.began())
        end = time.monotonic() + ASK_S
        while not asked.done.wait(0.1):
            if halted() or time.monotonic() > end:
                self.dropped.emit(asked)
                return "late"
        return asked.answer


class App(QObject):
    event = Signal(object, dict, int)  # the conversation, what happened in it, and which turn it belongs to
    pointer = Signal(int, int)
    done_at_once = Signal(int, int, object, object)  # the stops before it, which one, what it became, and the reply
    failed = Signal(int, str, str, bool)  # the stops before it, the message, why, and whether it may have arrived
    heard = Signal(object, str, str)  # the take, what was said, or what went wrong
    level = Signal(float)
    note = Signal(object, str)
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
        self.watcher = Watcher(self.on_esc_twice, self.hotkey.emit, [self.settings["shortcut"], *SHORTCUTS])
        self.engine = Engine(self.stage, self.watcher, self.settings)
        self.stage.began = self.engine.began
        self.overlay = Overlay(self.engine.where, self.settings["recordable"], self.bar.outline)
        self.engine.hands.on_move = self.pointer.emit
        self.freehand = self.conversation()
        self.ear, self.mouth = Ear(self.level.emit), Mouth()
        self.pool = ThreadPoolExecutor(4, "wingsuit-work")
        self.post = ThreadPoolExecutor(1, "wingsuit-post")  # messages, in the order they were written
        self.voice = ThreadPoolExecutor(1, "wingsuit-ear")  # in order too: start, then stop
        self.starting: Future[str] | None = None  # the conversation, made for its first message
        self.reaching: Future[None] | None = None  # a look for Freehand's local service
        self.busy = False  # Freehand is working on what the person asked here
        self.live = False  # and has begun with it: anything earlier belongs to a turn that was stopped
        self.again: tuple[Instant, int] | None = None  # what was done at once last, and the window that was in front then
        self.untold: list[Untold] = []  # what was done at once, and the model does not know of yet
        self.for_model = False  # while busy: a message for the model is among what is being done, so the next one steers
        self.missed: list[str] = []  # what did not work of what was done at once, while there was more to do
        self.nth = 0  # counts what is done at once, so that only the end of the last one ends the work
        self.handed = -1  # the stops before what was to be done at once went to the model instead
        self.beginning = threading.Lock()
        self.unread: list[str] = []  # sent while it worked, and not with the model yet
        self.engine.unread = lambda session: bool(self.unread) and session == self.freehand.session
        self.turn = 0  # the count of stops when Freehand's turn began: what an older turn says or does is ignored
        self.ending: list[Freehand] = []  # left while they still worked: their commands are refused until they end
        self.interrupting: threading.Thread | None = None
        self.named = False
        self.listening = False
        self.take: Take | None = None  # the latest, until its words are here
        self.held: Take | None = None  # the one that ends when the shortcut is let go
        self.answer_so_far, self.new_text = "", True
        self.troubled = False  # the turn has ended without an answer
        self.offline = False
        self.steps: deque[str] = deque(maxlen=STEPS_KEPT)  # the latest actions of one conversation
        self.step_count, self.steps_of = 0, ""
        self.last_visit = 0.0
        self.settings_window: Any = None
        self._connect()
        self.watcher.start()
        self.watcher.ready.wait(3)
        self.bar.recordable = self.settings["recordable"]
        self.bar.places = dock.read(self.settings["places"])
        self.describe()
        notes = []
        if self.watcher.problem:
            log.error("The person cannot be noticed: %s", self.watcher.problem)
            notes.append("Wingsuit cannot notice when you take over or press Esc twice, so it will not use the mouse "
                         f"or keyboard: {self.watcher.problem}. Restart Wingsuit to try again.")
        if not config.scope_chosen():
            notes.append("Wingsuit sees the active window, and sends a picture of it to your model with each message. "
                         "To change that, use **Sees** below." if Policy.of(self.settings).pictures() else
                         "Wingsuit sees the names, text and values of controls in the active window, and takes no "
                         "pictures. To let it send pictures too, choose **This window** under **Sees** below.")
            with contextlib.suppress(OSError):
                config.save(self.settings)  # said once
        if notes:
            self.bar.reply("\n\n".join(notes))
            self.bar.open(focus=False)

    def _connect(self) -> None:
        bar, stage = self.bar, self.stage
        stage.marked.connect(self.unless_stopped(self.overlay.show))
        stage.cleared.connect(self.unless_stopped(self.overlay.clear))
        stage.spoke.connect(self.unless_stopped(self.say))
        stage.did.connect(self.unless_stopped(self.doing))
        stage.handed.connect(self.unless_stopped(
            lambda busy: self.doing("You have the mouse. I go on when you pause." if busy else "Going on")))
        stage.in_the_way.connect(self.unless_stopped(lambda rect, moved: (bar.dodge(rect), moved.set())))
        stage.asked.connect(lambda question, stops: self.ask(question) if stops == self.engine.stops
                            else question.settle("late"))
        stage.stepped.connect(self.unless_stopped(self.on_step))
        stage.guided.connect(self.unless_stopped(self.guide))
        stage.dropped.connect(bar.withdraw)
        bar.moved.connect(self.keep_places)
        stage.paused.connect(self.show_held)
        bar.paused.connect(self.pause)
        bar.took.connect(self.take_over)
        bar.edited.connect(self.edit)
        bar.resumed.connect(self.resume)
        bar.sent.connect(self.send)
        bar.stopped.connect(self.stop)
        bar.allowed.connect(self.allow)
        bar.talk.connect(self.talk)
        bar.mode_chosen.connect(lambda mode: self.change({**self.settings, "mode": mode}))
        bar.scope_chosen.connect(lambda scope: self.change({**self.settings, "scope": scope}))
        bar.chosen.connect(lambda what: {"new": self.new, "outside": self.show_steps,
                                         "settings": self.open_settings}[what]())
        self.event.connect(self.on_event)
        self.pointer.connect(self.overlay.halo.follow)
        self.failed.connect(self.on_failed)
        self.done_at_once.connect(self.on_done_at_once)
        self.heard.connect(self.on_heard)
        self.level.connect(bar.hear)
        self.note.connect(lambda take, state: bar.listen(state) if take is self.take else None)
        self.hotkey.connect(self.on_hotkey)
        self.esc_twice.connect(self.stop)
        self.wanted.connect(self.on_wanted)
        self.visited.connect(self.on_visit)
        self.hold = QTimer(self, singleShot=True, interval=TAP_MS)
        self.hold.timeout.connect(self.on_held)
        self.quiet = QTimer(self, singleShot=True, interval=QUIET_AFTER_MS)
        self.quiet.timeout.connect(self.leave)
        front = QTimer(self, interval=150)
        front.timeout.connect(self.look_front)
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

    def unless_stopped(self, show: Callable[..., Any]) -> Callable[..., None]:
        def slot(*args: Any) -> None:
            if args[-1] == self.engine.stops:
                show(*args[:-1])
        return slot

    # ---- commands from outside ----------------------------------------------------------------------------------------
    def answer(self, request: dict[str, Any], gone: Callable[[], bool]) -> dict[str, Any]:
        """A `wingsuit` command, from the conversation in the bar or from any other. Runs in its own thread."""
        if what := request.get("app"):
            self.wanted.emit(what)
            return {"ok": True, "text": ""}
        session = Path(request.get("session") or "").name
        if session and (any(old.session == session for old in list(self.ending))
                        or (session == self.freehand.session and self.turn != self.engine.stops)):
            return {"ok": False, "text": STOPPED}  # its turn was stopped, and has not noticed yet
        if session != self.freehand.session or not session:
            self.last_visit = time.monotonic()
            self.visited.emit()
        caller = callers.identify(session, int(request.get("process") or 0), bar=session == self.freehand.session)
        reply = self.engine.run([str(a) for a in request["argv"]], caller, gone)
        answer: dict[str, Any] = {"ok": reply.ok, "text": reply.text}
        if reply.reason:
            answer["reason"] = reply.reason
        if reply.picture:
            width, height = reply.picture.size
            answer["picture"] = {"jpeg": base64.b64encode(reply.picture.data).decode(),
                                 "caption": f"Picture taken at {time.strftime('%H:%M:%S')}, {width}x{height}: X,Y targets "
                                            "are pixels in it."}
        return answer

    def on_wanted(self, what: str) -> None:
        if what == "quit":
            self.engine.stop()
            self.mouth.say("")
            self.hush()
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
        if not (self.busy or self.bar.question or self.bar.typing or self.engine.halt.is_set()
                or self.engine.handoff.held):
            self.bar.rest()
            if not self.bar.reply_box.isVisible():
                self.bar.hide()

    # ---- the bar --------------------------------------------------------------------------------------------------------
    def describe(self) -> None:
        self.bar.describe(self.settings["mode"], self.settings["scope"], self.settings["model"], self.settings["effort"], self.watcher.hotkey)

    def look_front(self) -> None:
        self.engine.note_front()
        if self.bar.isVisible():
            self.bar.aim(self.engine.target())

    def keep_places(self) -> None:
        self.settings["places"] = dock.write(self.bar.places)
        with contextlib.suppress(OSError):
            config.save(self.settings)

    def on_step(self, text: str, owner: str) -> None:
        if owner != self.steps_of:
            self.forget_steps()
            self.steps_of = owner
        self.steps.append(text)
        self.step_count += 1
        self.bar.list_steps(list(self.steps), self.step_count)

    def forget_steps(self) -> None:
        self.steps.clear()
        self.step_count, self.steps_of = 0, ""
        self.bar.list_steps([], 0)

    def outside(self) -> bool:
        """Whether a conversation outside the bar uses the screen."""
        lease = self.engine.leases.current()
        return bool(lease) and lease.kind != "bar"

    def guide(self, text: str) -> None:
        if not self.show_held():
            self.bar.guiding(text, self.outside())

    def open(self) -> None:
        self.engine.note_front()  # before the bar itself is in front
        self.bar.aim(self.engine.target())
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

    def work(self, text: str) -> None:
        """What it does now, unless the person has control: the model may go on thinking then, and that is not news."""
        if not self.show_held():
            self.bar.working(text, self.outside())

    def show_held(self) -> bool:
        """Goes by how things are now, so it does not matter how late it is called."""
        view = self.engine.handoff.view
        if not self.engine.handoff.held:
            return False
        if view.state is State.TAKEN:
            text = "You have control"
        elif view.asked:
            text = "Paused"
        else:
            text = "Paused, as you used the mouse"
        self.bar.held(text, "Another conversation" if view.owner in ("session", "terminal") else
                      "The model is still working" if self.busy else "Its task has ended")
        return True

    def doing(self, text: str) -> None:
        if self.engine.halt.is_set():
            return  # from a command that was still under way: the bar goes on saying that everything is stopped
        if text:
            self.work(text)
        elif self.busy:
            self.work("Thinking")
        else:
            if self.outside():
                self.work("Waiting for its next step")
            elif self.bar.state in ("running", "guiding"):
                self.bar.rest()
            self.quiet.start()

    def ask(self, question: Question) -> None:
        self.bar.ask(question)
        if self.settings["speak"]:
            self.mouth.say(question.review.spoken)

    # ---- the conversation ---------------------------------------------------------------------------------------------
    def conversation(self) -> Freehand:
        # The turn is read when the event comes in: by the time it is shown, another one may have begun.
        return Freehand(config.home() / "workspace", lambda who, event: self.event.emit(who, event, self.turn))

    def warm(self) -> None:
        """See that Freehand's local service answers, so that the first message does not wait for it to start. No
        conversation is made and no model is called: the person may close the bar again."""
        if self.reaching is None or self.reaching.done():
            self.reaching = self.pool.submit(self._reach, self.freehand)

    def _reach(self, freehand: Freehand) -> None:
        try:
            freehand.connect()
        except (FreehandError, OSError):  # it is tried again, and told, when there is a message
            log.warning("Freehand's local service was not reached", exc_info=True)

    def begin(self) -> Future[str]:
        """The conversation that messages go to, made for the first of them."""
        with self.beginning:
            if self.starting is None or (self.starting.done() and self.starting.exception()):
                self.starting = self.pool.submit(self.freehand.begin, about(self.settings), READY, self.settings["model"],
                                                 self.settings["effort"])
            return self.starting

    def new(self) -> None:
        old = self.freehand
        if old.idle.is_set():
            old.close()
        else:
            self.ending.append(old)
        self.end_turn()
        self.freehand, self.starting, self.named = self.conversation(), None, False
        self.again, self.untold = None, []
        self.turn = self.engine.stops
        self.engine.resume()
        self.overlay.clear()
        self.forget_steps()
        self.bar.heard.hide()
        self.bar.reply("")
        self.bar.rest()
        self.open()

    def answered(self, question: Question, words: str, take: Take | None) -> bool:
        """Whether *words* were about the question, and nothing is left to send. *take*: when they were spoken."""
        yes, no = bool(YES.fullmatch(words)), bool(NO.fullmatch(words))
        if take and (yes or no) and take.question is not question:
            self.bar.tell_how("You said that before this question was here. Please answer it again.")
            return True
        if take and yes and not SAID_YES.fullmatch(words):
            self.bar.tell_how("Please say yes or no, or use the buttons.")
            return True
        if yes and not self.bar.yes.isEnabled():
            self.bar.tell_how("Tick the box first: this could not be read from the screen." if question.review.check else
                              "The question had only just appeared. Please answer it again.")
            return True
        self.bar.reply_to_question("yes" if yes else "no")
        return yes or no  # anything else is a no that says what to do instead

    def send(self, words: str, take: Take | None = None) -> None:
        if self.bar.question and self.answered(self.bar.question, words, take):
            return
        self.engine.resume()
        self.mouth.say("")
        steering, self.busy = self.busy and self.for_model, True
        self.for_model = steering
        # A new task is a new wish. A correction of one that the person paused themselves waits with it for Resume.
        if not steering or not self.engine.handoff.view.asked:
            self.engine.give_back()
        self.bar.said(words)
        quick = None if steering else self.plan(words)
        self.work("At it" if quick else "Thinking" if self.freehand.session else "Starting")
        if not steering:
            self.forget_steps()
            self.troubled = self.offline = False
            self.answer_so_far = ""
            self.overlay.clear()
        if self.bar.isActiveWindow() and self.engine.last_front:
            win32.activate(self.engine.last_front)
        if quick:
            self.nth += 1
            self.post.submit(self._do_at_once, self.freehand, words, quick, self.engine.stops, self.nth)
        else:
            self.again, self.for_model = None, True
            self.post.submit(self._send, self.freehand, self.begin(), words, steering, self.engine.stops)

    # ---- without a model ------------------------------------------------------------------------------------------------
    def plan(self, words: str) -> Instant | None:
        """What *words* ask for when no model is needed to tell. Only when it may act and see, and nothing else runs."""
        policy = Policy.of(self.settings)
        if not self.settings["at_once"] or policy.against_acting() or not policy.sees or not self.freehand.idle.is_set():
            return None
        last = self.again[0] if self.again and self.again[1] == self.engine.last_front else None
        program = self.engine.program()
        return instant.plan(words, program in BROWSERS, last, program in instant.TERMINALS)

    def _do_at_once(self, freehand: Freehand, words: str, quick: Instant, stops: int, nth: int) -> None:
        if stops != self.engine.stops:
            return
        if self.handed == stops and not freehand.idle.is_set():  # what came before this is with the model
            self._send(freehand, self.begin(), words, True, stops)
            return
        who, untold = freehand.session or BAR, self.untold
        try:
            reply = self.engine.run(list(quick.argv), who, at_once=True)
        except Exception as exc:
            log.exception("Something was not done at once")
            reply = Reply(f"Something went wrong in Wingsuit: {type(exc).__name__}: {exc}", ok=False)
        self.engine.leases.release(who, "That is done.")
        if freehand is not self.freehand:
            return
        unclear = not reply.ok and reply.reason == "unclear"  # nothing was tried, so the model gets it as it was written
        if not unclear:
            untold.append(Untold(words, reply.ok, reply.text))
        self.done_at_once.emit(stops, nth, quick, reply)
        if unclear and stops == self.engine.stops:  # here, so that it goes before what the person has written since
            self.handed = stops
            self._send(freehand, self.begin(), words, False, stops)

    def on_done_at_once(self, stops: int, nth: int, quick: Instant, reply: Reply) -> None:
        if stops != self.engine.stops:
            return
        self.again = None
        if not reply.ok and reply.reason == "unclear":
            self.for_model = True
            self.work("Thinking" if self.freehand.session else "Starting")
            return
        self.engine.note_front()
        came = NOT_DONE.get(reply.reason, reply.text)
        if self.for_model or nth != self.nth:  # the person has written more since, and that is about to begin
            if not (reply.ok or self.for_model):  # what goes to the model tells it, and that may answer or go on
                self.missed.append(came)
            return
        if reply.ok:
            self.again = (quick, self.engine.last_front)
        self.troubled = bool(self.missed) or not reply.ok
        self.answer_so_far = "\n\n".join([*self.missed, came])
        self.bar.reply(self.answer_so_far)
        self.finished("Not all of that worked" if self.missed else "That did not work")

    def _send(self, freehand: Freehand, starting: Future[str], words: str, steering: bool, stops: int) -> None:
        posting = False  # from here a failure does not mean that nothing arrived
        if self.handed == stops and not freehand.idle.is_set():
            steering = True  # what was to be done at once is with the model, and this follows it
        try:
            self._wait(lambda s: wait_for([starting], s).done, 200, stops)
            if stops != self.engine.stops:
                return
            session = starting.result(0)
            text, pictures, untold = words, [], [] if steering else self.untold
            if not steering:
                if ending := self.interrupting:  # arriving late, it would stop this message instead
                    self._wait(lambda s: ending.join(s) or not ending.is_alive(), 20, stops)
                self._wait(freehand.idle.wait, 20, stops)  # a turn that was just stopped takes a moment to end
                if stops != self.engine.stops:
                    return
                told = len(untold)
                text += earlier(untold, Policy.of(self.settings))
                if Policy.of(self.settings).sees:
                    seen = Reply("", ok=False)
                    if Policy.of(self.settings).pictures():
                        seen = self.engine.run(["look", "--picture"], session)
                    if not seen.ok:  # no picture, for whatever reason: the list says less, and never more
                        seen = self.engine.run(["look"], session)
                    text += f"\n\n<screen>\n{seen.text}\n</screen>"
                    pictures = [seen.picture.data] if seen.picture else []
            if stops != self.engine.stops:
                return
            self.turn = stops
            if steering or not freehand.idle.is_set():  # then what was stopped still runs, and must read this first
                self.unread.append(words)
            posting = True
            if freehand.send(text, pictures) == "started":  # the turn it was meant for had just ended
                self.was_read(words)
            posting = False
            if not steering:
                del untold[:told]
        except Exception as exc:
            self.was_read(words)
            if not isinstance(exc, FreehandError):
                log.exception("A message was not sent")
            if stops == self.engine.stops:
                uncertain = posting and getattr(exc, "uncertain", True)
                self.failed.emit(stops, words, str(exc) if isinstance(exc, FreehandError) else
                                 f"Something went wrong in Wingsuit: {type(exc).__name__}: {exc}", uncertain)
            return
        try:  # the message has arrived: what fails now must not say that it was not sent
            if stops != self.engine.stops:
                self.was_read(words)
                freehand.interrupt()
            elif not self.named:
                self.named = True
                freehand.name(f"Wingsuit: {words[:80]}")
        except FreehandError:
            log.warning("A message was sent, and what should follow it failed", exc_info=True)

    def _wait(self, done: Callable[[float], Any], seconds: float, stops: int) -> None:
        """Until *done*, but no longer than the message is still wanted."""
        end = time.monotonic() + seconds
        while not done(0.1) and stops == self.engine.stops and time.monotonic() < end:
            pass

    def was_read(self, words: str) -> None:
        with contextlib.suppress(ValueError):
            self.unread.remove(words)

    def on_failed(self, stops: int, words: str, why: str, uncertain: bool = False) -> None:
        if stops != self.engine.stops:
            return
        self.turn, self.missed = stops, []
        # A turn may run all the same, the one a follow-up was for or this message's: it must stay one that Stop ends.
        running = not self.freehand.idle.is_set()
        self.busy = self.live = self.for_model = running
        if not self.show_held():
            self.bar.trouble("Your message may not have arrived" if uncertain else "Your message was not sent",
                             active=running)
        if uncertain:
            why = f"{why}\n\nIt is not sent again by itself. Look in Freehand before you send it once more."
        self.bar.reply(why)
        self.bar.give_back(words)
        self.bar.open(focus=False)

    def on_event(self, freehand: Freehand, event: dict[str, Any], turn: int) -> None:
        over = event["type"] == "idle" or (event["type"] == "hello" and not (event.get("state") or {}).get("busy", True))
        if freehand is not self.freehand:
            if over:
                self.let_go(freehand)
            return
        if turn != self.engine.stops:
            if over and not self.busy and not self.engine.halt.is_set():
                self.turn = self.engine.stops  # allowed again meanwhile, and only now has the stopped turn ended
            return
        if event["type"] == "user" and not self.engine.halt.is_set():
            if not self.busy:  # it was written in Freehand's own window
                self.bar.open(focus=False)
            self.busy = self.live = self.for_model = True
            if "queue_id" in event and self.unread:  # one that waited, and they arrive in order
                self.unread.pop(0)
        if not (self.busy and self.live):
            return
        self.engine.leases.renew(freehand.session)  # it may think or run other things for long
        match event["type"]:
            case "hello" if over:
                self.finished()  # it ended while the connection was down
            case "hello" if self.offline:
                self.offline = False
                self.work("Going on")
            case "offline":
                self.offline = True
                if not self.show_held():
                    self.bar.trouble("Freehand cannot be reached", "Trying again. Its task may still go on", active=True)
            case "model_call":
                self.new_text = True
                self.work("Thinking")
            case "text":
                self.answer_so_far = ("" if self.new_text else self.answer_so_far) + event.get("delta", "")
                self.new_text = False
                self.bar.reply(self.answer_so_far)
            case "tool_start":
                self.work(str((event.get("args") or {}).get("description") or "Working"))
            case "retry":
                self.work("The model service is busy. Trying again")
            case "turn_end" if event.get("status") not in ("replied", "done", "interrupted"):
                self.troubled = True
                self.answer_so_far = f"Freehand could not finish: {event.get('summary') or event.get('status')}"
                self.bar.reply(self.answer_so_far)
            case "idle":
                if note := freehand.unlike(event.get("state") or {}):
                    log.warning(note)
                    self.answer_so_far = f"{self.answer_so_far}\n\n{note}".strip()
                    self.bar.reply(self.answer_so_far)
                self.finished()

    def finished(self, trouble: str = "Freehand could not finish") -> None:
        self.busy = self.live = False
        self.unread.clear()
        self.engine.leases.release(self.freehand.session, "Your last task has ended.")
        self.missed = []
        if self.show_held():
            pass
        elif self.troubled:
            self.bar.trouble(trouble)
        else:
            self.bar.done()
        self.troubled = self.offline = False
        self.bar.open(focus=False)
        if self.settings["speak"]:
            self.mouth.say(re.sub(r"[*_`#]|\(https?://\S+\)", "", self.answer_so_far))

    # ---- pausing ------------------------------------------------------------------------------------------------------
    def pause(self) -> None:
        self.engine.pause()
        self._hands_changed()

    def take_over(self) -> None:
        self.engine.take_over()
        self.overlay.clear()
        self._hands_changed()

    def edit(self) -> None:
        """Instead of an answer: the person has control, and what was asked about is asked again if it is still wanted."""
        self.bar.reply_to_question("edit")  # first, or the question would end without an answer
        self.engine.take_over()
        self.overlay.clear()
        self._hands_changed()
        if self.bar.isActiveWindow() and self.engine.last_front:
            win32.activate(self.engine.last_front)

    def _hands_changed(self) -> None:
        self.mouth.say("")
        if self.bar.question:
            self.bar.reply_to_question("late")  # it would be about a screen that may change now
        self.show_held()

    def resume(self) -> None:
        if not self.engine.handoff.held:
            return
        self.engine.give_back()
        self.overlay.clear()  # they may have changed what it pointed at
        if self.busy or self.engine.running():
            self.bar.working("Going on")
        else:  # its task ended meanwhile, and nothing goes on by itself
            self.bar.rest()
            self.bar.reply("Nothing is waiting to go on. Write what to do next.")

    # ---- stopping -----------------------------------------------------------------------------------------------------
    def on_esc_twice(self) -> None:
        """Esc twice means many things in other apps, so it counts only while there is something to stop. Runs in the
        watcher's thread, and stops the hands and the microphone there: the windows may be busy drawing."""
        if (self.busy or self.stage.talking or self.overlay.drawn or self.engine.running()
                or time.monotonic() - self.last_visit < 60):
            self.engine.stop()
            self.ear.drop()
            self.esc_twice.emit()

    def stop(self) -> None:
        self.engine.stop()
        self.mouth.say("")
        self.overlay.clear()
        if self.bar.question:
            self.bar.reply_to_question("no")
        self.end_turn()
        self.bar.halted("Stopped", "Write what to do instead, or allow it again")
        self.bar.open(focus=False)

    def end_turn(self) -> None:
        """Stop Freehand's work here, and drop what has not been sent to it yet."""
        self.engine.stop()
        self.hush()
        if self.busy:  # in a thread of its own, as those of the pool may all wait for something
            self.interrupting = threading.Thread(target=self._interrupt, args=(self.freehand, self.interrupting),
                                                 name="wingsuit-interrupt", daemon=True)
            self.interrupting.start()
        self.busy = self.live = False
        self.unread.clear()
        self.missed = []

    def _interrupt(self, freehand: Freehand, before: threading.Thread | None) -> None:
        if before:
            before.join()
        try:
            freehand.interrupt()
        except FreehandError:
            log.exception("Freehand was not stopped")
        if freehand.idle.is_set():
            self.let_go(freehand)

    def let_go(self, freehand: Freehand) -> None:
        with contextlib.suppress(ValueError):
            self.ending.remove(freehand)
            freehand.close()

    def allow(self) -> None:
        if self.freehand.idle.is_set():  # else what was stopped would go on
            self.turn = self.engine.stops
        self.engine.resume(everyone=True)
        self.bar.rest()

    # ---- voice ----------------------------------------------------------------------------------------------------------
    def on_hotkey(self, down: bool) -> None:
        if down:
            self.engine.note_front()
            self.hold.start()
        elif self.hold.isActive():
            self.hold.stop()
            self.toggle()
        elif self.listening and self.held is self.take:
            self.write_down()

    def on_held(self) -> None:
        self.listen()
        self.held = self.take

    def talk(self) -> None:
        self.write_down() if self.listening else self.listen()

    def hush(self) -> None:
        """Stop listening, and forget what was said and is not written down yet."""
        self.hold.stop()
        self.ear.drop()
        if self.take:  # its thread may be downloading or writing down for minutes: the next take gets another
            self.voice.shutdown(wait=False, cancel_futures=True)
            self.voice = ThreadPoolExecutor(1, "wingsuit-ear")
            self.bar.listen("")
        self.take = self.held = None
        self.listening = self.stage.talking = False

    def fresh(self, take: Take) -> bool:
        return take.stops == self.engine.stops

    def listen(self) -> None:
        if self.listening:
            return
        self.take = Take(self.engine.stops, self.bar.question)
        self.listening = self.stage.talking = True
        self.mouth.say("")
        self.bar.open(focus=False)
        self.bar.listen("listening")
        self.warm()
        self.voice.submit(self._listen, self.take)

    def _listen(self, take: Take) -> None:
        try:
            if self.fresh(take):
                self.ear.start(self.settings["microphone"], lambda: self.fresh(take))
        except VoiceError as exc:
            self.heard.emit(take, "", str(exc))
        else:
            if self.fresh(take):
                self.pool.submit(self._get_ready_to_write)

    def _get_ready_to_write(self) -> None:
        """While the person still talks, so that the first words after a start do not wait for the speech model."""
        with contextlib.suppress(VoiceError):  # it is tried again, and told, when there is something to write down
            self.ear.load(self.settings["voice_model"])

    def write_down(self) -> None:
        self.listening = False
        self.bar.listen("Writing down what you said…")
        self.voice.submit(self._write_down, self.take)

    def _write_down(self, take: Take) -> None:
        try:
            sound = self.ear.stop(lambda: self.fresh(take))
            if self.fresh(take):
                self.ear.load(self.settings["voice_model"], lambda state: self.note.emit(take, state))
            if self.fresh(take):
                words = self.ear.write(sound)
                self.heard.emit(take, words, "" if words else "I heard nothing. Hold the shortcut while you talk.")
        except VoiceError as exc:
            self.heard.emit(take, "", str(exc))
        except Exception as exc:
            log.exception("Speech was not turned into text")
            self.heard.emit(take, "", f"That could not be turned into text: {exc}")

    def on_heard(self, take: Take, words: str, problem: str) -> None:
        if not self.fresh(take):
            return
        latest = take is self.take  # else the person is already saying the next thing
        if latest:
            self.take, self.listening = None, False
            self.bar.listen("")
        if words:
            self.send(words, take)
        elif problem and latest:
            self.bar.reply(problem)
        if latest:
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
        if any(self.settings[k] != old[k] for k in ("scope", "private")):
            self.engine.settings_changed()
            self.overlay.clear()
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
