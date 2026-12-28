import os
import re
from pathlib import Path

import pytest

from wingsuit import engine, inputs, notes

BUILT_IN = sorted(notes.BUILT_IN.glob("*.md"))


def write(folder: Path, name: str, text: str | bytes) -> None:
    """Also moves the folder's time on: two writes can fall within one tick of the file system's clock."""
    path = folder / name
    path.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
    later = folder.stat().st_mtime_ns + 1_000_000
    os.utime(folder, ns=(later, later))


@pytest.mark.parametrize("path", BUILT_IN, ids=lambda p: p.stem)
def test_every_built_in_note_is_read_and_fits(path: Path) -> None:
    note = notes._read(path)
    assert note and len(note.text) <= notes.LIMIT


@pytest.mark.parametrize("path", BUILT_IN, ids=lambda p: p.stem)
def test_no_built_in_note_speaks_of_secrets_or_of_skipping_the_question(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    forbidden = r"passw|passcode|\bpin\b|without asking|no need to ask|do not ask|don.t ask"
    assert not re.search(forbidden, text, re.IGNORECASE)


def test_every_key_in_a_resolve_note_is_one_that_wingsuit_can_press() -> None:
    named = re.findall(r"\b(?:(?:ctrl|shift|alt)\+)+[^\s,;`)]+", notes.about("Resolve.exe", ""))
    assert named
    for chord in named:
        assert inputs.parse_chord(chord), chord


@pytest.mark.parametrize("path", BUILT_IN, ids=lambda p: p.stem)
def test_every_command_in_a_built_in_note_is_one_that_wingsuit_accepts_from_bash(path: Path) -> None:
    for command in re.findall(r"`([^`]+)`", path.read_text(encoding="utf-8")):
        if command.split()[0] in ("blender", "code"):
            continue  # other programs
        args = engine.PARSER.parse_args(engine.split(command))
        for chord in getattr(args, "keys", []):
            assert inputs.parse_chord(chord), command
        assert not re.search(r"(?<!\S)/", command), f"Git Bash turns this into a folder: {command}"
        assert "\\" not in command or re.search(r"'[^']*\\[^']*'", command), f"bash eats the backslash: {command}"


def test_resolve_is_told_which_delete_closes_the_gap() -> None:
    text = notes.about("Resolve.exe", "Untitled Project")
    assert "backspace leaves a gap; delete ripples" in text


def test_a_program_without_notes_gets_nothing() -> None:
    assert notes.about("teapot.exe", "Gmail ideas") == ""


def test_a_web_app_is_found_by_its_title_in_a_browser_before_the_browser_itself() -> None:
    text = notes.about("chrome.exe", "Inbox (2) - Gmail - Google Chrome")
    assert text.startswith("Gmail.") and "Chrome or Edge." in text


def test_a_document_named_like_a_web_app_does_not_bring_its_keys() -> None:
    assert "Gmail." not in notes.about("WINWORD.EXE", "Gmail move.docx - Word")
    assert "Gmail." not in notes.about("chrome.exe", "Gmailing for beginners - Google Chrome")


@pytest.mark.parametrize("title", ["Account of jane@gmail.com", "gmail.com - Search", "Help for mail.gmail.example"])
def test_a_web_apps_name_inside_an_address_does_not_count(title: str) -> None:
    assert "Gmail." not in notes.about("chrome.exe", f"{title} - Google Chrome")


def test_the_address_in_a_mail_title_does_not_bring_the_other_mail_apps_keys() -> None:
    text = notes.about("chrome.exe", "Inbox - jane@outlook.com - Gmail - Google Chrome")
    assert text.startswith("Gmail.") and "Outlook." not in text


def test_keys_that_mean_something_else_on_the_color_page_are_said_to_be_for_the_edit_page() -> None:
    text = notes.about("Resolve.exe", "")
    line = next(line for line in text.splitlines() if "ctrl+d duration" in line)
    assert line.startswith("Edit page:") and "on Color" in line


@pytest.mark.parametrize("web", ["Gmail", "Outlook"])
@pytest.mark.parametrize("browser", ["chrome.exe", "msedge.exe"])
def test_a_web_app_and_its_browser_fit_together(web: str, browser: str) -> None:
    text = notes.about(browser, f"Mail - {web}")
    assert text.startswith(f"{web}.") and "Chrome or Edge." in text and len(text) <= notes.LIMIT


def test_the_persons_own_note_comes_first(tmp_path: Path) -> None:
    write(tmp_path, "mine.md", "for: notepad.exe, word.exe\nKeep lines short.")
    write(tmp_path, "edit.md", "for: resolve.exe\nOur timelines start at zero.")
    assert notes.about("Notepad.exe", "", tmp_path) == "Keep lines short."
    text = notes.about("Resolve.exe", "", tmp_path)
    assert text.startswith("Our timelines start at zero.\n\nDaVinci Resolve.")


def test_a_note_with_the_same_file_name_takes_the_place_of_the_built_in_one(tmp_path: Path) -> None:
    write(tmp_path, "Resolve.md", "\ufefffor: resolve.exe\r\nOur own keys.\r\n")
    assert notes.about("Resolve.exe", "", tmp_path) == "Our own keys."


@pytest.mark.parametrize("damaged", [b"\xff\xfe\x00junk", b"", b"no first line\ntext", b"for:\ntext",
                                     b"for: resolve.exe\n", b"for: resolve.exe\n" + b"x" * notes.HUGE])
def test_a_damaged_or_huge_note_is_left_out_and_the_built_in_one_stays(tmp_path: Path, damaged: bytes) -> None:
    write(tmp_path, "resolve.md", damaged)
    assert notes.about("resolve.exe", "", tmp_path).startswith("DaVinci Resolve.")


def test_a_folder_in_place_of_a_note_and_a_missing_folder_are_no_error(tmp_path: Path) -> None:
    (tmp_path / "odd.md").mkdir()
    assert notes.about("teapot.exe", "", tmp_path) == ""
    assert notes.about("teapot.exe", "", tmp_path / "nowhere") == ""


def test_a_long_note_is_cut_at_the_end_of_a_line(tmp_path: Path) -> None:
    write(tmp_path, "long.md", "for: teapot.exe\n" + "pour slowly\n" * 400)
    text = notes.about("teapot.exe", "", tmp_path)
    assert len(text) <= notes.LIMIT and text.endswith("pour slowly")


def test_a_note_added_later_is_seen_and_an_unchanged_folder_is_not_read_again(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert notes.about("teapot.exe", "", tmp_path) == ""
    write(tmp_path, "tea.md", "for: teapot.exe\nWarm it first.")
    assert notes.about("teapot.exe", "", tmp_path) == "Warm it first."
    monkeypatch.setattr(notes, "_read", lambda path: pytest.fail(f"read {path} again"))
    assert notes.about("teapot.exe", "", tmp_path) == "Warm it first."
