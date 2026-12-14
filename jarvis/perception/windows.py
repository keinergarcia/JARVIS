from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import time
from functools import lru_cache
from typing import Any

import psutil

from ..models import Monitor, WindowInfo
from ..util import clamp

# Per-monitor DPI awareness v2. Call before enumerating monitors.
try:  # pragma: no cover - platform guard
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

user32 = ctypes.WinDLL("user32", use_last_error=True)
shcore = ctypes.WinDLL("shcore", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", RECT),
        ("rcWork", RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", wintypes.WCHAR * 32),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


MONITORENUMPROC = ctypes.WINFUNCTYPE(
    wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(RECT), wintypes.LPARAM
)
user32.EnumDisplayMonitors.argtypes = [
    wintypes.HDC,
    ctypes.POINTER(RECT),
    MONITORENUMPROC,
    wintypes.LPARAM,
]
user32.EnumDisplayMonitors.restype = wintypes.BOOL
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.MonitorFromPoint.argtypes = [POINT, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HMONITOR
user32.WindowFromPoint.argtypes = [POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
shcore.GetDpiForMonitor.argtypes = [
    wintypes.HMONITOR,
    ctypes.c_int,
    ctypes.POINTER(wintypes.UINT),
    ctypes.POINTER(wintypes.UINT),
]
shcore.GetDpiForMonitor.restype = ctypes.c_long
dwmapi.DwmGetWindowAttribute.argtypes = [
    wintypes.HWND,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
]
dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

MONITORINFOF_PRIMARY = 0x00000001
DWMWA_CLOAKED = 14
SW_RESTORE = 9


def _dpi_for_monitor(handle: int) -> float:
    try:
        dpi_x = wintypes.UINT()
        dpi_y = wintypes.UINT()
        if shcore.GetDpiForMonitor(handle, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
            return round(dpi_x.value / 96.0, 3)
    except Exception:
        pass
    return 1.0


def get_monitors(use_cache: bool = False) -> list[Monitor]:
    if not use_cache:
        return list(_enumerate_monitors())
    return list(_get_monitors_cached(time.time() // 3))


@lru_cache(maxsize=8)
def _get_monitors_cached(_bucket: float) -> tuple[Monitor, ...]:
    return _enumerate_monitors()


def _enumerate_monitors() -> tuple[Monitor, ...]:
    monitors: list[Monitor] = []

    def callback(handle, _hdc, _rect, _data):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if not user32.GetMonitorInfoW(handle, ctypes.byref(info)):
            return True
        left, top = info.rcMonitor.left, info.rcMonitor.top
        right, bottom = info.rcMonitor.right, info.rcMonitor.bottom
        monitors.append(
            Monitor(
                index=len(monitors),
                device=info.szDevice,
                name=info.szDevice,
                x=left,
                y=top,
                width=max(1, right - left),
                height=max(1, bottom - top),
                primary=bool(info.dwFlags & MONITORINFOF_PRIMARY),
                scale=_dpi_for_monitor(handle),
            )
        )
        return True

    user32.EnumDisplayMonitors(0, None, MONITORENUMPROC(callback), 0)
    if not monitors:
        # Extremely unlikely on Windows, but keep the service coherent.
        monitors.append(
            Monitor(
                index=0,
                device="\\\\.\\DISPLAY1",
                name="Primary",
                x=0,
                y=0,
                width=max(1, user32.GetSystemMetrics(0)),
                height=max(1, user32.GetSystemMetrics(1)),
                primary=True,
            )
        )
    return tuple(monitors)


def monitor_for_point(x: int, y: int) -> int | None:
    handle = user32.MonitorFromPoint(POINT(int(x), int(y)), 2)  # MONITOR_DEFAULTTONEAREST
    for monitor in get_monitors(use_cache=True):
        info_handle = _monitor_handle(monitor.index)
        if info_handle == handle:
            return monitor.index
    # Fallback: bounding rectangle containment.
    for monitor in get_monitors():
        if monitor.x <= x < monitor.x + monitor.width and monitor.y <= y < monitor.y + monitor.height:
            return monitor.index
    return None


def _monitor_handle(index: int) -> int:
    handles: list[int] = []

    def callback(handle, _hdc, _rect, _data):
        handles.append(int(handle))
        return True

    user32.EnumDisplayMonitors(0, None, MONITORENUMPROC(callback), 0)
    return handles[index] if 0 <= index < len(handles) else 0


def monitor_for_rect(x: int, y: int, width: int, height: int) -> int | None:
    return monitor_for_point(x + width // 2, y + height // 2)


@lru_cache(maxsize=256)
def _process_name(pid: int) -> str:
    try:
        return psutil.Process(pid).name()
    except Exception:
        return f"pid:{pid}"


def _is_cloaked(hwnd: int) -> bool:
    try:
        cloaked = wintypes.DWORD()
        result = dwmapi.DwmGetWindowAttribute(
            hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
        )
        return result == 0 and cloaked.value != 0
    except Exception:
        return False


def window_from_hwnd(hwnd: int) -> WindowInfo | None:
    import win32con
    import win32gui
    import win32process

    try:
        title = win32gui.GetWindowText(hwnd) or ""
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        rect = win32gui.GetWindowRect(hwnd)
        x, y = rect[0], rect[1]
        width = max(0, rect[2] - rect[0])
        height = max(0, rect[3] - rect[1])
        try:
            exe = psutil.Process(pid).exe()
        except Exception:
            exe = ""
        return WindowInfo(
            hwnd=int(hwnd),
            title=title,
            process=_process_name(pid),
            pid=pid,
            exe=exe,
            x=x,
            y=y,
            width=width,
            height=height,
            monitor_index=monitor_for_rect(x, y, width, height),
            minimized=bool(win32gui.IsIconic(hwnd)),
        )
    except Exception:
        return None


def active_window() -> WindowInfo | None:
    import win32gui

    try:
        hwnd = win32gui.GetForegroundWindow()
    except Exception:
        return None
    if not hwnd:
        return None
    return window_from_hwnd(hwnd)


def list_windows(include_empty: bool = False) -> list[WindowInfo]:
    import win32con
    import win32gui

    windows: list[WindowInfo] = []

    def callback(hwnd, _lparam):
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            if _is_cloaked(hwnd):
                return True
            title = win32gui.GetWindowText(hwnd) or ""
            if not title and not include_empty:
                return True
            ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            if ex_style & win32con.WS_EX_TOOLWINDOW:
                return True
            info = window_from_hwnd(hwnd)
            if info and (info.width > 0 and info.height > 0):
                windows.append(info)
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(callback, None)
    except Exception:
        pass
    return windows


def find_window(
    title: str | None = None,
    process: str | None = None,
    *,
    exact: bool = False,
) -> WindowInfo | None:
    title_l = (title or "").casefold()
    process_l = (process or "").casefold()
    for window in list_windows():
        if title_l:
            haystack = window.title.casefold()
            if exact and haystack != title_l:
                continue
            if not exact and title_l not in haystack:
                continue
        if process_l and process_l not in window.process.casefold() and process_l not in window.exe.casefold():
            continue
        return window
    return None


def focus_window(hwnd: int) -> bool:
    import win32con
    import win32gui
    import win32process

    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, SW_RESTORE)
            time.sleep(0.08)
        if win32gui.GetForegroundWindow() == hwnd:
            return True
        current_thread = kernel32.GetCurrentThreadId()
        foreground = win32gui.GetForegroundWindow()
        foreground_thread, _ = win32process.GetWindowThreadProcessId(foreground) if foreground else (0, 0)
        target_thread, _ = win32process.GetWindowThreadProcessId(hwnd)
        attached_foreground = False
        attached_target = False
        try:
            if foreground_thread and foreground_thread != current_thread:
                attached_foreground = bool(user32.AttachThreadInput(current_thread, foreground_thread, True))
            if target_thread and target_thread != current_thread:
                attached_target = bool(user32.AttachThreadInput(current_thread, target_thread, True))
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
            user32.SetFocus(hwnd)
            time.sleep(0.12)
        except Exception:
            pass
        finally:
            if attached_target:
                user32.AttachThreadInput(current_thread, target_thread, False)
            if attached_foreground:
                user32.AttachThreadInput(current_thread, foreground_thread, False)
        if win32gui.GetForegroundWindow() == hwnd:
            return True
        try:
            user32.SwitchToThisWindow(hwnd, True)
            time.sleep(0.12)
        except Exception:
            pass
        return win32gui.GetForegroundWindow() == hwnd
    except Exception:
        return False


def screen_size() -> tuple[int, int]:
    monitors = get_monitors()
    left = min(m.x for m in monitors)
    top = min(m.y for m in monitors)
    right = max(m.x + m.width for m in monitors)
    bottom = max(m.y + m.height for m in monitors)
    return right - left, bottom - top


def virtual_screen_bounds() -> dict[str, int]:
    monitors = get_monitors()
    left = min(m.x for m in monitors)
    top = min(m.y for m in monitors)
    right = max(m.x + m.width for m in monitors)
    bottom = max(m.y + m.height for m in monitors)
    return {"x": left, "y": top, "width": right - left, "height": bottom - top}


def describe_workspace() -> dict[str, Any]:
    active = active_window()
    return {
        "monitors": [m.to_dict() for m in get_monitors()],
        "active_window": active.to_dict() if active else None,
        "virtual_bounds": virtual_screen_bounds(),
        "scale_hint": clamp(1.0, 0.5, 4.0),
    }


def root_window_at(x: int, y: int) -> int:
    try:
        hwnd = user32.WindowFromPoint(POINT(int(x), int(y)))
        if not hwnd:
            return 0
        return int(user32.GetAncestor(hwnd, 2) or hwnd)  # GA_ROOT
    except Exception:
        return 0


def cursor_position() -> dict[str, Any] | None:
    """Posición física del cursor y contexto inmediato (monitor/ventana)."""
    point = POINT()
    try:
        if not user32.GetCursorPos(ctypes.byref(point)):
            return None
    except Exception:
        return None
    x, y = int(point.x), int(point.y)
    monitors = get_monitors(use_cache=True)
    monitor = next(
        (
            item
            for item in monitors
            if item.x <= x < item.x + item.width and item.y <= y < item.y + item.height
        ),
        None,
    )
    if monitor is None:
        index = monitor_for_point(x, y)
        monitor = next((item for item in monitors if item.index == index), None)
    window = window_from_hwnd(root_window_at(x, y))
    return {
        "x": x,
        "y": y,
        "monitor_index": monitor.index if monitor else None,
        "monitor": monitor.to_dict() if monitor else None,
        "relative_x": x - monitor.x if monitor else None,
        "relative_y": y - monitor.y if monitor else None,
        "window": window.to_dict() if window else None,
    }


def get_own_pid() -> int:
    return psutil.Process().pid
