"""The bar: its states, its place, and what it never shows."""

from __future__ import annotations

import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from gallery import BARS, bar_in, check, real_fonts
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from wingsuit import bar as module
from wingsuit import controls, dock, theme, win32
from wingsuit.controls import STATES
from wingsuit.dock import GAP, Place
from wingsuit.engine import PARSER, step_of
from wingsuit.review import Fact, Review
from wingsuit.win32 import Rect


@pytest.fixture(scope="module")
def qt():
    app = QApplication.instance() or QApplication([])
    real_fonts()
    return app


@pytest.fixture(autouse=True)
def ordinary(qt, monkeypatch):
    monkeypatch.setattr(win32, "high_contrast", lambda: False)
    monkeypatch.setattr(win32, "reduced_motion", lambda: False)
    monkeypatch.setattr(win32, "activate", lambda hwnd, timeout=0: True)
    monkeypatch.setattr(theme, "current", lambda: theme.LIGHT)


@pytest.fixture
def make():
    made = []

    def one(name="running", *args):
        made.append(bar_in(name, *args))
        return made[-1]

    yield one
    for b in made:
        b.hide()
        b.deleteLater()


def stop_at(b):
    return b.stop_button.mapToGlobal(QPoint(0, 0))


# ---- place, by arithmetic --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("wide", "bar"), [(340, 316), (500, 476), (1366, 520), (1920, 520), (2200, 594), (3840, 620)])
def test_the_width_goes_by_the_monitor(wide, bar):
    assert dock.width(Rect(0, 0, wide, 900)) == bar


@pytest.mark.parametrize("area", [Rect(0, 0, 1920, 1040), Rect(-1920, -300, 1280, 700), Rect(1920, 40, 360, 500)])
@pytest.mark.parametrize("place", [Place(), Place(0.0, 9999, True), Place(1.0, 9999), Place(1.0, 0, True)])
def test_it_is_always_inside_the_work_area(area, place):
    w, h = dock.width(area), 200
    x, y = dock.corner(area, w, h, place)
    assert area.x + GAP <= x <= area.right - GAP - w
    assert area.y + GAP <= y <= area.bottom - GAP - h


@pytest.mark.parametrize("body", [Rect(-1500, 500, 520, 200), Rect(-1500, 100, 520, 200)])
def test_a_place_comes_back_and_its_edge_stays_when_it_grows(body):
    area = Rect(-1920, 0, 1920, 1040)
    place = dock.placed(area, body)
    assert dock.corner(area, body.w, body.h, place) == (body.x, body.y)
    _, y = dock.corner(area, body.w, body.h + 90, place)
    assert (y == body.y) if place.top else (y + body.h + 90 == body.bottom)


def test_damaged_places_are_left_out():
    saved = {"a": [0.5, 12, False], "b": [float("nan"), 12, False], "c": "x", "d": [0.5, True, False],
             "e": [9, -5, True], "f": [0.5, 12]}
    assert dock.read(saved) == {"a": Place(0.5, 12, False), "e": Place(1.0, GAP, True)}
    assert dock.read(None) == {}
    assert dock.read(dock.write({"a": Place(0.25, 40, True)})) == {"a": Place(0.25, 40, True)}


# ---- states ----------------------------------------------------------------------------------------------------------------
def test_every_state_is_there_and_nothing_is_cut_off():
    assert {name.split(",")[0] for name in BARS} == set(STATES)
    assert check() == []


@pytest.mark.parametrize("wide", [340, 384, 500, 1920, 3840])
def test_it_is_as_wide_as_the_monitor_allows_and_says_what_it_does(make, wide):
    b = make("running", wide)
    assert b.width() - 2 * module.MARGIN == dock.width(Rect(0, 0, wide, 1040))
    assert b.doing.width() >= module.WORDS_LEAST  # with little room the buttons get a row of their own


@pytest.mark.parametrize("name", BARS)
def test_stop_is_there_whenever_there_is_something_to_stop(make, name):
    b, state = make(name), name.split(",")[0]
    assert b.state == b.now.state == state
    assert b.stop_button.isVisible() == (state not in ("ready", "done"))
    assert b.stop_button.text() == ("Allow again" if state == "stopped" else "Stop")
    if state != "stopped":
        assert b.stop_button.isEnabled()


@pytest.mark.parametrize("top", [False, True])
def test_stop_stays_where_it_is_when_the_bar_grows(make, top):
    b = make()
    b._edge = top
    b.fit()
    before, height = stop_at(b), b.height()
    b.said("Set the size to Large")
    b.reply("One\n\nTwo\n\nThree")
    b.list_steps(["Clicked Save"] * 5, 5)
    b._toggle_steps()
    assert b.height() > height
    assert stop_at(b) == before
    b.ask(module.Question(Review("send", "Click Send", "Mail", editable=True)))
    assert stop_at(b) == before


def test_no_progress_is_made_up(make):
    b = make("done")
    b.list_steps([], 0)
    assert (b.doing.text(), b.now.note.text()) == ("Finished", "Nothing was clicked or typed")
    b.list_steps(["Clicked Save"], 1)
    assert b.now.note.text() == "1 action in all"
    b.working("Clicking Send")
    assert b.now.note.text() == "New parcel · 1 action so far"
    b.rest()
    assert b.now.note.text() == ""


def test_the_list_of_steps_is_short(make):
    b = make()
    b.list_steps([f"Step {i}" for i in range(20)], 57)
    assert not b.steps.isVisible()
    b.steps_button.click()
    assert b.steps.isVisible()
    assert b.steps.text().splitlines() == ["51 before these", *(f"Step {i}" for i in range(14, 20))]
    b.list_steps([], 0)
    assert not b.steps.isVisible()
    assert not b.steps_button.isVisible()


def test_talking_comes_first_and_what_was_there_comes_back(make):
    b = make()
    b.listen("listening")
    b._talk_since -= 65
    b._render()
    assert (b.state, b.now.note.text()) == ("listening", "1:05")
    b.listen("Writing down what you said…")
    assert b.state == "transcribing"
    b.listen("")
    assert (b.state, b.doing.text()) == ("running", "Choosing Large")


def test_allow_again_is_not_pressed_by_the_second_click_on_stop(make):
    b, allowed = make(), []
    b.allowed.connect(lambda: allowed.append(1))
    b.halted("Stopped")
    b.stop_button.click()
    assert not allowed
    b.working("Going on")
    assert b.stop_button.isEnabled()  # while Stop itself never waits


def test_enter_held_down_sends_nothing(make):
    b, sent = make(), []
    b.sent.connect(sent.append)
    for again in (True, False):
        b.field.setPlainText("Hi")
        b.field.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, "", again))
        assert sent == ([] if again else ["Hi"])


def test_the_menu_holds_what_is_seldom_needed(make):
    b, chosen = make(), []
    b.chosen.connect(chosen.append)
    names = {a.text().split(":")[0]: a for a in b.more.menu().actions()}
    assert list(names) == ["New conversation", "See every step in Freehand", "Model", "Settings", "Hide"]
    for name in list(names)[:4]:
        names[name].trigger()
    assert chosen == ["new", "outside", "settings", "settings"]
    names["Hide"].trigger()
    assert not b.isVisible()


def test_a_screen_reader_hears_each_change_once(make, monkeypatch):
    b, said = make(), []
    monkeypatch.setattr(controls, "announce", lambda widget, words: said.append(words))
    b.working("Clicking Save")
    b.working("Clicking Send")
    assert not said
    b.held("Paused", "The model is still working")
    b.held("Paused", "The model is still working")
    assert said == ["Paused: Paused. The model is still working"]


# ---- on the screen -----------------------------------------------------------------------------------------------------------
def test_it_moves_out_of_the_way_and_comes_back_next_time(make, monkeypatch):
    b = make()
    b.places = {b._screen().name(): Place(0.3, 60)}
    b.fit()
    chosen = b.pos()
    b.covers = lambda rect: not b._place().top  # what is needed is at the lower edge
    monkeypatch.setattr(b, "pointed_at", lambda: True)
    b.dodge(Rect(0, 900, 50, 50))
    assert b.pos() == chosen  # the mouse is on Stop
    monkeypatch.setattr(b, "pointed_at", lambda: False)
    b.dodge(Rect(0, 900, 50, 50))
    assert b.y() < 200
    b.hide()
    b.show()
    assert b.pos() == chosen


def test_when_no_place_is_free_it_stays(make, monkeypatch):
    b = make()
    b.places = {b._screen().name(): Place(0.3, 60)}
    b.fit()
    before = b.pos()
    monkeypatch.setattr(b, "pointed_at", lambda: False)
    b.covers = lambda rect: True
    b.dodge(Rect(0, 0, 50, 50))
    assert b.pos() == before


def test_it_knows_when_the_mouse_is_on_a_button(make, monkeypatch):
    b = make()

    class Cursor:
        at = stop_at(b) + QPoint(5, 5)

        @classmethod
        def pos(cls):
            return cls.at

    monkeypatch.setattr(module, "QCursor", Cursor)
    assert b.pointed_at()
    Cursor.at = b.field.mapToGlobal(QPoint(60, 5))
    assert not b.pointed_at()


def test_only_the_person_changes_where_it_belongs(make):
    b, told = make(), []
    b.moved.connect(lambda: told.append(1))
    b.move(300, 300)  # as Windows does when a monitor goes
    QApplication.processEvents()
    assert not b._settle.isActive()
    assert not b.places
    b.keep_place()
    assert told
    assert b.places


def test_a_smaller_monitor_keeps_all_of_it_in_view(make):
    b = make()
    b.places = {b._screen().name(): Place(1.0, 800)}
    small = Rect(-800, -600, 800, 600)
    b.area = lambda: small
    b.fit()
    body = Rect(b.x() + module.MARGIN, b.y() + module.MARGIN, b.width() - 2 * module.MARGIN, b.height() - 2 * module.MARGIN)
    assert body.meet(small) == body


def test_it_is_kept_out_of_pictures_each_time_it_opens(make, monkeypatch):
    b, hidden = make(), []
    monkeypatch.setattr(module, "hide_from_capture", lambda widget, hide: hidden.append(hide))
    b.recordable = False
    b.hide()
    b.show()
    assert hidden == [True]


# ---- what the steps tell -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("argv", "did", "step"), [
    (["click", "Save"], 'Clicked "Save".', 'Clicked "Save"'),
    (["click", "10,20"], 'Clicked "10,20".', "Clicked a point in the picture"),
    (["key", "ctrl+s"], "Pressed ctrl+s.", "Pressed ctrl+s"),
    (["key", "h", "u", "shift+s", "h"], "Pressed h u shift+s h.", "Pressed 4 keys"),
    (["open", "https://x.test/?token=hush"], "Opened it.", "Opened an address"),
    (["open", "mailto:hush@x.test"], "Opened it.", "Opened an address"),
    (["open", r"C:\Users\hush\plan.txt"], "Opened it.", "Opened plan.txt"),
    (["open", "Paint"], "Opened Paint.", "Opened Paint"),
    (["drag", "hush", "b"], "Dragged hush to b.", "Dragged something"),
])
def test_a_step_tells_no_secrets(argv, did, step):
    assert step_of(PARSER.parse_args(argv), did) == step


def test_the_engine_tells_steps_without_what_was_typed(rig, desk):
    w = desk.window("Form", "form.exe")
    desk.focus = desk.add(w, "field", "Name")
    desk.add(w, "button", "Save")
    rig("do", "type hush-hush\nclick Save\nlook")
    assert rig.stage.steps == [('Typed 9 characters into "Name"', "a"), ('Clicked "Save"', "a")]
    rig("click", "Missing")
    assert len(rig.stage.steps) == 2  # it was not done
    rig("point", "Save", "here", "--wait", "0.1")
    assert rig.stage.guided == ['Your turn: click "Save"']


def test_a_private_window_is_not_named(rig, desk):
    desk.window("Form", "form.exe")
    rig.engine.note_front()
    assert rig.engine.target() == "Form"
    desk.window("Hush - Bitwarden", "Bitwarden.exe")
    rig.engine.note_front()
    assert rig.engine.target() == "Private window"


# ---- reviews -----------------------------------------------------------------------------------------------------------------
def test_a_later_question_starts_from_nothing(make):
    b = make("waiting, not readable")
    first = b.question
    b.check.click()
    b.tell_how("Tick the box")
    assert b.yes.isEnabled()
    second = module.Question(Review("send", "Click Send", "Mail", check="I have checked it"))
    b.ask(second)
    assert first.answer == "late"
    assert first.done.is_set()
    assert not b.check.isChecked()
    assert not b.hint.isVisible()
    b._now_answerable(first)  # the timer of the one before
    b.check.click()
    assert not b.yes.isEnabled()
    b._now_answerable(second)
    assert b.yes.isEnabled()


def test_a_question_is_answered_once(make):
    question = make("waiting").question
    question.settle("no")
    question.settle("yes")
    assert question.answer == "no"


def test_the_card_says_what_is_known_and_what_is_claimed(make):
    b = make("waiting, not readable")
    assert "unchecked" in b.claim.text()
    assert "4 more" in b.only.text()
    assert "Who gets it: Not readable" in b.card.accessibleName()
    assert not make("waiting, dialog").edit.isVisible()  # there is nothing to edit


@pytest.mark.parametrize("top", [False, True])
@pytest.mark.parametrize("high", [560, 700])
def test_a_long_question_does_not_push_stop_off_a_small_monitor(make, high, top):
    b = make("running", 1000)
    b.area = lambda: Rect(0, 0, 1000, high)
    b._edge = top
    b.reply("A long answer. " * 200)
    b.list_steps(["Clicked Save"] * 6, 9)
    b._toggle_steps()
    facts = tuple(Fact(f"Field {i}", "word " * 16) for i in range(9))
    b.ask(module.Question(Review("send", "Click Send", "Mail", facts, claim="Send it", check="I have checked it")))
    QApplication.processEvents()
    assert b.y() + module.MARGIN >= GAP
    assert b.y() + b.height() - module.MARGIN <= high - GAP
    assert b.facts_area.verticalScrollBar().maximum() > 0
    assert b.facts_area.focusPolicy() == Qt.FocusPolicy.TabFocus  # so that the keyboard can scroll it
    assert not b.reply_box.isVisible()
    for button in (b.stop_button, b.no, b.yes):
        assert button.height() >= button.sizeHint().height()
        assert b.rect().contains(button.mapTo(b, button.rect().bottomRight()))
    b.reply_to_question("no")
    assert b.reply_box.isVisible()


@pytest.mark.parametrize("top", [False, True])
def test_a_bar_that_is_too_high_keeps_stop_in_view(top):
    area = Rect(0, 0, 800, 300)
    _, y = dock.corner(area, 500, 400, Place(top=top))
    assert (y == GAP) if top else (y + 400 == area.bottom - GAP)


def test_details_that_fit_do_not_scroll(make):
    def ask(b, message):
        b.ask(module.Question(Review("send", "Click Send", "Mail", (Fact("Message", message),))))
        QApplication.processEvents()

    probe, tight = make("running"), []
    for words in range(5, 10):
        for letters in range(1, 20):
            message = "word " * words + "i" * letters
            ask(probe, message)
            wide, layout = probe.facts_area.width(), probe.facts.layout()
            if layout.totalHeightForWidth(wide) < layout.totalHeightForWidth(wide - 8):
                tight.append(message)  # it fits, but not beside a scroll bar
    assert tight
    for message in tight[:3]:
        b = make("running")  # a new one, as the scroll bar came with the first question
        ask(b, message)
        assert b.facts_area.verticalScrollBar().maximum() == 0
