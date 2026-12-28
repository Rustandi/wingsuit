"""Wingsuit's settings, and where it keeps them."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

MODES = {"ask": "Ask first", "show": "Only show me", "free": "Don't ask"}
SCOPES = {"none": "Nothing", "controls": "Controls only", "window": "This window", "display": "Whole screen"}
PACES = {"fast": 0.35, "balanced": 1.0, "deliberate": 2.0}
SHORTCUTS = ("ctrl+alt+space", "ctrl+alt+w", "ctrl+shift+alt+space")

DEFAULTS: dict[str, Any] = {
    "shortcut": SHORTCUTS[0],
    "mode": "ask",
    "pace": "balanced",
    "at_once": True,  # do what is plain enough, such as "scroll down", without asking a model
    "idle_resume": True,  # go on by itself once the person no longer uses the mouse or keyboard
    "model": "",  # empty: whatever Freehand uses for new sessions
    "effort": "low",
    "scope": "window",  # what of the screen it may see
    "speak": False,
    "instructions": "",
    "voice_model": "small",
    "microphone": "",
    "places": {},  # where the person has put the bar, for each monitor
    "recordable": False,  # let the bar and the drawings show in screenshots and screen recordings
    "private": ["1Password", "Bitwarden", "KeePass", "LastPass", "Dashlane", "Proton Pass", "Windows Security"],
}


def home() -> Path:
    return Path(os.environ.get("WINGSUIT_HOME") or Path(os.environ["LOCALAPPDATA"]) / "Wingsuit")


def _saved() -> dict[str, Any] | None:
    """None for a file that is there and cannot be understood."""
    try:
        saved = json.loads((home() / "config.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    return saved if isinstance(saved, dict) else None


def _scope(saved: dict[str, Any] | None) -> str:
    """Pictures are on, unless the person had turned them off or what they chose cannot be read."""
    if saved is None:
        return "controls"
    if "scope" in saved:
        scope = saved["scope"]
        return scope if isinstance(scope, str) and scope in SCOPES else "controls"
    return "window" if saved.get("picture", True) is True else "controls"  # from before there were scopes


def scope_chosen() -> bool:
    """False for a new or damaged file, and for one from before there were scopes."""
    scope = (_saved() or {}).get("scope")
    return isinstance(scope, str) and scope in SCOPES


def load() -> dict[str, Any]:
    saved = _saved()
    known = {k: v for k, v in (saved or {}).items() if k in DEFAULTS and type(v) is type(DEFAULTS[k])}
    settings = {**DEFAULTS, **known}
    if settings["mode"] not in MODES:
        settings["mode"] = "ask"
    if settings["pace"] not in PACES:
        settings["pace"] = "balanced"
    settings["scope"] = _scope(saved)
    names = [p for p in settings["private"] if isinstance(p, str)]
    if len(names) < len(settings["private"]):  # damaged: rather too much is private than too little
        names += [p for p in DEFAULTS["private"] if p not in names]
    settings["private"] = names
    return settings


def save(settings: dict[str, Any]) -> None:
    changed = {k: settings[k] for k in DEFAULTS if settings.get(k) != DEFAULTS[k]}
    scope = settings.get("scope", DEFAULTS["scope"])
    # "picture" is for a version from before there were scopes: it would send pictures unless told not to.
    write(home() / "config.json", {**changed, "scope": scope, "picture": scope in ("window", "display")})


def write(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)
