"""What is worth knowing about the program in front: the keys, fields and scripts that beat hunting through pictures.

A note is a Markdown file whose first line says what it is for, such as `for: resolve.exe, Gmail`. A name ending in
.exe is a program. Any other name is a web app, found by its whole words in the title of a browser window only, so that
a document called "Gmail ideas" does not bring mail keys into a word processor. A name inside an address does not
count: a title with jane@outlook.com in it is not Outlook. The person's own notes have the same form; one with the file
name of a built-in note takes its place.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PureWindowsPath

BUILT_IN = Path(__file__).parent / "notes"
LIMIT = 1800  # characters that reach the model, which reads them on top of everything else
HUGE = 16_384  # bytes: a larger file is not a note
BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}


@dataclass(frozen=True)
class Note:
    file: str
    names: tuple[str, ...]
    text: str

    def for_program(self, exe: str) -> bool:
        return exe.endswith(".exe") and exe in self.names

    def for_page(self, title: str) -> bool:
        return any(re.search(rf"(?<![\w@.]){re.escape(name)}(?![\w@]|\.\w)", title) for name in self.names
                   if not name.endswith(".exe"))


def parse(file: str, text: str) -> Note | None:
    """None for what is not a note: no `for:` line first, nothing named there, or nothing said after it."""
    first, _, body = text.partition("\n")
    label, _, listed = first.partition(":")
    names = tuple(name.strip().casefold() for name in listed.split(",") if name.strip())
    body = body.strip()
    return Note(file, names, body) if label.strip().casefold() == "for" and names and body and "\0" not in body else None


def _read(path: Path) -> Note | None:
    try:
        with path.open("rb") as file:
            raw = file.read(HUGE + 1)
        if len(raw) > HUGE:
            return None
        return parse(path.name.casefold(), raw.decode("utf-8-sig").replace("\r\n", "\n"))
    except (OSError, ValueError):
        return None  # a note is a help: one that cannot be read is left out, and nothing else stops


@lru_cache(maxsize=4)
def _notes(folder: Path, changed: int) -> tuple[Note, ...]:
    """Every note in *folder*. *changed* is only there to read it again once the folder has changed."""
    try:
        paths = sorted(folder.glob("*.md"))
    except OSError:
        return ()
    return tuple(note for path in paths if (note := _read(path)))


def _changed(folder: Path) -> int:
    """When a file was last added, removed or renamed there. Windows does not count writing into one that is there,
    so such an edit shows after a restart unless the editor saves by replacing the file, as many do."""
    try:
        return folder.stat().st_mtime_ns
    except OSError:
        return 0


def _fitted(texts: list[str]) -> str:
    """As many whole notes as fit, in order. A first one that is too long by itself is cut at the end of a line."""
    if not texts:
        return ""
    out = texts[0]
    if len(out) > LIMIT:
        cut = out[:LIMIT + 1]
        return cut[:cut.rfind("\n")].rstrip() if "\n" in cut else out[:LIMIT]
    for text in texts[1:]:
        if len(out) + 2 + len(text) <= LIMIT:
            out += "\n\n" + text
    return out


def about(exe: str, title: str, folder: Path | None = None) -> str:
    """The notes for the program *exe* with *title* in front, "" when there are none; at most LIMIT characters.

    The person's notes in *folder* come before the built-in ones, and in a browser a web app's before the browser's.
    """
    exe, title = PureWindowsPath(exe).name.casefold(), title.casefold()
    own = _notes(folder, _changed(folder)) if folder else ()
    replaced = {note.file for note in own}
    built_in = tuple(note for note in _notes(BUILT_IN, 0) if note.file not in replaced)
    found: list[str] = []
    for notes in (own, built_in):
        pages = [note for note in notes if exe in BROWSERS and note.for_page(title)]
        found += [note.text for note in pages + [n for n in notes if n.for_program(exe) and n not in pages]]
    return _fitted(found)
