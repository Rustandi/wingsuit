"""What a yes was given for: comparing only."""

from __future__ import annotations

from dataclasses import replace

import pytest

from wingsuit.decide import GOOD_S, Decision, Subject, digest, filled_in, same_field, steady
from wingsuit.uia import Control
from wingsuit.win32 import Rect

ABOUT = Subject("a", 1, digest("click", "Send"), 7, 70, digest("Ana"), (((1,), "button", "Send"),), digest("form"))


PLACE = Rect(0, 0, 100, 20)


def control(role="field", name="To", key=(1,), rect=PLACE, **more):
    return Control(key, role, name, rect, 7, **more)


@pytest.mark.parametrize(("change", "why"), [
    ({"owner": "b"}, "not what"), ({"seen": 2}, "not what"), ({"action": digest("click", "Pay")}, "not what"),
    ({"hwnd": 8}, "another window"), ({"pid": 71}, "another window"), ({"title": digest("Budi")}, "something else"),
    ({"targets": (((2,), "button", "Send"),)}, "another control"), ({"targets": (None,)}, "another control"),
    ({"form": digest("other")}, "filled in")])
def test_a_yes_is_for_one_thing(change, why):
    yes = Decision(ABOUT, 100.0)
    assert not yes.broken(ABOUT, 100.0 + GOOD_S)
    assert why in yes.broken(replace(ABOUT, **change), 100.0)
    assert "old" in yes.broken(ABOUT, 100.1 + GOOD_S)


def test_nothing_the_person_wrote_is_kept():
    form = filled_in([control(value="Hush-value")])
    text = repr(Decision(replace(ABOUT, form=form, title=digest(steady("Hush-title")),
                                 targets=(((1,), "button", "Hush-name"),)), 1.0))
    assert "Hush" not in text


def test_what_counts_as_filled_in():
    base = [control(value="Ana"), control("checkbox", "Gift", (2,), states=("off",)),
            control("dropdown", "Size", (3,), value="Large", states=("closed",))]
    same = [*base[:2], replace(base[2], states=("open",)), control("progress", "Video", (4,), value="7"),
            control("text", "12:01", (5,)), control("field", "Password", (6,), password=True, value="x")]
    assert filled_in(base) == filled_in(same)
    for i, change in ((0, {"value": "Budi"}), (1, {"states": ("on",)}), (2, {"value": "Small"})):
        assert filled_in(base) != filled_in([replace(c, **change) if j == i else c for j, c in enumerate(base)])


@pytest.mark.parametrize(("title", "plain"), [("(3) Ana - Chat", "Ana - Chat"), ("● Ana - Chat", "Ana - Chat"),
                                              ("* (12+) Ana", "Ana"), ("Ana (3)", "Ana (3)"), ("(draft) Ana", "(draft) Ana")])
def test_a_count_in_front_of_a_title_does_not_matter(title, plain):
    assert steady(title) == plain


def test_the_same_field():
    cell, page = control("row", "B2", (1,)), control("document", "Page", (2,), Rect(0, 0, 900, 900))
    editor = control("field", "Editor", (3,), Rect(0, 0, 140, 24))
    assert same_field(cell, replace(cell, name="B2 changed"))
    assert same_field(cell, editor)  # a spreadsheet, while one types
    assert not same_field(cell, replace(editor, rect=Rect(300, 0, 140, 24)))
    assert not same_field(cell, replace(editor, password=True))
    assert not same_field(page, control("field", "Search", (4,), Rect(400, 440, 100, 20)))
    assert not same_field(control(), replace(control(), key=(9,)))
    assert not same_field(control(), None)
