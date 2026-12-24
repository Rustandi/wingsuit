"""The named pipe between the app and the `wingsuit` command: one JSON request and one JSON reply per connection."""

from __future__ import annotations

import hashlib
import json
import secrets
import threading
from collections.abc import Callable
from multiprocessing import AuthenticationError
from multiprocessing.connection import Client, Listener
from typing import Any

from wingsuit import win32
from wingsuit.config import home

LIMIT = 32 * 1024 * 1024
Answer = Callable[[dict[str, Any], Callable[[], bool]], dict[str, Any]]


def address() -> str:
    """One app per settings folder, so a test never talks to the app in daily use."""
    return r"\\.\pipe\wingsuit-" + hashlib.sha256(str(home()).casefold().encode()).hexdigest()[:16]


def key(create: bool = False) -> bytes:
    path = home() / "pipe.key"
    if create and not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(secrets.token_bytes(32))
    return path.read_bytes()


def call(request: dict[str, Any]) -> dict[str, Any]:
    """Raises FileNotFoundError when the app is not running."""
    with Client(address(), "AF_PIPE", authkey=key()) as conn:
        conn.send_bytes(json.dumps(request).encode())
        return json.loads(conn.recv_bytes(LIMIT))


class Server:
    """*answer* gets a request, and a function that tells whether the command that sent it has been stopped. In the
    request, "process" is who sent it: that comes from Windows, whatever the request itself said."""

    def __init__(self, answer: Answer) -> None:
        self.answer = answer
        self.listener = Listener(address(), "AF_PIPE", authkey=key(create=True))  # PermissionError: already running
        self.closed = False
        threading.Thread(target=self._accept, name="wingsuit-pipe", daemon=True).start()

    def _accept(self) -> None:
        while not self.closed:
            try:
                conn = self.listener.accept()
            except (OSError, EOFError, AuthenticationError):
                continue
            threading.Thread(target=self._serve, args=(conn,), name="wingsuit-command", daemon=True).start()

    def _serve(self, conn: Any) -> None:
        def gone() -> bool:
            try:
                return bool(conn.poll())  # nothing more is ever sent, so anything to read is the end
            except (OSError, EOFError):
                return True

        with conn:
            try:
                request = json.loads(conn.recv_bytes(LIMIT))
                try:
                    request["process"] = win32.pipe_client(conn.fileno())
                    reply = self.answer(request, gone)
                except Exception as exc:  # noqa: BLE001  (the command must get an answer, whatever went wrong)
                    reply = {"ok": False, "text": f"Wingsuit failed: {type(exc).__name__}: {exc}"}
                conn.send_bytes(json.dumps(reply, ensure_ascii=False).encode())
            except (OSError, EOFError, ValueError):
                pass

    def close(self) -> None:
        self.closed = True
        self.listener.close()
