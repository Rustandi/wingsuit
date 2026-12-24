"""Pause, Take over, Resume and Stop: who has the hands, and what is left of a command afterwards."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from wingsuit import engine, win32
from wingsuit.handoff import ALLOWED, HELD, WORK, Handoff, State
from wingsuit.lease import IDLE_S


def named(desk, w, name):
    return next(c for c in desk.controls[w.hwnd] if c.name == name)


@pytest.fixture
def form(desk):
    w = desk.window("Parcel", "shop.exe")
    desk.focus = desk.add(w, "field", "To", value="Ana")
    for name in ("Save", "Send"):
        desk.add(w, "button", name)
    return w


def until(condition, seconds=3):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "it did not happen in time"
        time.sleep(0.005)


def start(rig, *argv, who="a"):
    """A command in its own thread, with its reply once it is there. From outside, as the app itself never waits."""
    from wingsuit.lease import Caller, Process
    caller = Caller(who, "session", (Process(1, 1),))
    job = SimpleNamespace(reply=None)

    def run():
        job.reply = rig(*argv, who=caller)

    job.thread = threading.Thread(target=run, daemon=True)
    job.thread.start()
    job.done = lambda: until(lambda: job.reply is not None) or job.reply
    return job


@pytest.fixture(autouse=True)
def immortal(monkeypatch):
    monkeypatch.setattr(engine.callers, "alive", lambda process: True)


def once(do):
    left = [do]
    return lambda *args: left.pop()() if left else None


# ---- the states by themselves ------------------------------------------------------------------------------------------------
def put(state):
    c = Handoff()
    if state in WORK:
        c.work(State.RUNNING, "bar")
        c.work(state)
    {State.PAUSED: c.pause, State.TAKEN: c.take, State.STOPPED: c.stop}.get(state, lambda: None)()
    assert c.state is state
    return c


@pytest.mark.parametrize("state", State)
def test_stop_comes_before_every_state(state):
    c = put(state)
    c.stop()
    c.stop()
    assert c.state is State.STOPPED
    assert c.halt.is_set()
    assert not c.pause()
    assert not c.take()
    assert not c.give_back()
    assert not c.work(State.RUNNING)
    c.rest()
    assert c.state is State.STOPPED
    c.allow()
    assert (c.state, c.halt.is_set()) == (State.READY, False)


@pytest.mark.parametrize("state", HELD)
def test_only_the_person_ends_a_pause(state):
    c = put(state)
    for work in WORK:
        assert not c.work(work)
    c.rest()
    c.allow()
    assert c.state is state
    assert c.give_back()
    assert not c.give_back()
    assert c.state is State.READY


def test_what_may_follow_what():
    assert all(State.STOPPED in after for state, after in ALLOWED.items() if state is not State.STOPPED)
    assert ALLOWED[State.STOPPED] == {State.READY}
    c = put(State.PAUSED)
    assert c.take()  # more than a pause
    assert not c.pause()  # and a pause is less
    assert (c.pauses, c.takeovers) == (1, 1)


def test_a_pause_from_the_mouse_becomes_one_that_was_asked_for():
    c = put(State.RUNNING)
    c.pause(asked=False)
    c.pause(asked=False)  # touching it again is still not asking
    assert (c.view.asked, c.view.owner) == (False, "bar")
    c.pause()
    c.pause(asked=False)
    assert c.view.asked
    assert c.pauses == 1


# ---- pause ---------------------------------------------------------------------------------------------------------------------
def test_a_command_waits_for_resume_and_is_not_done_afterwards(rig, desk, form):
    rig("look")
    rig.free()
    job = start(rig, "look")
    job.done()
    rig.hands.travel = once(rig.engine.pause)
    job = start(rig, "click", "Save")
    until(lambda: rig.engine.handoff.held)
    time.sleep(0.3)
    assert job.reply is None
    assert not desk.did("click")
    desk.add(form, "text", "Changed by the person")
    rig.engine.give_back()
    reply = job.done()
    assert (reply.ok, reply.reason) == (False, "paused")
    assert "Changed by the person" in reply.text  # what is there now, without another look
    assert not desk.did("click")
    number = next(line.split()[0] for line in reply.text.splitlines() if '"Save"' in line)
    assert start(rig, "click", number).done().ok  # and those numbers count
    assert len(desk.did("click")) == 1


def test_numbers_from_before_a_pause_do_not_count(rig, desk, form):
    number = next(line.split()[0] for line in rig("look", "--picture").text.splitlines() if '"Save"' in line)
    rig.engine.pause()
    rig.engine.give_back()
    for command in (["click", number], ["click", "Save"], ["click", "50,50"], ["key", "tab"]):
        assert not rig(*command).ok
    assert not desk.log
    assert number not in [line.split()[0] for line in rig("look").text.splitlines()[1:]]


def test_what_was_done_before_the_pause_is_told_and_not_repeated(rig, desk, form):
    rig.hands.before_char = lambda n: rig.engine.pause() if n == 3 else None
    job = start(rig, "type", "Rustandi")
    until(lambda: rig.engine.handoff.held)
    rig.engine.give_back()
    assert "Typed 3 of 8 characters" in job.done().text
    assert desk.typed == "Rus"


def test_a_click_that_was_made_is_told_when_the_pause_comes_after_it(rig, desk, form):
    desk.on_click["Save"] = rig.engine.pause
    job = start(rig, "do", "click Save\nclick Send")
    until(lambda: rig.engine.handoff.held)
    rig.engine.give_back()
    text = job.done().text
    assert 'Step 1 was interrupted (click Save): Clicked "Save".' in text
    assert "The 1 after it were not run" in text
    assert [e[1] for e in desk.did("click")] == ["Save"]


def test_keys_that_were_pressed_are_counted(rig, desk, form):
    desk.on_key["tab"] = rig.engine.pause
    job = start(rig, "key", "tab", "enter")
    until(lambda: rig.engine.handoff.held)
    rig.engine.give_back()
    reply = job.done()
    assert reply.reason == "paused"  # and not that another window came to the front
    assert "Pressed 1 of 2 keys" in reply.text
    assert desk.did("key") == [("key", "tab")]


def test_a_look_that_began_during_a_pause_goes_on_after_it(rig, desk, form):
    rig.engine.pause()
    job = start(rig, "look")
    batch_waits = time.monotonic() + 0.2
    while time.monotonic() < batch_waits:
        assert job.reply is None
        time.sleep(0.01)
    rig.engine.give_back()
    assert job.done().ok
    rig.engine.pause()
    job = start(rig, "do", "look\nclick Save")  # this was thought out before the pause
    time.sleep(0.1)
    rig.engine.give_back()
    assert job.done().reason == "paused"
    assert not desk.log


def test_a_pause_outlasts_a_command_and_the_lease(rig, desk, form, monkeypatch):
    monkeypatch.setattr(engine, "HOLD_S", 0.15)
    clock = [0.0]
    rig.engine.leases.clock = lambda: clock[0]
    start(rig, "look").done()
    rig.engine.pause()
    reply = start(rig, "click", "Save").done()
    assert reply.reason == "paused"
    assert "end your turn" in reply.text
    assert "Window" not in reply.text  # nothing is read while the person is at it
    clock[0] = IDLE_S * 50
    assert rig.engine.leases.current().owner == "a"
    assert rig.engine.handoff.held
    assert start(rig, "look", who="b").done().reason == "busy"
    rig.engine.give_back()
    clock[0] += IDLE_S - 1
    assert rig.engine.leases.current()
    clock[0] += 2
    assert rig.engine.leases.current() is None
    assert not desk.log


def test_nothing_is_read_for_a_batch_while_the_pause_lasts(rig, desk, form, monkeypatch):
    monkeypatch.setattr(engine, "HOLD_S", 0.1)
    desk.on_click["Save"] = rig.engine.pause
    reply = start(rig, "do", "click Save\nclick Send").done()
    assert "end your turn" in reply.text
    assert "Window" not in reply.text


def test_a_stop_during_a_pause_leaves_no_endless_lease(rig, desk, form):
    clock = [0.0]
    rig.engine.leases.clock = lambda: clock[0]
    start(rig, "look").done()
    rig.engine.pause()
    rig.engine.stop()
    rig.engine.resume()
    assert start(rig, "look", who="b").done().ok
    clock[0] = IDLE_S + 1
    assert rig.engine.leases.current() is None


def test_the_app_itself_does_not_wait(rig, desk, form):
    for hold, reason in ((rig.engine.pause, "paused"), (rig.engine.take_over, "taken_over")):
        hold()
        begin = time.monotonic()
        assert rig("look").reason == reason
        assert time.monotonic() - begin < 1


def test_a_correction_reaches_the_model_during_a_pause(rig, desk, form):
    rig.engine.pause()
    job = start(rig, "click", "Save")
    time.sleep(0.05)
    rig.engine.unread = lambda who: who == "a"
    assert "has just written to you" in job.done().text
    assert rig.engine.handoff.held


# ---- questions -----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("hold", ["pause", "take_over"])
@pytest.mark.parametrize("answer", ["yes", "late"])  # late: the bar withdraws the question
def test_an_answer_does_not_survive_a_pause(rig, desk, form, hold, answer):
    def ask(review, halted):
        assert rig.engine.handoff.state is State.REVIEWING
        getattr(rig.engine, hold)()
        assert halted()
        rig.engine.give_back()
        return answer

    rig.stage.ask = ask
    assert start(rig, "click", "Send").done().reason == {"pause": "paused", "take_over": "taken_over"}[hold]
    assert not desk.log


# ---- taking over ---------------------------------------------------------------------------------------------------------------
def test_taking_over_ends_the_command_and_the_lease_at_once(rig, desk, form):
    rig.hands.travel = once(rig.engine.take_over)
    reply = start(rig, "click", "Save").done()
    assert reply.reason == "taken_over"
    assert "Window" not in reply.text
    assert rig.engine.leases.current() is None
    assert rig.engine.handoff.state is State.TAKEN
    for command in (["click", "Save"], ["windows"], ["say", "Hello"], ["do", "look"]):
        assert start(rig, *command).done().reason == "taken_over"
    assert "taken over" in rig("status").text
    assert not desk.did("click")
    assert not rig.stage.said


def test_a_click_that_was_made_is_told_when_they_take_over_after_it(rig, desk, form):
    desk.on_click["Save"] = rig.engine.take_over
    reply = start(rig, "click", "Save").done()
    assert reply.reason == "taken_over"
    assert reply.text.startswith('Clicked "Save".')


def test_a_look_waits_for_the_hands_and_sees_what_is_there_then(rig, desk, form, monkeypatch):
    rig.engine.take_over()
    job = start(rig, "look")
    time.sleep(0.15)
    assert job.reply is None
    named(desk, form, "To").value = "Budi"
    rig.engine.give_back()
    reply = job.done()
    assert reply.ok
    assert "Budi" in reply.text
    monkeypatch.setattr(engine, "HOLD_S", 0.1)
    rig.engine.take_over()
    assert "still have control" in start(rig, "look").done().text


def test_after_a_takeover_another_conversation_must_look_too(rig, desk, form):
    start(rig, "look", who="b").done()
    rig.engine.take_over()
    rig.engine.give_back()
    assert not start(rig, "click", "Save", who="b").done().ok
    assert not desk.log


# ---- stop ------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("hold", "command"), [("pause", "click"), ("take_over", "look")])
def test_stop_ends_a_command_that_waits_for_resume(rig, desk, form, hold, command):
    getattr(rig.engine, hold)()
    job = start(rig, *([command, "Save"] if command == "click" else [command]))
    time.sleep(0.1)
    begin = time.monotonic()
    rig.engine.stop()
    assert time.monotonic() - begin < 0.1
    assert job.done().reason == "stopped"
    assert time.monotonic() - begin < 1
    rig.engine.give_back()
    assert rig.engine.handoff.state is State.STOPPED
    assert not desk.log


def test_a_cancelled_command_does_not_wait_on(rig, desk, form):
    gone = threading.Event()
    replies = []
    for hold, command in ((rig.engine.pause, ["click", "Save"]), (rig.engine.take_over, ["look"])):
        hold()
        from wingsuit.lease import Caller, Process
        caller = Caller("a", "session", (Process(1, 1),))
        gone.clear()
        before = len(replies)
        t = threading.Thread(target=lambda c=command, w=caller: replies.append(rig.engine.run(c, w, gone.is_set)),
                             daemon=True)
        t.start()
        time.sleep(0.1)
        gone.set()
        t.join(2)
        assert len(replies) == before + 1
        assert "cancelled" in replies[-1].text


# ---- only touching the mouse -----------------------------------------------------------------------------------------------------
@pytest.fixture
def strict(rig):
    rig.settings["idle_resume"] = False
    return rig


def test_using_the_mouse_pauses_until_resume(strict, desk, form):
    strict.hands.travel = once(strict.watcher.touch)
    job = start(strict, "click", "Save")
    until(lambda: strict.engine.handoff.held)
    assert not strict.engine.handoff.view.asked
    assert strict.stage.holds == 1
    time.sleep(0.4)  # their hands have rested for long
    assert job.reply is None
    assert not desk.did("click")
    strict.engine.give_back()
    assert job.done().reason == "paused"


def test_it_goes_on_by_itself_only_when_that_was_chosen(rig, desk, form):
    rig.hands.travel = once(rig.watcher.touch)
    assert rig("click", "Save").ok
    assert not rig.stage.holds
    rig.engine.pause()  # and never after the button
    job = start(rig, "click", "Save", who="a")
    time.sleep(0.3)
    assert job.reply is None
    rig.engine.stop()
    job.done()


def test_what_they_did_before_the_first_action_is_no_takeover(strict, desk, form):
    strict.watcher.touch()  # sending the message
    assert strict("click", "Save").ok
    assert not strict.stage.holds


def test_writing_to_wingsuit_is_no_takeover(strict, desk, form):
    def write():
        strict.stage.writing = True
        strict.watcher.touch()
        # Enter sends it, so their hands are still on the keyboard when they are done.
        threading.Timer(0.15, lambda: (strict.watcher.touch(), setattr(strict.stage, "writing", False))).start()

    strict.hands.travel = once(write)
    assert strict("click", "Save").ok
    assert not strict.stage.holds


def test_answering_a_question_is_no_takeover(strict, desk, form):
    strict.hands.travel = once(strict.watcher.touch)  # the hand is still on the mouse after Yes
    assert strict("click", "Send").ok
    assert len(strict.stage.asked) == 1
    assert not strict.stage.holds


def test_a_click_that_it_asked_for_is_no_takeover(strict, desk, form):
    save = named(desk, form, "Save")

    def person():
        time.sleep(0.15)
        strict.watcher.touch()
        strict.watcher.last_click = (time.monotonic(), *save.rect.center, form.hwnd)

    strict("click", "To")
    threading.Thread(target=person).start()
    assert strict("do", "hover To\npoint Save here --wait 3\nclick To").ok
    assert not strict.stage.holds


# ---- what is held down -------------------------------------------------------------------------------------------------------------
def test_a_pause_in_the_middle_of_a_drag_lets_go_first(rig, desk, form, monkeypatch):
    from wingsuit.inputs import BUTTONS, Hands
    sent = []
    monkeypatch.setattr(win32, "send", lambda *events: sent.extend(events) or len(events))
    hands = Hands(pace=0)

    def moved(x, y):
        if any(e.type == 0 and e.mi.dwFlags == BUTTONS["left"][0] for e in sent):  # something is being carried
            rig.engine.pause()

    hands.gate, hands.on_move = rig.engine.gate, moved
    rig.engine.hands = hands
    job = start(rig, "drag", "Save", "Send")
    until(lambda: rig.engine.handoff.held)
    until(lambda: sent and sent[-1].type == 0 and sent[-1].mi.dwFlags == BUTTONS["left"][1])
    assert job.reply is None  # the button is up while it still waits
    rig.engine.give_back()
    assert job.done().reason == "paused"
