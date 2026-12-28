"""Win32 calls used by Wingsuit, through ctypes. Every coordinate is a physical pixel on the virtual desktop."""

from __future__ import annotations

import ctypes as C
import os
import time
from ctypes import wintypes as W
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Any, NamedTuple

user32 = C.WinDLL("user32", use_last_error=True)
kernel32 = C.WinDLL("kernel32", use_last_error=True)
advapi32 = C.WinDLL("advapi32", use_last_error=True)
dwmapi = C.WinDLL("dwmapi")
shcore = C.WinDLL("shcore")

TAG = 0x57494E47  # marks the input Wingsuit sends, so it is never mistaken for the person's
GA_ROOT, GA_ROOTOWNER = 2, 3
ACCESS_DENIED = 5

EnumWindowsProc = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
EnumMonitorsProc = C.WINFUNCTYPE(W.BOOL, W.HMONITOR, W.HDC, C.POINTER(W.RECT), W.LPARAM)


class MOUSEINPUT(C.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("mouseData", W.DWORD), ("dwFlags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", C.c_size_t)]


class KEYBDINPUT(C.Structure):
    _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", C.c_size_t)]


class _Event(C.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(C.Structure):
    _anonymous_ = ("event",)
    _fields_ = [("type", W.DWORD), ("event", _Event)]


class HIGHCONTRASTW(C.Structure):
    _fields_ = [("cbSize", W.UINT), ("dwFlags", W.DWORD), ("lpszDefaultScheme", W.LPWSTR)]


class PROCESSENTRY32W(C.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD),
                ("th32DefaultHeapID", C.c_size_t), ("th32ModuleID", W.DWORD), ("cntThreads", W.DWORD),
                ("th32ParentProcessID", W.DWORD), ("pcPriClassBase", W.LONG), ("dwFlags", W.DWORD),
                ("szExeFile", W.WCHAR * 260)]


class MONITORINFOEXW(C.Structure):
    _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD),
                ("szDevice", W.WCHAR * 32)]


class GUITHREADINFO(C.Structure):
    _fields_ = [("cbSize", W.DWORD), ("flags", W.DWORD), ("hwndActive", W.HWND), ("hwndFocus", W.HWND),
                ("hwndCapture", W.HWND), ("hwndMenuOwner", W.HWND), ("hwndMoveSize", W.HWND), ("hwndCaret", W.HWND),
                ("rcCaret", W.RECT)]


def declare(lib: Any, name: str, result: Any, *args: Any) -> None:
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, list(args)


for _name, _result, *_args in (
    ("GetForegroundWindow", W.HWND),
    ("GetWindowTextW", C.c_int, W.HWND, W.LPWSTR, C.c_int),
    ("GetGUIThreadInfo", W.BOOL, W.DWORD, C.POINTER(GUITHREADINFO)),
    ("GetClassNameW", C.c_int, W.HWND, W.LPWSTR, C.c_int),
    ("GetWindowThreadProcessId", W.DWORD, W.HWND, C.POINTER(W.DWORD)),
    ("GetWindowRect", W.BOOL, W.HWND, C.POINTER(W.RECT)),
    ("IsWindow", W.BOOL, W.HWND),
    ("IsWindowVisible", W.BOOL, W.HWND),
    ("IsIconic", W.BOOL, W.HWND),
    ("IsHungAppWindow", W.BOOL, W.HWND),
    ("SendMessageTimeoutW", C.c_ssize_t, W.HWND, W.UINT, C.c_size_t, C.c_ssize_t, W.UINT, W.UINT, C.POINTER(C.c_size_t)),
    ("ShowWindow", W.BOOL, W.HWND, C.c_int),
    ("SetForegroundWindow", W.BOOL, W.HWND),
    ("GetAncestor", W.HWND, W.HWND, W.UINT),
    ("WindowFromPoint", W.HWND, W.POINT),
    ("GetCursorPos", W.BOOL, C.POINTER(W.POINT)),
    ("EnumWindows", W.BOOL, EnumWindowsProc, W.LPARAM),
    ("EnumDisplayMonitors", W.BOOL, W.HDC, C.POINTER(W.RECT), EnumMonitorsProc, W.LPARAM),
    ("GetMonitorInfoW", W.BOOL, W.HMONITOR, C.POINTER(MONITORINFOEXW)),
    ("GetSystemMetrics", C.c_int, C.c_int),
    ("GetAsyncKeyState", C.c_short, C.c_int),
    ("GetDoubleClickTime", W.UINT),
    ("SendInput", W.UINT, W.UINT, C.POINTER(INPUT), C.c_int),
    ("MapVirtualKeyW", W.UINT, W.UINT, W.UINT),
    ("GetKeyboardLayout", C.c_void_p, W.DWORD),
    ("VkKeyScanExW", C.c_short, W.WCHAR, C.c_void_p),
    ("SetWindowDisplayAffinity", W.BOOL, W.HWND, W.DWORD),
    ("GetWindowLongPtrW", C.c_ssize_t, W.HWND, C.c_int),
    ("SetWindowLongPtrW", C.c_ssize_t, W.HWND, C.c_int, C.c_ssize_t),
    ("SetWindowPos", W.BOOL, W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT),
    ("SetProcessDpiAwarenessContext", W.BOOL, C.c_void_p),
    ("SystemParametersInfoW", W.BOOL, W.UINT, W.UINT, C.c_void_p, W.UINT),
    ("GetSysColor", W.DWORD, C.c_int),
):
    declare(user32, _name, _result, *_args)
declare(kernel32, "CreateToolhelp32Snapshot", W.HANDLE, W.DWORD, W.DWORD)
declare(kernel32, "Process32FirstW", W.BOOL, W.HANDLE, C.POINTER(PROCESSENTRY32W))
declare(kernel32, "Process32NextW", W.BOOL, W.HANDLE, C.POINTER(PROCESSENTRY32W))
declare(kernel32, "GetProcessTimes", W.BOOL, W.HANDLE, *[C.POINTER(W.FILETIME)] * 4)
declare(kernel32, "GetExitCodeProcess", W.BOOL, W.HANDLE, C.POINTER(W.DWORD))
declare(kernel32, "GetNamedPipeClientProcessId", W.BOOL, W.HANDLE, C.POINTER(W.ULONG))
declare(kernel32, "OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
declare(kernel32, "CloseHandle", W.BOOL, W.HANDLE)
declare(kernel32, "QueryFullProcessImageNameW", W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR, C.POINTER(W.DWORD))
declare(kernel32, "GetCurrentProcess", W.HANDLE)
declare(advapi32, "OpenProcessToken", W.BOOL, W.HANDLE, W.DWORD, C.POINTER(W.HANDLE))
declare(advapi32, "GetTokenInformation", W.BOOL, W.HANDLE, C.c_int, C.c_void_p, W.DWORD, C.POINTER(W.DWORD))
declare(dwmapi, "DwmGetWindowAttribute", C.c_long, W.HWND, W.DWORD, C.c_void_p, W.DWORD)
declare(shcore, "GetDpiForMonitor", C.c_long, W.HMONITOR, C.c_int, C.POINTER(W.UINT), C.POINTER(W.UINT))


class Rect(NamedTuple):
    x: int
    y: int
    w: int
    h: int

    @classmethod
    def of(cls, r: Any) -> Rect:
        return cls(r.left, r.top, r.right - r.left, r.bottom - r.top)

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2

    def holds(self, x: float, y: float) -> bool:
        return self.x <= x < self.right and self.y <= y < self.bottom

    def meet(self, other: Rect) -> Rect | None:
        x, y = max(self.x, other.x), max(self.y, other.y)
        w, h = min(self.right, other.right) - x, min(self.bottom, other.bottom) - y
        return Rect(x, y, w, h) if w > 0 and h > 0 else None

    def grow(self, n: int) -> Rect:
        return Rect(self.x - n, self.y - n, self.w + 2 * n, self.h + 2 * n)


@dataclass(frozen=True)
class Window:
    hwnd: int
    title: str
    cls: str
    pid: int
    exe: str
    rect: Rect
    minimized: bool

    @property
    def frozen(self) -> bool:
        """Its app does not respond, and this is what Windows shows in its place: a picture that takes no input."""
        return self.cls == GHOST


GHOST = "Ghost"  # the class of a stand-in
SMTO_ABORTIFHUNG, ERROR_TIMEOUT = 0x0002, 1460


class Monitor(NamedTuple):
    name: str
    rect: Rect
    work: Rect
    primary: bool
    scale: float


def high_contrast() -> bool:
    """Whether the person chose one of Windows' contrast themes."""
    info = HIGHCONTRASTW(cbSize=C.sizeof(HIGHCONTRASTW))
    return bool(user32.SystemParametersInfoW(0x42, info.cbSize, C.byref(info), 0) and info.dwFlags & 1)


def reduced_motion() -> bool:
    """Whether the person turned off "Animation effects" in Windows."""
    on = W.BOOL(True)
    return bool(user32.SystemParametersInfoW(0x1042, 0, C.byref(on), 0)) and not on.value


def system_color(index: int) -> str:
    value = user32.GetSysColor(index)  # 0x00BBGGRR
    return f"#{value & 0xFF:02x}{value >> 8 & 0xFF:02x}{value >> 16 & 0xFF:02x}"


def be_dpi_aware() -> None:
    user32.SetProcessDpiAwarenessContext(C.c_void_p(-4))  # per monitor, v2: coordinates are real pixels


def _text(call: Any, hwnd: int, size: int = 512) -> str:
    buf = C.create_unicode_buffer(size)
    call(hwnd, buf, size)
    return buf.value


def pid_of(hwnd: int) -> int:
    pid = W.DWORD()
    user32.GetWindowThreadProcessId(hwnd, C.byref(pid))
    return pid.value


def processes() -> dict[int, tuple[int, str]]:
    """Every process: what started it, and the name of its program."""
    found: dict[int, tuple[int, str]] = {}
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)
    if snapshot in (None, C.c_void_p(-1).value):
        return found
    try:
        entry = PROCESSENTRY32W(dwSize=C.sizeof(PROCESSENTRY32W))
        more = kernel32.Process32FirstW(snapshot, C.byref(entry))
        while more:
            found[entry.th32ProcessID] = (entry.th32ParentProcessID, entry.szExeFile)
            more = kernel32.Process32NextW(snapshot, C.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


def born(pid: int) -> int:
    """When that process began, or 0 when it has ended or belongs to somebody else."""
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return 0
    try:
        code, times = W.DWORD(), [W.FILETIME() for _ in range(4)]
        if not kernel32.GetExitCodeProcess(handle, C.byref(code)) or code.value != 259:  # 259: it still runs
            return 0
        if not kernel32.GetProcessTimes(handle, *map(C.byref, times)):
            return 0
        return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


def pipe_client(pipe: int) -> int:
    """The process at the other end of a pipe, or 0. Windows knows it; nothing that the other end sends does count."""
    pid = W.ULONG()
    return pid.value if kernel32.GetNamedPipeClientProcessId(pipe, C.byref(pid)) else 0


def exe_of(pid: int) -> str:
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    try:
        buf, size = C.create_unicode_buffer(1024), W.DWORD(1024)
        ok = kernel32.QueryFullProcessImageNameW(handle, 0, buf, C.byref(size))
        return PureWindowsPath(buf.value).name if ok else ""
    finally:
        kernel32.CloseHandle(handle)


def _elevation(process: int) -> bool | None:
    token = W.HANDLE()
    if not advapi32.OpenProcessToken(process, 0x0008, C.byref(token)):
        return None
    try:
        value, size = W.DWORD(), W.DWORD()
        ok = advapi32.GetTokenInformation(token, 20, C.byref(value), 4, C.byref(size))
        return bool(value.value) if ok else None
    finally:
        kernel32.CloseHandle(token)


def out_of_reach(pid: int) -> bool:
    """Whether Windows drops our input to that process: it runs as administrator and we do not."""
    if _elevation(kernel32.GetCurrentProcess()):
        return False
    handle = kernel32.OpenProcess(0x1000, False, pid)
    if not handle:
        return C.get_last_error() == ACCESS_DENIED
    try:
        return _elevation(handle) is not False
    finally:
        kernel32.CloseHandle(handle)


def frame(hwnd: int) -> Rect:
    r = W.RECT()
    if dwmapi.DwmGetWindowAttribute(hwnd, 9, C.byref(r), C.sizeof(r)) != 0:  # without the invisible resize border
        user32.GetWindowRect(hwnd, C.byref(r))
    return Rect.of(r)


def cloaked(hwnd: int) -> bool:
    value = W.DWORD()
    dwmapi.DwmGetWindowAttribute(hwnd, 14, C.byref(value), 4)
    return bool(value.value)


def stands_for(hwnd: int) -> int:
    """The window of an app that does not respond, given what Windows shows in its place. Any other window is itself."""
    known = getattr(user32, "HungWindowFromGhostWindow", None)  # it is in no documentation
    if known is None or _text(user32.GetClassNameW, hwnd, 256) != GHOST:
        return hwnd
    known.restype, known.argtypes = W.HWND, [W.HWND]
    return known(hwnd) or hwnd


def hangs(hwnd: int) -> bool:
    """Whether its app has left input waiting for five seconds. Windows only finds out when it is asked, as here, and then
    puts a stand-in in its place."""
    return bool(user32.IsHungAppWindow(stands_for(hwnd)))


def answers(hwnd: int, seconds: float) -> bool:
    """Whether its app looks at its messages within that time. This tells long before `hangs`, and until then everything
    that is asked of the app takes as long as it may."""
    C.set_last_error(0)
    if user32.SendMessageTimeoutW(hwnd, 0, 0, 0, SMTO_ABORTIFHUNG, round(seconds * 1000), C.byref(C.c_size_t())):
        return True
    return C.get_last_error() not in (0, ERROR_TIMEOUT)  # it is closed, or takes no messages from us at all


def window(hwnd: int | None) -> Window | None:
    if not hwnd or not user32.IsWindow(hwnd):
        return None
    pid = pid_of(stands_for(hwnd))  # a stand-in belongs to Windows, and what is private goes by the app
    return Window(hwnd, _text(user32.GetWindowTextW, hwnd), _text(user32.GetClassNameW, hwnd, 256), pid, exe_of(pid),
                  frame(hwnd), bool(user32.IsIconic(hwnd)))


def root(hwnd: int) -> int:
    return user32.GetAncestor(hwnd, GA_ROOT) or hwnd


def owner(hwnd: int) -> int:
    return user32.GetAncestor(hwnd, GA_ROOTOWNER) or hwnd


def shown(hwnd: int) -> bool:
    """Not whether it can be seen: a minimized window is shown too."""
    return bool(user32.IsWindowVisible(hwnd))


def is_popup(hwnd: int) -> bool:
    """A menu, an open list or the like: a window without a title bar."""
    style = user32.GetWindowLongPtrW(hwnd, -16)
    return bool(style & 0x80000000) and style & 0x00C00000 != 0x00C00000


def focus_class(hwnd: int) -> str:
    """What kind of window has the keyboard in the thread of that one, such as `Edit`."""
    info, name = GUITHREADINFO(cbSize=C.sizeof(GUITHREADINFO)), C.create_unicode_buffer(256)
    if user32.GetGUIThreadInfo(user32.GetWindowThreadProcessId(hwnd, None), C.byref(info)) and info.hwndFocus:
        user32.GetClassNameW(info.hwndFocus, name, 256)
    return name.value


def see_through(hwnd: int) -> bool:
    """Whether what is behind it may shine through."""
    return bool(user32.GetWindowLongPtrW(hwnd, -20) & 0x00080000)


def click_through(hwnd: int) -> bool:
    """An overlay that is there to be looked through, often as large as the screen."""
    return user32.GetWindowLongPtrW(hwnd, -20) & 0x00080020 == 0x00080020


def foreground() -> int:
    return user32.GetForegroundWindow() or 0


def windows(untitled: bool = False) -> list[Window]:
    """Visible top-level windows of other programs, front to back."""
    handles: list[int] = []

    @EnumWindowsProc
    def each(hwnd: int, _: int) -> bool:
        if user32.IsWindowVisible(hwnd) and not cloaked(hwnd):
            handles.append(hwnd)
        return True

    user32.EnumWindows(each, 0)
    found = [w for w in map(window, handles) if w and w.pid != os.getpid()]
    replaced = {stands_for(w.hwnd) for w in found if w.frozen}
    found = [w for w in found if w.hwnd not in replaced]
    return [w for w in found if (w.title or untitled) and (w.minimized or (w.rect.w > 1 and w.rect.h > 1))
            and w.cls not in ("Progman", "WorkerW")]


def under(x: int, y: int) -> int:
    hwnd = user32.WindowFromPoint(W.POINT(x, y))
    return root(hwnd) if hwnd else 0


def cursor() -> tuple[int, int]:
    p = W.POINT()
    user32.GetCursorPos(C.byref(p))
    return p.x, p.y


def virtual_screen() -> Rect:
    return Rect(*(user32.GetSystemMetrics(i) for i in (76, 77, 78, 79)))


def monitors() -> list[Monitor]:
    found: list[Monitor] = []

    @EnumMonitorsProc
    def each(handle: int, _dc: int, _rect: Any, _data: int) -> bool:
        info = MONITORINFOEXW()
        info.cbSize = C.sizeof(info)
        user32.GetMonitorInfoW(handle, C.byref(info))
        dpi_x, dpi_y = W.UINT(96), W.UINT(96)
        shcore.GetDpiForMonitor(handle, 0, C.byref(dpi_x), C.byref(dpi_y))
        found.append(Monitor(info.szDevice, Rect.of(info.rcMonitor), Rect.of(info.rcWork), bool(info.dwFlags & 1),
                             dpi_x.value / 96))
        return True

    user32.EnumDisplayMonitors(None, None, each, 0)
    return found


def send(*events: INPUT) -> int:
    return user32.SendInput(len(events), (INPUT * len(events))(*events), C.sizeof(INPUT))


def same_app(front: int, hwnd: int) -> bool:
    """A window counts as in front when its own dialog is."""
    return bool(front) and (front == hwnd or owner(front) == owner(hwnd))


def activate(hwnd: int, timeout: float = 1.2) -> bool:
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)
    end = time.monotonic() + timeout
    while not same_app(foreground(), hwnd):
        if time.monotonic() > end:
            return False
        # Windows lets the program that sent the last input choose the front window; an empty event is enough.
        send(INPUT(type=0, mi=MOUSEINPUT(0, 0, 0, 0, 0, TAG)))
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.03)
    return True
