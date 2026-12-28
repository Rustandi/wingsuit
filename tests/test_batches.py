"""Several steps in one command, across dialogs that take a moment to come, and what is said when nothing happens."""

from __future__ import annotations

import threading
import time

import pytest

from wingsuit import capture, engine
from wingsuit.uia import Unreadable
from wingsuit.win32 import Rect


@pytest.fixture
def form(desk):
    w = desk.window("Letter - Editor", "editor.exe")
    for role, name in (("field", "Name"), ("button", "Save"), ("button", "Close")):
        desk.add(w, role, name)
    return w


def later(seconds, happens):
    threading.Timer(seconds, happens).start()


def opens(desk, owner, after=0.15, **more):
    """What a click does that brings a dialog, a moment later."""
    def go():
        def come():
            dialog = desk.window("Save as", "editor.exe", owner=owner.hwnd, pid=owner.pid)
            desk.add(dialog, "field", "File name")
            desk.add(dialog, "button", "OK", **more)
        later(after, come)
    return go


def test_a_step_waits_for_the_dialog_that_the_one_before_it_opens(rig, desk, form):
    desk.on_click["Save"] = opens(desk, form)
    reply = rig("do", 'click "Save"\nclick "File name"\ntype "report"\nclick "OK"')
    assert reply.ok, reply.text
    assert [c[1] for c in desk.did("click")] == ["Save", "File name", "OK"] and desk.typed == "report"


def test_the_file_name_in_save_as_is_the_field_and_not_the_box_around_it(rig, desk, form):
    desk.add(form, "dropdown", "File name:", rect=Rect(200, 300, 300, 24))
    field = desk.add(form, "field", "File name:", rect=Rect(204, 302, 270, 20))
    assert rig("type", "report", "--into", "File name").ok
    assert desk.mouse == field.rect.center


def test_a_step_waits_for_a_button_to_be_enabled(rig, desk, form):
    ok = desk.add(form, "button", "Next", enabled=False)
    later(0.2, lambda: setattr(ok, "enabled", True))
    assert rig("do", 'click "Save"\nclick "Next"').ok
    assert desk.did("click")[-1][1] == "Next"


def test_a_button_that_stays_disabled_is_not_pressed(rig, desk, form):
    desk.add(form, "button", "Next", enabled=False)
    reply = rig("do", 'click "Save"\nclick "Next"\nclick "Close"')
    assert not reply.ok and "disabled" in reply.text and "The 1 after it were not run" in reply.text
    assert [c[1] for c in desk.did("click")] == ["Save"]


def test_what_never_comes_is_given_up_in_time(rig, desk, form):
    began = time.monotonic()
    reply = rig("do", 'click "Save"\nclick "Print"\nclick "Close"')
    assert not reply.ok and 'Nothing called "Print"' in reply.text
    assert engine.APPEARS_S <= time.monotonic() - began < engine.APPEARS_S + 0.6
    assert [c[1] for c in desk.did("click")] == ["Save"]


def test_stop_ends_the_wait_for_a_step(rig, desk, form):
    later(0.15, rig.engine.stop)
    began = time.monotonic()
    reply = rig("do", 'click "Save"\nclick "Print"')
    assert reply.reason == "stopped" and time.monotonic() - began < 0.4


def test_a_slip_in_the_last_line_is_noticed_before_the_first_is_done(rig, desk, form):
    for slip in ('clik "Close"', "key ctrl+nonsense", "do look", 'click "Close', "scroll sideways"):
        reply = rig("do", f'click "Save"\n{slip}')
        assert not reply.ok and "Step 2" in reply.text and "none of the 2 were run" in reply.text, slip
    assert not desk.log


def test_a_late_window_of_another_program_is_left_alone(rig, desk, form):
    """It may be an updater or a call that came by itself, and has a button of that name too."""
    def other():
        w = desk.window("Updater", "updater.exe")
        desk.add(w, "button", "Install")

    desk.on_click["Save"] = lambda: later(0.1, other)
    reply = rig("do", 'click "Save"\nclick "Install"')
    assert not reply.ok and "Updater" in reply.text and [c[1] for c in desk.did("click")] == ["Save"]


def test_a_batch_does_not_begin_in_a_window_that_the_person_went_to_before_it(rig, desk, form):
    rig("look")
    chat = desk.window("Boss - Chat", "chat.exe")
    desk.add(chat, "button", "Close")
    rig.watcher.touch()
    time.sleep(0.1)
    for command in (["click", "Close"], ["do", 'click "Close"']):
        reply = rig(*command)
        assert not reply.ok and "Boss - Chat" in reply.text, command
    assert not desk.did("click")


def test_the_person_can_go_elsewhere_while_a_step_waits(rig, desk, form):
    def leave():
        chat = desk.window("Boss - Chat", "chat.exe")
        desk.add(chat, "button", "Later")
        rig.watcher.touch()

    desk.on_click["Save"] = lambda: later(0.15, leave)
    reply = rig("do", 'click "Save"\nclick "Later"')
    assert not reply.ok and [c[1] for c in desk.did("click")] == ["Save"]


def test_a_step_does_not_take_a_name_that_only_contains_the_word(rig, desk, form):
    desk.add(form, "button", "Bookmarks")
    desk.add(form, "button", "OK then")
    desk.on_click["Save"] = opens(desk, form)
    assert rig("do", 'click "Save"\nclick "OK"').ok
    assert [c[1] for c in desk.did("click")] == ["Save", "OK"]


def test_a_shortened_name_is_still_understood_in_a_later_step(rig, desk, form, monkeypatch):
    monkeypatch.setattr(engine, "LOOSE_S", 0.1)
    desk.add(form, "button", "Print preview")
    began = time.monotonic()
    assert rig("do", 'click "Save"\nclick "Print"').ok
    assert desk.did("click")[-1][1] == "Print preview" and time.monotonic() - began < 0.5


def test_one_command_ends_before_freehand_ends_it(rig, desk, form, monkeypatch):
    monkeypatch.setattr(engine, "WAIT_S", 1.0)
    monkeypatch.setattr(engine, "APPEARS_S", 0.3)
    began = time.monotonic()
    reply = rig("do", 'click "Save"\nwait 0.9\nclick "Close"')
    assert time.monotonic() - began < 1.3
    assert not reply.ok and 'Clicked "Save"' in reply.text and "it was not begun" in reply.text
    assert [c[1] for c in desk.did("click")] == ["Save"]


def test_a_window_that_the_person_went_to_is_never_taken(rig, desk, form):
    def leave():
        w = desk.window("Private notes", "notes.exe")
        desk.add(w, "button", "Go")
        rig.watcher.touch()

    desk.on_click["Save"] = leave
    reply = rig("do", 'click "Save"\nclick "Go"')
    assert not reply.ok and [c[1] for c in desk.did("click")] == ["Save"]


# ---- nothing seems to happen ---------------------------------------------------------------------------------------------
@pytest.fixture
def slow(monkeypatch):
    """How often it was asked whether anything still changes, and an answer for each time."""
    asked, answers = [], []

    def stirs(rect, seconds):
        asked.append(seconds)
        happens = answers.pop(0) if answers else None
        if happens:
            happens()
        return bool(happens)

    monkeypatch.setattr(capture, "stirs", stirs)
    return asked, answers


def test_a_late_answer_of_the_app_is_in_the_reply(rig, desk, form, slow):
    asked, answers = slow
    rig("look")
    answers.append(lambda: desk.add(form, "text", "Saved"))
    assert 'text "Saved"' in rig("click", "Save").text
    assert len(asked) == 1


def test_nothing_is_waited_for_when_something_changed(rig, desk, form, slow):
    rig("look")
    desk.on_click["Save"] = lambda: desk.add(form, "text", "Saved")
    assert 'text "Saved"' in rig("click", "Save").text
    assert not slow[0]


def test_the_keyboard_going_to_the_button_is_not_the_answer_yet(rig, desk, form, slow):
    rig("look")
    save = desk.controls[form.hwnd][1]
    desk.on_click["Save"] = lambda: setattr(save, "focused", True)
    rig("click", "Save")
    assert len(slow[0]) == 1


def test_only_an_action_makes_it_look_twice(rig, desk, form, slow):
    rig("look")
    rig("wait", "0.01")
    assert not slow[0]


def test_when_nothing_changed_it_says_so(rig, desk, form, slow):
    rig("look")
    assert "no control changed" in rig("click", "Save").text


# ---- what became of what was typed ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("shows", "differs"), [
    (lambda typed: typed, False), (lambda typed: typed.replace(" ", "\u00a0"), False), (None, False),
    (lambda typed: "“h" + typed[1:].upper(), False), (lambda typed: "wwwww  ooooo", True)])
def test_what_an_app_makes_of_the_text_is_told(rig, desk, form, monkeypatch, shows, differs):
    monkeypatch.setattr(engine, "READS_S", 0.1)
    desk.shows = shows
    field = desk.add(form, "field", "Title")
    desk.focus = field
    reply = rig("type", "Hello world", "--into", "Title")
    assert reply.ok and ("which is not the same" in reply.text) is differs


def test_what_an_app_has_mixed_up_is_not_sent(rig, desk, form, monkeypatch):
    monkeypatch.setattr(engine, "READS_S", 0.1)
    desk.focus = desk.add(form, "field", "Title")
    desk.shows = lambda typed: "wwwww ooooo"
    reply = rig("type", "Hello world", "--into", "Title", "--enter")
    assert not reply.ok and 'did not press Enter. But it now reads "wwwww ooooo"' in reply.text
    assert not any("enter" in str(what) for what in desk.log if what[0] != "newline")
    desk.shows = lambda typed: ""  # it tells nothing at all
    reply = rig("type", "Hello world", "--into", "Title", "--enter")
    assert reply.ok and "pressed Enter" in reply.text and "does not tell" in reply.text


def test_only_the_new_kind_of_field_is_typed_into_with_care(rig, desk, form):
    desk.add(form, "field", "Title")
    desk.shows = lambda typed: typed
    rig("type", "Hello", "--into", "Title")
    assert rig.hands.arrived is None
    desk.kind = "RichEditD2DPT"
    rig("type", "Hello", "--into", "Title")
    assert rig.hands.arrived("ello") and not rig.hands.arrived("ellu")
    assert not rig.hands.arrived("ello ") and not rig.hands.arrived("elloo")  # a space must be there too


@pytest.mark.parametrize(("typed", "shows", "had"), [
    ("Pay 100 EUR\nsigned", "wwww wwwww\nsigned", ""), ("line one\nline two\n", "wwwwwww wwwwwwww\n", ""),
    ("ok", "ok, we start at 9. kk", "ok, we start at 9. ")])
def test_all_of_the_text_is_compared_and_only_with_what_is_new(rig, desk, form, monkeypatch, typed, shows, had):
    monkeypatch.setattr(engine, "READS_S", 0.1)
    desk.focus = desk.add(form, "field", "Body", value=had)
    desk.shows = lambda _: shows
    reply = rig("type", typed, "--into", "Body", "--enter")
    assert not reply.ok and "did not press Enter. But it now reads" in reply.text


def test_the_start_of_a_long_text_tells_nothing_about_its_end(rig, desk, form, monkeypatch):
    monkeypatch.setattr(engine, "READS_S", 0.1)
    desk.focus = desk.add(form, "field", "Body", value="x" * 399 + "…")  # as the reader gives it
    reply = rig("type", "hi", "--into", "Body", "--enter")
    assert reply.ok and "only the start" in reply.text and "pressed Enter" in reply.text


def test_an_app_that_hangs_after_it_was_typed_into_is_told(rig, desk, form, monkeypatch):
    desk.focus = desk.add(form, "field", "Body")

    def shows(typed):
        raise Unreadable("the app did not answer in time")

    desk.shows = shows
    reply = rig("type", "Hello", "--into", "Body", "--enter")
    assert not reply.ok and reply.text.startswith("Typed the 5 characters, but did not press Enter. But it is not known")
