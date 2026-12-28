"""Opening programs, files and addresses: when the wait ends, and what is said about it."""

from __future__ import annotations

import threading
import time
from dataclasses import replace

import pytest

from wingsuit import apps, engine
from wingsuit.apps import App, Apps


class FakeApps:
    def __init__(self) -> None:
        self.by = "browser.exe"
        self.starts = lambda: None

    def handler(self, what):
        return self.by

    def find(self, text):
        return App("Paint", "paint") if text == "Paint" else None

    def doubt(self, text):
        return text == "editor"

    def start(self, app):
        self.starts()


@pytest.fixture
def opens(rig, monkeypatch):
    """What Windows does a moment after it was asked to open something."""
    rig.engine.apps = rig.apps = FakeApps()
    monkeypatch.setattr(engine, "SHOWS_S", 0.8)
    monkeypatch.setattr(engine, "OPENS_S", 1.6)
    asked = []

    def then(*steps):
        """*steps*: seconds after it was asked, and what happens then."""
        def go(name=""):
            asked.append(name)
            for after, happens in steps:
                threading.Timer(after, happens).start()
        monkeypatch.setattr(engine.os, "startfile", go)
        rig.apps.starts = go
        return asked

    return then


def called(desk, w, title):
    def change():
        desk.stack = [replace(x, title=title) if x.hwnd == w.hwnd else x for x in desk.stack]
    return change


def timed(rig, *argv):
    began = time.monotonic()
    reply = rig(*argv)
    return reply, time.monotonic() - began


def test_an_address_in_the_browser_that_is_in_front_does_not_wait_for_a_new_window(rig, desk, opens):
    page = desk.window("News - Browser", "Browser.exe")
    asked = opens((0.1, called(desk, page, "example.com")), (0.2, called(desk, page, "Example - Browser")))
    reply, took = timed(rig, "open", "www.example.com")
    assert asked == ["https://www.example.com"]
    assert reply.ok and "Opened https://www.example.com." in reply.text
    assert "Example - Browser" in reply.text  # it waited for the name of the page, not only for the first change
    assert took < 0.8


def test_a_browser_behind_other_windows_comes_to_the_front(rig, desk, opens):
    page = desk.window("News - Browser", "browser.exe")
    desk.window("Notes")
    opens((0.05, called(desk, page, "Example - Browser")))
    reply, took = timed(rig, "open", "https://example.com")
    assert "Opened" in reply.text and desk.stack[0].hwnd == page.hwnd
    assert took < 1.4


def test_a_change_in_another_program_is_not_the_page(rig, desk, opens):
    desk.window("News - Browser", "browser.exe")
    music = desk.window("Song one", "music.exe")
    opens((0.05, called(desk, music, "Song two")))
    reply, _ = timed(rig, "open", "https://example.com")
    assert "shows a change yet" in reply.text
    assert "Opened" not in reply.text


def test_it_does_not_say_that_a_page_is_there_when_nothing_shows_it(rig, desk, opens):
    desk.window("News - Browser", "browser.exe")
    opens()
    reply, took = timed(rig, "open", "https://example.com")
    assert "no window of browser.exe shows a change yet" in reply.text
    assert took < 1.2


def test_a_browser_that_is_not_running_gets_the_time_to_start(rig, desk, opens):
    desk.window("Notes")
    opens((1.1, lambda: desk.window("Example - Browser", "browser.exe")))
    reply, _ = timed(rig, "open", "https://example.com")
    assert "Opened https://example.com." in reply.text


def test_a_private_window_is_not_brought_to_the_front(rig, desk, opens):
    page = desk.window("Vault - Browser", "browser.exe")
    front = desk.window("Notes")
    opens((0.05, called(desk, page, "Bitwarden - Browser")))
    reply, _ = timed(rig, "open", "https://example.com")
    assert desk.stack[0].hwnd == front.hwnd
    assert "Bitwarden" not in reply.text


def test_a_program_is_there_with_its_window(rig, desk, opens):
    desk.window("Notes")
    opens((0.1, lambda: desk.window("Untitled - Paint", "paint.exe")))
    reply, took = timed(rig, "open", "Paint")
    assert "Opened Paint." in reply.text and took < 0.9


def test_stop_ends_the_wait(rig, desk, opens):
    desk.window("Notes")
    opens((0.1, rig.engine.stop))
    reply, took = timed(rig, "open", "Paint")
    assert not reply.ok and reply.reason == "stopped" and took < 0.5


def test_programs_and_unknown_things_have_no_handler():
    find = Apps.handler
    assert find(None, r"C:\tools\setup.exe") == find(None, r"C:\folder") == find(None, r"C:\x.no-such-type-of-file") == ""


@pytest.mark.parametrize(("names", "wanted", "doubt"), [
    (["Video Editor", "Registry Editor"], "editor", True),
    (["Google Chrome"], "chrome", False),
    (["Google Chrome", "Chrome Remote Desktop"], "chrome", True),
    (["Chrome", "Chrome Remote Desktop"], "chrome", False),
    (["DaVinci Resolve", "DaVinci Resolve Project Server", "Uninstall Resolve"], "resolve", False),
    (["Paint", "Paint 3D"], "paint", False),
    (["Calculator"], "calc", False),
    ([], "paint", False),
])
def test_a_word_that_several_programs_have_is_no_name(names, wanted, doubt):
    assert apps.doubt([App(n, n) for n in names], wanted) is doubt


def test_without_a_model_no_program_is_guessed(opens, rig):
    reply = rig.engine.run(["open", "editor"], "bar", at_once=True)
    assert not reply.ok and reply.reason == "unclear"
