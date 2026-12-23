"""The small parts: labels, keys, the person's input, pictures, settings, programs."""

from __future__ import annotations

import json
import sys
import threading
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from wingsuit import capture, config, inputs, safety, voice, watch, win32
from wingsuit.apps import App, best
from wingsuit.capture import Picture
from wingsuit.inputs import ALT, CTRL, ENTER, SHIFT, WIN, BadKey, Hands, parse_chord
from wingsuit.watch import RAWKEYBOARD, RAWMOUSE, Watcher
from wingsuit.win32 import TAG, Rect


# ---- which labels are asked about --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("label", ["Send", "Send now", "Submit", "Pay $20", "Place your order", "Delete", "Don't save",
                                   "Delete permanently", "Kirim", "Hapus", "Löschen", "删除", "送信する", "Post", "Buy now"])
def test_risky_labels(label):
    assert safety.risky_label(label)


@pytest.mark.parametrize("label", ["Save", "Search", "Cancel", "Open", "Sender", "Postal code", "Next", "OK", "Yes", "",
                                   "Paint", "Payroll 2026.xlsx", "Settings"])
def test_ordinary_labels(label):
    assert not safety.risky_label(label)


def test_ok_is_risky_only_next_to_a_warning():
    assert safety.risky_label("OK", ["3 files will be deleted"])
    assert not safety.risky_label("OK", ["The file was saved"])


@pytest.mark.parametrize(("keys", "exe", "title", "field", "sends"), [
    ([ENTER], "Telegram.exe", "Ana", "Write a message", True),
    ([ENTER], "Telegram.exe", "Ana", "Search", False),
    ([ENTER], "chrome.exe", "WhatsApp - Google Chrome", "Type a message", True),
    ([ENTER], "notepad.exe", "letter.txt", "", False),
    ([CTRL, ENTER], "chrome.exe", "Inbox - Gmail", "Message body", True),
    ([CTRL, ENTER], "excel.exe", "Budget", "", False),
])
def test_keys_that_send(keys, exe, title, field, sends):
    assert safety.keys_send(keys, exe, title, field) is sends


def test_the_delete_key_counts_only_among_files():
    assert safety.keys_delete([0x2E], "explorer.exe")
    assert safety.keys_delete([SHIFT, 0x2E], "Explorer.EXE")
    assert not safety.keys_delete([0x2E], "winword.exe")


# ---- keys and text -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("text", "keys"), [
    ("enter", [ENTER]), ("Ctrl+Shift+End", [CTRL, SHIFT, 0x23]), ("alt-f4", [ALT, 0x73]), ("win", [WIN]),
    ("ctrl++", [CTRL, 0xBB]), ("shift+ctrl+shift+f5", [SHIFT, CTRL, 0x74]), ("ctrl+a", [CTRL, 0x41]),
])
def test_chords(text, keys):
    assert parse_chord(text) == keys


@pytest.mark.parametrize("text", ["", "ctrl+a+b", "entr", "ctrl+wrong"])
def test_chords_that_are_none(text):
    with pytest.raises(BadKey):
        parse_chord(text)


def test_text_is_sent_as_characters_and_all_of_it_is_marked_as_ours():
    events = inputs.text_events("é😀\n")
    assert [e.ki.wScan for e in events[:6]] == [0xE9, 0xE9, 0xD83D, 0xD83D, 0xDE00, 0xDE00]
    assert [e.ki.wVk for e in events[6:]] == [ENTER, ENTER]
    assert all(e.ki.dwExtraInfo == TAG for e in events)


def test_letters_reach_the_app_before_an_emoji_does(monkeypatch):
    happened = []
    monkeypatch.setattr(win32, "send", lambda *events: happened.append(len(events) // 2) or len(events))
    monkeypatch.setattr(inputs.time, "sleep", happened.append)
    Hands().write("Rustandi 😀👍!")
    assert happened == [6, 0.008, 3, 0.008, 0.05, 4, 0.008, 1, 0.008]


@pytest.mark.parametrize("screen", [Rect(0, 0, 3840, 2160), Rect(-1920, -200, 5760, 2360), Rect(0, 0, 1366, 768)])
def test_every_pixel_is_reached_exactly(monkeypatch, screen):
    monkeypatch.setattr(win32, "virtual_screen", lambda: screen)
    for x in range(screen.x, screen.right, 7):
        sent = inputs.mouse_event(inputs.ABSOLUTE, x, screen.y).mi.dx
        assert (sent * screen.w) // 65536 + screen.x == x


def test_an_interrupted_drag_lets_go_of_the_button(monkeypatch):
    sent = []
    monkeypatch.setattr(win32, "send", lambda *events: sent.extend(events) or len(events))
    monkeypatch.setattr(win32, "cursor", lambda: (0, 0))
    hands = Hands(pace=0)
    gates = []

    def gate():
        gates.append(True)
        if len(gates) > 3:
            raise RuntimeError("stop")

    hands.gate = gate
    with pytest.raises(RuntimeError):
        hands.drag((10, 10), (200, 200))
    assert sent[-1].mi.dwFlags == inputs.BUTTONS["left"][1]


def test_held_keys_are_let_go_when_a_click_is_stopped(monkeypatch):
    sent = []
    monkeypatch.setattr(win32, "cursor", lambda: (5, 5))

    def send(*events):
        sent.extend(events)
        return 0 if events[0].type == 0 and events[0].mi.dwFlags == inputs.BUTTONS["left"][0] else len(events)

    monkeypatch.setattr(win32, "send", send)
    with pytest.raises(OSError, match="did not accept"):
        Hands(pace=0).click(5, 5, hold=[CTRL])
    assert (sent[-1].ki.wVk, sent[-1].ki.dwFlags & inputs.KEY_UP) == (CTRL, inputs.KEY_UP)


# ---- noticing the person ---------------------------------------------------------------------------------------------------
@pytest.fixture
def watcher(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(watch.time, "monotonic", lambda: clock[0])
    stops, hot = [], []
    w = Watcher(lambda: stops.append(clock[0]), hot.append)
    w.clock, w.stops, w.hot = clock, stops, hot
    return w


def press(w, vk, at, up=False, extra=0):
    w.clock[0] = 100 + at
    w.key(RAWKEYBOARD(VKey=vk, Flags=1 if up else 0, ExtraInformation=extra))


def test_esc_twice_stops_and_once_does_not(watcher):
    press(watcher, 0x1B, 1.0)
    press(watcher, 0x1B, 1.1, up=True)
    assert not watcher.stops
    press(watcher, 0x1B, 1.5)
    assert watcher.stops == [101.5]


def test_a_watcher_that_could_not_start_says_so(monkeypatch):
    refused = Watcher(lambda: None)
    assert refused.problem
    monkeypatch.setattr(refused, "_watch", lambda: None)
    refused.run()
    assert refused.problem
    ended = Watcher(lambda: None)
    monkeypatch.setattr(ended, "_watch", lambda: setattr(ended, "problem", ""))
    ended.run()
    assert "ended" in ended.problem


def test_esc_held_down_slowly_or_with_a_key_between_is_not_twice(watcher):
    for i in range(10):
        press(watcher, 0x1B, 1 + i * 0.03)  # repeats while it is held
    press(watcher, 0x1B, 1.4, up=True)
    press(watcher, 0x1B, 5.0)
    press(watcher, 0x1B, 5.1, up=True)
    press(watcher, 0x41, 5.2)
    press(watcher, 0x1B, 5.3)
    assert not watcher.stops


def test_wingsuits_own_input_is_not_the_person(watcher):
    press(watcher, 0x1B, 1.0, extra=TAG)
    press(watcher, 0x1B, 1.2, extra=TAG)
    watcher.mouse(RAWMOUSE(lLastX=500, usButtonFlags=1, ulExtraInformation=TAG))
    assert watcher.last_input == 0
    assert not watcher.stops


def test_a_bump_is_not_taking_over_but_a_move_is(watcher):
    watcher.clock[0] = 1.0
    watcher.mouse(RAWMOUSE(lLastX=3, lLastY=2))
    assert watcher.last_input == 0
    watcher.mouse(RAWMOUSE(lLastX=9))
    assert watcher.last_input == 1.0
    watcher.clock[0] = 2.0
    watcher.mouse(RAWMOUSE(usFlags=1, lLastX=30000))  # a pen or a touch screen
    assert watcher.last_input == 2.0


def test_letting_go_of_the_shortcut_is_reported(watcher):
    watcher._hot_vk, watcher._hot_down = 0x20, True
    press(watcher, 0x20, 1.0, up=True)
    press(watcher, 0x20, 1.1, up=True)
    assert watcher.hot == [False]


# ---- pictures --------------------------------------------------------------------------------------------------------------
def test_a_point_in_a_picture_follows_the_window(monkeypatch):
    monkeypatch.setattr(win32, "frame", lambda hwnd: Rect(300, 50, 1000, 500))
    picture = Picture(b"", (500, 250), Rect(100, 100, 1000, 500), 7, Rect(100, 100, 1000, 500))
    assert picture.to_screen(0, 0) == (301, 51)
    assert picture.to_screen(499, 249) == (1299, 549)


def test_hidden_parts_are_black_and_large_pictures_shrink(monkeypatch):
    monkeypatch.setattr(win32, "virtual_screen", lambda: Rect(0, 0, 4000, 2000))
    monkeypatch.setattr(capture, "grab", lambda rect: Image.new("RGB", (rect.w, rect.h), "white"))
    picture = capture.take(Rect(0, 0, 4000, 2000), hide=[Rect(0, 0, 2000, 5000)])
    import io
    image = Image.open(io.BytesIO(picture.data))
    assert image.size == picture.size == (1568, 784)
    assert max(image.getpixel((200, 200))) < 20
    assert min(image.getpixel((1200, 200))) > 235


# ---- settings and programs ---------------------------------------------------------------------------------------------------
def test_settings_come_back_and_only_changes_are_written(monkeypatch, tmp_path):
    monkeypatch.setenv("WINGSUIT_HOME", str(tmp_path))
    assert config.load() == config.DEFAULTS
    config.save({**config.DEFAULTS, "effort": "medium"})
    assert json.loads((tmp_path / "config.json").read_text(encoding="utf-8")) == {"effort": "medium"}
    assert config.load()["effort"] == "medium"


@pytest.mark.parametrize("text", ["", "[1, 2]", '{"mode": "reckless", "pace": 3, "unknown": 1, "speak": "yes"}'])
def test_a_damaged_settings_file_does_not_stop_the_app(monkeypatch, tmp_path, text):
    monkeypatch.setenv("WINGSUIT_HOME", str(tmp_path))
    (tmp_path / "config.json").write_text(text, encoding="utf-8")
    assert config.load() == config.DEFAULTS


def test_programs_are_found_by_the_names_people_use():
    apps = [App(n, n) for n in ("Visual Studio Code", "Visual Studio 2026", "Uninstall Paint", "Paint", "Paint 3D",
                                "Notepad++", "Notepad", "Word", "WordPad", "Microsoft Edge")]
    assert best(apps, "vs code").name == "Visual Studio Code"
    assert best(apps, "paint").name == "Paint"
    assert best(apps, "Notepad").name == "Notepad"
    assert best(apps, "edge").name == "Microsoft Edge"
    assert best(apps, "photoshop") is None


class FakeMicrophones:
    """Stands in for the sounddevice module."""
    PortAudioError = OSError

    def __init__(self):
        self.made = []

    def InputStream(self, *_, callback):
        stream = SimpleNamespace(on=False, closed=threading.Event(), callback=callback)
        stream.start = lambda: setattr(stream, "on", True)
        stream.stop = stream.abort = lambda: setattr(stream, "on", False)
        stream.close = stream.closed.set
        self.made.append(stream)
        return stream


def test_the_microphone_is_let_go_and_what_it_heard_forgotten(monkeypatch):
    microphones = FakeMicrophones()
    monkeypatch.setitem(sys.modules, "sounddevice", microphones)
    ear, sound = voice.Ear(lambda level: None), np.ones((4, 1), np.float32)
    ear.start()
    microphones.made[0].callback(sound, 4, None, None)
    ear.drop()
    assert microphones.made[0].closed.wait(2)
    assert not len(ear.stop())
    ear.start("", lambda: False)  # stopped while the microphone was starting
    assert microphones.made[1].closed.is_set()
    assert not len(ear.stop())
    ear.start()
    microphones.made[2].callback(sound, 4, None, None)
    assert not len(ear.stop(lambda: False))  # a recording that was stopped does not take that of the next one
    assert len(ear.stop()) == 4
    assert microphones.made[2].closed.is_set()


def test_nothing_is_downloaded_without_telling(monkeypatch):
    asked = []

    def download(size, local_files_only=False):
        asked.append(local_files_only)
        if local_files_only:
            raise FileNotFoundError
        return "folder"

    # Stands in for the real one, which is only there with the voice extra.
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(
        download_model=download, WhisperModel=lambda folder, **options: folder))
    ear, told = voice.Ear(lambda level: None), []
    ear.load("small")
    assert asked == [True]
    ear.load("small", told.append)
    assert asked == [True, True, False]
    assert "about 480 MB" in told[0]
    ear.load("small", told.append)
    assert len(asked) == 3


@pytest.mark.parametrize(("source", "place"), [
    ({"url": "file:///D:/code/wingsuit", "dir_info": {}}, "D:/code/wingsuit[voice]"),
    ({"url": "https://github.com/Rustandi/wingsuit", "vcs_info": {"vcs": "git", "commit_id": "0" * 40}},
     "wingsuit[voice] @ git+https://github.com/Rustandi/wingsuit"),
])
def test_the_hint_about_voice_names_the_place_wingsuit_came_from(monkeypatch, source, place):
    installed = SimpleNamespace(read_text=lambda name: json.dumps(source))
    monkeypatch.setattr(voice.metadata, "distribution", lambda name: installed)
    assert f'Run `uv tool install "{place}"`' in voice.not_installed()


def test_the_hint_about_voice_never_sends_anybody_to_pypi(monkeypatch):
    monkeypatch.setattr(voice.metadata, "distribution", lambda name: 1 / 0)
    assert "uv tool install" not in voice.not_installed()
