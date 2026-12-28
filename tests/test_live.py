"""Uses the real mouse and keyboard, on a small window of its own. It takes over the computer for about half a minute,
so it runs only when asked for, and starts once nobody has touched the computer for a while:

    WINGSUIT_LIVE=1 uv run pytest tests/test_live.py -s
"""

from __future__ import annotations

import ctypes as C
import json
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes as W
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from conftest import FakeStage

from wingsuit import win32
from wingsuit.config import DEFAULTS
from wingsuit.engine import Engine
from wingsuit.inputs import KEY_UP
from wingsuit.watch import Watcher
from wingsuit.win32 import INPUT, KEYBDINPUT, MOUSEINPUT

pytestmark = pytest.mark.skipif(os.environ.get("WINGSUIT_LIVE") != "1", reason="uses the real mouse and keyboard")
IDLE_S, WAIT_S = 12, 360


class LASTINPUTINFO(C.Structure):
    _fields_ = [("cbSize", W.UINT), ("dwTime", W.DWORD)]


def idle_for() -> float:
    info = LASTINPUTINFO(C.sizeof(LASTINPUTINFO))
    win32.user32.GetLastInputInfo(C.byref(info))
    return ((win32.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000


class Live:
    def __init__(self, folder: Path) -> None:
        self.begin(folder)
        self.stage = FakeStage()
        self.watcher = Watcher(lambda: self.engine.stop())
        self.engine = Engine(self.stage, self.watcher, {**DEFAULTS, "scope": "display", "idle_resume": True})
        self.watcher.start()
        assert self.watcher.ready.wait(3)
        assert not self.watcher.problem
        time.sleep(0.3)

    def begin(self, folder: Path) -> None:
        self.log = folder / "log.jsonl"
        self.process = subprocess.Popen([sys.executable, str(Path(__file__).with_name("window.py")), str(self.log), "100"])
        self.hwnd = self.until("ready", seconds=20)["hwnd"]

    def events(self, kind: str) -> list[dict]:
        lines = self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []
        return [e for e in map(json.loads, lines) if e["event"] == kind]

    def until(self, kind: str, seconds: float = 2, **want: object) -> dict:
        end = time.monotonic() + seconds
        while True:
            for event in reversed(self.events(kind)):
                if want.items() <= event.items():
                    return event
            assert time.monotonic() < end, f"no {kind} {want}; there is {self.events(kind)[-3:]}"
            time.sleep(0.03)

    def __call__(self, *argv: str) -> str:
        if argv[0] != "focus" and not win32.same_app(win32.foreground(), self.hwnd):
            pytest.fail("the person went to another window")  # nothing may be typed there
        start = time.perf_counter()
        reply = self.engine.run(list(argv), "live")
        print(f"  {time.perf_counter() - start:5.2f} s  {' '.join(argv)[:60]!r}")
        self.ok = reply.ok
        if not reply.ok:
            print(f"         {reply.text[:300]}")
        self.picture = reply.picture
        return reply.text


def session(kind, tmp_path_factory, title):
    win32.be_dpi_aware()
    end = time.monotonic() + WAIT_S
    while idle_for() < IDLE_S:
        if time.monotonic() > end:
            pytest.skip("the computer was in use the whole time")
        time.sleep(0.3)
    front, mouse = win32.foreground(), win32.cursor()
    rig = kind(tmp_path_factory.mktemp("live"))
    try:
        rig("focus", title)
        yield rig
    finally:
        rig.watcher.stop()
        rig.process.kill()
        win32.activate(front)
        win32.user32.SetCursorPos(*mouse)


@pytest.fixture(scope="module")
def live(tmp_path_factory):
    yield from session(Live, tmp_path_factory, "Wingsuit test window")


def person(*events: INPUT) -> None:
    """Input without Wingsuit's mark, as a hand on the mouse gives."""
    win32.send(*events)


def test_it_reads_the_window(live):
    text = live("look")
    for line in ('field "Name"', '(password: not shown)', 'checkbox "Wrap lines" [off]', 'dropdown "Size" = "Small"',
                 'button "Send"', 'slider "Volume" = "0"'):
        assert line in text
    assert "hunter2" not in text


def test_it_types_any_text(live):
    live("type", "Rustandi é😀", "--into", "Name")
    live.until("name", text="Rustandi é😀")
    live("type", "line 1\nline 2", "--into", "Notes")
    live.until("notes", text="line 1\nline 2")


def test_it_ticks_and_chooses(live):
    assert 'checkbox "Wrap lines" [on' in live("click", "Wrap lines")
    live.until("check", on=True)
    assert '"Large"' in live("click", "Size")
    live("click", "Large")
    live.until("size", text="Large")


def test_it_reaches_what_is_scrolled_away(live):
    live("click", "Row 30")
    if not live.ok:  # Qt offers no way to bring a row into view, so the model is told to scroll
        live("scroll", "down", "9", "--at", "Row 3")
        live("click", "Row 30")
    live.until("row", text="Row 30")
    before = live.events("scroll")[-1]["value"]
    live("scroll", "up", "3", "--at", "Row 30")
    assert live.events("scroll")[-1]["value"] < before


def test_it_drags(live):
    live("look", "--picture")
    picture = live.picture
    slider = next(c for c in live.engine.clients["live"].controls.values() if c.name == "Volume")

    def spot(x):
        return (f"{(x - picture.rect.x) * picture.size[0] // picture.rect.w},"
                f"{(slider.rect.center[1] - picture.rect.y) * picture.size[1] // picture.rect.h}")

    live("drag", spot(slider.rect.x + 8), spot(slider.rect.right - 8))
    assert live.events("volume")[-1]["value"] >= 95


def test_several_steps_in_one_go(live):
    live("do", 'click "Name"\nkey ctrl+a\ntype "Ana"\nkey tab')
    live.until("name", text="Ana")


def test_it_leaves_passwords_alone(live):
    assert "types passwords themselves" in live("type", "x", "--into", "Password")


def test_send_waits_for_a_yes(live):
    live.stage.answers = ["no"]
    live("click", "Send")
    assert not live.ok
    assert not live.events("button")
    live("click", "Send")
    live.until("button", text="Send")


def test_a_quiet_click_leaves_the_mouse_where_it_is(live):
    before = win32.cursor()
    live("click", "Save", "--quiet")
    live.until("button", text="Save")
    assert win32.cursor() == before


def test_it_waits_while_the_person_moves_the_mouse(live):
    def move():
        time.sleep(0.45)
        for i in range(12):
            person(INPUT(type=0, mi=MOUSEINPUT(8 if i % 2 else -8, 0, 0, 1, 0, 0)))
            time.sleep(0.02)

    live("click", "Name")
    live("key", "ctrl+a")
    threading.Thread(target=move).start()
    text = "The quick brown fox jumps over the lazy dog. " * 12
    assert "The person used the mouse or keyboard meanwhile" in live("type", text)
    assert live.stage.took_over[-2:] == [True, False]
    live.until("name", text=text)


# ---- an app that does not respond ----------------------------------------------------------------------------------------------
HANGS = """
import time, tkinter as tk
root = tk.Tk(); root.title("Freeze trial"); root.geometry("500x300+300+300")
tk.Entry(root).pack(pady=60)
root.after(1500, time.sleep, 10); root.after(20000, root.destroy)
root.mainloop()
"""


def test_what_stands_in_for_an_app_that_hangs(live):
    process, began = subprocess.Popen([sys.executable, "-c", HANGS]), time.monotonic()

    def front(frozen: bool, seconds: float) -> win32.Window:
        end = time.monotonic() + seconds
        while True:
            if frozen:
                win32.hangs(real.hwnd)
            w = win32.window(win32.foreground())
            if w and w.title.startswith("Freeze trial") and w.frozen is frozen:
                return w
            if live.watcher.last_input > began:
                pytest.skip("the person used the computer meanwhile")
            assert time.monotonic() < end, "it did not come to the front"  # not what did: that is the person's own
            time.sleep(0.05)

    def run(*argv: str) -> str:
        return live.engine.run(list(argv), "live").text

    try:
        real = front(False, 5)
        assert "does not respond" not in run("look")
        time.sleep(max(0.0, began + 3 - time.monotonic()))  # it hangs, and nothing but the window itself tells
        assert not win32.hangs(real.hwnd)
        # Windows puts something in its place once input has waited for five seconds, and only when somebody asks.
        win32.user32.SetCursorPos(*real.rect.center)
        for dx in (3, -3, 3):
            win32.send(INPUT(type=0, mi=MOUSEINPUT(dx, 0, 0, 1, 0, 0)))
            time.sleep(0.05)
        start = time.monotonic()
        assert "does not respond" in run("look") and time.monotonic() - start < 4
        ghost = front(True, 12)
        assert ghost.exe == real.exe and win32.stands_for(ghost.hwnd) == real.hwnd  # what is private goes by the app
        assert [w.hwnd for w in win32.windows() if "Freeze trial" in w.title] == [ghost.hwnd]
        assert "does not respond" in run("type", "lost") and "does not respond" in run("look")
        front(False, 10)
        assert run("type", "kept").startswith("Typed 4 characters")
    finally:
        process.kill()
        process.wait()
        live.engine.run(["focus", "Wingsuit test window"], "live")


def test_esc_twice_stops_it(live):
    def esc():
        time.sleep(0.4)
        for _ in range(2):
            person(INPUT(type=1, ki=KEYBDINPUT(0x1B, 1, 0, 0, 0)))
            person(INPUT(type=1, ki=KEYBDINPUT(0x1B, 1, KEY_UP, 0, 0)))
            time.sleep(0.1)

    threading.Thread(target=esc).start()
    start = time.monotonic()
    assert "pressed stop" in live("wait", "10")
    assert time.monotonic() - start < 1.5
    assert "pressed stop" in live("click", "Save")


# ---- a page in a browser ---------------------------------------------------------------------------------------------------
EDGE = Path(os.environ.get("ProgramFiles(x86)", "C:/")) / "Microsoft/Edge/Application/msedge.exe"


class Page(Live):
    """Edge with a profile of its own, on a page that reports what happens to it."""

    def __init__(self, folder: Path) -> None:
        self.seen: list[dict] = []
        page, seen = Path(__file__).with_name("page.html").read_bytes(), self.seen

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None: ...

            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(page)

            def do_POST(self) -> None:
                seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(204)
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        super().__init__(folder)

    def begin(self, folder: Path) -> None:
        self.process = subprocess.Popen([str(EDGE), f"--user-data-dir={folder / 'profile'}", "--no-first-run",
                                         "--no-default-browser-check", "--disable-sync", "--window-size=900,760",
                                         f"--app=http://127.0.0.1:{self.server.server_port}/"])
        try:
            self.until("ready", seconds=30)
            end, self.hwnd = time.monotonic() + 10, 0
            while not self.hwnd:  # the page is ready a moment before its window has a name
                self.hwnd = next((w.hwnd for w in win32.windows() if w.title.startswith("Wingsuit test page")), 0)
                assert time.monotonic() < end, "the window of the page has not come"
                time.sleep(0.05)
        except BaseException:
            self.process.kill()
            raise

    def events(self, kind: str) -> list[dict]:
        return [e for e in list(self.seen) if e["event"] == kind]


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    if not EDGE.exists():
        pytest.skip("Edge is not installed")
    yield from session(Page, tmp_path_factory, "Wingsuit test page")


def test_a_page_is_read(page):
    text = page("look")
    for line in ('field "Name"', "password: not shown", 'checkbox "Gift wrap" [off]', 'dropdown "Size" = "Small"',
                 'button "Save"', 'link "Terms"'):
        assert line in text
    assert "hunter2" not in text
    assert "Delivery takes three days" in page("read")


def test_a_form_in_a_page_is_filled_in(page):
    page("type", "Rustandi é😀", "--into", "Name")
    page.until("name", text="Rustandi é😀")
    assert "[on" in page("click", "Gift wrap")
    page.until("gift", on=True)
    page("click", "Size")
    page("click", "Large")
    page.until("size", text="Large")
    page("type", "line 1\nline 2", "--into", "Notes")
    page.until("notes", text="line 1\nline 2")


def test_what_is_far_down_in_a_page_is_reached_and_asked_about(page):
    page("click", "Place order")
    assert page.ok
    assert page.stage.asked[-1][0] == 'Click "Place order"?'
    page.until("order")


def test_a_password_in_a_page_is_left_alone(page):
    assert "types passwords themselves" in page("type", "x", "--into", "Password")
