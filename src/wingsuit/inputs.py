"""The mouse and the keyboard, through SendInput. Every event carries win32.TAG."""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager

from wingsuit import win32
from wingsuit.win32 import INPUT, KEYBDINPUT, MOUSEINPUT, TAG, user32

MOVE, WHEEL, HWHEEL, VIRTUALDESK, ABSOLUTE = 0x0001, 0x0800, 0x1000, 0x4000, 0x8000
BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}  # as on the mouse itself
BUTTON_KEYS = {0x0002: 0x01, 0x0008: 0x02, 0x0020: 0x04}  # the flag that presses a button: its virtual-key code
SM_SWAPBUTTON, SM_CXDRAG, SM_CYDRAG = 23, 68, 69
EXTENDED_KEY, KEY_UP, UNICODE = 0x0001, 0x0002, 0x0004
SHIFT, CTRL, ALT, WIN, ENTER, TAB, ESC = 0x10, 0x11, 0x12, 0x5B, 0x0D, 0x09, 0x1B

MODIFIERS = {"ctrl": CTRL, "control": CTRL, "shift": SHIFT, "alt": ALT, "option": ALT, "win": WIN, "windows": WIN,
             "cmd": WIN, "super": WIN, "meta": WIN}
KEYS = {
    "enter": ENTER, "return": ENTER, "tab": TAB, "esc": ESC, "escape": ESC, "space": 0x20, "backspace": 0x08,
    "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "ins": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21, "pgup": 0x21,
    "pagedown": 0x22, "pgdn": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "capslock": 0x14,
    "printscreen": 0x2C, "menu": 0x5D, "volumeup": 0xAF, "volumedown": 0xAE, "mute": 0xAD, "playpause": 0xB3,
    "nexttrack": 0xB0, "prevtrack": 0xB1, "plus": 0xBB, "minus": 0xBD, "comma": 0xBC, "period": 0xBE,
    **{f"f{i}": 0x6F + i for i in range(1, 25)},
}
EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D,
            0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB3}


BEYOND = "\U00010000-\U0010ffff"  # emoji and other characters that Windows sends in two halves
# A line break or a tab ends a part, because the rest may then go to another field.
PART = re.compile(f"[{BEYOND}]{{1,6}}|[^{BEYOND}\n\t]{{0,5}}[\n\t]|[^{BEYOND}\n\t]{{1,6}}")


LONGEST_HOLD_S = 30.0  # nothing stays down for longer than this by request
TAKES_S = 0.004  # a letter, in an app that has to have one before it gets the next
ARRIVES_S = 0.4  # the longest that one is waited for
SLICE_S = 0.04  # while something is held for a while, the gate is asked this often
RELEASE_TRIES = 5  # for a release that Windows does not accept at once
BLOCKED = "Windows did not accept the input; another program may be blocking it"


class BadKey(ValueError):
    pass


def parse_chord(text: str) -> list[int]:
    """`ctrl+shift+s` as virtual-key codes, modifiers first."""
    raw = text.strip().lower()
    if raw in ("+", "-"):
        raw = {"+": "plus", "-": "minus"}[raw]
    if raw.endswith("++"):
        raw = raw[:-1] + "plus"
    if "+" not in raw and re.match(r"({})-.".format("|".join(MODIFIERS)), raw):
        raw = raw.replace("-", "+")
    parts = [p for p in re.split(r"[+\s]+", raw) if p]
    mods: list[int] = []
    keys: list[int] = []
    for part in parts:
        if part in MODIFIERS:
            mods.append(MODIFIERS[part])
        elif part in KEYS:
            keys.append(KEYS[part])
        elif len(part) == 1:
            thread = user32.GetWindowThreadProcessId(win32.foreground(), None)
            scan = user32.VkKeyScanExW(part, user32.GetKeyboardLayout(thread))
            if scan == -1:
                raise BadKey(f"there is no key for {part!r} on this keyboard layout; use `type` for text")
            keys.append(scan & 0xFF)
            mods += [vk for bit, vk in ((1, SHIFT), (2, CTRL), (4, ALT)) if (scan >> 8) & bit]
        else:
            raise BadKey(f"unknown key {part!r}; examples: enter, esc, ctrl+s, alt+f4, win+d, pagedown")
    if not parts or len(keys) > 1:
        raise BadKey(f"{text!r} is not one key press; give several as separate words: key ctrl+a delete")
    return list(dict.fromkeys(mods)) + keys


def key_event(vk: int, up: bool = False) -> INPUT:
    flags = (KEY_UP if up else 0) | (EXTENDED_KEY if vk in EXTENDED else 0)
    return INPUT(type=1, ki=KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0), flags, 0, TAG))


def text_events(text: str, newline: tuple[int, ...] = (ENTER,)) -> list[INPUT]:
    events: list[INPUT] = []
    for ch in text:
        if ch in "\n\t":
            keys = newline if ch == "\n" else (TAB,)
            events += [key_event(k) for k in keys] + [key_event(k, True) for k in reversed(keys)]
            continue
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):
            unit = int.from_bytes(units[i:i + 2], "little")
            events += [INPUT(type=1, ki=KEYBDINPUT(0, unit, UNICODE | up, 0, TAG)) for up in (0, KEY_UP)]
    return events


def mouse_event(flags: int, x: int = 0, y: int = 0, data: int = 0) -> INPUT:
    if flags & ABSOLUTE:
        area = win32.virtual_screen()
        # Rounded up, because Windows rounds down when it turns this back into a pixel.
        x = ((x - area.x) * 65536 + area.w - 1) // area.w
        y = ((y - area.y) * 65536 + area.h - 1) // area.h
    return INPUT(type=0, mi=MOUSEINPUT(x, y, data & 0xFFFFFFFF, flags, 0, TAG))


def always() -> None:
    pass


def held(vk: int) -> bool:
    """Whether that key or mouse button is down now."""
    return bool(user32.GetAsyncKeyState(vk) & 0x8000) or (vk == WIN and bool(user32.GetAsyncKeyState(0x5C) & 0x8000))


def button_flags(button: str) -> tuple[int, int]:
    """What presses and lets go of *button* as the person means it. SendInput names the buttons of the mouse itself, so
    when the person has swapped them, their "left" is sent as right."""
    if button in ("left", "right") and user32.GetSystemMetrics(SM_SWAPBUTTON):
        button = "right" if button == "left" else "left"
    return BUTTONS[button]


def past_threshold(start: tuple[int, int], toward: tuple[int, int]) -> list[tuple[int, int]]:
    """Two points on the way from *start*, the second far enough for an app to see that this is a drag, also when the
    drag itself is shorter than that. Twice what Windows says, and 12 at least, as some toolkits want 10. Where that
    would leave the screen it goes the other way, as Windows stops the pointer at the edge."""
    reach = max(12, 2 * user32.GetSystemMetrics(SM_CXDRAG), 2 * user32.GetSystemMetrics(SM_CYDRAG))
    dx, dy = toward[0] - start[0], toward[1] - start[1]
    if not (dx or dy):
        dx = 1
    scale = reach / max(abs(dx), abs(dy))
    out_x, out_y = round(dx * scale), round(dy * scale)
    area = win32.virtual_screen()
    if not area.x <= start[0] + out_x < area.right:
        out_x = -out_x
    if not area.y <= start[1] + out_y < area.bottom:
        out_y = -out_y
    return [(start[0] + round(out_x * part), start[1] + round(out_y * part)) for part in (0.5, 1.0)]


class Hands:
    """*gate* runs before every event and raises to stop: the person took over, or pressed stop. *ready* is the last look
    at the target: it runs just before the event that counts, after the mouse has travelled, and raises when it is wrong.

    What goes down here comes up again, whatever raises. A key that is down already is somebody else's: it is neither
    pressed nor let go."""

    def __init__(self, gate: Callable[[], None] = lambda: None, pace: float = 1.0) -> None:
        self.gate = gate
        self.pace = pace  # how long visible movement takes: 0 none, 1 balanced, 2 deliberate
        self.on_move: Callable[[int, int], None] = lambda x, y: None
        self.written = 0  # characters of the last write() that went out, also when it was interrupted
        self.down_at = 0.0  # when press() last had its keys down

    def _send(self, *events: INPUT) -> None:
        sent = win32.send(*events)
        if sent == len(events):
            return
        down: set[tuple[int, int]] = set()  # keys that did go down, and must not stay down
        for event in events[:sent]:
            if event.type == 1:
                key = (event.ki.wVk, event.ki.wScan)
                if event.ki.dwFlags & KEY_UP:
                    down.discard(key)
                else:
                    down.add(key)
        for event in events[sent:]:
            if event.type == 1 and event.ki.dwFlags & KEY_UP and (event.ki.wVk, event.ki.wScan) in down:
                down.discard((event.ki.wVk, event.ki.wScan))
                self._release(event)
        raise OSError(BLOCKED)

    def _release(self, up: INPUT) -> bool:
        """Let go of one thing, and try again while Windows does not accept that."""
        for _ in range(RELEASE_TRIES):
            if win32.send(up) == 1:
                return True
            try:
                time.sleep(0.03)
            except BaseException:
                win32.send(up)
                raise
        return False

    @contextmanager
    def _pressed(self, down: INPUT, up: INPUT) -> Iterator[Callable[[], None]]:
        """*down* now and *up* afterwards, each once. What it yields lets go sooner."""
        try:
            accepted = win32.send(down) == 1
        except BaseException:  # interrupted: it may have gone out
            self._release(up)
            raise
        if not accepted:
            raise OSError(BLOCKED)
        is_up, refused = False, False

        def let_go() -> None:
            nonlocal is_up, refused
            if not is_up:
                is_up = True
                refused = not self._release(up)

        try:
            yield let_go
        except BaseException:
            let_go()  # what stopped it matters more than a release that was refused
            raise
        let_go()
        if refused:
            raise OSError(BLOCKED)

    @contextmanager
    def holding(self, keys: list[int]) -> Iterator[Callable[[], None]]:
        """Keep *keys* down, and let them go in the opposite order. What it yields does that sooner."""
        if not keys:
            yield always
        elif held(keys[0]):
            with self.holding(keys[1:]) as rest:
                yield rest
        else:
            with self._pressed(key_event(keys[0]), key_event(keys[0], True)) as first, self.holding(keys[1:]) as rest:
                def let_go() -> None:
                    rest()
                    first()

                yield let_go

    @contextmanager
    def _button(self, flags: tuple[int, int]) -> Iterator[Callable[[], None]]:
        down, up = flags
        if held(BUTTON_KEYS[down]):
            raise OSError("That mouse button is held down already, so it was not pressed")
        with self._pressed(mouse_event(down), mouse_event(up)) as let_go:
            yield let_go

    def _travel(self, distance: float) -> float:
        """How long the mouse takes over *distance* pixels: short enough not to be waited for, long enough to follow."""
        return min(0.2, 0.045 + distance / 24000) * self.pace

    def _glide(self, x: int, y: int, seconds: float) -> None:
        x0, y0 = win32.cursor()
        start = time.perf_counter()
        done = 0.0
        while done < 1:
            self.gate()
            done = min(1.0, (time.perf_counter() - start) / seconds) if seconds else 1.0
            ease = done * done * (3 - 2 * done)  # gently off and gently in, so that the eye can follow
            px, py = round(x0 + (x - x0) * ease), round(y0 + (y - y0) * ease)
            self._put(px, py)
            if done < 1:
                time.sleep(0.008)

    def _put(self, x: int, y: int) -> None:
        self._send(mouse_event(MOVE | ABSOLUTE | VIRTUALDESK, x, y))
        self.on_move(x, y)

    def _wait(self, seconds: float) -> None:
        """Wait while something is held down, and ask the gate all along."""
        end = time.perf_counter() + seconds
        while (left := end - time.perf_counter()) > 0:
            self.gate()
            time.sleep(min(SLICE_S, left))
        self.gate()

    def move(self, x: int, y: int) -> None:
        self._glide(x, y, self._travel(math.dist(win32.cursor(), (x, y))))

    def click(self, x: int, y: int, button: str = "left", count: int = 1, hold: list[int] | None = None,
              ready: Callable[[], None] = always) -> None:
        """*count*: 2 is a double click, 3 a triple click."""
        flags = button_flags(button)
        self.move(x, y)
        time.sleep(0.015)
        ready()
        self.gate()
        with self.holding(hold or []):
            for n in range(count):
                if n:
                    time.sleep(0.04)
                    self.gate()
                with self._button(flags):
                    time.sleep(0.02)

    def drag(self, start: tuple[int, int], end: tuple[int, int], ready: Callable[[], None] = always,
             landing: Callable[[], None] = always, via: Sequence[tuple[int, int]] = (), hold: list[int] | None = None,
             button: str = "left", seconds: float = 0.0) -> None:
        """*landing* is the last look at the end, before the button is let go there. *via*: points passed on the way, in
        order. *hold*: modifier keys that are down for the drag. *seconds*: the way takes at least this long."""
        if not 0 <= seconds <= LONGEST_HOLD_S:
            raise ValueError(f"a drag takes from 0 to {LONGEST_HOLD_S:g} seconds")
        flags = button_flags(button)
        self.move(*start)
        ready()
        self.gate()
        with self.holding(hold or []) as let_go_of_keys, self._button(flags):
            try:
                time.sleep(0.08)
                self._carry(start, [*via, end], seconds)
                time.sleep(0.08)
                landing()
                self.gate()
            except BaseException:
                # Our modifiers go first, as Esc with Ctrl, Alt or Shift is another command to Windows. The button is
                # still down then, so nothing is dropped by that.
                let_go_of_keys()
                self._escape()
                raise

    def _carry(self, start: tuple[int, int], points: list[tuple[int, int]], seconds: float) -> None:
        here = start
        for here in past_threshold(start, next((p for p in points if p != start), start)):
            self.gate()
            self._put(*here)
            time.sleep(0.015)  # moves that follow at once reach a busy app as one
        lengths = [math.dist(a, b) for a, b in zip([here, *points], points, strict=False)]
        times = [self._travel(d) for d in lengths]
        if seconds > sum(times):
            whole = sum(lengths)
            times = [seconds * d / whole for d in lengths] if whole else [0.0] * (len(lengths) - 1) + [seconds]
        for n, (point, took) in enumerate(zip(points, times, strict=True)):
            if n:
                time.sleep(0.02)  # so that the app sees the point before the mouse leaves it
            self._glide(*point, took)

    def _escape(self) -> None:
        """Esc drops nothing where the pointer happens to be."""
        for _ in range(RELEASE_TRIES):
            try:
                with self.holding([ESC]):
                    return
            except OSError:
                time.sleep(0.03)

    def scroll(self, notches: int, sideways: bool = False, ready: Callable[[], None] = always,
               hold: list[int] | None = None) -> None:
        """*hold*: modifier keys that are down for the whole turn of the wheel; with Ctrl or Alt many apps zoom."""
        if not notches:
            return
        ready()
        self.gate()
        with self.holding(hold or []):  # once for all notches: each release of Alt can open a menu bar
            for n in range(abs(notches)):
                if n:
                    ready()
                    self.gate()
                self._send(mouse_event(HWHEEL if sideways else WHEEL, data=120 if notches > 0 else -120))
                time.sleep(0.012 + 0.012 * self.pace)

    def press(self, chord: str, times: int = 1, ready: Callable[[], None] = always, seconds: float = 0.0) -> None:
        """*seconds*: keep it down this long each time, for scrubbing and games. It is one long press, without the
        repeats that a held key of a real keyboard sends."""
        keys = parse_chord(chord)
        if not 0 <= seconds * max(times, 1) <= LONGEST_HOLD_S:
            raise ValueError(f"a key is held for {LONGEST_HOLD_S:g} seconds at most, all times together")
        for _ in range(times):
            ready()
            self.gate()
            if keys[-1] not in MODIFIERS.values() and held(keys[-1]):
                raise OSError(f"The key of {chord!r} is held down already, so it was not pressed")
            with self.holding(keys):
                self.down_at = time.perf_counter()
                if seconds:
                    self._wait(seconds)
                else:
                    time.sleep(0.015)
            time.sleep(0.02)

    def write(self, text: str, there: Callable[[], bool] = lambda: True,
              newline: tuple[int, ...] = (ENTER,), arrived: Callable[[str], bool] | None = None) -> None:
        """Type *text*, for as long as *there* says that the window is still the right one. *arrived*, for an app that mixes
        up what it is given faster than it takes it: whether it has these letters now."""
        self.written = 0
        for match in PART.finditer(text):
            part = match[0]
            if self.written and part[0] > "\uffff":
                time.sleep(0.05)  # Qt puts these in at once, ahead of letters that still wait in its queue
            self.gate()  # first, as a person who took over is waited for
            if not there():
                return
            self.gate()  # and again, as asking the app took a moment
            last = newline[-1] if part.endswith("\n") else TAB if part.endswith("\t") else 0
            if last and held(last):  # our release would let go of theirs
                name = "Tab" if last == TAB else "Enter"
                raise OSError(f"The {name} key is held down already, so typing stopped there")
            keys = (*(k for k in newline[:-1] if not held(k)), newline[-1])  # a Shift that is down stays theirs
            if arrived:
                arrived = self._one_by_one(part, keys, arrived, text[max(0, match.start() - 12):match.start()])
                continue
            self._send(*text_events(part, keys))
            self.written += len(part)
            time.sleep(0.008)

    def _one_by_one(self, part: str, keys: tuple[int, ...], arrived: Callable[[str], bool],
                    before: str) -> Callable[[str], bool]:
        """*before*: what came last. Without it the second of two equal letters would seem to be there already."""
        for n, ch in enumerate(part):
            if n:
                self.gate()
            self._send(*text_events(ch, keys))
            self.written += 1
            time.sleep(TAKES_S)
            end = time.perf_counter() + ARRIVES_S
            while not (there := arrived(before + part[:n + 1])) and time.perf_counter() < end:
                time.sleep(0.003)
            if not there:  # it changes what is typed, or does not say: then only by the clock
                arrived = _after_a_while
        return arrived


def _after_a_while(_: str) -> bool:
    time.sleep(0.01)
    return True


def modifiers_down() -> bool:
    return any(held(vk) for vk in (SHIFT, CTRL, ALT, WIN))
