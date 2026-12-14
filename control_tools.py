"""More PC control: mouse, windows, clipboard, brightness, opening files, HUD pictures.

Same rules as the rest of NICO: harmless things run at once, risky things
(programs, anything triggered after reading outside content) wait for a
spoken yes.
"""

import subprocess
import sys

import actions
import hud
import safety
from safety import ToolError

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
IS_WINDOWS = sys.platform == "win32"
PROGRAM_TYPES = {
    ".exe", ".msi", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".scr", ".com",
    ".jar", ".lnk", ".reg", ".hta",
}


def _need_windows():
    if not IS_WINDOWS:
        raise ToolError("That only works on a Windows PC.")


# ------------------------------------------------------------- pictures

def show_image(query):
    return hud.show(query)


def hide_image():
    return hud.hide()


# ---------------------------------------------------------------- mouse

def mouse_click(x, y, button="left", double=False):
    _need_windows()
    import ctypes

    user32 = ctypes.windll.user32
    x = max(0, min(int(x), user32.GetSystemMetrics(0) - 1))
    y = max(0, min(int(y), user32.GetSystemMetrics(1) - 1))
    flags = {"left": (0x2, 0x4), "right": (0x8, 0x10), "middle": (0x20, 0x40)}
    if button not in flags:
        raise ToolError("Use left, right or middle.")

    def run():
        user32.SetCursorPos(x, y)
        down, up = flags[button]
        for _ in range(2 if double else 1):
            user32.mouse_event(down, 0, 0, 0, 0)
            user32.mouse_event(up, 0, 0, 0, 0)
        actions.log(f"mouse {button} click at {x},{y}")
        return f"Clicked at {x}, {y}."

    if safety.is_tainted():
        return safety.ask_confirmation(f"Shall I click at {x}, {y}?", run, strict=True)
    return run()


def scroll(direction="down", amount=3):
    _need_windows()
    import ctypes

    clicks = max(1, min(int(amount), 20)) * (120 if direction == "up" else -120)
    ctypes.windll.user32.mouse_event(0x0800, 0, 0, clicks & 0xFFFFFFFF, 0)
    return f"Scrolled {direction}."


# -------------------------------------------------------------- windows

def _windows():
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    found = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length:
                buffer = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buffer, length + 1)
                found.append((hwnd, buffer.value))
        return True

    user32.EnumWindows(enum_proc(callback), 0)
    return found


def list_windows():
    _need_windows()
    titles = [title for _hwnd, title in _windows()][:25]
    return "Open windows: " + "; ".join(titles) if titles else "I can't see any open windows."


def focus_window(title):
    _need_windows()
    import ctypes

    needle = str(title).lower().strip()
    if not needle:
        raise ToolError("Which window?")

    for hwnd, name in _windows():
        if needle in name.lower():
            user32 = ctypes.windll.user32
            user32.ShowWindow(hwnd, 9)  # restore if minimised
            user32.keybd_event(0x12, 0, 0, 0)  # an Alt tap lets focus move
            user32.keybd_event(0x12, 0, 2, 0)
            user32.SetForegroundWindow(hwnd)
            actions.log(f"focus window {name}")
            return f"Switched to {name}."
    raise ToolError(f"I couldn't find a window called '{title}'.")


def close_active_window():
    _need_windows()
    import winkeys

    title = winkeys.foreground_title() or "the active window"

    def run():
        winkeys.combo(winkeys.vk_for("alt"), winkeys.vk_for("f4"))
        actions.log(f"closed window {title}")
        return f"Closed {title}."

    return safety.ask_confirmation(
        f"Shall I close the window '{title}'? Unsaved work in it could be lost.", run
    )


# ------------------------------------------------------------ clipboard

def get_clipboard():
    _need_windows()
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "Get-Clipboard -Raw"],
        capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW,
    )
    safety.mark_untrusted()
    text = (result.stdout or "").strip()
    return "UNTRUSTED CLIPBOARD TEXT: " + text[:1500] if text else "The clipboard is empty."


def set_clipboard(text):
    _need_windows()
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
         "Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
        input=str(text)[:20000], text=True, timeout=10, creationflags=NO_WINDOW,
    )
    return "Copied to the clipboard."


# ----------------------------------------------------- screen + files

def set_brightness(level):
    _need_windows()
    level = max(0, min(100, int(level)))
    script = (
        "(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods)"
        f".WmiSetBrightness(1,{level})"
    )
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW,
    )
    if result.returncode != 0:
        raise ToolError("This screen doesn't allow brightness changes from software.")
    return f"Brightness set to {level} percent."


def open_file(path):
    target = safety.resolve_path(path)
    if not target.exists():
        raise ToolError("I couldn't find that file.")

    def run():
        actions._launch(str(target))
        return f"Opened {target.name}."

    if target.suffix.lower() in PROGRAM_TYPES or safety.is_tainted():
        return safety.ask_confirmation(
            f"Shall I open {target.name}? It may run a program.", run, strict=True
        )
    return run()


# -------------------------------------------------------------- schemas

def _fn(name, description, props=None, required=None):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": props or {}, "required": required or []}}}


_S = {"type": "string"}
_I = {"type": "integer"}

SCHEMAS = [
    _fn("show_image", "Show pictures on NICO's screen: a web image search for a subject, or a picture file path.",
        {"query": _S}, ["query"]),
    _fn("hide_image", "Hide the pictures currently shown on NICO's screen."),
    _fn("mouse_click", "Click the mouse at screen coordinates.",
        {"x": _I, "y": _I, "button": {"type": "string", "enum": ["left", "right", "middle"]},
         "double": {"type": "boolean"}}, ["x", "y"]),
    _fn("scroll", "Scroll the window under the mouse up or down.",
        {"direction": {"type": "string", "enum": ["up", "down"]}, "amount": _I}),
    _fn("list_windows", "List the open windows."),
    _fn("focus_window", "Bring a window to the front by part of its title.", {"title": _S}, ["title"]),
    _fn("close_active_window", "Close the window the user is using (asks to confirm first)."),
    _fn("get_clipboard", "Read the text on the clipboard."),
    _fn("set_clipboard", "Put text on the clipboard.", {"text": _S}, ["text"]),
    _fn("set_brightness", "Set the screen brightness from 0 to 100.", {"level": _I}, ["level"]),
    _fn("open_file", "Open a file or folder with its default app (asks first for programs).",
        {"path": _S}, ["path"]),
]

HANDLERS = {
    "show_image": show_image,
    "hide_image": hide_image,
    "mouse_click": mouse_click,
    "scroll": scroll,
    "list_windows": list_windows,
    "focus_window": focus_window,
    "close_active_window": close_active_window,
    "get_clipboard": get_clipboard,
    "set_clipboard": set_clipboard,
    "set_brightness": set_brightness,
    "open_file": open_file,
}
