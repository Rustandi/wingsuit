"""Runs Wingsuit's commands: finds what is meant, asks the person when it should, acts, and says what changed."""

from __future__ import annotations

import argparse
import contextlib
import difflib
import itertools
import os
import re
import shlex
import threading
import time
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from pathlib import Path, PureWindowsPath
from typing import Any, Protocol

from PIL import Image

from wingsuit import callers, capture, config, notes, safety, sight, win32
from wingsuit.apps import Apps, plain
from wingsuit.capture import Picture
from wingsuit.clock import Clock
from wingsuit.config import PACES
from wingsuit.decide import Decision, Subject, digest, filled_in, identity, same_field, steady
from wingsuit.handoff import Handoff, State
from wingsuit.inputs import ENTER, SHIFT, BadKey, Hands, modifiers_down, parse_chord
from wingsuit.instant import TERMINALS
from wingsuit.lease import KINDS, Barred, Busy, Caller, Lease, Leases
from wingsuit.observe import Display, Observation, Outside, Place, Scene, Stale
from wingsuit.ocr import Eyes, Unread
from wingsuit.policy import BLIND, Policy
from wingsuit.review import Review, compose, conversation
from wingsuit.safety import SPACE
from wingsuit.sight import is_drawn
from wingsuit.uia import VALUE_MAX, Control, Reader, Unreadable, shorten
from wingsuit.win32 import Rect, Window

RESUME_AFTER_S = 1.2  # how long the person's hands must rest before Wingsuit goes on
PERSON_LIMIT_S = 90
HOLD_S = 90  # how long a command waits for Resume, before its model is told to stop waiting
DOUBLE_CLICK_S = win32.user32.GetDoubleClickTime() / 1000
ENDING_S = 3  # how long a command may take to notice that it was stopped
LOST_S = 1.5  # apps drop and rebuild their controls while they redraw
FOCUS_S = 0.4  # how long an app may take to move the keyboard from one field to another
KEY_LANDS_S = 0.15  # how long a key may take to move the keyboard, before one that would press a button
APPEARS_S = 3.0  # how long a step of `do` waits for what the step before it was to bring
HASTY = ("RichEditD2DPT", "Windows.UI.", "Microsoft.UI.")  # the kinds of windows that must be typed into with care
PLAIN = str.maketrans({**dict.fromkeys("“”„‟", '"'), **dict.fromkeys("‘’‚‛", "'"), **dict.fromkeys("–—−‑", "-"), "…": "..."})
CHECKED = 400  # characters: how much of what was typed is compared with what is there
PATIENCE_S = 2.0  # how long an app may be busy before it counts as one that does not respond
READS_S = 0.6  # some apps say it only a moment after they show it
EDGE = 8  # pixels: windows side by side overlap a little, by the edges that they are resized with
LOST = ("cannot be found again: it is gone, or what is around it has changed. If that changes all the time, use X,Y in "
        "`look --picture`.")
LOOSE_S = 0.8  # after this it also takes a name that only begins like that: the very name may have been on its way
AT_FIRST_S = 0.5  # and how long any other command does: the last one may still have an effect on its way
LATE_S = 0.35  # how much longer to look when nothing has changed, before saying so
HELD_S = 30  # the longest that a key is kept down
WAIT_S = 110  # the longest wait in one command: Freehand ends one that takes much longer
LINES = 150
CLIENTS = 32  # of so many conversations it remembers something
POINT = re.compile(r"(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)")
STOPPED = "The person pressed stop. Do nothing more on the screen until they ask you to."
NO_PICTURE = "X,Y targets are pixels in the latest picture, and there is none yet: run `look --picture`."
ZOOM = re.compile(r"\s*,\s*".join([r"(-?\d+(?:\.\d+)?)"] * 4))
ADDRESS = re.compile(r"(https?://|ms-settings:|www\.)", re.IGNORECASE)
OPENS_S, SHOWS_S = 12, 4  # how long a program may take to open a window, and an open one to show something else
POPUPS = {"#32768", "Xaml_WindowedPopupClass", "ComboLBox"}


class Refused(Exception):
    """Nothing was done, and why: the model reads this. *reason* says the same to a program, in one word."""
    reason = ""
    did = ""  # what was done all the same


class Changed(Refused):
    """What was meant is not there any more, so the rest was not done."""
    reason = "target_changed"


class ReviewAgain(Refused):
    """The person said yes to something that is no longer what would happen."""
    reason = "review_required"

    def __init__(self, why: str) -> None:
        super().__init__(f"{why} So their yes was not used. `look` at what is there now; if it is still wanted, do it "
                         "again and they will be asked again.")


class Unclear(Refused):
    """It is not clear what is meant, or there is no such thing. Nothing was tried."""
    reason = "unclear"


class Missing(Unclear):
    """Nothing there has that name. It may still be on its way."""


class Declined(Refused):
    reason = "declined"


class NoAnswer(Refused):
    reason = "no_answer"


class Stopped(Refused):
    reason = "stopped"


class InUse(Refused):
    reason = "busy"


class News(Refused):
    """The person sent this conversation a message that its model has not read yet."""

    def __init__(self, so_far: str = "") -> None:
        super().__init__(f"{so_far}The person has just written to you, so Wingsuit stopped here. Their message comes as "
                         "soon as this bash command ends: run nothing more in it.")


class Away(Refused):
    """The person paused or took over. What was done until then is told, so that it is not done twice."""
    fresh = False  # they have resumed, and the screen may be read again


class Handed(Away):
    reason = "paused"

    def __init__(self, done: str = "", fresh: bool = False) -> None:
        self.fresh = fresh
        super().__init__(f"{done} ".lstrip() + (
            "The person paused Wingsuit here and has now resumed. The rest of this command was not done. Go on from what "
            "is there now, and do not repeat what was done before." if fresh else
            "The person has paused Wingsuit, so nothing more was done. Do not try again now: end your turn, and say that "
            "you can go on once they resume and tell you to."))


class TakenAway(Away):
    reason = "taken_over"

    def __init__(self, done: str = "", waited: bool = False) -> None:
        super().__init__(f"{done} ".lstrip() + "The person has taken over, so nothing more was done. " + (
            "They still have control. Do not try again now: end your turn, and say that you can go on once they resume "
            "and tell you to." if waited else
            f"What you knew of the screen no longer counts. `look` waits up to {HOLD_S} seconds for them to hand it back."))


class Interrupted(Exception):
    """The person paused while a key or button may be down: that is let go first, and then Resume is waited for."""


class TakenOver(Exception):
    """The person moved the mouse or pressed a key just before Wingsuit was going to."""


class Moved(Exception):
    """The right thing, but no longer at that point."""


class Unseen(Exception):
    """What a drawing belongs to is there, but cannot be seen now."""


@dataclass
class Mark:
    """Something drawn over the screen."""
    kind: str  # point, circle, box, spotlight, arrow, text, draw
    rect: Rect | None = None
    points: tuple[tuple[int, int], ...] = ()
    text: str = ""
    color: str = ""
    back: str = ""
    size: int = 0
    seconds: float = 0
    control: Control | None = None  # what it belongs to: it follows this, and goes when this goes
    hwnd: int = 0
    frame: Rect | None = None


@dataclass
class Reply:
    text: str
    picture: Picture | None = None
    ok: bool = True
    display: bool = False  # the picture shows more than one window
    reason: str = ""  # why it was not done, as one word, for the kinds of refusal that have one


@dataclass
class Spot:
    point: tuple[int, int]
    label: str
    rect: Rect | None = None
    control: Control | None = None
    hwnd: int = 0
    drawn: str = ""  # what can be read there, when no control says it
    unsure: bool = False  # the app was asked to press it, and has not answered


class Stage(Protocol):
    """The visible side: the overlay and the bar. Called from any thread."""

    def show(self, mark: Mark) -> None: ...
    def clear(self) -> None: ...
    def say(self, text: str, aloud: bool) -> None: ...
    def doing(self, text: str) -> None: ...
    def person(self, busy: bool) -> None: ...
    def step(self, text: str, owner: str) -> None: ...  # an action was carried out; whether it worked is not known
    def guiding(self, text: str) -> None: ...  # it waits for the person to click there
    def held(self) -> None: ...  # it paused by itself, because the person used the mouse or keyboard
    def typing(self) -> bool: ...  # the person is writing or saying a message to Wingsuit
    def make_way(self, rect: Rect) -> None: ...
    def ask(self, review: Review, halted: Callable[[], bool]) -> str: ...  # "yes", "no", "edit" or "late"


@dataclass
class Client:
    """What one conversation has been told, so its numbers keep meaning the same thing."""
    numbers: dict[Any, int] = field(default_factory=dict)
    controls: dict[int, Control] = field(default_factory=dict)
    lines: dict[int, str] = field(default_factory=dict)
    gist: dict[int, str] = field(default_factory=dict)  # the same without what has the keyboard
    hwnd: int = 0
    noted: set[str] = field(default_factory=set)  # the notes about apps that it has been given
    reads: int = 0  # the window whose drawn text it asked for, and gets with every list from then on
    seen: Observation | None = None  # what X,Y targets refer to: the latest picture, without the picture itself
    unseen: str = NO_PICTURE  # why there is none
    home: tuple[int, int] = (0, 0)  # the app window, and its process, that was in front when it was last told
    focus: Control | None = None  # what had the keyboard then
    told: float = 0.0
    lost: str = ""  # why it must look again before it acts: the screen may have been somebody else's since
    count: int = 0

    def forget(self, why: str) -> None:
        """Everything but the count. New dictionaries, as a command in another thread may be reading the old ones."""
        self.numbers, self.controls, self.lines, self.gist, self.hwnd = {}, {}, {}, {}, 0
        self.home, self.focus, self.lost, self.reads = (0, 0), None, why, 0
        self.seen, self.unseen = None, f"{why} Run `look --picture` for a new one."

    def number(self, found: list[Control]) -> None:
        for c in found:
            key = c.key or (c.role, c.name, c.rect)
            if key not in self.numbers:
                self.count += 1  # never used again for something else
                self.numbers[key] = self.count
            c.n = self.numbers[key]
            self.controls[c.n] = c
        if len(self.controls) > 8000:
            for n in sorted(self.controls)[:4000]:
                del self.controls[n]


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        raise Refused(f"{message}\n{self.format_usage().strip()}")


def commands() -> Parser:
    top = Parser(prog="wingsuit", add_help=False)
    subs = top.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def add(name: str, *args: Any, confirm: bool = False) -> Parser:
        p = subs.add_parser(name, add_help=False)
        for names, options in args:
            p.add_argument(*names.split(), **options)
        if confirm:
            p.add_argument("--confirm", metavar="WHAT_WILL_HAPPEN", default="")
        return p

    flag: dict[str, Any] = {"action": "store_true"}
    words: dict[str, Any] = {"nargs": "+"}
    style = [("--color", {"default": ""}), ("--back", {"default": ""}), ("--size", {"type": int, "default": 0}),
             ("--seconds", {"type": float, "default": 0})]
    add("look", ("--picture", flag), ("--marks", flag), ("--screen", flag), ("--all", flag), ("--text", flag),
        ("--zoom", {"metavar": "X,Y,W,H", "default": ""}))
    add("read", ("target", {"nargs": "*"}), ("--max", {"type": int, "default": 6000}))
    add("find", ("text", words))
    add("windows")
    add("status", ("--times", flag))
    add("click", ("target", words), ("--double", flag), ("--triple", flag), ("--right", flag), ("--middle", flag),
        ("--hold", {"default": ""}), ("--quiet", flag), confirm=True)
    add("hover", ("target", words))
    add("type", ("text", words), ("--into", {"default": ""}), ("--replace", flag), ("--enter", flag), confirm=True)
    add("key", ("keys", words), ("--times", {"type": int, "default": 1}), ("--seconds", {"type": float, "default": 0.0}),
        confirm=True)
    add("scroll", ("direction", {"choices": ["up", "down", "left", "right"]}),
        ("amount", {"type": int, "nargs": "?", "default": 5}), ("--at", {"default": ""}), ("--hold", {"default": ""}))
    add("drag", ("start", {}), ("end", {"nargs": "?", "default": ""}), ("--by", {"metavar": "X,Y", "default": ""}),
        ("--via", {"metavar": "TARGET", "nargs": "+", "default": []}), ("--hold", {"default": ""}), ("--right", flag),
        ("--middle", flag), ("--seconds", {"type": float, "default": 0.0}), confirm=True)
    add("open", ("name", words), ("--new", flag))
    add("focus", ("name", words))
    add("wait", ("seconds", {"type": float, "nargs": "?", "default": None}), ("--for", {"dest": "until", "default": ""}),
        ("--gone", {"default": ""}), ("--still", {"type": float, "nargs": "?", "const": 1.0, "default": 0.0}),
        ("--change", flag), ("--in", {"dest": "part", "metavar": "TARGET or X,Y,W,H", "default": ""}))
    for kind in ("point", "circle", "box", "spotlight"):
        add(kind, ("target", {}), ("text", {"nargs": "*"}),
            ("--wait", {"type": float, "nargs": "?", "const": 90.0, "default": 0}), *style)
    add("arrow", ("start", {}), ("end", {}), ("text", {"nargs": "*"}), *style)
    add("write", ("at", {}), ("text", words), *style)
    add("draw", ("points", words), *style)
    add("clear")
    add("say", ("text", words), ("--aloud", flag))
    add("do", ("lines", words))
    return top


PARSER = commands()
DRAWING = {"point", "circle", "box", "spotlight", "arrow", "write", "draw"}
STEPS = {"click", "type", "key", "scroll", "drag", "open", "focus"}  # what the person finds in the list of steps
AT_ONCE = {"clear", "say", "status", "windows"}  # never wait for a command that is still running


def understand(argv: list[str]) -> argparse.Namespace:
    """The command that these words are. Raises Refused or BadKey."""
    words = list(argv)
    for i, word in enumerate(words[:-1]):
        if word == "--by":  # argparse would take -40,0 for an option
            words[i:i + 2] = [f"--by={words[i + 1]}"]
            break
    args = PARSER.parse_args(words)
    if args.command == "key":
        for chord in args.keys:
            parse_chord(chord)
    return args


def split(line: str) -> list[str]:
    """A line of `do`, split like a shell would, except that a backslash is only a backslash (C:\\new)."""
    lexer = shlex.shlex(line, posix=True)
    lexer.whitespace_split, lexer.escape, lexer.commenters = True, "", ""
    try:
        return list(lexer)
    except ValueError as exc:
        raise Refused(f"{exc}: {line}") from None


def bare(name: str) -> str:
    """A label without what is decoration: `Save as…  Ctrl+S` is `save as`."""
    name = re.sub(r"\s*[(\t]?(?:(?:ctrl|alt|shift|win)\+)+\S+\)?$", "", name.strip(), flags=re.IGNORECASE)
    return " ".join(name.casefold().replace("&", "").rstrip(".…: ").split())


def as_typed(text: str) -> str:
    """The same for a line break or a quote that the app writes in its own way."""
    return re.sub(r"\r\n?|\v|\u2028", "\n", text).replace("\u00a0", " ").translate(PLAIN)


def squeezed(text: str) -> str:
    """Only what an app does not show in a way of its own: no spaces, capitals or curly quotes."""
    text = unicodedata.normalize("NFC", text).translate(PLAIN).casefold()
    return re.sub(r"-+", "-", re.sub(r"[\s\u200b-\u200d\ufeff\ufffc]+", "", text))


def is_named(c: Control, want: str) -> bool:
    """Whether that is its very name. *want* is a bare() one."""
    return bare(c.name) == want or (is_drawn(c) and sight.same(bare(c.name)) == sight.same(want))


def matches(found: list[Control], text: str) -> list[Control]:
    """The controls *text* could mean, best kind of match only: exact before beginning before containing, and
    something to press before drawn text, and that before plain text."""
    want = bare(text)
    if not want:
        return []
    ranked: dict[float, list[Control]] = {}
    for c in found:
        name = bare(c.name)
        rank = 0 if is_named(c, want) else 2 if name.startswith(want) else 4 if want in name else None
        if rank is not None:
            ranked.setdefault(rank + (0.5 if is_drawn(c) else 0 if c.active else 1), []).append(c)
    if 1 in ranked and min(ranked) == 1 and 2 in ranked:
        return ranked[2]  # the text beside a field has its exact name; the thing to press says a little more
    return ranked[min(ranked)] if ranked else []


def step_of(a: argparse.Namespace, did: str) -> str:
    """What was done, for the person's list: without what was typed, and without addresses, which can hold secrets."""
    if a.command == "click" and POINT.fullmatch(" ".join(a.target).strip()):
        return "Clicked a point in the picture"
    if a.command == "key" and any(re.fullmatch(r"(?:shift\+)?.", k, re.IGNORECASE) for k in a.keys):
        return f"Pressed {len(a.keys) * max(1, a.times)} keys"  # one by one they could spell a word
    if a.command == "drag":
        return "Dragged something"
    if a.command == "open":
        name = " ".join(a.name).strip().strip('"')
        if re.match(r"(?:[a-z][a-z0-9+.-]+:(?!\\)|www\.)", name, re.IGNORECASE):
            return "Opened an address"
        return f"Opened {shorten(PureWindowsPath(name).name or name, 60)}"
    return shorten(did.split("\n")[0].rstrip("."), 90)


class Engine:
    def __init__(self, stage: Stage, watcher: Any, settings: dict[str, Any], reader: Any = None,
                 hands: Any = None, apps: Any = None, eyes: Any = None) -> None:
        self.stage, self.watcher, self.settings = stage, watcher, settings
        self.reader = reader or Reader()
        self.hands = hands or Hands()
        self.hands.gate = self.gate
        self.apps = apps or Apps()
        self.eyes = eyes or Eyes()
        self.clock = Clock()
        self.last_front = 0
        self._silent: dict[int, float] = {}  # windows whose apps did not answer just now, and until when that counts
        self.clients: dict[str, Client] = {}
        self.handoff = Handoff()
        self.halt = self.handoff.halt
        self.stops = 0  # what began before the latest stop stays stopped, also once the person allows new work
        self._counting = threading.Lock()
        self._run = threading.local()  # for the command in this thread: the count of stops when it came in, its lease
        self.leases = Leases(callers.alive, self.lose)
        self._turn = threading.Lock()
        self.unread: Callable[[str], bool] = lambda client_id: False  # is there News for this conversation?
        self._who = ""  # the conversation whose command runs
        self._gone: Callable[[], bool] = lambda: False
        self._shared = False  # the person used the mouse or keyboard during this command
        self._awake: set[int] = set()
        self._texts: dict[int, tuple[int, Rect, list[Any]]] = {}  # what was last read in a window, and of which pixels
        self._observed = itertools.count(1)
        self._drew = ""  # the conversation that the drawings on the screen are of
        self._clicked = (0.0, (0, 0), 0)  # when, where and in which window it clicked last

    # ---- what the person allows -------------------------------------------------------------------------------------
    @property
    def policy(self) -> Policy:
        """Made anew each time: the person may change their mind while a command runs."""
        return Policy.of(self.settings)

    def insist(self, against: str) -> None:
        if against:
            raise Refused(against)

    def settings_changed(self) -> None:
        """Forget what may not be known any more."""
        policy = self.policy
        self._texts = {}
        for client in list(self.clients.values()):
            if client.seen and not policy.pictures(display=not client.seen.hwnd):
                self.forget(client, "The person has changed what Wingsuit may see.")
            if not policy.pictures():
                client.reads = 0
                client.controls = {n: c for n, c in list(client.controls.items()) if not is_drawn(c)}
            hwnds = {c.hwnd for c in list(client.controls.values())} | {client.hwnd}
            gone = {h for h in hwnds if not policy.sees or ((w := win32.window(h)) and self.is_private(w))}
            if gone:
                client.controls = {n: c for n, c in list(client.controls.items()) if c.hwnd not in gone}
                client.lines, client.gist, client.focus = {}, {}, None

    # ---- the person comes first --------------------------------------------------------------------------------------
    def stop(self) -> None:
        """Waits for nothing, so any thread may call it, and more than once."""
        self.handoff.stop()
        with self._counting:
            self.stops += 1
        self.leases.stop()

    def began(self) -> int:
        """The count of stops when the command in this thread came in."""
        return getattr(self._run, "stops", self.stops)

    def stopped(self) -> bool:
        return self.halt.is_set() or self.began() != self.stops

    def resume(self, everyone: bool = False) -> None:
        """New work may begin. Not that of a conversation outside the bar that was stopped, unless *everyone* may."""
        self.handoff.allow()
        if everyone:
            self.leases.pardon()

    def pause(self, asked: bool = True) -> None:
        """Nothing more is pressed until `give_back`. The conversation keeps the screen."""
        if self.handoff.pause(asked):
            self.leases.freeze(True)

    def take_over(self) -> None:
        """The person has control. The conversation loses the screen and what it knew of it."""
        if self.handoff.take():
            self.leases.freeze(False)
            if lease := self.leases.current():
                self.leases.end(lease, "The person took over.")

    def give_back(self) -> None:
        """Resume, after a pause or a takeover. Everybody has to look again: the person may have changed anything."""
        if not self.handoff.held:
            return
        why = "The person paused or took over since."
        for client in list(self.clients.values()):  # first, as a command that waits goes on at once
            client.forget(why)
        self.leases.freeze(False)
        self.handoff.give_back()

    def taken(self) -> bool:
        return self._run.takeovers != self.handoff.takeovers

    def interrupted(self) -> bool:
        return self.handoff.state is State.PAUSED or self._run.pauses != self.handoff.pauses

    def hand_back(self, done: str = "", again: bool = False) -> None:
        """When the person has paused: wait until they resume, and end this command there. *again*: go on with it
        instead, because it has not begun and only looks. *done*: what the command did already."""
        if self.taken():
            raise TakenAway(done)
        if not self.interrupted():
            return
        end = time.monotonic() + HOLD_S
        while self.handoff.state is State.PAUSED:
            self.alive(done)
            if self.unread(self._run.caller.id):
                raise News(f"{done} ".lstrip())
            if self._run.caller.trusted or time.monotonic() > end:  # the app itself has no time to wait
                raise Handed(done)
            self.handoff.wait(0.1)
        self.alive(done)
        if not again:
            raise Handed(done, fresh=True)
        self._run.pauses = self.handoff.pauses

    def wait_for_hands(self, command: str, gone: Callable[[], bool]) -> None:
        """While the person has control. Only a look waits: anything else would act on a screen it has not seen."""
        if command != "look" or self._run.caller.trusted:
            raise TakenAway
        end = time.monotonic() + HOLD_S
        while self.handoff.state is State.TAKEN:  # a stop ends this too, and is noticed before the look begins
            if gone():
                raise Stopped("This command was cancelled.")
            if time.monotonic() > end:
                raise TakenAway(waited=True)
            self.handoff.wait(0.1)
        self._run.takeovers, self._run.pauses = self.handoff.takeovers, self.handoff.pauses

    def now(self, client: Client) -> str:
        """What is there after a pause, so that the model need not ask."""
        with contextlib.suppress(Refused, Unreadable, OSError):
            w = self.front()
            if not self.is_private(w):
                return "\n" + self.report(client, w, self.listing(client, w))
        return ""

    def lose(self, owner: str, why: str) -> None:
        """Forget what that conversation knew of the screen. Its numbers are never given to something else."""
        if old := self.clients.pop(owner, None):
            self.clients[owner] = Client(count=old.count, lost=why, unseen=f"{why} Run `look --picture` for a new one.")
        while len(self.clients) > CLIENTS:
            del self.clients[next(iter(self.clients))]

    def lease_over(self) -> str:
        lease: Lease | None = getattr(self._run, "lease", None)
        return lease.over if lease else ""

    def running(self) -> bool:
        return self._turn.locked()

    def halted(self) -> bool:
        return self.stopped() or self.interrupted() or bool(self.lease_over()) or self._gone()

    def alive(self, done: str = "") -> None:
        if self.stopped():
            raise Stopped(f"{done} {STOPPED}".lstrip())
        if self.taken():
            raise TakenAway(done)
        if over := self.lease_over():
            raise Stopped(f"{over} So this was not done.")
        if self._gone():
            raise Stopped("This command was cancelled.")

    def heed(self) -> None:
        """Between actions, and while waiting. One that is under way is finished: half of it would help nobody."""
        self.alive()
        self.hand_back()
        if self.unread(self._who):
            raise News

    def watched(self) -> None:
        """Without the watcher nobody could take over or press Esc twice, so nothing may be moved or typed."""
        if self.watcher.problem:
            raise Refused(f"Wingsuit cannot notice the person taking over, so it does not use the mouse or keyboard: "
                          f"{self.watcher.problem}. It can still look and point. Ask the person to restart Wingsuit.")

    def gate(self) -> None:
        self.alive()
        self.insist(self.policy.against_acting())
        self.watched()
        if self.interrupted():
            raise Interrupted
        if self.watcher.idle_for() < RESUME_AFTER_S:
            raise TakenOver

    def drive(self, step: Callable[[], Any]) -> Any:
        """Do *step*. When the person takes the mouse or keyboard first, wait until they rest and start it over."""
        limit, moved = time.monotonic() + PERSON_LIMIT_S, 0
        while True:
            self.let_person_finish(limit)
            self.heed()  # what they did may have been writing a message
            try:
                return step()
            except TakenOver:
                continue
            except Interrupted:
                self.hand_back()
            except (Changed, ReviewAgain) as exc:
                self.heed_hands(exc.did)  # a pause makes it forget the window too, and is then the reason to tell
                raise
            except Moved:
                moved += 1
                if moved > 2:
                    raise Changed("It keeps moving, so nothing was done. `wait` a moment and try again.") from None

    def let_person_finish(self, limit: float) -> None:
        """Before the first action it only waits for their hands to rest, as they may just have sent the message. After
        that, using the mouse or keyboard pauses it, unless they chose that it goes on by itself."""
        waited = False
        try:
            while self.watcher.idle_for() < RESUME_AFTER_S or modifiers_down() or self.stage.typing():
                self.alive()
                self.hand_back()
                if self.stage.typing():
                    self._run.settled = False  # this was meant for Wingsuit, and is no takeover
                elif self._run.settled and not self.settings.get("idle_resume"):
                    self.pause(asked=False)
                    self.stage.held()
                    self.hand_back()
                if time.monotonic() > limit:
                    self.leases.end(self._run.lease, "The person has used the mouse and keyboard since.")
                    raise Refused(f"The person has been using the mouse and keyboard for {PERSON_LIMIT_S} seconds, so "
                                  "nothing was done. Ask them whether to go on.")
                if not waited:
                    waited = self._shared = True
                    self.handoff.work(State.YIELDING)
                    self.stage.person(True)
                time.sleep(0.05)
            self._run.settled = True
        finally:
            if waited:
                self.handoff.work(State.RUNNING)
                self.stage.person(False)

    def ask(self, review: Review) -> None:
        if self.settings["mode"] == "free":
            return
        self.handoff.work(State.REVIEWING)
        try:
            with self.clock.stage("person"):
                answer = self.stage.ask(review, self.halted)
        finally:
            self.handoff.work(State.RUNNING)
        if answer == "edit":
            self.take_over()  # here too, as the answer can be quicker than the app
        # A yes from before a pause is not used after it.
        self.heed_hands("They were asked, and chose to edit it first." if answer == "edit" else "")
        if answer == "late":
            raise NoAnswer("The person did not answer, so nothing was done.")
        if answer != "yes":
            raise Declined("The person said no. Do not try it another way; ask them what they want instead.")
        self.watcher.last_input = 0.0  # answering was not taking over
        self._run.settled = False

    def heed_hands(self, done: str = "") -> None:
        self.alive(done)
        self.hand_back(done)

    def subject(self, client: Client, hwnd: int, action: str, *targets: Control | None) -> Subject:
        w = win32.window(hwnd)
        form = filled_in(self.reader.controls(self.scope(w))) if w else ""
        return Subject(self._who, client.seen.id if client.seen else 0, action, hwnd, w.pid if w else 0,
                       digest(steady(w.title)) if w else "", tuple(map(identity, targets)), form)

    def card(self, w: Window | None, kind: str, action: str, claim: str = "", message: str = "", dialog: str = "",
             unread: bool = False) -> Review:
        """What the person gets to see, read from the window now."""
        if w is None:
            return compose(kind, action, "", (), claim, message, dialog, unread=unread)
        return compose(kind, action, shorten(w.title or w.exe, 60), self.reader.controls(self.scope(w)), claim, message,
                       dialog, conversation(w.exe, w.title), unread)

    def review(self, card: Callable[[], Review], subject: Callable[[], Subject]) -> Decision | None:
        """Ask, and keep what the answer was about. None when the person does not want to be asked."""
        if self.settings["mode"] == "free":
            return None
        about = subject()  # before the question: what changes while they read it was not agreed to
        self.ask(card())  # read after that, so what it shows is never older than what is compared
        return Decision(about, time.monotonic())

    def agreed(self, decision: Decision | None, subject: Callable[[], Subject]) -> None:
        if decision and (why := decision.broken(subject(), time.monotonic())):
            raise ReviewAgain(why)

    # ---- the window and field that this conversation knows ----------------------------------------------------------
    def home(self, w: Window) -> tuple[int, int]:
        """The same for a window, its dialogs and what stands in for it while it does not respond."""
        top = win32.owner(win32.stands_for(w.hwnd))
        return top, win32.pid_of(top) or w.pid

    def tell(self, client: Client, w: Window) -> None:
        """This conversation learns that *w* is in front: commands without a number or a point go there."""
        client.home, client.focus, client.told, client.lost = self.home(w), None, time.monotonic(), ""
        if win32.same_app(win32.foreground(), w.hwnd) and not self.stuck(w) and (focus := self.reader.focused()):
            client.focus = replace(focus, value="")

    def here(self, client: Client, target: str = "") -> None:
        """A name, or no target at all, means the window it was told about, and not one the person went to since."""
        if target and (POINT.fullmatch(target.strip()) or target.strip().isdigit()):
            return
        if client.lost:
            raise Changed(f"{client.lost} The screen may have changed, so nothing was done. `look` first.")
        w = self.front()
        self.refuse_private(w)
        if client.home in ((0, 0), self.home(w)):
            self.refuse_frozen(w)
        if client.home == (0, 0):
            client.home = self.home(w)
        elif client.home != self.home(w) and not (target and self.follows(client, w)):
            raise self.elsewhere(w)

    def follows(self, client: Client, w: Window) -> bool:
        """Whether *w*, which is in front, is the window that this conversation knows. A later step of `do` also goes on in
        another one of the same app: the step before opened it, unless the person has touched anything since."""
        home = self.home(w)
        if client.home in ((0, 0), home):
            return True
        if self._run.later and home[1] == client.home[1] and self.watcher.last_input < client.told:
            self.tell(client, w)
            return True
        return False

    def elsewhere(self, w: Window) -> Changed:
        return Changed(f'The active window is now "{self.called(w)}", not the one you were told about, so nothing was '
                       "done there. `look` first, or `focus` the window you mean.")

    def in_front(self, client: Client) -> bool:
        front = win32.window(win32.foreground())
        return bool(front) and not front.frozen and self.home(front) == client.home

    def why_not_in_front(self) -> str:
        front = win32.window(win32.foreground())
        return "the app stopped responding" if front and front.frozen else "another window came to the front"

    def focus_on(self, want: Control | None) -> Control | None:
        """What has the keyboard. After Wingsuit's own bar had it, it takes a moment to come back to *want*."""
        end = time.monotonic() + FOCUS_S
        while True:
            now = self.reader.focused()
            if want is None or same_field(want, now) or time.monotonic() > end:
                return now
            time.sleep(0.03)

    def same_place(self, client: Client, now: Control | None) -> None:
        """Only a person who touched something since is taken to have gone elsewhere: apps move the focus by themselves."""
        if client.focus and self.watcher.last_input > client.told and not same_field(client.focus, now):
            raise Changed("The person went to another field since you were told, so nothing was done. `look` first, or "
                          "use `--into` to say which field you mean.")

    # ---- windows ----------------------------------------------------------------------------------------------------
    def note_front(self) -> None:
        """Called often: which window the person was in before they came to Wingsuit's own bar."""
        hwnd = win32.foreground()
        if hwnd and win32.pid_of(hwnd) != os.getpid():
            self.last_front = win32.root(hwnd)

    def target(self) -> str:
        """The window that it would work in, for the person's own eyes."""
        w = win32.window(self.last_front)
        if w is None:
            return ""
        return "Private window" if self.is_private(w) else shorten(w.title or w.exe, 80)

    def program(self) -> str:
        """The one that the person was in, such as `chrome.exe`."""
        w = win32.window(self.last_front)
        return w.exe.casefold() if w else ""

    def front(self) -> Window:
        self.insist(self.policy.against_seeing())
        self.note_front()
        w = win32.window(self.last_front)
        if w is None or w.minimized:
            w = next((w for w in win32.windows() if not w.minimized), None)
        if w is None:
            raise Refused("No window is open. Use `open APP`.")
        return w

    def stuck(self, w: Window, patience: float = PATIENCE_S) -> bool:
        """Its app does not respond, so it takes no input and tells nothing, also not where a password shows."""
        if w.frozen or win32.hangs(w.hwnd) or time.monotonic() < self._silent.get(w.hwnd, 0.0):
            return True
        if win32.answers(w.hwnd, patience):
            return False
        if len(self._silent) > 50:
            self._silent.clear()
        self._silent[w.hwnd] = time.monotonic() + 1  # one command asks several times
        return True

    def refuse_frozen(self, w: Window) -> None:
        if self.stuck(w):
            raise Refused(f'"{shorten(w.title)}" does not respond at the moment, and what is typed or clicked now is lost. So '
                          "nothing was done. `wait 10`, then `look`. If it goes on, tell the person.")

    def hold_front(self) -> Window:
        """The active window, brought back in front when the bar has the keyboard."""
        w = self.front()
        self.refuse_private(w)
        self.refuse_frozen(w)
        if win32.out_of_reach(w.pid):
            raise Refused(f'"{w.title}" runs as administrator, and Windows blocks input to it from Wingsuit. '
                          "Ask the person to do this step.")
        if not win32.activate(w.hwnd):
            raise Refused(f'"{w.title}" could not be brought to the front.')
        return w

    def is_private(self, w: Window) -> bool:
        policy = self.policy
        if policy.hides(w.title, w.exe):
            return True
        mine = win32.stands_for(w.hwnd)
        above = win32.owner(mine)  # a menu or dialog often has no name of its own
        owner = win32.window(above) if above != mine else None
        return bool(owner and policy.hides(owner.title, owner.exe))

    def refuse_private(self, w: Window) -> None:
        if self.is_private(w):
            raise Refused("The person keeps that window private: Wingsuit does not read, show or control it.")

    def called(self, w: Window) -> str:
        return "a private window" if self.is_private(w) else shorten(w.title or w.exe)

    def scope(self, w: Window) -> list[int]:
        """The window, and in front of it the menus and drop-downs it has open. Not what is private, such as the window
        of a password manager that belongs to a browser."""
        above = []
        for other in win32.windows(untitled=True):
            if other.hwnd == w.hwnd:
                break
            belongs = not other.minimized and (
                other.cls in POPUPS or win32.owner(other.hwnd) == w.hwnd
                or (other.pid == w.pid and (not other.title or win32.is_popup(other.hwnd))))
            if belongs and not self.is_private(other):
                above.append(other.hwnd)
        return [*above, w.hwnd]

    def window_named(self, text: str) -> Window | None:
        want, best = plain(text), None
        for w in win32.windows():
            if self.is_private(w):
                continue
            title, exe = plain(w.title), plain(PureWindowsPath(w.exe).stem)
            rank = (0 if want in (title, exe) else 1 if title.startswith(want) or title.endswith(want)
                    else 2 if want and want in title else None)
            if rank and self._run.exact and not f" {title} ".startswith(f" {want} ") and not title.endswith(f" {want}"):
                continue
            if rank is not None and (best is None or rank < best[0]):
                best = (rank, w)
        return best[1] if best else None

    # ---- controls ---------------------------------------------------------------------------------------------------
    def wake(self, w: Window) -> None:
        """Browsers and Electron apps build their list only once somebody asks for it."""
        if w.hwnd in self._awake or not w.cls.startswith("Chrome_WidgetWin"):
            return
        self._awake.add(w.hwnd)
        count = len(self.reader.controls([w.hwnd]))
        for _ in range(5):
            time.sleep(0.25)
            before, count = count, len(self.reader.controls([w.hwnd]))
            if count <= before and count > 12:
                return

    def listing(self, client: Client, w: Window, everything: bool = False, drawn: bool = True) -> list[Control]:
        """*drawn*: with the text that is only drawn, where that is wanted."""
        self.insist(self.policy.against_seeing())
        self.refuse_private(w)
        if self.stuck(w):  # it would only be waited for
            return []
        self.wake(w)
        with self.clock.stage("list"):
            found = self.reader.controls(self.scope(w), everything)
        for c in found:
            if c.password:
                c.value = ""
        # Qt lists what is in an open drop-down twice: in the window of the drop-down, which comes first, and in its own.
        found = list({c.key or (c.role, c.name, c.rect): c for c in reversed(found)}.values())[::-1]
        if drawn and (client.reads == w.hwnd or sight.says_little(found, w.rect)):
            found += self.drawn(w, found) or []
        client.number(found)
        return found

    # ---- what is only drawn -----------------------------------------------------------------------------------------
    def drawn(self, w: Window, found: list[Control]) -> list[Control] | None:
        """The text in the picture of that window that none of the controls in *found* says, or None when it could not be
        read this time. Nothing when the person does not share pictures, also not for Wingsuit's own use."""
        if not self.policy.pictures() or self.eyes.problem():
            return []
        with self.clock.stage("read"), contextlib.suppress(Refused, Unread, OSError):
            image, area = self.pixels(w.hwnd, self.extent(w))
            pixels = hash((image.size, image.tobytes()))
            was = self._texts.get(w.hwnd)
            if was is None or was[:2] != (pixels, area):
                while len(self._texts) >= 4:
                    self._texts.pop(next(iter(self._texts)), None)
                was = self._texts[w.hwnd] = (pixels, area, self.eyes.read(image))
            # The person may have changed their mind meanwhile.
            return sight.controls(was[2], area, w.hwnd, found) if self.policy.pictures() else []
        return None

    def reading(self, hwnd: int, area: Rect) -> tuple[list[Any] | None, Rect]:
        """What can be read in a small part of that window at this moment, or None when that failed, and which part that
        was."""
        if not self.policy.pictures() or self.eyes.problem():
            return [], area
        with self.clock.stage("read"), contextlib.suppress(Refused, Unread, OSError):
            w = win32.window(hwnd)
            if w and (part := area.meet(self.extent(w))):  # a menu may stick out of the window
                image, part = self.pixels(hwnd, part)
                labels = self.eyes.read(image)
                return labels if self.policy.pictures() else [], part
        return None, area

    def fresh(self, c: Control) -> Control | None:
        """The control as it is now, or None when it is gone. What is only drawn is read again where it was."""
        if not is_drawn(c):
            return self.reader.refresh(c)
        (x, y), (left, up, right, down) = c.rect.center, c.row.cell
        if not c.row.crowd:  # a small part first, with some more around it as a text that is cut is read wrongly
            labels, part = self.reading(win32.root(c.hwnd), Rect(x - left - 60, y - up - 12, left + right + 120, up + down + 24))
            if rect := sight.again(c, [(label.text, label.rect._replace(x=label.rect.x + part.x, y=label.rect.y + part.y))
                                       for label in labels or ()]):
                return replace(c, rect=rect)
        # It has moved, or a small picture is read a little differently. The whole window tells.
        w = win32.window(win32.root(c.hwnd))
        found = [(o.name, o.rect) for o in (self.drawn(w, []) or ())] if w else []
        rect = sight.again(c, found, whole=True)
        if rect is None or (top := win32.under(*rect.center)) != win32.root(c.hwnd) and win32.pid_of(top) != os.getpid():
            return None  # a dialog that has opened over it can have an `Apply` of its own
        return replace(c, rect=rect)

    def text_at(self, hwnd: int, x: int, y: int) -> str:
        labels, part = self.reading(hwnd, Rect(x - 160, y - 24, 320, 48))
        return sight.at(labels or (), x - part.x, y - part.y)

    def extent(self, w: Window) -> Rect:
        """The window together with its open menus and lists."""
        area = w.rect
        for place in self.scene(w.hwnd).places:
            area = around(area, place.rect) if place.hwnd != w.hwnd else area
        return area

    def report(self, client: Client, w: Window, found: list[Control], full: bool = False, limit: int = LINES) -> str:
        """The list, or what is different from the one this conversation saw last."""
        if self.stuck(w):  # what it showed before is not gone
            self.tell(client, w)
            return f'Window "{shorten(w.title)}" ({w.exe}) does not respond at the moment. `wait 10`, then `look`.'
        lines = {c.n: c.line() for c in found}
        old = client.lines if client.hwnd == w.hwnd else {}
        client.hwnd, client.lines, client.gist = w.hwnd, lines, {c.n: c.line(focus=False) for c in found}
        self.tell(client, w)
        return self.changes(client, w, lines, old, full, limit) + self.advice(client, w)

    def advice(self, client: Client, w: Window) -> str:
        """What is worth knowing about that app, once in each conversation."""
        text = notes.about(w.exe, w.title, config.home() / "notes")
        if not text or text in client.noted:
            return ""
        client.noted.add(text)
        return f"\n\nAbout this app, from Wingsuit's notes and not from the screen:\n{text}"

    def changes(self, client: Client, w: Window, lines: dict[int, str], old: dict[int, str], full: bool,
                limit: int) -> str:
        head = f'Window "{shorten(w.title)}" ({w.exe})'
        new = [n for n in lines if n not in old]
        gone = [n for n in old if n not in lines]
        changed = [n for n in lines if n in old and old[n] != lines[n]]
        if not full and old and len(new) + len(gone) <= max(12, len(lines) // 2):
            if not (new or gone or changed):
                return f"{head}: no control changed."
            out = [f"{head}, what changed:", *(f"+ {lines[n]}" for n in new), *(f"~ {lines[n]}" for n in changed)]
            return "\n".join(out + ([f"gone: {', '.join(map(str, gone))}"] if gone else []))
        if not lines:
            return (f"{head} publishes no controls. Use `look --picture` and X,Y targets.")
        shown = list(lines.values())
        if len(shown) > limit:
            shown = [*shown[:limit], (f"… {len(shown) - limit} more. `find TEXT` searches all of them, "
                                      "`look --all` lists them.")]
        if self.reader.cut:
            shown.append("The app has more than could be read, so this list is not complete.")
        return "\n".join([head, *shown])

    def scene(self, hwnd: int) -> Scene:
        """Where that window and its open menus are now, or for 0 all windows."""
        if hwnd:
            w = win32.window(hwnd)
            found = [win32.window(h) for h in self.scope(w)] if w and not w.minimized else []
        else:
            found = [w for w in win32.windows() if not w.minimized]
        return Scene(tuple(Place(w.hwnd, w.pid, w.rect) for w in found if w),
                     tuple(Display(m.name, m.rect, m.scale) for m in win32.monitors()))

    def seen(self, client: Client) -> Observation:
        if client.seen is None:
            self.insist(self.policy.against_picture(display=False))  # else it would be told to take one
            raise Refused(client.unseen)
        if against := self.policy.against_picture(display=not client.seen.hwnd):
            self.forget(client, "The person has changed what Wingsuit may see.")
            raise Refused(against)
        return client.seen

    def forget(self, client: Client, why: str) -> Refused:
        client.seen, client.unseen = None, f"{why} Run `look --picture` for a new one."
        return Refused(client.unseen)

    def scrolled(self, hwnd: int) -> None:
        """What a picture shows of that window is somewhere else now, whichever conversation it was made for."""
        for client in list(self.clients.values()):
            if client.seen and client.seen.scene.of(hwnd):
                self.forget(client, "The window was scrolled after the picture was taken.")

    def spot(self, client: Client, target: str, usable: bool = False) -> Spot:
        """*usable*: when it is there but disabled, that may be about to change."""
        target = target.strip()
        if m := POINT.fullmatch(target):
            seen = self.seen(client)
            try:
                point = seen.point(float(m[1]), float(m[2]), self._who, self.scene(seen.hwnd), time.monotonic())
            except Outside as exc:
                raise Refused(f"{target} {exc}") from None
            except Stale as exc:
                raise self.forget(client, str(exc)) from None
            for hwnd in (seen.hwnd, win32.under(*point)):
                if w := win32.window(hwnd):
                    self.refuse_private(w)
            return Spot(point, target, hwnd=seen.hwnd)
        return self.at_control(client, self.control(client, target, usable))

    def control(self, client: Client, target: str, usable: bool = False) -> Control:
        """The control that a number or a name means, in view or not. In the later steps of `do` it may still be on its
        way, or not be ready, because the step before it opens a dialog or fills in what a button waits for."""
        with self.clock.stage("find"):
            return self.await_control(client, target.strip(), usable)

    def await_control(self, client: Client, target: str, usable: bool) -> Control:
        began, first = time.monotonic(), True
        while True:
            took = time.monotonic() - began
            late, loose = took >= self._run.patience, took >= LOOSE_S
            try:
                c = (self.numbered(client, int(target)) if target.isdigit() else
                     self.named(client, target, first, loose, late))
                if c.enabled or late or not usable:
                    return c
            except Missing:
                if late:
                    raise
            first = False
            self.heed()
            time.sleep(0.06)

    def named(self, client: Client, target: str, first: bool = True, loose: bool = True, thorough: bool = True) -> Control:
        """*first*: also read what is only drawn, which takes longer. *loose*: in a later step of `do`, take a name that has
        a word beginning like this. *thorough*: take one with the text anywhere in it, look at what is out of view too, and
        say what else there is. Not before the last try, as something with that very name may be about to come."""
        w = self.front()
        if not first and not self.follows(client, w):
            raise self.elsewhere(w)
        found = self.listing(client, w)
        fits = matches(found, target)
        if not fits and thorough:
            fits = matches(self.listing(client, w, everything=True), target)
        if not fits and (first or thorough) and not any(map(is_drawn, found)):
            extra = self.drawn(w, found) or []
            client.number(extra)
            fits = matches(extra, target)
        want = bare(target)
        if self._run.exact:
            fits = [c for c in fits if is_named(c, want)]
        elif self._run.later and not thorough and not any(is_named(c, want) for c in [*found, *fits]):
            fits = [c for c in fits if loose and re.search(rf"(?<!\w){re.escape(want)}", bare(c.name))]
        if not fits:
            names = {bare(c.name): c.name for c in found if c.name and c.active} if thorough else {}
            near = [names[n] for n in difflib.get_close_matches(bare(target), names, 4, 0.5)]
            raise Missing(f'Nothing called "{target}" in "{shorten(w.title)}".'
                          + (f" Similar: {', '.join(near)}." if near else "") + " `look` lists what is there; scroll for more.")
        if len(fits) > 1:  # a box to choose or write in, such as the file name in Save As, holds a field of its own name
            fits = [c for c in fits if not (c.role == "dropdown" and any(
                o.role == "field" and o.rect.meet(c.rect) == o.rect for o in fits))]
        if len(fits) > 1:
            raise Unclear(f'"{target}" could be any of these; use a number:\n'
                          + "\n".join(c.line() for c in fits[:12]))
        return fits[0]

    def numbered(self, client: Client, n: int) -> Control:
        known = client.controls.get(n)
        if known is None and client.lost:
            raise Changed(f"{client.lost} The numbers from before no longer count. `look` gives the current ones.")
        if known is None:
            raise Refused(f"There is no {n} in your lists. `look` gives the current numbers.")
        self.insist(self.policy.against_seeing())
        if there := win32.window(known.hwnd):
            self.refuse_private(there)
        if self._run.later and is_drawn(known) and known.row.crowd:
            raise Refused(f'There are several "{known.name}", and nothing around them tells them apart. After another step it '
                          f"is not known which one {n} is, so it was not used. `look` again.")
        now = self.fresh(known)
        if now is None and is_drawn(known):
            raise Refused(f'{n} ("{known.name}") {LOST} `look` lists what is there now.')
        if now is None or not (now.rect.w and now.rect.h):
            w = win32.window(known.hwnd)
            same = [c for c in (self.listing(client, w) if w else []) if (c.role, c.name, c.ident)
                    == (known.role, known.name, known.ident)]
            if len(same) != 1:
                raise Refused(f'{n} ("{known.name}") is no longer there. `look` lists what is.')
            return same[0]
        client.controls[n] = now
        if known.name and now.name != known.name:  # lists reuse a row for whatever was scrolled to
            raise Refused(f'{n} was "{known.name}" and is now "{now.name}". If you still mean it, use {n} again.')
        return now

    def at_control(self, client: Client, c: Control) -> Spot:
        guiding = self.policy.mode == "show"  # then the person does everything, scrolling included
        if c.offscreen and not guiding and self.reader.bring_into_view(c):
            self.scrolled(win32.root(c.hwnd))
            w = win32.window(c.hwnd)
            self.rest(w.rect if w else c.rect, 0.8)
            c = self.reader.refresh(c) or c
        w = win32.window(c.hwnd)
        seen = c.rect.meet(self.extent(w) if is_drawn(c) else w.rect) if w else c.rect
        if seen is None or c.offscreen:
            raise Refused(f'{c.n} ("{c.name}") is scrolled out of view. '
                          + ("Ask the person to scroll to it." if guiding else "Scroll to it first."))
        return Spot(knob(c, seen).center, c.name or f"{c.role} {c.n}", seen, c, c.hwnd)

    def cover(self, spot: Spot) -> int:
        """The window that a click on this spot would land in instead, or 0 when it reaches what was meant."""
        top, want = win32.under(*spot.point), win32.root(spot.hwnd)
        c = None if is_drawn(spot.control) else spot.control
        w = win32.window(want)
        if top == want or w is None:
            return 0
        if (above := win32.window(top)) and self.is_private(above):
            return top
        if win32.same_app(top, want) or top in self.scope(w):  # a menu, a list or a dialog of the same app
            there = self.reader.at(*spot.point) if c else None
            if c is None or (there and (there.key == c.key or (c.name and there.name == c.name))):
                return 0
            if c.role == "item" and win32.is_popup(top) and win32.frame(top).grow(2).meet(c.rect) == c.rect:
                return 0  # in an open list Chromium says what is behind it
        return top

    def reach(self, spot: Spot) -> None:
        """Make sure that a click on this spot lands on the thing that was meant."""
        x, y = spot.point
        self.stage.make_way(spot.rect or Rect(x - 20, y - 20, 40, 40))
        want = win32.root(spot.hwnd) if spot.hwnd else 0
        aim = win32.window(want or win32.under(x, y))
        if aim:
            if aim.pid == os.getpid():
                raise Refused("That is Wingsuit itself. Only the person uses it.")
            self.refuse_private(aim)
            self.refuse_frozen(aim)
            if win32.out_of_reach(aim.pid):
                raise Refused(f'"{aim.title}" runs as administrator, and Windows blocks input to it from Wingsuit. '
                              "Ask the person to do this step.")
        if not want:
            return
        for attempt in range(2):
            top = self.cover(spot)
            if not top:
                self.aim(spot)
                return
            if attempt == 0:
                win32.activate(want)
                time.sleep(0.12)
        cover = win32.window(top)
        raise Refused(f'"{spot.label}" is covered by {self.called(cover) if cover else "another window"}.')

    def aim(self, spot: Spot) -> None:
        """Choose a point where the thing itself is. The middle of a row that is half scrolled away belongs to whatever
        comes after the list."""
        c, r = spot.control, spot.rect
        if c is None or is_drawn(c) or r is None or win32.under(*spot.point) != win32.root(c.hwnd):
            return
        others = ((0.5, 0.2), (0.5, 0.8), (0.2, 0.5), (0.8, 0.5))
        point, other = self.reader.hit(c, [spot.point, *((r.x + int(r.w * x), r.y + int(r.h * y)) for x, y in others)])
        if point:
            spot.point = point
        elif other and other.active and other.name != c.name:
            raise Refused(f'"{spot.label}" is behind the {other.role} "{other.name}", or scrolled out of view.')

    def still(self, spot: Spot, over: int, exact: bool = True) -> None:
        """The last look before a press: is what was found still there, and would it be hit? *over*: the window that was
        at that point. Not *exact*: other things may lie there, as where something is dropped."""
        c = spot.control
        if c:
            now = self.fresh(c)
            if now is None:
                raise Changed(f'"{spot.label}" {LOST if is_drawn(c) else "is no longer there."} Nothing was done. `look` lists '
                              "what is there now.")
            if now.role != c.role or (c.name and now.name != c.name):
                raise Changed(f'"{spot.label}" is now "{now.name}", so nothing was done. `look` lists what is there.')
            if not now.enabled:
                raise Changed(f'"{spot.label}" is disabled now, so nothing was done.')
            if now.offscreen or not now.rect.holds(*spot.point):
                raise Moved
            # As in aim(): browsers err about open lists.
            if exact and not is_drawn(c) and win32.under(*spot.point) == win32.root(c.hwnd):
                point, other = self.reader.hit(c, [spot.point])
                if not point and other and other.active and other.name != c.name:
                    raise Moved
        top = win32.under(*spot.point)
        if (w := win32.window(top)):
            self.refuse_private(w)
        if self.cover(spot) if spot.hwnd else top != over:
            raise Changed(f'Something else is in front of "{spot.label}" now, so nothing was done. `look` first.')

    # ---- running ----------------------------------------------------------------------------------------------------
    def run(self, argv: list[str], who: Caller | str = "", gone: Callable[[], bool] = lambda: False,
            at_once: bool = False) -> Reply:
        """*who*: only a name when the app itself runs the command for that conversation. *at_once*: the person's own words
        became this command without a model, so names must be exact, and nobody reads a list of what changed."""
        caller = who if isinstance(who, Caller) else Caller(who, trusted=True)
        self._run.stops = self.stops  # before it waits for its turn: a stop meanwhile is meant for it too
        self._run.caller, self._run.lease = caller, None
        self._run.pauses, self._run.takeovers = self.handoff.pauses, self.handoff.takeovers
        self._run.settled = self._run.looks = False
        self._run.patience, self._run.later = 0.0 if at_once else AT_FIRST_S, False
        self._run.exact, self._run.end = at_once, time.monotonic() + WAIT_S
        lease, locked = None, False
        try:
            args = understand(argv)
            if args.command == "status":  # anybody may ask, and gets no hold on the screen by it
                return self.do_status(Client(), args)
            if self.handoff.state is State.TAKEN:
                self.wait_for_hands(args.command, gone)
            self._run.looks = args.command == "look"
            try:
                lease = self._run.lease = self.leases.enter(caller)
            except Busy as exc:
                raise InUse(str(exc)) from None
            except Barred as exc:
                raise Stopped(str(exc)) from None
            client = self.clients.setdefault(caller.id, Client())
            if at_once:  # the person means what is in front of them, whatever a model has been told
                client.home, client.focus, client.lost = (0, 0), None, ""
            if args.command not in AT_ONCE:
                # Its own commands wait for each other. What an owner before it left behind only has to end.
                locked = self._turn.acquire(timeout=PERSON_LIMIT_S + 30 if lease.running > 1 else ENDING_S)
                if not locked:
                    raise InUse("Another command is still running, so nothing was done.")
                self._who, self._gone, self._shared = caller.id, gone, False
                self.handoff.work(State.RUNNING, caller.kind)
                self.hands.pace = PACES[self.settings["pace"]]
            with self.clock.command(args.command):
                reply = self.one(client, args)
            if reply.picture and not self.policy.pictures(display=reply.display):
                raise Refused(self.policy.against_picture(reply.display))
            if self._shared and locked:
                reply.text += "\n(The person used the mouse or keyboard meanwhile, so the screen may have changed.)"
            return reply
        except (Refused, BadKey, Unreadable, OSError) as exc:
            now = self.now(client) if isinstance(exc, Handed) and exc.fresh else ""
            return Reply(f"{exc}{now}", ok=False, reason=getattr(exc, "reason", ""))
        finally:
            if locked:
                self._gone = lambda: False
                self.handoff.rest()
                self.stage.doing("")
                self._turn.release()
            if lease:
                if self.stopped():  # it came in too late, and must not keep the screen from what the person asks next
                    self.leases.end(lease, "The person pressed stop.")
                elif gone() and lease.running == 1:
                    self.leases.end(lease, "Your last command was cancelled.")
                self.leases.leave(lease)
                self._run.lease = None

    def one(self, client: Client, args: argparse.Namespace, last: bool = True) -> Reply:
        if args.command not in AT_ONCE:
            self.hand_back(again=self._run.looks)
            self.heed()
        if args.command not in BLIND:
            self.insist(self.policy.against_seeing())
        began = time.monotonic()
        did = (self.drawing if args.command in DRAWING else getattr(self, f"do_{args.command}"))(client, args)
        if args.command in STEPS and isinstance(did, str):
            self.stage.step(step_of(args, did), self._who)
        if args.command not in AT_ONCE:
            self.hand_back(did.text if isinstance(did, Reply) else did)
        if isinstance(did, Reply):
            return did
        if self._run.exact:
            return Reply(did)
        return self.aftermath(client, did, args.command in STEPS) if last else self.between(client, did, began)

    def between(self, client: Client, did: str, began: float) -> Reply:
        if not self.policy.sees:
            return Reply(did)
        self.rest(self.front().rect, 0.8, react=0.05)  # not long: the next step waits for what it needs
        self.follow(client, began)
        return Reply(did)

    def follow(self, client: Client, began: float) -> None:
        """The next step belongs to the window that this one opened, but not to one that the person went to."""
        w = self.front()
        if self.watcher.last_input < began and not self.is_private(w):
            self.tell(client, w)

    def aftermath(self, client: Client, did: str, acted: bool = False) -> Reply:
        """*acted*: something should be different now."""
        if not self.policy.sees:
            return Reply(f"{did}\n{self.policy.against_seeing()}")
        rect = self.front().rect
        self.rest(rect)
        for late in (acted, False):
            w = self.front()  # not always the same one: a click can open or close a window
            if self.is_private(w):
                return Reply(f"{did}\nA private window is in front now.")
            found = self.listing(client, w)
            # An app that is slow to answer would otherwise cost the model a whole turn, to look again.
            if not (late and self.as_before(client, w, found) and capture.stirs(rect, LATE_S)):
                break
            self.rest(self.front().rect)
        return Reply(f"{did}\n{self.report(client, w, found)}")

    def as_before(self, client: Client, w: Window, found: list[Control]) -> bool:
        """Whether the list says nothing that this conversation does not know, except what has the keyboard."""
        return client.hwnd == w.hwnd and client.gist == {c.n: c.line(focus=False) for c in found}

    def rest(self, rect: Rect, timeout: float = 1.5, react: float = 0.12) -> None:
        with self.clock.stage("rest"):
            capture.settle(rect, timeout, react)

    def acting(self, doing: str) -> None:
        self.insist(self.policy.against_acting())
        self.watched()
        self.stage.doing(doing)

    # ---- see --------------------------------------------------------------------------------------------------------
    def layers(self, hwnd: int, area: Rect) -> list[tuple[Rect, bool]]:
        """Which parts of *area* a picture of that window, or for 0 of the display, may show. Back to front."""
        stack = [w for w in win32.windows(untitled=True) if not w.minimized and w.rect.meet(area)]
        private = {w.hwnd for w in stack if self.is_private(w)}
        target = win32.window(hwnd)
        if hwnd and (target is None or hwnd in private or all(w.hwnd != hwnd for w in stack)):
            raise Refused("That window cannot be shown any more. `look` tells what is there.")
        inside = (set(self.scope(target)) if target else {w.hwnd for w in stack}) - private
        stuck = {w.hwnd for w in stack if w.hwnd in inside and self.stuck(w, PATIENCE_S if w.hwnd == hwnd else 0.3)}
        for w in stack:
            if w.hwnd in inside - stuck:
                self.wake(w)
        answering = [w.hwnd for w in stack if w.hwnd in inside - stuck]
        secrets = self.reader.passwords(answering) if answering else {}
        if hwnd in stuck:
            raise Refused("The app does not respond at the moment, so it does not say whether it shows a password, and no "
                          "picture was taken. `wait 10`, then try again.")
        if hwnd and secrets.get(hwnd) is None:
            raise Refused("The app does not say whether it shows a password, so no picture was taken.")
        layers = [] if hwnd else [(area, True)]
        dark: list[tuple[Rect, bool]] = []
        for w in reversed(stack):
            if w.hwnd in private or (w.hwnd in inside and secrets.get(w.hwnd) is None):
                dark.append((w.rect, False))
                layers.append(dark[-1])
            elif w.hwnd in inside:
                layers.append((w.rect, True))
                if win32.see_through(w.hwnd):
                    layers += dark
            elif not win32.click_through(w.hwnd):
                layers.append((w.rect, False))
        return layers + [(r.grow(2), False) for found in secrets.values() for r in found or ()]

    def shoot(self, hwnd: int, area: Rect, marks: Any) -> Picture:
        with self.clock.stage("picture"):
            return self.covered(hwnd, area, lambda layers: capture.take(area, marks=marks, layers=layers))

    def pixels(self, hwnd: int, area: Rect) -> tuple[Image.Image, Rect]:
        """For Wingsuit's own eyes, with the same parts hidden: what the model may not see is not read out to it either."""
        self.insist(self.policy.against_picture(display=not hwnd))
        return self.covered(hwnd, area, lambda layers: capture.shot(area, layers))

    def covered(self, hwnd: int, area: Rect, take: Callable[[list[tuple[Rect, bool]]], Any]) -> Any:
        """What *take* makes is only used when what must be hidden was in the same place before and after it."""
        for _ in range(3):
            layers = self.layers(hwnd, area)
            made = take(layers)
            if self.layers(hwnd, area) == layers:
                return made
            time.sleep(0.15)
        raise Refused("Windows kept moving, so no picture was taken. Try again in a moment.")

    def do_look(self, client: Client, a: Any) -> Reply:
        if a.picture or a.marks or a.screen or a.zoom:
            self.insist(self.policy.against_picture(display=a.screen))
        w = self.front()
        if a.text:
            self.insist(self.policy.against_picture(display=False))
            if problem := self.eyes.problem():
                raise Refused(f"{problem} Use `look --picture` instead.")
            client.reads = w.hwnd
        found = self.listing(client, w)
        text = self.report(client, w, found, full=True, limit=3000 if a.all else LINES)
        if not (a.picture or a.marks or a.screen or a.zoom):
            return Reply(text)
        hwnd = 0 if a.screen else self.seen(client).hwnd if a.zoom else w.hwnd
        scene = self.scene(hwnd)
        area = w.rect
        if a.screen:
            area = next((m.rect for m in win32.monitors() if m.rect.holds(*w.rect.center)), win32.virtual_screen())
        elif a.zoom:
            m = ZOOM.fullmatch(a.zoom.strip())
            if m is None:
                raise Refused("--zoom takes X,Y,W,H in the latest picture, for example --zoom 100,40,300,200.")
            x, y, width, height = map(float, m.groups())
            try:
                area = self.seen(client).region(x, y, width, height, self._who, scene, time.monotonic())
            except Outside as exc:
                raise Refused(f"--zoom {a.zoom}: {exc}") from None
            except Stale as exc:
                raise self.forget(client, str(exc)) from None
        else:
            area = self.extent(w)
        marks = [(c.n, c.rect) for c in found if c.active] if a.marks else ()
        picture = self.shoot(hwnd, area, marks)
        now, after = time.monotonic(), self.scene(hwnd)
        main = scene.of(hwnd)
        steady = set(scene.places) <= set(after.places) and scene.displays == after.displays
        if steady and (not hwnd or a.zoom or (main and main.rect == w.rect)):
            client.seen = Observation(next(self._observed), self._who, hwnd, picture.size, picture.rect, scene, now)
        else:
            self.forget(client, "Windows moved while the picture was taken, so X,Y targets in it cannot be used.")
        return Reply(text, picture, display=not hwnd)

    def do_read(self, client: Client, a: Any) -> Reply:
        w = self.front()
        if a.target:
            target = " ".join(a.target)
            self.readable(w)
            c = self.spot(client, target).control if POINT.fullmatch(target.strip()) else self.control(client, target)
            if c and c.password:
                raise Refused("That is a password field. Wingsuit does not read it.")
            choices = [c] if c else []
        else:
            self.readable(w)
            found = self.listing(client, w)
            pages = [c for c in found if c.role in ("document", "field") and not c.password]
            choices = sorted(pages, key=lambda c: (c.role != "document", not c.focused, -c.rect.w * c.rect.h))[:3]
        for c in choices:
            text = c.name if is_drawn(c) else self.reader.text(c, a.max + 1) or c.value
            if text.strip():
                more = f"\n… cut at {a.max} characters; --max N reads more." if len(text) > a.max else ""
                return Reply(text[:a.max] + more)
        if a.target:
            return Reply("There is no text in it.")
        text = "\n".join(c.name for c in self.listing(client, w) if c.name)
        return Reply(text[:a.max] or "No text was found. Try `look --picture`.")

    def readable(self, w: Window) -> None:
        self.refuse_private(w)
        if self.stuck(w):
            raise Refused(f'"{shorten(w.title)}" does not respond at the moment, so it cannot be read. `wait 10`, then try '
                          "again.")

    def do_find(self, client: Client, a: Any) -> Reply:
        text, w = " ".join(a.text), self.front()
        self.readable(w)
        want = bare(text)
        listed = self.listing(client, w, everything=True)
        found = [c for c in listed if want in bare(f"{c.name} {c.value}")]
        if not found and not any(map(is_drawn, listed)):
            found = [c for c in self.drawn(w, listed) or () if want in bare(c.name)]
            client.number(found)
        if not found:
            raise Refused(f'Nothing with "{text}" in "{shorten(w.title)}", in view or not.')
        return Reply("\n".join(c.line() for c in found[:40])
                     + (f"\n… {len(found) - 40} more" if len(found) > 40 else ""))

    def do_windows(self, client: Client, a: Any) -> Reply:
        front = self.front().hwnd
        return Reply("\n".join((self.called(w) if self.is_private(w) else f'"{shorten(w.title)}" ({w.exe})')
                               + (" [active]" if w.hwnd == front else "") + (" [minimized]" if w.minimized else "")
                               for w in win32.windows()))

    def do_status(self, client: Client, a: Any) -> Reply:
        if a.times:
            return Reply(self.clock.table())
        mode = {"ask": "asks the person before sending, paying or deleting", "show": "only shows, does not act",
                "free": "acts without asking"}[self.settings["mode"]]
        stopped = {State.STOPPED: " The person pressed stop: nothing runs until they allow it again.",
                   State.PAUSED: " The person paused it: nothing is pressed until they resume.",
                   State.TAKEN: " The person has taken over: nothing runs until they resume."}.get(self.handoff.state, "")
        policy = self.policy
        sees = {"none": "nothing of the screen", "controls": "the controls of the active window, no pictures",
                "window": "the active window, pictures included", "display": "the whole screen"}[policy.scope]
        lease = self.leases.current()
        if lease is None:
            use = " Nobody uses the screen now."
        elif lease.is_of(self._run.caller):
            use = " You use the screen now."
        else:  # what they do there is not for this conversation
            return Reply(f"Wingsuit {mode}. The screen is busy: {KINDS[lease.kind]} uses it.{stopped}")
        front = f' Active window: "{self.called(self.front())}".' if policy.sees else ""
        return Reply(f"Wingsuit {mode}. It may see {sees}.{front}{use}{stopped}")

    # ---- do ---------------------------------------------------------------------------------------------------------
    def check_label(self, client: Client, spot: Spot, why: str, action: str, verb: str = "Click") -> Decision | None:
        """Ask first when it says that it sends, pays or deletes, or when the model asked for it."""
        def there() -> Control | None:
            return spot.control or self.reader.at(*spot.point)

        c, hwnd = there(), win32.root(spot.hwnd) if spot.hwnd else win32.under(*spot.point)
        w = win32.window(hwnd)
        around_it = [o.name for o in client.controls.values() if c and o.hwnd == spot.hwnd
                     and o.role in ("text", sight.DRAWN)]
        name, blind = c.name if c else "", False
        if not (c and c.active and name) and not safety.risky_label(name):
            spot.drawn = self.text_at(hwnd, *spot.point)  # a button that the app only draws can delete things as well
            name = spot.drawn or name
        if safety.generic(name) and (spot.drawn or c is None or is_drawn(c)):
            # The whole window has far more text than the question that this button answers.
            near = Rect(spot.point[0] - 420, spot.point[1] - 320, 840, 420)
            labels, _ = self.reading(hwnd, near)
            around_it = [label.text for label in labels or ()] + [
                o.name for n, o in client.controls.items() if n in client.lines and win32.root(o.hwnd) == hwnd
                and o.role in ("text", sight.DRAWN) and near.holds(*o.rect.center)]
            blind = labels is None  # then nobody knows what this says yes to
        elif len(around_it) >= 25:
            around_it = []
        if why or blind or ((c is None or c.role != "field") and safety.risky_label(name, around_it)):
            dialog = safety.consequence(name, around_it)
            kind = safety.dialog_kind(dialog) if dialog else safety.kind(name)
            what = f'{verb} "{shorten(name, 60)}"' if name else f"{verb} a point in the picture"
            return self.review(lambda: self.card(w, kind, what, why, dialog=dialog,
                                                 unread=not name or blind),
                               lambda: self.spot_subject(client, spot, action))
        return None

    def spot_subject(self, client: Client, spot: Spot, action: str) -> Subject:
        hwnd = win32.root(spot.hwnd) if spot.hwnd else win32.under(*spot.point)
        c = spot.control
        return self.subject(client, hwnd, action, self.fresh(c) if c else self.reader.at(*spot.point))

    def do_click(self, client: Client, a: Any) -> str:
        spot = self.click_on(client, a)
        if spot.unsure:
            return (f'The app was asked to press "{spot.label}" and has not answered, as when a dialog has opened. Whether '
                    "it did anything is not known; what follows shows it.")
        return f'Clicked "{spot.label}"' + (f', where it says "{shorten(spot.drawn, 60)}".' if spot.drawn else ".")

    def click_on(self, client: Client, a: Any) -> Spot:
        target, hold = " ".join(a.target), parse_chord(a.hold) if a.hold else []
        self.acting(f"Clicking {target}")
        spot, decision = Spot((0, 0), target), None
        times = 3 if a.triple else 2 if a.double else 1
        action = digest("click", target, a.right, a.middle, times, hold, a.confirm)

        def step() -> None:
            nonlocal decision, spot
            self.here(client, target)
            spot = self.spot(client, target, usable=True)
            self.acting(f"Clicking {spot.label}")
            if spot.control and not spot.control.enabled:
                raise Refused(f'"{spot.label}" is disabled, so clicking it does nothing.')
            if decision is None:
                if under := win32.window(win32.root(spot.hwnd) if spot.hwnd else win32.under(*spot.point)):
                    self.refuse_private(under)
                    self.refuse_frozen(under)  # before the person is asked about it
                verb = "Right-click" if a.right else "Middle-click" if a.middle else ("Click", "Double-click",
                                                                                     "Triple-click")[times - 1]
                decision = self.check_label(client, spot, a.confirm, action, verb)
                if decision:  # the answer may have taken a while
                    self.agreed(decision, lambda: self.spot_subject(client, spot, action))
                    self.here(client, target)
                    spot = self.spot(client, target)
            self.reach(spot)
            over = win32.under(*spot.point)

            def ready() -> None:
                self.agreed(decision, lambda: self.spot_subject(client, spot, action))
                self.still(spot, over)

            plain_click = not (a.right or a.middle or times > 1 or hold)
            if a.quiet:
                if not (plain_click and spot.control) or is_drawn(spot.control):
                    raise Refused("--quiet is only for a plain click on a control from the list. Leave it out.")
                ready()
                self.gate()
                pressed = self.reader.press(spot.control)
                spot.unsure = pressed is None
                if pressed is False:
                    raise Refused(f'"{spot.label}" can only be pressed with the mouse. Leave out --quiet.')
            else:
                self.unhurried(spot)
                with self.clock.stage("hands"):
                    self.hands.click(*spot.point, "right" if a.right else "middle" if a.middle else "left",
                                     times, hold, ready=ready)
                self._clicked = (time.monotonic(), spot.point, spot.hwnd)

        self.drive(step)
        return spot

    def unhurried(self, spot: Spot) -> None:
        """Apps expect a hand. A second click in the same place would be a double click, and Qt's drop-down lists
        ignore a click that comes this soon after the one that opened them."""
        at, (x, y), hwnd = self._clicked
        if hwnd != spot.hwnd or (abs(x - spot.point[0]) < 5 and abs(y - spot.point[1]) < 5):
            time.sleep(max(0.0, at + DOUBLE_CLICK_S - time.monotonic()))

    def do_hover(self, client: Client, a: Any) -> str:
        target = " ".join(a.target)
        self.acting(f"Pointing at {target}")

        def step() -> str:
            self.here(client, target)
            spot = self.spot(client, target)
            self.reach(spot)
            self.hands.move(*spot.point)
            return spot.label

        return f'The mouse is over "{self.drive(step)}".'

    def do_type(self, client: Client, a: Any) -> str:
        text, into, unsure = " ".join(a.text), None, False
        if a.into:
            spot = self.click_on(client, argparse.Namespace(target=[a.into], double=False, triple=False, right=False,
                                                            middle=False, hold="", quiet=False, confirm=""))
            if w := win32.window(win32.root(spot.hwnd) if spot.hwnd else win32.under(*spot.point)):
                client.home = self.home(w)  # it chose this window itself
            into = spot.control if spot.control and spot.control.role == "field" else None
            unsure = is_drawn(spot.control)
            time.sleep(0.1)
        self.acting(f'Typing "{shorten(text, 40)}"')
        done, first, lost, jumped, moved = 0, None, "", -1.0, False

        def there() -> bool:
            """Before every few letters: does the same field still have the keyboard?"""
            nonlocal first, lost, jumped, moved
            if not self.in_front(client):
                lost = self.why_not_in_front()
                return False
            now, sent = self.reader.focused(), done + self.hands.written
            if sent and text[sent - 1] in "\n\t":
                jumped = time.monotonic()
            if now and now.password:  # also when the app did not say where it began
                lost = "a password field got the keyboard"
                return False
            if first is None or same_field(first, now):
                return True
            if now and time.monotonic() - jumped < FOCUS_S:
                first, moved = now, True  # its own line break or tab went on to the next cell or field
                return True
            lost = "another field got the keyboard"
            return False

        def step() -> Window:
            nonlocal done, first
            self.here(client)
            w = self.hold_front()
            where = self.focus_on(first or into)
            if where and where.password:
                raise Refused("That is a password field. The person types passwords themselves.")
            if first and not same_field(first, where):
                raise Changed(f"Typed {done} of {len(text)} characters; then the person moved to another field.")
            if into and not first and where and not same_field(into, where):
                raise Changed(f'"{into.name or into.role}" did not get the keyboard, so nothing was typed. `look` first.')
            if not first and not a.into:
                self.same_place(client, where)
            first = first or where
            if a.replace and not done:
                self.hands.press("ctrl+a", ready=lambda: None if there() else self.stray(done, text, lost))
            # In a chat Enter sends, so a line break inside the text must not be a plain Enter.
            newline = (SHIFT, ENTER) if safety.is_chat(w.exe, w.title) else (ENTER,)
            before, self.hands.written = done, 0
            try:
                with self.clock.stage("hands"):
                    self.hands.write(text[before:], there, newline, self.arrival(first, w))
            finally:
                done, self.hands.written = before + self.hands.written, 0
            if done < len(text):
                self.stray(done, text, lost)
            return w

        try:
            w = self.drive(step)
        except News:
            raise News(f"Typed {done} of {len(text)} characters. " if done else "") from None
        except (Away, Unreadable, OSError) as exc:
            exc.args = (f"Typed {done} of {len(text)} characters. {exc}",)
            raise
        field_name = (first.name or first.role) if first else "the active window"
        try:
            differs = self.reads_differently(first, re.split(r"[\n\t]", text)[-1] if moved else text, w, a.replace)
        except Unreadable as exc:
            differs = f" But it is not known whether they arrived: {exc}."
        if a.enter and differs.startswith(" But "):  # Enter may send it
            raise Refused(f"Typed the {len(text)} characters, but did not press Enter.{differs}")
        if a.enter:
            try:
                self.press_keys(client, w, ["enter"], 1, a.confirm, written=text, field=first)
            except Refused as exc:
                exc.args = (f"Typed the {len(text)} characters, but did not press Enter. {exc}",)
                raise
        return (f'Typed {len(text)} characters into "{field_name}"' + (" and pressed Enter." if a.enter else ".")
                + (f' "{a.into}" is only drawn, so whether a field took them is not known.' if unsure else "") + differs)

    def arrival(self, field: Control | None, w: Window) -> Callable[[str], bool] | None:
        """For Hands.write(), in an app that turns all letters that wait into the newest one: the new Notepad does so."""
        if field is None or not win32.focus_class(w.hwnd).startswith(HASTY):
            return None

        def arrived(typed: str) -> bool:
            with contextlib.suppress(Unreadable):
                return as_typed(self.reader.before_caret(field, len(typed) + 2) or "").endswith(as_typed(typed))
            return False

        return arrived

    def reads_differently(self, field: Control | None, text: str, w: Window, replaced: bool) -> str:
        """What to say when an app shows something else than what was typed: it lost letters, corrected or completed it.
        *field* is as it was before. What starts with " But " is a reason not to go on."""
        want = squeezed(text[-CHECKED:])
        if not want or field is None or field.password or w.exe.casefold() in TERMINALS:
            return ""
        had = 0 if replaced else squeezed(field.value).count(want)
        end = time.monotonic() + READS_S
        while True:
            before = self.reader.before_caret(field, CHECKED)
            if before is not None and squeezed(before).endswith(want):
                return ""
            now = self.reader.refresh(field)
            value = now.value if now else ""
            if (before is None and not value) or squeezed(value).count(want) > (0 if before is None else had):
                return ""  # there is nothing to go by, or the app has put more after it
            if before is None and len(value) >= VALUE_MAX and value.endswith("…"):
                return " The app tells only the start of what is in it, so whether it has all of this is not known."
            if time.monotonic() > end:
                shown = " ".join((before or value)[-len(text) - 20:].split())
                if not shown:  # some editors never tell what is in them
                    return " The app does not tell that it has them: `look --picture` shows whether it does."
                return f' But it now reads "{shorten(shown, 200)}" there, which is not the same. Check it before you go on.'
            time.sleep(0.05)

    def stray(self, done: int, text: str, lost: str) -> None:
        raise Changed(f"Typed {done} of {len(text)} characters; then {lost}.")

    def press_keys(self, client: Client, w: Window, chords: list[str], times: int, why: str, written: str = "",
                   field: Control | None = None, seconds: float = 0.0) -> None:
        """*field*: where it has just typed, which must still have the keyboard for the first key. *seconds*: how long
        each key stays down."""
        parsed = [parse_chord(c) for c in chords]
        left = [c for _ in range(max(1, min(times, 100))) for c in chords]
        total = len(left)
        action = digest("keys", left, why, written)
        ours = not win32.same_app(win32.foreground(), w.hwnd)  # the bar has the keyboard, and tells nothing about the app
        where = field or (client.focus if ours else self.reader.focused())
        if not field and not ours:
            self.same_place(client, where)
        where = (self.reader.refresh(where) or where) if where else None
        name = f"{where.name} {where.ident}" if where else ""

        def about() -> Subject:
            return self.subject(client, w.hwnd, action, self.reader.refresh(where) if where else None)

        decision = None
        sends = any(safety.keys_send(k, w.exe, w.title, name) for k in parsed)
        deletes = any(safety.keys_delete(k, w.exe) for k in parsed)
        if why or sends or deletes:
            kind = safety.keys_kind(w.exe, w.title) if sends else "delete" if deletes else "other"
            press = f"Press {shorten(' '.join(chords), 60)}" + (f", {times} times" if times > 1 else "")
            message = written or (where.value if sends and where and not where.password else "")
            decision = self.review(lambda: self.card(w, kind, press, why, message), about)

        def in_place(want: Control | None) -> None:
            if not self.in_front(client):
                raise Changed(f"Pressed {total - len(left)} of {total} keys; then {self.why_not_in_front()}.")
            if want and not same_field(want, self.reader.focused()):
                raise Changed(f"Pressed {total - len(left)} of {total} keys; then another field got the keyboard.")

        aimed: Control | None = None  # what had the keyboard for the key that is next

        def step() -> None:
            nonlocal aimed
            if len(left) < total:  # the person took over in between
                if decision:
                    raise ReviewAgain(f"Pressed {total - len(left)} of {total} keys; then the person took over.")
                in_place(aimed)
            while left:
                begins = len(left) == total
                if begins:
                    self.here(client)
                    self.hold_front()
                else:  # the key before may have closed a dialog, and for a moment nothing is in front
                    end = time.monotonic() + FOCUS_S
                    while not self.in_front(client) and time.monotonic() < end:
                        time.sleep(0.03)
                    in_place(None)
                    if parse_chord(left[0]) in ([ENTER], [SPACE]):
                        time.sleep(KEY_LANDS_S)  # it could be a button by then, and the person must be asked
                has = aimed = self.focus_on(where if begins else None)
                yes = decision
                if yes is None and has and safety.keys_press(parse_chord(left[0]), has.role) \
                        and safety.risky_label(has.name):
                    yes = self.review(lambda has=has: self.card(w, safety.kind(has.name), f'Press "{shorten(has.name, 60)}"'),
                                      lambda has=has: self.subject(client, w.hwnd, action, self.reader.refresh(has)))
                    self.here(client)
                    self.hold_front()
                    self.focus_on(has)

                def ready(has: Control | None = has, begins: bool = begins, yes: Decision | None = yes) -> None:
                    in_place(where if begins else has)
                    if yes is decision:
                        self.agreed(decision if begins else None, about)
                    else:
                        self.agreed(yes, lambda: self.subject(client, w.hwnd, action, self.reader.refresh(has)))
                    in_place(where if begins else has)  # comparing the form took a moment

                self.hands.down_at = 0.0
                try:
                    with self.clock.stage("hands"):
                        self.hands.press(left[0], ready=ready, seconds=seconds)
                except (TakenOver, Interrupted):
                    if not (seconds and self.hands.down_at):
                        raise
                    cut = Changed(f"Held {left[0]} for about {time.perf_counter() - self.hands.down_at:.1f} of {seconds:g} seconds. "
                                  "Then the person used the mouse or keyboard, so it was let go, and not pressed again.")
                    cut.did = str(cut)
                    raise cut from None
                left.pop(0)

        try:
            self.drive(step)
        except Away as exc:
            if len(left) < total:
                exc.args = (f"Pressed {total - len(left)} of {total} keys. {exc}",)
            raise

    def do_key(self, client: Client, a: Any) -> str:
        self.acting(f"Pressing {' '.join(a.keys)}")
        self.here(client)
        seconds = max(0.0, a.seconds)
        if seconds * len(a.keys) * max(1, a.times) > HELD_S:
            raise Refused(f"Keys are held for {HELD_S} seconds at most in one command, all of them together. None was pressed.")
        self.press_keys(client, self.front(), a.keys, a.times, a.confirm, seconds=seconds)
        return (f"Pressed {' '.join(a.keys)}" + (f" {a.times} times" if a.times > 1 else "")
                + (f", for {seconds:g} seconds" if seconds else "") + ".")

    def do_scroll(self, client: Client, a: Any) -> str:
        self.acting(f"Scrolling {a.direction}")
        over, hold = 0, parse_chord(a.hold) if a.hold else []

        def step() -> None:
            nonlocal over
            self.here(client, a.at)
            w = self.hold_front() if not a.at else None
            if a.at:
                spot = self.spot(client, a.at)
                self.reach(spot)
                point = spot.point
            else:
                x, y = win32.cursor()
                inside = w.rect.holds(x, y) and win32.same_app(win32.under(x, y), w.hwnd)
                point = (x, y) if inside else w.rect.center
            if point != win32.cursor():
                self.hands.move(*point)
            amount = max(1, min(abs(a.amount), 100))
            over = win32.under(*point)

            def ready() -> None:
                now = win32.under(*point)
                if (there := win32.window(now)):
                    self.refuse_private(there)
                if now != over and win32.pid_of(now) != win32.pid_of(over):  # its own tooltip may appear there
                    raise Changed("Another window came under the mouse, so it stopped scrolling. `look` first.")

            with self.clock.stage("hands"):
                self.hands.scroll(amount if a.direction in ("up", "right") else -amount,
                                  sideways=a.direction in ("left", "right"), ready=ready, hold=hold)

        try:
            self.drive(step)
        finally:  # also when it was stopped halfway
            if over:
                self.scrolled(over)
        return f"Scrolled {a.direction}" + (f" with {a.hold} held." if hold else ".")

    def do_drag(self, client: Client, a: Any) -> str:
        if bool(a.end) == bool(a.by):
            raise Refused("Say where to: `drag FROM TO`, or `drag FROM --by X,Y` for so many pixels right and down.")
        by = POINT.fullmatch(a.by.strip()) if a.by else None
        if a.by and by is None:
            raise Refused("--by takes the pixels to the right and down, for example --by 120,0 or --by -15,0.")
        hold, button = parse_chord(a.hold) if a.hold else [], "right" if a.right else "middle" if a.middle else "left"
        self.acting(f"Dragging {a.start}")
        decision, action = None, digest("drag", a.start, a.end, a.by, a.via, hold, button, a.confirm)

        def ending(start: Spot) -> Spot:
            if by is None:
                return self.spot(client, a.end)
            # In the pixels that the start was given in: those of the picture, or real ones for a control.
            across, down = self.seen(client).scale if start.control is None else (1.0, 1.0)
            x, y = start.point[0] + round(float(by[1]) * across), start.point[1] + round(float(by[2]) * down)
            if not win32.virtual_screen().holds(x, y):
                raise Refused(f"{a.by} from there is outside the screen.")
            of, there = win32.root(start.hwnd) if start.hwnd else win32.under(*start.point), win32.under(x, y)
            w, other = win32.window(of), win32.window(there)
            if w and other and not win32.same_app(there, of) and there not in self.scope(w) \
                    and sight.inside(w.rect).holds(*start.point):  # by its frame, the window itself may go anywhere
                raise Refused(f'{a.by} from there is over {self.called(other)}, another window, so nothing was dragged. If '
                              "you mean that, give the end as X,Y in a picture of the whole screen.")
            return Spot((x, y), f"{a.by} further")

        def find() -> tuple[Spot, Spot, list[Spot]]:
            for target in (a.start, a.end, *a.via):
                if target:
                    self.here(client, target)
            self.spot(client, a.start)
            end, via = ending(self.spot(client, a.start)), [self.spot(client, v) for v in a.via]
            return self.spot(client, a.start), end, via  # again: finding the end may have scrolled it

        def step() -> None:
            nonlocal decision
            start, end, via = find()

            def about() -> Subject:
                whole = self.spot_subject(client, start, action)
                return replace(whole, targets=(*whole.targets, *self.spot_subject(client, end, action).targets))

            if a.confirm and decision is None:
                what = f"Drag {shorten(start.label, 40)} to {shorten(end.label, 40)}"
                over = win32.window(win32.under(*start.point))
                decision = self.review(lambda: self.card(over, "other", what, a.confirm), about)
                self.agreed(decision, about)
                start, end, via = find()
            self.reach(start)
            top, over = win32.under(*start.point), win32.under(*end.point)
            if there := win32.window(over):
                self.refuse_private(there)
            if end.hwnd and self.cover(end):
                raise Refused(f'"{end.label}" is covered by {self.called(there) if there else "another window"}.')

            def ready() -> None:
                self.agreed(decision, about)
                self.still(start, top)
                self.still(end, over, exact=False)

            def landing() -> None:
                now = win32.under(*end.point)
                if (w := win32.window(now)):
                    self.refuse_private(w)
                if now != over:
                    raise Changed(f'Something else came in front of "{end.label}", so it was not dropped there.')

            with self.clock.stage("hands"):
                self.hands.drag(start.point, end.point, ready=ready, landing=landing, via=[v.point for v in via], hold=hold,
                                button=button, seconds=max(0.0, min(a.seconds, HELD_S)))

        self.drive(step)
        return f"Dragged {a.start} " + (f"by {a.by}." if by else f"to {a.end}.")

    def do_open(self, client: Client, a: Any) -> str:
        name = " ".join(a.name).strip().strip('"')
        self.acting(f"Opening {shorten(name, 40)}")
        if self.policy.hides(name):
            raise Refused("The person keeps that app private: Wingsuit does not open it.")
        self.note_front()
        # A window that freezes or recovers meanwhile is not a new one.
        before, started = win32.windows(), win32.stands_for(self.last_front)
        real = [win32.window(win32.stands_for(w.hwnd)) if w.frozen else w for w in before]
        before = [w for w in real if w]
        if ADDRESS.match(name):
            name = f"https://{name}" if name.lower().startswith("www.") else name
            by = self.apps.handler(name)
            os.startfile(name)
        elif Path(name).is_absolute() and Path(name).exists():
            by = self.apps.handler(name)
            os.startfile(name)
        else:
            if self._run.exact and self.apps.doubt(name):
                raise Unclear(f'Several programs could be meant by "{name}".')
            app = self.apps.find(name)
            if app and self.policy.hides(app.name):
                raise Refused("The person keeps that app private: Wingsuit does not open it.")
            open_now = self.window_named(app.name if app else name) or self.window_named(name)
            if open_now and not a.new:
                return self.bring(open_now, "was already open; it is in front now.")
            if app is None:
                raise Unclear(f'No program called "{name}" in the Start menu. Give its path, or a web address that '
                              "starts with https://.")
            self.apps.start(app)
            by, name = "", app.name
        return self.opened(name, before, started, by)

    def opened(self, name: str, before: list[Window], started: int, by: str) -> str:
        """Wait until what was opened is there. *by*: the program that shows it, when Windows says. That one is often open
        already and shows it in the window it has, so there is no new window to wait for."""
        name, titles = shorten(name), {w.hwnd: w.title for w in before}
        limit = SHOWS_S if any(w.exe.casefold() == by for w in before) else OPENS_S
        began, seen = time.monotonic(), 0.0
        title, still = "", 0.0
        while (now := time.monotonic()) < began + (OPENS_S if seen else limit):
            self.alive()
            time.sleep(0.05)
            self.note_front()
            front = win32.stands_for(self.last_front)
            if front not in titles:
                time.sleep(0.3)  # it is there before its contents are
                return f"Opened {name}."
            if not by:
                if front != started and now > began + 3:
                    return f"Opened {name}."
                continue
            its = [w for w in win32.windows() if w.exe.casefold() == by and not w.frozen and (
                w.title != titles.get(w.hwnd) or (w.hwnd == front != started))]
            if not its and not seen:
                continue
            seen = seen or now
            w = next((w for w in its if w.hwnd == front), None)
            if w is None:  # Windows does not always let it come to the front by itself
                if its and now > seen + 0.5 and not self.is_private(its[0]):
                    self.bring(its[0], "")
            elif w.title != title:
                title, still = w.title, now  # a page is first called by its address, and then by its name
            elif now > still + 0.25:
                return f"Opened {name}."
        if by:
            return (f"Windows was asked to open {name}, but no window of {by} shows a change yet. `look` whether it is "
                    "there.")
        return f"Started {name}, but no new window has come to the front yet. `wait` and `look` again."

    def bring(self, w: Window, what: str) -> str:
        def step() -> None:
            self.gate()
            if not win32.activate(w.hwnd):
                raise Refused(f'"{w.title}" could not be brought to the front.')

        self.drive(step)
        return f'"{shorten(w.title)}" {what}'

    def do_focus(self, client: Client, a: Any) -> str:
        name = " ".join(a.name)
        w = self.window_named(name)
        if w is None:
            raise Unclear(f'No open window is called "{name}". `windows` lists them, `open` starts a program.')
        self.acting(f"Switching to {shorten(w.title, 40)}")
        return self.bring(w, "is in front now.")

    def do_wait(self, client: Client, a: Any) -> str:
        if a.still or a.change:
            return self.watch(client, a)
        text, limit = a.until or a.gone, 20.0 if a.seconds is None and (a.until or a.gone) else (a.seconds or 1.0)
        limit = min(limit, self.time_left())
        self.stage.doing(f"Waiting for {shorten(text, 40)}" if text else "Waiting")
        self._run.settled = False  # the person may well do something meanwhile
        began, first = time.monotonic(), True
        listed: set[int] = set()  # the windows whose apps said it themselves
        seen: dict[int, Rect] = {}  # those in which it was only drawn, and where
        stuck: set[int] = set()  # those whose apps do not answer now
        over = 0.0  # since when a window of the same app lies there
        read: dict[int, tuple[list[Control] | None, float]] = {}  # by window: what is only drawn, and when to read it again
        while (now := time.monotonic()) < began + limit:
            self.heed()
            if text:
                places = self.waiting_in(client)
                # Also where it was, when the app has opened another window in front of that.
                places += [w for h in {*listed, *seen} - {w.hwnd for w in places} if (w := win32.window(h)) and win32.shown(h)]
                found = {w.hwnd: self.listing(client, w, drawn=False) for w in places}
                listed |= (says_it := {w.hwnd for w in places if says(text, w.title, found[w.hwnd])})
                stuck = {w.hwnd for w in places if self.stuck(w, 0.3)}
                stuck |= {w.hwnd for w in places if a.gone and w.hwnd in self.reader.failed}
                there, known, read_as = bool(says_it), not stuck and not any(w.minimized for w in places), ""
                for w in places:
                    if there:
                        break
                    drawn, due = read.get(w.hwnd, ([], 0.0))
                    if now >= due or (a.gone and drawn is not None and not says(text, "", drawn)):
                        # Never "gone" by what was read a while ago, nor by a picture that does not show it.
                        little = sight.says_little(found[w.hwnd], w.rect)
                        blind = w.hwnd in stuck or a.gone and (w.hwnd in seen or little) and (
                            self.out_of_sight(w.hwnd, seen.get(w.hwnd, w.rect)))
                        # Nor when there is no leave to read what the app does not say, or nothing to read it with.
                        blind = blind or a.gone and little and w.hwnd not in listed and (
                            not self.policy.pictures() or bool(self.eyes.problem()))
                        if a.gone and w.hwnd in seen and not blind:
                            blind = self.out_of_sight(w.hwnd, seen[w.hwnd], also_by_its_own=True)
                            over = (over or now) if blind else 0.0
                            if over and now - over > APPEARS_S:  # what came is what the model should know of
                                raise Refused(f'Another window of the app lies where "{text}" was, so whether that is gone is '
                                              "not known. `look` tells what has come.")
                        drawn = None if blind else self.drawn(w, found[w.hwnd])
                        client.number(drawn or [])
                        # Most of the time is for the app.
                        read[w.hwnd] = drawn, time.monotonic() + max(1.0, 5 * (time.monotonic() - now))
                    if there := says(text, "", drawn or ()):
                        spot = next(c for c in drawn or () if says(text, "", [c]))
                        seen[w.hwnd] = spot.rect
                        read_as = "" if bare(text) in bare(spot.name) else f' (read as "{spot.name}")'
                    known = known and (drawn is not None or listed)
                if a.gone and seen and not there and not self.policy.pictures():
                    raise Refused(f'"{text}" could only be read in the picture, and Wingsuit may not look at pictures any more. '
                                  "So whether it is gone is not known.")
                if there == bool(a.until) and (there or known):
                    # Already so when the wait began: it may be the answer to the last step, or have been so before it.
                    return f'"{text}" is {"there" if there else "gone"}{" already" if first else ""}{read_as}.'
                first = False
            time.sleep(0.1)
        if text and a.until and read:  # it may have come since the last reading
            for w in self.waiting_in(client):
                drawn = self.drawn(w, [])
                read[w.hwnd] = drawn, 0.0
                if says(text, w.title, [*self.listing(client, w, drawn=False), *(drawn or ())]):
                    return f'"{text}" is there.'
        if text and (stuck or any(drawn is None for drawn, _ in read.values())):
            raise Refused('The window could not be read, as when another one lies over it, its app does not respond, or the '
                          f'person does not share pictures. So whether "{text}" is '
                          f'{"there" if a.until else "gone"} is not known.')
        if text:
            raise Refused(f'"{text}" is {"still not" if a.until else "still"} there after {limit:.0f} seconds.')
        return f"Waited {limit:g} seconds."

    def waiting_in(self, client: Client) -> list[Window]:
        """The active window and, when the person may have gone to that one meanwhile, the one that this conversation knows:
        they need not sit and watch a long render."""
        front = self.front()
        both = [front]
        if client.home[0] and self.home(front) != client.home and self.watcher.last_input >= client.told:
            # Some apps have an invisible window that owns the one that people see.
            mine = [w for w in win32.windows() if self.home(w) == client.home]
            both += [w for w in mine if w.hwnd == client.home[0]] or mine[:1]
        if not (seen := [w for w in both if not self.is_private(w)]):
            self.refuse_private(front)
        return seen

    def out_of_sight(self, hwnd: int, area: Rect, also_by_its_own: bool = False) -> bool:
        """Whether what shows at *area* is not, or not only, that window: it is minimized, or has another one over it. Its own
        menus and dialogs belong to it, unless *also_by_its_own*."""
        w = win32.window(hwnd)
        if w is None or w.minimized:
            return True
        own = set() if also_by_its_own else set(self.scope(w))
        for other in win32.windows(untitled=True):
            if other.hwnd == hwnd:
                return False
            part = None if other.hwnd in own or other.minimized else other.rect.meet(area)
            if part and min(part.w, part.h) > EDGE and not win32.click_through(other.hwnd):
                return True
        return True

    def watch(self, client: Client, a: Any) -> str:
        """Wait by what can be seen, for apps that say nothing about their progress. It learns whether something moves, and
        nothing about what, so this needs no picture."""
        still, left = 0.0 if a.change else max(0.2, a.still), self.time_left()
        if still > left - 1:
            raise Refused(f"One command can wait for {left:.0f} seconds now, so it cannot see {still:g} seconds of rest.")
        limit = min(max(a.seconds or WAIT_S, still + 1), left)
        w = self.waiting_in(client)[-1]
        hwnd, rect, what = w.hwnd, w.rect, "the window"
        if a.part:
            what = "that part"
            if m := ZOOM.fullmatch(a.part.strip()):
                seen = self.seen(client)
                try:
                    rect = seen.region(*map(float, m.groups()), self._who, self.scene(seen.hwnd), time.monotonic())
                except Outside as exc:
                    raise Refused(f"--in {a.part}: {exc}") from None
                except Stale as exc:
                    raise self.forget(client, str(exc)) from None
                hwnd = seen.hwnd
            else:
                spot = self.spot(client, a.part)
                if spot.rect is None:
                    raise Refused("--in takes a number, a name or X,Y,W,H, and not a single point.")
                hwnd, rect = win32.root(spot.hwnd) if spot.hwnd else hwnd, spot.rect
        hwnd = win32.stands_for(hwnd)
        self.stage.doing(f"Waiting until {what} {'changes' if a.change else 'comes to rest'}")
        self._run.settled = False

        place = win32.window(hwnd)

        def meanwhile() -> None:
            self.heed()
            self.insist(self.policy.against_seeing())
            now = win32.window(hwnd) if place else None
            if place and (now is None or not win32.shown(hwnd)):  # many apps only hide a dialog, to show it again
                raise Changed("The window has closed.")
            if place and now and not now.minimized and not place.minimized and now.rect != place.rect:
                raise Changed("The window was moved or resized meanwhile, so this no longer looks at the right place. Run it "
                              "again to go on waiting.")

        def hidden() -> bool:
            return bool(place) and (win32.hangs(hwnd) or self.out_of_sight(hwnd, rect))

        done = capture.watch(rect, limit, still, meanwhile, hidden)
        if done is None:
            raise Refused(f"Another window lay over {what}, or it was minimized, or its app did not respond. So it is not "
                          "known whether it "
                          f"{'has changed' if a.change else 'has come to rest'}.")
        if done:
            return (f"Something changed in {what}." if a.change else
                    f"Nothing in {what} has changed for {still:g} seconds. That does not say that it is finished.")
        raise Refused(f"{what.capitalize()} {'has not changed' if a.change else 'still changes'} after {limit:.0f} seconds. "
                      "Run it again to go on waiting.")

    def time_left(self) -> float:
        """For this command. Freehand ends one that takes too long, and then nobody learns what it did."""
        return max(0.0, self._run.end - time.monotonic())

    def do_do(self, client: Client, a: Any) -> Reply:
        lines = [line.strip() for text in a.lines for line in text.splitlines() if line.strip()]
        steps = []
        for i, line in enumerate(lines):  # all of them first: a slip in the last must not leave the others half done
            try:
                steps.append(understand(split(line)))
                if steps[-1].command == "do":
                    raise Refused("`do` cannot contain another `do`.")
            except (Refused, BadKey) as exc:
                raise Refused(f"Step {i + 1} ({line}) is not a command, so none of the {len(lines)} were run: {exc}") from None
        done: list[str] = []
        picture, display = None, False
        for i, (line, args) in enumerate(zip(lines, steps, strict=True)):
            try:
                if self.time_left() < APPEARS_S:
                    raise Refused(f"it was not begun, because this command has already taken {WAIT_S - self.time_left():.0f} "
                                  "seconds and would soon be ended. Go on from here with another `do`.")
                self._run.later, self._run.patience = i > 0, APPEARS_S if i else AT_FIRST_S
                reply = self.one(client, args, last=i == len(lines) - 1)
            except (Refused, BadKey, Unreadable, OSError) as exc:
                left = f" The {len(lines) - i - 1} after it were not run." if i < len(lines) - 1 else ""
                what = "was interrupted" if isinstance(exc, Away) else "failed"
                done.append(f"Step {i + 1} {what} ({line}): {exc}{left}")
                if not isinstance(exc, Stopped) and self.policy.sees and getattr(exc, "fresh", True):
                    w = self.front()
                    if not self.is_private(w):
                        done.append(self.report(client, w, self.listing(client, w)))
                failed = Refused("\n".join(done))
                failed.reason = getattr(exc, "reason", "")
                raise failed from None
            if reply.picture:
                picture, display = reply.picture, reply.display
            done.append(reply.text)
        return Reply("\n".join(done), picture, display=display)

    # ---- show -------------------------------------------------------------------------------------------------------
    def do_clear(self, client: Client, a: Any) -> Reply:
        self.stage.clear()
        return Reply("Cleared the drawings.")

    def do_say(self, client: Client, a: Any) -> Reply:
        self.alive()
        self.stage.say(" ".join(a.text), a.aloud)
        return Reply("Shown.")

    def drawing(self, client: Client, a: Any) -> Reply:
        if self._drew and self._drew != self._who:
            self.stage.clear()  # what somebody else explained
        self._drew = self._who
        text = " ".join(getattr(a, "text", None) or [])
        style = {"text": text, "color": a.color, "back": a.back, "size": a.size, "seconds": a.seconds}
        if a.command in ("point", "circle", "box", "spotlight"):
            spot = self.spot(client, a.target)
            if is_drawn(spot.control):  # nothing says where it goes: the drawing stays where it is in the window
                spot.control = None
            x, y = spot.point
            if spot.hwnd and self.cover(spot):
                if self.policy.mode == "show":
                    raise Refused(f'"{spot.label}" is covered by another window. Ask the person to bring it to the front.')
                win32.activate(win32.root(spot.hwnd))
            rect = spot.rect or Rect(x - 14, y - 14, 28, 28)
            self.stage.make_way(rect)
            self.stage.show(Mark(a.command, knob(spot.control, rect) if a.command == "point" else rect,
                                 control=spot.control, **self.anchor(spot), **style))
            if not a.wait:
                return Reply(f'Drawn at "{spot.label}".')
            self._run.settled = False  # it asks for their click
            self.handoff.work(State.RUNNING)
            self.stage.guiding(f'Your turn: click "{shorten(spot.label, 60)}"')
            limit = min(a.wait, self.time_left())
            if self.clicked(spot, rect, limit):
                self.stage.clear()
                return self.aftermath(client, f'The person clicked "{spot.label}".')
            return Reply(f'The person has not clicked "{spot.label}" in {limit:.0f} seconds. The drawing is '
                         "still there.")
        if a.command == "arrow":
            start, end = self.spot(client, a.start), self.spot(client, a.end)
            self.stage.show(Mark("arrow", points=(start.point, end.point), **self.anchor(end), **style))
        elif a.command == "write":
            spot = self.spot(client, a.at)
            self.stage.show(Mark("text", points=(spot.point,), **self.anchor(spot), **style))
        else:
            spots = [self.spot(client, p) for p in a.points]
            if len(spots) < 2:
                raise Refused("`draw` needs at least two X,Y points.")
            self.stage.show(Mark("draw", points=tuple(s.point for s in spots), **self.anchor(spots[0]), **style))
        return Reply("Drawn.")

    def anchor(self, spot: Spot) -> dict[str, Any]:
        top = win32.root(spot.hwnd) if spot.hwnd else win32.under(*spot.point) or self.front().hwnd
        return {"hwnd": top, "frame": win32.frame(top)}

    def where(self, mark: Mark) -> Rect | None:
        """Where the thing a mark belongs to is now, or None when it is gone. Raises Unseen while it is out of sight, and
        whatever the reader raises when the app does not answer."""
        w = win32.window(mark.hwnd)
        if w is None or not self.policy.sees or self.is_private(w):
            return None
        if w.minimized or win32.cloaked(mark.hwnd):
            raise Unseen
        if mark.control is None:
            at = w.rect
            dx, dy = (at.x - mark.frame.x, at.y - mark.frame.y) if mark.frame else (0, 0)
            points = [(x + dx, y + dy) for x, y in (mark.points or probes(mark.rect or at))]
        else:
            now = self.reader.refresh(mark.control)
            if now is None or (now.role, now.name) != (mark.control.role, mark.control.name):
                return None  # lists reuse a row for whatever was scrolled to
            seen = now.rect.meet(w.rect)
            if seen is None or now.offscreen:
                raise Unseen
            at = knob(now, seen) if mark.kind == "point" else seen
            points = probes(at)
        if all(self.behind(mark, p) for p in points):
            raise Unseen
        return at

    def behind(self, mark: Mark, point: tuple[int, int]) -> bool:
        """Whether another window is in front of it there. The bar is not: it moves out of the way."""
        top = win32.under(*point)
        return bool(top) and win32.pid_of(top) != os.getpid() and bool(
            self.cover(Spot(point, "", control=mark.control, hwnd=mark.hwnd)))

    def parts(self, top: int) -> set[int]:
        """The window, and its open menus and lists, but not its dialogs: those are something else to click on."""
        w = win32.window(top)
        return {h for h in self.scope(w) if h == top or win32.is_popup(h)} if w else set()

    def clicked(self, spot: Spot, rect: Rect, seconds: float) -> bool:
        """Whether the person clicks on the thing itself. The same place in another window does not count."""
        start = judged = looked = time.monotonic()
        top = win32.root(spot.hwnd) if spot.hwnd else win32.under(*spot.point)
        frame, first, own, gone = win32.frame(top) if top else None, rect, self.parts(top), 0.0
        while time.monotonic() - start < seconds:
            self.heed()
            self.insist(self.policy.against_seeing())
            at, x, y, hwnd = self.watcher.last_click
            if at > judged:
                judged = at
                own |= self.parts(top)
                if rect.holds(x, y) and hwnd in own:
                    return True
            if time.monotonic() - looked > 0.25:
                looked = time.monotonic()
                own |= self.parts(top)  # and those from before: a list closes when it is clicked
                w = win32.window(top)
                now = None
                try:
                    now = self.reader.refresh(spot.control) if spot.control and w else None
                except (Unreadable, OSError):
                    continue  # the app is busy
                if w and frame and not spot.control:
                    rect = first._replace(x=first.x + w.rect.x - frame.x, y=first.y + w.rect.y - frame.y)
                there = bool(w) and (not spot.control or (now is not None and now.name == spot.control.name))
                if there:
                    gone = 0.0
                    rect = now.rect if now and now.rect.w else rect
                elif gone and looked - gone > LOST_S:
                    self.stage.clear()
                    raise Changed(f'"{spot.label}" is no longer there, and the person had not clicked it. `look` first.')
                else:
                    gone = gone or looked
            time.sleep(0.04)
        return False


def probes(r: Rect) -> list[tuple[int, int]]:
    """Some points in it. It counts as covered when all of them are, so a tooltip over one of them does not matter."""
    return [r.center, (r.x + r.w // 5, r.y + r.h // 5), (r.right - 1 - r.w // 5, r.bottom - 1 - r.h // 5)]


def says(text: str, title: str, found: Iterable[Control]) -> bool:
    """Whether it can be read there. In what is only drawn, a letter may be misread."""
    want = bare(text)
    return want in bare(title) or any(want in bare(f"{c.name} {c.value}") or (is_drawn(c) and sight.alike(text, c.name))
                                      for c in found)


def knob(c: Control | None, r: Rect) -> Rect:
    """The part of *r* that is sure to react: a checkbox is often as wide as its column, while only the box at its left
    and its label do."""
    return Rect(r.x, r.y, min(r.w, r.h + 4), r.h) if c and c.role in ("checkbox", "radio") else r


def around(a: Rect, b: Rect) -> Rect:
    x, y = min(a.x, b.x), min(a.y, b.y)
    return Rect(x, y, max(a.right, b.right) - x, max(a.bottom, b.bottom) - y)


