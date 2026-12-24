"""Notices the person: their mouse and keys, Esc pressed twice, and the global shortcut.

This reads Raw Input, which only gets a copy of each event. A low-level hook would sit in the path of every mouse move
on the computer and slow all of them down whenever Python is busy.
"""

from __future__ import annotations

import ctypes as C
import threading
import time
from collections.abc import Callable, Sequence
from ctypes import wintypes as W

from wingsuit import win32
from wingsuit.inputs import ALT, CTRL, ESC, SHIFT, WIN, parse_chord
from wingsuit.win32 import TAG, declare, kernel32, user32

WM_INPUT, WM_HOTKEY, WM_APP, WM_CLOSE, WM_DESTROY = 0x00FF, 0x0312, 0x8000, 0x0010, 0x0002
INPUT_SINK, RID_INPUT = 0x0100, 0x10000003
ESC_TWICE_S = 1.0
MOVED_PX = 12  # less than this in a quarter of a second is a bumped desk, not a person taking over

WNDPROC = C.WINFUNCTYPE(C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class WNDCLASSW(C.Structure):
    _fields_ = [("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", C.c_int), ("cbWndExtra", C.c_int),
                ("hInstance", W.HINSTANCE), ("hIcon", W.HICON), ("hCursor", W.HANDLE), ("hbrBackground", W.HBRUSH),
                ("lpszMenuName", W.LPCWSTR), ("lpszClassName", W.LPCWSTR)]


class RAWINPUTDEVICE(C.Structure):
    _fields_ = [("usUsagePage", W.USHORT), ("usUsage", W.USHORT), ("dwFlags", W.DWORD), ("hwndTarget", W.HWND)]


class RAWINPUTHEADER(C.Structure):
    _fields_ = [("dwType", W.DWORD), ("dwSize", W.DWORD), ("hDevice", W.HANDLE), ("wParam", W.WPARAM)]


class RAWMOUSE(C.Structure):
    _fields_ = [("usFlags", W.USHORT), ("_pad", W.USHORT), ("usButtonFlags", W.USHORT), ("usButtonData", W.USHORT),
                ("ulRawButtons", W.ULONG), ("lLastX", W.LONG), ("lLastY", W.LONG), ("ulExtraInformation", W.ULONG)]


class RAWKEYBOARD(C.Structure):
    _fields_ = [("MakeCode", W.USHORT), ("Flags", W.USHORT), ("Reserved", W.USHORT), ("VKey", W.USHORT),
                ("Message", W.UINT), ("ExtraInformation", W.ULONG)]


class _Data(C.Union):
    _fields_ = [("mouse", RAWMOUSE), ("keyboard", RAWKEYBOARD), ("_room", C.c_byte * 64)]


class RAWINPUT(C.Structure):
    _fields_ = [("header", RAWINPUTHEADER), ("data", _Data)]


class MSG(C.Structure):
    _fields_ = [("hwnd", W.HWND), ("message", W.UINT), ("wParam", W.WPARAM), ("lParam", W.LPARAM), ("time", W.DWORD),
                ("pt", W.POINT)]


declare(kernel32, "GetModuleHandleW", W.HMODULE, W.LPCWSTR)
declare(user32, "RegisterClassW", W.ATOM, C.POINTER(WNDCLASSW))
declare(user32, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int, C.c_int, C.c_int,
        W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID)
declare(user32, "DefWindowProcW", C.c_ssize_t, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
declare(user32, "DestroyWindow", W.BOOL, W.HWND)
declare(user32, "PostQuitMessage", None, C.c_int)
declare(user32, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
declare(user32, "GetMessageW", C.c_int, C.POINTER(MSG), W.HWND, W.UINT, W.UINT)
declare(user32, "DispatchMessageW", C.c_ssize_t, C.POINTER(MSG))
declare(user32, "RegisterRawInputDevices", W.BOOL, C.POINTER(RAWINPUTDEVICE), W.UINT, W.UINT)
declare(user32, "GetRawInputData", W.UINT, W.LPARAM, W.UINT, C.c_void_p, C.POINTER(W.UINT), W.UINT)
declare(user32, "RegisterHotKey", W.BOOL, W.HWND, C.c_int, W.UINT, W.UINT)
declare(user32, "UnregisterHotKey", W.BOOL, W.HWND, C.c_int)


class Watcher(threading.Thread):
    def __init__(self, on_stop: Callable[[], None], on_hotkey: Callable[[bool], None] = lambda down: None,
                 hotkeys: Sequence[str] = ()) -> None:
        super().__init__(name="wingsuit-watcher", daemon=True)
        self.on_stop, self.on_hotkey = on_stop, on_hotkey
        self.hotkeys = list(hotkeys)  # the first one no other program holds is used
        self.hotkey = ""
        self.last_input = 0.0  # when the person last pressed a key, clicked, or clearly moved the mouse
        self.last_click = (0.0, 0, 0, 0)  # when, where, and in which window
        self.ready = threading.Event()
        self.problem = "it has not started"  # why the person cannot be noticed, or "" while they can
        self._hwnd = 0
        self._esc_at, self._esc_down = 0.0, False
        self._moved, self._moved_since = 0, 0.0
        self._hot_vk = 0
        self._hot_down = False
        self._raw = RAWINPUT()

    # ---- the thread -------------------------------------------------------------------------------------------------
    def run(self) -> None:
        try:
            self._watch()
        finally:
            self.problem = self.problem or "it has ended"

    def _watch(self) -> None:
        self._proc = WNDPROC(self._message)  # kept: Windows holds only the pointer
        instance = kernel32.GetModuleHandleW(None)
        name = f"WingsuitWatcher{id(self):x}"
        user32.RegisterClassW(C.byref(WNDCLASSW(lpfnWndProc=self._proc, hInstance=instance, lpszClassName=name)))
        self._hwnd = user32.CreateWindowExW(0, name, None, 0, 0, 0, 0, 0, W.HWND(-3), None, instance, None)
        devices = (RAWINPUTDEVICE * 2)((1, 2, INPUT_SINK, self._hwnd), (1, 6, INPUT_SINK, self._hwnd))
        if user32.RegisterRawInputDevices(devices, 2, C.sizeof(RAWINPUTDEVICE)):
            self.problem = ""
        else:
            self.problem = f"Windows refused to report mouse and keyboard input (error {C.get_last_error()})"
        self._take_hotkey()
        self.ready.set()
        msg = MSG()
        while user32.GetMessageW(C.byref(msg), None, 0, 0) > 0:
            user32.DispatchMessageW(C.byref(msg))

    def stop(self) -> None:
        if self._hwnd:
            user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)

    def use_hotkeys(self, hotkeys: Sequence[str]) -> None:
        self.hotkeys = list(hotkeys)
        user32.PostMessageW(self._hwnd, WM_APP, 0, 0)

    def _take_hotkey(self) -> None:
        user32.UnregisterHotKey(self._hwnd, 1)
        self.hotkey, self._hot_vk = "", 0
        for text in self.hotkeys:
            keys = parse_chord(text)
            mods = sum(bit for vk, bit in ((ALT, 1), (CTRL, 2), (SHIFT, 4), (WIN, 8)) if vk in keys[:-1])
            if user32.RegisterHotKey(self._hwnd, 1, mods | 0x4000, keys[-1]):  # 0x4000: not again while held
                self.hotkey, self._hot_vk = text, keys[-1]
                return

    def _message(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        if message == WM_INPUT:
            size = W.UINT(C.sizeof(self._raw))
            got = user32.GetRawInputData(lparam, RID_INPUT, C.byref(self._raw), C.byref(size),
                                         C.sizeof(RAWINPUTHEADER))
            if got not in (0, 0xFFFFFFFF):
                if self._raw.header.dwType == 0:
                    self.mouse(self._raw.data.mouse)
                elif self._raw.header.dwType == 1:
                    self.key(self._raw.data.keyboard)
        elif message == WM_HOTKEY:
            self._hot_down = True
            self.on_hotkey(True)
        elif message == WM_APP:
            self._take_hotkey()
        elif message == WM_CLOSE:
            user32.DestroyWindow(hwnd)
            return 0
        elif message == WM_DESTROY:
            user32.PostQuitMessage(0)
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    # ---- what the person does ---------------------------------------------------------------------------------------
    def mouse(self, m: RAWMOUSE) -> None:
        if m.ulExtraInformation == TAG:
            return
        now = time.monotonic()
        if m.usButtonFlags:
            self.last_input = now
            if m.usButtonFlags & 0x0001:
                at = win32.cursor()
                self.last_click = (now, *at, win32.under(*at))
        if now - self._moved_since > 0.25:
            self._moved, self._moved_since = 0, now
        # A pen, a touch screen or a remote session reports positions instead of distances; any report is a move.
        self._moved += MOVED_PX + 1 if m.usFlags & 1 else abs(m.lLastX) + abs(m.lLastY)
        if self._moved > MOVED_PX:
            self.last_input = now

    def key(self, k: RAWKEYBOARD) -> None:
        if k.ExtraInformation == TAG:
            return
        now, up = time.monotonic(), bool(k.Flags & 1)
        self.last_input = now
        if up:
            if k.VKey == ESC:
                self._esc_down = False
            if self._hot_down and k.VKey == self._hot_vk:
                self._hot_down = False
                self.on_hotkey(False)
            return
        if k.VKey != ESC:
            self._esc_at = 0.0
        elif not self._esc_down:  # held down, a key repeats: that is one press
            self._esc_down = True
            if now - self._esc_at <= ESC_TWICE_S:
                self._esc_at = 0.0
                self.on_stop()
            else:
                self._esc_at = now

    def idle_for(self) -> float:
        return time.monotonic() - self.last_input
