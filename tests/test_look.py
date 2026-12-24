"""Looks: contrast, names, sizes, the keyboard, and what changes with the theme."""

from __future__ import annotations

import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import itertools
import re
import time
from pathlib import Path

import pytest
from gallery import THEMES, WORDS, YELLOW, gallery
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget

from wingsuit import bar as bar_module
from wingsuit import theme, win32
from wingsuit.bar import Bar, Question
from wingsuit.config import DEFAULTS, MODES
from wingsuit.controls import STATES, TARGET, Button, Chip, IconButton, Spinner, Status
from wingsuit.review import Review
from wingsuit.settings import Settings


@pytest.fixture(scope="module")
def qt():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def ordinary(monkeypatch):
    """Whatever this PC is set to."""
    monkeypatch.setattr(win32, "high_contrast", lambda: False)
    monkeypatch.setattr(win32, "reduced_motion", lambda: False)
    monkeypatch.setattr(win32, "activate", lambda hwnd, timeout=0: True)


@pytest.fixture
def bar(qt):
    b = Bar()
    b.describe("ask", "window", "", "low", "ctrl+alt+space")
    b.show()
    yield b
    b.hide()
    b.deleteLater()


@pytest.fixture
def settings(qt, monkeypatch):
    monkeypatch.setattr("wingsuit.settings.microphones", list)
    window = Settings(dict(DEFAULTS))
    window.show()
    yield window
    window.hide()
    window.deleteLater()


def luminance(color):
    def part(v):
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    c = QColor(color)
    return 0.2126 * part(c.redF()) + 0.7152 * part(c.greenF()) + 0.0722 * part(c.blueF())


def contrast(a, b):
    light, dark = sorted((luminance(a), luminance(b)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


# ---- colours ---------------------------------------------------------------------------------------------------------------
def test_contrast_is_measured_right():
    assert contrast("#000000", "#ffffff") == pytest.approx(21)
    assert contrast("#777777", "#ffffff") == pytest.approx(4.48, abs=0.01)


@pytest.mark.parametrize("name", THEMES)
def test_everything_can_be_told_apart(name):
    t = THEMES[name]
    for surface in (t.back, t.raised):
        for role in ("ink", "muted", "accent", "running", "waiting", "stop", "success"):
            assert contrast(getattr(t, role), surface) >= 4.5, (role, surface)
        for role in ("edge", "focus"):
            assert contrast(getattr(t, role), surface) >= 3, (role, surface)
    assert contrast(t.on_accent, t.accent) >= 4.5
    assert contrast(t.back, t.ink) >= 4.5  # the main button under the mouse
    if not t.plain:
        assert contrast(t.muted, t.hair) >= 4.5  # the main button while it is disabled


def test_no_colour_is_written_down_outside_the_theme():
    source = Path(bar_module.__file__).parent
    for name in ("bar", "settings", "controls"):
        assert not re.findall(r"#[0-9a-fA-F]{6}\b", (source / f"{name}.py").read_text(encoding="utf-8")), name


def test_a_contrast_theme_uses_only_the_colours_of_windows(monkeypatch):
    colors = {5: "#000000", 8: "#ffffff", 13: "#ffff00", 14: "#000000"}
    monkeypatch.setattr(win32, "high_contrast", lambda: True)
    monkeypatch.setattr(win32, "system_color", colors.__getitem__)
    assert theme.current() == YELLOW
    assert set(vars(theme.current()).values()) == {*colors.values(), True}


def test_windows_answers():
    assert re.fullmatch(r"#[0-9a-f]{6}", win32.system_color(5))
    assert contrast(win32.system_color(5), win32.system_color(8)) > 3


def test_a_change_of_the_theme_shows_at_once(bar, settings, monkeypatch):
    for window in (bar, settings):
        watch = window.findChild(theme.Watch)
        monkeypatch.setattr(theme, "current", lambda: YELLOW)
        watch.check()
        assert "#ffff00" in window.styleSheet()
        monkeypatch.setattr(theme, "current", lambda: theme.LIGHT)
        watch.check()
        assert "#ffff00" not in window.styleSheet()
        told = []
        watch.changed.connect(lambda told=told: told.append(1))
        watch.check()
        assert not told  # nothing changed


def test_the_watch_looks_by_itself(bar, monkeypatch):
    monkeypatch.setattr(theme, "current", lambda: YELLOW)
    end = time.monotonic() + 4
    while "#ffff00" not in bar.styleSheet():
        assert time.monotonic() < end
        QApplication.processEvents()
        time.sleep(0.02)


def test_the_bar_has_no_coloured_frame_while_it_works(bar, monkeypatch):
    monkeypatch.setattr(theme, "current", lambda: theme.LIGHT)
    bar.rest()
    bar.working("Clicking Save")
    image, middle = bar.grab().toImage(), bar.height() // 2
    edge = [QColor(image.pixel(x, middle)) for x in range(bar_module.MARGIN - 2, bar_module.MARGIN + 4)]
    assert all(c.saturation() < 30 for c in edge)


# ---- names, sizes, keyboard ------------------------------------------------------------------------------------------------
def test_every_button_has_a_name_and_is_large_enough(bar, settings):
    bar.working("Clicking Save")
    bar.ask(Question(Review("send", "Click Send", "Mail", editable=True)))
    bar.mode_button.pick("show")
    assert bar.mode_button.accessibleName() == f"What it may do: {MODES['show']}"
    for window in (bar, settings):
        buttons = [b for b in window.findChildren(QPushButton) if b.isVisible()]
        assert buttons
        for b in buttons:
            assert (b.accessibleName() or b.text()).strip(), b.objectName()
            assert min(b.width(), b.height()) >= TARGET, (b.text() or b.accessibleName(), b.size())
    for box in (settings.shortcut, settings.scope, settings.private, settings.instructions):
        assert box.accessibleName()


def test_tab_reaches_every_button_of_the_bar(bar):
    bar.working("Clicking Save")
    bar.ask(Question(Review("send", "Click Send", "", editable=True)))
    bar.yes.setEnabled(True)
    bar.field.setPlainText("Hi")
    bar.activateWindow()
    QTest.qWaitForWindowActive(bar)
    bar.field.setFocus()
    seen = []
    for _ in range(30):
        QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
        seen.append(QApplication.focusWidget())
    missing = [b.text() or b.accessibleName() for b in bar.findChildren(QPushButton) if b.isVisible() and b not in seen]
    assert not missing


@pytest.mark.parametrize("kind", ["main", "quiet", "chip"])
@pytest.mark.parametrize("name", THEMES)
def test_the_keyboard_is_seen_and_a_click_does_not_take_it(qt, monkeypatch, name, kind):
    t = THEMES[name]
    monkeypatch.setattr(theme, "current", lambda: t)
    page = QWidget()
    page.setStyleSheet(theme.style(t) + f"QWidget {{ background: {t.back}; }}")
    column, first, button = QVBoxLayout(page), Button("First"), Button("Send request", kind)
    column.addWidget(first)
    column.addWidget(button)
    page.show()
    page.activateWindow()
    QTest.qWaitForWindowActive(page)
    first.setFocus()

    def at(x):
        return QColor(button.grab().toImage().pixel(x, button.height() // 2)).name()

    before = at(1)
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert not button.hasFocus()
    button.setFocus()
    assert (at(0), at(1)) == (t.focus, t.focus)  # two pixels
    assert at(2) == at(3) == t.back  # and a gap
    assert before != t.focus or kind == "main"
    page.hide()


def test_space_presses_and_a_disabled_button_does_nothing(qt):
    pressed = []
    button = Button("Save")
    button.clicked.connect(lambda: pressed.append(1))
    QTest.keyClick(button, Qt.Key.Key_Space)
    assert pressed == [1]
    button.setEnabled(False)
    QTest.keyClick(button, Qt.Key.Key_Space)
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert pressed == [1]


def test_a_chip_offers_its_choices(qt):
    chosen = []
    chip = Chip("What it may do", {"a": "Ask", "b": "Act"}, {"a": "first", "b": "at once"}, before="It: ")
    chip.chosen.connect(chosen.append)
    chip.pick("a")
    chip.menu().actions()[1].trigger()
    assert chosen == ["b"]
    assert chip.text() == "It: Ask ▾"  # whoever listens decides whether it changes
    assert "at once" in chip.menu().actions()[1].text()


# ---- states ------------------------------------------------------------------------------------------------------------------
def test_each_state_has_a_shape_and_a_name_of_its_own(qt):
    assert set(WORDS) == set(STATES)
    assert len({shape for shape, _, _ in STATES.values()}) == len(STATES)
    assert len({name for _, _, name in STATES.values()}) == len(STATES)
    status = Status()
    status.show()
    for state, (_, _, name) in STATES.items():
        status.tell(state, WORDS[state])
        assert status.accessibleName() == f"{name}: {WORDS[state]}"
        assert status.spinner.isVisible() == (state == "running")
        assert status.sign.isVisible() == (state != "running")
        assert not status.grab().isNull()
    status.hide()


def test_the_bar_shows_the_state_it_is_in(bar):
    bar.working("Clicking Save")
    assert bar.now.state == "running"
    bar.held("Paused.")
    assert bar.now.state == "paused"
    bar.halted("Stopped.")
    assert bar.now.state == "stopped"
    bar.working("Going on")
    assert bar.now.state == "running"


def test_nothing_turns_when_animations_are_off(qt, monkeypatch):
    spinner = Spinner()
    spinner.show()
    assert spinner.moving()
    monkeypatch.setattr(win32, "reduced_motion", lambda: True)
    spinner._next()
    assert not spinner.moving()
    spinner.hide()
    spinner.show()
    assert not spinner.moving()
    assert not spinner.grab().isNull()
    spinner.hide()


# ---- layout --------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("width", [360, 480, 620])
@pytest.mark.parametrize("name", THEMES)
def test_long_words_stay_inside_and_nothing_overlaps(qt, monkeypatch, name, width):
    monkeypatch.setattr(theme, "current", lambda: THEMES[name])
    monkeypatch.setattr(theme, "FONT", '"Segoe UI"')
    page = gallery(width)
    page.show()
    QApplication.processEvents()
    parts = [w for w in page.findChildren(QWidget) if w.isVisible() and isinstance(w, (QPushButton, QLabel, Status))
             and w.parent() is page]
    assert len(parts) > 20
    if width >= 480:
        assert all(page.rect().contains(w.geometry()) for w in parts)
    assert not [(a, b) for a, b in itertools.combinations(parts, 2) if a.geometry().intersects(b.geometry())]
    assert all(w.width() <= page.width() for w in page.findChildren(Status))
    page.hide()


def test_a_chip_without_room_is_cut_and_an_action_is_not(qt):
    chip = Chip("Mode", {"a": "A name that is much too long for this"}, {"a": ""})
    chip.pick("a")
    page = QWidget()
    line = QVBoxLayout(page)
    line.setContentsMargins(0, 0, 0, 0)
    line.addWidget(chip)
    page.resize(100, 40)
    page.show()
    QApplication.processEvents()
    assert chip.sizeHint().width() > 100
    assert chip.width() == 100  # it gives way, and does not push the window wider
    page.hide()
    action = Button("Paketanforderung jetzt absenden", "main")
    assert action.minimumSizeHint().width() == action.sizeHint().width()
    assert IconButton("mic", "Talk", 20).width() == TARGET


@pytest.mark.parametrize("name", THEMES)
def test_a_disabled_button_can_be_read_and_does_not_stand_out(qt, monkeypatch, name):
    t = THEMES[name]
    monkeypatch.setattr(theme, "current", lambda: t)
    page = QWidget()
    page.setStyleSheet(theme.style(t))
    send = IconButton("send", "Send", kind="main")
    send.setParent(page)
    send.tint(t.on_accent)
    send.setEnabled(False)
    page.show()
    image = send.grab().toImage()
    colors = {QColor(image.pixel(x, y)).name() for x in range(8, 28) for y in range(8, 28)}
    surface = QColor(image.pixel(8, 28)).name()
    assert surface == (t.back if t.plain else t.hair)
    assert max(contrast(c, surface) for c in colors) >= 4.4  # the arrow, whose edges are blended
    page.hide()


def test_a_placeholder_can_be_read(bar, settings, monkeypatch):
    monkeypatch.setattr(theme, "current", lambda: theme.LIGHT)
    bar.retheme()
    settings.retheme()
    QApplication.processEvents()
    for box in (bar.field, settings.instructions, settings.model.lineEdit()):
        assert box.palette().color(QPalette.ColorRole.PlaceholderText).name() == theme.LIGHT.muted
