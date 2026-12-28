"""The `wingsuit` command, the pipe it talks through, and handing a picture to Freehand."""

from __future__ import annotations

import base64
import contextlib
import io
import json
import os
import subprocess
import sys
import threading
import time
from multiprocessing.connection import Client, Listener
from pathlib import Path

import pytest

from wingsuit import cli, link
from wingsuit.transcript import add_picture


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("WINGSUIT_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("FREEHAND_SESSION", raising=False)
    return tmp_path / "home"


@pytest.fixture
def serve(home):
    servers = []

    def start(answer):
        servers.append(link.Server(answer))
        return servers[-1]

    yield start
    for server in servers:
        server.close()


# ---- the pipe ----------------------------------------------------------------------------------------------------------------
def test_a_request_gets_its_answer(serve):
    serve(lambda request, gone: {"ok": True, "text": request["argv"][0] + "é😀"})
    assert link.call({"argv": ["look"]}) == {"ok": True, "text": "look" + "é😀"}


def test_no_app_is_file_not_found(home):
    with pytest.raises(FileNotFoundError):
        link.call({"argv": ["look"]})


def test_a_second_app_does_not_start(serve):
    serve(lambda request, gone: {})
    with pytest.raises(PermissionError):
        link.Server(lambda request, gone: {})


def test_without_the_key_nobody_gets_in(serve):
    seen = []
    serve(lambda request, gone: seen.append(request) or {})
    with pytest.raises(Exception, match=r".*"), Client(link.address(), "AF_PIPE", authkey=b"wrong") as conn:
        conn.send_bytes(b"{}")
        conn.recv_bytes()
    assert not seen


def test_an_older_command_still_gets_in(serve):
    serve(lambda request, gone: {"ok": True, "text": request["argv"][0]})
    with Client(link.address(), "AF_PIPE", authkey=link.key()) as conn:  # as version 0.1.0 calls
        conn.send_bytes(b'{"argv": ["look"]}')
        assert json.loads(conn.recv_bytes()) == {"ok": True, "text": "look"}


def test_a_command_does_not_trust_a_pipe_without_the_key(home):
    link.key(create=True)
    with Listener(link.address(), "AF_PIPE", authkey=b"wrong") as listener:
        def pretend():
            with contextlib.suppress(Exception):
                listener.accept()
        threading.Thread(target=pretend, daemon=True).start()
        with pytest.raises((OSError, EOFError)):
            link.call({"argv": ["type", "something private"]})


def test_who_connects_and_says_nothing_keeps_nobody_out(serve, monkeypatch):
    monkeypatch.setattr(link, "GREETING_S", 0.3)
    serve(lambda request, gone: {"ok": True, "text": "here"})
    with link.Pipe(link.address()) as silent:
        began = time.monotonic()
        assert link.call({"argv": ["look"]})["text"] == "here"
        assert time.monotonic() - began < 0.25
        assert silent.receive().startswith(link.CHALLENGE)
        with pytest.raises(EOFError):
            silent.receive()  # and it is let go of after a while


@pytest.mark.parametrize("size", [0, 1, link.CHUNK - 40, link.CHUNK, 3 * link.CHUNK + 7])
def test_an_answer_of_any_size_arrives_whole(serve, size):
    serve(lambda request, gone: {"text": "x" * size})
    assert len(link.call({"argv": []})["text"]) == size


def test_the_command_loads_little(home):
    """It is started for every step. Each of these costs the person 10 to 50 ms, every time."""
    code = ("import sys, wingsuit.cli; print(*sorted({'multiprocessing', 'subprocess', 'shutil', 'pathlib', 'ctypes', 'socket', "
            "'numpy', 'PIL', 'PySide6', 'comtypes', 'argparse'} & set(sys.modules)))")
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True,
                          env={**os.environ, "PYTHONPATH": str(Path(cli.__file__).parents[1])})
    assert done.stdout.split() == []


def test_the_app_notices_that_a_command_was_stopped(serve):
    noticed = threading.Event()

    def answer(request, gone):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            if gone():
                noticed.set()
                break
            time.sleep(0.02)
        return {}

    serve(answer)
    conn = Client(link.address(), "AF_PIPE", authkey=link.key())
    conn.send_bytes(b'{"argv": []}')
    time.sleep(0.1)
    assert not noticed.is_set()
    conn.close()
    assert noticed.wait(3)


def test_a_mistake_in_the_app_is_an_answer(serve):
    serve(lambda request, gone: 1 / 0)
    reply = link.call({"argv": []})
    assert reply["ok"] is False
    assert "ZeroDivisionError" in reply["text"]


# ---- the command ---------------------------------------------------------------------------------------------------------------
def run(monkeypatch, *argv, stdin=""):
    out = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")  # as a pipe on Windows is, until the command changes it
    monkeypatch.setattr(sys, "argv", ["wingsuit", *argv])
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(stdin.encode()), encoding="utf-8"))
    monkeypatch.setattr(sys, "stdout", out)
    code = cli.main()
    out.flush()
    return code, out.buffer.getvalue().decode()


def test_the_answer_is_printed_and_a_refusal_is_an_error(monkeypatch, serve):
    serve(lambda request, gone: {"ok": request["argv"] == ["look"], "text": "é " + " ".join(request["argv"])})
    assert run(monkeypatch, "look") == (0, "é look\n")
    assert run(monkeypatch, "click", "Save") == (1, "é click Save\n")


def test_steps_and_long_text_come_from_stdin(monkeypatch, serve):
    seen = []
    serve(lambda request, gone: seen.append(request["argv"]) or {"ok": True, "text": ""})
    run(monkeypatch, "do", stdin='click "Name"\ntype "é"\n')
    run(monkeypatch, "type", "-", "--into", "Notes", stdin="line 1\nline 2\n")
    assert seen == [["do", 'click "Name"\ntype "é"'], ["type", "line 1\nline 2", "--into", "Notes"]]


def test_the_app_is_started_when_it_is_needed(monkeypatch, serve):
    started = []

    def start(*args):
        started.append(args)
        threading.Timer(0.3, lambda: serve(lambda request, gone: {"ok": True, "text": "here"})).start()

    monkeypatch.setattr(cli, "start", start)
    assert run(monkeypatch, "look") == (0, "here\n")
    assert started == [("--quiet",)]


@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_when_the_app_goes_away_nothing_is_claimed(monkeypatch, serve):
    def vanish(request, gone):
        raise SystemExit  # ends the thread without an answer, as when the app is closed

    serve(vanish)
    code, out = run(monkeypatch, "click", "Send")
    assert code == 1
    assert "not known what was done" in out


def test_the_app_knows_nothing_of_the_session_that_started_it(monkeypatch):
    monkeypatch.setenv("FREEHAND_SESSION", "x")
    monkeypatch.setenv("FREEHAND_HOME", "y")
    given = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **options: given.append(options["env"]))
    cli.start()
    assert "FREEHAND_SESSION" not in given[0]
    assert given[0]["FREEHAND_HOME"] == "y"


# ---- pictures for the model --------------------------------------------------------------------------------------------------
JPEG = base64.b64encode(b"picture").decode()


@pytest.mark.parametrize(("provider", "image"), [
    ("anthropic", {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": JPEG}}),
    ("openai-responses", {"type": "input_image", "image_url": f"data:image/jpeg;base64,{JPEG}"}),
    ("claude-agent", {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{JPEG}"}}),
    ("openai-chat", {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{JPEG}"}}),
])
def test_a_picture_joins_the_transcript_in_the_shape_of_each_api(tmp_path, provider, image):
    (tmp_path / "config.json").write_text(json.dumps({"provider": provider}), encoding="utf-8")
    (tmp_path / "transcript.json").write_text(json.dumps({"items": [{"role": "user", "content": "hé"}]}), encoding="utf-8")
    add_picture(tmp_path, JPEG, "The screen")
    items = json.loads((tmp_path / "transcript.json").read_text(encoding="utf-8"))["items"]
    assert items[0]["content"] == "hé"
    assert items[1]["role"] == "user"
    assert items[1]["content"][1] == image
    assert sorted(p.name for p in tmp_path.iterdir()) == ["config.json", "transcript.json"]


def test_the_command_hands_the_picture_over(monkeypatch, serve, tmp_path):
    (tmp_path / "config.json").write_text("{}", encoding="utf-8")
    (tmp_path / "transcript.json").write_text('{"items": []}', encoding="utf-8")
    picture = {"jpeg": JPEG, "caption": "Picture taken now"}
    serve(lambda request, gone: {"ok": True, "text": "list", "picture": picture})
    code, out = run(monkeypatch, "look", "--picture")
    saved = Path(out.split("Open this image to see it: ")[1].splitlines()[0])
    assert (code, saved.read_bytes()) == (0, b"picture")
    saved.unlink()
    monkeypatch.setenv("FREEHAND_SESSION", str(tmp_path))
    assert run(monkeypatch, "look", "--picture") == (0, "Picture taken now\nlist\n")
    assert len(json.loads((tmp_path / "transcript.json").read_text(encoding="utf-8"))["items"]) == 1


def test_every_command_in_the_guide_exists():
    from wingsuit.engine import PARSER
    text = cli.guide()
    known = PARSER._subparsers._group_actions[0].choices
    import re
    shown = {m for m in re.findall(r"`([a-z]+)(?: [^`]*)?`", text) if m not in ("wingsuit", "look")} | {"look"}
    assert {"click", "type", "key", "scroll", "open", "focus", "wait", "point", "arrow", "write", "draw", "say", "do",
            "read", "find", "windows", "status", "hover", "drag", "circle", "box", "spotlight", "clear"} <= set(known)
    assert shown <= set(known)
