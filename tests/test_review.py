"""What a review says: read from the screen, claimed by the model, or not known. All names are invented."""

from __future__ import annotations

import itertools

import pytest

from wingsuit import safety
from wingsuit.bar import Question
from wingsuit.review import Fact, Review, compose, conversation
from wingsuit.uia import Control
from wingsuit.win32 import Rect

IDS = itertools.count(1)
PLACE = Rect(0, 0, 100, 20)


def control(role, name, value="", states=(), **more):
    return Control((next(IDS),), role, name, PLACE, 7, value=value, states=states, **more)


def told(review):
    return {f.name: f.value for f in review.facts}


def unknown(review):
    return [f.name for f in review.facts if not f.known]


PARCEL = [control("field", "Recipient", "Rustandi"), control("dropdown", "Size", "Large", ("closed",)),
          control("checkbox", "Gift wrap", states=("on",)), control("button", "Send request")]


def test_a_parcel_is_told_as_it_is_filled_in():
    r = compose("send", 'Click "Send request"', "New parcel", PARCEL)
    assert (r.question, r.verb, r.check, r.editable) == ("Send this?", "Send", "", True)
    assert told(r) == {"Action": 'Click "Send request"', "Recipient": "Rustandi", "Size": "Large", "Gift wrap": "On"}
    assert not unknown(r)


@pytest.mark.parametrize("controls", [[], [control("field", "To")], [control("field", "Subject", "Hi")]])
def test_who_gets_it_is_never_guessed(controls):
    r = compose("send", "Click Send", "Mail", controls, claim="Send it to Ana")
    assert unknown(r) == ["Who gets it"]
    assert r.check
    assert "Ana" not in str(told(r))
    assert r.claim == "Send it to Ana"


def test_an_empty_recipient_is_not_filled_in_from_the_title():
    assert compose("send", "Click Send", "", [control("field", "To")], talk="Ana").check


@pytest.mark.parametrize(("title", "who"), [
    ("Ana - WhatsApp", "Ana"), ("(3) Ana - WhatsApp", "Ana"), ("WhatsApp", ""), ("Chat | Budi | Microsoft Teams", "Budi"),
    ("Inbox - Slack", ""), ("Ana - Editor", "")])
def test_a_chat_names_who_one_writes_to(title, who):
    assert conversation("editor.exe", title) == who


def test_paying_tells_the_amount_or_asks_to_check_it():
    r = compose("pay", "Click Pay", "Shop", [control("text", "Total"), control("text", "Rp 120.000")])
    assert (told(r)["Amount"], r.check) == ("Rp 120.000", "")
    r = compose("pay", "Click Pay", "Shop", [control("text", "Thank you")])
    assert unknown(r) == ["Amount"]
    assert r.check


def test_deleting_tells_what_is_selected():
    rows = [control("row", f"plan {i}.txt", states=("selected",)) for i in range(5)]
    assert told(compose("delete", "Click Delete", "Files", rows))["Selected"].endswith("and 2 more")
    assert unknown(compose("delete", "Click Delete", "Files", [])) == ["What it deletes"]


def test_secrets_are_not_shown():
    r = compose("pay", "Click Pay", "Shop", [
        control("field", "Card number", "4111 1111 1111 1234"), control("field", "CVC", "987"),
        control("field", "Favourite animal", "hush", password=True)])
    assert "Favourite animal" not in told(r)
    text = str(told(r))
    assert "1234" in text
    assert not any(secret in text for secret in ("4111", "987", "hush"))


def test_a_long_form_says_how_much_is_left_out():
    r = compose("submit", "Click Submit", "Form", [control("field", f"Field {i}", "x") for i in range(9)])
    assert r.more == 4


def test_nothing_of_it_shows_up_in_a_log():
    r = Review("send", "Click hush", "hush", (Fact("hush", "hush"),), claim="hush")
    assert "hush" not in repr(Question(r))
    assert "hush" not in str(r)
    assert "hush" not in repr(r.facts)
    assert "hush" not in r.spoken


@pytest.mark.parametrize(("label", "kind"), [("Send request", "send"), ("Kirim", "send"), ("Post", "publish"),
                                             ("Buy now", "pay"), ("Löschen", "delete"), ("删除", "delete"), ("OK", "other")])
def test_the_kind_goes_by_the_label(label, kind):
    assert safety.kind(label) == kind


# ---- from the engine -----------------------------------------------------------------------------------------------------------
@pytest.fixture
def mail(desk):
    w = desk.window("New message - Mail", "mail.exe")
    desk.add(w, "field", "To", value="ana@example.test")
    desk.add(w, "button", "Send")
    return w


def test_the_card_is_read_from_the_window(rig, desk, mail):
    assert rig("click", "Send").ok
    r = rig.stage.reviews[-1]
    assert (r.kind, r.where) == ("send", "New message - Mail")
    assert told(r)["To"] == "ana@example.test"


def test_an_ok_that_deletes_is_asked_about_as_that(rig, desk):
    w = desk.window("Files", "files.exe")
    desk.add(w, "text", "This permanently deletes 3 files.")
    desk.add(w, "button", "OK")
    rig("look")
    assert rig("click", "OK").ok
    r = rig.stage.reviews[-1]
    assert r.question == "Delete this?"
    assert told(r)["The dialog says"] == "This permanently deletes 3 files."


def test_a_point_that_nothing_is_known_about(rig, desk, mail):
    rig("look", "--picture")
    assert rig("click", "600,500", "--confirm", "Send the message").ok
    r = rig.stage.reviews[-1]
    assert unknown(r) == ["What is there"]
    assert told(r)["To"] == "ana@example.test"  # the model says that it sends, so this matters
    desk.controls[mail.hwnd][0].value = ""
    rig("look", "--picture")
    assert rig("click", "600,500", "--confirm", "Send the message").ok
    assert unknown(rig.stage.reviews[-1]) == ["What is there", "Who gets it"]
    assert rig.stage.reviews[-1].check
    assert r.claim == "Send the message"


def test_editing_first_does_nothing_and_says_so(rig, desk, mail):
    rig.stage.answers = ["edit"]
    reply = rig("click", "Send")
    assert reply.reason == "taken_over"
    assert "chose to edit" in reply.text
    assert not desk.did("click")
    assert rig.engine.handoff.held
