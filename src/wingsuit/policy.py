"""What Wingsuit may see and do, decided in one place from the person's settings.

This limits Wingsuit's own commands. It is no sandbox: Freehand's shell can do whatever the person's account can.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from wingsuit.config import MODES, SCOPES

BLIND = {"clear", "say", "status", "do"}  # need nothing from the screen; each line of `do` is checked by itself
NOTHING = ("The person does not share their screen with Wingsuit, so it cannot read, point or act. Answer in words. Only "
           "they can change this, in Wingsuit's bar.")
NO_PICTURES = ("The person shares only the names and values of controls, not pictures. Use `look` without a picture, and "
               "numbers or names as targets. Only they can change this, in Wingsuit's bar.")
NO_DISPLAY = ("The person shares pictures of the active window only, not of the whole screen. Use `look --picture`. Only "
              "they can change this, in Wingsuit's bar.")
ONLY_SHOW = ("The person set Wingsuit to only show things. Use point, circle or write to show them what to do instead.")


@dataclass(frozen=True)
class Policy:
    scope: str
    mode: str
    private: tuple[str, ...]

    @classmethod
    def of(cls, settings: dict[str, Any]) -> Policy:
        """What cannot be understood allows the least."""
        scope, mode = settings.get("scope"), settings.get("mode")
        return cls(scope if isinstance(scope, str) and scope in SCOPES else "none",
                   mode if isinstance(mode, str) and mode in MODES else "show",
                   tuple(p.casefold() for p in settings.get("private") or () if isinstance(p, str) and p.strip()))

    @property
    def sees(self) -> bool:
        return self.scope != "none"

    def pictures(self, display: bool = False) -> bool:
        return self.scope == "display" or (self.scope == "window" and not display)

    def hides(self, *names: str) -> bool:
        """Whether one of these names, of a program or a window, is on the person's private list."""
        text = "\n".join(names).casefold()
        return any(p in text for p in self.private)

    def against_seeing(self) -> str:
        """Why nothing may be read, or "" when it may. The next two are the same for pictures and for input."""
        return "" if self.sees else NOTHING

    def against_picture(self, display: bool) -> str:
        if self.pictures(display):
            return ""
        return self.against_seeing() or (NO_DISPLAY if self.pictures() else NO_PICTURES)

    def against_acting(self) -> str:
        return self.against_seeing() or (ONLY_SHOW if self.mode == "show" else "")
