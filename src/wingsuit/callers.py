"""Who runs a `wingsuit` command, as far as Windows can tell.

This keeps conversations apart. It is no protection from a program that means harm: whatever runs under the person's
account can use the mouse and keyboard without Wingsuit.
"""

from __future__ import annotations

from wingsuit import win32
from wingsuit.lease import Caller, Process

# These run things that have nothing to do with each other, so having one of them in common proves nothing.
HOSTS = {"explorer.exe", "windowsterminal.exe", "openconsole.exe", "conhost.exe", "sihost.exe", "svchost.exe",
         "services.exe", "taskhostw.exe", "winlogon.exe", "userinit.exe", "wininit.exe", "runtimebroker.exe",
         "code.exe", "code - insiders.exe", "cursor.exe", "windsurf.exe", "devenv.exe"}


def lineage(pid: int) -> tuple[Process, ...]:
    """The process, what started it, and so on, up to a host, to one that has ended, or to one of another account."""
    table = win32.processes()
    line: list[Process] = []
    while pid in table and len(line) < 40:
        parent, name = table[pid]
        born = win32.born(pid)
        # A parent that is younger than its child is another process, that got the number of the ended one.
        if not born or name.casefold() in HOSTS or (line and born > line[-1].born):
            break
        line.append(Process(pid, born))
        pid = parent
    return tuple(line)


def alive(process: Process) -> bool:
    return win32.born(process.pid) == process.born


def identify(session: str, pid: int, bar: bool = False) -> Caller:
    line = lineage(pid) if pid else ()
    if session:
        return Caller(session, "bar" if bar else "session", line)
    # No file name has a colon in it, so this is never the name of a session.
    return Caller(f"terminal:{line[-1].pid}:{line[-1].born}" if line else "terminal:", "terminal", line)
