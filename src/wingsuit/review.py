"""What the person is shown before something that sends, pays or deletes.

Facts come from the controls as they are on the screen now. What the model says about it is kept apart, as a claim. What
cannot be read is said to be unreadable, and never guessed. Nothing here shows up in a log: the texts are left out of repr.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from wingsuit import safety
from wingsuit.decide import steady
from wingsuit.uia import Control, shorten

SHOWN = 5  # filled-in fields, besides what matters most
UNREAD = "Not readable"
QUESTIONS = {"send": "Send this?", "submit": "Submit this?", "publish": "Publish this?", "pay": "Pay for this?",
             "delete": "Delete this?"}
VERBS = {"send": "Send", "submit": "Submit", "publish": "Publish", "pay": "Pay", "delete": "Delete"}
_TO = re.compile(r"(?:(?:to|an|para|à|kepada|aan|кому|إلى)(?: recipients?)?|.*\b(?:recipients?|empfänger|destinat\w+|"
                 r"penerima|ontvanger|получатель)\b.*|收件人|宛先|받는 ?사람)", re.IGNORECASE)
_TOTAL = re.compile(r"\b(?:total|amount|gesamt\w*|summe|jumlah|montant|importe|totale|totaal|итого)\b|合計|总计|합계", re.IGNORECASE)
_SECRET = re.compile(r"\b(?:cvc|cvv|pin|passcode|password|secret|token|otp)\b|one.time code|security code", re.IGNORECASE)
_LONG_NUMBER = re.compile(r"(?:\d[ -]?){8,}(\d{4})\b")
_ADDRESS = re.compile(r"(?:[a-z][a-z0-9+.-]*://)?[\w-]+(?:\.[\w-]+)+(?::\d+)?(?:[/?#]\S*)?", re.IGNORECASE)
_BROWSERS = re.compile(r"\b(?:chrome|chromium|edge|firefox|brave|opera|vivaldi)\b", re.IGNORECASE)
_NOBODY = re.compile(r"(?:chats?|calls?|calendar|activity|home|inbox|messages|direct messages|new tab|friends)", re.IGNORECASE)


@dataclass(frozen=True)
class Fact:
    name: str = field(repr=False)
    value: str = field(repr=False)
    known: bool = True


@dataclass(frozen=True)
class Review:
    kind: str
    action: str = field(repr=False)  # exactly what a yes allows
    where: str = field(default="", repr=False)
    facts: tuple[Fact, ...] = field(default=(), repr=False)
    more: int = 0  # filled-in fields that are not among them
    claim: str = field(default="", repr=False)  # the model's own words, which nobody has checked
    check: str = ""  # what the person has to look at themselves, as it could not be read
    editable: bool = False

    @property
    def question(self) -> str:
        return QUESTIONS.get(self.kind, f"{self.action}?")

    @property
    def verb(self) -> str:
        return VERBS.get(self.kind, "Go ahead")

    @property
    def spoken(self) -> str:
        """Without names and values: others may be listening."""
        return f"{QUESTIONS.get(self.kind, 'May it go ahead?')} The details are in the bar."


def conversation(exe: str, title: str) -> str:
    """Who a chat app says one is writing to, from its title. "" when that names only the app."""
    if not safety.is_chat(exe, title):
        return ""
    parts = [p.strip() for p in re.split(r"\s+[-–—|]\s+", steady(title))]
    return " - ".join(p for p in parts if p and not safety.is_chat("", p) and not _BROWSERS.search(p)
                      and not _NOBODY.fullmatch(p))


def _value(c: Control) -> str:
    if _SECRET.search(c.name):
        return "Hidden"
    return shorten(_LONG_NUMBER.sub(r"•••• \1", c.value), 80)


def _total(controls: list[Control]) -> str:
    texts = [c.name for c in controls if c.role == "text" and c.name.strip()]
    for i, text in enumerate(texts):
        if _TOTAL.search(text):
            if re.search(r"\d", text):
                return shorten(text, 80)
            if i + 1 < len(texts) and re.search(r"\d", texts[i + 1]):
                return shorten(texts[i + 1], 80)
    return ""


def _filled(c: Control) -> str:
    """What is chosen or written there, or "" when that says nothing."""
    if c.role in ("field", "dropdown", "spinner"):
        return _value(c) if c.value.strip() else ""
    if c.role == "checkbox":
        return next((s.capitalize() for s in c.states if s in ("on", "off", "partly on")), "")
    return "Chosen" if c.role == "radio" and {"on", "selected"} & set(c.states) else ""


def compose(kind: str, action: str, where: str, controls: Iterable[Control], claim: str = "", message: str = "",
            dialog: str = "", talk: str = "", unread: bool = False) -> Review:
    """*message*: what would be sent, when that is known. *dialog*: the text beside a button that only says OK.
    *talk*: from conversation(). *unread*: nothing tells what the click would land on."""
    found = [c for c in controls if not c.password]
    facts, used, check = [Fact("Action", action)], set(), ""
    if unread:
        facts.append(Fact("What is there", UNREAD, False))
    if kind == "send" or safety.kind(claim) == "send":
        to = [c for c in found if c.role in ("field", "dropdown") and _TO.fullmatch(c.name.strip(" :*"))]
        filled = [c for c in to if c.value.strip()]
        used |= {id(c) for c in to}
        if filled:
            facts += [Fact(shorten(c.name.strip(" :*"), 40), _value(c)) for c in filled[:3]]
        elif talk and not to:
            facts.append(Fact("Conversation", shorten(talk, 80)))
        else:
            facts.append(Fact("Who gets it", UNREAD, False))
            check = "I have checked who gets it"
    if kind == "pay":
        total = _total(found)
        facts.append(Fact("Amount", total or UNREAD, bool(total)))
        check = check or ("" if total else "I have checked the amount")
    if message.strip():
        facts.append(Fact("Message", shorten(message, 400)))
    if dialog:
        facts.append(Fact("The dialog says", shorten(dialog, 200)))
    if kind == "delete":
        chosen = [c.name for c in found if c.role in ("item", "row") and "selected" in c.states and c.name]
        if chosen:
            left = f" and {len(chosen) - 3} more" if len(chosen) > 3 else ""
            facts.append(Fact("Selected", ", ".join(shorten(n, 60) for n in chosen[:3]) + left))
        elif not dialog:
            facts.append(Fact("What it deletes", UNREAD, False))
    site = next((h for c in found if c.role == "document" and c.value.startswith(("http://", "https://"))
                 and (h := urlsplit(c.value).hostname)), "")
    if site:
        facts.append(Fact("Site", shorten(site, 80)))
    rest = [Fact(shorten(c.name, 40) or f"A {c.role} without a name", value) for c in found
            if id(c) not in used and (value := _filled(c)) and shorten(c.value, 400) != shorten(message or "\0", 400)
            and not (site and c.role == "field" and _ADDRESS.fullmatch(c.value.strip()))]
    return Review(kind, action, where, (*facts, *rest[:SHOWN]), max(0, len(rest) - SHOWN), shorten(claim, 200), check,
                  editable=bool(rest or used or message.strip()))
