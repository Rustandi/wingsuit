"""The `wingsuit` command. A model runs it many times a minute and waits for it each time, so what only some commands
need is loaded by those commands."""

from __future__ import annotations

import os
import sys
import time
from typing import Any

from wingsuit import __version__, link

USAGE = """\
wingsuit              open Wingsuit's bar (starts the app when it is not running)
wingsuit setup        let every Freehand conversation use Wingsuit, and add it to the Start menu
wingsuit setup --remove   undo that
wingsuit guide        the commands a model uses, such as `wingsuit look` and `wingsuit click "Save"`
wingsuit quit         close the app
"""
FROM_STDIN = {"do", "type", "say"}
START_S = 20


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace", newline="\n")  # type: ignore[union-attr]
    argv = sys.argv[1:]
    match argv:
        case []:
            return show()
        case ["help" | "--help" | "-h"]:
            print(USAGE, end="")
        case ["--version"]:
            print(__version__)
        case ["guide"]:
            print(guide(), end="")
        case ["setup"] | ["setup", "--remove"]:
            from wingsuit import install
            print(install.remove() if argv[1:] else install.add())
        case ["quit"]:
            try:
                link.call({"app": "quit"})
            except FileNotFoundError:
                print("Wingsuit is not running.")
        case _:
            return command(argv)
    return 0


def guide() -> str:
    import shutil
    from pathlib import Path
    text = (Path(__file__).parent / "guide.md").read_text(encoding="utf-8")
    if shutil.which("wingsuit"):
        return text
    program = Path(sys.executable).with_name("wingsuit.exe").as_posix()
    return f'{text}\n`wingsuit` is not on the PATH here. Write "{program}" in its place.\n'


def show() -> int:
    try:
        link.call({"app": "show"})
    except FileNotFoundError:
        start()
    return 0


def start(*args: str) -> None:
    """The app as a process of its own, that lives on when this command and its terminal are gone."""
    import subprocess
    from pathlib import Path
    python = Path(sys.executable).with_name("pythonw.exe")
    flags = 0x00000008 | 0x00000200 | 0x01000000  # detached, own group, outside the job of whoever runs this
    command_line = [str(python if python.exists() else sys.executable), "-I", "-m", "wingsuit.app", *args]
    # What Freehand tells the commands of one session must not reach the conversations that the app starts later.
    own = {k: v for k, v in os.environ.items() if not k.startswith("FREEHAND_") or k == "FREEHAND_HOME"}
    quiet: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
                             "cwd": Path.home(), "close_fds": True, "env": own}
    try:
        subprocess.Popen(command_line, creationflags=flags, **quiet)
    except OSError:  # a job that lets nothing out
        subprocess.Popen(command_line, creationflags=flags & ~0x01000000, **quiet)


def command(argv: list[str]) -> int:
    if argv[0] in FROM_STDIN and (argv[1:2] == ["-"] or (argv == ["do"] and not sys.stdin.isatty())):
        argv = [argv[0], sys.stdin.buffer.read().decode("utf-8").rstrip("\r\n"), *argv[2:]]
    session = os.environ.get("FREEHAND_SESSION", "")
    request = {"argv": argv, "session": session}
    try:
        try:
            reply = link.call(request)
        except FileNotFoundError:
            start("--quiet")
            reply = wait_for_app(request)
    except (OSError, EOFError) as exc:  # it may have done what was asked, so this must not read like a refusal
        print(f"Wingsuit closed or could not be reached while this ran ({exc or 'no answer'}), so it is not known what was "
              "done. Run `wingsuit look` before anything else.")
        return 1
    if picture := reply.get("picture"):
        print(hand_over(picture, session))
    print(reply["text"])
    return 0 if reply["ok"] else 1


def wait_for_app(request: dict[str, Any]) -> dict[str, Any]:
    end = time.monotonic() + START_S
    while True:
        time.sleep(0.1)
        try:
            return link.call(request)
        except FileNotFoundError:
            if time.monotonic() > end:
                return {"ok": False, "text": f"The Wingsuit app did not start in {START_S} seconds. "
                                             "Ask the person to start Wingsuit."}


def hand_over(picture: dict[str, Any], session: str) -> str:
    """Put the picture where the model sees it, and say where that is."""
    failed = ""
    from pathlib import Path
    if session:
        from wingsuit.transcript import add_picture
        try:
            add_picture(Path(session), picture["jpeg"], picture["caption"])
            return picture["caption"]
        except (OSError, ValueError, KeyError) as exc:
            failed = f"The picture could not be added to this conversation ({exc}). "
    import base64
    import tempfile
    path = Path(tempfile.gettempdir()) / f"wingsuit-{time.time_ns()}.jpg"
    path.write_bytes(base64.b64decode(picture["jpeg"]))
    return f"{failed}{picture['caption']} Open this image to see it: {path}"


if __name__ == "__main__":
    raise SystemExit(main())
