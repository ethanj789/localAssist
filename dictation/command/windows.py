"""Win32 helpers: media keys, and focusing an app that is already running."""
from __future__ import annotations

import ctypes
import logging
import os
from ctypes import wintypes

log = logging.getLogger(__name__)

# Apps whose window belongs to a differently named helper process.
_HELPERS = {"steam.exe": "steamwebhelper.exe"}

_EXTENDED, _KEYUP = 0x1, 0x2
_UNASSIGNED_VK = 0xE8

_EnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32 = ctypes.WinDLL("user32")
_kernel32 = ctypes.WinDLL("kernel32")
_dwmapi = ctypes.WinDLL("dwmapi")
_user32.EnumWindows.argtypes = [_EnumProc, wintypes.LPARAM]
for _name in ("IsWindowVisible", "IsIconic", "SetForegroundWindow", "GetWindowTextLengthW"):
    getattr(_user32, _name).argtypes = [wintypes.HWND]
_user32.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
_user32.GetWindow.restype = wintypes.HWND
_user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_dwmapi.DwmGetWindowAttribute.argtypes = [
    wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]


def press_key(vk: int, times: int = 1) -> None:
    for _ in range(times):
        _user32.keybd_event(vk, 0, _EXTENDED, 0)
        _user32.keybd_event(vk, 0, _EXTENDED | _KEYUP, 0)


def focus_app(lnk_path: str) -> bool:
    """Bring the shortcut's app to the front. False if it has no window to show."""
    target = _shortcut_target(lnk_path)
    if not target.lower().endswith(".exe"):
        return False
    for hwnd, exe in _app_windows():  # z-order, so the most recent comes first
        if belongs_to(exe, target):
            return _activate(hwnd)
    return False


def belongs_to(exe: str, target: str) -> bool:
    """Whether a window's process `exe` is the app a shortcut to `target` starts.
    Updaters such as Discord's run the real exe from a versioned subfolder."""
    exe, target = os.path.normcase(exe), os.path.normcase(target)
    folder, name = os.path.split(target)
    return (exe.startswith(folder + os.sep)
            and os.path.basename(exe) in (name, _HELPERS.get(name)))


def _shortcut_target(lnk_path: str) -> str:
    try:
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        return win32com.client.Dispatch("WScript.Shell").CreateShortcut(lnk_path).TargetPath
    except Exception as exc:
        log.warning("[command] can't read shortcut %s: %s", lnk_path, exc)
        return ""


def _app_windows() -> list[tuple[int, str]]:
    """(hwnd, exe path) of each window that would show on the taskbar."""
    found: list[tuple[int, str]] = []

    def _visit(hwnd, _):
        cloaked = wintypes.DWORD()
        _dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if (_user32.IsWindowVisible(hwnd) and not cloaked.value
                and not _user32.GetWindow(hwnd, 4)                 # GW_OWNER
                and not _user32.GetWindowLongW(hwnd, -20) & 0x80   # WS_EX_TOOLWINDOW
                and _user32.GetWindowTextLengthW(hwnd)):
            found.append((hwnd, _window_exe(hwnd)))
        return True

    _user32.EnumWindows(_EnumProc(_visit), 0)
    return found


def _window_exe(hwnd) -> str:
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    handle = _kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        ok = _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        return buf.value if ok else ""
    finally:
        _kernel32.CloseHandle(handle)


def _activate(hwnd) -> bool:
    # Windows only lets the process that sent the last input take the foreground.
    press_key(_UNASSIGNED_VK)
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    return bool(_user32.SetForegroundWindow(hwnd))
