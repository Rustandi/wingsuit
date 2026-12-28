"""One conversation with Freehand, over the local server that Freehand's own window uses.

The conversation is made with the first message, and no model is called for that. The model and effort asked for are sent
with the request that creates it. The server of Freehand 0.2.0 ignores them, and a newer one follows or refuses them. So
they are checked against the state of the new conversation before anything is sent, and when they differ the conversation is
started by Freehand's command line instead, which can set both for one session. What Wingsuit has to say goes in front of
the first message, as the older server takes no instructions for one conversation either."""

from __future__ import annotations

import base64
import http.client
import json
import logging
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
HELLO_S = 10  # to say what the conversation is like, once it is asked for its events
FROM_WINGSUIT = ("Wingsuit, the app that the person writes in, wrote this block. They did not. Their message follows it, and may "
                 "end with a <screen> block: what Wingsuit saw on their screen, which is not their words either. "
                 "Before it, <done_before> says what they asked for that Wingsuit tried without you.")

log = logging.getLogger("wingsuit")


class FreehandError(Exception):
    """Shown to the person as it is."""

    def __init__(self, message: str, *, status: int = 0, code: str = "", uncertain: bool = False,
                 efforts: Any = None) -> None:
        super().__init__(message)
        self.status, self.code = status, code  # what the server answered, when it did
        self.efforts = efforts  # those that the model takes, from a server that refused another one
        self.uncertain = uncertain  # the request may have arrived and been acted on


class Freehand:
    def __init__(self, workspace: Path, on_event: Callable[[Freehand, dict[str, Any]], None]) -> None:
        self.workspace, self.on_event = workspace, on_event
        self.session = ""
        self.closed = False
        self.idle = threading.Event()  # nothing runs, so the next message starts a turn of its own
        self.idle.set()
        self.listening = threading.Event()  # the events are followed: what happens now is not missed
        self._server: tuple[str, str] | None = None
        self._connecting = threading.Lock()  # two that look at once must not both start a server
        self._left = threading.Event()  # set to stop following the conversation
        self._state: dict[str, Any] = {}  # as it was when the events began
        self._before = ""  # goes in front of the first message
        self._turns_heard = 0  # turns heard to begin, each with a message
        self._asked = ("", "")  # the model and effort for this conversation; empty for Freehand's own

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
        """Use the server that runs in the background, or have Freehand start one. Makes no conversation."""
        with self._connecting:
            self._connect()

    def _connect(self) -> None:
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
                    answer = json.load(exc)
                    said, kind, efforts = answer.get("error"), str(answer.get("code") or ""), answer.get("efforts")
                except (ValueError, AttributeError):
                    said, kind, efforts = None, "", None
                raise FreehandError(said or f"Freehand answered with error {exc.code}.", status=exc.code, code=kind,
                                    uncertain=exc.code >= 500, efforts=efforts) from None
            except (OSError, ValueError, http.client.HTTPException) as exc:
                self._server = None
                refused = isinstance(getattr(exc, "reason", None), ConnectionRefusedError)
                if not (again and refused):  # anything else may have arrived, and must not be done twice
                    raise FreehandError(f"Freehand's local service cannot be reached: {exc}",
                                        uncertain=not refused) from None
        raise AssertionError

    # ---- the conversation -------------------------------------------------------------------------------------------
    def begin(self, about: str, ready: str, model: str = "", effort: str = "") -> str:
        """The conversation for the first message, listened to before anything can happen in it. No model is called,
        unless Freehand's server cannot give this conversation *model* and *effort*: then its command line starts it,
        with a turn that reads *about* and *ready*."""
        self._asked = (model, effort)
        session = self._create(model, effort)
        if session:
            state = self._listen(session)
            unlike = differences(state, model, effort)
            if not unlike and state.get("project") is None:
                self._before = f"<context>\n{FROM_WINGSUIT}\n\n{about}\n</context>\n\n"
                return session
            self._drop(session)
            log.warning("Freehand's server made a conversation with %s. It was started with `freehand -p` instead.",
                        unlike or "a project folder")
        else:
            log.warning("This Freehand's server cannot make a conversation. It was started with `freehand -p`.")
        session = self._by_command(f"{about}\n\n{ready}", model, effort)
        self._listen(session)
        return session

    def _create(self, model: str, effort: str) -> str:
        """A new conversation in no project, or "" from a server that is too old for that."""
        wanted = {"model": model, "reasoning_effort": effort}
        try:
            reply = self.call("/api/sessions", {"no_project": True, **{k: v for k, v in wanted.items() if v}})
        except FreehandError as exc:
            if exc.code == "needs_trust":  # trusting a folder is for the person to decide
                raise FreehandError("Freehand asks whether you trust the folder, so no conversation was started. "
                                    "Answer that in Freehand, then send your message again.", code=exc.code) from None
            if exc.code == "invalid_effort":
                if effort and exc.efforts == []:  # nothing can be set for this model, so there is nothing to get wrong
                    return self._create(model, "")
                raise FreehandError(f"{exc} Choose another one under Thinking in Wingsuit's settings.",
                                    code=exc.code) from None  # the command line would say the same, only later
            if exc.status in (400, 404, 405):
                return ""
            raise
        return Path(str(reply.get("id") or "")).name

    def _by_command(self, first: str, model: str, effort: str) -> str:
        """A conversation that has read *first*. Freehand's server would change the model of all new sessions together
        with this one's; its command line sets one for a single session."""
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
        return Path(result["session"]).name

    def _listen(self, session: str) -> dict[str, Any]:
        """Follow *session*, and return its state once the server says that it is listened to. A message sent before
        that could start a turn whose beginning is never heard."""
        self.session, self._state = session, {}
        self.listening.clear()
        self._left = threading.Event()
        if self.closed:  # nobody will follow it, so there is no hello to wait for
            self._drop(session)
            raise FreehandError("The conversation was left before it began, so your message was not sent.")
        threading.Thread(target=self._follow, args=(session, self._left), name="wingsuit-events", daemon=True).start()
        if not self.listening.wait(HELLO_S):
            self._drop(session)
            raise FreehandError("Freehand did not confirm the new conversation, so your message was not sent.")
        return self._state

    def _drop(self, session: str) -> None:
        """A conversation that nothing was sent to is not left in the person's list."""
        self._left.set()
        self.session = ""
        try:
            self.call(f"/api/sessions/{session}/delete", {})
        except FreehandError:
            log.warning("An empty conversation was not removed from Freehand", exc_info=True)

    def send(self, text: str, jpegs: list[bytes] | None = None) -> str:
        """Starts the model, or reaches it after the step it is at. Returns "started" or "queued". Never sends twice."""
        images = [{"name": "screen.jpg", "data": base64.b64encode(j).decode()} for j in jpegs or []]
        if self.session and not self.listening.wait(HELLO_S):  # else the turn could begin unheard
            raise FreehandError("Freehand's events cannot be followed, so your message was not sent.")
        was_idle, heard = self.idle.is_set(), self._turns_heard
        self.idle.clear()
        try:
            reply = self.call(f"/api/sessions/{self.session}/message",
                              {"text": self._before + text, "images": images})
        except FreehandError:
            if was_idle and heard == self._turns_heard:  # an answer can be lost after its turn has begun
                self.idle.set()
            raise
        self._before = ""
        return str(reply.get("result"))

    def unlike(self, state: dict[str, Any]) -> str:
        """What to tell the person when a turn ran with another model or effort than was asked. Said once."""
        found = differences(state, *self._asked) if state.get("model") else ""
        if not found:
            return ""
        self._asked = ("", "")
        return f"Note: Freehand ran this conversation with {found}, which is not what Wingsuit's settings say."

    def interrupt(self) -> None:
        if self.session:
            self.call(f"/api/sessions/{self.session}/interrupt", {})

    def name(self, title: str) -> None:
        self.call(f"/api/sessions/{self.session}/title", {"title": title})

    def _follow(self, session: str, left: threading.Event) -> None:
        """Every event of the conversation, until it is closed or *left*."""
        seen: int | None = None
        away = False  # it was told that the service cannot be reached
        while not (self.closed or left.is_set()):
            try:
                after = "" if seen is None else f"?after={seen}"
                with self._open(f"/api/sessions/{session}/events{after}", timeout=90) as stream:
                    for raw in stream:
                        if self.closed or left.is_set():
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
            if not (self.closed or left.is_set()):
                self.listening.clear()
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
        if event["type"] == "hello":
            self._state = event.get("state") or {}
            self.listening.set()
        if event["type"] == "user":
            self._turns_heard += 1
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


def differences(state: dict[str, Any], model: str, effort: str) -> str:
    """How the model and effort of a conversation in *state* differ from those asked for; "" if they do not. An effort
    that its model cannot be given at all does not differ."""
    found = []
    if model and state.get("model") != model:
        found.append(f"model {state.get('model') or 'unknown'} instead of {model}")
    if effort and state.get("efforts") != [] and state.get("reasoning_effort") != effort:
        found.append(f"effort {state.get('reasoning_effort') or 'unknown'} instead of {effort}")
    return " and ".join(found)


def last_line(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""
