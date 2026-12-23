"""The mouse and the keyboard, through SendInput. Every event carries win32.TAG."""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from wingsuit import win32
from wingsuit.win32 import INPUT, KEYBDINPUT, MOUSEINPUT, TAG, user32

MOVE, WHEEL, HWHEEL, VIRTUALDESK, ABSOLUTE = 0x0001, 0x0800, 0x1000, 0x4000, 0x8000
BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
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


class Hands:
    """*gate* runs before every event and raises to stop: the person took over, or pressed stop. *ready* is the last look
    at the target: it runs just before the event that counts, after the mouse has travelled, and raises when it is wrong."""

    def __init__(self, gate: Callable[[], None] = lambda: None, pace: float = 1.0) -> None:
        self.gate = gate
        self.pace = pace  # how long visible movement takes: 0 none, 1 balanced, 2 deliberate
        self.on_move: Callable[[int, int], None] = lambda x, y: None
        self.written = 0  # characters of the last write() that went out, also when it was interrupted

    def _send(self, *events: INPUT) -> None:
        sent = win32.send(*events)
        if sent != len(events):
            if held := [e for e in events[sent:] if e.type == 1 and e.ki.dwFlags & KEY_UP] if sent else []:
                win32.send(*held)  # a key that did go down must not stay down
            raise OSError("Windows did not accept the input; another program may be blocking it")

    def move(self, x: int, y: int) -> None:
        x0, y0 = win32.cursor()
        seconds = min(0.45, 0.06 + math.dist((x0, y0), (x, y)) / 5000) * self.pace
        start = time.perf_counter()
        done = 0.0
        while done < 1:
            self.gate()
            done = min(1.0, (time.perf_counter() - start) / seconds) if seconds else 1.0
            ease = 1 - (1 - done) ** 3
            px, py = round(x0 + (x - x0) * ease), round(y0 + (y - y0) * ease)
            self._send(mouse_event(MOVE | ABSOLUTE | VIRTUALDESK, px, py))
            self.on_move(px, py)
            if done < 1:
                time.sleep(0.008)

    @contextmanager
    def holding(self, keys: list[int]) -> Iterator[None]:
        pressed: list[int] = []
        try:
            for vk in keys:
                self._send(key_event(vk))
                pressed.append(vk)
            yield
        finally:
            for vk in reversed(pressed):
                win32.send(key_event(vk, True))

    def click(self, x: int, y: int, button: str = "left", count: int = 1, hold: list[int] | None = None,
              ready: Callable[[], None] = always) -> None:
        self.move(x, y)
        time.sleep(0.02)
        ready()
        self.gate()
        down, up = BUTTONS[button]
        with self.holding(hold or []):
            for _ in range(count):
                self._send(mouse_event(down))
                time.sleep(0.02)
                win32.send(mouse_event(up))
                time.sleep(0.04)

    def drag(self, start: tuple[int, int], end: tuple[int, int], ready: Callable[[], None] = always,
             landing: Callable[[], None] = always) -> None:
        """*landing* is the last look at the end, before the button is let go there."""
        self.move(*start)
        ready()
        self.gate()
        self._send(mouse_event(BUTTONS["left"][0]))
        try:
            time.sleep(0.08)
            self.move((start[0] * 4 + end[0]) // 5, (start[1] * 4 + end[1]) // 5)  # far enough to start the drag
            self.move(*end)
            time.sleep(0.08)
            landing()
            self.gate()
        except BaseException:
            win32.send(key_event(ESC), key_event(ESC, True))  # Esc drops nothing where the pointer happens to be
            raise
        finally:
            win32.send(mouse_event(BUTTONS["left"][1]))

    def scroll(self, notches: int, sideways: bool = False, ready: Callable[[], None] = always) -> None:
        for _ in range(abs(notches)):
            ready()
            self.gate()
            self._send(mouse_event(HWHEEL if sideways else WHEEL, data=120 if notches > 0 else -120))
            time.sleep(0.012 + 0.012 * self.pace)

    def press(self, chord: str, times: int = 1, ready: Callable[[], None] = always) -> None:
        keys = parse_chord(chord)
        for _ in range(times):
            ready()
            self.gate()
            with self.holding(keys):
                time.sleep(0.015)
            time.sleep(0.02)

    def write(self, text: str, there: Callable[[], bool] = lambda: True,
              newline: tuple[int, ...] = (ENTER,)) -> None:
        """Type *text*, for as long as *there* says that the window is still the right one."""
        self.written = 0
        for match in PART.finditer(text):
            part = match[0]
            if self.written and part[0] > "\uffff":
                time.sleep(0.05)  # Qt puts these in at once, ahead of letters that still wait in its queue
            self.gate()  # first, as a person who took over is waited for
            if not there():
                return
            self.gate()  # and again, as asking the app took a moment
            self._send(*text_events(part, newline))
            self.written += len(part)
            time.sleep(0.008)


def modifiers_down() -> bool:
    return any(user32.GetAsyncKeyState(vk) & 0x8000 for vk in (SHIFT, CTRL, ALT, WIN, 0x5C))
