"""What is on the screen, by name: the controls that Windows apps publish through UI Automation."""

from __future__ import annotations

import queue
import sys
import threading
import time
from collections.abc import Callable, Iterable
from concurrent.futures import Future
from concurrent.futures import TimeoutError as Late
from dataclasses import dataclass, field
from typing import Any

from wingsuit import win32
from wingsuit.win32 import Rect

ROLES = {
    50000: "button", 50002: "checkbox", 50003: "dropdown", 50004: "field", 50005: "link", 50006: "image",
    50007: "item", 50011: "menu item", 50012: "progress", 50013: "radio", 50015: "slider", 50016: "spinner",
    50017: "status", 50019: "tab", 50020: "text", 50022: "tooltip", 50024: "tree item", 50025: "custom",
    50026: "group", 50029: "row", 50030: "document", 50031: "button", 50032: "window", 50033: "pane", 50035: "column",
}
ACTIVE = {50000, 50002, 50003, 50004, 50005, 50007, 50011, 50013, 50015, 50016, 50019, 50024, 50029, 50030, 50031,
          50035}
STATIC = {50012, 50017, 50020, 50022}
IF_PRESSABLE = {50006, 50025, 50026, 50033}  # listed only when they have a name and can be pressed


class Unreadable(Exception):
    """The app does not answer, or the control is gone."""


@dataclass(slots=True)
class Control:
    key: tuple[int, ...]  # the same for as long as the control exists
    role: str
    name: str
    rect: Rect
    hwnd: int
    el: Any = field(repr=False, compare=False, default=None)
    value: str = ""
    states: tuple[str, ...] = ()
    enabled: bool = True
    password: bool = False
    offscreen: bool = False
    focused: bool = False
    active: bool = True  # something to press or type into, not only text
    ident: str = ""
    row: Any = field(repr=False, compare=False, default=None)  # sight.Row, for what is only drawn
    n: int = 0

    def line(self, focus: bool = True) -> str:
        """As the model reads it. Without *focus* it is the same whether or not the control has the keyboard."""
        label = f'"{self.name}"' if self.name else f"(no name, id {self.ident})" if self.ident else "(no name)"
        text = f"{self.n} {self.role} {label}"
        if self.password:
            text += " (password: not shown)"
        elif self.value and self.value != self.name:
            text += f' = "{shorten(self.value, 90)}"'
        states = [*self.states, *(["focused"] if self.focused and focus else []), *([] if self.enabled else ["disabled"]),
                  *(["out of view"] if self.offscreen else [])]
        return text + (f" [{', '.join(states)}]" if states else "")


VALUE_MAX = 400  # characters: as much of what is in a field is kept with it


def shorten(text: str, limit: int = 120) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


class Reader:
    """All UI Automation calls run on one thread. When an app hangs, that thread is left behind and a new one starts."""

    def __init__(self) -> None:
        self.cut = False  # the last list is not all of it: there was too much, or too little time
        self.failed: set[int] = set()  # windows of which the last list lacks what their app did not tell, or not in time
        self._start()

    def _start(self) -> None:
        self._jobs: queue.Queue[tuple[Future[Any], Callable[..., Any], tuple[Any, ...]]] = queue.Queue()
        threading.Thread(target=self._run, args=(self._jobs,), name="wingsuit-uia", daemon=True).start()

    def _run(self, jobs: queue.Queue[Any]) -> None:
        sys.coinit_flags = 0  # type: ignore[attr-defined]  # comtypes reads it: calls from any thread
        import comtypes
        import comtypes.client
        comtypes.CoInitializeEx(0)
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as U
        self.U, self.Error = U, comtypes.COMError
        self.uia = comtypes.CoCreateInstance(U.CUIAutomation8._reg_clsid_, interface=U.IUIAutomation2,
                                             clsctx=comtypes.CLSCTX_INPROC_SERVER)
        self.uia.ConnectionTimeout, self.uia.TransactionTimeout = 2000, 3500
        self.cache = self.uia.CreateCacheRequest()
        for name in ("RuntimeId", "BoundingRectangle", "ControlType", "Name", "IsEnabled", "IsOffscreen", "IsPassword",
                     "HasKeyboardFocus", "IsKeyboardFocusable", "AutomationId", "HelpText", "ValueValue",
                     "RangeValueValue", "ToggleToggleState", "SelectionItemIsSelected",
                     "ExpandCollapseExpandCollapseState", "IsInvokePatternAvailable", "IsTogglePatternAvailable",
                     "IsValuePatternAvailable", "IsRangeValuePatternAvailable", "IsSelectionItemPatternAvailable",
                     "IsExpandCollapsePatternAvailable"):
            self.cache.AddProperty(getattr(U, f"UIA_{name}PropertyId"))
        control = self.uia.CreatePropertyCondition(U.UIA_IsControlElementPropertyId, True)
        shown = self.uia.CreatePropertyCondition(U.UIA_IsOffscreenPropertyId, False)
        self.every, self.shown = control, self.uia.CreateAndCondition(control, shown)
        self.secret = self.uia.CreatePropertyCondition(U.UIA_IsPasswordPropertyId, True)
        while True:
            job, fn, args = jobs.get()
            if not job.set_running_or_notify_cancel():
                continue
            try:
                job.set_result(fn(*args))
            except BaseException as exc:  # noqa: BLE001  (handed to the caller)
                job.set_exception(exc)

    def call(self, fn: Callable[..., Any], *args: Any, timeout: float = 8.0) -> Any:
        job: Future[Any] = Future()
        self._jobs.put((job, fn, args))
        try:
            return job.result(timeout)
        except Late:
            if not job.cancel():
                self._start()
            raise Unreadable("the app did not answer in time") from None

    # ---- reading ----------------------------------------------------------------------------------------------------
    def _get(self, el: Any, name: str) -> Any:
        return el.GetCachedPropertyValue(getattr(self.U, f"UIA_{name}PropertyId"))

    def _control(self, el: Any, hwnd: int, everything: bool = True) -> Control | None:
        kind = el.CachedControlType
        name = shorten(el.CachedName)
        pressable = kind in IF_PRESSABLE and (self._get(el, "IsInvokePatternAvailable")
                                              or self._get(el, "IsTogglePatternAvailable"))
        if not everything and not (kind in ACTIVE or (kind in STATIC and name) or (pressable and name)):
            return None
        rect = Rect.of(el.CachedBoundingRectangle)
        if not everything and (rect.w < 2 or rect.h < 2) and not el.CachedIsOffscreen:
            return None  # nothing to see; what is scrolled away often has no size either, and still counts
        password = bool(el.CachedIsPassword)
        value, states = "", []
        if kind in (50003, 50004, 50030) and not password and self._get(el, "IsValuePatternAvailable"):
            value = shorten(self._get(el, "ValueValue"), VALUE_MAX)
        elif kind in (50012, 50015, 50016) and self._get(el, "IsRangeValuePatternAvailable"):
            value = f"{self._get(el, 'RangeValueValue'):g}"
        if self._get(el, "IsTogglePatternAvailable"):
            states.append({0: "off", 1: "on"}.get(self._get(el, "ToggleToggleState"), "partly on"))
        if self._get(el, "IsSelectionItemPatternAvailable") and self._get(el, "SelectionItemIsSelected"):
            states.append("selected")
        if self._get(el, "IsExpandCollapsePatternAvailable"):
            state = {0: "closed", 1: "open", 2: "partly open"}.get(self._get(el, "ExpandCollapseExpandCollapseState"))
            states += [state] if state else []
        return Control(tuple(self._get(el, "RuntimeId") or ()), ROLES.get(kind, "control"),
                       name or shorten(el.CachedHelpText), rect, hwnd, el, value, tuple(states),
                       bool(el.CachedIsEnabled), password, bool(el.CachedIsOffscreen), bool(el.CachedHasKeyboardFocus),
                       kind in ACTIVE or bool(pressable), shorten(el.CachedAutomationId, 40))

    def _elements(self, hwnd: int, condition: Any, budget: float) -> Iterable[Any]:
        top = self.uia.ElementFromHandle(hwnd)
        try:
            found = top.FindAllBuildCache(self.U.TreeScope_Subtree, condition, self.cache)
            for i in range(found.Length):
                yield found.GetElement(i)
            return
        except self.Error:
            if not win32.answers(hwnd, 0.3):
                self.failed.add(hwnd)
                return
            # It was too large to fetch in one go: level by level, for as long as there is time.
        end, level = time.monotonic() + budget, [top]
        while level:
            below = []
            for parent in level:
                if time.monotonic() > end:
                    self.cut = True
                    self.failed.add(hwnd)
                    return
                try:
                    found = parent.FindAllBuildCache(self.U.TreeScope_Children, condition, self.cache)
                except self.Error:
                    self.failed.add(hwnd)
                    continue
                for i in range(found.Length):
                    below.append(found.GetElement(i))
                    yield below[-1]
            level = below

    def controls(self, hwnds: Iterable[int], everything: bool = False, limit: int = 3000) -> list[Control]:
        """The named and usable controls of these windows, in reading order of each. *everything* adds the ones
        scrolled out of view."""

        def job() -> list[Control]:
            found: list[Control] = []
            self.cut = False
            for hwnd in hwnds:
                self.failed.discard(hwnd)
                try:
                    for el in self._elements(hwnd, self.every if everything else self.shown, 3.0):
                        control = self._control(el, hwnd, everything=False)
                        if control:
                            found.append(control)
                        if len(found) >= limit:
                            self.cut = True
                            return found
                except self.Error:
                    self.failed.add(hwnd)  # the window closed meanwhile, or its app does not answer
            return found

        return without_echoes(self.call(job, timeout=12.0))

    def passwords(self, hwnds: Iterable[int]) -> dict[int, list[Rect] | None]:
        """Where the password fields of these windows are; None for a window that does not say."""

        def job() -> dict[int, list[Rect] | None]:
            where: dict[int, list[Rect] | None] = {}
            for hwnd in hwnds:
                try:
                    found = self.uia.ElementFromHandle(hwnd).FindAllBuildCache(self.U.TreeScope_Subtree, self.secret,
                                                                              self.cache)
                    where[hwnd] = [Rect.of(found.GetElement(i).CachedBoundingRectangle) for i in range(found.Length)]
                except self.Error:
                    where[hwnd] = None
            return where

        return self.call(job, timeout=12.0)

    def at(self, x: int, y: int) -> Control | None:
        def job() -> Control | None:
            try:
                el = self.uia.ElementFromPointBuildCache(self.U.tagPOINT(x, y), self.cache)
            except self.Error:
                return None
            return self._control(el, 0)

        return self.call(job)

    def hit(self, control: Control, points: list[tuple[int, int]]) -> tuple[tuple[int, int] | None, Control | None]:
        """The first of these points where a click arrives at the control. When there is none: what is at the first
        point instead, unless it is only what the control lies in."""

        def job() -> tuple[tuple[int, int] | None, Control | None]:
            for x, y in points:
                try:
                    if control.key in self._line(self.uia.ElementFromPoint(self.U.tagPOINT(x, y))):
                        return (x, y), None
                except self.Error:
                    continue
            try:
                el = self.uia.ElementFromPointBuildCache(self.U.tagPOINT(*points[0]), self.cache)
                around = self._line(control.el)
            except self.Error:
                return None, None
            other = self._control(el, 0)
            return None, other if other and other.key not in around else None

        return self.call(job) if control.key else (None, None)

    def _line(self, el: Any) -> Iterable[tuple[int, ...]]:
        """The keys of an element, of what it is in, and so on up to its window."""
        up = self.uia.ControlViewWalker
        for _ in range(60):
            if not el:
                return
            yield tuple(el.GetRuntimeId() or ())
            el = up.GetParentElement(el)

    def focused(self) -> Control | None:
        def job() -> Control | None:
            try:
                return self._control(self.uia.GetFocusedElementBuildCache(self.cache), 0)
            except (self.Error, ValueError):
                return None

        return self.call(job)

    def refresh(self, control: Control) -> Control | None:
        """The control as it is now, or None when it is gone."""

        def job() -> Control | None:
            try:
                now = self._control(control.el.BuildUpdatedCache(self.cache), control.hwnd)
            except self.Error:
                return None
            if now:
                now.n = control.n
            return now

        return self.call(job)

    def text(self, control: Control, limit: int) -> str:
        def job() -> str:
            try:
                raw = control.el.GetCurrentPattern(self.U.UIA_TextPatternId)
                return raw.QueryInterface(self.U.IUIAutomationTextPattern).DocumentRange.GetText(limit) if raw else ""
            except (self.Error, ValueError):
                return ""

        return "" if control.password else self.call(job)

    def before_caret(self, control: Control, count: int) -> str | None:
        """The last *count* characters before the place where typing goes on, or None when the app does not say."""
        def job() -> str | None:
            try:
                raw = control.el.GetCurrentPattern(self.U.UIA_TextPatternId)
                chosen = raw.QueryInterface(self.U.IUIAutomationTextPattern).GetSelection() if raw else None
                if not chosen or not chosen.Length:
                    return None
                part = chosen.GetElement(0)
                part.MoveEndpointByUnit(0, 0, -count)  # its start, by characters
                return part.GetText(count + 20)
            except (self.Error, ValueError, AttributeError):
                return None

        return None if control.password else self.call(job)

    # ---- acting without the mouse -----------------------------------------------------------------------------------
    def _pattern(self, control: Control, name: str) -> Any:
        try:
            raw = control.el.GetCurrentPattern(getattr(self.U, f"UIA_{name}PatternId"))
            return raw.QueryInterface(getattr(self.U, f"IUIAutomation{name}Pattern")) if raw else None
        except (self.Error, ValueError):
            return None

    def press(self, control: Control) -> bool | None:
        """Press it through the app itself, leaving the mouse alone. False when the control has no such way, and None when
        the app was asked and did not say that it is done: some answer only when the dialog that opened is closed."""

        def job() -> bool:
            for name, method in (("Invoke", "Invoke"), ("Toggle", "Toggle"), ("SelectionItem", "Select"),
                                 ("ExpandCollapse", "Expand")):
                pattern = self._pattern(control, name)
                if pattern:
                    getattr(pattern, method)()
                    return True
            return False

        try:
            return self.call(job, timeout=2.0)
        except Unreadable:
            return None

    def fill(self, control: Control, text: str) -> bool:
        def job() -> bool:
            pattern = self._pattern(control, "Value")
            if not pattern or pattern.CurrentIsReadOnly:
                return False
            pattern.SetValue(text)
            return True

        return self.call(job)

    def bring_into_view(self, control: Control) -> bool:
        def job() -> bool:
            pattern = self._pattern(control, "ScrollItem")
            if pattern:
                pattern.ScrollIntoView()
            return bool(pattern)

        return self.call(job)


def without_echoes(found: list[Control]) -> list[Control]:
    """Leave out the text inside a button that only repeats the button's name."""
    kept: list[Control] = []
    recent: list[Control] = []
    for c in found:
        if not c.active and any(c.name in r.name and r.rect.grow(2).meet(c.rect) == c.rect for r in recent):
            continue
        kept.append(c)
        if c.active and c.name:
            recent = [*recent[-7:], c]
    return kept
