"""The mouse and the keyboard on a make-believe PC: what goes down comes up again, whatever goes wrong."""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from wingsuit import inputs, win32
from wingsuit.inputs import ALT, CTRL, ENTER, ESC, SHIFT, Hands
from wingsuit.win32 import TAG, Rect

SCREEN = Rect(0, 0, 3840, 2160)
LEFT_DOWN, LEFT_UP = inputs.BUTTONS["left"]
RIGHT_DOWN, RIGHT_UP = inputs.BUTTONS["right"]
DOWNS = {down: name for name, (down, _) in inputs.BUTTONS.items()}
UPS = {up: name for name, (_, up) in inputs.BUTTONS.items()}


class PC:
    """Stands in for SendInput, the cursor, the clock and what Windows knows. *fail_at* raises, and *refuse_at* makes
    SendInput accept nothing, at the n-th time that place is reached."""

    def __init__(self) -> None:
        self.log: list[tuple[Any, ...]] = []  # ("down", what), ("up", what), ("at", x, y), ("wheel", n), ("gate",)
        self.down: list[Any] = []  # what is down now
        self.theirs: set[int] = set()  # virtual keys that the person holds
        self.metrics = {23: 0, 68: 4, 69: 4}
        self.at = (100, 100)
        self.now = 0.0
        self.calls: dict[str, int] = {}
        self.fail: tuple[str, int, type[BaseException]] | None = None
        self.refuse_at: set[int] = set()
        self.failed_at: int | None = None  # how long the log was when it failed

    def reach(self, place: str) -> None:
        self.calls[place] = self.calls.get(place, 0) + 1
        if self.fail and self.fail[:2] == (place, self.calls[place]):
            self.failed_at = len(self.log)
            raise self.fail[2](place)

    def send(self, *events: Any) -> int:
        number = self.calls.get("send", 0) + 1
        if number in self.refuse_at:
            self.calls["send"] = number
            return 0
        for event in events:
            assert (event.mi if event.type == 0 else event.ki).dwExtraInfo == TAG
            self.take(event)
        self.reach("send")  # an interrupt arrives after the events have gone out
        return len(events)

    def take(self, event: Any) -> None:
        if event.type == 1:
            what, up = event.ki.wVk or f"char {event.ki.wScan}", bool(event.ki.dwFlags & inputs.KEY_UP)
        elif event.mi.dwFlags in DOWNS or event.mi.dwFlags in UPS:
            up = event.mi.dwFlags in UPS
            what = (UPS if up else DOWNS)[event.mi.dwFlags]
        elif event.mi.dwFlags in (inputs.WHEEL, inputs.HWHEEL):
            self.log.append(("wheel", 1 if event.mi.mouseData == 120 else -1))
            return
        else:
            self.at = (event.mi.dx * SCREEN.w // 65536, event.mi.dy * SCREEN.h // 65536)
            self.log.append(("at", *self.at))
            return
        if up:
            assert what in self.down, f"{what} was let go and was not down"
            self.down.remove(what)
        else:
            assert what not in self.down, f"{what} went down twice"
            self.down.append(what)
        self.log.append(("up" if up else "down", what))

    def sleep(self, seconds: float) -> None:
        self.reach("sleep")
        self.now += seconds

    def gate(self) -> None:
        self.log.append(("gate",))
        self.reach("gate")

    def hands(self, pace: float = 1.0) -> Hands:
        hands = Hands(self.gate, pace)
        hands.on_move = lambda x, y: self.reach("on_move")
        return hands

    def presses(self) -> list[tuple[Any, ...]]:
        return [e for e in self.log if e[0] in ("down", "up")]


@pytest.fixture
def pc(monkeypatch: pytest.MonkeyPatch) -> PC:
    return make(monkeypatch)


def make(monkeypatch: pytest.MonkeyPatch) -> PC:
    pc = PC()
    monkeypatch.setattr(win32, "send", pc.send)
    monkeypatch.setattr(win32, "cursor", lambda: pc.at)
    monkeypatch.setattr(win32, "virtual_screen", lambda: SCREEN)
    monkeypatch.setattr(inputs, "time", SimpleNamespace(sleep=pc.sleep, perf_counter=lambda: pc.now))
    monkeypatch.setattr(inputs, "user32", SimpleNamespace(
        GetSystemMetrics=lambda i: pc.metrics[i], GetAsyncKeyState=lambda vk: 0x8000 if vk in pc.theirs or vk in pc.down else 0,
        MapVirtualKeyW=lambda vk, kind: 0))
    return pc


ACTIONS: dict[str, Callable[[Hands, PC], None]] = {
    "a triple click with keys held": lambda h, pc: h.click(140, 100, count=3, hold=[CTRL, SHIFT],
                                                           ready=lambda: pc.reach("ready")),
    "a drag by way of another point": lambda h, pc: h.drag(
        (110, 100), (180, 120), ready=lambda: pc.reach("ready"), landing=lambda: pc.reach("landing"),
        via=[(150, 180)], hold=[CTRL, ALT]),
    "the wheel with a key held": lambda h, pc: h.scroll(3, ready=lambda: pc.reach("ready"), hold=[CTRL]),
    "a key that is held a while": lambda h, pc: h.press("ctrl+shift+f5", 2, ready=lambda: pc.reach("ready"),
                                                        seconds=0.1),
}


def places(action: str, monkeypatch: pytest.MonkeyPatch) -> dict[str, int]:
    pc = make(monkeypatch)
    ACTIONS[action](pc.hands(), pc)
    assert not pc.down
    return pc.calls


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt])
def test_whatever_raises_and_wherever_all_that_went_down_comes_up(monkeypatch, action, error):
    reached = places(action, monkeypatch)
    assert {"send", "sleep", "gate", "ready"} <= set(reached)
    for place, times in reached.items():
        for n in range(1, times + 1):
            pc = make(monkeypatch)
            pc.fail = (place, n, error)
            with pytest.raises(error):
                ACTIONS[action](pc.hands(), pc)
            assert not pc.down, (place, n, pc.log)  # PC itself checks that nothing comes up twice


@pytest.mark.parametrize("action", ACTIONS)
def test_nothing_is_pressed_after_the_gate_says_stop(monkeypatch, action):
    for n in range(1, places(action, monkeypatch)["gate"] + 1):
        pc = make(monkeypatch)
        pc.fail = ("gate", n, RuntimeError)
        with pytest.raises(RuntimeError):
            ACTIONS[action](pc.hands(), pc)
        after = [e for e in pc.log[pc.failed_at:] if e[0] in ("down", "wheel")]
        assert after in ([], [("down", ESC)]), (n, pc.log)  # Esc, which cancels a drag, is the one thing


@pytest.mark.parametrize("action", ACTIONS)
def test_one_refused_event_leaves_nothing_down(monkeypatch, action):
    for n in range(1, places(action, monkeypatch)["send"] + 1):
        pc = make(monkeypatch)
        pc.refuse_at = {n}
        try:
            ACTIONS[action](pc.hands(), pc)
        except OSError:
            pass  # a release that was refused is tried again, and then nothing is wrong
        assert not pc.down, (n, pc.log)


def test_a_release_that_windows_keeps_refusing_is_reported(pc, monkeypatch):
    send = pc.send
    monkeypatch.setattr(win32, "send", lambda *e: 0 if e[0].type == 0 and e[0].mi.dwFlags == LEFT_UP else send(*e))
    with pytest.raises(OSError, match="did not accept"):
        pc.hands().click(5, 5, hold=[CTRL])
    assert pc.down == ["left"]  # the key did come up


def test_text_that_is_accepted_in_part_lets_go_only_of_what_went_down(pc, monkeypatch):
    sent: list[Any] = []

    def send(*events: Any) -> int:
        sent.extend(events)
        return min(len(events), 1)

    monkeypatch.setattr(win32, "send", send)
    with pytest.raises(OSError, match="did not accept"):
        pc.hands().write("ab")
    assert [(e.ki.wScan, bool(e.ki.dwFlags & inputs.KEY_UP)) for e in sent[4:]] == [(ord("a"), True)]


def test_a_click_presses_the_keys_first_and_lets_them_go_after_the_button(pc):
    pc.hands().click(300, 200, count=3, hold=[CTRL, SHIFT])
    one = [("down", "left"), ("up", "left")]
    assert pc.presses() == [("down", CTRL), ("down", SHIFT), *one * 3, ("up", SHIFT), ("up", CTRL)]
    assert pc.at == (300, 200)


def test_keys_that_the_person_holds_are_left_alone(pc):
    pc.theirs = {CTRL}
    pc.hands().click(300, 200, hold=[CTRL, SHIFT])
    pc.hands().press("ctrl+enter")
    assert pc.presses() == [("down", SHIFT), ("down", "left"), ("up", "left"), ("up", SHIFT), ("down", ENTER), ("up", ENTER)]


def test_a_key_or_button_that_the_person_holds_is_not_pressed(pc):
    pc.theirs = {0x74, 0x01}
    with pytest.raises(OSError, match="held down already"):
        pc.hands().press("f5")
    with pytest.raises(OSError, match="held down already"):
        pc.hands().click(5, 5, hold=[CTRL])
    assert pc.presses() == [("down", CTRL), ("up", CTRL)]


def test_a_shift_that_the_person_holds_is_not_let_go_by_a_line_break(pc):
    pc.theirs = {SHIFT}
    pc.hands().write("\n", newline=(SHIFT, ENTER))
    assert pc.presses() == [("down", ENTER), ("up", ENTER)]


@pytest.mark.parametrize(("key", "text", "name"), [(ENTER, "one\n", "Enter"), (inputs.TAB, "one\t", "Tab")])
def test_typing_stops_before_it_would_let_go_of_an_enter_or_tab_that_the_person_holds(pc, key, text, name):
    pc.theirs = {key}
    hands = pc.hands()
    with pytest.raises(OSError, match=f"{name} key is held down"):
        hands.write("a line" + "\n" * (key != ENTER) + text)
    assert key not in [what for _, what in pc.presses()]
    assert hands.written == (7 if key != ENTER else 6)


@pytest.mark.parametrize(("button", "flag"), [("left", RIGHT_DOWN), ("right", LEFT_DOWN),
                                              ("middle", inputs.BUTTONS["middle"][0])])
def test_swapped_buttons_are_sent_the_other_way_round(pc, button, flag):
    pc.metrics[23] = 1
    pc.hands().click(300, 200, button)
    assert pc.presses()[0] == ("down", DOWNS[flag])


def positions(pc: PC) -> list[tuple[int, int]]:
    """Where the mouse was while a button was down."""
    down = next(i for i, e in enumerate(pc.log) if e[0] == "down" and e[1] in inputs.BUTTONS)
    up = next(i for i, e in enumerate(pc.log) if e[0] == "up" and e[1] in inputs.BUTTONS)
    return [e[1:] for e in pc.log[down:up] if e[0] == "at"]


@pytest.mark.parametrize("end", [(106, 100), (100, 94), (104, 104), (100, 100), (2000, 1500)])
@pytest.mark.parametrize("pace", [0.0, 1.0])
def test_even_a_tiny_drag_passes_the_threshold_and_ends_on_the_point(pc, end, pace):
    pc.hands(pace).drag((100, 100), end)
    way = positions(pc)
    assert any(abs(x - 100) > 4 or abs(y - 100) > 4 for x, y in way[:2])
    assert way[-1] == end


def test_a_larger_threshold_of_this_pc_is_passed_too(pc):
    pc.metrics.update({68: 20, 69: 20})
    pc.hands().drag((100, 100), (106, 100))
    assert max(x for x, _ in positions(pc)) >= 140


@pytest.mark.parametrize(("start", "end"), [
    ((3836, 500), (3839, 500)), ((3, 500), (0, 500)), ((500, 2156), (500, 2159)), ((3839, 500), (3839, 500)),
])
def test_a_tiny_drag_into_the_edge_of_the_screen_still_passes_the_threshold(pc, start, end):
    pc.at = start
    pc.hands().drag(start, end)
    way = positions(pc)
    assert all(SCREEN.holds(*p) for p in way)  # Windows would stop the pointer there, short of the threshold
    assert any(math.dist(start, p) >= 12 for p in way[:2]) and way[-1] == end


def test_a_drag_passes_its_points_in_order_and_takes_as_long_as_asked(pc):
    via = [(900, 100), (900, 900)]
    pc.hands().drag((100, 100), (200, 900), via=via, hold=[ALT], button="middle", seconds=2.0)
    way = positions(pc)
    assert way.index(via[0]) < way.index(via[1]) < len(way) - 1 and way[-1] == (200, 900)
    assert pc.now >= 2.0
    assert pc.presses() == [("down", ALT), ("down", "middle"), ("up", "middle"), ("up", ALT)]


def test_an_aborted_drag_presses_esc_without_modifiers_before_it_lets_go(pc):
    def landing() -> None:
        raise RuntimeError("something came in front")

    with pytest.raises(RuntimeError):
        pc.hands().drag((100, 100), (500, 500), landing=landing, hold=[CTRL])
    assert pc.presses() == [("down", CTRL), ("down", "left"), ("up", CTRL), ("down", ESC), ("up", ESC), ("up", "left")]


@pytest.mark.parametrize("theirs", [CTRL, ESC])
def test_an_aborted_drag_never_lets_go_of_what_the_person_holds(pc, theirs):
    pc.theirs = {theirs}

    def landing() -> None:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        pc.hands().drag((100, 100), (500, 500), landing=landing, hold=[CTRL])
    pressed = [what for _, what in pc.presses()]
    assert theirs not in pressed and not pc.down


def test_the_wheel_turns_with_the_key_held_once_for_all_notches(pc):
    pc.hands().scroll(-3, hold=[CTRL])
    assert [e for e in pc.log if e[0] != "gate"] == [("down", CTRL), *[("wheel", -1)] * 3, ("up", CTRL)]


def test_a_held_key_asks_the_gate_at_least_every_50_ms(pc):
    times: list[float] = []
    hands = pc.hands()
    hands.gate = lambda: times.append(pc.now)
    hands.press("space", seconds=2.0)
    assert times[-1] - times[0] >= 2.0
    assert max(b - a for a, b in itertools.pairwise(times)) <= 0.05


@pytest.mark.parametrize(("seconds", "times"), [(31, 1), (-1, 1), (math.nan, 1), (16, 2)])
def test_nothing_is_held_for_longer_than_30_seconds(pc, seconds, times):
    with pytest.raises(ValueError, match="30 seconds"):
        pc.hands().press("space", times, seconds=seconds)
    with pytest.raises(ValueError, match="30 seconds"):
        pc.hands().drag((1, 1), (9, 9), seconds=31)
    assert not pc.log


@pytest.mark.parametrize(("to", "pace", "least", "most"), [
    ((3940, 100), 1.0, 0.18, 0.25), ((130, 100), 1.0, 0.06, 0.09),
    ((3940, 100), 2.0, 0.38, 0.45), ((3940, 100), 0.35, 0.07, 0.12), ((3940, 100), 0.0, 0.0, 0.04),
])
def test_how_long_a_click_takes(pc, to, pace, least, most):
    pc.at = (100, 100)
    pc.hands(pace).click(*to)
    assert least <= pc.now <= most


def test_pace_0_moves_in_one_step(pc):
    pc.hands(0).move(3000, 2000)
    assert [e for e in pc.log if e[0] == "at"] == [("at", 3000, 2000)] and pc.now == 0


# ---- an app that must have a letter before it gets the next --------------------------------------------------------------------
class Notepad:
    """It takes a letter every few milliseconds, and all that wait then become the newest one."""

    def __init__(self, pc: PC, takes: float) -> None:
        self.pc, self.takes, self.waiting, self.text, self.free, self.newest = pc, takes, [], "", 0.0, ""
        send, sleep = pc.send, pc.sleep

        def sent(*events: inputs.INPUT) -> int:
            for e in events:
                if e.type == 1 and e.ki.dwFlags == inputs.UNICODE:
                    self.newest = chr(e.ki.wScan)
                    self.waiting.append(None)
            return send(*events) if not any(e.ki.dwFlags & inputs.UNICODE for e in events) else len(events)

        def slept(seconds: float) -> None:
            sleep(seconds)
            while self.waiting and self.free + self.takes <= pc.now:
                self.free = max(self.free + self.takes, pc.now - self.takes)
                self.waiting.pop()
                self.text += self.newest

        self.sent, self.slept = sent, slept


@pytest.mark.parametrize("takes", [0.001, 0.004, 0.03])
def test_a_slow_app_gets_one_letter_at_a_time(pc, monkeypatch, takes):
    app, text = Notepad(pc, takes), "see eggs, it is so: this is a  b c d e\nand noon"
    monkeypatch.setattr(win32, "send", app.sent)
    monkeypatch.setattr(inputs, "time", SimpleNamespace(sleep=app.slept, perf_counter=lambda: pc.now))
    hands = pc.hands()
    hands.write(text.replace("\n", " "), arrived=lambda part: app.text.endswith(part))
    assert app.text == text.replace("\n", " ") and hands.written == len(text)


def test_an_app_that_changes_what_is_typed_does_not_hold_it_up(pc):
    hands = pc.hands()
    hands.write("x" * 200, arrived=lambda part: False)
    assert hands.written == 200 and pc.now < 0.5 + 200 * 0.02
