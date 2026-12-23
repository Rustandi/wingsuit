"""Wingsuit's settings, and where it keeps them."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

MODES = {"ask": "Ask first", "show": "Only show me", "free": "Don't ask"}
PACES = {"fast": 0.35, "balanced": 1.0, "deliberate": 2.0}
SHORTCUTS = ("ctrl+alt+space", "ctrl+alt+w", "ctrl+shift+alt+space")

DEFAULTS: dict[str, Any] = {
    "shortcut": SHORTCUTS[0],
    "mode": "ask",
    "pace": "balanced",
    "model": "",  # empty: whatever Freehand uses for new sessions
    "effort": "low",
    "picture": True,  # send a picture of the active window with each message
    "speak": False,
    "instructions": "",
    "voice_model": "small",
    "microphone": "",
    "recordable": False,  # let the bar and the drawings show in screenshots and screen recordings
    "private": ["1Password", "Bitwarden", "KeePass", "LastPass", "Dashlane", "Proton Pass", "Windows Security"],
}


def home() -> Path:
    return Path(os.environ.get("WINGSUIT_HOME") or Path(os.environ["LOCALAPPDATA"]) / "Wingsuit")


def load() -> dict[str, Any]:
    try:
        saved = json.loads((home() / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    saved = saved if isinstance(saved, dict) else {}
    known = {k: v for k, v in saved.items() if k in DEFAULTS and type(v) is type(DEFAULTS[k])}
    settings = {**DEFAULTS, **known}
    if settings["mode"] not in MODES:
        settings["mode"] = "ask"
    if settings["pace"] not in PACES:
        settings["pace"] = "balanced"
    return settings


def save(settings: dict[str, Any]) -> None:
    write(home() / "config.json", {k: settings[k] for k in DEFAULTS if settings.get(k) != DEFAULTS[k]})


def write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)
