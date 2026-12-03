"""Windows-native screenshot, UI Automation, and SendInput backend."""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import queue
import shutil
import struct
import subprocess
import threading
import time
import unicodedata
import zlib
from collections import deque
from ctypes import wintypes
from functools import lru_cache
from importlib import resources
from pathlib import Path

from ..errors import ToolError
from .backend import ComputerObservation, ElementReference, Rect, WindowInfo

_DWM_EXTENDED_FRAME_BOUNDS = 9
_DWM_CLOAKED = 14
_GWL_EXSTYLE = -20
_WS_EX_TRANSPARENT = 0x00000020
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_PW_RENDERFULLCONTENT = 2
_SRCCOPY = 0x00CC0020
_BI_RGB = 0
_DIB_RGB_COLORS = 0
_SM_XVIRTUALSCREEN = 76
_SM_YVIRTUALSCREEN = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79

_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_MIDDLEDOWN = 0x0020
_MOUSEEVENTF_MIDDLEUP = 0x0040
_MOUSEEVENTF_VIRTUALDESK = 0x4000
_MOUSEEVENTF_ABSOLUTE = 0x8000
_MOUSEEVENTF_WHEEL = 0x0800
_MOUSEEVENTF_HWHEEL = 0x1000
_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1
_KEYEVENTF_KEYUP = 0x0002
_KEYEVENTF_UNICODE = 0x0004

_DENIED_PROCESSES = frozenset(
    {
        "1password",
        "1passwordconsole",
        "bitwarden",
        "chatgpt",
        "clawd on desk",
        "cmd",
        "codex",
        "conhost",
        "dashlane",
        "explorer",
        "keepass",
        "keepassxc",
        "lastpass",
        "nvidia overlay",
        "openconsole",
        "powershell",
        "pwsh",
        "sechealthui",
        "systemsettings",
        "textinputhost",
        "windowsterminal",
        "wsl",
        "wt",
    }
)
_DENIED_TITLES = (
    "user account control",
    "windows security",
    "credential manager",
    "authentication required",
    "nvidia geforce overlay",
    "program manager",
    "sign in to",
)
_DENIED_KEYS = {
    "alt+f4",
    "control+shift+escape",
    "control+shift+esc",
    "control+alt+delete",
    "control+alt+del",
}
_MODIFIER_ALIASES = {
    "alt": ("Alt_L", 0x12),
    "alt_l": ("Alt_L", 0x12),
    "alt_r": ("Alt_R", 0x12),
    "control": ("Control_L", 0x11),
    "control_l": ("Control_L", 0x11),
    "control_r": ("Control_R", 0x11),
    "ctrl": ("Control_L", 0x11),
    "shift": ("Shift_L", 0x10),
    "shift_l": ("Shift_L", 0x10),
    "shift_r": ("Shift_R", 0x10),
}
_KEY_ALIASES = {
    "backspace": ("BackSpace", 0x08),
    "bksp": ("BackSpace", 0x08),
    "delete": ("Delete", 0x2E),
    "del": ("Delete", 0x2E),
    "down": ("Down", 0x28),
    "end": ("End", 0x23),
    "enter": ("Return", 0x0D),
    "escape": ("Escape", 0x1B),
    "esc": ("Escape", 0x1B),
    "home": ("Home", 0x24),
    "left": ("Left", 0x25),
    "pagedown": ("Next", 0x22),
    "pageup": ("Prior", 0x21),
    "return": ("Return", 0x0D),
    "right": ("Right", 0x27),
    "space": ("space", 0x20),
    "tab": ("Tab", 0x09),
    "up": ("Up", 0x26),
    "comma": ("comma", 0xBC),
    "period": ("period", 0xBE),
    "slash": ("slash", 0xBF),
    "semicolon": ("semicolon", 0xBA),
    "equal": ("equal", 0xBB),
    "minus": ("minus", 0xBD),
    "grave": ("grave", 0xC0),
    "leftbracket": ("bracketleft", 0xDB),
    "rightbracket": ("bracketright", 0xDD),
    "backslash": ("backslash", 0xDC),
    "apostrophe": ("apostrophe", 0xDE),
}


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("data",)
    _fields_ = [("type", wintypes.DWORD), ("data", _INPUTUNION)]


def _png(width: int, height: int, pixels: bytes) -> bytes:
    """Encode top-down RGB pixels as a PNG using only the standard library."""
    if width <= 0 or height <= 0 or len(pixels) != width * height * 3:
        raise ToolError("computer screenshot produced invalid pixel dimensions")

    def chunk(name: bytes, payload: bytes) -> bytes:
        body = name + payload
        return (
            struct.pack(">I", len(payload))
            + body
            + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
        )

    raw = bytearray()
    stride = width * 3
    for row in range(height):
        raw.append(0)
        start = row * stride
        raw.extend(pixels[start : start + stride])
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(bytes(raw), level=6))
        + chunk(b"IEND", b"")
    )


class WindowsComputerBackend:
    """Control target windows through UI Automation and Win32 input."""

    def __init__(self, *, max_screenshot_width: int = 1600) -> None:
        if os.name != "nt":
            raise ToolError("computer use is available on Windows only")
        self.max_screenshot_width = max(320, min(4096, max_screenshot_width))
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
        self._configure_signatures()
        self._enable_dpi_awareness()
        self._powershell = self._find_powershell()
        self._uia_script = resources.files(__package__).joinpath("windows_uia.ps1")
        self._uia_process: subprocess.Popen[str] | None = None
        self._uia_output: queue.Queue[str | None] | None = None
        self._uia_stderr: deque[str] = deque(maxlen=64)
        self._uia_lock = threading.Lock()

    def _configure_signatures(self) -> None:
        self._user32.GetSystemMetrics.argtypes = [ctypes.c_int]
        self._user32.GetSystemMetrics.restype = ctypes.c_int
        self._user32.IsWindowVisible.argtypes = [wintypes.HWND]
        self._user32.IsWindowVisible.restype = wintypes.BOOL
        self._user32.EnumWindows.argtypes = [
            ctypes.c_void_p,
            wintypes.LPARAM,
        ]
        self._user32.EnumWindows.restype = wintypes.BOOL
        self._user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        self._user32.GetWindowTextLengthW.restype = ctypes.c_int
        self._user32.GetWindowTextW.argtypes = [
            wintypes.HWND,
            wintypes.LPWSTR,
            ctypes.c_int,
        ]
        self._user32.GetWindowTextW.restype = ctypes.c_int
        get_window_long = getattr(
            self._user32,
            "GetWindowLongPtrW",
            self._user32.GetWindowLongW,
        )
        get_window_long.argtypes = [wintypes.HWND, ctypes.c_int]
        get_window_long.restype = ctypes.c_ssize_t
        self._get_window_long = get_window_long
        self._user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        ]
        self._user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self._user32.GetWindowRect.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(_RECT),
        ]
        self._user32.GetWindowRect.restype = wintypes.BOOL
        self._user32.IsIconic.argtypes = [wintypes.HWND]
        self._user32.IsIconic.restype = wintypes.BOOL
        self._user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        self._user32.ShowWindow.restype = wintypes.BOOL
        self._user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        self._user32.SetForegroundWindow.restype = wintypes.BOOL
        self._user32.GetForegroundWindow.argtypes = []
        self._user32.GetForegroundWindow.restype = wintypes.HWND
        self._user32.AttachThreadInput.argtypes = [
            wintypes.DWORD,
            wintypes.DWORD,
            wintypes.BOOL,
        ]
        self._user32.AttachThreadInput.restype = wintypes.BOOL
        self._user32.BringWindowToTop.argtypes = [wintypes.HWND]
        self._user32.BringWindowToTop.restype = wintypes.BOOL
        self._user32.SwitchToThisWindow.argtypes = [wintypes.HWND, wintypes.BOOL]
        self._user32.SwitchToThisWindow.restype = None
        self._user32.SendInput.argtypes = [
            wintypes.UINT,
            ctypes.POINTER(_INPUT),
            ctypes.c_int,
        ]
        self._user32.SendInput.restype = wintypes.UINT
        self._user32.GetDC.argtypes = [wintypes.HWND]
        self._user32.GetDC.restype = wintypes.HDC
        self._user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        self._user32.PrintWindow.argtypes = [
            wintypes.HWND,
            wintypes.HDC,
            wintypes.UINT,
        ]
        self._user32.PrintWindow.restype = wintypes.BOOL
        self._kernel32.OpenProcess.argtypes = [
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        ]
        self._kernel32.OpenProcess.restype = wintypes.HANDLE
        self._kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        self._kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32.CloseHandle.restype = wintypes.BOOL
        self._gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        self._gdi32.CreateCompatibleDC.restype = wintypes.HDC
        self._gdi32.CreateCompatibleBitmap.argtypes = [
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
        ]
        self._gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
        self._gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        self._gdi32.SelectObject.restype = wintypes.HGDIOBJ
        self._gdi32.BitBlt.argtypes = [
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.DWORD,
        ]
        self._gdi32.BitBlt.restype = wintypes.BOOL
        self._gdi32.StretchBlt.argtypes = [
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HDC,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.DWORD,
        ]
        self._gdi32.StretchBlt.restype = wintypes.BOOL
        self._gdi32.GetDIBits.argtypes = [
            wintypes.HDC,
            wintypes.HBITMAP,
            wintypes.UINT,
            wintypes.UINT,
            ctypes.c_void_p,
            ctypes.POINTER(_BITMAPINFO),
            wintypes.UINT,
        ]
        self._gdi32.GetDIBits.restype = ctypes.c_int
        self._gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        self._gdi32.DeleteObject.restype = wintypes.BOOL
        self._gdi32.DeleteDC.argtypes = [wintypes.HDC]
        self._gdi32.DeleteDC.restype = wintypes.BOOL
        self._dwmapi.DwmGetWindowAttribute.argtypes = [
            wintypes.HWND,
            wintypes.DWORD,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        self._dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

    def _enable_dpi_awareness(self) -> None:
        with contextlib.suppress(AttributeError, OSError):
            self._user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
            return
        with contextlib.suppress(AttributeError, OSError):
            ctypes.WinDLL("shcore").SetProcessDpiAwareness(2)
            return
        with contextlib.suppress(AttributeError, OSError):
            self._user32.SetProcessDPIAware()

    @staticmethod
    def _find_powershell() -> str:
        found = shutil.which("powershell.exe")
        if found:
            return found
        root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
        path = root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        if path.is_file():
            return str(path)
        raise ToolError("Windows PowerShell is unavailable for UI Automation")

    def list_windows(self) -> list[WindowInfo]:
        windows: list[WindowInfo] = []
        callback_type = ctypes.WINFUNCTYPE(
            wintypes.BOOL,
            wintypes.HWND,
            wintypes.LPARAM,
        )

        def collect(hwnd: int, _lparam: int) -> bool:
            info = self._window_info(hwnd)
            if info is not None:
                windows.append(info)
            return True

        callback = callback_type(collect)
        if not self._user32.EnumWindows(callback, 0):
            raise ToolError("Windows could not enumerate desktop windows")
        windows.sort(key=lambda item: (item.app.casefold(), item.title.casefold()))
        return windows

    def _window_info(self, hwnd: int) -> WindowInfo | None:
        if not hwnd or not self._user32.IsWindowVisible(hwnd):
            return None
        if self._user32.IsIconic(hwnd):
            return None
        extended_style = self._get_window_long(hwnd, _GWL_EXSTYLE)
        if extended_style & (
            _WS_EX_TRANSPARENT | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE
        ):
            return None
        cloaked = wintypes.DWORD()
        if (
            self._dwmapi.DwmGetWindowAttribute(
                hwnd,
                _DWM_CLOAKED,
                ctypes.byref(cloaked),
                ctypes.sizeof(cloaked),
            )
            == 0
            and cloaked.value
        ):
            return None
        length = self._user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return None
        title_buffer = ctypes.create_unicode_buffer(length + 1)
        self._user32.GetWindowTextW(hwnd, title_buffer, length + 1)
        title = title_buffer.value.strip()
        if not title:
            return None
        process_id = wintypes.DWORD()
        self._user32.GetWindowThreadProcessId(hwnd, ctypes.byref(process_id))
        process_path = self._process_path(process_id.value)
        app = (
            Path(process_path).stem.casefold()
            if process_path
            else f"pid-{process_id.value}"
        )
        if self._is_denied(app, title):
            return None
        bounds = self._window_bounds(hwnd)
        if bounds.width < 40 or bounds.height < 40:
            return None
        return WindowInfo(
            id=int(hwnd),
            app=app,
            process_id=int(process_id.value),
            title=title,
            bounds=bounds,
        )

    def _process_path(self, process_id: int) -> str:
        handle = self._kernel32.OpenProcess(
            _PROCESS_QUERY_LIMITED_INFORMATION,
            False,
            process_id,
        )
        if not handle:
            return ""
        try:
            size = wintypes.DWORD(32768)
            buffer = ctypes.create_unicode_buffer(size.value)
            if not self._kernel32.QueryFullProcessImageNameW(
                handle,
                0,
                buffer,
                ctypes.byref(size),
            ):
                return ""
            return buffer.value
        finally:
            self._kernel32.CloseHandle(handle)

    def _window_bounds(self, hwnd: int) -> Rect:
        rect = _RECT()
        if self._dwmapi.DwmGetWindowAttribute(
            hwnd,
            _DWM_EXTENDED_FRAME_BOUNDS,
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        ) != 0 and not self._user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return Rect(0, 0, 0, 0)
        return Rect(
            rect.left,
            rect.top,
            max(0, rect.right - rect.left),
            max(0, rect.bottom - rect.top),
        )

    @staticmethod
    def _is_denied(app: str, title: str) -> bool:
        normalized = app.casefold().removesuffix(".exe")
        if normalized in _DENIED_PROCESSES:
            return True
        lowered_title = title.casefold()
        return any(pattern in lowered_title for pattern in _DENIED_TITLES)

    def _require_window(self, window_id: int) -> WindowInfo:
        if isinstance(window_id, bool) or not isinstance(window_id, int):
            raise ToolError("window_id must be an integer")
        info = self._window_info(window_id)
        if info is None:
            raise ToolError("window is no longer available or is protected")
        return info

    def get_window(self, window_id: int) -> WindowInfo:
        return self._require_window(window_id)

    def open_url(self, url: str) -> None:
        if not url.lower().startswith(("http://", "https://")):
            raise ToolError("computer open_url accepts HTTP or HTTPS only")
        try:
            os.startfile(url)
        except (OSError, TypeError) as exc:
            raise ToolError(
                f"could not open URL in the default browser: {exc}"
            ) from exc

    def activate(self, window_id: int) -> None:
        self._activate_info(self._require_window(window_id))

    def _activate_info(self, info: WindowInfo) -> None:
        window_id = info.id
        if self._user32.IsIconic(window_id):
            self._user32.ShowWindow(window_id, 9)
        if self._user32.GetForegroundWindow() == window_id:
            return
        target_thread = self._user32.GetWindowThreadProcessId(window_id, None)
        foreground = self._user32.GetForegroundWindow()
        foreground_thread = (
            self._user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
        )
        attached = bool(
            foreground_thread
            and target_thread
            and foreground_thread != target_thread
            and self._user32.AttachThreadInput(
                foreground_thread,
                target_thread,
                True,
            )
        )
        try:
            for attempt in range(2):
                self._user32.BringWindowToTop(window_id)
                self._user32.SetForegroundWindow(window_id)
                if self._user32.GetForegroundWindow() != window_id:
                    self._user32.SwitchToThisWindow(window_id, True)
                if self._user32.GetForegroundWindow() != window_id:
                    # Windows grants SetForegroundWindow after the calling
                    # process receives input. Hold Alt across the call so
                    # releasing it cannot hand the foreground straight back.
                    self._send_inputs([self._virtual_input(0x12, up=False)])
                    try:
                        self._user32.SetForegroundWindow(window_id)
                    finally:
                        self._send_inputs([self._virtual_input(0x12, up=True)])
                if self._user32.GetForegroundWindow() == window_id:
                    break
                time.sleep(0.08 * (attempt + 1))
        finally:
            if attached:
                self._user32.AttachThreadInput(
                    foreground_thread,
                    target_thread,
                    False,
                )
        if self._user32.GetForegroundWindow() != window_id:
            raise ToolError(f"could not activate window {info.title!r}")

    def observe(
        self,
        window_id: int,
        *,
        max_depth: int,
        max_nodes: int,
        screenshot: bool = True,
    ) -> ComputerObservation:
        info = self._require_window(window_id)
        if self._user32.IsIconic(window_id):
            raise ToolError("restore the target window before observing it")
        image = b""
        width = info.bounds.width
        height = info.bounds.height
        if screenshot:
            image, width, height = self._capture_window(info)
        tree = self._uia(
            "observe",
            window_id,
            max_depth=max_depth,
            max_nodes=max_nodes,
        )
        elements: dict[int, ElementReference] = {}
        for raw in tree.get("elements", []):
            if not isinstance(raw, dict):
                continue
            index = raw.get("index")
            runtime_id = raw.get("runtime_id")
            bounds = raw.get("bounds")
            if not isinstance(index, int) or not isinstance(runtime_id, list):
                continue
            try:
                parsed_id = tuple(int(part) for part in runtime_id)
            except (TypeError, ValueError):
                continue
            element_bounds = None
            if isinstance(bounds, dict):
                element_bounds = Rect(
                    int(bounds.get("x", 0)),
                    int(bounds.get("y", 0)),
                    max(0, int(bounds.get("width", 0))),
                    max(0, int(bounds.get("height", 0))),
                )
            patterns = raw.get("patterns")
            elements[index] = ElementReference(
                index=index,
                runtime_id=parsed_id,
                name=str(raw.get("name") or ""),
                control_type=str(raw.get("control_type") or ""),
                bounds=element_bounds,
                patterns=tuple(str(item) for item in patterns if isinstance(item, str)),
                password=bool(raw.get("password")),
            )
        return ComputerObservation(
            window=info,
            screenshot=image,
            screenshot_width=width,
            screenshot_height=height,
            tree=str(tree.get("tree") or ""),
            focused_element=str(tree.get("focused_element") or ""),
            selected_text=str(tree.get("selected_text") or ""),
            elements=elements,
            tree_truncated=bool(tree.get("truncated")),
        )

    def _capture_window(self, info: WindowInfo) -> tuple[bytes, int, int]:
        width = info.bounds.width
        height = info.bounds.height
        if width <= 0 or height <= 0:
            raise ToolError("target window has no drawable area")
        scale = min(1.0, self.max_screenshot_width / width)
        out_width = max(1, round(width * scale))
        out_height = max(1, round(height * scale))
        screen_dc = self._user32.GetDC(None)
        if not screen_dc:
            raise ToolError("Windows could not open the desktop device context")
        memory_dc = self._gdi32.CreateCompatibleDC(screen_dc)
        bitmap = self._gdi32.CreateCompatibleBitmap(screen_dc, width, height)
        scaled_dc = 0
        scaled_bitmap = 0
        previous = 0
        previous_scaled = 0
        try:
            if not memory_dc or not bitmap:
                raise ToolError("Windows could not allocate a screenshot bitmap")
            previous = self._gdi32.SelectObject(memory_dc, bitmap)
            printed = self._user32.PrintWindow(
                info.id,
                memory_dc,
                _PW_RENDERFULLCONTENT,
            )
            if not printed and not self._gdi32.BitBlt(
                memory_dc,
                0,
                0,
                width,
                height,
                screen_dc,
                info.bounds.x,
                info.bounds.y,
                _SRCCOPY,
            ):
                raise ToolError("Windows could not capture the target window")
            target_dc = memory_dc
            target_bitmap = bitmap
            if (out_width, out_height) != (width, height):
                scaled_dc = self._gdi32.CreateCompatibleDC(screen_dc)
                scaled_bitmap = self._gdi32.CreateCompatibleBitmap(
                    screen_dc,
                    out_width,
                    out_height,
                )
                if not scaled_dc or not scaled_bitmap:
                    raise ToolError("Windows could not resize the screenshot")
                previous_scaled = self._gdi32.SelectObject(scaled_dc, scaled_bitmap)
                if not self._gdi32.StretchBlt(
                    scaled_dc,
                    0,
                    0,
                    out_width,
                    out_height,
                    memory_dc,
                    0,
                    0,
                    width,
                    height,
                    _SRCCOPY,
                ):
                    raise ToolError("Windows could not resize the screenshot")
                target_dc = scaled_dc
                target_bitmap = scaled_bitmap

            header = _BITMAPINFO()
            header.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
            header.bmiHeader.biWidth = out_width
            header.bmiHeader.biHeight = -out_height
            header.bmiHeader.biPlanes = 1
            header.bmiHeader.biBitCount = 32
            header.bmiHeader.biCompression = _BI_RGB
            length = out_width * out_height * 4
            buffer = ctypes.create_string_buffer(length)
            scanned = self._gdi32.GetDIBits(
                target_dc,
                target_bitmap,
                0,
                out_height,
                buffer,
                ctypes.byref(header),
                _DIB_RGB_COLORS,
            )
            if scanned != out_height:
                raise ToolError("Windows could not read the screenshot pixels")
            source = buffer.raw
            rgb = bytearray(out_width * out_height * 3)
            rgb[0::3] = source[2::4]
            rgb[1::3] = source[1::4]
            rgb[2::3] = source[0::4]
            encoded = _png(out_width, out_height, bytes(rgb))
            return encoded, out_width, out_height
        finally:
            if scaled_dc and previous_scaled:
                self._gdi32.SelectObject(scaled_dc, previous_scaled)
            if scaled_bitmap:
                self._gdi32.DeleteObject(scaled_bitmap)
            if scaled_dc:
                self._gdi32.DeleteDC(scaled_dc)
            if memory_dc and previous:
                self._gdi32.SelectObject(memory_dc, previous)
            if bitmap:
                self._gdi32.DeleteObject(bitmap)
            if memory_dc:
                self._gdi32.DeleteDC(memory_dc)
            if screen_dc:
                self._user32.ReleaseDC(None, screen_dc)

    def _uia(
        self,
        action: str,
        window_id: int,
        *,
        max_depth: int = 10,
        max_nodes: int = 1200,
        runtime_id: tuple[int, ...] | None = None,
        value: str | None = None,
        click_count: int = 1,
    ) -> dict[str, object]:
        request: dict[str, object] = {
            "action": action,
            "hwnd": window_id,
            "max_depth": max_depth,
            "max_nodes": max_nodes,
        }
        if runtime_id is not None:
            request["runtime_id"] = list(runtime_id)
        if value is not None:
            request["value"] = value
        request["click_count"] = click_count
        with self._uia_lock:
            process = self._uia_process
            if process is None or process.poll() is not None:
                self._stop_uia_worker()
                process = self._start_uia_worker()
            output = self._uia_output
            if process.stdin is None or output is None:
                self._stop_uia_worker()
                raise ToolError("Windows UI Automation worker did not start")
            try:
                process.stdin.write(
                    json.dumps(request, ensure_ascii=False, separators=(",", ":"))
                    + "\n"
                )
                process.stdin.flush()
            except (BrokenPipeError, OSError) as exc:
                detail = self._uia_worker_error()
                self._stop_uia_worker()
                raise ToolError(
                    f"Windows UI Automation worker failed: {detail or exc}"
                ) from exc
            try:
                stdout = output.get(timeout=20)
            except queue.Empty as exc:
                self._stop_uia_worker()
                raise ToolError(
                    "Windows UI Automation timed out; observe before retrying"
                ) from exc
            if stdout is None:
                detail = self._uia_worker_error()
                self._stop_uia_worker()
                raise ToolError(
                    f"Windows UI Automation worker stopped: {detail or 'no output'}"
                )
        try:
            payload = json.loads(stdout)
        except (ValueError, RecursionError) as exc:
            self._stop_uia_worker()
            raise ToolError("Windows UI Automation returned invalid JSON") from exc
        if not isinstance(payload, dict) or not payload.get("ok"):
            detail = payload.get("error") if isinstance(payload, dict) else payload
            raise ToolError(f"Windows UI Automation failed: {detail}")
        return payload

    def _start_uia_worker(self) -> subprocess.Popen[str]:
        command = [
            self._powershell,
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-Sta",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(self._uia_script),
            "-Worker",
        ]
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            raise ToolError(f"Windows UI Automation failed to start: {exc}") from exc
        output: queue.Queue[str | None] = queue.Queue()
        stderr: deque[str] = deque(maxlen=64)
        self._uia_process = process
        self._uia_output = output
        self._uia_stderr = stderr

        def read_stdout() -> None:
            try:
                try:
                    if process.stdout is not None:
                        for line in process.stdout:
                            output.put(line)
                except (OSError, ValueError):
                    pass
            finally:
                output.put(None)

        def read_stderr() -> None:
            try:
                if process.stderr is not None:
                    for line in process.stderr:
                        stderr.append(line.rstrip())
            except (OSError, ValueError):
                pass

        threading.Thread(
            target=read_stdout,
            name="minimalcode-uia-output",
            daemon=True,
        ).start()
        threading.Thread(
            target=read_stderr,
            name="minimalcode-uia-error",
            daemon=True,
        ).start()
        return process

    def _uia_worker_error(self) -> str:
        return "\n".join(self._uia_stderr)[-800:]

    def _stop_uia_worker(self) -> None:
        process = self._uia_process
        self._uia_process = None
        self._uia_output = None
        if process is None:
            return
        with contextlib.suppress(BrokenPipeError, OSError):
            if process.stdin is not None:
                process.stdin.close()
        try:
            if process.poll() is None:
                with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                    process.wait(timeout=0.2)
            if process.poll() is None:
                with contextlib.suppress(OSError):
                    process.terminate()
                with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                    process.wait(timeout=0.2)
            if process.poll() is None:
                with contextlib.suppress(OSError):
                    process.kill()
                with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                    process.wait(timeout=0.2)
        finally:
            for stream in (process.stdout, process.stderr):
                with contextlib.suppress(OSError):
                    if stream is not None:
                        stream.close()

    def close(self) -> None:
        self._stop_uia_worker()

    def invoke_element(
        self,
        window_id: int,
        runtime_id: tuple[int, ...],
        *,
        set_value: str | None = None,
    ) -> tuple[str, Rect | None]:
        info = self._require_window(window_id)
        self._activate_info(info)
        payload = self._uia(
            "set_value" if set_value is not None else "invoke",
            window_id,
            runtime_id=runtime_id,
            value=set_value,
        )
        mode = str(payload.get("mode") or "invoked")
        bounds = None
        raw = payload.get("bounds")
        if isinstance(raw, dict):
            bounds = Rect(
                int(raw.get("x", 0)) - info.bounds.x,
                int(raw.get("y", 0)) - info.bounds.y,
                max(0, int(raw.get("width", 0))),
                max(0, int(raw.get("height", 0))),
            )
        return mode, bounds

    def element_bounds(
        self,
        window_id: int,
        runtime_id: tuple[int, ...],
    ) -> Rect | None:
        info = self._require_window(window_id)
        payload = self._uia(
            "bounds",
            window_id,
            runtime_id=runtime_id,
        )
        raw = payload.get("bounds")
        if not isinstance(raw, dict):
            return None
        return Rect(
            int(raw.get("x", 0)) - info.bounds.x,
            int(raw.get("y", 0)) - info.bounds.y,
            max(0, int(raw.get("width", 0))),
            max(0, int(raw.get("height", 0))),
        )

    def click(
        self,
        window_id: int,
        x: int,
        y: int,
        *,
        click_count: int = 1,
        mouse_button: str = "left",
    ) -> None:
        info = self._require_window(window_id)
        if (
            isinstance(click_count, bool)
            or not isinstance(click_count, int)
            or not 1 <= click_count <= 3
        ):
            raise ToolError("click_count must be an integer from 1 to 3")
        buttons = {
            "left": (_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP),
            "l": (_MOUSEEVENTF_LEFTDOWN, _MOUSEEVENTF_LEFTUP),
            "right": (_MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP),
            "r": (_MOUSEEVENTF_RIGHTDOWN, _MOUSEEVENTF_RIGHTUP),
            "middle": (_MOUSEEVENTF_MIDDLEDOWN, _MOUSEEVENTF_MIDDLEUP),
            "m": (_MOUSEEVENTF_MIDDLEDOWN, _MOUSEEVENTF_MIDDLEUP),
        }
        if not isinstance(mouse_button, str):
            raise ToolError("mouse_button must be left, right, or middle")
        chosen = buttons.get(mouse_button.casefold())
        if chosen is None:
            raise ToolError("mouse_button must be left, right, or middle")
        screen_x, screen_y = self._point(info, x, y)
        self._activate_info(info)
        inputs = [self._absolute_mouse_input(screen_x, screen_y)]
        for _ in range(click_count):
            inputs.append(self._mouse_input(chosen[0], 0))
            inputs.append(self._mouse_input(chosen[1], 0))
        self._send_inputs(inputs)

    def move(self, window_id: int, x: int, y: int) -> None:
        info = self._require_window(window_id)
        screen_x, screen_y = self._point(info, x, y)
        self._activate_info(info)
        self._send_inputs([self._absolute_mouse_input(screen_x, screen_y)])

    def type_text(self, window_id: int, text: str) -> None:
        info = self._require_window(window_id)
        if not isinstance(text, str) or not text:
            raise ToolError("text must be a non-empty string")
        if any(unicodedata.category(char) in {"Cc", "Cs"} for char in text):
            raise ToolError("text cannot contain control characters; use key")
        if len(text.encode("utf-8")) > 20_000:
            raise ToolError("text exceeds the 20000-byte computer-use limit")
        self._activate_info(info)
        encoded = text.encode("utf-16-le", errors="surrogatepass")
        inputs: list[_INPUT] = []
        for offset in range(0, len(encoded), 2):
            code = int.from_bytes(encoded[offset : offset + 2], "little")
            inputs.append(self._unicode_input(code, up=False))
            inputs.append(self._unicode_input(code, up=True))
        self._send_inputs(inputs)

    def press_key(self, window_id: int, key: str) -> None:
        info = self._require_window(window_id)
        modifiers, main = self._parse_key(key)
        self._activate_info(info)
        inputs = [self._virtual_input(code, up=False) for _, code in modifiers]
        inputs.append(self._virtual_input(main, up=False))
        inputs.append(self._virtual_input(main, up=True))
        inputs.extend(
            self._virtual_input(code, up=True) for _, code in reversed(modifiers)
        )
        self._send_inputs(inputs)

    def scroll(
        self,
        window_id: int,
        x: int,
        y: int,
        scroll_x: int,
        scroll_y: int,
    ) -> None:
        info = self._require_window(window_id)
        screen_x, screen_y = self._point(info, x, y)
        self._activate_info(info)
        inputs = [self._absolute_mouse_input(screen_x, screen_y)]
        if scroll_y:
            inputs.append(self._mouse_input(_MOUSEEVENTF_WHEEL, scroll_y * 120))
        if scroll_x:
            inputs.append(self._mouse_input(_MOUSEEVENTF_HWHEEL, scroll_x * 120))
        self._send_inputs(inputs)

    def drag(
        self,
        window_id: int,
        from_x: int,
        from_y: int,
        to_x: int,
        to_y: int,
    ) -> None:
        info = self._require_window(window_id)
        start = self._point(info, from_x, from_y)
        end = self._point(info, to_x, to_y)
        self._activate_info(info)
        self._send_inputs(
            [
                self._absolute_mouse_input(*start),
                self._mouse_input(_MOUSEEVENTF_LEFTDOWN, 0),
            ]
        )
        try:
            distance = max(abs(end[0] - start[0]), abs(end[1] - start[1]))
            steps = max(4, min(24, round(distance / 80) + 1))
            movements: list[_INPUT] = []
            for index in range(1, steps + 1):
                x = round(start[0] + (end[0] - start[0]) * index / steps)
                y = round(start[1] + (end[1] - start[1]) * index / steps)
                movements.append(self._absolute_mouse_input(x, y))
            movements.append(self._mouse_input(_MOUSEEVENTF_LEFTUP, 0))
            self._send_inputs(movements)
        except BaseException:
            with contextlib.suppress(Exception):
                self._send_inputs([self._mouse_input(_MOUSEEVENTF_LEFTUP, 0)])
            raise

    @staticmethod
    def _point(info: WindowInfo, x: int, y: int) -> tuple[int, int]:
        if (
            isinstance(x, bool)
            or isinstance(y, bool)
            or not isinstance(x, int)
            or not isinstance(y, int)
        ):
            raise ToolError("coordinates must be integers")
        if not (0 <= x < info.bounds.width and 0 <= y < info.bounds.height):
            raise ToolError("coordinate is outside the target window")
        return info.bounds.x + x, info.bounds.y + y

    @staticmethod
    @lru_cache(maxsize=128)
    def _parse_key(key: str) -> tuple[list[tuple[str, int]], int]:
        if not isinstance(key, str) or not key.strip():
            raise ToolError("key must be a non-empty chord")
        parts = [part.strip() for part in key.split("+") if part.strip()]
        if not parts or len(parts) > 4:
            raise ToolError("key chord must contain 1 to 4 keys")
        normalized = "+".join(part.casefold() for part in parts)
        banned = {"meta", "win", "windows", "super", "os", "cmd", "command"}
        if any(part.casefold() in banned for part in parts):
            raise ToolError("the Windows/Meta key is not available to computer use")
        if normalized in _DENIED_KEYS:
            raise ToolError("that system-level key chord is not allowed")
        modifiers: list[tuple[str, int]] = []
        for part in parts[:-1]:
            alias = _MODIFIER_ALIASES.get(part.casefold())
            if alias is None:
                raise ToolError(f"unsupported modifier: {part}")
            modifiers.append(alias)
        modifier_codes = {code for _, code in modifiers}
        raw_main = parts[-1]
        main_alias = _KEY_ALIASES.get(raw_main.casefold())
        if main_alias is not None:
            main_code = main_alias[1]
        elif len(raw_main) == 1 and raw_main.isascii() and raw_main.isalnum():
            main_code = ord(raw_main.upper())
        elif raw_main.casefold().startswith("f"):
            try:
                number = int(raw_main[1:])
            except ValueError:
                number = 0
            if not 1 <= number <= 24:
                raise ToolError(f"unsupported key: {raw_main}")
            main_code = 0x70 + number - 1
        else:
            raise ToolError(f"unsupported key: {raw_main}")
        if main_code == 0x73 and 0x12 in modifier_codes:
            raise ToolError("Alt+F4 is not allowed")
        if main_code == 0x1B and 0x11 in modifier_codes:
            raise ToolError("Control+Escape system chords are not allowed")
        if main_code == 0x1B and {0x11, 0x10} <= modifier_codes:
            raise ToolError("Control+Shift+Escape is not allowed")
        if main_code == 0x2E and {0x11, 0x12} <= modifier_codes:
            raise ToolError("Control+Alt+Delete is not allowed")
        return modifiers, main_code

    def _unicode_input(self, code: int, *, up: bool) -> _INPUT:
        data = _INPUTUNION()
        data.ki = _KEYBDINPUT(0, code, _KEYEVENTF_UNICODE, 0, 0)
        if up:
            data.ki.dwFlags |= _KEYEVENTF_KEYUP
        return _INPUT(type=_INPUT_KEYBOARD, data=data)

    @staticmethod
    def _virtual_input(code: int, *, up: bool) -> _INPUT:
        data = _INPUTUNION()
        flags = _KEYEVENTF_KEYUP if up else 0
        data.ki = _KEYBDINPUT(code, 0, flags, 0, 0)
        return _INPUT(type=_INPUT_KEYBOARD, data=data)

    @staticmethod
    def _mouse_input(
        flags: int,
        data: int,
        dx: int = 0,
        dy: int = 0,
    ) -> _INPUT:
        mouse = _INPUTUNION()
        mouse.mi = _MOUSEINPUT(
            dx,
            dy,
            wintypes.DWORD(data & 0xFFFFFFFF),
            flags,
            0,
            0,
        )
        return _INPUT(type=_INPUT_MOUSE, data=mouse)

    def _absolute_mouse_input(self, x: int, y: int) -> _INPUT:
        left = self._user32.GetSystemMetrics(_SM_XVIRTUALSCREEN)
        top = self._user32.GetSystemMetrics(_SM_YVIRTUALSCREEN)
        width = self._user32.GetSystemMetrics(_SM_CXVIRTUALSCREEN)
        height = self._user32.GetSystemMetrics(_SM_CYVIRTUALSCREEN)
        if width <= 1 or height <= 1:
            raise ToolError("Windows returned invalid virtual screen dimensions")
        normalized_x = round((x - left) * 65535 / (width - 1))
        normalized_y = round((y - top) * 65535 / (height - 1))
        flags = _MOUSEEVENTF_MOVE | _MOUSEEVENTF_ABSOLUTE | _MOUSEEVENTF_VIRTUALDESK
        return self._mouse_input(
            flags,
            0,
            max(0, min(65535, normalized_x)),
            max(0, min(65535, normalized_y)),
        )

    def _send_inputs(self, inputs: list[_INPUT]) -> None:
        if not inputs:
            return
        for start in range(0, len(inputs), 128):
            batch = inputs[start : start + 128]
            array = (_INPUT * len(batch))(*batch)
            sent = self._user32.SendInput(
                len(batch),
                array,
                ctypes.sizeof(_INPUT),
            )
            if sent != len(batch):
                error = ctypes.get_last_error()
                raise ToolError(f"Windows rejected simulated input (error {error})")
