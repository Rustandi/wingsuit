"""A make-believe desktop, so that the engine can be tested without touching the real one."""

from __future__ import annotations

import itertools
import os
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from wingsuit import capture, engine, win32
from wingsuit.capture import Picture
from wingsuit.config import DEFAULTS
from wingsuit.engine import Engine, Mark, Reply
from wingsuit.inputs import always
from wingsuit.uia import Control
from wingsuit.win32 import Monitor, Rect, Window

SCREEN = Rect(0, 0, 1920, 1080)
TAKE = capture.take  # the real one


class Desk:
    def __init__(self) -> None:
        self.stack: list[Window] = []  # front to back
        self.controls: dict[int, list[Control]] = {}
        self.owners: dict[int, int] = {}
        self.popups: set[int] = set()  # windows without a title bar
        self.glass: set[int] = set()  # windows that what is behind them may shine through
        self.ghosts: set[int] = set()  # overlays that are looked and clicked through
        self.mute: set[int] = set()  # windows that do not say where their password fields are
        self.admin: set[int] = set()  # processes that run as administrator
        self.log: list[tuple[Any, ...]] = []  # what the hands did
        self.typed = ""
        self.mouse = (0, 0)
        self.focus: Control | None = None
        self.on_click: dict[str, Callable[[], None]] = {}
        self.on_key: dict[str, Callable[[], None]] = {}
        self.pictures: list[dict[str, Any]] = []
        self._ids = itertools.count(1)

    def window(self, title: str, exe: str = "app.exe", rect: Rect | None = None, pid: int = 0, owner: int = 0) -> Window:
        hwnd = 1000 + next(self._ids)
        w = Window(hwnd, title, "App", pid or hwnd, exe, rect or Rect(100, 100, 800, 600), False)
        self.stack.insert(0, w)
        self.controls[hwnd] = []
        self.owners[hwnd] = owner or hwnd
        return w

    def add(self, w: Window, role: str, name: str, **more: Any) -> Control:
        n = len(self.controls[w.hwnd])
        rect = more.pop("rect", Rect(w.rect.x + 10, w.rect.y + 10 + n * 30, 100, 24))
        c = Control((w.hwnd, next(self._ids)), role, name, rect, w.hwnd, active=role != "text", **more)
        self.controls[w.hwnd].append(c)
        return c

    def remove(self, c: Control) -> None:
        self.controls[c.hwnd] = [x for x in self.controls[c.hwnd] if x.key != c.key]

    def find(self, hwnd: int) -> Window | None:
        return next((w for w in self.stack if w.hwnd == hwnd), None)

    def raise_(self, hwnd: int) -> bool:
        w = self.find(hwnd)
        if w is None:
            return False
        above = [o for o in self.stack if o is not w and self.owners[o.hwnd] == hwnd]  # dialogs stay in front of it
        self.stack = [*above, w, *(o for o in self.stack if o is not w and o not in above)]
        return True

    def under(self, x: int, y: int) -> int:
        return next((w.hwnd for w in self.stack if w.rect.holds(x, y)), 0)

    def at(self, x: int, y: int) -> Control | None:
        return next((c for c in self.controls.get(self.under(x, y), []) if c.rect.holds(x, y)), None)

    def clicked(self, c: Control | None) -> None:
        if c and c.role == "field":
            self.focus = c
        if c and c.name in self.on_click:
            self.on_click[c.name]()

    def did(self, kind: str) -> list[tuple[Any, ...]]:
        return [entry for entry in self.log if entry[0] == kind]


class FakeReader:
    def __init__(self, desk: Desk) -> None:
        self.desk = desk

    def controls(self, hwnds: Any, everything: bool = False) -> list[Control]:
        return [replace(c) for h in hwnds for c in self.desk.controls.get(h, []) if everything or not c.offscreen]

    def _real(self, c: Control) -> Control | None:
        return next((x for x in self.desk.controls.get(c.hwnd, []) if x.key == c.key), None)

    def refresh(self, c: Control) -> Control | None:
        now = self._real(c)
        return replace(now, n=c.n) if now else None

    def passwords(self, hwnds: Any) -> dict[int, list[Rect] | None]:
        return {h: None if h in self.desk.mute else [c.rect for c in self.desk.controls.get(h, []) if c.password]
                for h in hwnds}

    def at(self, x: int, y: int) -> Control | None:
        return self.desk.at(x, y)

    def hit(self, c: Control, points: list[tuple[int, int]]) -> tuple[tuple[int, int] | None, Control | None]:
        for point in points:
            there = self.desk.at(*point)
            if there and there.key == c.key:
                return point, None
        return None, self.desk.at(*points[0])

    def focused(self) -> Control | None:
        return self.desk.focus

    def press(self, c: Control) -> bool:
        self.desk.log.append(("pressed quietly", c.name))
        self.desk.clicked(self._real(c))
        return True

    def bring_into_view(self, c: Control) -> bool:
        real = self._real(c)
        if real:
            real.offscreen = False
        return bool(real)

    def text(self, c: Control, limit: int) -> str:
        return c.value[:limit]


class FakeHands:
    def __init__(self, desk: Desk) -> None:
        self.desk, self.pace, self.written = desk, 1.0, 0
        self.gate: Callable[[], None] = lambda: None
        self.before_char: Callable[[int], None] = lambda n: None
        self.travel: Callable[[], None] = always  # what happens while the mouse is on its way
        self.carry: Callable[[], None] = always  # and while something is dragged

    def move(self, x: int, y: int) -> None:
        self.gate()
        self.desk.mouse = (x, y)
        self.desk.log.append(("move", x, y))

    def click(self, x: int, y: int, button: str = "left", count: int = 1, hold: list[int] | None = None,
              ready: Callable[[], None] = always) -> None:
        self.travel()
        ready()
        self.gate()
        self.desk.mouse = (x, y)
        c = self.desk.at(x, y)
        self.desk.log.append(("click", c.name if c else (x, y), button, count))
        self.desk.clicked(c)

    def drag(self, start: tuple[int, int], end: tuple[int, int], ready: Callable[[], None] = always,
             landing: Callable[[], None] = always) -> None:
        self.travel()
        ready()
        self.gate()
        self.carry()
        landing()
        self.desk.log.append(("drag", start, end))

    def scroll(self, notches: int, sideways: bool = False, ready: Callable[[], None] = always) -> None:
        self.travel()
        ready()
        self.gate()
        self.desk.log.append(("scroll", notches, sideways))

    def press(self, chord: str, ready: Callable[[], None] = always) -> None:
        self.travel()
        ready()
        self.gate()
        self.desk.log.append(("key", chord))
        if chord in self.desk.on_key:
            self.desk.on_key[chord]()

    def write(self, text: str, there: Callable[[], bool], newline: tuple[int, ...]) -> None:
        self.written = 0
        self.desk.log.append(("newline", newline))
        for ch in text:
            self.before_char(len(self.desk.typed))
            self.gate()
            if not there():
                return
            self.gate()
            self.desk.typed += ch
            self.written += 1


class FakeWatcher:
    def __init__(self) -> None:
        self.last_input, self.last_click = 0.0, (0.0, 0, 0, 0)
        self.problem = ""

    def touch(self) -> None:
        self.last_input = time.monotonic()

    def idle_for(self) -> float:
        return time.monotonic() - self.last_input


class FakeStage:
    """The person: *answers* are what they say to the next questions; without any they say yes."""

    def __init__(self) -> None:
        self.marks: list[Mark] = []
        self.answers: list[str] = []
        self.asked: list[tuple[str, str]] = []
        self.reviews: list[Any] = []
        self.said: list[tuple[str, bool]] = []
        self.took_over: list[bool] = []
        self.holds = 0
        self.steps: list[tuple[str, str]] = []
        self.guided: list[str] = []
        self.cleared = 0
        self.writing = False

    def show(self, mark: Mark) -> None:
        self.marks.append(mark)

    def clear(self) -> None:
        self.cleared += 1

    def say(self, text: str, aloud: bool) -> None:
        self.said.append((text, aloud))

    def doing(self, text: str) -> None: ...

    def person(self, busy: bool) -> None:
        self.took_over.append(busy)

    def held(self) -> None:
        self.holds += 1

    def step(self, text: str, owner: str) -> None:
        self.steps.append((text, owner))

    def guiding(self, text: str) -> None:
        self.guided.append(text)

    def make_way(self, rect: Rect) -> None: ...

    def typing(self) -> bool:
        return self.writing

    def ask(self, review: Any, halted: Callable[[], bool]) -> str:
        self.asked.append((f"{review.action}?", f"in {review.where}"))
        self.reviews.append(review)
        return self.answers.pop(0) if self.answers else "yes"


class Rig:
    """The engine on the make-believe desktop."""

    def __init__(self, desk: Desk) -> None:
        self.desk, self.stage, self.watcher, self.hands = desk, FakeStage(), FakeWatcher(), FakeHands(desk)
        self.settings = {**DEFAULTS, "scope": "display", "idle_resume": True, "private": list(DEFAULTS["private"])}
        self.engine = Engine(self.stage, self.watcher, self.settings, FakeReader(desk), self.hands, object())

    def __call__(self, *argv: str, who: Any = "a") -> Reply:
        return self.engine.run(list(argv), who)

    def free(self) -> None:
        """Whoever uses the screen is done with it."""
        if lease := self.engine.leases.current():
            self.engine.leases.end(lease, "It ended.")


@pytest.fixture
def desk(monkeypatch: pytest.MonkeyPatch) -> Desk:
    d = Desk()

    def take(rect: Rect, max_side: int = 1568, marks: Any = (), layers: Any = ()) -> Picture:
        d.pictures.append({"rect": rect, "marks": list(marks), "layers": list(layers)})
        scale = min(1.0, max_side / max(rect.w, rect.h))
        return Picture(b"jpeg", (round(rect.w * scale), round(rect.h * scale)), rect)

    def mine(untitled: bool = False) -> list[Window]:
        return [w for w in d.stack if w.pid != os.getpid() and (w.title or untitled)]

    for name, fake in {
        "foreground": lambda: d.stack[0].hwnd if d.stack else 0,
        "pid_of": lambda h: d.find(h).pid if d.find(h) else 0,
        "root": lambda h: h,
        "owner": lambda h: d.owners.get(h, h),
        "is_popup": lambda h: h in d.popups,
        "see_through": lambda h: h in d.glass or h in d.ghosts,
        "click_through": lambda h: h in d.ghosts,
        "window": d.find,
        "windows": mine,
        "out_of_reach": lambda pid: pid in d.admin,
        "activate": d.raise_,
        "under": d.under,
        "frame": lambda h: d.find(h).rect,
        "cursor": lambda: d.mouse,
        "cloaked": lambda h: False,
        "virtual_screen": lambda: SCREEN,
        "monitors": lambda: [Monitor("one", SCREEN, SCREEN, True, 1.0)],
    }.items():
        monkeypatch.setattr(win32, name, fake)
    monkeypatch.setattr(capture, "settle", lambda *a, **k: True)
    monkeypatch.setattr(capture, "take", take)
    monkeypatch.setattr(engine, "modifiers_down", lambda: False)
    monkeypatch.setattr(engine, "RESUME_AFTER_S", 0.08)
    monkeypatch.setattr(engine, "DOUBLE_CLICK_S", 0.0)
    return d


@pytest.fixture
def rig(desk: Desk) -> Rig:
    return Rig(desk)
