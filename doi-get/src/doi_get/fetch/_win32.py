"""user32 얇은 층(Windows 전용). window.py가 Windows에서만 가져온다."""

from __future__ import annotations

import ctypes
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes
from typing import Any

from .window import Rect, Window

SW_RESTORE = 9
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
HWND_TOPMOST = -1
WM_CLOSE = 0x0010
MONITOR_DEFAULTTONEAREST = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
# 모니터마다 DPI를 따로 보는 좌표(이 스레드에서만 잠깐 켠다)
DPI_PER_MONITOR_V2 = -4


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


_ENUM = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def _sig(fn: Any, args: list[Any], res: Any) -> None:
    fn.argtypes = args
    fn.restype = res


class Win32Api:
    """WindowApi: user32·kernel32를 그대로 부른다. 전역 windll의 argtypes는 건드리지 않는다."""

    def __init__(self) -> None:
        u = ctypes.WinDLL("user32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        H = wintypes.HWND
        _sig(u.EnumWindows, [_ENUM, wintypes.LPARAM], wintypes.BOOL)
        _sig(u.IsWindowVisible, [H], wintypes.BOOL)
        _sig(u.IsWindow, [H], wintypes.BOOL)
        _sig(u.IsIconic, [H], wintypes.BOOL)
        _sig(u.IsZoomed, [H], wintypes.BOOL)
        _sig(u.GetWindowTextLengthW, [H], ctypes.c_int)
        _sig(u.GetWindowTextW, [H, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int)
        _sig(u.GetWindowThreadProcessId, [H, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD)
        _sig(u.GetWindowRect, [H, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL)
        _sig(u.ShowWindow, [H, ctypes.c_int], wintypes.BOOL)
        _sig(
            u.SetWindowPos,
            [H, H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT],
            wintypes.BOOL,
        )
        _sig(u.SetForegroundWindow, [H], wintypes.BOOL)
        _sig(u.PostMessageW, [H, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], wintypes.BOOL)
        _sig(u.GetCursorPos, [ctypes.POINTER(wintypes.POINT)], wintypes.BOOL)
        _sig(u.MonitorFromPoint, [wintypes.POINT, wintypes.DWORD], wintypes.HMONITOR)
        _sig(u.GetMonitorInfoW, [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)], wintypes.BOOL)
        self._dpi_ctx = getattr(u, "SetThreadDpiAwarenessContext", None)
        if self._dpi_ctx is not None:
            _sig(self._dpi_ctx, [wintypes.HANDLE], wintypes.HANDLE)
        self._dpi_of = getattr(u, "GetDpiForWindow", None)
        if self._dpi_of is not None:
            _sig(self._dpi_of, [H], wintypes.UINT)
        _sig(k.OpenProcess, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], wintypes.HANDLE)
        _sig(
            k.QueryFullProcessImageNameW,
            [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)],
            wintypes.BOOL,
        )
        _sig(k.CloseHandle, [wintypes.HANDLE], wintypes.BOOL)
        self._u, self._k = u, k

    @contextmanager
    def _aware(self) -> Iterator[None]:
        """좌표를 실제 화소로 다루게 이 스레드만 잠깐 DPI 인식을 켠다."""
        old = None
        if self._dpi_ctx is not None:
            old = self._dpi_ctx(wintypes.HANDLE(DPI_PER_MONITOR_V2))
        try:
            yield
        finally:
            if old:
                self._dpi_ctx(old)

    def _path(self, hwnd: int) -> str:
        pid = wintypes.DWORD()
        self._u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = self._k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            n = wintypes.DWORD(len(buf))
            if not self._k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                return ""
            return buf.value
        finally:
            self._k.CloseHandle(h)

    def windows(self) -> list[Window]:
        found: list[Window] = []

        def each(hwnd: int, _: int) -> bool:
            u = self._u
            if not u.IsWindowVisible(hwnd):
                return True
            n = u.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            r = wintypes.RECT()
            u.GetWindowRect(hwnd, ctypes.byref(r))
            path = self._path(hwnd)
            name = path.replace("/", "\\").rsplit("\\", 1)[-1].lower()
            found.append(
                Window(int(hwnd), buf.value, name, r.right - r.left, r.bottom - r.top, path=path)
            )
            return True

        with self._aware():
            self._u.EnumWindows(_ENUM(each), 0)
        return found

    def show_normal(self, handle: int) -> None:
        # 최대화한 채 최소화된 창은 한 번 풀면 최대화로 돌아오므로 한 번 더 푼다
        for _ in range(2):
            if not (self._u.IsIconic(handle) or self._u.IsZoomed(handle)):
                return
            self._u.ShowWindow(handle, SW_RESTORE)

    def place_topmost(self, handle: int, left: int, top: int, width: int, height: int) -> None:
        with self._aware():
            ok = self._u.SetWindowPos(
                handle, wintypes.HWND(HWND_TOPMOST), left, top, width, height, SWP_SHOWWINDOW
            )
        if not ok:
            raise OSError(ctypes.get_last_error(), "SetWindowPos")

    def move(self, handle: int, left: int, top: int) -> None:
        flags = SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE
        with self._aware():
            self._u.SetWindowPos(handle, None, left, top, 0, 0, flags)

    def foreground(self, handle: int) -> None:
        # 다른 프로그램이 앞에 있으면 Windows가 거절할 수 있다. 맨 위(topmost)라 보이기는 한다
        self._u.SetForegroundWindow(handle)

    def cursor(self) -> tuple[int, int]:
        pt = wintypes.POINT()
        with self._aware():
            self._u.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def work_area(self, x: int, y: int) -> Rect:
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        with self._aware():
            mon = self._u.MonitorFromPoint(wintypes.POINT(x, y), MONITOR_DEFAULTTONEAREST)
            if not mon or not self._u.GetMonitorInfoW(mon, ctypes.byref(info)):
                raise OSError(ctypes.get_last_error(), "GetMonitorInfo")
        w = info.rcWork
        return w.left, w.top, w.right, w.bottom

    def rect(self, handle: int) -> Rect:
        r = wintypes.RECT()
        with self._aware():
            self._u.GetWindowRect(handle, ctypes.byref(r))
        return r.left, r.top, r.right, r.bottom

    def scale(self, handle: int) -> float:
        if self._dpi_of is None:
            return 1.0
        dpi = self._dpi_of(handle)
        return dpi / 96 if dpi else 1.0

    def exists(self, handle: int) -> bool:
        return bool(self._u.IsWindow(handle))

    def close(self, handle: int) -> None:
        # 키 입력이 아니라 창 메시지다. 그 창(탭 하나)만 닫힌다
        if not self._u.PostMessageW(handle, WM_CLOSE, 0, 0):
            raise OSError(ctypes.get_last_error(), "PostMessageW")
