"""A make-believe desktop, so that the engine can be tested without touching the real one."""

from __future__ import annotations

import itertools
import os
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from wingsuit import capture, engine, inputs, win32
from wingsuit.capture import Picture
from wingsuit.config import DEFAULTS
from wingsuit.engine import Engine, Mark, Reply
from wingsuit.inputs import always
from wingsuit.ocr import Label
from wingsuit.uia import Control
from wingsuit.win32 import Monitor, Rect, Window

SCREEN = Rect(0, 0, 1920, 1080)
TAKE, SHOT, WINDOW = capture.take, capture.shot, win32.window  # the real ones


class Desk:
    def __init__(self) -> None:
        self.stack: list[Window] = []  # front to back
        self.controls: dict[int, list[Control]] = {}
        self.owners: dict[int, int] = {}
        self.popups: set[int] = set()  # windows without a title bar
        self.hidden: set[int] = set()  # windows that exist and are not shown
        self.glass: set[int] = set()  # windows that what is behind them may shine through
        self.ghosts: set[int] = set()  # overlays that are looked and clicked through
        self.mute: set[int] = set()  # windows that do not say where their password fields are
        self.admin: set[int] = set()  # processes that run as administrator
        self.log: list[tuple[Any, ...]] = []  # what the hands did
        self.real: dict[int, int] = {}  # by stand-in: the window that does not respond
        self.hung: set[int] = set()  # windows that do not respond and have no stand-in yet
        self.busy: set[int] = set()  # windows that do not respond, which Windows has not noticed yet
        self.typed = ""
        self.shows: Callable[[str], str] | None = None  # what a field makes of what is typed, in an app that tells
        self.kind = "Edit"  # of window that has the keyboard
        self.mouse = (0, 0)
        self.focus: Control | None = None
        self.on_click: dict[str, Callable[[], None]] = {}
        self.on_key: dict[str, Callable[[], None]] = {}
        self.pictures: list[dict[str, Any]] = []
        self.drawn: list[tuple[int, str, Rect]] = []  # what only the pixels of a window say
        self.shots: list[Rect] = []  # what Wingsuit read for itself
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

    def freeze(self, w: Window) -> Window:
        """Its app hangs, and Windows shows a stand-in that has none of its controls."""
        ghost = replace(w, hwnd=1000 + next(self._ids), title=f"{w.title} (Not Responding)", cls=win32.GHOST)
        self.stack.insert(self.stack.index(self.find(w.hwnd)), ghost)
        self.controls[ghost.hwnd], self.owners[ghost.hwnd], self.real[ghost.hwnd] = [], ghost.hwnd, w.hwnd
        return ghost

    def thaw(self, ghost: Window) -> None:
        self.stack.remove(ghost)
        del self.real[ghost.hwnd]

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
        self.desk, self.cut, self.failed = desk, False, set()

    def controls(self, hwnds: Any, everything: bool = False) -> list[Control]:
        return [replace(c) for h in hwnds if h not in self.failed for c in self.desk.controls.get(h, [])
                if everything or not c.offscreen]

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

    def before_caret(self, c: Control, count: int) -> str | None:
        return None if self.desk.shows is None else self.desk.shows(self.desk.typed)[-count:]


class FakeHands:
    def __init__(self, desk: Desk) -> None:
        self.desk, self.pace, self.written = desk, 1.0, 0
        self.how: dict[str, Any] = {}  # the finer points of what it did last
        self.down_at = 0.0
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
             landing: Callable[[], None] = always, **how: Any) -> None:
        self.travel()
        ready()
        self.gate()
        self.carry()
        landing()
        self.desk.log.append(("drag", start, end))
        self.how = how

    def scroll(self, notches: int, sideways: bool = False, ready: Callable[[], None] = always, **how: Any) -> None:
        self.travel()
        ready()
        self.gate()
        self.desk.log.append(("scroll", notches, sideways))
        self.how = how

    def press(self, chord: str, ready: Callable[[], None] = always, seconds: float = 0.0) -> None:
        self.travel()
        ready()
        self.gate()
        self.desk.log.append(("key", chord))
        self.how = {"seconds": seconds}
        if chord in self.desk.on_key:
            self.desk.on_key[chord]()

    def write(self, text: str, there: Callable[[], bool], newline: tuple[int, ...], arrived: Any = None) -> None:
        self.written, self.arrived = 0, arrived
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


class FakeShot:
    """The pixels of a part of the desktop. All that can be told from them is what is written there."""

    def __init__(self, rect: Rect, labels: list[Label]) -> None:
        self.size, self.labels = (rect.w, rect.h), labels

    def tobytes(self) -> bytes:
        return repr(self.labels).encode()


class FakeEyes:
    def __init__(self) -> None:
        self.reads, self.missing = 0, ""

    def problem(self) -> str:
        return self.missing

    def read(self, image: FakeShot, timeout: float = 4.0) -> list[Label]:
        self.reads += 1
        return getattr(image, "labels", [])  # there are none in a test that makes real pixels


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
        self.eyes = FakeEyes()
        self.engine = Engine(self.stage, self.watcher, self.settings, FakeReader(desk), self.hands, object(), self.eyes)

    def __call__(self, *argv: str, who: Any = "a") -> Reply:
        return self.engine.run(list(argv), who)

    def free(self) -> None:
        """Whoever uses the screen is done with it."""
        if lease := self.engine.leases.current():
            self.engine.leases.end(lease, "It ended.")


@pytest.fixture(autouse=True)
def nothing_held(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whoever runs the tests may be using the mouse and keyboard."""
    if request.path.name not in ("test_live.py", "test_hands.py"):  # that has a keyboard of its own
        monkeypatch.setattr(inputs, "held", lambda key: False)


@pytest.fixture
def desk(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Desk:
    monkeypatch.setenv("WINGSUIT_HOME", str(tmp_path))  # the notes of whoever runs the tests are not part of them
    d = Desk()

    def take(rect: Rect, max_side: int = 1568, marks: Any = (), layers: Any = ()) -> Picture:
        d.pictures.append({"rect": rect, "marks": list(marks), "layers": list(layers)})
        scale = min(1.0, max_side / max(rect.w, rect.h))
        return Picture(b"jpeg", (round(rect.w * scale), round(rect.h * scale)), rect)

    def shot(rect: Rect, layers: Any = None) -> tuple[FakeShot, Rect]:
        d.shots.append(rect)

        def shown(at: tuple[int, int]) -> bool:
            return layers is None or next((seen for part, seen in reversed(list(layers)) if part.holds(*at)), False)

        labels = [Label(text, where._replace(x=where.x - rect.x, y=where.y - rect.y)) for hwnd, text, where in d.drawn
                  if rect.holds(*where.center) and d.under(*where.center) == hwnd and shown(where.center)]
        return FakeShot(rect, labels), rect

    def real(*_: Any) -> None:
        raise AssertionError("a test must not read the real screen")

    def mine(untitled: bool = False) -> list[Window]:
        return [w for w in d.stack if w.pid != os.getpid() and (w.title or untitled) and w.hwnd not in d.hidden
                and w.hwnd not in d.real.values()]

    for name, fake in {
        "foreground": lambda: d.stack[0].hwnd if d.stack else 0,
        "pid_of": lambda h: d.find(h).pid if d.find(h) else 0,
        "root": lambda h: h,
        "owner": lambda h: d.owners.get(h, h),
        "stands_for": lambda h: d.real.get(h, h),
        "hangs": lambda h: h in d.real or h in d.real.values() or h in d.hung,
        "answers": lambda h, seconds: h not in d.busy,
        "is_popup": lambda h: h in d.popups,
        "focus_class": lambda h: d.kind,
        "shown": lambda h: d.find(h) is not None and h not in d.hidden,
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
    monkeypatch.setattr(capture, "stirs", lambda *a, **k: False)
    monkeypatch.setattr(capture, "take", take)
    monkeypatch.setattr(capture, "shot", shot)
    monkeypatch.setattr(capture, "reading", real)
    monkeypatch.setattr(engine, "modifiers_down", lambda: False)
    monkeypatch.setattr(engine, "RESUME_AFTER_S", 0.08)
    monkeypatch.setattr(engine, "DOUBLE_CLICK_S", 0.0)
    monkeypatch.setattr(engine, "AT_FIRST_S", 0.0)
    monkeypatch.setattr(engine, "APPEARS_S", 0.6)
    return d


@pytest.fixture
def rig(desk: Desk) -> Rig:
    return Rig(desk)
