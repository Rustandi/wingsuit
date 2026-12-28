"""What is typed or said in the bar becomes a command only when there is no doubt about it."""

from __future__ import annotations

import pytest

from wingsuit import engine
from wingsuit.instant import Instant, plan


def key(chord: str, times: int = 1) -> tuple[str, ...]:
    return ("key", chord, "--times", str(times)) if times > 1 else ("key", chord)


def scroll(way: str, amount: int) -> tuple[str, ...]:
    return ("scroll", way, str(amount))


def click(name: str) -> tuple[str, ...]:
    return ("click", name)


ANYWHERE = [
    ("scroll down", scroll("down", 5)),
    ("Scroll down.", scroll("down", 5)),
    ("please scroll up", scroll("up", 5)),
    ("can you scroll down?", scroll("down", 5)),
    ("scroll left", scroll("left", 5)),
    ("scroll right please", scroll("right", 5)),
    ("scroll down a little", scroll("down", 2)),
    ("scroll up a bit", scroll("up", 2)),
    ("scroll a little down", scroll("down", 2)),
    ("scroll down a page", scroll("down", 8)),
    ("scroll the page down", scroll("down", 5)),
    ("scroll up two pages", scroll("up", 16)),
    ("page down", scroll("down", 8)),
    ("Page up", scroll("up", 8)),
    ("scroll down twice", scroll("down", 10)),
    ("scroll down three times", scroll("down", 15)),
    ("scroll to the top", scroll("up", 100)),
    ("scroll to the bottom of the page", scroll("down", 100)),
    ("go to top", scroll("up", 100)),
    ("Go to the bottom.", scroll("down", 100)),
    ("scroll all the way down", scroll("down", 100)),
    ("gulir ke bawah", scroll("down", 5)),
    ("gulir ke atas", scroll("up", 5)),
    ("tolong gulir ke kiri", scroll("left", 5)),
    ("gulir ke kanan sedikit", scroll("right", 2)),
    ("gulir sedikit ke bawah", scroll("down", 2)),
    ("gulir bawah dong", scroll("down", 5)),
    ("gulir ke paling atas", scroll("up", 100)),
    ("scroll ke bawah", scroll("down", 5)),
    ("press ctrl s", key("ctrl+s")),
    ("Press Ctrl+S.", key("ctrl+s")),
    ("press control shift t", key("ctrl+shift+t")),
    ("press ctrl-f", key("ctrl+f")),
    ("press control plus s", key("ctrl+s")),
    ("hit enter", key("enter")),
    ("press escape twice", key("esc", 2)),
    ("press tab 3 times", key("tab", 3)),
    ("press the escape key", key("esc")),
    ("press f5", key("f5")),
    ("press page down", key("pagedown")),
    ("press the down arrow", key("down")),
    ("press arrow up five times", key("up", 5)),
    ("press shift enter", key("shift+enter")),
    ("press windows d", key("win+d")),
    ("press the home key", key("home")),
    ("tekan ctrl s", key("ctrl+s")),
    ("tekan enter", key("enter")),
    ("tekan tab dua kali", key("tab", 2)),
    ("undo", key("ctrl+z")),
    ("Undo, please", key("ctrl+z")),
    ("redo", key("ctrl+y")),
    ("copy", key("ctrl+c")),
    ("paste", key("ctrl+v")),
    ("cut", key("ctrl+x")),
    ("select all", key("ctrl+a")),
    ("save", key("ctrl+s")),
    ("save the file", key("ctrl+s")),
    ("urungkan", key("ctrl+z")),
    ("salin", key("ctrl+c")),
    ("tempel", key("ctrl+v")),
    ("potong", key("ctrl+x")),
    ("pilih semua", key("ctrl+a")),
    ("simpan", key("ctrl+s")),
    ("click Save", click("Save")),
    ("Click save.", click("save")),
    ("click on Settings", click("Settings")),
    ("press the Export button", click("Export")),
    ("press Save", click("Save")),
    ("choose Dark", click("Dark")),
    ("choose Portrait", click("Portrait")),
    ("tick Gift wrap", click("Gift wrap")),
    ("tick the Remember me checkbox", click("Remember me")),
    ("tick the Word wrap checkbox", click("Word wrap")),
    ("open the File menu", click("File")),
    ("open the History tab", click("History")),
    ("click the Next button", click("Next")),
    ("click OK", click("OK")),
    ("click No thanks", click("No thanks")),
    ('click "Terms and Conditions"', click("Terms and Conditions")),
    ("press the Home button", click("Home")),
    ("could you click Save As?", click("Save As")),
    ("could you click Properties?", click("Properties")),
    ("klik Simpan", click("Simpan")),
    ("klik tombol Ekspor", click("Ekspor")),
    ("tekan tombol Simpan", click("Simpan")),
    ("centang Ingat", click("Ingat")),
    ("buka menu Berkas", click("Berkas")),
    ("open Paint", ("open", "Paint")),
    ("Open Notepad.", ("open", "Notepad")),
    ("launch Visual Studio Code", ("open", "Visual Studio Code")),
    ("start the Calculator app", ("open", "Calculator")),
    ("open the calculator app", ("open", "calculator")),
    ("open settings", ("open", "settings")),
    ("buka Paint", ("open", "Paint")),
    ("jalankan aplikasi Kalkulator", ("open", "Kalkulator")),
    ("open example.com", ("open", "https://example.com")),
    ("Open Example.com.", ("open", "https://example.com")),
    ("go to www.example.org/docs", ("open", "https://www.example.org/docs")),
    ("open https://example.com/a?b=1", ("open", "https://example.com/a?b=1")),
    ("open http://localhost:3000", ("open", "http://localhost:3000")),
    ("buka example.co.id", ("open", "https://example.co.id")),
    ("switch to Notepad", ("focus", "Notepad")),
    ("Switch to the Notepad window", ("focus", "Notepad")),
    ("go to Paint", ("focus", "Paint")),
    ("switch back to Chrome", ("focus", "Chrome")),
    ("pindah ke Notepad", ("focus", "Notepad")),
    ("beralih ke jendela Paint", ("focus", "Paint")),
    ('type "hello there"', ("type", "hello there")),
    ("Type 'Hello, World.'", ("type", "Hello, World.")),
    ("type “send it and delete all”", ("type", "send it and delete all")),
    ('please type "x" please', ("type", "x")),
    ('ketik "halo semua"', ("type", "halo semua")),
]

IN_A_BROWSER = [
    ("back", key("alt+left")),
    ("go back", key("alt+left")),
    ("kembali", key("alt+left")),
    ("go forward", key("alt+right")),
    ("reload", key("f5")),
    ("refresh the page", key("f5")),
    ("muat ulang", key("f5")),
    ("new tab", key("ctrl+t")),
    ("open a new tab", key("ctrl+t")),
    ("buka tab baru", key("ctrl+t")),
    ("close tab", key("ctrl+w")),
    ("close this tab", key("ctrl+w")),
    ("tutup tab", key("ctrl+w")),
    ("reopen closed tab", key("ctrl+shift+t")),
    ("next tab", key("ctrl+tab")),
    ("switch to the previous tab", key("ctrl+shift+tab")),
    ("tab berikutnya", key("ctrl+tab")),
    ("zoom in", key("ctrl+plus")),
    ("zoom out", key("ctrl+minus")),
    ("reset zoom", key("ctrl+0")),
    ("perbesar", key("ctrl+plus")),
    ("find in page", key("ctrl+f")),
    ("cari di halaman", key("ctrl+f")),
    ("press ctrl w", key("ctrl+w")),
]

FOR_THE_MODEL = [
    "", "   ", ".", "hello", "what is on my screen", "what's this?", "scroll down?", "did you scroll down?",
    "click Save?", "scroll", "scroll down and click Save", "scroll down then stop", "scroll until you see the price",
    "scroll to the comments", "scroll down 3 lines", "scroll down a lot of the way until the end",
    "if there is a popup, close it", "click it", "click that", "click here", "click this one", "click",
    "click the blue button", "click the first link", "click on the second one", "click 5", "click 100,200",
    "click Save and close", "click Save then Exit", "click all", "click every checkbox", "click Save or Cancel",
    "click Send", "press Send", "click the Submit button", "click Pay now", "click Buy Now", "click Delete",
    "click Remove all", "click Don't Save", "click Close", "click Install", "click Sign in", "click Log in",
    "click Accept", "click I agree", "click Allow", "click Confirm", "click Unsubscribe", "click Empty Recycle Bin",
    "click Yes, delete", "click Permanently delete", "click Format", "click the button", "double click Save",
    "right click the file", "click --confirm", "click -x", "click Save --confirm yes", "click the link in the email",
    "click Save in the dialog", "tick all the boxes", "klik itu", "klik Kirim", "klik Hapus", "klik tombol Bayar",
    "klik Simpan lalu tutup", "klik Masuk", "tekan hapus", "open it", "open that", "open this", "open the file",
    "open my documents", "open report.pdf", "open C:\\tools\\run.exe", "open \\\\server\\share\\x.exe",
    "open a new Notepad window", "open the last email", "open Paint and draw a cat", "open the installer",
    "open setup", "open example dot com", "open example.com/logout", "open https://shop.example.com/checkout",
    "open https://user@example.com", "open example.com and sign in", "start recording", "start the server",
    "start the engine", "start work", "start presentation", "start Calculator", "jalankan mesin",
    "start over", "start a new document", "buka itu", "buka berkas", "switch to it", "switch to dark mode",
    "switch to the other window", "switch to tab 2", "go to the next page", "go to line 40", "go to settings",
    "go to the sidebar", "go to sleep", "go back to the inbox", "find the price", "find Save", "search for cats",
    "type hello", "type my password", "type a reply to Ana", 'type "hello" and press enter', 'type "-rf"',
    'type "--confirm"', 'type ""', 'type "a" "b"', "type \"one\ntwo\"", "press delete", "press shift delete",
    "press ctrl enter", "press alt f4", "press alt s", "press ctrl w", "press ctrl q", "press ctrl d",
    "press win l", "press win r", "press ctrl alt delete", "press the any key", "press control", "press insert",
    "press home", "press end", "press ctrl a delete", "press ctrl s to save", "press enter 100 times",
    "press ctrl banana", "press enter to send", "click Save twice", "tekan alt f4", "press ctrl ctrl s",
    "save as report", "save and exit", "copy the second paragraph", "paste it into the form", "cut the video",
    "delete", "send", "send it", "close", "close the window", "quit", "undo the last three changes",
    "select the word hello", "close all tabs", "zoom in on the chart", "ulangi semua", "kirim pesan ke Ana",
    "click Run", "click Reboot", "press the power button", "open notes.app", "open the browser", "click Turn on",
    "tolong buatkan email", "check my mail", "pick up the phone", "do it", "yes", "stop",
]

BROWSER_ONLY = ["back", "go back", "forward", "go forward", "reload", "new tab", "close tab", "reopen tab",
                "next tab", "previous tab", "zoom in", "zoom out", "reset zoom", "find in page"]


@pytest.mark.parametrize(("words", "argv"), ANYWHERE)
def test_a_phrase_without_doubt_is_the_command_it_says(words, argv):
    found = plan(words)
    assert (found.argv if found else None) == argv


@pytest.mark.parametrize(("words", "argv"), IN_A_BROWSER)
def test_in_a_browser_the_tab_and_page_shortcuts_work(words, argv):
    assert plan(words, browser=True).argv == argv


@pytest.mark.parametrize("words", FOR_THE_MODEL)
def test_whatever_leaves_doubt_goes_to_the_model(words):
    assert plan(words) is None


@pytest.mark.parametrize("words", [w for w in FOR_THE_MODEL if w != "press ctrl w"])
def test_a_browser_in_front_does_not_make_a_doubtful_phrase_certain(words):
    assert plan(words, browser=True) is None


@pytest.mark.parametrize("words", BROWSER_ONLY)
def test_outside_a_browser_its_shortcuts_go_to_the_model(words):
    assert plan(words) is None


def test_there_are_enough_phrases_and_most_of_them_are_for_the_model():
    matched = len([1 for _, argv in ANYWHERE if argv]) + len(IN_A_BROWSER)
    refused = len(FOR_THE_MODEL) + len(BROWSER_ONLY) + len([1 for _, argv in ANYWHERE if not argv])
    assert matched + refused >= 150 and refused > matched


def parsed(argv: tuple[str, ...]) -> dict:
    return vars(engine.PARSER.parse_args(list(argv)))


def test_every_command_parses_to_what_was_meant():
    for words, argv in [*ANYWHERE, *IN_A_BROWSER]:
        if argv is None:
            continue
        a = parsed(plan(words, browser=True).argv)
        assert a["command"] == argv[0], words
        assert not a.get("confirm") and not a.get("double") and not a.get("enter") and not a.get("into"), words
        if argv[0] == "click":
            assert a["target"] == [argv[1]], words
        elif argv[0] in ("open", "focus"):
            assert a["name"] == [argv[1]] and not a.get("new"), words
        elif argv[0] == "type":
            assert a["text"] == [argv[1]], words
        elif argv[0] == "key":
            assert a["keys"] == [argv[1]] and a["times"] == (int(argv[3]) if len(argv) > 2 else 1), words
        else:
            assert (a["direction"], a["amount"], a["at"]) == (argv[1], int(argv[2]), ""), words


@pytest.mark.parametrize("name", ["--confirm", "-h", "--confirm=yes", "--", "-5", "--double"])
def test_nothing_that_looks_like_an_option_gets_into_a_command(name):
    for phrase in (f"click {name}", f'click "{name}"', f'type "{name}"', f"open {name}", f"switch to {name}",
                   f"press {name}", f"scroll {name}"):
        found = plan(phrase, browser=True)
        assert found is None or not any(part.startswith("-") for part in found.argv), phrase


@pytest.mark.parametrize(("words", "said"), [
    ("scroll down", "Scrolled down."),
    ("scroll up a little", "Scrolled up a little."),
    ("page down", "Scrolled down about a page."),
    ("scroll to the top", "Scrolled up a long way."),
    ("press escape twice", "Pressed Escape 2 times."),
    ("press ctrl shift t", "Pressed Ctrl+Shift+T."),
    ("copy", "Pressed Ctrl+C to copy."),
    ("click Save", 'Clicked "Save".'),
    ("open example.com", "Opened example.com."),
    ("switch to Notepad", "Switched to Notepad."),
    ('type "hello there"', 'Typed "hello there".'),
])
def test_what_was_done_is_said_without_claiming_more(words, said):
    assert plan(words).said == said


@pytest.mark.parametrize("words", ["again", "Again.", "do it again", "once more", "ulangi", "sekali lagi"])
def test_again_is_the_last_one(words):
    last = plan("scroll down")
    assert plan(words, last=last) is last
    assert plan(words) is None


def test_again_does_not_repeat_a_browser_shortcut_somewhere_else():
    last = plan("close tab", browser=True)
    assert plan("again", browser=True, last=last) is last
    assert plan("again", last=last) is None


def test_again_does_not_close_more_than_one_tab_somewhere_else():
    last = plan("press ctrl w twice", browser=True)
    assert plan("again", browser=True, last=last) is last
    assert plan("again", last=last) is None


@pytest.mark.parametrize("words", [
    "click Deleted", "click Removes", "click Erasing", "click Emptying", "click Payments", "click Sends",
    "click Installs", "click Purge", "click Destroy", "click Signout", "click Logoff", 'click "Do not save"',
    'click "Never save"', "klik Hapuskan", "klik Pembayaran",
])
def test_another_form_of_a_grave_word_is_just_as_grave(words):
    assert plan(words, browser=True) is None


@pytest.mark.parametrize("words", ["press alt shift f4", "press ctrl shift f4", "press win f4"])
def test_f4_with_anything_held_goes_to_the_model(words):
    assert plan(words, browser=True) is None


@pytest.mark.parametrize("words", ["scroll up to the bottom", "go down to the top"])
def test_a_scroll_that_contradicts_itself_goes_to_the_model(words):
    assert plan(words) is None


@pytest.mark.parametrize("words", ["SCROLL R\u0130GHT", "scroll down TW\u0130CE", "scroll down tw\u0131ce"])
def test_a_letter_that_only_looks_the_same_without_case_is_no_crash(words):
    assert plan(words) is None


@pytest.mark.parametrize("words", ["click \u00b2\u00b2", 'click "\u00b9\u00b2"'])
def test_digits_that_the_engine_would_take_for_a_number_are_not_a_name(words):
    assert plan(words) is None


def test_an_address_that_says_in_one_word_what_it_does_is_read_as_two():
    assert plan("open example.com/?a=deleteAccount") is None


@pytest.mark.parametrize("words", ["copy", "salin", "Copy, please"])
def test_copying_in_a_terminal_could_end_what_runs_there(words):
    assert plan(words).argv == ("key", "ctrl+c")
    assert plan(words, terminal=True) is None
    assert plan("again", last=plan(words), terminal=True) is None and plan("paste", terminal=True)


@pytest.mark.parametrize("words", ["start now", "start windows", "open Microsoft", "open up Paint"])
def test_a_word_that_would_start_some_other_program_is_not_a_name(words):
    assert plan(words) is None


def test_an_instant_cannot_be_changed_afterwards():
    with pytest.raises(AttributeError):
        Instant(("key", "enter"), "Pressed Enter.").said = "Sent."
