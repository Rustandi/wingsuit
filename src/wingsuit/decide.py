"""What a "yes" of the person was given for, and whether that is still what would happen.

No text of the person is kept here: what was written and filled in is only compared, as salted digests.
"""

from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Iterable
from dataclasses import dataclass, field

from wingsuit.uia import Control

GOOD_S = 20  # after this the person may have forgotten what they agreed to
SALT = secrets.token_bytes(16)  # a new one each time, so a digest says nothing outside this process
FORM = {"field", "dropdown", "checkbox", "radio", "spinner", "tab", "item", "row", "tree item", "document", "button"}
PASSING = {"open", "closed", "partly open"}  # a list closes when the person goes to the question

Identity = tuple[tuple[int, ...], str, str]


def digest(*parts: object) -> str:
    return hashlib.blake2b(repr(parts).encode("utf-8", "surrogatepass"), key=SALT, digest_size=16).hexdigest()


def identity(c: Control | None) -> Identity | None:
    return (c.key, c.role, c.name) if c else None


def filled_in(controls: Iterable[Control]) -> str:
    """What is written, chosen and ticked. A clock, a progress bar or a video position is not part of it."""
    return digest(*((c.key, c.role, c.name, c.value, states) for c in controls if c.role in FORM and not c.password
                    if (states := tuple(s for s in c.states if s not in PASSING)) or c.value))


def steady(title: str) -> str:
    """A title without what comes and goes: `(3) Ana - Chat` and `● Ana - Chat` are `Ana - Chat`."""
    return re.sub(r"^(?:\s|[*●•]|\(\d+\+?\))+", "", title)


def same_field(old: Control | None, now: Control | None) -> bool:
    """Whether typing goes on in the same place. A spreadsheet puts an editor over the cell once one types."""
    if old is None or now is None or now.password != old.password:
        return False
    if old.key and now.key:
        return old.key == now.key or (now.role == "field" and old.role not in ("field", "document")
                                      and now.rect.holds(*old.rect.center))
    return identity(old) == identity(now)


@dataclass(frozen=True)
class Subject:
    """Everything an answer depends on, as it is at one moment."""
    owner: str = field(repr=False)  # the conversation
    seen: int  # the picture that X,Y targets refer to
    action: str  # a digest of the exact command and its text
    hwnd: int
    pid: int
    title: str  # a digest, as a title often names a person or a document
    targets: tuple[Identity | None, ...] = field(repr=False)
    form: str


@dataclass(frozen=True)
class Decision:
    subject: Subject
    at: float

    def broken(self, now: Subject, clock: float) -> str:
        """Why the answer does not count any more, or "" while it does."""
        was = self.subject
        if clock - self.at > GOOD_S:
            return f"The person's answer is more than {GOOD_S} seconds old."
        if (was.owner, was.seen, was.action) != (now.owner, now.seen, now.action):
            return "That is not what the person was asked about."
        if (was.hwnd, was.pid) != (now.hwnd, now.pid):
            return "It would go to another window than the one the person was asked about."
        if was.title != now.title:
            return "The window shows something else than when the person was asked."
        if was.targets != now.targets:
            return "It would go to another control than the one the person was asked about."
        if was.form != now.form:
            return "What is filled in or selected there has changed since the person was asked."
        return ""
