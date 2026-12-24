"""The client of Freehand's local server, against a small server that answers like it."""

from __future__ import annotations

import base64
import json
import queue
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from wingsuit.freehand import Freehand, FreehandError


class FakeServer:
    def __init__(self, home, token="t1"):
        self.home, self.token = home, token
        self.posts = []
        self.events = queue.Queue()
        self.asked_after = []
        self.fail = {}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, code, data):
                body = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def allowed(self):
                if self.headers.get("Authorization") == f"Bearer {fake.token}":
                    return True
                self.reply(403, {"error": "wrong token"})
                return False

            def do_GET(self):
                if not self.allowed():
                    return
                if "/events" not in self.path:
                    self.reply(200, {"ok": True})
                    return
                fake.asked_after.append(self.path.partition("?after=")[2])
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                while (event := fake.events.get()) is not None:
                    self.wfile.write(f": ping\n\ndata: {json.dumps(event)}\n\n".encode())
                    self.wfile.flush()

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.allowed():
                    fake.posts.append((self.path, data))
                    code, answer = fake.fail.pop(self.path.rsplit("/", 1)[1], (200, {"result": "started"}))
                    self.reply(code, answer)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.publish()

    def publish(self):
        url = f"http://127.0.0.1:{self.httpd.server_port}/?token={self.token}"
        (self.home / "web.json").write_text(json.dumps({"url": url, "token": self.token}), encoding="utf-8")

    def close(self):
        self.events.put(None)
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("FREEHAND_HOME", str(tmp_path))
    return tmp_path


@pytest.fixture
def server(home):
    s = FakeServer(home)
    yield s
    s.close()


@pytest.fixture
def freehand(server, tmp_path, monkeypatch):
    seen = []
    f = Freehand(tmp_path / "workspace", lambda who, event: seen.append(event))
    f.seen, f.ran = seen, []

    def run(*args, given=None, timeout=120):
        f.ran.append((args, given))
        events = [{"type": "text", "text": "ready"}, {"type": "result", "status": "done", "session": r"C:\x\sessions\s-1"}]
        return subprocess.CompletedProcess(args, 0, "\n".join(["Starting…", *map(json.dumps, events)]), "")

    f._run = run
    yield f
    f.close()


def until(condition, seconds=4):
    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "it did not happen in time"
        time.sleep(0.01)


def test_a_conversation_starts_with_its_own_model_and_goes_on_over_the_server(freehand, server):
    assert freehand.start("the guide", "claude-sonnet-5-6", "low") == "s-1"
    assert freehand.ran == [(("--model", "claude-sonnet-5-6", "--effort", "low", "-p", "-", "--json"), "the guide")]
    assert freehand.send("hello", [b"jpeg"]) == "started"
    path, data = server.posts[-1]
    assert path == "/api/sessions/s-1/message"
    assert data == {"text": "hello", "images": [{"name": "screen.jpg", "data": base64.b64encode(b"jpeg").decode()}]}
    freehand.interrupt()
    assert server.posts[-1][0] == "/api/sessions/s-1/interrupt"


def test_the_defaults_of_freehand_are_used_unless_something_else_is_chosen(freehand):
    freehand.start("the guide")
    assert freehand.ran[0][0] == ("-p", "-", "--json")


def test_it_knows_when_nothing_runs(freehand, server):
    freehand.start("the guide")
    server.events.put({"type": "hello", "seq": 1, "state": {"busy": False}})
    until(lambda: freehand.seen)
    freehand.send("hello")
    assert not freehand.idle.is_set()
    server.events.put({"type": "user", "seq": 2})
    server.events.put({"type": "idle", "seq": 3})
    assert freehand.idle.wait(3)
    assert [e["type"] for e in freehand.seen] == ["hello", "user", "idle"]


def test_a_message_that_was_refused_leaves_it_free(freehand, server):
    freehand.start("the guide")
    server.fail["message"] = (400, {"error": "This session is open somewhere else."})
    with pytest.raises(FreehandError, match="open somewhere else"):
        freehand.send("hello")
    assert freehand.idle.is_set()


def test_it_finds_the_server_again_after_a_restart(freehand, server, home):
    freehand.start("the guide")
    server.token = "t2"
    server.publish()
    assert freehand.send("hello") == "started"
    assert len(server.posts) == 1


def test_the_events_go_on_where_they_stopped(freehand, server):
    freehand.start("the guide")
    server.events.put({"type": "text", "seq": 41})
    until(lambda: freehand.seen)
    server.events.put(None)  # the connection ends
    until(lambda: len(server.asked_after) == 2)
    assert server.asked_after == ["", "41"]


def test_a_start_that_failed_says_why(freehand):
    freehand._run = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "noise\nNot signed in. Run `freehand login`.\n")
    with pytest.raises(FreehandError, match="Not signed in"):
        freehand.start("the guide")


def test_a_server_that_does_not_start_is_an_error_and_not_a_wait(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEHAND_HOME", str(tmp_path))
    f = Freehand(tmp_path / "workspace", lambda *a: None)
    f._run = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "The port is taken")
    with pytest.raises(FreehandError, match="The port is taken"):
        f.send("hello")


def test_a_lost_connection_is_told_once_each_time(tmp_path, monkeypatch):
    seen, tries = [], []
    f = Freehand(tmp_path, lambda who, event: seen.append(event["type"]))

    def unreachable(*args, **more):
        raise OSError

    def connect():
        tries.append(1)
        if len(tries) == 6:
            f.close()
        if len(tries) != 3:  # the third time it is there again, for a moment
            raise FreehandError("gone")

    f._open, f.connect = unreachable, connect
    monkeypatch.setattr("wingsuit.freehand.time.sleep", lambda s: None)
    f._follow()
    assert seen == ["offline", "offline"]
