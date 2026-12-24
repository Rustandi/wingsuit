"""What the model's commands do, and what they refuse."""

from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import replace

import pytest

from wingsuit import capture, engine, observe, win32
from wingsuit.inputs import ENTER, SHIFT
from wingsuit.win32 import Rect


@pytest.fixture
def form(desk):
    w = desk.window("Letter - Editor", "editor.exe")
    for role, name in (("text", "Name"), ("field", "Name"), ("button", "Save"), ("button", "Save as…"),
                       ("button", "Send"), ("text", "Ready")):
        desk.add(w, role, name)
    return w


def named(desk, w, name, role="button"):
    return next(c for c in desk.controls[w.hwnd] if c.name == name and c.role == role)


# ---- seeing --------------------------------------------------------------------------------------------------------------
def test_look_numbers_the_controls_and_keeps_the_numbers(rig, desk, form):
    assert '2 field "Name"' in rig("look").text
    desk.controls[form.hwnd].insert(0, desk.add(form, "button", "New"))
    desk.controls[form.hwnd].pop()
    text = rig("look").text
    assert '2 field "Name"' in text
    assert '7 button "New"' in text


def test_a_number_is_never_given_to_something_else(rig, desk, form):
    rig("look")
    desk.remove(named(desk, form, "Ready", "text"))
    desk.add(form, "button", "Close")
    assert '7 button "Close"' in rig("look").text
    assert "no longer there" in rig("click", "6").text


def test_an_action_answers_with_only_what_changed(rig, desk, form):
    rig("look")
    ready = named(desk, form, "Ready", "text")

    def saved():
        desk.remove(ready)
        desk.add(form, "text", "Saved")

    desk.on_click["Save"] = saved
    reply = rig("click", "Save")
    assert reply.ok
    assert reply.text.splitlines() == ['Clicked "Save".', 'Window "Letter - Editor" (editor.exe), what changed:',
                                       '+ 7 text "Saved"', "gone: 6"]
    assert "no control changed" in rig("click", "4").text


def test_each_conversation_has_its_own_numbers(rig, desk, form):
    rig("look")
    rig.free()
    assert "There is no 3 in your lists" in rig("click", "3", who="b").text


def test_a_picture_leaves_out_private_windows(rig, desk, form, monkeypatch):
    vault = desk.window("Vault - Bitwarden", "Bitwarden.exe", Rect(700, 100, 300, 300))
    monkeypatch.setattr(win32, "foreground", lambda: form.hwnd)
    assert rig("look", "--picture").picture
    assert desk.pictures[-1]["layers"][-1] == (vault.rect, False)


def test_a_private_window_is_not_read_or_used(rig, desk):
    vault = desk.window("Vault - Bitwarden", "Bitwarden.exe")
    desk.add(vault, "button", "Copy password")
    for command in (["look"], ["read"], ["find", "copy"], ["click", "Copy password"], ["key", "ctrl+c"],
                    ["type", "x"]):
        reply = rig(*command)
        assert not reply.ok, command
        assert "private" in reply.text
        assert "Copy password" not in reply.text or command[0] == "click"
    assert not desk.log


def test_a_click_inside_a_picture_cannot_reach_a_private_window(rig, desk, form):
    desk.window("Vault - Bitwarden", "Bitwarden.exe", Rect(700, 100, 300, 300))
    desk.raise_(form.hwnd)
    rig("look", "--screen")
    desk.stack.remove(form)
    reply = rig("click", "600,200")
    assert not reply.ok
    assert not desk.did("click")


# ---- finding ---------------------------------------------------------------------------------------------------------------
def test_an_exact_name_wins_over_a_longer_one(rig, desk, form):
    assert rig("click", "save").ok
    assert desk.did("click") == [("click", "Save", "left", 1)]


def test_a_name_means_the_thing_to_press_and_not_its_caption(rig, desk, form):
    rig("click", "Name")
    assert desk.focus is named(desk, form, "Name", "field")


def test_something_listed_in_two_windows_is_one_thing(rig, desk, form):
    popup = desk.window("", "editor.exe", Rect(140, 400, 240, 200), pid=form.pid)
    item = desk.add(popup, "item", "Large")
    again = desk.add(form, "item", "Large", rect=item.rect)
    again.key = item.key
    rig.engine.last_front = form.hwnd
    assert rig("look").text.count('item "Large"') == 1


def test_several_fits_are_listed_instead_of_guessed(rig, desk, form):
    desk.add(form, "button", "Save copy")
    desk.remove(named(desk, form, "Save"))
    reply = rig("click", "save")
    assert not reply.ok
    assert re.findall(r"\d+ button \"[^\"]+\"", reply.text) == ['3 button "Save as…"', '6 button "Save copy"']


def test_a_name_that_is_not_there_offers_similar_ones(rig, desk, form):
    assert "Similar: Save" in rig("click", "Sav e").text


def test_something_scrolled_away_is_brought_back_first(rig, desk, form):
    desk.add(form, "item", "Row 30", offscreen=True)
    assert rig("click", "Row 30").ok


def test_a_reused_row_is_noticed(rig, desk, form):
    row = desk.add(form, "item", "Invoice 1")
    rig("look")
    row.name = "Invoice 9"
    reply = rig("click", "7")
    assert 'was "Invoice 1" and is now "Invoice 9"' in reply.text
    assert not desk.did("click")


def test_points_are_pixels_of_the_last_picture(rig, desk):
    big = desk.window("Map", "map.exe", Rect(0, 0, 1920, 1080))
    assert "there is none yet" in rig("click", "10,10").text
    assert rig("look", "--picture").picture.size == (1568, 882)
    rig("click", "784,441")
    (_, where, *_), = desk.did("click")
    assert abs(where[0] - 960) <= 1
    assert abs(where[1] - 540) <= 1
    assert big


def move(desk, w, rect, **more):
    desk.stack[desk.stack.index(desk.find(w.hwnd))] = replace(w, rect=rect, **more)


POINTED = (["click", "300,200"], ["drag", "300,200", "350,220"], ["scroll", "down", "--at", "300,200"],
           ["hover", "300,200"], ["look", "--zoom", "300,200,50,50"])


@pytest.mark.parametrize("command", POINTED)
@pytest.mark.parametrize(("change", "why"), [
    (lambda desk, w: move(desk, w, Rect(100, 100, 700, 600)), "another size"),
    (lambda desk, w: move(desk, w, w.rect, minimized=True), "closed or minimized"),
    (lambda desk, w: move(desk, w, w.rect, pid=9), "closed or minimized"),
    (lambda desk, w: desk.stack.remove(w), "closed or minimized"),
])
def test_an_old_picture_gives_a_reason_and_no_input(rig, desk, form, command, change, why):
    desk.window("Behind", "behind.exe", Rect(0, 0, 1900, 1000))
    desk.raise_(form.hwnd)
    rig("look", "--picture")
    change(desk, form)
    reply = rig(*command)
    assert not reply.ok
    assert why in reply.text
    assert "look --picture" in reply.text
    assert not desk.log
    assert rig.engine.clients["a"].seen is None


def test_a_point_follows_a_window_that_only_moved(rig, desk, form):
    rig("look", "--picture")
    move(desk, form, Rect(400, 150, 800, 600))
    assert rig("hover", "300,200").ok
    assert desk.mouse == (700, 350)


@pytest.mark.parametrize("command", [["click", "800,10"], ["click", "10,600"], ["click", "-1,5"],
                                     ["click", "9" * 400 + ",5"], ["drag", "10,10", "800,10"],
                                     ["drag", "800,10", "10,10"], ["look", "--zoom", "10,10,0,20"],
                                     ["look", "--zoom", "800,10,20,20"], ["look", "--zoom", "10,10,-20,20"]])
def test_what_is_not_in_the_picture_is_refused(rig, desk, form, command):
    rig("look", "--picture")  # 800x600, on a screen that goes on beside it
    before = len(desk.pictures)
    # argparse would take a word that begins with a minus for an option
    words = [f" {word}" if word.startswith("-") and not word.startswith("--") else word for word in command]
    assert not rig(*words).ok
    assert not desk.log
    assert len(desk.pictures) == before
    assert rig("hover", "10,10").ok  # the picture itself is still good


def test_a_zoom_of_a_zoom_still_points_at_the_same_thing(rig, desk, form):
    rig("look", "--picture")
    rig("look", "--zoom", "200,100,400,300")
    rig("look", "--zoom", "100,50,100,100")
    assert desk.pictures[-1]["rect"] == Rect(400, 250, 100, 100)
    move(desk, form, Rect(110, 120, 800, 600))
    rig("hover", "5,5")
    assert desk.mouse == (415, 275)


def test_a_picture_belongs_to_one_conversation(rig, desk, form):
    rig("look", "--picture", who="a")
    seen = rig.engine.clients["a"].seen
    rig.free()
    assert "there is none yet" in rig("click", "10,10", who="b").text
    rig.engine.clients["b"].seen = seen
    assert "another conversation" in rig("click", "10,10", who="b").text
    assert not desk.log


def test_after_scrolling_the_old_picture_is_not_used(rig, desk, form):
    rig("look", "--picture")
    assert rig("scroll", "down", "--at", "300,200").ok
    assert "scrolled" in rig("click", "300,200").text
    assert not desk.did("click")
    rig("look", "--picture")
    assert rig("click", "300,200").ok


def test_scrolling_something_into_view_also_makes_the_picture_old(rig, desk, form):
    desk.add(form, "button", "Far", offscreen=True)
    rig("look", "--picture")
    assert "scrolled" in rig("drag", "300,200", "Far").text  # the start is not where it was in the picture
    assert not desk.log
    assert "scrolled" in rig("click", "300,200").text
    assert not desk.log


def test_an_old_picture_is_forgotten(rig, desk, form, monkeypatch):
    rig("look", "--picture", who="a")
    monkeypatch.setattr(observe, "KEEP_S", -1)
    assert "minutes old" in rig("click", "10,10", who="a").text
    assert rig.engine.clients["a"].seen is None
    assert not desk.log


def test_a_point_on_a_menu_that_has_closed_is_not_clicked(rig, desk, form, monkeypatch):
    monkeypatch.setattr(win32, "foreground", lambda: form.hwnd)  # an open menu does not become the active window
    menu = desk.window("", "editor.exe", Rect(200, 200, 100, 100), pid=form.pid)
    desk.popups.add(menu.hwnd)
    rig("look", "--picture")
    assert rig("hover", "120,120").ok
    desk.stack.remove(menu)
    assert "no longer there" in rig("click", "120,120").text
    assert not desk.did("click")


def test_another_window_at_a_point_of_the_whole_screen(rig, desk, form):
    rig("look", "--screen")
    desk.window("Other", "other.exe", Rect(100, 100, 400, 400))
    assert "Another window" in rig("click", "300,300").text
    assert not desk.log


def test_a_window_that_moves_during_the_picture(rig, desk, form, monkeypatch):
    take = capture.take

    def slow(*args, **more):
        move(desk, form, Rect(300, 100, 800, 600))
        return take(*args, **more)

    monkeypatch.setattr(capture, "take", slow)
    assert rig("look", "--picture").picture
    assert "moved while" in rig("click", "10,10").text
    assert not desk.log


def test_a_window_that_changes_during_the_question(rig, desk, form):
    rig("look", "--picture")

    def ask(review, halted):
        move(desk, form, Rect(100, 100, 500, 600))
        return "yes"

    rig.stage.ask = ask
    assert "another size" in rig("click", "300,200", "--confirm", "Send it").text
    assert not desk.log


def test_a_second_click_in_one_place_is_not_a_double_click(rig, desk, form, monkeypatch):
    monkeypatch.setattr(engine, "DOUBLE_CLICK_S", 0.3)
    rig("click", "Save")
    start = time.monotonic()
    rig("click", "Name")  # somewhere else in the same window: no need to wait
    assert time.monotonic() - start < 0.2
    rig("click", "Name")
    assert time.monotonic() - start >= 0.28


def test_a_covered_target_is_not_clicked(rig, desk, form):
    rig("look")
    desk.window("Always on top", "clock.exe", form.rect)
    desk.raise_ = lambda hwnd: True  # nothing gets in front of that one
    engine.win32.activate = desk.raise_
    reply = rig("click", "3")
    assert '"Save" is covered by Always on top' in reply.text
    assert not desk.did("click")


def test_a_half_hidden_row_is_clicked_where_it_shows(rig, desk, form):
    form_controls = desk.controls[form.hwnd]
    row = desk.add(form, "item", "Row 30", rect=Rect(150, 500, 200, 40))
    slider = desk.add(form, "slider", "Volume", rect=Rect(150, 512, 200, 60))
    form_controls.insert(0, form_controls.pop())  # in front of the row
    assert rig("click", "Row 30").ok
    assert desk.did("click") == [("click", "Row 30", "left", 1)]
    slider.rect = Rect(150, 490, 200, 60)
    reply = rig("click", "Row 30")
    assert '"Row 30" is behind the slider "Volume"' in reply.text
    assert len(desk.did("click")) == 1
    assert row


def test_a_wide_checkbox_is_clicked_at_its_box(rig, desk, form):
    desk.add(form, "checkbox", "Wrap lines", rect=Rect(150, 500, 600, 24))
    assert rig("click", "Wrap lines").ok
    assert desk.mouse == (164, 512)


def test_a_dialog_of_the_same_app_covers_what_is_behind_it(rig, desk, form):
    rig("look")
    dialog = desk.window("Save as", "editor.exe", form.rect, pid=form.pid, owner=form.hwnd)
    desk.add(dialog, "button", "Overwrite", rect=form.rect)
    reply = rig("click", "3")
    assert '"Save" is covered by Save as' in reply.text
    assert not desk.did("click")


@pytest.mark.parametrize("seen_there", ["Large", ""])
def test_an_open_list_is_part_of_the_window_it_belongs_to(rig, desk, form, seen_there):
    """Qt and Chromium list the items of an open drop-down in the main window, and show them in a window of their own.
    Asked what is at that place, Chromium answers with what is behind it."""
    place = Rect(150, 450, 200, 24)
    desk.add(form, "item", "Large", rect=place)
    popup = desk.window("python", "editor.exe", Rect(140, 400, 240, 200), pid=form.pid)
    desk.popups.add(popup.hwnd)
    if seen_there:
        desk.add(popup, "item", seen_there, rect=place)
    desk.raise_(form.hwnd)
    rig("look")
    desk.raise_(popup.hwnd)
    rig.engine.last_front = form.hwnd
    n = next(n for n, c in rig.engine.clients["a"].controls.items() if c.name == "Large" and c.hwnd == form.hwnd)
    assert rig("click", str(n)).ok
    assert desk.did("click")


def test_wingsuit_does_not_press_its_own_buttons(rig, desk, form):
    rig("look", "--screen")
    desk.window("Wingsuit", "pythonw.exe", form.rect, pid=os.getpid())
    reply = rig("click", "300,200")
    assert "Only the person uses it" in reply.text


def test_a_disabled_button_is_said_to_be_disabled(rig, desk, form):
    named(desk, form, "Save").enabled = False
    assert "disabled" in rig("click", "Save").text


def test_an_app_that_runs_as_administrator_is_left_to_the_person(rig, desk, form):
    desk.admin.add(form.pid)
    for command in (["click", "Save"], ["type", "hello"], ["key", "enter"]):
        assert "administrator" in rig(*command).text
    assert not desk.log or not desk.did("click")


# ---- asking ----------------------------------------------------------------------------------------------------------------
def test_sending_is_asked_about(rig, desk, form):
    rig.stage.answers = ["no", "late", "yes"]
    assert "said no" in rig("click", "Send").text
    assert "did not answer" in rig("click", "Send").text
    assert not desk.did("click")
    assert rig("click", "Send").ok
    assert rig.stage.asked == [('Click "Send"?', "in Letter - Editor")] * 3


def test_the_model_can_ask_about_anything_else(rig, desk, form):
    rig.stage.answers = ["no"]
    assert not rig("click", "Save", "--confirm", "Overwrite the letter").ok
    assert [r.claim for r in rig.stage.reviews] == ["Overwrite the letter"]


def test_a_yes_in_a_small_dialog_about_deleting_is_asked_about(rig, desk, form):
    dialog = desk.window("Confirm", "editor.exe", Rect(200, 200, 300, 150), pid=form.pid, owner=form.hwnd)
    desk.add(dialog, "text", "This will permanently delete 3 files.")
    desk.add(dialog, "button", "Yes")
    rig.stage.answers = ["no"]
    assert not rig("click", "Yes").ok
    assert rig.stage.asked


def test_enter_in_a_chat_shows_the_person_what_would_be_sent(rig, desk):
    chat = desk.window("Ana - WhatsApp", "WhatsApp.exe")
    desk.focus = desk.add(chat, "field", "Type a message")
    rig.stage.answers = ["no"]
    reply = rig("type", "I am late\nsorry", "--enter")
    assert not reply.ok
    assert [(f.name, f.value) for f in rig.stage.reviews[0].facts] == [
        ("Action", "Press enter"), ("Conversation", "Ana"), ("Message", "I am late sorry")]
    assert not desk.did("key")
    assert desk.did("newline") == [("newline", (SHIFT, ENTER))]  # a line break must not send half of it


def test_dont_ask_means_no_questions(rig, desk, form):
    rig.settings["mode"] = "free"
    assert rig("click", "Send").ok
    assert not rig.stage.asked


def test_only_show_me_never_clicks_and_still_points(rig, desk, form):
    rig.settings["mode"] = "show"
    for command in (["click", "Save"], ["type", "x"], ["key", "enter"], ["open", "Paint"], ["scroll", "down"],
                    ["drag", "3", "5"], ["hover", "Save"], ["focus", "Letter"]):
        assert not rig(*command).ok, command
    assert not desk.log
    assert rig("point", "Save", "Click", "here").ok
    assert rig.stage.marks[-1].text == "Click here"


# ---- typing ----------------------------------------------------------------------------------------------------------------
def test_typing_goes_into_the_named_field(rig, desk, form):
    reply = rig("type", "Rustandi", "--into", "Name")
    assert reply.ok
    assert 'Typed 8 characters into "Name"' in reply.text
    assert desk.typed == "Rustandi"


def test_a_password_field_is_left_to_the_person(rig, desk, form):
    secret = desk.add(form, "field", "Password", password=True)
    desk.focus = secret
    assert "types passwords themselves" in rig("type", "hunter2").text
    assert not desk.typed


def test_typing_goes_on_where_the_person_interrupted_it(rig, desk, form):
    desk.focus = named(desk, form, "Name", "field")
    touched = []

    def before(n):
        if n == 4 and not touched:
            touched.append(True)
            rig.watcher.touch()

    rig.hands.before_char = before
    reply = rig("type", "Rustandi")
    assert desk.typed == "Rustandi"
    assert rig.stage.took_over == [True, False]
    assert "The person used the mouse or keyboard meanwhile" in reply.text


def test_typing_does_not_follow_the_person_to_another_field(rig, desk, form):
    desk.focus = named(desk, form, "Name", "field")
    other = desk.add(form, "field", "Notes")

    def before(n):
        if n == 4 and desk.focus is not other:
            desk.focus = other
            rig.watcher.touch()

    rig.hands.before_char = before
    reply = rig("type", "Rustandi")
    assert "Typed 4 of 8 characters; then the person moved to another field" in reply.text
    assert desk.typed == "Rust"


def test_typing_stops_when_another_window_comes_to_the_front(rig, desk, form):
    desk.focus = named(desk, form, "Name", "field")
    rig.hands.before_char = lambda n: desk.window("Call from Ana", "phone.exe") if n == 4 else None
    assert "Typed 4 of 8 characters; then another window came to the front" in rig("type", "Rustandi").text
    assert desk.typed == "Rust"


# ---- the person comes first ------------------------------------------------------------------------------------------------
def test_nothing_happens_while_the_person_writes_to_wingsuit(rig, desk, form):
    rig.stage.writing = True
    done = threading.Thread(target=lambda: rig("click", "Save"))
    done.start()
    time.sleep(0.2)
    assert not desk.did("click")
    rig.stage.writing = False
    done.join(3)
    assert desk.did("click")


def test_stop_ends_a_command_that_waits(rig, desk, form):
    replies = []
    waiting = threading.Thread(target=lambda: replies.append(rig("wait", "20")))
    waiting.start()
    time.sleep(0.1)
    rig.engine.stop()
    waiting.join(2)
    assert "pressed stop" in replies[0].text


def test_after_stop_nothing_runs_until_it_is_allowed_again(rig, desk, form):
    rig.engine.stop()
    assert "pressed stop" in rig("click", "Save").text
    assert "pressed stop" in rig("look").text
    assert not desk.log
    rig.engine.resume()
    assert "`look` first" in rig("click", "Save").text  # the person may have changed things since
    assert not desk.log
    assert rig("look").ok
    assert rig("click", "Save").ok


def test_a_stopped_command_does_not_go_on_when_new_work_is_allowed(rig, desk, form):
    rig.stage.writing = True
    replies = []
    commands = [threading.Thread(target=lambda: replies.append(rig("click", "Save"))) for _ in range(2)]
    for command in commands:  # one waits for the person, the other for its turn
        command.start()
    time.sleep(0.2)
    rig.engine.stop()
    rig.engine.resume()
    rig.stage.writing = False
    for command in commands:
        command.join(3)
    assert len(replies) == 2
    assert all("pressed stop" in reply.text for reply in replies)
    assert not desk.log
    assert "`look` first" in rig("click", "Save").text  # the person may have changed things since
    rig("look")
    assert rig("click", "Save").ok


@pytest.mark.parametrize("command", [["click", "Send"], ["click", "Send", "--quiet"]])
def test_a_yes_after_a_stop_does_nothing(rig, desk, form, command):
    def ask(review, halted):
        rig.engine.stop()
        rig.engine.resume()
        assert halted()
        return "yes"

    rig.stage.ask = ask
    assert "pressed stop" in rig(*command).text
    assert not desk.log


@pytest.mark.parametrize("command", [["click", "Save"], ["click", "Save", "--quiet"]])
def test_a_stop_just_before_the_press_is_in_time(rig, desk, form, command):
    def make_way(rect):  # the last thing that happens before the press
        rig.engine.stop()
        rig.engine.resume()

    rig.stage.make_way = make_way
    assert "pressed stop" in rig(*command).text
    assert not desk.log


def test_nothing_is_said_after_a_stop(rig, desk, form):
    rig.engine.stop()
    assert not rig("say", "Done", "--aloud").ok
    assert not rig.stage.said


def test_without_the_watcher_it_looks_but_does_not_act(rig, desk, form):
    rig.watcher.problem = "Windows refused"
    for command in (["click", "Save"], ["click", "Save", "--quiet"], ["type", "Hello"], ["key", "enter"], ["scroll", "down"]):
        reply = rig(*command)
        assert not reply.ok
        assert "Windows refused" in reply.text
    assert not desk.log
    assert rig("look").ok
    assert rig("point", "Save").ok


def test_stop_in_the_middle_of_typing(rig, desk, form):
    desk.focus = named(desk, form, "Name", "field")
    rig.hands.before_char = lambda n: rig.engine.stop() if n == 4 else None
    assert "pressed stop" in rig("type", "Rustandi").text
    assert desk.typed == "Rust"


def test_a_new_message_comes_before_the_commands_that_are_left(rig, desk, form):
    rig.engine.unread = lambda who: who == "a"
    for command in (["click", "Save"], ["look"], ["wait", "5"], ["point", "Save", "here", "--wait"]):
        reply = rig(*command)
        assert not reply.ok
        assert "The person has just written to you" in reply.text
    assert not desk.log
    rig.free()
    assert rig("click", "Save", who="b").ok  # it was not written to this conversation


def test_an_action_under_way_is_finished_before_a_new_message(rig, desk, form):
    desk.focus = named(desk, form, "Name", "field")
    news = []
    rig.engine.unread = lambda who: bool(news)
    rig.hands.before_char = lambda n: news.append("Not that one") if n == 4 else None
    reply = rig("do", "type Rustandi\nclick Save\nclick Send")
    assert desk.typed == "Rustandi"
    assert not desk.did("click")
    assert "Step 2 failed (click Save): The person has just written to you" in reply.text
    assert "The 1 after it were not run." in reply.text


@pytest.mark.parametrize("command", [["wait", "20"], ["wait", "--for", "Saved"], ["point", "Save", "here", "--wait", "20"]])
def test_a_new_message_ends_a_wait(rig, desk, form, command):
    replies, news = [], []
    rig.engine.unread = lambda who: bool(news)
    waiting = threading.Thread(target=lambda: replies.append(rig(*command)))
    waiting.start()
    time.sleep(0.1)
    news.append("Never mind")
    waiting.join(2)
    assert "The person has just written to you" in replies[0].text


def test_typing_that_the_person_broke_off_to_write_a_message(rig, desk, form):
    desk.focus = named(desk, form, "Name", "field")
    news = []
    rig.engine.unread = lambda who: bool(news)

    def before(n):
        if n == 4:
            news.append("Use the short name")
            rig.watcher.touch()

    rig.hands.before_char = before
    assert rig("type", "Rustandi").text.startswith("Typed 4 of 8 characters. The person has just written to you")
    assert desk.typed == "Rust"


def test_a_command_that_was_cancelled_stops_acting(rig, desk, form):
    reply = rig.engine.run(["click", "Save"], "a", lambda: True)
    assert "cancelled" in reply.text
    assert not desk.log


def test_it_gives_up_when_the_person_keeps_using_the_mouse(rig, desk, form, monkeypatch):
    monkeypatch.setattr(engine, "PERSON_LIMIT_S", 0.3)
    rig.watcher.idle_for = lambda: 0.0
    assert "nothing was done" in rig("click", "Save").text


# ---- several steps ---------------------------------------------------------------------------------------------------------
def test_do_runs_line_by_line_and_answers_once(rig, desk, form):
    rig("look")
    reply = rig("do", 'click "Name"\ntype "C:\\new folder"\n\nkey tab')
    assert reply.ok
    assert desk.typed == "C:\\new folder"
    assert [e[0] for e in desk.log] == ["click", "newline", "key"]
    assert reply.text.count("Window ") == 1


def test_do_stops_at_the_first_step_that_fails(rig, desk, form):
    reply = rig("do", "click Save\nclick Missing\nclick Send\nkey enter")
    assert not reply.ok
    assert "Step 2 failed (click Missing)" in reply.text
    assert "The 2 after it were not run." in reply.text
    assert '"Send"' in reply.text  # with what is there now, to go on from
    assert len(desk.did("click")) == 1


def test_an_unknown_command_says_which_there_are(rig):
    said = rig("clik", "Save").text.replace("'", "")  # some versions of Python put each name in quotes
    assert "choose from look, read" in said


# ---- showing ---------------------------------------------------------------------------------------------------------------
def test_pointing_waits_for_the_persons_click(rig, desk, form):
    save = named(desk, form, "Save")
    desk.on_click["Save"] = lambda: desk.add(form, "text", "Saved")

    def person():
        time.sleep(0.2)
        desk.clicked(save)
        rig.watcher.last_click = (time.monotonic(), *save.rect.center, form.hwnd)

    rig("look")
    threading.Thread(target=person).start()
    reply = rig("point", "Save", "Click here", "--wait", "5")
    assert 'The person clicked "Save".' in reply.text
    assert '+ 7 text "Saved"' in reply.text
    assert rig.stage.cleared == 1


def test_a_checkbox_as_wide_as_its_column_is_pointed_at_on_its_box(rig, desk, form):
    wrap = desk.add(form, "checkbox", "Gift wrap", rect=Rect(150, 400, 500, 20))
    rig("point", "Gift wrap", "Click here")
    mark = rig.stage.marks[-1]
    assert mark.rect.right < 180
    assert mark.rect.holds(160, 410)
    assert rig.engine.where(mark) == mark.rect  # and there it stays while it follows the checkbox
    rig("click", "Gift wrap")
    assert mark.rect.holds(*desk.mouse)
    rig("circle", "Gift wrap")
    assert rig.stage.marks[-1].rect == rig.engine.where(rig.stage.marks[-1]) == wrap.rect


def test_a_click_on_the_words_of_a_checkbox_counts_too(rig, desk, form):
    desk.add(form, "checkbox", "Gift wrap", rect=Rect(150, 400, 100, 20))

    def person():
        time.sleep(0.1)
        rig.watcher.last_click = (time.monotonic(), 230, 410, form.hwnd)

    threading.Thread(target=person).start()
    assert 'The person clicked "Gift wrap".' in rig("point", "Gift wrap", "Click here", "--wait", "3").text


def test_a_drawing_goes_when_its_control_goes(rig, desk, form):
    rig("circle", "Save", "this one")
    mark = rig.stage.marks[-1]
    assert rig.engine.where(mark) == named(desk, form, "Save").rect
    desk.remove(named(desk, form, "Save"))
    assert rig.engine.where(mark) is None


def test_words_can_be_put_in_the_bar_and_spoken(rig, form):
    rig("say", "Almost", "there", "--aloud")
    assert rig.stage.said == [("Almost there", True)]
