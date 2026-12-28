"""What a person writes or says in the bar that needs no model: a small grammar, in English and Indonesian.

A match becomes one of Wingsuit's own commands, which the engine runs with the same checks as one a model wrote. Every
pattern has to fit the whole phrase, and whatever leaves any doubt is None, which means: give it to the model. A wrong
match acts without anybody's judgment, so a missed one costs far less.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from wingsuit import safety
from wingsuit.inputs import KEYS, MODIFIERS

LITTLE, SOME, PAGE, FAR = 2, 5, 8, 100  # wheel notches; a page is a guess, and 100 is the most that `scroll` turns


@dataclass(frozen=True)
class Instant:
    argv: tuple[str, ...]  # a command of engine.commands()
    # What was asked, in the past tense, for the person and for the model later. It is worded before anything runs, so
    # it holds only when the command went well, and the engine's reply knows better what was really found.
    said: str


def _table(text: str) -> re.Pattern[str]:
    return re.compile(rf"(?:{text})", re.IGNORECASE)


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


# ---- what surrounds a request --------------------------------------------------------------------------------------
_ASKING = _table(r"(?:(?:hey|hi|ok|okay)[ ,]+)?(?:wingsuit[ ,]+)?(?:(?:can|could|would|will) you )(?:please )?")
_BEFORE = _table(r"(?:(?:hey|hi|ok|okay)[ ,]+)?(?:wingsuit[ ,]+)?(?:(?:please|kindly|now|just|tolong|coba|mohon)[ ,]+)*")
# "thanks" only after a comma: without one it can be the end of a button's name, as in "No thanks".
_AFTER = _table(r"(?:(?:[ ,]+(?:please|for me|dong|ya|yuk|deh))|(?:, ?(?:thanks|thank you)))+$")

# ---- phrases that are one key press --------------------------------------------------------------------------------
# (phrases, key, what it is for)
_EDITS = (
    (r"undo|urungkan", "ctrl+z", "undo"),
    (r"redo", "ctrl+y", "redo"),
    (r"copy|salin", "ctrl+c", "copy"),
    (r"paste|tempel(?:kan)?", "ctrl+v", "paste"),
    (r"cut|potong", "ctrl+x", "cut"),
    (r"select all|pilih semua", "ctrl+a", "select all"),
    (r"save|save (?:the |this )?(?:file|document)|simpan", "ctrl+s", "save"),
)
_BROWSING = (
    (r"(?:go )?back|go back (?:a|one) page|kembali", "alt+left", "go back"),
    (r"go forward(?: (?:a|one) page)?|maju", "alt+right", "go forward"),
    (r"(?:reload|refresh)(?: (?:the |this )?page)?|muat ulang(?: halaman)?|segarkan(?: halaman)?", "f5", "reload"),
    (r"(?:open )?(?:a )?new tab|(?:buka )?tab baru", "ctrl+t", "open a new tab"),
    (r"close (?:the |this )?tab|tutup tab(?: ini)?", "ctrl+w", "close the tab"),
    (r"(?:reopen|restore)(?: the)?(?: closed| last)? tab|buka (?:kembali|lagi) tab", "ctrl+shift+t", "reopen a tab"),
    (r"(?:(?:go|switch) to (?:the )?)?next tab|tab (?:berikutnya|selanjutnya)", "ctrl+tab", "go to the next tab"),
    (r"(?:(?:go|switch) to (?:the )?)?previous tab|tab sebelumnya", "ctrl+shift+tab", "go to the previous tab"),
    (r"zoom in|perbesar", "ctrl+plus", "zoom in"),
    (r"zoom out|perkecil", "ctrl+minus", "zoom out"),
    (r"reset (?:the )?zoom|zoom reset|(?:reset|ukuran) zoom normal", "ctrl+0", "reset the zoom"),
    (r"find (?:in|on) (?:the |this )?page|(?:open )?find in page|cari di halaman(?: ini)?", "ctrl+f", "find in the page"),
)
_AGAIN = _table(r"again|do (?:it|that) again|once more|one more time|repeat(?: that)?|ulangi(?: lagi)?|sekali lagi|lagi")

# ---- scrolling -----------------------------------------------------------------------------------------------------
_WAYS = {"up": "up", "down": "down", "left": "left", "right": "right",
         "atas": "up", "naik": "up", "bawah": "down", "turun": "down", "kiri": "left", "kanan": "right"}
_WAY = rf"(?P<way>{'|'.join(_WAYS)})"
_HOW = (r"(?P<how>a little(?: bit)?|a bit|slightly|a (?:full |whole )?(?:page|screen)|one (?:page|screen)|"
        r"(?:two|three|2|3) (?:pages|screens)|once|twice|(?:two|three|[2-9]) times|(?:dua|tiga) kali|sedikit|"
        r"(?:satu|1) halaman|sehalaman)")
_SCROLLS = tuple(_table(p) for p in (
    rf"(?:scroll|gulir(?:kan)?)(?: the page)?(?: ke)? {_WAY}(?: {_HOW})?",
    rf"(?:scroll|gulir(?:kan)?)(?: the page)? {_HOW}(?: ke)? {_WAY}",
    rf"(?:scroll|gulir(?:kan)?) {_HOW} {_WAY}",
    r"(?P<page>page) (?P<way>up|down)",
))
_ENDS = _table(
    r"(?:scroll|go|jump)(?: (?:all the way |right )?(?P<toward>up|down))? to (?:the )?(?:very )?(?P<end>top|bottom)"
    r"(?: of (?:the |this )?page)?|(?:gulir(?:kan)?|scroll) ke paling (?P<par>atas|bawah)|"
    r"scroll all the way (?P<way>up|down|left|right)")

# ---- key chords ----------------------------------------------------------------------------------------------------
_COUNTS = {"once": 1, "twice": 2, "thrice": 3, "two": 2, "three": 3, "four": 4, "five": 5, "sekali": 1, "dua": 2,
           "tiga": 3, "empat": 4, "lima": 5, **{str(n): n for n in range(1, 10)}}
_TIMES = _table(r"(?P<rest>.+?) (?:(?P<word>once|twice|thrice|sekali)|(?P<count>\w+) (?:times|kali))")
_SPOKEN = ((r"\bpage (up|down)\b", r"page\1"), (r"\b(up|down|left|right) arrow\b", r"\1"),
           (r"\barrow (up|down|left|right)\b", r"\1"), (r"\bspace ?bar\b", "space"), (r"\bprint screen\b", "printscreen"),
           (r"\bcaps lock\b", "capslock"))
# Named keys that are also what buttons are called, so the word "key" has to be said.
_ALSO_BUTTONS = {"menu", "home", "end", "insert", "ins", "mute", "plus", "minus", "comma", "period"}
_SPELLED = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win", "esc": "Escape", "pageup": "Page Up",
            "pagedown": "Page Down"}
_SAME = {"control": "ctrl", "option": "alt", "windows": "win", "cmd": "win", "super": "win", "meta": "win",
         "escape": "esc", "return": "enter", "del": "delete", "pgup": "pageup", "pgdn": "pagedown"}
_WIN_WITH = {"d", "e", "tab", "up", "down", "left", "right"}
_CLOSING = {"ctrl+w", "ctrl+q", "ctrl+shift+w", "ctrl+shift+q"}  # and F4 with anything held

# ---- names ---------------------------------------------------------------------------------------------------------
# Words that mean a second step, a condition, something that only the context tells, or a description and not a name.
_NOT_NAMING = _words("""
    a an the and then until if all every or but so not when while unless after before to in into on onto with without
    from for of at by near beside under above below about is are was be do does can how what why where which who
    it that this them these those there here one ones thing something anything other another same first second third
    fourth last latest my your his her their our its again twice times mouse number dot over key keys ctrl control alt shift
    blue red green yellow orange black white grey gray purple pink big small top bottom corner upper lower middle
    dan lalu kemudian terus sampai jika kalau semua setiap atau itu ini tersebut sini sana dia saya aku kamu ke di
    dari untuk dengan yang jangan tidak nomor pertama terakhir baru lain
    """)
# Beyond what safety.py asks about: whatever is about sending, paying, deleting, closing, installing or signing in.
_GRAVE = _table(
    r".*\b(?:send(?:s|ing)?|reply|forward (?:e-?mail|message|mail)|share|upload|download|pay(?:s|ing|ments?)?|"
    r"buy(?:ing)?|purchase[sd]?|orders?|checkout|delet(?:e[sd]?|ing|ion)|remov(?:e[sd]?|ing|al)|eras(?:e[sd]?|ing)|"
    r"discard(?:ed|ing)?|trash|purge|destroy|wipe|clear(?:ing)?|empty(?:ing)?|format(?:ting)?|reset|overwrite|replace|"
    r"(?:don.?t|do not|not|never) save|signout|logoff|close|quit|exit|"
    r"end|kill|terminate|leave|block|revoke|disable|turn off|shut ?down|restart|sleep|hibernate|lock|"
    r"install(?:s|er|ing|ation)?|uninstall(?:er|ing)?|setup|update|upgrade|sign|log ?(?:in|out|on|off)|logout|login|signin|signup|"
    r"register|password|run|reboot|restore|revert|power|accept|agree|approve|consent|allow|confirm|unsubscribe|subscribe|"
    r"kirim(?:kan)?|balas|bagikan|unggah|unduh|bayar(?:kan)?|pembayaran|beli(?:kan)?|pesan|hapus(?:kan)?|buang|kosongkan|tutup|keluar|matikan|pasang|"
    r"instal|masuk|daftar|setuju|izinkan)\b.*")
_NAME = re.compile(r"\w[\w .&'’+#/()…-]*")
_QUOTED = re.compile(r"\"([^\"]+)\"|'([^']+)'|“([^“”]+)”|‘([^‘’]+)’")
_THING = (r"(?P<thing>button|link|tab|check ?box|box|radio button|menu item|menu|drop ?down|option|icon)")
_CLICK = _table(r"(?P<verb>click|klik|press|tekan|open|buka|choose|pilih|tick|centang)(?: (?:on|pada))?"
                r"(?: the)?(?P<pre> (?:tombol|menu|tab|tautan|opsi|kotak))? (?P<name>.+?)(?: " + _THING + ")?")
_TYPE = _table(r"(?:type|ketik(?:kan)?|tulis(?:kan)?)(?: (?:in|out))? (?P<text>.+)")
_PRESS = _table(r"(?P<verb>press|hit|tekan)(?: the)?(?P<tombol> tombol)? (?P<rest>.+)")
_LAUNCH = _table(r"(?P<verb>open|launch|start|buka|jalankan|visit|go to)(?P<the> the)?(?P<kind> (?:app|aplikasi))? "
                 r"(?P<name>.+?)(?: (?P<app>app|application))?")
_SWITCH = _table(r"(?P<verb>switch(?: back| over)? to|go to|pindah ke|beralih ke)(?P<the> the)?(?: (?:jendela|aplikasi))?"
                 r" (?P<name>.+?)(?P<window> window| app)?")
TERMINALS = {"windowsterminal.exe", "conhost.exe", "openconsole.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
             "wezterm-gui.exe", "alacritty.exe", "mintty.exe"}
# What is more likely a part of what is in front than a program or a window.
_PLACES = _words("""
    file files folder document documents link email message messages attachment menu window tab page pages line settings
    inbox home start end search results report browser next previous new mode theme view screen desktop account profile
    english indonesian language dark light fullscreen incognito halaman berkas dokumen tautan pesan jendela
    """) - {"files", "settings"}  # these two are programs too
_ENDINGS = _words("com org net io dev ai co id uk de fr nl jp au ca in us eu edu gov info me tv")
_ADDRESS = re.compile(r"(?P<scheme>https?://)?(?P<host>localhost|(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z0-9-]+)"
                      r"(?P<rest>(?::\d{1,5})?(?:[/?#][\w.~%/+=&?#-]*)?)", re.IGNORECASE | re.ASCII)


def plan(words: str, browser: bool = False, last: Instant | None = None, terminal: bool = False) -> Instant | None:
    """The command that *words* ask for, or None: give them to the model.

    *browser*: the app in front is a web browser, where the tab, zoom and page shortcuts mean what they say. *last*: what
    "again" repeats. Give it only while nothing else has happened since it was done. *terminal*: it is a terminal, where
    Ctrl+C ends what runs in it when nothing is selected.
    """
    text = _request(words)
    if not text:
        return None
    if _AGAIN.fullmatch(text):
        return last if last and (browser or not _browsing(last)) and not (terminal and "ctrl+c" in last.argv) else None
    for phrases, chord, purpose in _EDITS:
        if _table(phrases).fullmatch(text):
            return None if terminal and chord == "ctrl+c" else _key(chord, 1, purpose)
    for phrases, chord, purpose in _BROWSING:
        if _table(phrases).fullmatch(text):
            return _key(chord, 1, purpose) if browser else None
    if scroll := _scroll(text):
        return scroll
    if m := _TYPE.fullmatch(text):
        return _type(m["text"])
    if _PRESS.fullmatch(text) or _TIMES.fullmatch(text):
        found, settled = _press(text, browser)
        if settled:
            return found
    for rule in (_web, _switch, _click, _launch):
        if found := rule(text):
            return found
    return None


def _request(words: str) -> str:
    """*words* without what is only politeness and punctuation, or "" when they cannot be an instant command."""
    text = words.strip()
    # Ignoring case, these also match i and s, but lower() does not give the word that is looked up afterwards.
    if len(text) > 300 or not text.isprintable() or re.search("[\u0130\u0131\u017f]", text):
        return ""
    asking = _ASKING.match(text)
    if asking:
        text = text[asking.end():]
    if text.endswith("?"):
        if not asking:
            return ""  # a question
        text = text[:-1]
    text = text.rstrip(" .!")
    text = text[_BEFORE.match(text).end():]
    return _AFTER.sub("", text).rstrip(" .!,")


def _key(chord: str, times: int, purpose: str = "") -> Instant:
    said = "Pressed " + "+".join(_SPELLED.get(k, k.upper() if len(k) < 2 or k[1:].isdigit() else k.title())
                                 for k in chord.split("+"))
    if times > 1:
        said += f" {times} times"
    if purpose:
        said += f" to {purpose}"
    return Instant(("key", chord, *(("--times", str(times)) if times > 1 else ())), f"{said}.")


def _browsing(done: Instant) -> bool:
    """Whether it was meant for a browser. However many times: "press ctrl w twice" closes documents elsewhere."""
    return any(done.argv[:2] == ("key", chord) for _, chord, _ in _BROWSING)


def _scroll(text: str) -> Instant | None:
    if m := _ENDS.fullmatch(text):
        end = (m["end"] or m["par"] or "").lower()
        way = (m["way"] or ("up" if end in ("top", "atas") else "down")).lower()
        if m["toward"] and m["toward"].lower() != way:
            return None  # "scroll up to the bottom"
        return Instant(("scroll", way, str(FAR)), f"Scrolled {way} a long way.")
    m = next((m for p in _SCROLLS if (m := p.fullmatch(text))), None)
    if m is None:
        return None
    way = _WAYS[m["way"].lower()]
    how = (m.groupdict().get("how") or ("a page" if m.groupdict().get("page") else "")).lower()
    amount, more = SOME, ""
    if how in ("a little", "a little bit", "a bit", "slightly", "sedikit"):
        amount, more = LITTLE, " a little"
    elif "page" in how or "screen" in how or "halaman" in how:
        pages = _COUNTS.get(how.split()[0], 1)
        amount, more = PAGE * pages, " about a page" if pages == 1 else f" about {pages} pages"
    elif how:
        times = _COUNTS[how.split()[0]]
        amount, more = SOME * times, "" if times == 1 else f" {times} times as far"
    return Instant(("scroll", way, str(amount)), f"Scrolled {way}{more}.")


def _type(rest: str) -> Instant | None:
    """Only what is in quotes, and exactly that."""
    m = _QUOTED.fullmatch(rest)
    if not m:
        return None
    text = next(t for t in m.groups() if t is not None)
    if not text.strip() or text.startswith("-"):  # a leading dash would be read as an option
        return None
    return Instant(("type", text), f'Typed "{text}".')


def _press(text: str, browser: bool) -> tuple[Instant | None, bool]:
    """A key press, and whether that settles it: a phrase that is about a key is never taken for the name of a button."""
    times, counted = 1, _TIMES.fullmatch(text)
    if counted:
        times = _COUNTS.get((counted["word"] or counted["count"]).lower(), 0)
        text = counted["rest"]
    m = _PRESS.fullmatch(text)
    if not m or not times:
        return None, bool(counted)
    rest = m["rest"].lower()
    said_key = bool(re.search(r" keys?$", rest))
    if re.search(r" button$", rest):
        return None, bool(counted)
    rest = re.sub(r" keys?$", "", rest)
    for pattern, key in _SPOKEN:
        rest = re.sub(pattern, key, rest)
    rest = re.sub(r"\b(ctrl|control|alt|shift|win|windows)-(?=\w)", r"\1 ", rest)
    parts = [p for p in re.split(r"[ +]+", rest) if p]
    parts = [p for i, p in enumerate(parts) if not (p == "plus" and 0 < i < len(parts) - 1)]  # "control plus s"
    parts = [_SAME.get(p, p) for p in parts]
    mods = [p for p in parts if p in MODIFIERS]
    keys = [p for p in parts if p not in MODIFIERS]
    known = all(k in KEYS or re.fullmatch(r"[a-z0-9]", k) for k in keys)
    if not mods and not (len(keys) == 1 and keys[0] in KEYS):
        return None, bool(counted or said_key)  # not a key, so perhaps a button
    alone = not mods and keys[0] in _ALSO_BUTTONS and not said_key and not m["tombol"]
    if not known or len(keys) > 1 or len(set(mods)) < len(mods) or (not keys and parts != ["win"]) or alone:
        return None, True
    chord = "+".join([*sorted(mods, key=("ctrl", "alt", "shift", "win").index), *keys])
    if _grave_chord(chord, mods, keys[0] if keys else "", browser):
        return None, True
    return _key(chord, times), True


def _grave_chord(chord: str, mods: list[str], key: str, browser: bool) -> bool:
    """Whether it can delete, send, close, lock or start something, so a model should think about it first."""
    if key == "delete" or chord in ("ctrl+d", "alt+s") or (key == "enter" and mods not in ([], ["shift"])):
        return True
    if chord in _CLOSING or (key == "f4" and mods):
        return not (browser and chord == "ctrl+w")
    if "win" in mods:
        return bool(key) and not (mods == ["win"] and key in _WIN_WITH)
    return "ctrl" in mods and "alt" in mods


def _named(text: str) -> str:
    """*text* as the name of a control, a program or a window, or "" when it is not surely one."""
    quoted = _QUOTED.fullmatch(text)
    name = next(t for t in quoted.groups() if t is not None).strip() if quoted else text
    words = name.casefold().split()
    if len(name) < 2 or len(name) > 60 or len(words) > 5 or not _NAME.fullmatch(name):
        return ""
    # Without a letter it is a number or a point to the engine, not a name.
    if any(w.startswith("-") for w in words) or not any(c.isalpha() for c in name) or _GRAVE.fullmatch(name):
        return ""
    if any(safety.risky_label(" ".join(words[i:])) for i in range(len(words))):
        return ""
    if not quoted and (any(w in _NOT_NAMING for w in words) or re.search(r"[/()]", name)):
        return ""
    return name


def _click(text: str) -> Instant | None:
    m = _CLICK.fullmatch(text)
    if not m:
        return None
    opening = m["verb"].lower() in ("open", "buka")  # said of programs, unless what is named is a part of a window
    if opening:
        part = (m["thing"] or m["pre"] or "").strip().lower()
        if part not in ("menu", "tab", "link", "drop down", "dropdown", "menu item", "tautan"):
            return None
    name = _named(m["name"])
    if not name or name.casefold() in ("button", "link", "tab", "menu", "box", "option", "icon", "tombol"):
        return None
    if opening and name.casefold() in ("new", "next", "previous"):
        return None  # "open the new tab" is not a press of something called New
    return Instant(("click", name), f'Clicked "{name}".')


def _web(text: str) -> Instant | None:
    """An address that is written out. Anything else with a dot in it may be a file."""
    m = _LAUNCH.fullmatch(text)
    if not m or m["verb"].lower() not in ("open", "buka", "visit", "go to") or m["the"] or m["app"]:
        return None
    a = _ADDRESS.fullmatch(m["name"])
    if not a or len(m["name"]) > 200:
        return None
    host = a["host"].lower()
    if not a["scheme"] and (host.rpartition(".")[2] not in _ENDINGS or host == "localhost"):
        return None
    parts = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", m["name"])  # deleteAccount is two words
    if any(_GRAVE.fullmatch(w) for w in re.split(r"[\W_]+", parts) if w):
        return None  # following such a link can be all it takes
    address = (a["scheme"] or "https://").lower() + host + a["rest"]
    return Instant(("open", address), f"Opened {host}.")


def _launch(text: str) -> Instant | None:
    m = _LAUNCH.fullmatch(text)
    if not m or m["verb"].lower() in ("visit", "go to"):
        return None
    name = _named(m["name"])
    words = name.casefold().split()
    if not name or len(words) > 4 or "." in name or words[-1] in _PLACES:
        return None
    # "open up Paint" is not a program called so, and the Start menu has many that begin with Windows or Microsoft.
    if words[0] == "up" or name.casefold() in ("now", "windows", "microsoft"):
        return None
    if m["verb"].lower() in ("start", "jalankan") and not (m["app"] or m["kind"]):
        return None  # more often said of what an app does: the engine, the render, a presentation
    return Instant(("open", name), f"Opened {name}.")


def _switch(text: str) -> Instant | None:
    m = _SWITCH.fullmatch(text)
    if not m:
        return None
    name = _named(m["name"])
    if m["verb"].lower() == "go to" and not m["window"] and (m["the"] or name.casefold() in ("files", "settings")):
        return None  # "go to the sidebar" and "go to settings" are places in what is in front
    if not name or "." in name or any(w in _PLACES for w in name.casefold().split()):
        return None
    return Instant(("focus", name), f"Switched to {name}.")
