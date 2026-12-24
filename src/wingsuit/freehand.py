"""One conversation with Freehand, over the local server that Freehand's own window uses."""

from __future__ import annotations

import base64
import http.client
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

NO_WINDOW = 0x08000000
MISSING = "Freehand is not installed, or not on the PATH. Install it, run `freehand login`, then try again."


class FreehandError(Exception):
    """Shown to the person as it is."""


class Freehand:
    def __init__(self, workspace: Path, on_event: Callable[[Freehand, dict[str, Any]], None]) -> None:
        self.workspace, self.on_event = workspace, on_event
        self.session = ""
        self.closed = False
        self.idle = threading.Event()  # nothing runs, so the next message starts a turn of its own
        self.idle.set()
        self._server: tuple[str, str] | None = None

    # ---- the server ---------------------------------------------------------------------------------------------------
    @staticmethod
    def home() -> Path:
        return Path(os.environ.get("FREEHAND_HOME") or Path.home() / ".freehand")

    @staticmethod
    def program() -> str:
        found = shutil.which("freehand") or shutil.which("freehand", path=str(Path.home() / ".local" / "bin"))
        if not found:
            raise FreehandError(MISSING)
        return found

    def _run(self, *args: str, given: str | None = None, timeout: float = 120) -> subprocess.CompletedProcess[str]:
        self.workspace.mkdir(parents=True, exist_ok=True)
        try:
            return subprocess.run([self.program(), *args], input=given, capture_output=True, encoding="utf-8",
                                  errors="replace", cwd=self.workspace, creationflags=NO_WINDOW, timeout=timeout,
                                  check=False)
        except subprocess.TimeoutExpired:
            raise FreehandError(f"Freehand did not answer in {timeout:g} seconds.") from None

    def _address(self) -> tuple[str, str]:
        state = json.loads((self.home() / "web.json").read_text(encoding="utf-8"))
        return state["url"].split("/?", 1)[0].rstrip("/"), state["token"]

    def _open(self, path: str, data: Any = None, timeout: float = 20) -> Any:
        base, token = self._server or ("", "")
        body = None if data is None else json.dumps(data).encode()
        request = urllib.request.Request(base + path, body, {"Authorization": f"Bearer {token}",
                                                             "Content-Type": "application/json"})
        return urllib.request.urlopen(request, timeout=timeout)

    def connect(self) -> None:
        """Use the server that runs in the background, or have Freehand start one."""
        try:
            self._server = self._address()
            self._open("/api/ping", timeout=3).close()
        except (OSError, ValueError, KeyError):
            done = self._run("web", "--background", "--json", timeout=60)
            try:
                self._server = self._address()
                self._open("/api/ping", timeout=5).close()
            except (OSError, ValueError, KeyError):
                raise FreehandError("Freehand's local service did not start. " + last_line(done.stderr)) from None

    def call(self, path: str, data: Any = None) -> dict[str, Any]:
        for again in (True, False):
            try:
                if self._server is None:
                    self.connect()
                with self._open(path, data) as reply:
                    return json.load(reply)
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403) and again:  # it was restarted, and has another token
                    self._server = None
                    continue
                try:
                    said = json.load(exc).get("error")
                except ValueError:
                    said = None
                raise FreehandError(said or f"Freehand answered with error {exc.code}.") from None
            except (OSError, http.client.HTTPException) as exc:
                self._server = None
                refused = isinstance(getattr(exc, "reason", None), ConnectionRefusedError)
                if not (again and refused):  # anything else may have arrived, and must not be done twice
                    raise FreehandError(f"Freehand's local service cannot be reached: {exc}") from None
        raise AssertionError

    # ---- the conversation -------------------------------------------------------------------------------------------
    def start(self, first: str, model: str = "", effort: str = "") -> str:
        """A new conversation that has read *first*. Freehand's server would change the model of all new sessions
        together with this one's; its command line sets one for a single session."""
        done = self._run(*(["--model", model] if model else []), *(["--effort", effort] if effort else []),
                         "-p", "-", "--json", given=first)
        result: dict[str, Any] = {}
        for line in done.stdout.splitlines():
            if line.startswith("{"):
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                result = event if event.get("type") == "result" else result
        if done.returncode or not result.get("session"):
            raise FreehandError(str(result.get("summary") or "") or last_line(done.stderr)
                                or "Freehand could not start a conversation.")
        self.connect()
        self.session = Path(result["session"]).name
        threading.Thread(target=self._follow, name="wingsuit-events", daemon=True).start()
        return self.session

    def send(self, text: str, jpegs: list[bytes] | None = None) -> str:
        """Starts the model, or reaches it after the step it is at. Returns "started" or "queued"."""
        images = [{"name": "screen.jpg", "data": base64.b64encode(j).decode()} for j in jpegs or []]
        was_idle = self.idle.is_set()
        self.idle.clear()
        try:
            reply = self.call(f"/api/sessions/{self.session}/message", {"text": text, "images": images})
        except FreehandError:
            if was_idle:
                self.idle.set()
            raise
        return str(reply.get("result"))

    def interrupt(self) -> None:
        if self.session:
            self.call(f"/api/sessions/{self.session}/interrupt", {})

    def name(self, title: str) -> None:
        self.call(f"/api/sessions/{self.session}/title", {"title": title})

    def _follow(self) -> None:
        """Every event of the conversation, until it is closed."""
        seen: int | None = None
        away = False  # it was told that the service cannot be reached
        while not self.closed:
            try:
                after = "" if seen is None else f"?after={seen}"
                with self._open(f"/api/sessions/{self.session}/events{after}", timeout=90) as stream:
                    for raw in stream:
                        if self.closed:
                            return
                        if raw.startswith(b"data: "):
                            event = json.loads(raw[6:])
                            seen = event.get("seq", seen)
                            self._note(event)
                            self.on_event(self, event)
            except urllib.error.HTTPError:
                seen = None  # it no longer knows what came after that: go on from now
            except (OSError, ValueError, http.client.HTTPException):
                pass
            if not self.closed:
                time.sleep(1)  # the server went away, or was started again at another address
                try:
                    self.connect()
                    away = False
                except FreehandError:
                    if not away:
                        self.on_event(self, {"type": "offline"})
                    away = True

    def _note(self, event: dict[str, Any]) -> None:
        busy = (event.get("state") or {}).get("busy")
        if event["type"] == "user":
            self.idle.clear()
        elif event["type"] == "idle" or (event["type"] == "hello" and not busy):
            self.idle.set()

    def close(self) -> None:
        self.closed = True

    def page(self) -> str:
        """The address of this conversation in Freehand's own window."""
        state = json.loads((self.home() / "web.json").read_text(encoding="utf-8"))
        return f"{state['url']}#{self.session}"

    def models(self) -> list[str]:
        return [line.split()[0] for line in self._run("models", timeout=30).stdout.splitlines() if line.strip()]


def last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""
