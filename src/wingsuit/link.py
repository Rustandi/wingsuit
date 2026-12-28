"""The named pipe between the app and the `wingsuit` command: one JSON request and one JSON reply per connection.

A model waits for the command many times a minute, and most of that wait was Python loading what it did not need. So the
command's side is written out here with nothing but `_winapi`. It speaks what `multiprocessing.connection` speaks, which
the app still uses: an older command reaches a newer app, and the other way round.
"""

from __future__ import annotations

import _winapi
import hashlib
import hmac
import json
import os
import time
from collections.abc import Callable
from typing import Any, Self

LIMIT = 32 * 1024 * 1024
CONNECT_S = 20  # how long all of the app's pipes may be taken
GREETING_S = 5  # how long the other end may take to show that it has the key
CHUNK = 256 * 1024
MORE_DATA, BROKEN_PIPE = 234, 109
CHALLENGE, WELCOME, SHA256 = b"#CHALLENGE#", b"#WELCOME#", b"{sha256}"
Answer = Callable[[dict[str, Any], Callable[[], bool]], dict[str, Any]]


class Refused(OSError):
    """The other end does not have the key."""


def folder() -> str:
    """The same as config.home(), without loading pathlib."""
    return os.path.normpath(os.environ.get("WINGSUIT_HOME") or os.path.join(os.environ["LOCALAPPDATA"], "Wingsuit"))


def address() -> str:
    """One app per settings folder, so a test never talks to the app in daily use."""
    return r"\\.\pipe\wingsuit-" + hashlib.sha256(folder().casefold().encode()).hexdigest()[:16]


def key(create: bool = False) -> bytes:
    path = os.path.join(folder(), "pipe.key")
    if create and not os.path.exists(path):
        os.makedirs(folder(), exist_ok=True)
        with open(path, "wb") as file:
            file.write(os.urandom(32))
    with open(path, "rb") as file:
        return file.read()


# ---- the command's side ------------------------------------------------------------------------------------------------
class Pipe:
    """Raises FileNotFoundError when the app is not running, and EOFError when it goes away meanwhile."""

    def __init__(self, name: str) -> None:
        end = time.monotonic() + CONNECT_S
        while True:
            try:
                _winapi.WaitNamedPipe(name, 1000)
                self.handle = _winapi.CreateFile(name, _winapi.GENERIC_READ | _winapi.GENERIC_WRITE, 0, _winapi.NULL,
                                                 _winapi.OPEN_EXISTING, _winapi.FILE_FLAG_OVERLAPPED, _winapi.NULL)
                break
            except OSError as exc:
                busy = exc.winerror in (_winapi.ERROR_SEM_TIMEOUT, _winapi.ERROR_PIPE_BUSY)
                if not busy or time.monotonic() > end:
                    raise
        _winapi.SetNamedPipeHandleState(self.handle, _winapi.PIPE_READMODE_MESSAGE, None, None)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        _winapi.CloseHandle(self.handle)

    @staticmethod
    def _done(started: Any) -> int:
        _winapi.WaitForMultipleObjects([started.event], False, _winapi.INFINITE)  # so that Ctrl+C still ends it
        return started.GetOverlappedResult(True)[1]

    def send(self, message: bytes) -> None:
        try:
            self._done(_winapi.WriteFile(self.handle, message, overlapped=True)[0])
        except BrokenPipeError:
            raise EOFError from None

    def receive(self, limit: int = LIMIT) -> bytes:
        parts, size = [], 0
        while True:
            try:
                started, _ = _winapi.ReadFile(self.handle, CHUNK, overlapped=True)
                error = self._done(started)
            except BrokenPipeError:
                raise EOFError from None
            parts.append(started.getbuffer() or b"")
            size += len(parts[-1])
            if size > limit:
                raise OSError("the app sent too much")
            if error != MORE_DATA:
                return b"".join(parts)


def greet(pipe: Pipe, secret: bytes) -> None:
    """Each end shows the other that it has the key, without sending it."""
    asked = pipe.receive(256)
    if not asked.startswith(CHALLENGE):
        raise Refused("the app did not ask for the key")
    asked = asked[len(CHALLENGE):]
    new = asked.startswith(SHA256)  # Python 3.11 only knows MD5 here

    def proof(question: bytes) -> bytes:
        return SHA256 + hmac.digest(secret, question, "sha256") if new else hmac.digest(secret, question, "md5")

    pipe.send(proof(asked))
    if pipe.receive(256) != WELCOME:
        raise Refused("the app has another key")
    question = (SHA256 + os.urandom(40)) if new else os.urandom(20)
    pipe.send(CHALLENGE + question)
    if not hmac.compare_digest(pipe.receive(256), proof(question)):
        pipe.send(b"#FAILURE#")
        raise Refused("whatever answers there does not have the key")
    pipe.send(WELCOME)


def call(request: dict[str, Any]) -> dict[str, Any]:
    """Raises FileNotFoundError when the app is not running."""
    secret = key()
    with Pipe(address()) as pipe:
        greet(pipe, secret)
        pipe.send(json.dumps(request).encode())
        return json.loads(pipe.receive())


# ---- the app's side ----------------------------------------------------------------------------------------------------
class Patient:
    """A connection whose other end has to answer in time."""

    def __init__(self, conn: Any, seconds: float) -> None:
        self.conn, self.end = conn, time.monotonic() + seconds
        self.send_bytes = conn.send_bytes

    def recv_bytes(self, limit: int | None = None) -> bytes:
        if not self.conn.poll(max(0.0, self.end - time.monotonic())):
            raise TimeoutError("the other end did not answer")
        return self.conn.recv_bytes(limit)


class Server:
    """*answer* gets a request, and a function that tells whether the command that sent it has been stopped. In the
    request, "process" is who sent it: that comes from Windows, whatever the request itself said."""

    def __init__(self, answer: Answer) -> None:
        import threading
        from multiprocessing.connection import Listener
        self.answer, self.secret = answer, key(create=True)
        # Without the key here, as the listener would then check it while everybody else waits: a program that connects
        # and says nothing could keep all commands out.
        self.listener = Listener(address(), "AF_PIPE")  # PermissionError: already running
        self.closed = False
        self._thread = threading.Thread
        self._thread(target=self._accept, name="wingsuit-pipe", daemon=True).start()

    def _accept(self) -> None:
        while not self.closed:
            try:
                conn = self.listener.accept()
            except (OSError, EOFError):
                continue
            self._thread(target=self._serve, args=(conn,), name="wingsuit-command", daemon=True).start()

    def _serve(self, conn: Any) -> None:
        from multiprocessing import AuthenticationError
        from multiprocessing.connection import answer_challenge, deliver_challenge

        from wingsuit import win32

        def gone() -> bool:
            try:
                return bool(conn.poll())  # nothing more is ever sent, so anything to read is the end
            except (OSError, EOFError):
                return True

        with conn:
            try:
                other = Patient(conn, GREETING_S)
                deliver_challenge(other, self.secret)
                answer_challenge(other, self.secret)
                request = json.loads(other.recv_bytes(LIMIT))
                try:
                    request["process"] = win32.pipe_client(conn.fileno())
                    reply = self.answer(request, gone)
                except Exception as exc:  # noqa: BLE001  (the command must get an answer, whatever went wrong)
                    reply = {"ok": False, "text": f"Wingsuit failed: {type(exc).__name__}: {exc}"}
                conn.send_bytes(json.dumps(reply, ensure_ascii=False).encode())
            except (OSError, EOFError, ValueError, AuthenticationError):
                pass

    def close(self) -> None:
        self.closed = True
        self.listener.close()
