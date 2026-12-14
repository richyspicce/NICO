"""Keyboard control through Windows (media keys, shortcuts, typing)."""

import struct
import sys
import time

from safety import ToolError

IS_WINDOWS = sys.platform == "win32"

VK = {
    "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "tab": 0x09,
    "enter": 0x0D, "esc": 0x1B, "backspace": 0x08, "left": 0x25, "up": 0x26,
    "right": 0x27, "down": 0x28, "pageup": 0x21, "pagedown": 0x22,
    "f5": 0x74, "plus": 0xBB, "minus": 0xBD,
    "volume_mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF,
    "next": 0xB0, "previous": 0xB1, "stop": 0xB2, "play_pause": 0xB3,
}

VK.update({f"f{i}": 0x6F + i for i in range(1, 13)})


def vk_for(name):
    name = str(name).lower()
    if name in VK:
        return VK[name]
    if len(name) == 1 and name.isalnum():
        return ord(name.upper())
    raise ToolError(f"Unknown key '{name}'.")


def require_windows():
    if not IS_WINDOWS:
        raise ToolError("That only works on a Windows PC.")


def key(vk, up=False):
    import ctypes

    ctypes.windll.user32.keybd_event(vk, 0, 2 if up else 0, 0)


def tap(vk, times=1):
    require_windows()
    for _ in range(times):
        key(vk)
        key(vk, up=True)
        time.sleep(0.01)


def combo(*vks):
    require_windows()
    for vk in vks:
        key(vk)
    for vk in reversed(vks):
        key(vk, up=True)


def foreground_title():
    """Title of the window you're currently using."""
    if not IS_WINDOWS:
        return ""
    import ctypes

    user32 = ctypes.windll.user32
    hwnd = user32.GetForegroundWindow()
    buffer = ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(hwnd, buffer, 256)
    return buffer.value


def send_text(text):
    """Type text into the active window (works for any language)."""
    require_windows()
    import ctypes
    from ctypes import wintypes

    pointer = ctypes.POINTER(ctypes.c_ulong)

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                    ("dwExtraInfo", pointer)]

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                    ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", pointer)]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                    ("wParamH", wintypes.WORD)]

    class UNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", UNION)]

    UNICODE, KEYUP = 0x0004, 0x0002
    data = text.replace("\r\n", "\n").encode("utf-16-le")
    units = struct.unpack(f"<{len(data) // 2}H", data)

    for unit in units:
        if unit == 10:
            tap(VK["enter"])
            continue
        events = (INPUT * 2)()
        for i, flags in enumerate((UNICODE, UNICODE | KEYUP)):
            events[i].type = 1
            events[i].u.ki = KEYBDINPUT(0, unit, flags, 0, None)
        ctypes.windll.user32.SendInput(2, ctypes.byref(events), ctypes.sizeof(INPUT))
        time.sleep(0.004)
