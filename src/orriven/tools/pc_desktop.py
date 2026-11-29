"""Fast live desktop awareness & control (windows, screen capture, mouse, keyboard, clipboard)."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import os
import shutil
import struct
import subprocess
import sys
import time
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from orriven.core.config import SandboxSettings
from orriven.core.proc import run_subprocess

_SW_RESTORE = 9
_SW_MINIMIZE = 6
_SW_MAXIMIZE = 3
_WM_CLOSE = 0x0010
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002

_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1
_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_WHEEL = 0x0800
_MOUSEEVENTF_VIRTUALDESK = 0x4000
_MOUSEEVENTF_ABSOLUTE = 0x8000

_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004

_SRCCOPY = 0x00CC0020
_CAPTUREBLT = 0x40000000
_DIB_RGB_COLORS = 0

_VK_CODES: dict[str, int] = {
    "backspace": 0x08,
    "tab": 0x09,
    "enter": 0x0D,
    "return": 0x0D,
    "shift": 0x10,
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "menu": 0x12,
    "pause": 0x13,
    "capslock": 0x14,
    "esc": 0x1B,
    "escape": 0x1B,
    "space": 0x20,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "arrowleft": 0x25,
    "up": 0x26,
    "arrowup": 0x26,
    "right": 0x27,
    "arrowright": 0x27,
    "down": 0x28,
    "arrowdown": 0x28,
    "insert": 0x2D,
    "delete": 0x2E,
    "del": 0x2E,
    "win": 0x5B,
    "super": 0x5B,
    "cmd": 0x5B,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
}
_EXTENDED_VK = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2D, 0x2E, 0x5B}


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_uint32),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_uint16),
        ("wScan", ctypes.c_uint16),
        ("dwFlags", ctypes.c_uint32),
        ("time", ctypes.c_uint32),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_uint32),
        ("wParamL", ctypes.c_uint16),
        ("wParamH", ctypes.c_uint16),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("union", _INPUT_UNION)]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.c_uint32),
        ("biWidth", ctypes.c_int32),
        ("biHeight", ctypes.c_int32),
        ("biPlanes", ctypes.c_uint16),
        ("biBitCount", ctypes.c_uint16),
        ("biCompression", ctypes.c_uint32),
        ("biSizeImage", ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed", ctypes.c_uint32),
        ("biClrImportant", ctypes.c_uint32),
    ]


@dataclass(frozen=True)
class DesktopWindow:
    """Normalized open desktop window descriptor."""

    hwnd: int
    pid: int
    process: str
    title: str
    x: int
    y: int
    width: int
    height: int
    state: str
    focused: bool


def encode_png_rgb(width: int, height: int, rgb_bytes: bytes) -> bytes:
    """Encode tight 24-bit RGB scanlines into a standard PNG byte stream (pure stdlib)."""
    if width <= 0 or height <= 0:
        raise ValueError("PNG dimensions must be positive.")
    stride = width * 3
    if len(rgb_bytes) != stride * height:
        raise ValueError("RGB buffer length mismatch.")

    raw = bytearray((stride + 1) * height)
    mv = memoryview(rgb_bytes)
    row_out = stride + 1
    for y in range(height):
        dst_off = y * row_out
        raw[dst_off] = 0
        raw[dst_off + 1 : dst_off + row_out] = mv[y * stride : (y + 1) * stride]

    compressed = zlib.compress(bytes(raw), level=3)

    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag)
        crc = zlib.crc32(payload, crc) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"IDAT", compressed)
        + _chunk(b"IEND", b"")
    )


def _bgra_to_png(width: int, height: int, bgra_bytes: bytes) -> bytes:
    rgb = bytearray(width * height * 3)
    rgb[0::3] = bgra_bytes[2::4]
    rgb[1::3] = bgra_bytes[1::4]
    rgb[2::3] = bgra_bytes[0::4]
    return encode_png_rgb(width, height, bytes(rgb))


_WIN_CONFIGURED = False


def _is_windows() -> bool:
    """Return True when running on Windows."""
    return os.name == "nt"


def _ensure_win_dpi_aware() -> None:
    if not _is_windows():
        return
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return
    with contextlib.suppress(Exception):
        windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return
    with contextlib.suppress(Exception):
        windll.user32.SetProcessDPIAware()


def _win_apis() -> tuple[Any, Any, Any]:
    """Return Windows (user32, gdi32, kernel32) with 64-bit safe ctypes signatures."""
    global _WIN_CONFIGURED
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        raise RuntimeError("Windows ctypes windll API unavailable.")
    user32 = windll.user32
    gdi32 = windll.gdi32
    kernel32 = windll.kernel32
    if not _WIN_CONFIGURED:
        c_vp = ctypes.c_void_p
        c_u32 = ctypes.c_uint32
        c_i32 = ctypes.c_int32
        user32.GetForegroundWindow.restype = c_vp
        user32.IsWindowVisible.argtypes = [c_vp]
        user32.IsIconic.argtypes = [c_vp]
        user32.IsZoomed.argtypes = [c_vp]
        user32.GetWindowTextLengthW.argtypes = [c_vp]
        user32.GetWindowTextW.argtypes = [c_vp, ctypes.c_wchar_p, c_i32]
        user32.GetClassNameW.argtypes = [c_vp, ctypes.c_wchar_p, c_i32]
        user32.GetWindowRect.argtypes = [c_vp, ctypes.POINTER(_RECT)]
        user32.GetWindowThreadProcessId.argtypes = [c_vp, ctypes.POINTER(c_u32)]
        user32.ShowWindow.argtypes = [c_vp, c_i32]
        user32.BringWindowToTop.argtypes = [c_vp]
        user32.SetForegroundWindow.argtypes = [c_vp]
        user32.PostMessageW.argtypes = [c_vp, c_u32, ctypes.c_size_t, ctypes.c_ssize_t]
        user32.EnumWindows.argtypes = [c_vp, c_vp]
        user32.EnumChildWindows.argtypes = [c_vp, c_vp, c_vp]
        user32.GetDC.argtypes = [c_vp]
        user32.GetDC.restype = c_vp
        user32.ReleaseDC.argtypes = [c_vp, c_vp]
        user32.OpenClipboard.argtypes = [c_vp]
        user32.GetClipboardData.argtypes = [c_u32]
        user32.GetClipboardData.restype = c_vp
        user32.SetClipboardData.argtypes = [c_u32, c_vp]
        user32.SetClipboardData.restype = c_vp
        user32.SendInput.argtypes = [c_u32, c_vp, c_i32]

        gdi32.CreateCompatibleDC.argtypes = [c_vp]
        gdi32.CreateCompatibleDC.restype = c_vp
        gdi32.CreateCompatibleBitmap.argtypes = [c_vp, c_i32, c_i32]
        gdi32.CreateCompatibleBitmap.restype = c_vp
        gdi32.SelectObject.argtypes = [c_vp, c_vp]
        gdi32.SelectObject.restype = c_vp
        gdi32.DeleteObject.argtypes = [c_vp]
        gdi32.DeleteDC.argtypes = [c_vp]
        gdi32.BitBlt.argtypes = [c_vp, c_i32, c_i32, c_i32, c_i32, c_vp, c_i32, c_i32, c_u32]
        gdi32.GetDIBits.argtypes = [
            c_vp,
            c_vp,
            c_u32,
            c_u32,
            c_vp,
            ctypes.POINTER(_BITMAPINFOHEADER),
            c_u32,
        ]

        kernel32.OpenProcess.argtypes = [c_u32, ctypes.c_bool, c_u32]
        kernel32.OpenProcess.restype = c_vp
        kernel32.CloseHandle.argtypes = [c_vp]
        kernel32.QueryFullProcessImageNameW.argtypes = [
            c_vp,
            c_u32,
            ctypes.c_wchar_p,
            ctypes.POINTER(c_u32),
        ]
        kernel32.GlobalAlloc.argtypes = [c_u32, ctypes.c_size_t]
        kernel32.GlobalAlloc.restype = c_vp
        kernel32.GlobalLock.argtypes = [c_vp]
        kernel32.GlobalLock.restype = c_vp
        kernel32.GlobalUnlock.argtypes = [c_vp]
        kernel32.GlobalFree.argtypes = [c_vp]
        _WIN_CONFIGURED = True
    return (user32, gdi32, kernel32)


def _win_process_name(kernel32: Any, pid: int) -> str:
    if not pid:
        return ""
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf_len = ctypes.c_uint32(512)
        buf = ctypes.create_unicode_buffer(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(buf_len)):
            return Path(buf.value).name
    finally:
        kernel32.CloseHandle(handle)
    return ""


def _parse_vk(key_name: str) -> int:
    clean = key_name.strip().lower()
    if clean in _VK_CODES:
        return _VK_CODES[clean]
    if len(clean) == 1:
        ch = clean.upper()
        if "A" <= ch <= "Z" or "0" <= ch <= "9":
            return ord(ch)
        windll = getattr(ctypes, "windll", None)
        if windll is not None:
            vk = windll.user32.VkKeyScanW(ord(clean)) & 0xFF
            if vk != 0xFF:
                return int(vk)
    return 0


class DesktopTools:
    """Fast live host desktop window, screen, UI, input, and clipboard controller."""

    def __init__(
        self,
        *,
        sandbox: SandboxSettings | None = None,
        artifacts_dir: Path | None = None,
    ) -> None:
        self.sandbox = sandbox or SandboxSettings()
        self.artifacts_dir = artifacts_dir

    def is_enabled(self) -> bool:
        """Return True when live desktop GUI access is permitted."""
        return (
            self.sandbox.mode != "docker"
            and self.sandbox.allow_pc_access
            and self.sandbox.allow_pc_desktop
        )

    def _disabled_reason(self) -> str | None:
        if not self.is_enabled():
            return (
                "Tool error (pc_desktop): Live desktop control is disabled "
                "(sandbox isolation active)."
            )
        return None

    async def execute(
        self,
        action: str,
        *,
        window: str = "",
        hwnd: int | None = None,
        query: str = "",
        x: int | None = None,
        y: int | None = None,
        to_x: int | None = None,
        to_y: int | None = None,
        text: str = "",
        key: str = "",
        delta_y: int = -3,
        region: list[int] | None = None,
    ) -> str:
        """Dispatch a live PC desktop inspection or GUI control action."""
        blocked = self._disabled_reason()
        if blocked:
            return blocked

        act = action.strip().lower()
        if act == "windows":
            return await asyncio.to_thread(self._list_windows_text, query)
        if act == "focus_window":
            return await asyncio.to_thread(self._focus_window_text, window, hwnd)
        if act in ("minimize", "maximize", "restore", "close"):
            return await asyncio.to_thread(self._window_state_text, act, window, hwnd)
        if act == "window_action":
            sub = (query or text or "focus").strip().lower()
            if sub in ("minimize", "maximize", "restore", "close"):
                return await asyncio.to_thread(self._window_state_text, sub, window, hwnd)
            return await asyncio.to_thread(self._focus_window_text, window, hwnd)
        if act == "ui_children":
            return await asyncio.to_thread(self._ui_children_text, window, hwnd, query)
        if act == "screenshot":
            return await asyncio.to_thread(self._screenshot_sync, window, hwnd, region)
        if act == "clipboard_get":
            return await self._clipboard_get()
        if act == "clipboard_set":
            return await self._clipboard_set(text)
        if act in ("click", "double_click", "right_click", "move"):
            if x is None or y is None:
                return f"Tool error (pc_desktop): 'x' and 'y' are required for {act}."
            return await asyncio.to_thread(self._mouse_act_sync, act, window, hwnd, x, y)
        if act == "drag":
            if x is None or y is None or to_x is None or to_y is None:
                return "Tool error (pc_desktop): 'x', 'y', 'to_x', 'to_y' are required for drag."
            return await asyncio.to_thread(self._drag_sync, window, hwnd, x, y, to_x, to_y)
        if act == "scroll":
            return await asyncio.to_thread(self._scroll_sync, window, hwnd, x, y, delta_y)
        if act == "type_text":
            return await asyncio.to_thread(self._type_text_sync, window, hwnd, text)
        if act == "press_key":
            return await asyncio.to_thread(self._hotkey_sync, window, hwnd, key or text)
        if act == "hotkey":
            combo = key or text
            if not combo.strip():
                return "Tool error (pc_desktop): 'key' (e.g. 'ctrl+l') is required for hotkey."
            return await asyncio.to_thread(self._hotkey_sync, window, hwnd, combo)

        return (
            f"Tool error (pc_desktop): Unknown action '{action}'. Expected windows, "
            "focus_window, window_action, ui_children, screenshot, click, double_click, "
            "right_click, move, drag, scroll, type_text, press_key, hotkey, "
            "clipboard_get, or clipboard_set."
        )

    def _enum_windows_win(self) -> list[DesktopWindow]:
        if sys.platform != "win32":
            return []
        _ensure_win_dpi_aware()
        try:
            user32, _, kernel32 = _win_apis()
        except Exception:
            return []
        fg = int(user32.GetForegroundWindow() or 0)
        results: list[DesktopWindow] = []

        enum_proc_t = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _cb(handle: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(handle):
                return True
            length = user32.GetWindowTextLengthW(handle)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(handle, buf, length + 1)
            title = buf.value.strip()
            if not title:
                return True

            rect = _RECT()
            user32.GetWindowRect(handle, ctypes.byref(rect))
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w <= 0 or h <= 0:
                return True

            pid_val = ctypes.c_uint32(0)
            user32.GetWindowThreadProcessId(handle, ctypes.byref(pid_val))
            pid = int(pid_val.value)
            proc_name = _win_process_name(kernel32, pid)
            if user32.IsIconic(handle):
                st = "minimized"
            elif user32.IsZoomed(handle):
                st = "maximized"
            else:
                st = "normal"

            results.append(
                DesktopWindow(
                    hwnd=int(handle),
                    pid=pid,
                    process=proc_name,
                    title=title,
                    x=rect.left,
                    y=rect.top,
                    width=w,
                    height=h,
                    state=st,
                    focused=(int(handle) == fg),
                )
            )
            return True

        cb_ref = enum_proc_t(_cb)
        user32.EnumWindows(cb_ref, 0)
        return results

    def list_windows(self, query: str = "") -> list[DesktopWindow]:
        """Return currently open visible desktop windows."""
        q = query.strip().lower()
        items = self._enum_windows_win() if _is_windows() else self._enum_windows_posix()
        if q:
            items = [
                w
                for w in items
                if q in w.title.lower() or q in w.process.lower() or q == str(w.hwnd)
            ]
        return items

    def _enum_windows_posix(self) -> list[DesktopWindow]:
        if sys.platform == "darwin":
            if not shutil.which("osascript"):
                return []
            script = (
                'tell application "System Events" to get {name, title of every window} '
                "of (every process whose background only is false)"
            )
            res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
            if res.returncode != 0:
                return []
            return [
                DesktopWindow(
                    hwnd=idx + 1,
                    pid=0,
                    process=line.strip(),
                    title=line.strip(),
                    x=0,
                    y=0,
                    width=0,
                    height=0,
                    state="normal",
                    focused=(idx == 0),
                )
                for idx, line in enumerate(res.stdout.splitlines())
                if line.strip()
            ]
        if not shutil.which("wmctrl"):
            return []
        res = subprocess.run(["wmctrl", "-lpG"], capture_output=True, text=True)
        if res.returncode != 0:
            return []
        wins: list[DesktopWindow] = []
        for line in res.stdout.splitlines():
            parts = line.split(None, 8)
            if len(parts) < 9:
                continue
            wins.append(
                DesktopWindow(
                    hwnd=int(parts[0], 16),
                    pid=int(parts[2]),
                    process="",
                    title=parts[8],
                    x=int(parts[3]),
                    y=int(parts[4]),
                    width=int(parts[5]),
                    height=int(parts[6]),
                    state="normal",
                    focused=False,
                )
            )
        return wins

    def _resolve_window(self, window: str, hwnd: int | None) -> DesktopWindow | None:
        all_wins = self.list_windows()
        if hwnd is not None:
            for w in all_wins:
                if w.hwnd == hwnd:
                    return w
            return None
        q = window.strip().lower()
        if not q:
            for w in all_wins:
                if w.focused:
                    return w
            return all_wins[0] if all_wins else None
        exact = [w for w in all_wins if q == w.title.lower() or q == w.process.lower()]
        if exact:
            return exact[0]
        partial = [w for w in all_wins if q in w.title.lower() or q in w.process.lower()]
        return partial[0] if partial else None

    def _list_windows_text(self, query: str) -> str:
        wins = self.list_windows(query)
        if not wins:
            return "(no matching open windows)"
        lines = []
        for w in wins[:50]:
            mark = "*" if w.focused else " "
            lines.append(
                f"{mark} hwnd={w.hwnd}\t{w.process or 'app'}\tpid={w.pid}\t"
                f"rect=({w.x},{w.y},{w.width}x{w.height})\t{w.state}\t{w.title[:90]}"
            )
        return "\n".join(lines)

    def _focus_win_handle(self, handle: int) -> None:
        user32, _, kernel32 = _win_apis()
        if user32.IsIconic(handle):
            user32.ShowWindow(handle, _SW_RESTORE)
        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        cur_tid = kernel32.GetCurrentThreadId()
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(fg_tid, cur_tid, True))
        try:
            user32.BringWindowToTop(handle)
            user32.SetForegroundWindow(handle)
        finally:
            if attached:
                user32.AttachThreadInput(fg_tid, cur_tid, False)

    def _focus_window_text(self, window: str, hwnd: int | None) -> str:
        target = self._resolve_window(window, hwnd)
        if target is None:
            return f"Tool error (pc_desktop): No open window matched '{hwnd or window}'."
        if _is_windows():
            self._focus_win_handle(target.hwnd)
        elif sys.platform == "darwin" and target.process:
            if not shutil.which("osascript"):
                return "Tool error (pc_desktop): 'osascript' is unavailable to focus windows."
            subprocess.run(
                ["osascript", "-e", f'tell application "{target.process}" to activate'],
                check=False,
            )
        elif not _is_windows():
            if not shutil.which("wmctrl"):
                return "Tool error (pc_desktop): 'wmctrl' is not installed on Linux."
            subprocess.run(["wmctrl", "-ia", hex(target.hwnd)], check=False)
        return f"Focused window hwnd={target.hwnd} ({target.title})"

    def _window_state_text(self, act: str, window: str, hwnd: int | None) -> str:
        target = self._resolve_window(window, hwnd)
        if target is None:
            return f"Tool error (pc_desktop): No open window matched '{hwnd or window}'."
        if not _is_windows():
            return f"Window state '{act}' is currently implemented natively for Windows."
        user32, _, _ = _win_apis()
        if act == "close":
            user32.PostMessageW(target.hwnd, _WM_CLOSE, 0, 0)
            return f"Sent close request to window hwnd={target.hwnd} ({target.title})"
        sw_map = {"minimize": _SW_MINIMIZE, "maximize": _SW_MAXIMIZE, "restore": _SW_RESTORE}
        user32.ShowWindow(target.hwnd, sw_map[act])
        return f"Set window hwnd={target.hwnd} ({target.title}) -> {act}"

    def _ui_children_text(self, window: str, hwnd: int | None, query: str) -> str:
        target = self._resolve_window(window, hwnd)
        if target is None:
            return f"Tool error (pc_desktop): No open window matched '{hwnd or window}'."
        if sys.platform != "win32" or not _is_windows():
            return "Child control inspection requires Windows user32."
        user32, _, _ = _win_apis()
        q = query.strip().lower()
        rows: list[str] = [f"Parent: hwnd={target.hwnd} ({target.title})"]
        enum_proc_t = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        def _child_cb(ch: int, _lp: int) -> bool:
            if not user32.IsWindowVisible(ch):
                return True
            cls_buf = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(ch, cls_buf, 128)
            tlen = user32.GetWindowTextLengthW(ch)
            txt = ""
            if tlen > 0:
                tbuf = ctypes.create_unicode_buffer(min(tlen + 1, 256))
                user32.GetWindowTextW(ch, tbuf, min(tlen + 1, 256))
                txt = tbuf.value.strip()
            cls_name = cls_buf.value
            if q and q not in txt.lower() and q not in cls_name.lower():
                return True
            r = _RECT()
            user32.GetWindowRect(ch, ctypes.byref(r))
            rows.append(
                f"- child={ch}\t{cls_name}\trect=({r.left},{r.top},{r.right - r.left}x"
                f"{r.bottom - r.top})\t{txt[:80]}"
            )
            return len(rows) < 80

        cb_ref = enum_proc_t(_child_cb)
        user32.EnumChildWindows(target.hwnd, cb_ref, 0)
        return "\n".join(rows)

    def _capture_win_png(self, x: int, y: int, width: int, height: int) -> bytes:
        user32, gdi32, _ = _win_apis()
        hdc_screen = user32.GetDC(0)
        if not hdc_screen:
            raise RuntimeError("Screen capture unavailable on this session.")
        hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
        hbmp = gdi32.CreateCompatibleBitmap(hdc_screen, width, height)
        if not hdc_mem or not hbmp:
            if hbmp:
                gdi32.DeleteObject(hbmp)
            if hdc_mem:
                gdi32.DeleteDC(hdc_mem)
            user32.ReleaseDC(0, hdc_screen)
            raise RuntimeError("Failed to allocate compatible desktop capture bitmap.")

        old_obj = gdi32.SelectObject(hdc_mem, hbmp)
        try:
            ok = gdi32.BitBlt(
                hdc_mem, 0, 0, width, height, hdc_screen, x, y, _SRCCOPY | _CAPTUREBLT
            )
            if not ok:
                raise RuntimeError("BitBlt screen capture failed.")
            bmi = _BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            bmi.biWidth = width
            bmi.biHeight = -height  # top-down DIB
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = 0
            buf = ctypes.create_string_buffer(width * height * 4)
            scan = gdi32.GetDIBits(
                hdc_mem, hbmp, 0, height, buf, ctypes.byref(bmi), _DIB_RGB_COLORS
            )
            if scan == 0:
                raise RuntimeError("GetDIBits failed.")
            return _bgra_to_png(width, height, buf.raw)
        finally:
            gdi32.SelectObject(hdc_mem, old_obj)
            gdi32.DeleteObject(hbmp)
            gdi32.DeleteDC(hdc_mem)
            user32.ReleaseDC(0, hdc_screen)

    def _screenshot_sync(
        self, window: str, hwnd: int | None, region: list[int] | None
    ) -> str:
        _ensure_win_dpi_aware()
        x = y = width = height = 0
        out_dir = self.artifacts_dir or (Path.home() / ".orriven" / "screenshots")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"desktop_{int(time.time() * 1000)}.png"

        if _is_windows():
            if region and len(region) == 4:
                x, y, width, height = (int(v) for v in region)
            elif window or hwnd is not None:
                win = self._resolve_window(window, hwnd)
                if win is None:
                    return f"Tool error (pc_desktop): No open window matched '{hwnd or window}'."
                x, y, width, height = win.x, win.y, win.width, win.height
            else:
                try:
                    user32, _, _ = _win_apis()
                except Exception as exc:
                    return f"Tool error (pc_desktop): {exc}"
                x = int(user32.GetSystemMetrics(76))
                y = int(user32.GetSystemMetrics(77))
                width = int(user32.GetSystemMetrics(78)) or int(user32.GetSystemMetrics(0))
                height = int(user32.GetSystemMetrics(79)) or int(user32.GetSystemMetrics(1))
            try:
                png_bytes = self._capture_win_png(x, y, width, height)
            except Exception as exc:
                return f"Tool error (pc_desktop): {exc}"
            out_path.write_bytes(png_bytes)
            return (
                f"Captured desktop screenshot ({width}x{height} at {x},{y}, "
                f"{len(png_bytes)} bytes) -> {out_path}"
            )

        if sys.platform == "darwin":
            if not shutil.which("screencapture"):
                return "Tool error (pc_desktop): 'screencapture' is unavailable on macOS."
            cmd = ["screencapture", "-x"]
            if region and len(region) == 4:
                cmd.extend(["-R", ",".join(str(v) for v in region)])
            cmd.append(str(out_path))
            subprocess.run(cmd, check=True)
        else:
            if not shutil.which("scrot"):
                return "Tool error (pc_desktop): 'scrot' is not installed on Linux."
            subprocess.run(["scrot", str(out_path)], check=True)
        size = out_path.stat().st_size if out_path.is_file() else 0
        return f"Captured desktop screenshot ({size} bytes) -> {out_path}"

    def _resolve_xy(self, window: str, hwnd: int | None, x: int, y: int) -> tuple[int, int]:
        if window or hwnd is not None:
            win = self._resolve_window(window, hwnd)
            if win is None:
                raise RuntimeError(f"No open window matched '{hwnd or window}'.")
            if _is_windows():
                self._focus_win_handle(win.hwnd)
            return (win.x + x, win.y + y)
        return (x, y)

    def _win_send_inputs(self, items: list[_INPUT]) -> None:
        if not items:
            return
        user32, _, _ = _win_apis()
        arr = (_INPUT * len(items))(*items)
        sent = user32.SendInput(len(items), arr, ctypes.sizeof(_INPUT))
        if sent == 0:
            raise RuntimeError("Windows SendInput rejected desktop input.")

    def _win_mouse_abs(self, abs_x: int, abs_y: int) -> tuple[int, int]:
        user32, _, _ = _win_apis()
        vx = int(user32.GetSystemMetrics(76))
        vy = int(user32.GetSystemMetrics(77))
        vw = int(user32.GetSystemMetrics(78)) or int(user32.GetSystemMetrics(0)) or 1
        vh = int(user32.GetSystemMetrics(79)) or int(user32.GetSystemMetrics(1)) or 1
        nx = max(0, min(65535, round((abs_x - vx) * 65535 / max(1, vw - 1))))
        ny = max(0, min(65535, round((abs_y - vy) * 65535 / max(1, vh - 1))))
        return (nx, ny)

    def _mouse_event(self, flags: int, nx: int = 0, ny: int = 0, data: int = 0) -> _INPUT:
        return _INPUT(
            type=_INPUT_MOUSE,
            union=_INPUT_UNION(
                mi=_MOUSEINPUT(dx=nx, dy=ny, mouseData=data, dwFlags=flags, time=0, dwExtraInfo=0)
            ),
        )

    def _mouse_act_sync(
        self, act: str, window: str, hwnd: int | None, x: int, y: int
    ) -> str:
        _ensure_win_dpi_aware()
        abs_x, abs_y = self._resolve_xy(window, hwnd, x, y)
        if not _is_windows():
            if sys.platform != "darwin":
                if not shutil.which("xdotool"):
                    return "Tool error (pc_desktop): 'xdotool' is not installed on Linux."
                subprocess.run(["xdotool", "mousemove", str(abs_x), str(abs_y)], check=False)
                if act in ("click", "double_click", "right_click"):
                    btn = "3" if act == "right_click" else "1"
                    rep = ["--repeat", "2"] if act == "double_click" else []
                    subprocess.run(["xdotool", "click", *rep, btn], check=False)
            return f"Performed {act} at ({abs_x}, {abs_y})"

        nx, ny = self._win_mouse_abs(abs_x, abs_y)
        move_flag = _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK
        seq: list[_INPUT] = [self._mouse_event(move_flag, nx, ny)]
        if act == "click":
            seq.extend(
                [self._mouse_event(_MOUSEEVENTF_LEFTDOWN), self._mouse_event(_MOUSEEVENTF_LEFTUP)]
            )
        elif act == "double_click":
            seq.extend(
                [
                    self._mouse_event(_MOUSEEVENTF_LEFTDOWN),
                    self._mouse_event(_MOUSEEVENTF_LEFTUP),
                    self._mouse_event(_MOUSEEVENTF_LEFTDOWN),
                    self._mouse_event(_MOUSEEVENTF_LEFTUP),
                ]
            )
        elif act == "right_click":
            seq.extend(
                [self._mouse_event(_MOUSEEVENTF_RIGHTDOWN), self._mouse_event(_MOUSEEVENTF_RIGHTUP)]
            )
        self._win_send_inputs(seq)
        return f"Performed {act} at ({abs_x}, {abs_y})"

    def _drag_sync(
        self, window: str, hwnd: int | None, x: int, y: int, to_x: int, to_y: int
    ) -> str:
        _ensure_win_dpi_aware()
        ax, ay = self._resolve_xy(window, hwnd, x, y)
        bx, by = self._resolve_xy(window, hwnd, to_x, to_y)
        if not _is_windows():
            return f"Dragged ({ax}, {ay}) -> ({bx}, {by})"
        nx1, ny1 = self._win_mouse_abs(ax, ay)
        nx2, ny2 = self._win_mouse_abs(bx, by)
        move_flag = _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK
        self._win_send_inputs(
            [
                self._mouse_event(move_flag, nx1, ny1),
                self._mouse_event(_MOUSEEVENTF_LEFTDOWN),
                self._mouse_event(move_flag, nx2, ny2),
                self._mouse_event(_MOUSEEVENTF_LEFTUP),
            ]
        )
        return f"Dragged ({ax}, {ay}) -> ({bx}, {by})"

    def _scroll_sync(
        self, window: str, hwnd: int | None, x: int | None, y: int | None, delta_y: int
    ) -> str:
        _ensure_win_dpi_aware()
        seq: list[_INPUT] = []
        if x is not None and y is not None:
            ax, ay = self._resolve_xy(window, hwnd, x, y)
            if _is_windows():
                nx, ny = self._win_mouse_abs(ax, ay)
                seq.append(
                    self._mouse_event(
                        _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK,
                        nx,
                        ny,
                    )
                )
        elif window or hwnd is not None:
            self._focus_window_text(window, hwnd)

        if _is_windows():
            wheel_delta = int(delta_y * 120) & 0xFFFFFFFF
            seq.append(self._mouse_event(_MOUSEEVENTF_WHEEL, data=wheel_delta))
            self._win_send_inputs(seq)
        return f"Scrolled desktop wheel delta={delta_y}"

    def _key_input(
        self, vk: int, *, scan: int = 0, up: bool = False, unicode: bool = False
    ) -> _INPUT:
        flags = _KEYEVENTF_KEYUP if up else 0
        if unicode:
            flags |= _KEYEVENTF_UNICODE
        elif vk in _EXTENDED_VK:
            flags |= _KEYEVENTF_EXTENDEDKEY
        return _INPUT(
            type=_INPUT_KEYBOARD,
            union=_INPUT_UNION(
                ki=_KEYBDINPUT(
                    wVk=0 if unicode else vk,
                    wScan=scan,
                    dwFlags=flags,
                    time=0,
                    dwExtraInfo=0,
                )
            ),
        )

    def _type_text_sync(self, window: str, hwnd: int | None, text: str) -> str:
        if window or hwnd is not None:
            self._focus_window_text(window, hwnd)
        if not _is_windows():
            if sys.platform != "darwin":
                if not shutil.which("xdotool"):
                    return "Tool error (pc_desktop): 'xdotool' is not installed on Linux."
                subprocess.run(["xdotool", "type", "--clearmodifiers", text], check=False)
            return f"Typed {len(text)} character(s) on desktop."
        events: list[_INPUT] = []
        for ch in text:
            if ch == "\n":
                events.extend([self._key_input(0x0D), self._key_input(0x0D, up=True)])
            elif ch == "\t":
                events.extend([self._key_input(0x09), self._key_input(0x09, up=True)])
            else:
                code = ord(ch)
                events.extend(
                    [
                        self._key_input(0, scan=code, unicode=True),
                        self._key_input(0, scan=code, up=True, unicode=True),
                    ]
                )
        if events:
            self._win_send_inputs(events)
        return f"Typed {len(text)} character(s) on desktop."

    def _hotkey_sync(self, window: str, hwnd: int | None, combo: str) -> str:
        if window or hwnd is not None:
            self._focus_window_text(window, hwnd)
        parts = [p.strip() for p in combo.split("+") if p.strip()]
        if not _is_windows():
            if sys.platform != "darwin":
                if not shutil.which("xdotool"):
                    return "Tool error (pc_desktop): 'xdotool' is not installed on Linux."
                subprocess.run(["xdotool", "key", combo], check=False)
            return f"Sent key '{combo}' on desktop."
        vks = [_parse_vk(p) for p in parts]
        if any(v == 0 for v in vks) or not vks:
            return f"Tool error (pc_desktop): Unrecognized key sequence '{combo}'."
        seq = [self._key_input(vk) for vk in vks]
        seq.extend(self._key_input(vk, up=True) for vk in reversed(vks))
        self._win_send_inputs(seq)
        return f"Sent key '{combo}' on desktop."

    async def _clipboard_get(self) -> str:
        if not _is_windows():
            cmd = (
                ["pbpaste"]
                if sys.platform == "darwin"
                else ["xclip", "-o", "-selection", "clipboard"]
            )
            if not shutil.which(cmd[0]):
                return f"Tool error (pc_desktop): '{cmd[0]}' is not installed."
            res = await run_subprocess(cmd, timeout=3.0)
            return res.stdout.decode("utf-8", errors="replace")

        def _read_win() -> str:
            user32, _, kernel32 = _win_apis()
            if not user32.OpenClipboard(None):
                raise RuntimeError("Could not open Windows clipboard.")
            try:
                handle = user32.GetClipboardData(_CF_UNICODETEXT)
                if not handle:
                    return ""
                ptr = kernel32.GlobalLock(handle)
                if not ptr:
                    return ""
                try:
                    return ctypes.wstring_at(ptr)
                finally:
                    kernel32.GlobalUnlock(handle)
            finally:
                user32.CloseClipboard()

        return await asyncio.to_thread(_read_win)

    async def _clipboard_set(self, text: str) -> str:
        if not _is_windows():
            cmd = (
                ["pbcopy"]
                if sys.platform == "darwin"
                else ["xclip", "-i", "-selection", "clipboard"]
            )
            if not shutil.which(cmd[0]):
                return f"Tool error (pc_desktop): '{cmd[0]}' is not installed."
            await asyncio.to_thread(
                subprocess.run, cmd, input=text.encode("utf-8"), check=False
            )
            return f"Copied {len(text)} character(s) to clipboard."

        def _write_win() -> None:
            user32, _, kernel32 = _win_apis()
            encoded = (text + "\x00").encode("utf-16-le")
            h_mem = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(encoded))
            if not h_mem:
                raise RuntimeError("GlobalAlloc failed for clipboard.")
            ptr = kernel32.GlobalLock(h_mem)
            if not ptr:
                kernel32.GlobalFree(h_mem)
                raise RuntimeError("GlobalLock failed for clipboard.")
            try:
                ctypes.memmove(ptr, encoded, len(encoded))
            finally:
                kernel32.GlobalUnlock(h_mem)

            if not user32.OpenClipboard(None):
                kernel32.GlobalFree(h_mem)
                raise RuntimeError("Could not open Windows clipboard.")
            owned_by_os = False
            try:
                user32.EmptyClipboard()
                if not user32.SetClipboardData(_CF_UNICODETEXT, h_mem):
                    raise RuntimeError("SetClipboardData failed.")
                owned_by_os = True
            finally:
                user32.CloseClipboard()
                if not owned_by_os:
                    kernel32.GlobalFree(h_mem)

        await asyncio.to_thread(_write_win)
        return f"Copied {len(text)} character(s) to clipboard."
