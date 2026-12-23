"""Makes Wingsuit known: to every Freehand conversation, as a skill, and to Windows, in the Start menu."""

from __future__ import annotations

import contextlib
import os
import sys
from pathlib import Path

from wingsuit import cli, config
from wingsuit.freehand import Freehand

ABOUT = ("Sees and uses the apps on this Windows PC while the person watches. It reads windows, clicks, types, opens "
         "programs, and points at things or draws on the screen. Use it for a task in a desktop app or in the person's "
         "own browser, and when they ask where something is or how to do it.")


def skill() -> Path:
    return Freehand.home() / "skills" / "wingsuit" / "SKILL.md"


def shortcut() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Wingsuit.lnk"


def add() -> str:
    path, link = skill(), shortcut()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\nname: wingsuit\ndescription: {ABOUT}\n---\n\n{cli.guide()}", encoding="utf-8", newline="\n")
    link.parent.mkdir(parents=True, exist_ok=True)
    from comtypes.client import CreateObject
    made = CreateObject("WScript.Shell", dynamic=True).CreateShortcut(str(link))
    made.TargetPath = str(Path(sys.executable).with_name("pythonw.exe"))
    made.Arguments = "-I -m wingsuit.app"
    made.WorkingDirectory = str(Path.home())
    made.IconLocation = str(Path(__file__).with_name("wingsuit.ico"))
    made.Save()
    return (f"New Freehand conversations can use Wingsuit now ({path}).\n"
            "Wingsuit is in the Start menu. `wingsuit setup --remove` undoes both.")


def remove() -> str:
    skill().unlink(missing_ok=True)
    with contextlib.suppress(OSError):  # it is gone already, or somebody keeps files of their own in it
        skill().parent.rmdir()
    shortcut().unlink(missing_ok=True)
    return f"Wingsuit is no longer in Freehand's skills or the Start menu. Your settings are still in {config.home()}."
