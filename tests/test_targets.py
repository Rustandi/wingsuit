"""Input reaches what was meant, or nothing: windows, fields and forms that change at the worst moment."""

from __future__ import annotations

import threading
from dataclasses import replace

import pytest

from wingsuit import decide, engine, inputs, win32
from wingsuit.inputs import CTRL, ESC, KEY_UP, Hands
from wingsuit.win32 import Rect


def named(desk, w, name):
    return next(c for c in desk.controls[w.hwnd] if c.name == name)


def once(do):
    """*do* the first time only."""
    left = [do]
    return lambda *args: left.pop()() if left else None


def swap(desk, w, **more):
    i = next(i for i, o in enumerate(desk.stack) if o.hwnd == w.hwnd)
    desk.stack[i] = replace(desk.stack[i], **more)


@pytest.fixture
def form(desk):
    w = desk.window("Parcel - Shop", "shop.exe")
    desk.focus = desk.add(w, "field", "To", value="Ana")
    desk.add(w, "field", "Note")
    desk.add(w, "checkbox", "Gift wrap", states=("off",))
    desk.add(w, "button", "Save")
    desk.add(w, "button", "Send")
    desk.add(w, "button", "Delete")
    return w


@pytest.fixture
def mail(desk, form):
    """Another app behind it, with controls of the same names."""
    w = desk.window("Mail", "mail.exe")
    desk.add(w, "field", "Note")
    desk.add(w, "button", "Save")
    desk.add(w, "button", "Send")
    desk.raise_(form.hwnd)
    return w


def input_in(desk):
    return [e for e in desk.log if e[0] in ("click", "key", "drag", "scroll", "pressed quietly")] or desk.typed


# ---- the window it was told about ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("command", [["click", "Save"], ["click", "Save", "--quiet"], ["type", "x"], ["key", "enter"],
                                     ["type", "x", "--into", "Note"], ["scroll", "down"], ["hover", "Save"],
                                     ["scroll", "down", "--at", "Note"], ["drag", "Note", "Save"]], ids=" ".join)
def test_a_name_does_not_follow_the_person_to_another_app(rig, desk, form, mail, command):
    rig("look")
    desk.raise_(mail.hwnd)
    reply = rig(*command)
    assert reply.reason == "target_changed"
    assert "not the one you were told about" in reply.text
    assert not input_in(desk)
    rig("look")  # and now it knows
    assert rig(*command).ok


def test_nor_when_they_go_there_while_it_waits_for_them(rig, desk, form, mail):
    rig("look")
    rig.hands.travel = once(lambda: (desk.raise_(mail.hwnd), rig.watcher.touch()))
    assert rig("click", "Save").reason == "target_changed"
    assert not input_in(desk)


def test_a_dialog_of_the_same_app_is_the_same_place(rig, desk, form):
    rig("look")
    dialog = desk.window("Options", "shop.exe", pid=form.pid, owner=form.hwnd)
    desk.add(dialog, "button", "Apply")
    assert rig("click", "Apply").ok


def test_steps_go_on_in_the_window_that_a_step_opened(rig, desk, form):
    def opened():
        w = desk.window("Editor", "editor.exe")
        desk.on_click["Text"] = lambda: None
        desk.add(w, "field", "Text")

    desk.on_click["Save"] = opened
    assert rig("do", "click Save\ntype Hello --into Text").ok
    assert desk.typed == "Hello"


def test_but_not_in_one_that_the_person_opened(rig, desk, form, mail):
    desk.on_click["Save"] = lambda: (desk.raise_(mail.hwnd), rig.watcher.touch())
    reply = rig("do", "click Save\nclick Send")
    assert reply.reason == "target_changed"
    assert desk.did("click") == [("click", "Save", "left", 1)]


# ---- while the mouse is on its way -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("quiet", [False, True])
@pytest.mark.parametrize("change", [
    lambda desk, w: desk.remove(named(desk, w, "Save")),
    lambda desk, w: setattr(named(desk, w, "Save"), "name", "Close account"),
    lambda desk, w: setattr(named(desk, w, "Save"), "enabled", False),
    lambda desk, w: desk.window("Call from Ana", "phone.exe", w.rect),
    lambda desk, w: desk.window("Bitwarden", "Bitwarden.exe", w.rect),
])
def test_the_target_changes_just_before_the_press(rig, desk, form, monkeypatch, change, quiet):
    rig("look")
    if quiet:
        reach = rig.engine.reach
        monkeypatch.setattr(rig.engine, "reach", lambda spot: (reach(spot), change(desk, form)))
    else:
        rig.hands.travel = once(lambda: change(desk, form))
    reply = rig("click", "Save", *(["--quiet"] if quiet else []))
    assert not reply.ok
    assert not input_in(desk)


def test_a_target_that_moves_is_followed_and_one_that_runs_away_is_not(rig, desk, form):
    save = named(desk, form, "Save")

    def away():
        save.rect = save.rect._replace(y=save.rect.y + 200 if save.rect.y < 400 else save.rect.y - 200)

    rig.hands.travel = once(away)
    assert rig("click", "Save").ok
    assert desk.did("click") == [("click", "Save", "left", 1)]
    tries = []
    rig.hands.travel = lambda: (tries.append(1), away())
    assert "keeps moving" in rig("click", "Save").text
    assert len(tries) == 3
    assert len(desk.did("click")) == 1


def test_a_point_on_the_whole_screen_with_a_new_window_there(rig, desk, form):
    rig("look", "--screen")
    rig.hands.travel = once(lambda: desk.window("Call", "phone.exe", Rect(0, 0, 1900, 1000)))
    assert rig("click", "300,300").reason == "target_changed"
    assert not input_in(desk)


def test_a_quiet_press_does_not_turn_into_a_click(rig, desk, form):
    rig.engine.reader.press = lambda c: False
    assert "Leave out --quiet" in rig("click", "Save", "--quiet").text
    assert "Leave it out" in rig("click", "Save", "--quiet", "--double").text
    assert not input_in(desk)


# ---- what a yes was for ----------------------------------------------------------------------------------------------------
CHANGES = {
    "recipient": lambda desk, w: setattr(named(desk, w, "To"), "value", "Budi"),
    "tick": lambda desk, w: setattr(named(desk, w, "Gift wrap"), "states", ("on",)),
    "title": lambda desk, w: swap(desk, w, title="Invoice - Shop"),
    "process": lambda desk, w: swap(desk, w, pid=9),
    "button": lambda desk, w: (old := named(desk, w, "Send"), desk.remove(old),
                               desk.add(w, "button", "Send", rect=old.rect)),
}


@pytest.mark.parametrize("when", ["asked", "after"])
@pytest.mark.parametrize("change", CHANGES)
def test_a_form_that_changes_needs_another_yes(rig, desk, form, change, when):
    rig("look")

    def ask(question, detail, halted):
        rig.stage.asked.append((question, detail))
        if len(rig.stage.asked) == 1 and when == "asked":
            CHANGES[change](desk, form)
        return "yes"

    rig.stage.ask = ask
    if when == "after":
        rig.hands.travel = once(lambda: CHANGES[change](desk, form))
    reply = rig("click", "Send")
    assert reply.reason in ("review_required", "target_changed")
    assert reply.reason == "review_required" or change in ("button", "process")
    assert not input_in(desk)
    rig("look")
    assert rig("click", "Send").ok  # asked for anew
    assert len(rig.stage.asked) == 2
    assert desk.did("click") == [("click", "Send", "left", 1)]


def test_the_person_edits_after_their_yes(rig, desk, form):
    rig("look")
    rig.hands.travel = once(lambda: (CHANGES["recipient"](desk, form), rig.watcher.touch()))
    assert rig("click", "Send").reason == "review_required"
    assert not input_in(desk)


def test_one_yes_is_enough_when_nothing_changed(rig, desk, form):
    rig.hands.travel = once(rig.watcher.touch)
    rig.stage.ask, ask = lambda *a: (swap(desk, form, title="(2) Parcel - Shop"), ask(*a))[1], rig.stage.ask
    assert rig("click", "Send").ok
    assert len(rig.stage.asked) == 1


def test_a_yes_does_not_last(rig, desk, form, monkeypatch):
    monkeypatch.setattr(decide, "GOOD_S", -1)
    assert "seconds old" in rig("click", "Send").text
    assert not input_in(desk)


@pytest.mark.parametrize(("answer", "reason"), [("no", "declined"), ("late", "no_answer")])
def test_no_and_no_answer_end_the_whole_request(rig, desk, form, answer, reason):
    rig.stage.answers = [answer]
    reply = rig("do", "click Send\nclick Save\nkey tab")
    assert reply.reason == reason
    assert "The 2 after it were not run" in reply.text
    assert not input_in(desk)
    assert len(rig.stage.asked) == 1


def test_a_name_that_becomes_risky_during_a_takeover_is_asked_about(rig, desk, form):
    note = named(desk, form, "Note")
    note.role, note.name = "button", "Go"
    number = next(line.split()[0] for line in rig("look").text.splitlines() if '"Go"' in line)
    rig.hands.travel = once(lambda: (setattr(note, "name", "Send"), rig.watcher.touch()))
    assert not rig("click", number).ok
    assert not input_in(desk)


def test_without_questions_the_target_is_still_checked(rig, desk, form):
    rig.settings["mode"] = "free"
    rig.hands.travel = once(lambda: desk.window("Call", "phone.exe", form.rect))
    assert rig("click", "Send").reason == "target_changed"
    assert not rig.stage.asked
    assert not input_in(desk)


# ---- typing ----------------------------------------------------------------------------------------------------------------
def test_text_goes_into_the_field_that_was_named_or_nowhere(rig, desk, form):
    desk.on_click["Note"] = lambda: setattr(desk, "focus", named(desk, form, "To"))  # the app sends it elsewhere
    reply = rig("type", "Hello", "--into", "Note")
    assert reply.reason == "target_changed"
    assert not desk.typed


def test_typing_stops_when_the_app_moves_the_keyboard(rig, desk, form):
    rig.hands.before_char = lambda n: setattr(desk, "focus", named(desk, form, "Note")) if n == 3 else None
    reply = rig("type", "Rustandi")
    assert "Typed 3 of 8 characters; then another field got the keyboard" in reply.text
    assert desk.typed == "Rus"


def test_its_own_line_break_may_go_on_to_the_next_cell(rig, desk, form):
    rig.hands.before_char = lambda n: setattr(desk, "focus", named(desk, form, "Note")) if n == 4 else None
    assert rig("type", "Ana\nBudi").ok


def test_but_not_into_a_password(rig, desk, form):
    secret = desk.add(form, "field", "Password", password=True)
    rig.hands.before_char = lambda n: setattr(desk, "focus", secret) if n == 4 else None
    assert not rig("type", "Ana\nBudi").ok
    assert desk.typed == "Ana\n"


def test_nor_when_the_app_does_not_say_where_it_began(rig, desk, form):
    desk.focus = None
    secret = desk.add(form, "field", "Password", password=True)
    rig.hands.before_char = lambda n: setattr(desk, "focus", secret) if n == 3 else None
    assert "a password field got the keyboard" in rig("type", "Rustandi").text
    assert desk.typed == "Rus"


@pytest.mark.parametrize("command", [["type", "x"], ["key", "enter"], ["type", "x", "--replace"]])
def test_the_person_went_to_another_field_before_it_began(rig, desk, form, command):
    rig("look")
    desk.focus = named(desk, form, "Note")
    rig.engine.clients["a"].told, rig.watcher.last_input = 1.0, 2.0
    assert "another field since" in rig(*command).text
    assert not input_in(desk)
    rig.watcher.last_input = 0.5  # an app may move it by itself
    assert rig(*command).ok


def test_replace_does_not_select_in_another_field(rig, desk, form):
    rig.hands.travel = once(lambda: setattr(desk, "focus", named(desk, form, "Note")))
    assert "Typed 0 of 5" in rig("type", "Hello", "--replace").text
    assert not input_in(desk)


# ---- keys ------------------------------------------------------------------------------------------------------------------
@pytest.fixture
def chat(desk):
    w = desk.window("Ana - WhatsApp", "WhatsApp.exe")
    desk.focus = desk.add(w, "field", "Message")
    desk.add(w, "field", "Other")
    return w


@pytest.mark.parametrize("change", [
    lambda desk, w: swap(desk, w, title="Budi - WhatsApp"),
    lambda desk, w: setattr(desk, "focus", named(desk, w, "Other")),
    lambda desk, w: setattr(named(desk, w, "Message"), "value", "something else"),
    lambda desk, w: desk.window("Mail", "mail.exe"),
])
@pytest.mark.parametrize("when", ["asked", "after"])
def test_enter_sends_only_what_and_where_was_agreed(rig, desk, chat, change, when):
    rig("look")
    if when == "asked":
        rig.stage.ask = lambda *a: (change(desk, chat), "yes")[1]
    else:
        yes = rig.stage.ask
        rig.stage.ask = lambda *a: (setattr(rig.hands, "travel", once(lambda: change(desk, chat))), yes(*a))[1]
    reply = rig("type", "Hi", "--enter")
    assert not reply.ok
    assert "did not press Enter" in reply.text
    assert reply.reason in ("review_required", "target_changed")
    assert not desk.did("key")


def test_an_unread_count_does_not_matter(rig, desk, chat):
    rig.stage.ask = lambda *a: (swap(desk, chat, title="(1) Ana - WhatsApp"), "yes")[1]
    assert rig("type", "Hi", "--enter").ok
    assert desk.did("key") == [("key", "enter")]


@pytest.mark.parametrize("key", ["enter", "space"])
def test_a_key_on_a_risky_button_is_asked_about_like_a_click(rig, desk, form, key):
    desk.on_key["tab"] = lambda: setattr(desk, "focus", named(desk, form, "Delete"))
    rig.stage.answers = ["no"]
    assert rig("key", "tab", key).reason == "declined"
    assert rig.stage.asked == [('Press "Delete"?', "in Parcel - Shop")]
    assert desk.did("key") == [("key", "tab")]
    desk.focus = named(desk, form, "Delete")
    rig("look")
    assert rig("key", key).ok


def test_a_button_that_gets_the_keyboard_a_moment_later_is_asked_about_too(rig, desk, form):
    late = threading.Timer(0.06, lambda: setattr(desk, "focus", named(desk, form, "Delete")))
    desk.on_key["tab"] = late.start
    rig.stage.answers = ["no"]
    assert rig("key", "tab", "enter").reason == "declined"
    assert desk.did("key") == [("key", "tab")]


def test_the_person_goes_to_another_field_between_two_keys(rig, desk, form):
    travels = []

    def travel():
        travels.append(1)
        if len(travels) == 2:
            rig.watcher.touch()

    def finished(limit):
        if rig.watcher.last_input:
            desk.focus = named(desk, form, "Note")
            rig.watcher.last_input = 0.0

    rig.engine.let_person_finish = finished
    rig.hands.travel = travel
    reply = rig("key", "down", "down")
    assert "Pressed 1 of 2 keys; then another field got the keyboard" in reply.text
    assert len(desk.did("key")) == 1


def test_a_button_that_changes_while_its_key_is_asked_about(rig, desk, form):
    desk.focus = named(desk, form, "Delete")
    rig.stage.ask = lambda *a: (CHANGES["recipient"](desk, form), "yes")[1]
    assert rig("key", "enter").reason == "review_required"
    assert not input_in(desk)


def test_keys_stop_when_one_of_them_leads_to_another_app(rig, desk, form, monkeypatch):
    monkeypatch.setattr(engine, "FOCUS_S", 0.05)
    desk.on_key["ctrl+m"] = lambda: desk.window("Mail", "mail.exe")
    reply = rig("key", "ctrl+m", "ctrl+s")
    assert "Pressed 1 of 2 keys; then another window came to the front" in reply.text
    assert desk.did("key") == [("key", "ctrl+m")]


def test_a_yes_for_several_keys_ends_when_the_person_takes_over(rig, desk, form):
    desk.on_key["tab"] = once(rig.watcher.touch)
    assert rig("key", "tab", "tab", "--confirm", "Go through the form").reason == "review_required"
    assert len(desk.did("key")) == 1


# ---- dragging and scrolling --------------------------------------------------------------------------------------------------
def test_both_ends_of_a_drag_are_checked(rig, desk, form):
    end = desk.window("Folder", "explorer.exe", Rect(1000, 100, 400, 400))
    desk.add(end, "item", "Archive")
    archive = number(rig, desk, end, form, "Archive")
    save = number(rig, desk, form, form, "Save")
    top = Rect(1000, 100, 400, 400)
    rig.hands.travel = once(lambda: desk.window("Call", "phone.exe", top))
    assert rig("drag", save, archive).reason == "target_changed"
    assert not input_in(desk)
    assert "covered by Call" in rig("drag", save, archive).text
    desk.stack = [w for w in desk.stack if w.exe != "phone.exe"]
    for exe in ("phone.exe", "Bitwarden.exe"):
        rig.hands.carry = once(lambda exe=exe: desk.window("Call", exe, top))
        assert not rig("drag", save, archive).ok
        assert not desk.did("drag")
        desk.stack = [w for w in desk.stack if w.exe != exe]
    assert rig("drag", save, archive).ok


def number(rig, desk, w, back, name):
    """The number of a control in *w*, before *back* is in front again."""
    desk.raise_(w.hwnd)
    rig("look")
    desk.raise_(back.hwnd)
    rig("look")
    return next(str(n) for n, c in rig.engine.clients["a"].controls.items() if c.hwnd == w.hwnd and c.name == name)


def test_a_drag_that_was_agreed_to_and_then_changed(rig, desk, form):
    travelled = []
    rig.hands.travel = lambda: travelled.append(1)
    rig.stage.ask = lambda *a: (CHANGES["recipient"](desk, form), "yes")[1]
    assert rig("drag", "Save", "Send", "--confirm", "Move it").reason == "review_required"
    assert not travelled  # the mouse did not even set out
    assert not input_in(desk)


def test_a_drag_that_changes_while_the_mouse_is_on_its_way(rig, desk, form):
    rig.hands.travel = once(lambda: CHANGES["recipient"](desk, form))
    assert rig("drag", "Save", "Send", "--confirm", "Move it").reason == "review_required"
    assert not input_in(desk)


@pytest.mark.parametrize("end", ["Save", "Send"])
def test_either_end_of_a_drag_becomes_something_else(rig, desk, form, end):
    rig.hands.travel = once(lambda: setattr(named(desk, form, end), "name", "Other"))
    assert rig("drag", "Save", "Send").reason == "target_changed"
    assert not input_in(desk)


def test_scrolling_stops_at_another_window_but_not_at_a_tooltip(rig, desk, form):
    rig.hands.travel = once(lambda: desk.window("", "shop.exe", form.rect, pid=form.pid))
    assert rig("scroll", "down").ok
    rig("look")
    rig.hands.travel = once(lambda: desk.window("Call", "phone.exe", Rect(0, 0, 1900, 1000)))
    assert rig("scroll", "down").reason == "target_changed"
    assert len(desk.did("scroll")) == 1


# ---- the real hands, without Windows -----------------------------------------------------------------------------------------
@pytest.fixture
def sent(monkeypatch):
    events = []
    monkeypatch.setattr(win32, "send", lambda *e: events.extend(e) or len(e))
    monkeypatch.setattr(win32, "cursor", lambda: (5, 5))
    monkeypatch.setattr(inputs.time, "sleep", lambda s: None)
    return events


def wrong():
    raise RuntimeError("wrong target")


def test_the_last_look_comes_before_anything_is_pressed(sent):
    hands, down = Hands(pace=0), inputs.BUTTONS["left"][0]
    for act in (lambda: hands.click(9, 9, hold=[CTRL], ready=wrong), lambda: hands.drag((9, 9), (50, 50), ready=wrong),
                lambda: hands.press("ctrl+s", ready=wrong), lambda: hands.scroll(2, ready=wrong)):
        with pytest.raises(RuntimeError):
            act()
    assert all(e.type == 0 and not e.mi.dwFlags & (down | inputs.WHEEL) for e in sent)


def test_a_drop_in_the_wrong_place_is_cancelled(sent):
    with pytest.raises(RuntimeError):
        Hands(pace=0).drag((9, 9), (50, 50), landing=wrong)
    assert [e.ki.wVk for e in sent if e.type == 1] == [ESC, ESC]
    assert sent[-1].mi.dwFlags == inputs.BUTTONS["left"][1]


def test_a_line_break_ends_a_part(sent):
    seen = []
    hands = Hands(pace=0)
    hands.write("ab\ncd\tefghijk", lambda: seen.append(hands.written) or True)
    assert seen == [0, 3, 6, 12]


def test_a_key_that_went_down_is_let_go_when_windows_takes_only_part(monkeypatch):
    calls = []
    monkeypatch.setattr(win32, "send", lambda *e: calls.append(e) or 1)
    with pytest.raises(OSError, match="did not accept"):
        Hands(pace=0).write("ab")
    assert all(e.ki.dwFlags & KEY_UP for e in calls[-1])
    assert len(calls) == 2


def test_stop_during_the_question_of_a_key(rig, desk, chat):
    halted = threading.Event()
    rig.stage.ask = lambda *a: (rig.engine.stop(), halted.set(), "yes")[2]
    assert "pressed stop" in rig("type", "Hi", "--enter").text
    assert halted.is_set()
    assert not desk.did("key")
