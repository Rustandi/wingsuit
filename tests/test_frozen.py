"""An app that does not respond: Windows shows a stand-in for its window, which takes no input and belongs to no app."""
import threading
from types import SimpleNamespace

import pytest
from conftest import WINDOW

from wingsuit import capture, win32
from wingsuit.win32 import Rect


@pytest.fixture
def editor(desk):
    w = desk.window("Holiday", "editor.exe", Rect(100, 100, 900, 700))
    desk.add(w, "button", "Export", rect=Rect(200, 300, 100, 24))
    desk.focus = desk.add(w, "field", "Title", rect=Rect(200, 400, 200, 24))
    return w


@pytest.mark.parametrize("command", [("click", "Export"), ("type", "Hello"), ("key", "ctrl+s"), ("click", "1")])
def test_nothing_is_typed_or_clicked_into_a_stand_in(rig, desk, editor, command):
    rig("look")
    ghost = desk.freeze(editor)
    before = list(desk.log)
    reply = rig(*command)
    assert not reply.ok and "does not respond" in reply.text and desk.typed == "" and desk.log == before
    desk.thaw(ghost)
    assert rig(*command).ok  # and it is still the window that this conversation knows


def test_typing_stops_when_the_app_does(rig, desk, editor, monkeypatch):
    rig("look")
    monkeypatch.setattr(rig.hands, "before_char", lambda n: desk.freeze(editor) if n == 3 else None)
    reply = rig("type", "Hello world")
    assert reply.text.startswith("Typed 3 of 11 characters; then the app stopped responding.") and desk.typed == "Hel"


def test_look_says_so_and_nothing_is_gone(rig, desk, editor):
    rig("look")
    ghost = desk.freeze(editor)
    reply = rig("look")
    assert "does not respond at the moment" in reply.text and "gone" not in reply.text and "X,Y" not in reply.text
    for command in (("find", "Export"), ("read",), ("read", "Title")):
        assert "cannot be read" in rig(*command).text
    desk.thaw(ghost)
    assert 'button "Export"' in rig("look").text


def test_a_private_app_stays_private(rig, desk, editor):
    rig.settings["private"] = ["editor.exe"]
    desk.freeze(editor)
    assert "keeps that window private" in rig("look").text


def test_it_is_not_gone_while_the_app_hangs(rig, desk, editor):
    text = desk.add(editor, "text", "Rendering", rect=Rect(200, 500, 100, 24))
    rig("look")
    ghost = desk.freeze(editor)
    reply = rig("wait", "0.5", "--gone", "Rendering")
    assert not reply.ok and "not known" in reply.text
    threading.Timer(0.3, lambda: (desk.remove(text), desk.thaw(ghost))).start()
    assert rig("wait", "3", "--gone", "Rendering").text.startswith('"Rendering" is gone.')


def test_a_hanging_app_has_not_come_to_rest(rig, desk, editor, monkeypatch):
    rig("look")
    asked = []

    def watch(rect, limit, still, meanwhile, hidden):
        meanwhile()
        asked.append(hidden())
        desk.thaw(ghost)
        meanwhile()  # the stand-in is gone, and that is not the window
        asked.append(hidden())
        return True

    monkeypatch.setattr(capture, "watch", watch)
    ghost = desk.freeze(editor)
    assert rig("wait", "--still", "2").ok and asked == [True, False]


def test_an_app_that_has_only_just_stopped_answering_is_not_waited_for(rig, desk, editor, monkeypatch):
    rig("look")
    desk.busy.add(editor.hwnd)

    def waits(*_):
        raise AssertionError("this would take until the app answers")

    for name in ("controls", "focused", "passwords", "before_caret", "text"):
        monkeypatch.setattr(rig.engine.reader, name, waits)
    for command in (("look",), ("click", "Export"), ("type", "Hello"), ("key", "tab"), ("find", "Export"), ("read",),
                    ("look", "--picture")):
        assert "does not respond" in rig(*command).text, command
    assert desk.typed == ""


@pytest.mark.parametrize("command", [("--still", "2"), ("--change",), ("--change", "--in", "100,100,200,100")])
def test_a_hang_without_a_stand_in_is_no_rest_either(rig, desk, editor, monkeypatch, command):
    rig("look", "--picture")
    monkeypatch.setattr(capture, "watch", lambda rect, limit, still, meanwhile, hidden: None if hidden() else True)
    desk.hung.add(editor.hwnd)
    assert "not known" in rig("wait", *command).text


def test_nothing_is_gone_from_an_app_that_does_not_answer(rig, desk, editor):
    desk.add(editor, "text", "Rendering", rect=Rect(200, 500, 100, 24))
    rig("look")
    desk.hung.add(editor.hwnd)
    assert "not known" in rig("wait", "0.3", "--gone", "Rendering").text


def test_nor_when_its_list_cannot_be_read(rig, desk, editor):
    desk.add(editor, "text", "Rendering", rect=Rect(200, 500, 100, 24))
    threading.Timer(0.3, rig.engine.reader.failed.add, [editor.hwnd]).start()
    assert "not known" in rig("wait", "0.8", "--gone", "Rendering").text


@pytest.mark.parametrize("why", ["scope", "recogniser"])
def test_nor_when_it_is_only_drawn_and_cannot_be_read(rig, desk, why):
    w = desk.window("Render", "tool.exe", Rect(100, 100, 420, 180))
    desk.drawn = [(w.hwnd, "Rendering", Rect(140, 200, 100, 16))]
    if why == "scope":
        rig.settings["scope"] = "controls"
    else:
        rig.eyes.missing = "There is none."
    assert "not known" in rig("wait", "0.3", "--gone", "Rendering").text


def test_no_picture_of_what_may_show_a_password(rig, desk, editor):
    desk.add(editor, "field", "Key", rect=Rect(200, 600, 200, 24), password=True)
    assert rig("look", "--picture").ok
    desk.freeze(editor)
    before = len(desk.pictures)
    assert not rig("look", "--picture").ok or len(desk.pictures) == before
    assert rig("look", "--screen").ok
    assert (editor.rect, False) in desk.pictures[-1]["layers"]


@pytest.mark.parametrize("change", ["freezes", "recovers"])
def test_another_app_that_freezes_or_recovers_is_not_what_was_opened(rig, desk, editor, monkeypatch, change):
    from wingsuit import engine
    monkeypatch.setattr(engine, "OPENS_S", 0.6)
    if change == "recovers":
        ghost = desk.freeze(editor)
    app = SimpleNamespace(name="Notes")
    rig.engine.apps = SimpleNamespace(find=lambda name: app, doubt=lambda name: False, handler=lambda name: "", start=lambda app: (
        desk.freeze(editor) if change == "freezes" else desk.thaw(ghost)))
    assert "no new window has come to the front yet" in rig("open", "Notes").text


def test_nobody_is_asked_about_what_cannot_be_done(rig, desk, editor):
    desk.add(editor, "button", "Delete", rect=Rect(200, 600, 100, 24))
    rig("look")
    desk.hung.add(editor.hwnd)
    assert "does not respond" in rig("click", "Delete").text and not rig.stage.asked


def test_keys_that_stop_say_why(rig, desk, editor):
    rig("look")
    desk.on_key["tab"] = lambda: desk.freeze(editor)
    assert "then the app stopped responding" in rig("key", "tab", "tab").text


def test_a_stand_in_goes_by_its_app(monkeypatch):
    """The real function, as what is private is known by the program."""
    def ghost_of(hwnd):
        return 7

    monkeypatch.setattr(win32, "user32", SimpleNamespace(IsWindow=lambda h: 1, IsIconic=lambda h: 0, GetClassNameW="class",
                                                         GetWindowTextW="title", HungWindowFromGhostWindow=ghost_of))
    monkeypatch.setattr(win32, "_text", lambda f, h, n=512: win32.GHOST if f == "class" else "Holiday (Not Responding)")
    monkeypatch.setattr(win32, "pid_of", lambda h: {7: 70, 8: 80}[h])
    monkeypatch.setattr(win32, "exe_of", lambda pid: {70: "editor.exe", 80: "dwm.exe"}[pid])
    monkeypatch.setattr(win32, "frame", lambda h: Rect(0, 0, 10, 10))
    w = WINDOW(8)
    assert (w.hwnd, w.pid, w.exe, w.frozen) == (8, 70, "editor.exe", True)
