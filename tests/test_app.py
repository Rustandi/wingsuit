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
from wingsuit import config, win32
from wingsuit.capture import Picture
from wingsuit.engine import Mark, Reply
from wingsuit.freehand import FreehandError
from wingsuit.handoff import Handoff
from wingsuit.lease import IDLE_S, Caller, Leases, Process
from wingsuit.review import Fact, Review
from wingsuit.win32 import Rect

ASKED = Review("send", 'Click "Send"', "Mail", (Fact("To", "Ana"),), editable=True)


class FakeFreehand:
    made: ClassVar[list[FakeFreehand]] = []

    def __init__(self, workspace, on_event):
        self.on_event, self.session = on_event, ""
        self.sent, self.interrupted, self.started, self.closed = [], 0, [], False
        self.may_start, self.idle = threading.Event(), threading.Event()
        self.may_start.set()
        self.idle.set()
        self.error = ""
        self.connected, self.differs, self.failure = 0, "", None
        FakeFreehand.made.append(self)

    def connect(self):
        self.connected += 1

    def begin(self, about, ready, model="", effort=""):
        self.started.append((about, model, effort))
        self.may_start.wait(5)
        if self.error:
            raise FreehandError(self.error)
        self.session = f"s{len(FakeFreehand.made)}"
        return self.session

    def send(self, text, jpegs=None):
        if self.failure:
            raise self.failure
        started = self.idle.is_set()
        self.idle.clear()
        self.sent.append((text, jpegs))
        return "started" if started else "queued"

    def interrupt(self):
        self.interrupted += 1
        self.idle.set()

    def unlike(self, state):
        return self.differs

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
        self.stage, self.settings, self.handoff, self.last_front = stage, settings, Handoff(), 0
        self.halt = self.handoff.halt
        self.pause, self.take_over, self.give_back = self.handoff.pause, self.handoff.take, self.handoff.give_back
        self.hands = type("Hands", (), {})()
        self.commands, self.at_once, self.answers, self.exe, self.slow = [], [], [], "", 0.0
        self.stops, self.resumed, self.told, self.pardoned = 0, 0, 0, 0
        self.leases = Leases(lambda process: True, lambda owner, why: None)
        self.command = threading.local()

    def run(self, argv, session="", gone=None, at_once=False):
        if at_once:
            self.at_once.append((argv, session))
            time.sleep(self.slow)
            return self.answers.pop(0) if self.answers else Reply(f"Did {argv[0]}.")
        self.commands.append((argv, getattr(session, "id", session)))
        self.caller = session
        return Reply("the list", Picture(b"jpeg", (10, 10), Rect(0, 0, 10, 10)) if "--picture" in argv else None)

    def stop(self):
        self.handoff.stop()
        self.stops += 1

    def resume(self, everyone=False):
        self.handoff.allow()
        self.resumed += 1
        self.pardoned += everyone

    def settings_changed(self):
        self.told += 1

    def began(self):
        return getattr(self.command, "stops", self.stops)

    def where(self, mark):
        return mark.rect

    def note_front(self): ...

    def program(self):
        return self.exe

    def target(self):
        return "New parcel"

    def running(self):
        return False


class FakeEar:
    def __init__(self, on_level):
        self.words, self.on, self.starts, self.writes = "tidy my notes up", False, 0, 0
        self.may_start, self.may_write = threading.Event(), threading.Event()
        self.may_start.set()
        self.may_write.set()

    def start(self, microphone="", wanted=lambda: True):
        self.starts += 1
        self.may_start.wait(5)
        self.on = wanted()

    def stop(self, wanted=lambda: True):
        if wanted():
            self.on = False
        return b"sound"

    def drop(self):
        self.on = False

    def load(self, size, tell=None):
        self.loads = [*getattr(self, "loads", []), (size, tell is not None)]

    def write(self, sound):
        self.writes += 1
        words = self.words
        self.may_write.wait(5)
        if isinstance(words, Exception):
            raise words
        return words


class FakeMouth:
    def __init__(self):
        self.lines = []

    def say(self, text):
        self.lines.append(text)


class Watch(FakeWatcher):
    def __init__(self, on_stop, on_hotkey, hotkeys):
        super().__init__()
        self.on_stop = on_stop
        self.hotkey, self.ready = hotkeys[0], threading.Event()
        self.ready.set()

    def start(self): ...


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def app(qt, monkeypatch, tmp_path):
    monkeypatch.setenv("WINGSUIT_HOME", str(tmp_path))
    config.save({**config.DEFAULTS, "scope": "window"})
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


# ---- without a model ---------------------------------------------------------------------------------------------------------
def test_what_is_said_is_done_at_once_too(app):
    app.ear.words = "Scroll down."
    app.listen()
    until(lambda: app.ear.on)
    app.write_down()
    until(lambda: app.engine.at_once)
    assert not app.freehand.started


def test_a_plain_request_is_done_without_a_model(app):
    app.open()
    app.send("scroll down")
    until(lambda: not app.busy)
    assert [argv[0] for argv, _ in app.engine.at_once] == ["scroll"]
    assert app.bar.state == "done" and app.bar.reply_box.toPlainText() == "Did scroll."
    assert not app.freehand.started and not app.freehand.sent


def test_the_model_is_told_once_what_was_done_without_it(app):
    app.send("scroll down")
    until(lambda: not app.busy)
    app.send("what does this say?")
    until(lambda: app.freehand.sent)
    assert app.freehand.sent[0][0].startswith('what does this say?\n\n<done_before>')
    assert '- "scroll down": Did scroll.' in app.freehand.sent[0][0]
    app.freehand.idle.set()
    app.freehand.says({"type": "user"}, {"type": "idle"})
    until(lambda: not app.busy)
    app.send("and what else?")
    until(lambda: len(app.freehand.sent) == 2)
    assert "done_before" not in app.freehand.sent[1][0]


def test_what_is_not_clear_goes_to_the_model_as_it_was_written(app):
    app.engine.answers = [Reply("Nothing called so.", ok=False, reason="unclear")]
    app.send("Click Save")
    until(lambda: app.freehand.sent)
    assert app.freehand.sent[0][0].startswith("Click Save\n\n<screen>")
    assert app.busy


def test_a_no_is_not_taken_to_the_model(app):
    app.open()
    app.engine.answers = [Reply("The person said no. Stop and ask.", ok=False, reason="declined")]
    app.send("press enter")
    until(lambda: not app.busy)
    assert app.bar.reply_box.toPlainText() == "It was not done." and not app.freehand.started


def test_again_repeats_only_what_was_just_done_there(app):
    for words in ("scroll down", "again"):
        app.send(words)
        until(lambda: not app.busy)
    assert len(app.engine.at_once) == 2 and app.engine.at_once[0] == app.engine.at_once[1]
    app.engine.last_front = 77  # the person went elsewhere
    app.send("again")
    until(lambda: app.freehand.sent)
    assert len(app.engine.at_once) == 2


@pytest.mark.parametrize("change", [{"at_once": False}, {"mode": "show"}, {"scope": "none"}])
def test_the_model_gets_everything_when_the_person_wants_that(app, change):
    app.settings.update(change)
    app.send("scroll down")
    until(lambda: app.freehand.sent)
    assert not app.engine.at_once


def test_while_the_model_works_everything_goes_to_it(app):
    app.send("Write a letter")
    until(lambda: app.freehand.sent)
    app.send("scroll down")
    until(lambda: len(app.freehand.sent) == 2)
    assert not app.engine.at_once


def test_what_follows_something_at_once_is_a_task_of_its_own(app):
    app.open()
    app.engine.slow = 0.3
    app.freehand.may_start.clear()
    app.send("open Paint")
    app.send("then draw a house in it")
    until(lambda: app.freehand.started)
    rest(0.3)
    assert app.busy and app.bar.state != "done"  # the house is still to be drawn, and Stop must work until then
    app.freehand.may_start.set()
    until(lambda: app.freehand.sent)
    text = app.freehand.sent[0][0]
    assert "<screen>" in text and '- "open Paint": Did open.' in text


def test_what_did_not_work_is_said_although_the_next_one_did(app):
    app.open()
    app.engine.slow, app.engine.answers = 0.2, [Reply('"Save" is disabled.', ok=False), Reply("Scrolled down.")]
    app.send("click Save")
    app.send("scroll down")
    until(lambda: not app.busy)
    assert app.bar.reply_box.toPlainText().split("\n") == ['"Save" is disabled.', "Scrolled down."] and app.bar.state != "done"
    app.engine.slow = 0
    app.send("scroll up")
    until(lambda: not app.busy)
    assert app.bar.reply_box.toPlainText() == "Did scroll." and app.bar.state == "done"


def test_what_did_not_work_is_not_said_again_later(app):
    app.open()
    app.engine.slow, app.engine.answers = 0.2, [Reply('"Save" is disabled.', ok=False)]
    app.send("click Save")
    app.send("then draw a house")
    until(lambda: app.freehand.sent)
    assert not app.missed and '- "click Save": failed.' in app.freehand.sent[0][0]


def test_what_is_unclear_does_not_overtake_what_was_written_after_it(app):
    app.engine.slow, app.engine.answers = 0.2, [Reply("Nothing called so.", ok=False, reason="unclear")]
    app.send("click Publsh")
    app.send("no wait, leave it")
    until(lambda: len(app.freehand.sent) == 2)
    assert [text.split("\n")[0] for text, _ in app.freehand.sent] == ["click Publsh", "no wait, leave it"]
    assert "<screen>" not in app.freehand.sent[1][0]  # it reaches the turn that the first one began


def test_something_at_once_after_something_unclear_goes_to_the_model_too(app):
    app.engine.slow, app.engine.answers = 0.2, [Reply("Nothing called so.", ok=False, reason="unclear")]
    app.send("click Publsh")
    app.send("scroll down")
    until(lambda: len(app.freehand.sent) == 2)
    assert len(app.engine.at_once) == 1 and app.freehand.sent[1][0] == "scroll down"


def test_two_at_once_end_together(app):
    app.open()
    app.engine.slow = 0.25
    app.send("scroll down")
    app.send("scroll up")
    until(lambda: len(app.engine.at_once) == 2)
    rest(0.05)
    assert app.busy
    until(lambda: not app.busy)
    assert app.bar.state == "done"


@pytest.mark.parametrize("change", [{"scope": "none"}, {"private": ["vault"]}])
def test_what_came_of_it_is_not_told_when_that_may_not_be_seen_any_more(app, change):
    app.engine.answers = [Reply('"Payslip - Vault" is in front now.')]
    app.send("switch to Spotify")
    until(lambda: not app.busy)
    app.settings.update(change)
    app.send("what is the capital of France?")
    until(lambda: app.freehand.sent)
    assert "Payslip" not in app.freehand.sent[0][0] and "switch to Spotify" in app.freehand.sent[0][0]


def test_a_failure_is_not_told_as_done(app):
    app.engine.answers = [Reply("The person said no.", ok=False, reason="declined")]
    app.send("press enter")
    until(lambda: not app.busy)
    app.send("what now?")
    until(lambda: app.freehand.sent)
    assert '- "press enter": failed. The person said no.' in app.freehand.sent[0][0]


def test_copy_in_a_terminal_goes_to_the_model(app):
    app.engine.exe = "windowsterminal.exe"
    app.send("copy")
    until(lambda: app.freehand.sent)
    assert not app.engine.at_once


def test_a_stop_before_it_begins_is_respected(app):
    app.post.submit(time.sleep, 0.2)
    app.send("scroll down")
    app.stop()
    rest(0.4)
    assert not app.engine.at_once


def test_the_answer_appears_and_the_bar_comes_to_rest(app):
    app.open()
    app.send("Save this")
    until(lambda: app.freehand.sent)
    app.freehand.says({"type": "user"}, {"type": "model_call"}, {"type": "text", "delta": "Sav"},
                      {"type": "text", "delta": "ed."})
    until(lambda: app.bar.reply_box.toPlainText() == "Saved.")
    assert app.bar.state == "running"
    app.freehand.says({"type": "idle"})
    until(lambda: not app.busy)
    assert app.bar.state == "done"
    assert not app.bar.stop_button.isVisible()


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
    assert app.bar.state == "stopped"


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
    app.bar.open(focus=False)
    until(app.bar.stop_button.isEnabled)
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
    until(lambda: old.closed)
    assert app.freehand is not old
    app.send("Two")
    until(lambda: app.freehand.sent)
    old.says({"type": "user"}, {"type": "text", "delta": "old words"})
    rest()
    assert app.bar.reply_box.toPlainText() == ""


# ---- questions -------------------------------------------------------------------------------------------------------------
def asked(app):
    answers = []
    thread = threading.Thread(target=lambda: answers.append(app.stage.ask(ASKED, lambda: False)))
    thread.start()
    until(lambda: app.bar.question)
    return thread, answers


def finish(thread):
    until(lambda: not thread.is_alive())


@pytest.mark.parametrize(("words", "answer", "sent"), [("yes", "yes", 0), ("Ya.", "yes", 0), ("no", "no", 0),
                                                       ("use the other address", "no", 1)])
def test_a_question_can_be_answered_in_words(app, words, answer, sent):
    thread, answers = asked(app)
    until(app.bar.yes.isEnabled)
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
    assert app.freehand.sent[0][0].startswith("tidy my notes up")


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


# ---- a stop is final -------------------------------------------------------------------------------------------------------
def quiet_after_stop(app):
    """Nothing of what was stopped came back."""
    rest(0.2)
    assert not app.freehand.sent
    assert not app.busy
    assert app.engine.halt.is_set()
    assert not app.engine.resumed
    assert not app.stage.talking
    assert app.bar.doing.text().startswith("Stopped")
    assert not app.bar.reply_box.toPlainText()


def test_stop_while_listening_lets_go_of_the_microphone(app):
    app.talk()
    until(lambda: app.ear.on)
    app.stop()
    assert not app.ear.on
    assert not app.listening
    quiet_after_stop(app)


def test_stop_while_the_microphone_is_still_starting(app):
    app.ear.may_start.clear()
    app.talk()
    until(lambda: app.ear.starts)
    app.stop()
    app.ear.may_start.set()
    quiet_after_stop(app)
    assert not app.ear.on


@pytest.mark.parametrize("words", ["delete it", "", RuntimeError("no memory")])
def test_words_written_down_after_a_stop_are_forgotten(app, words):
    app.ear.words = words
    app.ear.may_write.clear()
    app.talk()
    app.talk()
    until(lambda: app.ear.writes)
    app.stop()
    app.ear.may_write.set()
    quiet_after_stop(app)
    assert not any(app.mouth.lines)


def test_words_that_are_on_their_way_to_the_window_are_stopped_too(app):
    app.talk()
    app.talk()
    end = time.monotonic() + 0.3
    while time.monotonic() < end:  # the signal is sent, while the windows do nothing
        time.sleep(0.01)
    assert app.ear.writes
    app.stop()
    quiet_after_stop(app)


def test_esc_twice_stops_listening_and_writing_down(app):
    app.talk()
    until(lambda: app.ear.on)
    app.watcher.on_stop()
    assert not app.ear.on
    assert app.engine.halt.is_set()
    until(lambda: not app.listening)
    quiet_after_stop(app)
    app.ear.may_write.clear()
    app.talk()
    app.talk()
    until(lambda: app.ear.writes)
    app.watcher.on_stop()
    until(lambda: not app.stage.talking)
    app.ear.may_write.set()
    quiet_after_stop(app)


def test_talking_after_a_stop_does_not_wait_for_what_was_stopped(app):
    app.ear.words = "delete it"
    app.ear.may_write.clear()
    app.talk()
    app.talk()
    until(lambda: app.ear.writes)
    app.stop()
    app.ear.words = "save it"
    app.talk()
    until(lambda: app.ear.on)
    app.talk()
    until(lambda: app.ear.writes == 2)
    app.ear.may_write.set()
    until(lambda: app.freehand.sent)
    rest()
    assert [text.split("\n")[0] for text, _ in app.freehand.sent] == ["save it"]


def test_a_shortcut_held_during_a_stop_does_not_start_or_end_anything(app):
    app.hotkey.emit(True)
    app.stop()
    rest(0.3)
    assert not app.ear.starts
    app.talk()  # with the button, while the shortcut is still down
    app.hotkey.emit(False)
    rest()
    assert app.listening


def test_a_new_conversation_forgets_what_was_being_said(app):
    app.ear.may_write.clear()
    app.talk()
    app.talk()
    until(lambda: app.ear.writes)
    app.new()
    app.ear.may_write.set()
    rest(0.2)
    assert not app.stage.talking
    assert not app.freehand.sent


def test_quitting_lets_go_of_the_microphone(app, monkeypatch):
    monkeypatch.setattr(module.QApplication, "quit", lambda: None)
    app.talk()
    until(lambda: app.ear.on)
    app.on_wanted("quit")
    assert not app.ear.on
    rest()
    assert not app.freehand.sent


def test_a_second_recording_goes_on_while_the_first_is_written_down(app):
    app.ear.may_write.clear()
    app.talk()
    app.talk()
    until(lambda: app.ear.writes)
    app.talk()
    app.ear.may_write.set()
    until(lambda: app.freehand.sent)
    assert app.listening
    assert app.stage.talking


def test_a_failure_from_before_a_stop_is_not_shown(app):
    app.send("One")
    stops = app.engine.stops
    app.stop()
    app.failed.emit(stops, "One", "Freehand is gone", False)
    rest()
    assert app.bar.doing.text().startswith("Stopped")
    assert not app.bar.field.toPlainText()


def test_stopping_twice_is_like_stopping_once(app):
    app.send("One")
    until(lambda: app.freehand.sent)
    app.stop()
    app.stop()
    rest()
    assert app.freehand.interrupted == 1
    assert app.bar.doing.text().startswith("Stopped")


@pytest.mark.parametrize("ended", [False, True])
def test_stop_does_not_wait_for_freehand(app, ended):
    app.send("One")
    until(lambda: app.freehand.sent)
    answered, interrupt = threading.Event(), app.freehand.interrupt
    app.freehand.interrupt = lambda: (answered.wait(5), interrupt())
    start = time.monotonic()
    app.stop()
    assert time.monotonic() - start < 1
    if ended:  # the turn came to its own end while the interrupt was on its way
        app.freehand.idle.set()
    app.send("Two")
    rest(0.3)
    assert len(app.freehand.sent) == 1  # else the interrupt could arrive after it, and stop the wrong one
    answered.set()
    until(lambda: len(app.freehand.sent) == 2)
    assert app.freehand.interrupted == 1


def test_a_stopped_turn_cannot_use_the_screen_after_a_new_message(app):
    app.send("One")
    until(lambda: app.freehand.sent)
    answered, interrupt = threading.Event(), app.freehand.interrupt
    app.freehand.interrupt = lambda: (answered.wait(5), interrupt())
    app.stop()
    app.send("Two")
    before = len(app.engine.commands)
    reply = app.answer({"argv": ["click", "Send"], "session": "s1"}, lambda: False)
    assert not reply["ok"]
    assert "pressed stop" in reply["text"]
    assert len(app.engine.commands) == before
    app.freehand.says({"type": "user"}, {"type": "text", "delta": "old words"}, {"type": "idle"})
    answered.set()
    until(lambda: len(app.freehand.sent) == 2)
    rest()
    assert app.busy
    assert not app.bar.reply_box.toPlainText()
    assert app.answer({"argv": ["click", "Save"], "session": "s1"}, lambda: False)["ok"]


def test_allow_does_not_revive_a_turn_that_still_ends(app):
    app.send("One")
    until(lambda: app.freehand.sent)
    app.freehand.interrupt = lambda: None
    app.stop()
    app.allow()
    click = {"argv": ["click", "Send"], "session": "s1"}
    assert not app.answer(click, lambda: False)["ok"]
    app.freehand.idle.set()
    app.freehand.says({"type": "idle"})
    until(lambda: app.answer(click, lambda: False)["ok"])


def test_a_conversation_that_was_left_cannot_go_on_using_the_screen(app):
    app.send("One")
    until(lambda: app.freehand.sent)
    old = app.freehand
    old.interrupt = lambda: None
    app.new()
    click = {"argv": ["click", "Send"], "session": "s1"}
    assert not app.answer(click, lambda: False)["ok"]
    old.idle.set()
    old.says({"type": "idle"})
    until(lambda: old.closed)
    assert app.answer(click, lambda: False)["ok"]  # the person may go on with it in Freehand's own window


def test_what_a_stopped_command_still_shows_is_dropped(app):
    app.send("One")
    until(lambda: app.freehand.sent)
    answers = []

    def command():
        app.engine.command.stops = app.engine.stops - 1  # it began before the stop
        app.stage.show(Mark("circle", Rect(10, 10, 50, 20)))
        app.stage.say("old words", True)
        app.stage.doing("Clicking Send")
        answers.append(app.stage.ask(ASKED, lambda: False))

    app.stop()
    app.send("Two")
    thread = threading.Thread(target=command)
    thread.start()
    finish(thread)
    rest()
    assert answers == ["late"]
    assert not app.bar.question
    assert not app.overlay.drawn
    assert not app.bar.reply_box.toPlainText()
    assert app.bar.doing.text() != "Clicking Send"
    assert "old words" not in app.mouth.lines


def test_it_says_when_the_person_cannot_be_noticed(qt, app, monkeypatch):
    class Blind(Watch):
        def __init__(self, *args):
            super().__init__(*args)
            self.problem = "Windows refused"

    monkeypatch.setattr(module, "Watcher", Blind)
    blind = module.App()
    assert "will not use the mouse or keyboard: Windows refused" in blind.bar.reply_box.toPlainText()
    assert blind.bar.isVisible()
    blind.tray.hide()
    blind.bar.hide()


# ---- commands from other conversations -------------------------------------------------------------------------------------
def test_another_conversation_shows_the_bar_and_can_be_stopped(app):
    reply = app.answer({"argv": ["look", "--picture"], "session": r"C:\x\sessions\other"}, lambda: False)
    assert reply["ok"]
    assert "10x10" in reply["picture"]["caption"]
    assert app.engine.commands == [(["look", "--picture"], "other")]
    until(app.bar.isVisible)
    app.watcher.on_stop()
    assert app.engine.halt.is_set()  # at once, however busy the windows are
    until(lambda: app.bar.stop_button.text() == "Allow again")


def test_esc_twice_means_nothing_when_there_is_nothing_to_stop(app):
    app.watcher.on_stop()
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
    assert not app.freehand.started  # nothing is made until there is a message
    app.send("go on")
    until(lambda: app.freehand.started)
    assert app.freehand.started[0][1:] == ("claude-haiku-5-5", "low")


@pytest.mark.parametrize(("scope", "commands", "sent"), [
    ("none", [], ("Hi", [])),
    ("controls", [["look"]], ("Hi\n\n<screen>\nthe list\n</screen>", [])),
    ("display", [["look", "--picture"]], ("Hi\n\n<screen>\nthe list\n</screen>", [b"jpeg"])),
])
def test_a_message_carries_only_what_is_shared(app, scope, commands, sent):
    app.bar.scope_chosen.emit(scope)
    app.send("Hi")
    until(lambda: app.freehand.sent)
    assert [argv for argv, _ in app.engine.commands] == commands
    assert app.freehand.sent == [sent]


def test_another_scope_is_shown_kept_and_told_to_the_engine(app):
    app.stage.show(Mark("circle", Rect(10, 10, 50, 20)))
    until(lambda: app.overlay.drawn)
    app.bar.scope_chosen.emit("controls")
    assert "Controls only" in app.bar.scope_button.text()
    assert config.load()["scope"] == "controls"
    assert app.engine.told == 1
    assert not app.overlay.drawn
    app.bar.mode_chosen.emit("show")
    assert app.engine.told == 1


def test_saving_other_settings_does_not_bring_an_old_scope_back(app):
    app.open_settings()
    window = app.settings_window
    app.bar.scope_chosen.emit("none")
    window._save()
    assert app.settings["scope"] == "none"
    rest()
    app.open_settings()
    window = app.settings_window
    window.scope.setCurrentIndex(window.scope.findData("controls"))
    window._save()
    assert app.settings["scope"] == "controls"


def test_somebody_who_never_chose_is_told_once(qt, app, tmp_path):
    for saved, told, scope in (('{"picture": true}', "sends a picture", "window"), (None, "", "window"),
                               ('{"picture": false}', "takes no pictures", "controls"), (None, "", "controls")):
        if saved:
            (tmp_path / "config.json").write_text(saved, encoding="utf-8")
        again = module.App()
        assert again.settings["scope"] == scope
        said = again.bar.reply_box.toPlainText()
        assert told in said if told else not said
        again.tray.hide()
        again.bar.hide()


def test_a_long_model_name_is_told_in_full(app):
    name = "openrouter/anthropic/claude-opus-5-6"
    app.bar.describe("ask", "controls", name, "medium", "ctrl+alt+space")
    assert name in app.bar.model_action.text()
    assert app.bar.model_action.text().endswith("medium")


def test_a_command_is_told_in_one_word_why_it_was_refused(app):
    app.engine.run = lambda *a: Reply("The person said no.", ok=False, reason="declined")
    request = {"argv": ["click", "Send"], "session": "other"}
    assert app.answer(request, lambda: False) == {"ok": False, "text": "The person said no.", "reason": "declined"}
    app.engine.run = lambda *a: Reply("Clicked.")
    assert "reason" not in app.answer(request, lambda: False)


# ---- whose turn it is on the screen ----------------------------------------------------------------------------------------
def test_the_bar_keeps_the_screen_while_its_model_works_and_gives_it_back(app):
    clock, leases = [0.0], app.engine.leases
    leases.clock = lambda: clock[0]
    app.send("One")
    until(lambda: app.freehand.sent)
    leases.leave(leases.enter(Caller("s1", trusted=True)))
    app.freehand.says({"type": "user"})
    until(lambda: app.live)
    for _ in range(3):  # it thinks for long, and says so now and then
        clock[0] += IDLE_S - 1
        app.freehand.says({"type": "model_call"})
        rest(0.03)
    assert leases.current()
    app.freehand.says({"type": "idle"})
    until(lambda: not app.busy)
    assert leases.current() is None


def test_what_another_conversation_says_does_not_keep_the_screen_for_it(app):
    clock, leases = [0.0], app.engine.leases
    leases.clock = lambda: clock[0]
    app.send("One")
    until(lambda: app.freehand.sent)
    leases.leave(leases.enter(Caller("other", trusted=True)))
    app.freehand.says({"type": "user"}, {"type": "model_call"})
    until(lambda: app.live)
    clock[0] = IDLE_S - 1
    app.freehand.says({"type": "model_call"}, {"type": "idle"})
    until(lambda: not app.busy)
    assert leases.current().owner == "other"  # and it is not taken away when the bar is done
    clock[0] = IDLE_S + 1
    assert leases.current() is None


def test_the_app_tells_the_engine_who_calls(app, monkeypatch):
    monkeypatch.setattr(module.callers, "lineage", lambda pid: (pid,))
    app.answer({"argv": ["look"], "session": "other", "process": 7}, lambda: False)
    assert (app.engine.caller.kind, app.engine.caller.lineage) == ("session", (7,))
    app.send("One")
    until(lambda: app.freehand.sent)
    app.answer({"argv": ["look"], "session": r"C:\x\s1", "process": 8}, lambda: False)
    assert (app.engine.caller.id, app.engine.caller.kind, app.engine.caller.trusted) == ("s1", "bar", False)


def test_allow_again_is_for_everyone_and_a_new_message_is_not(app):
    app.stop()
    app.send("Two")
    assert not app.engine.pardoned
    app.stop()
    app.allow()
    assert app.engine.pardoned == 1


# ---- pausing and taking over -----------------------------------------------------------------------------------------------
def working(app):
    app.send("Fill in the form")
    until(lambda: app.freehand.sent)
    app.freehand.says({"type": "user"}, {"type": "model_call"})
    until(lambda: app.live)
    app.bar.open(focus=False)


@pytest.mark.parametrize(("button", "says"), [("pause_button", "Paused"), ("take_button", "You have control")])
def test_the_bar_holds_and_resumes(app, button, says):
    working(app)
    getattr(app.bar, button).click()
    assert app.engine.handoff.held
    assert not app.freehand.interrupted  # its model may go on thinking
    app.freehand.says({"type": "model_call"}, {"type": "tool_start", "args": {"description": "Click Save"}})
    app.stage.doing("Clicking Save")
    app.stage.person(False)
    rest()
    assert app.bar.doing.text().startswith(says)
    assert (app.bar.pause_button.text(), app.bar.stop_button.text()) == ("Resume", "Stop")
    assert not app.bar.take_button.isVisible()
    app.bar.pause_button.click()  # the second click of a double click
    assert app.engine.handoff.held
    until(app.bar.pause_button.isEnabled)
    app.bar.pause_button.click()
    app.resume()  # twice does no harm
    assert not app.engine.handoff.held
    assert app.bar.doing.text() == "Going on"
    assert app.bar.pause_button.text() == "Pause"


def test_a_correction_does_not_end_a_pause_and_a_new_task_does(app):
    working(app)
    app.pause()
    app.send("Use the short name")
    until(lambda: len(app.freehand.sent) == 2)
    assert app.engine.handoff.held
    assert app.bar.doing.text().startswith("Paused")
    app.freehand.says({"type": "idle"})
    until(lambda: not app.busy)
    assert app.engine.handoff.held  # the end of the task is not Resume
    assert app.bar.pause_button.text() == "Resume"
    assert app.bar.state == "paused"
    assert app.bar.doing.text().startswith("Paused")
    app.freehand.idle.set()
    app.send("Something else")
    assert not app.engine.handoff.held
    until(lambda: len(app.freehand.sent) == 3)


def test_a_message_ends_a_pause_that_only_came_from_the_mouse(app):
    working(app)
    app.engine.pause(asked=False)
    app.stage.held()
    until(lambda: "you used the mouse" in app.bar.doing.text())
    app.send("Go on, but use the short name")
    assert not app.engine.handoff.held


def test_resume_after_the_task_has_ended_starts_nothing(app):
    working(app)
    app.take_over()
    app.freehand.says({"type": "idle"})
    until(lambda: not app.busy)
    app.resume()
    rest()
    assert len(app.freehand.sent) == 1
    assert "Write what to do next" in app.bar.reply_box.toPlainText()
    assert app.bar.state == "ready"


@pytest.mark.parametrize("hold", ["pause", "take_over"])
def test_a_question_does_not_survive_a_pause(app, hold):
    thread, answers = asked(app)
    getattr(app, hold)()
    finish(thread)
    assert answers == ["late"]
    assert not app.bar.question


@pytest.mark.parametrize("hold", ["pause", "take_over"])
def test_stop_ends_a_pause_for_good(app, hold):
    working(app)
    getattr(app, hold)()
    app.stop()
    assert not app.engine.handoff.held
    assert app.bar.stop_button.text() == "Allow again"
    assert not app.bar.pause_button.isVisible()
    app.resume()
    app.pause()
    assert app.engine.halt.is_set()
    assert not app.engine.handoff.held
    assert app.bar.doing.text().startswith("Stopped")
    until(lambda: app.freehand.interrupted == 1)


def test_talking_goes_on_while_paused(app):
    working(app)
    app.talk()
    until(lambda: app.ear.on)
    app.pause()
    assert app.ear.on
    app.talk()
    until(lambda: len(app.freehand.sent) == 2)
    assert app.engine.handoff.held


def test_a_paused_bar_does_not_hide_itself(app):
    working(app)
    app.busy = False
    app.pause()
    app.leave()
    assert app.bar.state == "paused"


def test_the_choice_to_go_on_by_itself_is_kept(app):
    assert app.settings["idle_resume"] is True
    app.open_settings()
    app.settings_window.idle_resume.setChecked(False)
    app.settings_window._save()
    assert config.load()["idle_resume"] is False


def test_a_new_conversation_ends_a_pause(app):
    working(app)
    app.pause()
    app.new()
    assert not app.engine.handoff.held
    assert not app.engine.halt.is_set()


def test_taking_over_removes_the_drawings(app):
    app.stage.show(Mark("circle", Rect(10, 10, 50, 20)))
    until(lambda: app.overlay.drawn)
    app.take_over()
    assert not app.overlay.drawn


# ---- what the bar tells ----------------------------------------------------------------------------------------------------
def test_a_lost_connection_shows_and_goes(app):
    working(app)
    app.freehand.says({"type": "offline"})
    until(lambda: app.bar.state == "problem")
    assert app.bar.stop_button.isVisible()  # the task may still go on
    app.freehand.says({"type": "hello", "state": {"busy": True}})
    until(lambda: app.bar.state == "running")
    app.freehand.says({"type": "offline"}, {"type": "hello", "state": {"busy": False}})
    until(lambda: app.bar.state == "done")
    app.freehand.says({"type": "offline"})  # late, or while nothing runs
    rest()
    assert app.bar.state == "done"


@pytest.mark.parametrize("late", ["offline", "model_call", "text"])
def test_late_events_do_not_change_a_stopped_bar(app, late):
    working(app)
    app.stop()
    app.freehand.says({"type": late, "delta": "old"})
    rest()
    assert app.bar.state == "stopped"


def test_a_turn_that_failed_does_not_look_finished(app):
    working(app)
    app.freehand.says({"type": "turn_end", "status": "error", "summary": "no credit"}, {"type": "idle"})
    until(lambda: not app.busy)
    assert app.bar.state == "problem"
    assert "no credit" in app.bar.reply_box.toPlainText()
    app.freehand.says({"type": "user"}, {"type": "idle"})  # the next one is written in Freehand's own window
    until(lambda: app.bar.state == "done")
    app.freehand.idle.set()
    app.send("Again")
    until(lambda: len(app.freehand.sent) == 2)
    app.freehand.says({"type": "user"}, {"type": "idle"})
    until(lambda: not app.busy)
    assert app.bar.state == "done"


def test_a_message_that_was_not_sent_is_a_problem(app):
    app.freehand.error = "Not signed in."
    app.send("Save this")
    until(lambda: not app.busy)
    assert app.bar.state == "problem"


def test_a_pause_says_whether_the_model_still_works(app):
    working(app)
    app.pause()
    assert app.bar.now.note.text() == "The model is still working"
    app.freehand.says({"type": "idle"})
    until(lambda: not app.busy)
    assert app.bar.now.note.text() == "Its task has ended"


def test_steps_are_of_one_conversation_and_one_task(app):
    working(app)
    for text in ("Clicked A", "Clicked B"):
        app.stage.step(text, "s1")
    until(lambda: app.step_count == 2)
    assert "Clicked B" in app.bar.steps.text()
    app.stage.step("Clicked C", "other")
    until(lambda: "Clicked C" in app.bar.steps.text())
    assert "Clicked A" not in app.bar.steps.text()
    assert app.step_count == 1
    for i in range(50):
        app.stage.step(f"Clicked {i}", "other")
    until(lambda: app.step_count == 51)
    assert len(app.steps) == module.STEPS_KEPT
    app.freehand.says({"type": "idle"})
    until(lambda: not app.busy)
    app.freehand.idle.set()
    app.send("Next")
    assert app.step_count == 0
    assert not app.bar.steps_button.isVisible()


def test_the_bar_says_when_it_is_about_another_conversation(app):
    leases = app.engine.leases
    leases.leave(leases.enter(Caller("other", "session", (Process(1, 1),))))
    app.bar.open(focus=False)
    app.stage.doing("Clicking Save")
    until(lambda: app.bar.state == "running")
    assert "Another conversation" in app.bar.now.note.text()
    app.stage.doing("")
    until(lambda: "next step" in app.bar.doing.text())
    leases.end(leases.current(), "It ended.")
    app.stage.doing("")
    until(lambda: app.bar.state == "ready")


def test_guiding_shows_and_not_during_a_pause(app):
    working(app)
    app.stage.guiding('Your turn: click "Save"')
    until(lambda: app.bar.state == "guiding")
    app.pause()
    app.stage.guiding("late")
    rest()
    assert app.bar.state == "paused"


def test_the_target_is_shown_while_the_bar_is_open(app):
    app.open()
    assert app.bar.doing.text() == "New parcel"


def test_the_place_of_the_bar_is_kept(app):
    app.bar.open(focus=False)
    app.bar.keep_place()
    assert app.bar.places
    again = module.App()
    assert again.bar.places == app.bar.places
    again.tray.hide()
    again.bar.hide()


# ---- answering a review ----------------------------------------------------------------------------------------------------
def spoken(app, words):
    app.ear.words = words
    app.talk()
    app.talk()


def test_words_from_before_a_question_do_not_answer_it(app):
    app.ear.words = "yes"
    app.talk()
    until(lambda: app.ear.on)
    thread, answers = asked(app)
    until(app.bar.yes.isEnabled)
    app.talk()
    until(lambda: "before this question" in app.bar.hint.text())
    assert not answers
    assert app.bar.question
    spoken(app, "yes")
    finish(thread)
    assert answers == ["yes"]
    assert not app.freehand.sent


@pytest.mark.parametrize("words", ["okay", "Sure.", "yeah"])
def test_an_unclear_word_that_was_heard_is_no_yes(app, words):
    thread, answers = asked(app)
    until(app.bar.yes.isEnabled)
    spoken(app, words)
    until(lambda: "say yes or no" in app.bar.hint.text())
    assert not answers
    spoken(app, "no")
    finish(thread)
    assert answers == ["no"]


def test_a_written_yes_does_not_count_before_it_can_be_clicked(app):
    thread, answers = asked(app)
    app.send("yes")
    assert "only just appeared" in app.bar.hint.text()
    assert not answers
    app.stop()
    finish(thread)
    assert answers == ["no"]


def test_what_could_not_be_read_has_to_be_checked_by_the_person(app):
    answers = []
    review = Review("send", "Click Send", "Mail", (Fact("Who gets it", "Not readable", False),), check="I have checked it")
    thread = threading.Thread(target=lambda: answers.append(app.stage.ask(review, lambda: False)))
    thread.start()
    until(lambda: app.bar.question and app.bar._answerable)
    assert not app.bar.yes.isEnabled()
    for answer in (lambda: app.send("yes"), lambda: spoken(app, "yes")):
        app.bar.hint.setText("")
        answer()
        until(lambda: "Tick the box" in app.bar.hint.text())
    assert not answers
    app.bar.check.click()
    app.bar.yes.click()
    finish(thread)
    assert answers == ["yes"]


def test_editing_first_gives_the_person_control(app):
    thread, answers = asked(app)
    app.bar.edit.click()
    finish(thread)
    assert answers == ["edit"]
    assert app.bar.state == "paused"
    assert app.bar.doing.text() == "You have control"


def test_a_question_is_read_aloud_without_its_details(app):
    app.settings["speak"] = True
    thread, _ = asked(app)
    said = " ".join(app.mouth.lines)
    assert "Send this?" in said
    assert "Ana" not in said
    assert "Mail" not in said
    app.stop()
    finish(thread)


def test_resuming_removes_the_drawings(app):
    working(app)
    app.stage.show(Mark("circle", Rect(10, 10, 50, 20)))
    until(lambda: app.overlay.drawn)
    app.pause()
    assert app.overlay.drawn
    app.resume()
    assert not app.overlay.drawn


def test_labels_know_where_the_bar_is(app):
    assert app.overlay.bar() is None
    app.bar.open(focus=False)
    app.bar.hwnd = 0
    assert app.overlay.bar == app.bar.outline


def test_opening_the_bar_only_looks_for_the_service(app):
    app.open()
    until(lambda: app.freehand.connected)
    rest()
    assert not app.freehand.started
    assert not app.freehand.sent


def test_the_first_message_makes_one_conversation_for_all_of_them(app):
    app.send("one")
    app.send("two")
    until(lambda: len(app.freehand.sent) == 2)
    assert len(app.freehand.started) == 1


def test_a_message_that_may_have_arrived_is_not_said_to_be_unsent(app):
    app.freehand.failure = FreehandError("The connection was lost.", uncertain=True)
    app.send("delete the draft")
    until(lambda: "may not have arrived" in app.bar.doing.text())
    assert "not sent again by itself" in app.bar.reply_box.toPlainText()
    assert not app.freehand.sent


def test_a_title_that_could_not_be_set_does_not_unsend_the_message(app):
    def refuse(title):
        raise FreehandError("no")

    app.freehand.name = refuse
    app.send("save it")
    until(lambda: app.freehand.sent)
    rest()
    assert app.busy


def test_another_model_than_was_asked_is_told(app):
    app.send("save it")
    until(lambda: app.freehand.sent)
    app.freehand.differs = "Note: another model."
    app.freehand.says({"type": "user"}, {"type": "text", "delta": "Saved."}, {"type": "idle"})
    rest()
    assert app.answer_so_far == "Saved.\n\nNote: another model."


@pytest.mark.parametrize("uncertain", [True, False])
def test_a_turn_that_still_runs_after_a_failed_message_can_be_stopped(app, uncertain):
    app.send("one")
    until(lambda: app.freehand.sent)
    app.freehand.says({"type": "user"})
    rest()
    app.freehand.failure = FreehandError("The connection was lost.", uncertain=uncertain)
    app.send("two")
    until(lambda: "not" in app.bar.doing.text())
    assert app.busy
    app.stop()
    until(lambda: app.freehand.interrupted)
