"""Commands that the person's own words became, without a model: nothing is guessed. And notes, and honest answers."""

from __future__ import annotations

import pytest

from wingsuit import config, engine
from wingsuit.win32 import Rect


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("WINGSUIT_HOME", str(tmp_path))


@pytest.fixture
def form(desk):
    w = desk.window("Letter - Editor", "editor.exe")
    for role, name in (("field", "Name"), ("button", "Save and send"), ("button", "Close")):
        desk.add(w, role, name)
    return w


def at_once(rig, *argv):
    return rig.engine.run(list(argv), "bar", at_once=True)


def test_only_the_exact_name_is_pressed(rig, desk, form):
    reply = at_once(rig, "click", "Save")
    assert not reply.ok and reply.reason == "unclear" and not desk.log
    assert at_once(rig, "click", "close").text == 'Clicked "Close".'
    rig.free()
    assert rig("click", "Save").ok  # a model that says so has seen the list


def test_two_of_the_same_name_are_left_to_the_model(rig, desk, form):
    desk.add(form, "button", "Close")
    assert at_once(rig, "click", "Close").reason == "unclear" and not desk.log


def test_a_window_is_found_by_whole_words_only(rig, desk, form):
    desk.window("Embed - Notes", "notes.exe")
    desk.raise_(form.hwnd)
    assert at_once(rig, "focus", "bed").reason == "unclear"
    assert at_once(rig, "focus", "ember").reason == "unclear"
    assert at_once(rig, "focus", "Notes").ok


def test_what_is_risky_is_still_asked_about(rig, desk, form):
    desk.add(form, "button", "Delete")
    rig.stage.answers = ["no"]
    assert at_once(rig, "click", "Delete").reason == "declined"
    assert rig.stage.asked and not desk.log


def test_it_works_again_and_again_and_after_a_model(rig, desk, form):
    """The bar gives the screen back after each one, and the engine then forgets what that conversation knew."""
    for _ in range(3):
        for argv in (["scroll", "down"], ["key", "ctrl+z"], ["click", "Close"]):
            reply = at_once(rig, *argv)
            assert reply.ok, reply.text
            rig.engine.leases.release("bar", "That is done.")
    rig("look", who="bar")
    rig.engine.leases.release("bar", "Your last task has ended.")
    assert at_once(rig, "scroll", "down").ok


def test_no_list_is_made_that_nobody_reads(rig, desk, form):
    assert at_once(rig, "key", "ctrl+s").text == "Pressed ctrl+s."


# ---- notes -----------------------------------------------------------------------------------------------------------------
def test_the_notes_about_an_app_are_given_once(rig, desk):
    desk.window("Reel - DaVinci Resolve", "Resolve.exe", Rect(0, 0, 1600, 900))
    first = rig("look").text
    assert "not from the screen" in first and "ctrl+b razor" in first
    assert "ctrl+b razor" not in rig("look").text
    rig.free()
    assert "ctrl+b razor" in rig("look", who="another conversation").text


def test_the_persons_own_notes_are_read(rig, desk, form):
    folder = config.home() / "notes"
    folder.mkdir()
    (folder / "editor.md").write_text("for: editor.exe\nSave with ctrl+s, never with the button.", encoding="utf-8")
    assert "never with the button" in rig("look").text


def test_an_app_without_notes_says_nothing_about_them(rig, desk, form):
    assert "notes" not in rig("look").text


# ---- what is not known is not claimed ----------------------------------------------------------------------------------------
def test_a_list_that_was_cut_short_says_so(rig, desk, form):
    rig.engine.reader.cut = True
    assert "not complete" in rig("look").text


def test_a_quiet_press_without_an_answer_is_not_called_a_click(rig, desk, form, monkeypatch):
    monkeypatch.setattr(rig.engine.reader, "press", lambda c: None)
    text = rig("click", "Close", "--quiet").text
    assert "has not answered" in text and "Clicked" not in text


def test_typing_that_windows_refuses_says_how_far_it_came(rig, desk, form):
    desk.focus = desk.controls[form.hwnd][0]

    def write(text, there, newline, arrived):
        rig.hands.written = 3
        raise OSError("Windows did not accept the input")

    rig.hands.write = write
    reply = rig("type", "report")
    assert not reply.ok and reply.text.startswith("Typed 3 of 6 characters. Windows did not accept")


def test_a_step_that_waits_is_not_used_by_the_bar(rig, desk, form, monkeypatch):
    monkeypatch.setattr(engine, "AT_FIRST_S", 30.0)
    assert at_once(rig, "click", "Nowhere").reason == "unclear"  # at once, or this test would take half a minute
