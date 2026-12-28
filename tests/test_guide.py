"""What the model is told that it can write, the engine must understand."""

from __future__ import annotations

import re

import pytest

from wingsuit import cli
from wingsuit.engine import PARSER, Refused, split, understand

GUIDE = cli.guide()
COMMANDS = next(a.choices for a in PARSER._actions if a.dest == "command")
BLOCKS = re.findall(r"<<'EOF'\n(.*?)\nEOF", GUIDE, re.DOTALL)
VALUES = {"TARGET": "4", "TEXT": '"words"', "FROM": "3", "TO": "5", "X,Y,W,H": "1,2,30,40", "X,Y": "10,20", "N": "3",
          "S": "2", "WINDOW": "Paint", "SECONDS": "2", "APP_OR_PATH_OR_URL": "Paint", "up|down|left|right": "up"}


def filled(form: str) -> str:
    """A form such as `scroll up|down [N] [--at TARGET]`, with everything in it given a value."""
    form = re.sub(r"[\[\]…]", "", form)
    for name, value in VALUES.items():
        form = re.sub(rf"(?<![\w,]){re.escape(name)}(?![\w,])", value, form)
    return " ".join(form.split())


FORMS = sorted({filled(f) for f in re.findall(r"`([a-z]+(?: [^`]+)?)`", GUIDE)
                if f.split()[0] in COMMANDS and "…" not in f})


@pytest.mark.parametrize("line", [line for block in BLOCKS for line in block.splitlines()])
def test_every_line_of_an_example_is_a_command(line):
    understand(split(line))


@pytest.mark.parametrize("form", [f for f in FORMS if f not in ("do", "type", "open", "key", "drag", "point", "write")])
def test_every_form_is_a_command(form):
    try:
        understand(split(form))
    except Refused as exc:
        # A command that is only mentioned, such as `circle`, has no arguments there.
        assert " " not in form and "required" in str(exc), f"{form}: {exc}"


def test_there_was_something_to_check():
    assert BLOCKS and len(FORMS) > 20
