"""The app: messages, steering, stopping, questions and voice, without a screen and without Freehand."""

from __future__ import annotations

import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import threading
import time
from typing import ClassVar

import pytest
from conftest import FakeWatcher
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication

from wingsuit import app as module
from wingsuit import win32
from wingsuit.capture import Picture
from wingsuit.engine import Mark, Reply
from wingsuit.freehand import FreehandError
from wingsuit.win32 import Rect


class FakeFreehand:
    made: ClassVar[list[FakeFreehand]] = []

    def __init__(self, workspace, on_event):
        self.on_event, self.session = on_event, ""
        self.sent, self.interrupted, self.started, self.closed = [], 0, [], False
        self.may_start, self.idle = threading.Event(), threading.Event()
        self.may_start.set()
        self.idle.set()
        self.error = ""
        FakeFreehand.made.append(self)

    def start(self, first, model="", effort=""):
        self.started.append((first, model, effort))
        self.may_start.wait(5)
        if self.error:
            raise FreehandError(self.error)
        self.session = f"s{len(FakeFreehand.made)}"
        return self.session

    def send(self, text, jpegs=None):
        started = self.idle.is_set()
        self.idle.clear()
        self.sent.append((text, jpegs))
        return "started" if started else "queued"

    def interrupt(self):
        self.interrupted += 1
        self.idle.set()

    def name(self, title):
        self.title = title

    def models(self):
        return []

    def close(self):
        self.closed = True

    def says(self, *events):
        for event in events:
            self.on_event(self, event)


class FakeEngine:
    def __init__(self, stage, watcher, settings):
        self.stage, self.settings, self.halt, self.last_front = stage, settings, threading.Event(), 0
        self.hands = type("Hands", (), {})()
        self.commands = []

    def run(self, argv, session="", gone=None):
        self.commands.append((argv, session))
        return Reply("the list", Picture(b"jpeg", (10, 10), Rect(0, 0, 10, 10)) if "--picture" in argv else None)

    def stop(self):
        self.halt.set()

    def resume(self):
        self.halt.clear()

    def where(self, mark):
        return mark.rect

    def note_front(self): ...

    def running(self):
        return False


class FakeEar:
    def __init__(self, on_level):
        self.words = "open paint"

    def start(self, microphone=""): ...

    def stop(self):
        return b"sound"

    def load(self, size, tell=None):
        self.loads = [*getattr(self, "loads", []), (size, tell is not None)]

    def write(self, sound):
        return self.words


class FakeMouth:
    def __init__(self):
        self.lines = []

    def say(self, text):
        self.lines.append(text)


class Watch(FakeWatcher):
    def __init__(self, on_stop, on_hotkey, hotkeys):
        super().__init__()
        self.hotkey, self.ready = hotkeys[0], threading.Event()
        self.ready.set()

    def start(self): ...


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def app(qt, monkeypatch, tmp_path):
    monkeypatch.setenv("WINGSUIT_HOME", str(tmp_path))
    FakeFreehand.made = []
    for name, fake in (("Freehand", FakeFreehand), ("Engine", FakeEngine), ("Ear", FakeEar), ("Mouth", FakeMouth),
                       ("Watcher", Watch)):
        monkeypatch.setattr(module, name, fake)
    monkeypatch.setattr(win32, "activate", lambda hwnd, timeout=0: True)
    a = module.App()
    yield a
    a.tray.hide()
    a.bar.hide()
    a.overlay.clear()
    for pool in (a.pool, a.post, a.voice):
        pool.shutdown(wait=False, cancel_futures=True)
    qt.processEvents()


def until(condition, seconds=4):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "it did not happen in time"
        QApplication.processEvents()
        time.sleep(0.005)


def rest(seconds=0.1):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def test_a_message_goes_out_with_what_is_on_the_screen(app):
    app.send("Save this")
    until(lambda: app.freehand.sent)
    assert app.freehand.sent == [("Save this\n\n<screen>\nthe list\n</screen>", [b"jpeg"])]
    assert app.engine.commands == [(["look", "--picture"], "s1")]
    assert "# Wingsuit" in app.freehand.started[0][0]
    until(lambda: getattr(app.freehand, "title", "") == "Wingsuit: Save this")


def test_the_answer_appears_and_the_bar_comes_to_rest(app):
    app.open()
    app.send("Save this")
    until(lambda: app.freehand.sent)
    app.freehand.says({"type": "user"}, {"type": "model_call"}, {"type": "text", "delta": "Sav"},
                      {"type": "text", "delta": "ed."})
    until(lambda: app.bar.reply_box.toPlainText() == "Saved.")
    assert app.bar.status.isVisible()
    app.freehand.says({"type": "idle"})
    until(lambda: not app.busy)
    assert not app.bar.status.isVisible()


def test_a_message_while_it_works_steers_it(app):
    app.send("Fill in the form")
    until(lambda: app.freehand.sent)
    app.freehand.says({"type": "user"})
    app.send("Use the short name")
    until(lambda: len(app.freehand.sent) == 2)
    assert app.freehand.sent[1] == ("Use the short name", [])


def test_its_commands_wait_until_the_model_has_the_new_message(app):
    app.send("Fill in the form")
    until(lambda: app.freehand.sent)
    app.freehand.says({"type": "user", "text": "Fill in the form"})
    until(lambda: app.live)
    assert not app.engine.unread("s1")
    app.send("Use the short name")
    app.send("And save it")
    until(lambda: len(app.freehand.sent) == 3)
    assert app.engine.unread("s1")
    assert not app.engine.unread("other")
    app.freehand.says({"type": "user", "text": "Use the short name", "queue_id": "q1"})
    rest()
    assert app.engine.unread("s1")
    app.freehand.says({"type": "user", "text": "And save it", "queue_id": "q2"})
    until(lambda: not app.engine.unread("s1"))


def test_a_message_that_just_missed_the_turn_starts_another(app):
    app.send("One")
    until(lambda: app.freehand.sent)
    app.freehand.says({"type": "user"}, {"type": "text", "delta": "First answer"})
    until(lambda: app.bar.reply_box.toPlainText() == "First answer")
    app.freehand.idle.set()  # it has ended, but the app has not heard of it yet
    app.send("Two")
    until(lambda: len(app.freehand.sent) == 2)
    rest()
    assert not app.engine.unread("s1")
    app.freehand.says({"type": "idle"}, {"type": "user"}, {"type": "model_call"}, {"type": "text", "delta": "Second"})
    until(lambda: app.bar.reply_box.toPlainText() == "Second")
    assert app.busy
    app.freehand.says({"type": "idle"})
    until(lambda: not app.busy)


def test_stop_forgets_messages_that_waited(app):
    app.send("One")
    until(lambda: app.freehand.sent)
    app.freehand.says({"type": "user"})
    app.send("Two")
    until(lambda: app.engine.unread("s1"))
    app.stop()
    assert not app.engine.unread("s1")


def test_messages_arrive_in_the_order_they_were_written(app):
    app.freehand.may_start.clear()
    for words in ("one", "two", "three"):
        app.send(words)
    app.freehand.may_start.set()
    until(lambda: len(app.freehand.sent) == 3)
    assert [text.split("\n")[0] for text, _ in app.freehand.sent] == ["one", "two", "three"]


def test_stop_before_a_message_has_left_keeps_it_from_leaving(app):
    app.freehand.may_start.clear()
    app.send("Delete everything")
    app.stop()
    app.freehand.may_start.set()
    rest(0.3)
    assert not app.freehand.sent
    assert app.engine.halt.is_set()
    assert app.bar.stop_button.text() == "Allow again"


def test_stop_ends_the_turn_and_what_it_still_says_is_not_shown(app):
    app.send("Fill in the form")
    until(lambda: app.freehand.sent)
    app.freehand.says({"type": "user"}, {"type": "text", "delta": "Working"})
    until(lambda: app.bar.reply_box.toPlainText() == "Working")
    app.stop()
    until(lambda: app.freehand.interrupted == 1)
    app.freehand.says({"type": "text", "delta": " on it"}, {"type": "idle"})
    rest()
    assert app.bar.reply_box.toPlainText() == "Working"
    assert app.bar.status.isVisible()


def test_the_bar_goes_on_saying_that_it_stopped(app):
    app.send("Fill in the form")
    until(lambda: app.freehand.sent)
    app.stop()
    app.stage.person(True)  # Esc is also the person using the keyboard, and a command was still under way
    app.stage.person(False)
    app.stage.doing("Typing")
    app.stage.doing("")
    rest()
    assert app.bar.doing.text().startswith("Stopped")
    assert app.bar.stop_button.text() == "Allow again"
    app.bar.stop_button.click()
    assert not app.engine.halt.is_set()
    app.stage.doing("Typing")
    until(lambda: app.bar.doing.text() == "Typing")


def test_a_message_after_stop_allows_it_to_go_on(app):
    app.send("One")
    until(lambda: app.freehand.sent)
    app.stop()
    app.send("Two")
    until(lambda: len(app.freehand.sent) == 2)
    assert not app.engine.halt.is_set()
    app.freehand.says({"type": "idle"})  # the end of the first turn, arriving late
    rest()
    assert app.busy


def test_a_message_that_was_not_sent_comes_back_with_the_reason(app):
    app.freehand.error = "Not signed in. Run `freehand login`."
    app.send("Save this")
    until(lambda: not app.busy)
    assert app.bar.field.toPlainText() == "Save this"
    assert "Not signed in" in app.bar.reply_box.toPlainText()
    app.freehand.error = ""
    app.bar._send()  # and can be sent again
    until(lambda: app.freehand.sent)


def test_a_new_conversation_forgets_the_old_one(app):
    app.send("One")
    until(lambda: app.freehand.sent)
    old = app.freehand
    app.new()
    until(lambda: old.interrupted == 1)
    assert old.closed
    assert app.freehand is not old
    app.send("Two")
    until(lambda: app.freehand.sent)
    old.says({"type": "user"}, {"type": "text", "delta": "old words"})
    rest()
    assert app.bar.reply_box.toPlainText() == ""


# ---- questions -------------------------------------------------------------------------------------------------------------
def asked(app):
    answers = []
    thread = threading.Thread(target=lambda: answers.append(app.stage.ask('Click "Send"?', "in Mail", lambda: False)))
    thread.start()
    until(lambda: app.bar.question)
    return thread, answers


def finish(thread):
    until(lambda: not thread.is_alive())


@pytest.mark.parametrize(("words", "answer", "sent"), [("yes", "yes", 0), ("Ya.", "yes", 0), ("no", "no", 0),
                                                       ("use the other address", "no", 1)])
def test_a_question_can_be_answered_in_words(app, words, answer, sent):
    thread, answers = asked(app)
    app.send(words)
    finish(thread)
    assert answers == [answer]
    rest()
    assert len(app.freehand.sent) == sent


def test_yes_cannot_be_clicked_the_moment_it_appears(app):
    thread, answers = asked(app)
    assert not app.bar.yes.isEnabled()
    app.bar.yes.click()
    assert not answers
    until(app.bar.yes.isEnabled)
    app.bar.yes.click()
    finish(thread)
    assert answers == ["yes"]


def test_stop_and_hide_mean_no(app):
    for act in (app.stop, app.bar.put_away):
        thread, answers = asked(app)
        act()
        finish(thread)
        assert answers == ["no"]


# ---- voice -----------------------------------------------------------------------------------------------------------------
def test_holding_the_shortcut_talks_and_letting_go_sends(app):
    app.hotkey.emit(True)
    until(lambda: app.listening)
    app.hotkey.emit(False)
    until(lambda: app.freehand.sent)
    assert app.freehand.sent[0][0].startswith("open paint")


def test_an_open_bar_shows_that_it_listens(app):
    app.open()
    rest()
    painted = []

    class Eye(QObject):
        def eventFilter(self, _, event):
            if event.type() == QEvent.Type.Paint:
                painted.append(app.bar.field.placeholderText())
            return False

    eye = Eye()
    app.bar.field.viewport().installEventFilter(eye)
    for state in ("listening", "Writing down what you said…", ""):
        painted.clear()
        app.bar.listen(state)
        rest(0.05)
        assert painted, state


def test_the_speech_model_is_loaded_while_the_person_talks(app):
    app.talk()
    until(lambda: getattr(app.ear, "loads", []))
    assert app.ear.loads == [("small", False)]  # what is not on this PC yet is only downloaded when they are told
    app.talk()
    until(lambda: app.freehand.sent)
    assert app.ear.loads[1:] == [("small", True)]


def test_nothing_is_done_while_the_person_talks(app):
    written = threading.Event()
    app.ear.write = lambda sound: written.wait(5) and "not that one"
    app.talk()
    assert app.stage.typing()
    app.talk()
    rest()
    assert app.stage.typing()  # it is still being written down
    written.set()
    until(lambda: app.freehand.sent)
    assert not app.stage.typing()


def test_a_tap_on_the_shortcut_only_opens_the_bar(app):
    app.hotkey.emit(True)
    app.hotkey.emit(False)
    rest(0.3)
    assert app.bar.isVisible()
    assert not app.listening
    assert not app.freehand.sent


def test_silence_is_not_sent(app):
    app.ear.words = ""
    app.talk()
    app.talk()
    until(lambda: "heard nothing" in app.bar.reply_box.toPlainText())
    assert not app.freehand.sent


# ---- commands from other conversations -------------------------------------------------------------------------------------
def test_another_conversation_shows_the_bar_and_can_be_stopped(app):
    reply = app.answer({"argv": ["look", "--picture"], "session": r"C:\x\sessions\other"}, lambda: False)
    assert reply["ok"]
    assert "10x10" in reply["picture"]["caption"]
    assert app.engine.commands == [(["look", "--picture"], "other")]
    until(app.bar.isVisible)
    app.esc_twice.emit()
    until(app.engine.halt.is_set)


def test_esc_twice_means_nothing_when_there_is_nothing_to_stop(app):
    app.esc_twice.emit()
    rest()
    assert not app.engine.halt.is_set()


def test_a_new_message_clears_the_drawings(app):
    app.stage.show(Mark("circle", Rect(10, 10, 50, 20)))
    until(lambda: app.overlay.drawn)
    app.send("Next")
    assert not app.overlay.drawn


# ---- settings --------------------------------------------------------------------------------------------------------------
def test_another_model_starts_another_conversation(app):
    app.open()
    first = app.freehand
    app.change({**app.settings, "mode": "show"})
    assert app.freehand is first
    app.change({**app.settings, "model": "claude-haiku-5-5"})
    assert app.freehand is not first
    until(lambda: app.freehand.started)
    assert app.freehand.started[0][1:] == ("claude-haiku-5-5", "low")
