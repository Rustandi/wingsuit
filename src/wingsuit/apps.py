"""Finding and starting programs by the name the person uses for them."""

from __future__ import annotations

import ctypes
import json
import re
import subprocess
import threading
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import PureWindowsPath

ALIASES = {"vs code": "visual studio code", "vscode": "visual studio code", "explorer": "file explorer",
           "files": "file explorer", "calc": "calculator", "cmd": "command prompt", "control center": "settings"}
SKIP = re.compile(r"\b(uninstall|readme|documentation|website|release notes)\b", re.IGNORECASE)


@dataclass(frozen=True)
class App:
    name: str
    ident: str


def plain(text: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", text.casefold()).split())


def fitting(apps: list[App], text: str) -> list[list[App]]:
    """Those with that very name, those that begin with it, and those with all its words."""
    want = plain(text)
    want = ALIASES.get(want, want)
    if not want:
        return []
    usable, words = [a for a in apps if not SKIP.search(a.name)], want.split()
    return [[a for a in usable if fits(plain(a.name))] for fits in (
        lambda n: n == want, lambda n: n.startswith(want + " "), lambda n: all(w in n.split() for w in words))]


def best(apps: list[App], text: str) -> App | None:
    return next((min(found, key=lambda a: len(a.name)) for found in fitting(apps, text) if found), None)


def doubt(apps: list[App], text: str) -> bool:
    """Whether another program could be meant than best() takes: `editor` is no name, and several have that word. An
    addition to the shortest name, such as `Resolve` and `Resolve Project Server`, leaves no doubt."""
    exact, _, some = fitting(apps, text) or ([], [], [])
    if exact or len(some) < 2:
        return False
    names = sorted((plain(a.name) for a in some), key=len)
    return any(not f" {n} ".startswith(f" {names[0]} ") for n in names)


class Apps:
    """What the Start menu lists. Read once, in the background: it takes about a second."""

    def __init__(self) -> None:
        self.apps: list[App] = []
        self._ready = threading.Event()
        threading.Thread(target=self._load, name="wingsuit-apps", daemon=True).start()

    def _load(self) -> None:
        command = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress"
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                                 capture_output=True, timeout=30, check=False,
                                 creationflags=subprocess.CREATE_NO_WINDOW).stdout
            rows = json.loads(out.decode("utf-8", "replace") or "[]")
            self.apps = [App(str(r["Name"]), str(r["AppID"])) for r in (rows if isinstance(rows, list) else [rows])]
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            pass  # `open` then says it knows no such program, and a path or an address still works
        finally:
            self._ready.set()

    def find(self, text: str) -> App | None:
        self._ready.wait(15)
        return best(self.apps, text)

    def doubt(self, text: str) -> bool:
        self._ready.wait(15)
        return doubt(self.apps, text)

    def handler(self, what: str) -> str:
        """The program that Windows opens this address or file with, such as `chrome.exe`, or "" when it does not say."""
        scheme = re.match(r"([a-z][a-z0-9+.-]+):(?!\\)", what, re.IGNORECASE)
        kind = scheme[1] if scheme else PureWindowsPath(what).suffix
        if not kind or kind.casefold() in (".exe", ".lnk", ".bat", ".cmd", ".com"):
            return ""  # these are programs, or stand for one
        path, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
        failed = ctypes.windll.shlwapi.AssocQueryStringW(0, 2, kind, None, path, ctypes.byref(size))  # 2: the program
        name = "" if failed else PureWindowsPath(path.value).name.casefold()
        return "" if name in ("openwith.exe", "launchwinapp.exe", "rundll32.exe") else name

    def start(self, app: App) -> None:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app.ident}"])
