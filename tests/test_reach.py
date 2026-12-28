"""What professional apps need: drags with keys and on the way, wheels with Ctrl, keys held down, and waits by eye."""

from __future__ import annotations

import time
from dataclasses import replace

import pytest

from wingsuit import capture
from wingsuit.inputs import ALT, CTRL, SHIFT
from wingsuit.win32 import Rect


@pytest.fixture
def studio(desk):
    w = desk.window("Reel - Studio", "studio.exe", Rect(0, 0, 1920, 1080))
    desk.add(w, "slider", "Level", rect=Rect(100, 100, 200, 20))
    desk.add(w, "button", "Render", rect=Rect(100, 200, 100, 20))
    return w


def test_a_drag_goes_by_so_many_pixels_from_a_control(rig, desk, studio):
    reply = rig("drag", "Level", "--by", "-40,0", "--hold", "shift", "--seconds", "0.5")
    assert reply.ok and "Dragged Level by -40,0." in reply.text
    assert desk.did("drag") == [("drag", (200, 110), (160, 110))]
    assert rig.hands.how == {"via": [], "hold": [SHIFT], "button": "left", "seconds": 0.5}


def test_by_is_in_the_pixels_of_the_picture_when_the_start_is(rig, desk, studio):
    rig("look", "--picture")  # 1920 wide on the screen, 1568 in the picture
    assert rig("drag", "784,441", "--by", "100,0").ok
    (_, start, end), = desk.did("drag")
    assert end[0] - start[0] == round(100 * 1920 / 1568) and end[1] == start[1]


def test_a_drag_passes_the_points_on_the_way(rig, desk, studio):
    rig("look", "--picture")
    assert rig("drag", "Level", "Render", "--via", "10,10", "20,20", "--middle").ok
    assert len(rig.hands.how["via"]) == 2 and rig.hands.how["button"] == "middle"


@pytest.mark.parametrize("wrong", [["Level"], ["Level", "Render", "--by", "1,1"], ["Level", "--by", "far"],
                                   ["Level", "--by", "9000,0"]])
def test_a_drag_without_a_clear_end_is_refused(rig, desk, studio, wrong):
    assert not rig("drag", *wrong).ok
    assert not desk.log


def test_a_drag_that_must_be_confirmed_names_its_end(rig, desk, studio):
    rig("drag", "Level", "--by", "40,0", "--confirm", "Make it louder")
    assert rig.stage.asked[0][0] == "Drag Level to 40,0 further?"


def test_the_wheel_takes_modifiers(rig, desk, studio):
    assert "with ctrl held" in rig("scroll", "up", "3", "--hold", "ctrl").text
    assert desk.did("scroll") == [("scroll", 3, False)] and rig.hands.how == {"hold": [CTRL]}
    rig("scroll", "down", "--hold", "alt")
    assert rig.hands.how == {"hold": [ALT]}


def test_a_key_stays_down_for_a_time_but_not_for_ever(rig, desk, studio):
    assert "for 2 seconds" in rig("key", "l", "--seconds", "2").text
    assert rig.hands.how == {"seconds": 2.0}
    for much in (["l", "--seconds", "900"], ["l", "--seconds", "10", "--times", "4"], ["l", "l", "l", "--seconds", "11"]):
        reply = rig("key", *much)
        assert not reply.ok and "None was pressed" in reply.text
    assert len(desk.did("key")) == 1


@pytest.mark.parametrize("goes_on", [True, False])
def test_a_key_that_was_cut_short_is_not_pressed_again(rig, desk, studio, goes_on):
    """The person took the mouse while it was held: pressing it again would scrub or play twice."""
    rig.engine.settings["idle_resume"] = goes_on
    pressed = []

    def press(chord, ready=None, seconds=0.0):
        ready()
        pressed.append(chord)
        rig.hands.down_at = time.perf_counter() - 9
        rig.watcher.touch()
        rig.engine.gate()

    rig.hands.press = press
    reply = rig("key", "right", "--seconds", "10")
    assert pressed == ["right"] and not reply.ok
    assert "Held right for about 9.0 of 10 seconds" in reply.text


def test_a_drag_by_pixels_does_not_drop_into_another_app(rig, desk):
    chat = desk.window("Chat", "chat.exe", Rect(900, 0, 600, 800))
    files = desk.window("Files", "files.exe", Rect(0, 0, 800, 800))
    desk.add(files, "item", "Report", rect=Rect(100, 300, 100, 20))
    desk.add(files, "text", "Files", rect=Rect(100, 5, 100, 20))
    reply = rig("drag", "Report", "--by", "900,0")
    assert not reply.ok and "Chat" in reply.text and not desk.did("drag")
    assert rig("drag", "Report", "--by", "300,0").ok
    assert rig("drag", "Files", "--by", "900,0").ok  # by its title bar the window itself may go anywhere
    assert chat.hwnd


def test_three_clicks_select_a_paragraph(rig, desk, studio):
    rig("click", "Render", "--triple")
    assert desk.did("click") == [("click", "Render", "left", 3)]
    assert not rig("click", "Render", "--triple", "--quiet").ok


# ---- waiting by eye --------------------------------------------------------------------------------------------------------
@pytest.fixture
def eye(monkeypatch):
    asked, answer = [], [True]
    monkeypatch.setattr("wingsuit.engine.WAIT_S", 110)

    def watch(rect, timeout, quiet, meanwhile, hidden):
        asked.append((rect, timeout, quiet))
        meanwhile()
        return None if hidden() else answer[0]

    monkeypatch.setattr(capture, "watch", watch)
    return asked, answer


def test_waiting_for_rest_does_not_claim_that_something_is_finished(rig, desk, studio, eye):
    text = rig("wait", "--still", "3").text
    assert "has changed for 3 seconds" in text and "does not say that it is finished" in text
    assert [(rect, round(limit), quiet) for rect, limit, quiet in eye[0]] == [(studio.rect, 110, 3.0)]


def test_rest_is_given_the_time_that_it_needs(rig, desk, studio, eye):
    rig("wait", "5", "--still", "5")
    assert eye[0][0][1] == 6
    reply = rig("wait", "--still", "200")
    assert not reply.ok and "cannot see 200 seconds of rest" in reply.text and len(eye[0]) == 1


def test_watching_ends_when_the_person_stops_sharing(rig, desk, studio, monkeypatch):
    def watch(rect, timeout, quiet, meanwhile, hidden):
        rig.engine.settings["scope"] = "none"
        meanwhile()
        return True

    monkeypatch.setattr(capture, "watch", watch)
    reply = rig("wait", "--change")
    assert not reply.ok and "Something changed" not in reply.text


def test_waiting_for_a_change_in_a_part(rig, desk, studio, eye):
    assert "Something changed in that part." in rig("wait", "20", "--change", "--in", "Render").text
    assert eye[0] == [(Rect(100, 200, 100, 20), 20, 0.0)]
    rig("look", "--picture")
    assert rig("wait", "--still", "--in", "0,0,784,441").ok
    assert eye[0][-1][0] == Rect(0, 0, 960, 540)


@pytest.mark.parametrize("how", [["--still", "1"], ["--change"], ["--change", "--in", "N"]])
@pytest.mark.parametrize("over", [True, False])
def test_nothing_is_said_of_a_window_with_another_one_over_it(rig, desk, studio, eye, how, over):
    desk.add(studio, "button", "Play", rect=Rect(300, 300, 60, 20))
    n = next(line.split()[0] for line in rig("look").text.splitlines() if '"Play"' in line)
    rig.watcher.touch()
    desk.window("News", "browser.exe", Rect(0, 0, 1600, 900) if over else Rect(studio.rect.right - 4, 0, 300, 900))
    reply = rig("wait", *[n if part == "N" else part for part in how])
    assert eye[0][0][0] == (Rect(300, 300, 60, 20) if "--in" in how else studio.rect)  # not of the window they went to
    assert reply.ok is not over and ("lay over" in reply.text) is over


def test_a_window_that_moves_or_closes_ends_the_watching(rig, desk, studio, monkeypatch):
    for change, says in ((lambda: replace(studio, rect=studio.rect._replace(x=60)), "moved"), (lambda: None, "has closed")):
        def watch(rect, timeout, quiet, meanwhile, hidden, change=change):
            desk.stack[:] = [w for w in [change()] if w]
            meanwhile()

        monkeypatch.setattr(capture, "watch", watch)
        desk.stack[:] = [studio]
        reply = rig("wait", "--change")
        assert not reply.ok and says in reply.text


def test_a_dialog_that_is_only_hidden_has_closed(rig, desk, studio, monkeypatch):
    def watch(rect, timeout, quiet, meanwhile, hidden):
        desk.hidden.add(studio.hwnd)
        meanwhile()

    monkeypatch.setattr(capture, "watch", watch)
    assert "has closed" in rig("wait", "--change").text


def test_the_window_that_people_see_is_watched_and_not_its_invisible_owner(rig, desk, studio, eye):
    owner = desk.window("App", "studio.exe", Rect(960, 540, 0, 0))
    desk.hidden.add(owner.hwnd)
    desk.owners[studio.hwnd] = owner.hwnd
    desk.raise_(studio.hwnd)
    rig("look")
    rig.watcher.touch()
    desk.window("News", "browser.exe", Rect(0, 0, 300, 300))
    rig("wait", "--change")
    assert eye[0][0][0] == studio.rect


def test_a_point_is_no_part_of_a_window(rig, desk, studio, eye):
    rig("look", "--picture")
    reply = rig("wait", "--change", "--in", "300,200")
    assert not reply.ok and "not a single point" in reply.text and not eye[0]


def test_a_wait_that_ends_without_it_is_a_failure_in_a_batch(rig, desk, studio, eye):
    eye[1][0] = False
    reply = rig("do", 'wait 5 --still\nclick "Render"')
    assert not reply.ok and "still changes after 5 seconds" in reply.text
    assert not desk.did("click")


def test_private_windows_are_not_even_watched(rig, desk, studio, eye):
    desk.window("Bitwarden", "Bitwarden.exe")
    assert not rig("wait", "--change").ok
    assert not eye[0]


def test_the_title_of_the_window_can_be_waited_for(rig, desk, studio):
    assert '"Reel" is there already.' in rig("wait", "--for", "Reel").text
