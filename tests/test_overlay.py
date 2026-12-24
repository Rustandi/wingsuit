"""Drawings over the screen: where labels go, what they follow, and what counts as the person's click."""

from __future__ import annotations

import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import itertools
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest
from gallery import YELLOW, real_fonts
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from wingsuit import engine, overlay, placement, theme, watch, win32
from wingsuit.engine import Mark, Unseen
from wingsuit.overlay import Drawn, Overlay, arrange
from wingsuit.uia import Unreadable
from wingsuit.win32 import Monitor, Rect


@pytest.fixture(scope="module")
def qt():
    app = QApplication.instance() or QApplication([])
    real_fonts()
    return app


@pytest.fixture(autouse=True)
def ordinary(qt, monkeypatch):
    monkeypatch.setattr(win32, "high_contrast", lambda: False)
    monkeypatch.setattr(win32, "reduced_motion", lambda: False)
    monkeypatch.setattr(theme, "current", lambda: theme.LIGHT)


def monitor(x=0, y=0, scale=1.0, name="one", w=1920, h=1080):
    rect = Rect(x, y, round(w * scale), round(h * scale))
    return Monitor(name, rect, rect._replace(h=rect.h - round(48 * scale)), True, scale)


def laid(marks, monitors, taken=()):
    drawn = [Drawn(m, rect=m.rect) for m in marks]
    arrange(drawn, monitors, taken)
    return drawn


def until(condition, seconds=3):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "it did not happen in time"
        QApplication.processEvents()
        time.sleep(0.005)


# ---- places --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("scale", [1.0, 1.25, 1.5, 2.0])
@pytest.mark.parametrize("origin", [(0, 0), (-3840, -500), (1920, 300)])
@pytest.mark.parametrize("kind", ["point", "circle", "box"])
def test_a_label_is_in_view_and_not_on_what_it_is_about(scale, origin, kind):
    m = monitor(*origin, scale)
    w, h = round(120 * scale), round(28 * scale)
    for fx, fy in itertools.product((0, 0.5, 1), (0, 0.5, 1)):
        target = Rect(m.work.x + round((m.work.w - w) * fx), m.work.y + round((m.work.h - h) * fy), w, h)
        d, = laid([Mark(kind, target, text="Klicken Sie hier, um die Geschenkverpackung hinzuzufügen")], [m])
        assert d.label.meet(m.work) == d.label
        assert not d.label.meet(target)
        assert placement.apart(d.label, target) < 60 * scale


def test_labels_keep_clear_of_the_bar_and_of_each_other():
    m, bar = monitor(), Rect(700, 800, 520, 200)
    marks = [Mark("box", Rect(900, 700, 120, 30), text="One"), Mark("box", Rect(900, 740, 120, 30), text="Two"),
             Mark("point", Rect(900, 660, 120, 30), text="Three"), Mark("arrow", points=((950, 500), (950, 650)), text="Four")]
    drawn = laid(marks, [m], [bar])
    taken = [bar, *(d.label for d in drawn), *(mark.rect for mark in marks[:3])]
    assert not [(a, b) for a, b in itertools.combinations(taken, 2) if a.meet(b)]


def test_a_label_stays_near_the_ring_on_a_large_canvas():
    d, = laid([Mark("point", Rect(100, 100, 1600, 800), text="Here")], [monitor()])
    assert placement.apart(d.label, Rect(890, 490, 20, 20)) < 120


@pytest.mark.parametrize("reach", [60, 400, 900])
@pytest.mark.parametrize("way", [w for w in itertools.product((-1, 0, 1), repeat=2) if w != (0, 0)])
def test_a_label_does_not_lie_on_its_arrow(way, reach):
    end = (960 + way[0] * reach, 500 + way[1] * reach)
    d, = laid([Mark("arrow", points=((960, 500), end), text="This one, please")], [monitor()])
    path = overlay.arrow_path(*overlay.points_of(d))
    line = [path.pointAtPercent(i / 300) for i in range(301)]
    assert not [p for p in line if d.label.holds(p.x(), p.y())]
    assert placement.apart(d.label, Rect(960, 500, 1, 1)) < 120


def test_a_mark_and_its_label_belong_to_one_monitor():
    left, right = monitor(-1920, 0, 1.0, "left"), monitor(0, 0, 2.0, "right")
    a, b = laid([Mark("box", Rect(-200, 500, 100, 30), text="Left"), Mark("box", Rect(5, 500, 100, 30), text="Right")],
                [left, right])
    assert (a.home, b.home) == (left, right)
    assert a.label.meet(left.rect) == a.label
    assert b.label.meet(right.rect) == b.label
    assert b.label.h > a.label.h  # in the scale of its own monitor
    far, = laid([Mark("box", Rect(-5000, 0, 10, 10), text="Gone")], [right, left])
    assert far.home == left  # the nearest


def test_a_long_text_gets_wider_before_it_leaves_the_screen():
    m = monitor(w=1000, h=600)
    d, = laid([Mark("point", Rect(500, 300, 20, 20), text="word " * 300)], [m])
    assert d.label.w > 600
    assert d.label.x >= 8
    assert d.label.y >= 8


def test_a_label_does_not_jump_between_equal_places():
    target, area = Rect(500, 500, 50, 50), Rect(0, 0, 1050, 1050)
    first = placement.beside(target, 100, 30, area)[1]
    other = (first + 1) % 4
    assert placement.beside(target, 100, 30, area, before=other)[1] == other


def test_a_label_without_room_beside_its_target_stays_near():
    target, around_it, far = Rect(900, 500, 50, 50), Rect(800, 400, 250, 250), Rect(100, 100, 50, 50)
    box, _ = placement.beside(target, 100, 30, Rect(0, 0, 1920, 1080), [far, around_it])
    assert not box.meet(around_it)
    assert placement.apart(box, target) < 200


def test_screens_are_found_by_their_place_or_name():
    def screen(name, x):
        return SimpleNamespace(name=lambda: name, geometry=lambda: QRect(x, 0, 100, 100))

    a, b = monitor(0, 0, name="DISPLAY1"), monitor(1920, 0, name="DISPLAY2")
    one, two, odd = screen("Some brand", 0), screen("Other brand", 1920), screen("DISPLAY2", 7)
    assert overlay.pair([one, two], [b, a]) == [(one, a), (two, b)]
    assert overlay.pair([odd], [a, b]) == [(odd, b)]
    assert overlay.pair([one], []) == []


# ---- following -----------------------------------------------------------------------------------------------------------------
@pytest.fixture
def show(monkeypatch):
    made = []
    monkeypatch.setattr(win32, "monitors", lambda: [monitor()])

    def make(where, *marks):
        o = Overlay(where)
        made.append(o)
        for m in marks or (Mark("box", Rect(100, 100, 50, 20), text="Here"),):
            o.show(m)
        return o

    yield make
    for o in made:
        o.clear()


def test_an_app_that_does_not_answer_only_hides_its_drawing(show):
    trouble = [None]

    def where(mark):
        if trouble[0]:
            raise trouble[0]
        return mark.rect

    o = show(where)
    until(o.shown)
    for exc in (Unreadable("busy"), OSError("gone"), RuntimeError("odd"), Unseen()):
        trouble[0] = exc
        until(lambda: not o.shown())
        assert o.drawn
        trouble[0] = None
        until(o.shown)


def test_a_drawing_hides_while_the_app_is_silent(show, monkeypatch):
    monkeypatch.setattr(overlay, "STALE_S", 0.2)
    answer = threading.Event()
    o = show(lambda mark: answer.wait(5) and mark.rect)
    until(lambda: not o.shown())
    answer.set()
    until(o.shown)


def test_a_drawing_goes_when_its_thing_goes_or_stays_out_of_sight(show, monkeypatch):
    o = show(lambda mark: None)
    until(lambda: not o.drawn)
    assert not o.sheets
    monkeypatch.setattr(overlay, "UNSEEN_S", 0.2)

    def unseen(mark):
        raise Unseen

    o = show(unseen)
    until(lambda: not o.drawn)


def test_a_drawing_follows_its_window(show):
    at = [Rect(0, 0, 500, 500)]
    o = show(lambda mark: at[0], Mark("box", Rect(100, 100, 50, 20), text="Here", hwnd=1, frame=Rect(0, 0, 500, 500)))
    until(lambda: o.drawn[0].label)
    before = o.drawn[0].label
    at[0] = Rect(300, 200, 500, 500)
    until(lambda: o.drawn[0].label == before._replace(x=before.x + 300, y=before.y + 200))


def test_a_label_leaves_the_bar_free(show):
    o = show(lambda mark: mark.rect)
    until(lambda: o.drawn[0].label)
    bar = o.drawn[0].label
    o.bar = lambda: bar
    until(lambda: not o.drawn[0].label.meet(bar))


def test_sheets_are_laid_anew_when_a_monitor_changes(show, monkeypatch):
    monkeypatch.setattr(overlay, "SCREENS_S", 0.05)
    hidden = []
    monkeypatch.setattr(overlay, "hide_from_capture", lambda widget, hide: hidden.append(hide))
    o = show(lambda mark: mark.rect)
    old = o.sheets[0]
    monkeypatch.setattr(win32, "monitors", lambda: [monitor(scale=1.5)])
    until(lambda: o.sheets and o.sheets[0] is not old)
    assert o.sheets[0].monitor.scale == 1.5
    assert o.sheets[0].isVisible()
    assert hidden == [True, True]
    monkeypatch.setattr(win32, "monitors", list)  # all of them are gone for a moment
    until(lambda: not o.sheets)
    assert o.drawn


def test_the_mouse_goes_through_and_the_keyboard_stays(show):
    o = show(lambda mark: mark.rect)
    for widget in (o.sheets[0], o.halo):
        for flag in (Qt.WindowType.WindowTransparentForInput, Qt.WindowType.WindowDoesNotAcceptFocus):
            assert widget.windowFlags() & flag
        assert widget.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)


# ---- looks -----------------------------------------------------------------------------------------------------------------------
def painted(mark, age=10.0):
    image = QImage(600, 400, QImage.Format.Format_RGB32)
    image.fill(QColor("#ffffff"))
    d, = laid([mark], [monitor(w=600, h=448)])
    d.born = time.monotonic() - age
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    overlay.paint(p, d, Rect(0, 0, 600, 400))
    p.end()
    return image


def test_words_can_be_read_whatever_colours_are_asked_for():
    for back, color in itertools.product(("", "#ffffff", "#ffff00", "#777777", "#ff4d8d", "nonsense"), ("", "#fefefe", "#000", "red")):
        ground, ink, _ = overlay.label_colors(Mark("text", text="x", back=back, color=color))
        assert theme.contrast(ground, ink) >= 4.4, (back, color)
    ground, ink, _ = overlay.label_colors(Mark("text", text="x", back="#ffffff", color="#b00020"))
    assert ink.name() == "#b00020"  # one that can be read is used


def test_a_contrast_theme_has_the_last_word(monkeypatch):
    monkeypatch.setattr(theme, "current", lambda: YELLOW)
    colors = {c.name() for c in overlay.label_colors(Mark("text", text="x", back="#ff0000", color="#00ff00"))}
    assert colors == {"#000000", "#ffffff"}
    image = painted(Mark("box", Rect(200, 100, 100, 40), color="#ff0000"))
    seen = {QColor(image.pixel(x, 120)).name() for x in range(180, 200)}
    assert "#ffff00" in seen
    assert "#ff0000" not in seen


def test_nothing_moves_when_animations_are_off(monkeypatch):
    mark = Mark("point", Rect(200, 100, 100, 40), text="Here")
    assert painted(mark, 0.05) != painted(mark, 10.3)
    monkeypatch.setattr(win32, "reduced_motion", lambda: True)
    assert painted(mark, 0.05) == painted(mark, 10.3)


# ---- the engine: where it is -------------------------------------------------------------------------------------------------------
@pytest.fixture
def form(desk):
    w = desk.window("Parcel", "shop.exe", Rect(100, 100, 800, 600))
    desk.add(w, "checkbox", "Gift wrap")
    desk.add(w, "button", "Save")
    return w


def named(desk, w, name):
    return next(c for c in desk.controls[w.hwnd] if c.name == name)


def change(desk, w, **more):
    i = next(i for i, o in enumerate(desk.stack) if o.hwnd == w.hwnd)
    desk.stack[i] = replace(desk.stack[i], **more)


@pytest.mark.parametrize("command", [["circle", "Save"], ["write", "Save", "here"], ["arrow", "Gift wrap", "Save"]], ids=" ".join)
def test_a_drawing_hides_behind_another_window_and_comes_back(rig, desk, form, command):
    assert rig(*command).ok
    mark = rig.stage.marks[-1]
    at = rig.engine.where(mark)
    call = desk.window("Call", "phone.exe", form.rect)
    with pytest.raises(Unseen):
        rig.engine.where(mark)
    desk.stack.remove(call)
    assert rig.engine.where(mark) == at
    change(desk, form, minimized=True)
    with pytest.raises(Unseen):
        rig.engine.where(mark)


def test_something_small_over_a_part_of_it_does_not_hide_it(rig, desk, form):
    rig("circle", "Save")
    save = named(desk, form, "Save").rect
    desk.window("", "shop.exe", Rect(save.center[0] - 5, save.y, 10, save.h), pid=form.pid)  # its tooltip
    assert rig.engine.where(rig.stage.marks[-1]) == save


def test_the_bar_does_not_hide_it(rig, desk, form):
    rig("circle", "Save")
    desk.window("Wingsuit", "wingsuit.exe", form.rect, pid=os.getpid())
    assert rig.engine.where(rig.stage.marks[-1])


def test_a_row_that_became_another_is_not_pointed_at(rig, desk, form):
    rig("circle", "Save")
    named(desk, form, "Save").name = "Delete"
    assert rig.engine.where(rig.stage.marks[-1]) is None


def test_scrolled_out_of_sight_is_not_gone(rig, desk, form):
    rig("circle", "Save")
    named(desk, form, "Save").offscreen = True
    with pytest.raises(Unseen):
        rig.engine.where(rig.stage.marks[-1])


def test_a_point_on_the_whole_screen_belongs_to_the_window_there(rig, desk, form):
    other = desk.window("Folder", "explorer.exe", Rect(1000, 100, 400, 400))
    desk.raise_(form.hwnd)
    rig("look", "--screen")
    scale = desk.pictures[-1]["rect"].w / 1568
    assert rig("circle", f"{round(1100 / scale)},{round(200 / scale)}").ok
    assert rig.stage.marks[-1].hwnd == other.hwnd


def test_another_conversation_does_not_draw_on_top_of_the_last_one(rig, desk, form):
    rig("circle", "Save")
    rig("box", "Save")
    assert not rig.stage.cleared
    rig.free()
    rig("look", who="b")
    rig("circle", "Save", who="b")
    assert rig.stage.cleared == 1


# ---- the engine: the person's click --------------------------------------------------------------------------------------------------
def waiting(rig, *argv):
    job = SimpleNamespace(reply=None)

    def run():
        job.reply = rig(*argv)

    threading.Thread(target=run, daemon=True).start()
    until(lambda: rig.stage.guided)
    time.sleep(0.05)
    return job


def click(rig, point, hwnd):
    rig.watcher.last_click = (time.monotonic(), *point, hwnd)
    time.sleep(0.15)


def test_only_a_click_on_the_thing_itself_counts(rig, desk, form):
    save = named(desk, form, "Save").rect
    job = waiting(rig, "point", "Save", "here", "--wait", "5")
    other = desk.window("Mail", "mail.exe", Rect(1000, 0, 100, 100))
    dialog = desk.window("Options", "shop.exe", Rect(1200, 0, 100, 100), pid=form.pid, owner=form.hwnd)
    for point, hwnd in ((save.center, other.hwnd), (save.center, dialog.hwnd), (save.center, 0),
                        ((save.x - 3, save.y), form.hwnd), ((save.x, save.bottom + 2), form.hwnd)):
        click(rig, point, hwnd)
        assert job.reply is None, (point, hwnd)
    click(rig, save.center, form.hwnd)
    until(lambda: job.reply)
    assert 'The person clicked "Save".' in job.reply.text


def test_a_click_in_an_open_list_counts_though_the_list_is_gone(rig, desk, form, monkeypatch):
    menu = desk.window("", "shop.exe", Rect(200, 300, 100, 100), pid=form.pid)
    desk.popups.add(menu.hwnd)
    monkeypatch.setattr(win32, "foreground", lambda: form.hwnd)
    item = desk.add(menu, "item", "Large")
    rig("look")
    job = waiting(rig, "point", "Large", "here", "--wait", "5")
    desk.stack.remove(menu)
    click(rig, item.rect.center, menu.hwnd)
    until(lambda: job.reply)
    assert "The person clicked" in job.reply.text


def test_it_follows_what_it_waits_for(rig, desk, form):
    job = waiting(rig, "point", "Save", "here", "--wait", "5")
    save = named(desk, form, "Save")
    before = save.rect.center
    save.rect = save.rect._replace(x=500, y=500)
    time.sleep(0.4)
    click(rig, before, form.hwnd)
    assert job.reply is None
    click(rig, save.rect.center, form.hwnd)
    until(lambda: job.reply)
    assert "The person clicked" in job.reply.text


def test_a_point_in_a_picture_moves_with_its_window(rig, desk, form):
    rig("look", "--picture")
    job = waiting(rig, "point", "300,200", "here", "--wait", "5")
    change(desk, form, rect=form.rect._replace(x=form.rect.x + 200))
    time.sleep(0.4)
    click(rig, (400, 300), form.hwnd)
    assert job.reply is None
    click(rig, (600, 300), form.hwnd)
    until(lambda: job.reply)
    assert "The person clicked" in job.reply.text


@pytest.mark.parametrize("gone", ["control", "window"])
def test_waiting_ends_when_the_thing_is_gone(rig, desk, form, monkeypatch, gone):
    monkeypatch.setattr(engine, "LOST_S", 0.3)
    job = waiting(rig, "point", "Save", "here", "--wait", "20")
    cleared = rig.stage.cleared
    desk.window("Mail", "mail.exe", Rect(1000, 0, 100, 100))
    desk.remove(named(desk, form, "Save")) if gone == "control" else desk.stack.remove(form)
    until(lambda: job.reply)
    assert job.reply.reason == "target_changed"
    assert "had not clicked it" in job.reply.text
    assert rig.stage.cleared == cleared + 1


def test_an_app_that_is_busy_for_a_moment_does_not_end_the_wait(rig, desk, form):
    job = waiting(rig, "point", "Save", "here", "--wait", "5")
    refresh, rig.engine.reader.refresh = rig.engine.reader.refresh, lambda c: (_ for _ in ()).throw(Unreadable("busy"))
    time.sleep(0.5)
    assert job.reply is None
    rig.engine.reader.refresh = refresh
    click(rig, named(desk, form, "Save").rect.center, form.hwnd)
    until(lambda: job.reply)
    assert "The person clicked" in job.reply.text


def test_the_watcher_notes_the_window_of_a_click(monkeypatch):
    monkeypatch.setattr(win32, "cursor", lambda: (-5, 7))
    monkeypatch.setattr(win32, "under", lambda x, y: 42 if (x, y) == (-5, 7) else 0)
    w = watch.Watcher(lambda: None)
    w.mouse(watch.RAWMOUSE(usButtonFlags=1))
    assert w.last_click[1:] == (-5, 7, 42)
