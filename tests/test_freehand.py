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
        # what a new conversation is like, whatever was asked for: as the real server, it takes no model or effort
        self.state = {"busy": False, "model": "its-own", "reasoning_effort": "high", "efforts": ["low", "high"],
                      "project": None}
        self.lost = False  # act on a message, and never answer it
        self.begins_anyway = False  # the turn of that message is heard of before the answer is lost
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
                self.send({"type": "hello", "state": fake.state})
                while (event := fake.events.get()) is not None:
                    self.send(event)

            def send(self, event):
                self.wfile.write(f": ping\n\ndata: {json.dumps(event)}\n\n".encode())
                self.wfile.flush()

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.allowed():
                    fake.posts.append((self.path, data))
                    last = self.path.rsplit("/", 1)[1]
                    if fake.lost and last == "message":
                        if fake.begins_anyway:
                            fake.events.put({"type": "user", "seq": 2})
                            time.sleep(0.3)
                        self.close_connection = True
                        return
                    usual = {"id": "new-1"} if last == "sessions" else {"result": "started"}
                    code, answer = fake.fail.pop(last, (200, usual))
                    self.reply(code, answer)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True).start()
        self.publish()

    def publish(self):
        url = f"http://127.0.0.1:{self.httpd.server_port}/?token={self.token}"
        (self.home / "web.json").write_text(json.dumps({"url": url, "token": self.token}), encoding="utf-8")

    def paths(self):
        return [path for path, _ in self.posts]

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


def begin(freehand, model="", effort=""):
    return freehand.begin("the guide", "say ready", model, effort)


def test_looking_for_the_service_makes_no_conversation_and_calls_no_model(freehand, server):
    freehand.connect()
    assert not server.posts and not freehand.ran and not server.asked_after


def test_the_first_message_makes_one_conversation_and_no_turn_of_its_own(freehand, server):
    assert begin(freehand) == "new-1"
    assert server.posts == [("/api/sessions", {"no_project": True})]
    assert [e["type"] for e in freehand.seen] == ["hello"]  # listened to before anything is sent
    assert freehand.send("hello", [b"jpeg"]) == "started"
    path, data = server.posts[-1]
    assert path == "/api/sessions/new-1/message"
    assert data["text"].startswith("<context>\n") and data["text"].endswith("the guide\n</context>\n\nhello")
    assert "They did not" in data["text"] and "say ready" not in data["text"]
    assert data["images"] == [{"name": "screen.jpg", "data": base64.b64encode(b"jpeg").decode()}]
    assert freehand.send("more") == "started"
    assert server.posts[-1][1]["text"] == "more"  # what Wingsuit says is said once
    assert not freehand.ran  # no command line, and so no model turn and no default written
    freehand.interrupt()
    assert server.posts[-1][0] == "/api/sessions/new-1/interrupt"


def test_a_conversation_that_is_as_asked_is_used(freehand, server):
    server.state |= {"model": "claude-sonnet-5-6", "reasoning_effort": "low"}
    assert begin(freehand, "claude-sonnet-5-6", "low") == "new-1"
    assert not freehand.ran
    assert server.paths() == ["/api/sessions"]  # nothing changes a setting


def test_a_model_without_efforts_needs_no_other_way(freehand, server):
    server.state |= {"reasoning_effort": "high", "efforts": []}
    assert begin(freehand, effort="low") == "new-1"
    assert not freehand.ran


def test_an_effort_is_left_out_where_none_can_be_set(freehand, server):
    server.state |= {"model": "gemini", "reasoning_effort": "xhigh", "efforts": []}
    server.fail["sessions"] = (400, {"error": "The reasoning effort of gemini cannot be set.", "code": "invalid_effort",
                                     "efforts": []})
    assert begin(freehand, "gemini", "low") == "new-1"
    assert server.posts == [("/api/sessions", {"no_project": True, "model": "gemini", "reasoning_effort": "low"}),
                            ("/api/sessions", {"no_project": True, "model": "gemini"})]
    assert not freehand.ran


@pytest.mark.parametrize("efforts", [{"efforts": ["medium", "high"]}, {}])
def test_an_effort_that_the_model_does_not_take_is_said(freehand, server, efforts):
    server.fail["sessions"] = (400, {"error": "gpt takes the reasoning effort medium, high.", "code": "invalid_effort",
                                     **efforts})
    with pytest.raises(FreehandError, match="medium, high. Choose another one under Thinking"):
        begin(freehand, effort="low")
    assert not freehand.ran and server.paths() == ["/api/sessions"] and not freehand.session


@pytest.mark.parametrize(("model", "effort"), [("claude-sonnet-5-6", ""), ("", "low")])
def test_another_model_or_effort_is_never_used_silently(freehand, server, caplog, model, effort):
    assert begin(freehand, model, effort) == "s-1"
    flags = (("--model", model) if model else ()) + (("--effort", effort) if effort else ())
    assert freehand.ran == [((*flags, "-p", "-", "--json"), "the guide\n\nsay ready")]
    assert server.paths() == ["/api/sessions", "/api/sessions/new-1/delete"]
    assert "freehand -p" in caplog.text
    freehand.send("hello")
    assert server.posts[-1] == ("/api/sessions/s-1/message", {"text": "hello", "images": []})
    assert not any(path.endswith("/config") or path == "/api/settings" for path in server.paths())


def test_an_older_server_gets_the_old_way(freehand, server, caplog):
    server.fail["sessions"] = (404, {"error": "Not found."})
    assert begin(freehand) == "s-1"
    assert freehand.ran[0][0] == ("-p", "-", "--json")
    assert "cannot make a conversation" in caplog.text


def test_a_server_that_put_it_in_a_project_is_not_used(freehand, server):
    server.state |= {"project": r"C:\work"}
    assert begin(freehand) == "s-1"
    assert "/api/sessions/new-1/delete" in server.paths()


@pytest.mark.parametrize(("code", "answer", "says"), [
    (409, {"error": "Do you trust the files in this folder?", "code": "needs_trust"}, "trust the folder"),
    (409, {"error": "Fix the invalid configuration."}, "invalid configuration")])
def test_a_server_that_refuses_is_said_and_not_got_around(freehand, server, code, answer, says):
    server.fail["sessions"] = (code, answer)
    with pytest.raises(FreehandError, match=says):
        begin(freehand)
    assert not freehand.ran and server.paths() == ["/api/sessions"] and not freehand.session


def test_without_a_hello_nothing_is_sent(freehand, server, monkeypatch):
    monkeypatch.setattr("wingsuit.freehand.HELLO_S", 0.2)
    freehand._note = lambda event: None
    with pytest.raises(FreehandError, match="not sent"):
        begin(freehand)
    assert not freehand.session
    assert server.paths() == ["/api/sessions", "/api/sessions/new-1/delete"]


def test_it_knows_when_nothing_runs(freehand, server):
    begin(freehand)
    freehand.send("hello")
    assert not freehand.idle.is_set()
    server.events.put({"type": "user", "seq": 2})
    server.events.put({"type": "idle", "seq": 3})
    assert freehand.idle.wait(3)
    until(lambda: len(freehand.seen) == 3)
    assert [e["type"] for e in freehand.seen] == ["hello", "user", "idle"]


def test_a_message_that_was_refused_leaves_it_free_and_still_has_the_guide(freehand, server):
    begin(freehand)
    server.fail["message"] = (400, {"error": "This session is open somewhere else."})
    with pytest.raises(FreehandError, match="open somewhere else") as refused:
        freehand.send("hello")
    assert freehand.idle.is_set() and not refused.value.uncertain
    freehand.send("hello")
    assert "the guide" in server.posts[-1][1]["text"]


def test_a_message_whose_answer_was_lost_is_not_sent_again(freehand, server):
    begin(freehand)
    server.lost = True
    with pytest.raises(FreehandError) as lost:
        freehand.send("hello")
    assert lost.value.uncertain
    assert server.paths().count("/api/sessions/new-1/message") == 1


def test_a_turn_that_was_heard_of_is_running_though_the_answer_was_lost(freehand, server):
    begin(freehand)
    server.lost = server.begins_anyway = True
    with pytest.raises(FreehandError):
        freehand.send("hello")
    assert not freehand.idle.is_set()  # else it would be taken for over, and Stop would leave it at work


def test_the_model_is_told_what_the_screen_block_is(freehand, server):
    begin(freehand)
    freehand.send("hello\n\n<screen>\nSave\n</screen>")
    said = server.posts[-1][1]["text"].split("</context>")[0]
    assert "<screen>" in said and "They did not" in said


def test_a_conversation_left_while_it_was_made_is_not_waited_for(freehand, server):
    freehand.close()
    started = time.monotonic()
    with pytest.raises(FreehandError, match="not sent"):
        begin(freehand)
    assert time.monotonic() - started < 3
    assert server.paths() == ["/api/sessions", "/api/sessions/new-1/delete"] and not freehand.ran


def test_it_finds_the_server_again_after_a_restart(freehand, server, home):
    begin(freehand)
    server.token = "t2"
    server.publish()
    assert freehand.send("hello") == "started"
    assert server.paths().count("/api/sessions/new-1/message") == 1


def test_a_message_waits_until_the_events_are_followed_again(freehand, server):
    begin(freehand)
    server.events.put(None)  # the server is being started again
    until(lambda: not freehand.listening.is_set())
    freehand.send("hello")
    assert freehand.listening.is_set() and len(server.asked_after) == 2


def test_the_events_go_on_where_they_stopped(freehand, server):
    begin(freehand)
    server.events.put({"type": "text", "seq": 41})
    until(lambda: len(freehand.seen) == 2)
    server.events.put(None)  # the connection ends
    until(lambda: len(server.asked_after) == 2)
    assert server.asked_after == ["", "41"]


def test_a_turn_with_another_model_than_asked_is_told_once(freehand, server):
    server.state |= {"model": "a", "reasoning_effort": "low"}
    begin(freehand, "a", "low")
    assert not freehand.unlike(server.state)
    assert "model b instead of a" in freehand.unlike(server.state | {"model": "b"})
    assert not freehand.unlike(server.state | {"model": "b"})


def test_a_start_that_failed_says_why(freehand):
    freehand._run = lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "noise\nNot signed in. Run `freehand login`.\n")
    with pytest.raises(FreehandError, match="Not signed in"):
        begin(freehand, "another")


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
    f._follow("s-1", threading.Event())
    assert seen == ["offline", "offline"]
