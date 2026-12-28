"""What an app only draws: found by its text, pressed, waited for, and hidden like everything else."""

from __future__ import annotations

import threading

import pytest

from wingsuit import sight
from wingsuit.ocr import Label, Unread
from wingsuit.uia import Control
from wingsuit.win32 import Rect


@pytest.fixture
def studio(desk):
    """A video editor, which tells Windows about none of its controls."""
    w = desk.window("Reel - Studio", "studio.exe", Rect(0, 0, 1600, 900))
    desk.drawn = [(w.hwnd, "Edit", Rect(600, 860, 40, 16)), (w.hwnd, "Deliver", Rect(800, 860, 60, 16)),
                  (w.hwnd, "Add to Render Queue", Rect(200, 700, 160, 16))]
    return w


def move(desk, text, rect):
    desk.drawn = [(h, t, rect if t == text else r) for h, t, r in desk.drawn]


def test_an_app_without_controls_is_listed_by_what_it_draws(rig, desk, studio):
    text = rig("look").text
    assert '1 drawn "Edit"' in text and '3 drawn "Add to Render Queue"' in text


def test_drawn_text_is_clicked_by_its_name(rig, desk, studio):
    clicks = []
    rig.hands.click = lambda x, y, *a, ready, **k: (ready(), clicks.append((x, y)))
    assert rig("click", "Deliver").text.startswith('Clicked "Deliver".')
    assert clicks == [(830, 868)]


def test_what_moved_is_not_pressed_where_it_was(rig, desk, studio):
    clicks, looked = [], []

    def click(x, y, *a, ready, **k):
        if not looked:
            looked.append(True)
            move(desk, "Deliver", Rect(1000, 860, 60, 16))
        ready()
        clicks.append((x, y))

    rig.hands.click = click
    assert rig("click", "Deliver").ok and clicks == [(1030, 868)]


def test_a_number_follows_its_text(rig, desk, studio):
    rig("look")
    move(desk, "Deliver", Rect(1000, 860, 60, 16))
    clicks = []
    rig.hands.click = lambda x, y, *a, ready, **k: (ready(), clicks.append((x, y)))
    assert rig("click", "2").ok and clicks == [(1030, 868)]


def test_a_misread_letter_does_not_stop_a_press(rig, desk, studio):
    rig("look")
    desk.drawn[1] = (studio.hwnd, "De1iver", desk.drawn[1][2])
    assert rig("click", "2").ok


def test_an_app_that_says_what_it_has_is_not_read(rig, desk):
    w = desk.window("Letter - Editor", "editor.exe", Rect(0, 0, 1600, 900))
    for n in range(6):
        desk.add(w, "button", f"Button {n}", rect=Rect(100, 100 + 40 * n, 100, 24))
    desk.drawn = [(w.hwnd, "Canvas text", Rect(700, 500, 100, 16)), (w.hwnd, "Button 1", Rect(120, 144, 60, 16))]
    assert "drawn" not in rig("look").text and rig.eyes.reads == 0
    assert 'drawn "Canvas text"' in rig("find", "canvas").text  # only when it is asked for by name
    text = rig("look", "--text").text
    assert 'drawn "Canvas text"' in text and 'drawn "Button 1"' not in text  # and nothing twice
    assert 'drawn "Canvas text"' in rig("look").text  # and from then on in this window


def test_a_small_question_is_not_read(rig, desk):
    w = desk.window("Sure?", "editor.exe", Rect(500, 400, 400, 200))
    desk.add(w, "button", "Yes", rect=Rect(700, 550, 80, 24))
    rig("look")
    assert rig.eyes.reads == 0


def test_the_same_pixels_are_read_once(rig, desk, studio):
    rig("look")
    rig("look")
    assert rig.eyes.reads == 1


def test_a_real_control_goes_before_text_that_is_drawn(rig, desk, studio):
    desk.add(studio, "button", "Deliver", rect=Rect(20, 200, 80, 24))
    rig("click", "Deliver")
    assert desk.did("click") == [("click", "Deliver", "left", 1)]


def test_drawn_text_can_be_waited_for(rig, desk, studio):
    desk.drawn.append((studio.hwnd, "Render completed in 00:12", Rect(300, 600, 200, 16)))
    assert rig("wait", "5", "--for", "render completed").ok


@pytest.mark.parametrize("target", ["Delete", "830,868"])
def test_a_drawn_button_that_deletes_is_asked_about(rig, desk, studio, target):
    desk.drawn[1] = (studio.hwnd, "Delete", Rect(813, 860, 60, 16))
    rig("look", "--picture")
    if "," in target:
        target = f"{round(843 * 1568 / 1600)},{round(868 * 1568 / 1600)}"
    rig.stage.answers = ["no"]
    reply = rig("click", target)
    assert not reply.ok and 'Click "Delete"?' in rig.stage.asked[0][0]
    assert not desk.did("click")


def test_a_click_on_a_point_says_what_is_there(rig, desk, studio):
    rig("look", "--picture")
    reply = rig("click", f"{round(830 * 1568 / 1600)},{round(868 * 1568 / 1600)}")
    assert 'where it says "Deliver"' in reply.text


def test_a_question_is_found_among_much_other_text(rig, desk, studio):
    desk.drawn += [(studio.hwnd, f"Clip {n}", Rect(20 + 300 * (n % 5), 60 + 40 * (n // 5), 60, 16)) for n in range(30)]
    desk.drawn += [(studio.hwnd, "Permanently delete 12 clips?", Rect(500, 500, 220, 16)),
                   (studio.hwnd, "Yes", Rect(560, 560, 30, 16))]
    rig("look")
    rig.stage.answers = ["no"]
    assert rig("click", "Yes").reason == "declined" and not desk.did("click")


def test_one_of_several_alike_is_not_replaced_by_another(rig, desk, studio):
    desk.drawn += [(studio.hwnd, "Mute", Rect(20, 200, 40, 16)), (studio.hwnd, "Mute", Rect(20, 300, 40, 16))]
    n = next(line.split()[0] for line in rig("look").text.splitlines() if '"Mute"' in line)
    desk.drawn = [d for d in desk.drawn if d[2].y != 200]
    reply = rig("click", n)
    assert not reply.ok and "cannot be found again" in reply.text and not desk.log


def test_drawn_text_is_not_gone_because_nobody_looked(rig, desk):
    w = desk.window("Tool", "tool.exe", Rect(0, 0, 1600, 900))
    for n in range(9):
        desk.add(w, "button", f"Button {n}", rect=Rect(100, 100 + 40 * n, 100, 24))
    desk.drawn = [(w.hwnd, "Rendering", Rect(700, 500, 100, 16))]
    reply = rig("wait", "0.6", "--gone", "Rendering")
    assert not reply.ok and "still there" in reply.text and rig.eyes.reads == 1


def test_drawn_text_that_goes_is_noticed(rig, desk, studio):
    desk.drawn.append((studio.hwnd, "Rendering", Rect(700, 500, 100, 16)))
    threading.Timer(0.4, desk.drawn.pop).start()
    assert '"Rendering" is gone.' in rig("wait", "4", "--gone", "Rendering").text


def test_waiting_does_not_read_the_picture_all_the_time(rig, desk, studio):
    desk.shots.clear()
    assert not rig("wait", "0.7", "--for", "Completed").ok
    assert len(desk.shots) == 2  # when it begins, and once more before it says that the text did not come


@pytest.fixture
def tool(desk):
    """An app that names its buttons, and draws the rest."""
    w = desk.window("Tool", "tool.exe", Rect(0, 0, 1600, 900))
    for n in range(9):
        desk.add(w, "button", f"Button {n}", rect=Rect(100, 100 + 40 * n, 100, 24))
    desk.drawn = [(w.hwnd, "Rendering", Rect(700, 500, 100, 16))]
    return w


def failing(rig, monkeypatch, larger_than=0):
    read = rig.eyes.read

    def fail(image, timeout=4.0):
        if image.size[0] > larger_than:
            raise Unread("late")
        return read(image)

    monkeypatch.setattr(rig.eyes, "read", fail)


def test_what_could_not_be_read_is_not_gone(rig, desk, tool, monkeypatch):
    failing(rig, monkeypatch)
    reply = rig("wait", "0.4", "--gone", "Rendering")
    assert not reply.ok and "not known" in reply.text


def test_what_the_app_itself_said_can_be_gone_without_a_picture(rig, desk, tool, monkeypatch):
    busy = desk.add(tool, "text", "Exporting", rect=Rect(700, 700, 100, 16))
    failing(rig, monkeypatch)
    threading.Timer(0.3, desk.remove, [busy]).start()
    assert '"Exporting" is gone.' in rig("wait", "4", "--gone", "Exporting").text


def test_what_may_not_be_read_any_more_is_not_gone(rig, desk, tool):
    threading.Timer(0.3, lambda: rig.engine.settings.update(scope="controls")).start()
    reply = rig("wait", "3", "--gone", "Rendering")
    assert not reply.ok and "not known" in reply.text


def test_text_that_came_after_the_last_reading_is_still_found(rig, desk, tool):
    threading.Timer(0.3, lambda: desk.drawn.append((tool.hwnd, "Completed", Rect(700, 600, 100, 16)))).start()
    assert rig("wait", "0.6", "--for", "Completed").ok


@pytest.mark.parametrize("known", [True, False])
def test_a_yes_to_a_question_that_cannot_be_read_is_asked_about(rig, desk, studio, monkeypatch, known):
    desk.drawn = [(studio.hwnd, "Yes", Rect(560, 560, 30, 16))]
    if known:
        desk.drawn.append((studio.hwnd, "Permanently delete 12 clips?", Rect(500, 500, 220, 16)))
    n = next(line.split()[0] for line in rig("look").text.splitlines() if '"Yes"' in line)
    failing(rig, monkeypatch, larger_than=400)
    rig.stage.answers = ["no"]
    assert rig("click", n).reason == "declined" and not desk.did("click")


def table(rig, desk, studio, names, button=400, extra=list):
    """A list with a drawn `Remove` in each row. A click takes that row away, and the others move up."""
    rows, removed = list(names), []

    def draw():
        desk.drawn = [d for n, row in enumerate(rows) for d in (
            (studio.hwnd, row, Rect(100, 200 + 40 * n, 90, 16)),
            (studio.hwnd, "Remove", Rect(button, 200 + 40 * n, 60, 16))) if d[1]] + [
                (studio.hwnd, text, rect) for text, rect in extra()]

    def click(x, y, *a, ready, **k):
        ready()
        removed.append(rows.pop((y - 200) // 40))
        draw()

    rig.hands.click = click
    draw()
    return removed, draw


def numbers_of(rig, name):
    return [line.split()[0] for line in rig("look").text.splitlines() if f'"{name}"' in line]


@pytest.mark.parametrize("button", [400, 900])
@pytest.mark.parametrize("names", [
    ["Intro.mov", "Interview.mov", "Credits.mov", "Bloopers.mov"], ["Camera A", "Camera B", "Camera C", "Camera D"],
    ["IMG_1000.mov", "IMG_1001.mov", "IMG_1010.mov", "IMG_1011.mov"], ["Track 1", "Track 10", "Track 11", "Track 101"],
    ["01:00:10:00", "01:00:20:00", "01:00:30:00", "01:00:40:00"]])
def test_a_number_goes_along_with_its_row(rig, desk, studio, names, button):
    removed, _ = table(rig, desk, studio, names, button)
    n = numbers_of(rig, "Remove")
    reply = rig("do", f"click {n[0]}\nclick {n[2]}")
    assert reply.ok and removed == [names[0], names[2]]
    assert rig("click", n[1]).ok and removed[2] == names[1]  # also in a command of its own, after the list has changed
    reply = rig("click", n[1])
    assert not reply.ok and "cannot be found again" in reply.text and len(removed) == 3


def test_rows_that_say_nothing_are_not_told_apart_after_another_step(rig, desk, studio):
    removed, _ = table(rig, desk, studio, ["", "", ""])
    n = numbers_of(rig, "Remove")
    reply = rig("do", f"click {n[0]}\nclick {n[1]}")
    assert len(removed) == 1 and not reply.ok and "nothing around them tells them apart" in reply.text


@pytest.mark.parametrize("alone", [True, False])
def test_a_clock_in_the_row_does_not_keep_a_button_from_being_used(rig, desk, studio, alone):
    tick = [0]

    def clock():
        tick[0] += 1
        return [(f"00:00:{tick[0]:02d}:00", Rect(550, 200 if alone else 240, 80, 16)), (f"{tick[0]} %", Rect(700, 200, 40, 16))]

    removed, draw = table(rig, desk, studio, ["Intro.mov", "Interview.mov"], extra=clock)
    n = numbers_of(rig, "Remove")
    draw()
    assert rig("click", n[1]).ok and removed == ["Interview.mov"]


def test_two_alike_in_the_same_row_as_a_clock(rig, desk, studio):
    def draw(second):
        desk.drawn = [(studio.hwnd, "Solo", Rect(200, 600, 40, 16)), (studio.hwnd, "Solo", Rect(400, 600, 40, 16)),
                      (studio.hwnd, f"00:00:{second:02d}:00", Rect(300, 600, 80, 16))]

    draw(1)
    n = numbers_of(rig, "Solo")
    draw(2)
    assert rig("click", n[1]).ok and desk.mouse == (420, 608)


def test_a_small_picture_that_is_read_differently_is_no_reason_to_refuse(rig, desk, studio, monkeypatch):
    removed, _ = table(rig, desk, studio, ["Intro.mov", "Interview.mov"], 900)
    n = numbers_of(rig, "Remove")
    read = rig.eyes.read
    monkeypatch.setattr(rig.eyes, "read", lambda image, timeout=4.0: [
        Label(label.text.replace("v", "y"), label.rect) if image.size[1] < 100 else label for label in read(image)])
    assert rig("click", n[1]).ok and removed == ["Interview.mov"]


def two_lines(studio, names, top=200, gap=48):
    """A list where the button is beside two lines of text, and level with neither."""
    return [(studio.hwnd, text, rect) for n, name in enumerate(names) for text, rect in (
        (name, Rect(100, top + gap * n - 10, 90, 12)), (f"from {name}", Rect(100, top + gap * n + 10, 120, 12)),
        ("Delete", Rect(600, top + gap * n, 50, 12)))]


def test_a_row_of_two_lines_is_followed_when_the_list_scrolls(rig, desk, studio):
    desk.drawn = two_lines(studio, ["alice", "bob", "carol"])
    n = numbers_of(rig, "Delete")
    desk.drawn = two_lines(studio, ["bob", "carol", "dave"])
    assert rig("click", n[1]).ok and desk.mouse == (625, 206)
    reply = rig("click", n[0])  # that is alice's
    assert not reply.ok and "cannot be found again" in reply.text


def test_the_one_that_is_left_over_is_not_pressed_for_the_one_that_is_gone(rig, desk, studio):
    desk.drawn = two_lines(studio, ["alice", "bob"])
    n = numbers_of(rig, "Delete")[0]
    desk.drawn = two_lines(studio, ["bob"], top=248)
    assert not rig("click", n).ok and not desk.did("click")


def test_the_only_one_is_known_by_its_row_when_another_comes(rig, desk, studio):
    desk.drawn = two_lines(studio, ["report.pdf"])
    n = numbers_of(rig, "Delete")[0]
    desk.drawn = two_lines(studio, ["taxes.xlsx", "report.pdf"])
    assert rig("click", n).ok and desk.mouse == (625, 254)


def test_the_only_one_is_used_whatever_its_row_says_now(rig, desk, studio):
    desk.drawn = [(studio.hwnd, "frame 1041", Rect(400, 500, 90, 12)), (studio.hwnd, "Cancel", Rect(600, 500, 50, 12))]
    n = numbers_of(rig, "Cancel")[0]
    desk.drawn[0] = (studio.hwnd, "frame 1042", Rect(400, 500, 90, 12))
    assert rig("click", n).ok and desk.mouse == (625, 506)


@pytest.mark.parametrize("names", [["-100.00", "+100.00", "10000", "55"], ["1.50", "15.0", "150", "7"]])
def test_signs_tell_rows_apart(rig, desk, studio, names):
    desk.drawn = two_lines(studio, names[:3], gap=30)
    n = numbers_of(rig, "Delete")
    desk.drawn = two_lines(studio, names[1:], gap=30)
    assert not rig("click", n[0]).ok
    assert rig("click", n[1]).ok and desk.mouse == (625, 206)


def test_the_buttons_of_a_mixer_belong_to_the_name_above_them(rig, desk, studio):
    def strips(names):
        return [(studio.hwnd, text, rect) for n, name in enumerate(names) for text, rect in (
            (name, Rect(300 + 80 * n, 600, 60, 12)), ("Mute", Rect(310 + 80 * n, 640, 40, 12)),
            ("Solo", Rect(310 + 80 * n, 660, 40, 12)))]

    desk.drawn = strips(["Dialogue", "Music", "Effects", "Foley"])
    n = numbers_of(rig, "Mute")
    desk.drawn = strips(["Music", "Effects", "Foley"])  # the first was hidden
    assert rig("do", f"click {n[2]}\nclick {n[1]}").ok
    assert [c[1] for c in desk.did("click")] == [(410, 646), (330, 646)]


@pytest.mark.parametrize(("asked", "there"), [("+10", "-10"), ("1.5x", "15x"), ("C#", "C")])
def test_a_sign_is_part_of_a_name(rig, desk, studio, asked, there):
    desk.drawn = [(studio.hwnd, there, Rect(600, 500, 50, 12))]
    assert not rig("click", asked).ok and not desk.did("click")
    desk.drawn.append((studio.hwnd, asked, Rect(700, 500, 50, 12)))
    assert rig("click", asked).ok and desk.mouse == (725, 506)


def test_another_name_in_the_same_place_is_not_taken_for_a_misreading(rig, desk, studio):
    desk.drawn.append((studio.hwnd, "Camera A", Rect(700, 500, 70, 16)))
    n = numbers_of(rig, "Camera A")[0]
    desk.drawn[-1] = (studio.hwnd, "Camera B", Rect(700, 500, 70, 16))
    reply = rig("click", n)
    assert not reply.ok and "cannot be found again" in reply.text and not desk.did("click")


# ---- waiting while the person does something else ----------------------------------------------------------------------------
@pytest.mark.parametrize("app_says", [True, False])
def test_a_render_is_not_over_because_the_person_went_elsewhere(rig, desk, studio, app_says):
    busy = desk.add(studio, "text", "Rendering", rect=Rect(700, 500, 100, 16)) if app_says else None
    if not app_says:
        desk.drawn.append((studio.hwnd, "Rendering", Rect(700, 500, 100, 16)))
    rig("look")

    def leave():
        rig.watcher.touch()
        desk.window("News", "browser.exe", Rect(0, 0, 1600, 900))

    threading.Timer(0.3, leave).start()
    reply = rig("wait", "1", "--gone", "Rendering")
    assert not reply.ok
    if app_says:  # its list can be read behind another window as well
        threading.Timer(0.3, desk.remove, [busy]).start()
        assert '"Rendering" is gone.' in rig("wait", "3", "--gone", "Rendering").text


def test_what_comes_behind_the_window_that_the_person_is_in_is_found(rig, desk, studio):
    rig("look")
    rig.watcher.touch()
    desk.window("News", "browser.exe", Rect(900, 0, 700, 900))
    threading.Timer(0.3, lambda: desk.drawn.append((studio.hwnd, "Completed", Rect(300, 500, 100, 16)))).start()
    assert '"Completed" is there.' in rig("wait", "4", "--for", "Completed").text


def test_a_number_does_not_go_over_to_a_dialog(rig, desk, studio):
    desk.drawn.append((studio.hwnd, "Apply", Rect(600, 500, 60, 16)))
    n = numbers_of(rig, "Apply")[0]
    dialog = desk.window("Overwrite project?", "studio.exe", Rect(400, 300, 600, 400), pid=studio.pid, owner=studio.hwnd)
    desk.drawn[-1] = (dialog.hwnd, "Apply", Rect(850, 640, 60, 16))
    reply = rig("click", n)
    assert not reply.ok and not desk.did("click")


@pytest.mark.parametrize("app_says", [True, False])
@pytest.mark.parametrize("place", [Rect(100, 100, 300, 200), Rect(600, 450, 400, 200)])
def test_a_dialog_of_the_app_does_not_end_the_wait_for_what_it_draws(rig, desk, tool, app_says, place, monkeypatch):
    monkeypatch.setattr("wingsuit.engine.APPEARS_S", 0.4)
    if app_says:
        desk.drawn.clear()
        desk.add(tool, "text", "Rendering", rect=Rect(700, 500, 100, 16))

    def notice():
        w = desk.window("Autosave", "tool.exe", place, pid=tool.pid, owner=tool.hwnd)
        desk.add(w, "button", "OK", rect=Rect(place.x + 20, place.y + 150, 80, 24))

    threading.Timer(0.3, notice).start()
    reply = rig("wait", "2.5", "--gone", "Rendering")
    covered = not app_says and place.x == 600
    assert not reply.ok and ("not known" in reply.text) is covered


def test_a_word_that_was_read_a_little_differently_is_quoted(rig, desk, studio):
    desk.drawn.append((studio.hwnd, "Renderer", Rect(700, 500, 90, 16)))
    assert '"Rendered" is there already (read as "Renderer").' in rig("wait", "1", "--for", "Rendered").text
    desk.drawn[-1] = (studio.hwnd, "Rendered 12 clips", Rect(700, 500, 90, 16))
    assert "read as" not in rig("wait", "1", "--for", "Rendered").text


def test_a_small_window_on_top_elsewhere_does_not_matter(rig, desk, studio):
    desk.drawn.append((studio.hwnd, "Rendering", Rect(300, 500, 100, 16)))
    rig("look")
    desk.stack.insert(0, desk.stack.pop(desk.stack.index(desk.window("Player", "player.exe", Rect(1300, 600, 200, 150)))))
    desk.raise_(studio.hwnd)
    threading.Timer(0.3, desk.drawn.pop).start()
    assert '"Rendering" is gone.' in rig("wait", "4", "--gone", "Rendering").text


def test_a_name_is_found_when_a_letter_was_misread(rig, desk, studio):
    desk.drawn.append((studio.hwnd, "0K", Rect(700, 500, 30, 16)))
    desk.drawn.append((studio.hwnd, "Fi1e name", Rect(100, 500, 80, 16)))
    assert rig("click", "OK").ok
    text = rig("type", "final", "--into", "File name").text
    assert "whether a field took them is not known" in text


# ---- privacy -------------------------------------------------------------------------------------------------------------
def test_nothing_is_read_from_pixels_without_leave_for_pictures(rig, desk, studio):
    rig("look")
    rig.engine.settings["scope"] = "controls"
    rig.engine.changed() if hasattr(rig.engine, "changed") else None
    desk.shots.clear()
    assert "drawn" not in rig("look").text
    assert not rig("click", "Deliver").ok
    assert not rig("look", "--text").ok
    assert not desk.shots and not desk.did("click")


def test_what_another_window_or_a_password_field_shows_is_not_read_out(rig, desk, studio):
    desk.add(studio, "field", "Key", password=True, rect=Rect(195, 695, 200, 30))  # the text lies in it
    text = rig("look").text
    assert "Render Queue" not in text and "Deliver" in text


@pytest.mark.parametrize("command", [["look"], ["click", "Deliver"]])
def test_what_was_read_is_dropped_when_the_person_stops_sharing_meanwhile(rig, desk, studio, command):
    read = rig.eyes.read

    def slowly(image, timeout=4.0):
        labels = read(image)
        rig.engine.settings["scope"] = "controls"
        rig.engine.settings_changed()
        return labels

    rig.eyes.read = slowly
    text = rig(*command).text
    assert "drawn" not in text and "Render Queue" not in text and not desk.log


def test_a_private_window_is_never_read(rig, desk, studio):
    desk.window("Bitwarden", "Bitwarden.exe")
    assert not rig("look").ok and not desk.shots


@pytest.mark.parametrize("buttons", [0, 2])
def test_a_small_message_that_names_nothing_is_read(rig, desk, buttons):
    w = desk.window("Error", "tool.exe", Rect(600, 400, 420, 180))
    for n in range(buttons):
        desk.add(w, "button", ("Yes", "No")[n], rect=Rect(700 + 90 * n, 530, 80, 24))
    desk.drawn = [(w.hwnd, "The file could not be opened.", Rect(640, 460, 220, 16))]
    assert ("could not be opened" in rig("look").text) is not buttons


def test_without_a_recogniser_everything_else_goes_on(rig, desk, studio):
    rig.eyes.missing = "Windows has no text recogniser."
    assert "publishes no controls" in rig("look").text
    reply = rig("look", "--text")
    assert not reply.ok and "look --picture" in reply.text


# ---- without a desktop ---------------------------------------------------------------------------------------------------
def label(text, x=0, y=0, w=80, h=16):
    return Label(text, Rect(x, y, w, h))


@pytest.mark.parametrize(("a", "b"), [("Deliver", "deliver "), ("Add to Render Queue", "Add to Render Oueue"),
                                      ("Deliver", "De1iver"), ("Track 1", "Track l"), ("No", "no.")])
def test_readings_of_the_same_text(a, b):
    assert sight.alike(a, b) and sight.alike(b, a)


@pytest.mark.parametrize(("a", "b"), [("On", "Off"), ("Undo", "Redo"), ("Track 1", "Track 21"), ("Layer1", "Layer2"),
                                      ("Mute", "Unmute"), ("Select all", "Deselect all"), ("Enable", "Disable"),
                                      ("01:00:12:05", "01:00:12:06"), ("Import", "Export"),
                                      ("Camera A", "Camera B"), ("Track 1", "Track 10"), ("Node", "Mode"),
                                      ("Clip 1001", "Clip 1011")])
def test_readings_of_another_text(a, b):
    assert not sight.alike(a, b) and not sight.alike(b, a)


def test_the_same_text_twice_has_two_numbers():
    found = sight.controls([label("Video 1", 0, 0), label("Video 1", 0, 100), label("•"), label("Mute")],
                           Rect(50, 60, 500, 500), 7)
    assert [c.name for c in found] == ["Video 1", "Video 1", "Mute"] and len({c.key for c in found}) == 3
    assert found[1].rect == Rect(50, 160, 80, 16)


def test_what_a_control_says_already_is_left_out():
    known = [Control((1,), "button", "Save as…", Rect(0, 0, 100, 24), 7)]
    found = sight.controls([label("Save as", 10, 4), label("Save as", 300, 300)], Rect(0, 0, 500, 500), 7, known)
    assert [c.rect.x for c in found] == [300]
