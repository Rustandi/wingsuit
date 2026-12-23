"""Finding and starting programs by the name the person uses for them."""

from __future__ import annotations

import json
import re
import subprocess
import threading
from dataclasses import dataclass

ALIASES = {"vs code": "visual studio code", "vscode": "visual studio code", "explorer": "file explorer",
           "files": "file explorer", "calc": "calculator", "cmd": "command prompt", "control center": "settings"}
SKIP = re.compile(r"\b(uninstall|readme|documentation|website|release notes)\b", re.IGNORECASE)


@dataclass(frozen=True)
class App:
    name: str
    ident: str


def plain(text: str) -> str:
    return " ".join(re.sub(r"[\W_]+", " ", text.casefold()).split())


def best(apps: list[App], text: str) -> App | None:
    want = plain(text)
    want = ALIASES.get(want, want)
    if not want:
        return None
    usable = [a for a in apps if not SKIP.search(a.name)]
    words = want.split()
    for fits in (lambda n: n == want, lambda n: n.startswith(want + " "),
                 lambda n: all(w in n.split() for w in words)):
        found = [a for a in usable if fits(plain(a.name))]
        if found:
            return min(found, key=lambda a: len(a.name))
    return None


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

    def start(self, app: App) -> None:
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app.ident}"])
