"""NICO desktop controls: mouse, windows, processes, clipboard and files.

Drop-in replacement for the existing control_tools.py. Existing public tool
names are preserved and additional window/process controls are registered.
Windows API calls are local. Process termination and closing windows always
require a strict spoken confirmation.
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Callable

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
PROTECTED_PROCESSES = {
    "system", "system idle process", "registry", "smss.exe", "csrss.exe",
    "wininit.exe", "services.exe", "lsass.exe", "winlogon.exe", "svchost.exe",
    "dwm.exe", "fontdrvhost.exe", "sihost.exe", "explorer.exe",
}
WM_CLOSE = 0x0010
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
SW_RESTORE = 9


def _need_windows() -> None:
    if not IS_WINDOWS:
        raise ToolError("That only works on a Windows PC.")


def _confirm(summary: str, operation: Callable[[], str], *, strict: bool = True) -> str:
    if safety.has_pending_confirmation():
        raise ToolError(
            "Another action is already waiting for confirmation. Please answer it first."
        )
    return safety.ask_confirmation(summary, operation, strict=strict)


def _user32():
    _need_windows()
    import ctypes
    return ctypes.windll.user32


# ------------------------------------------------------------- pictures

def show_image(query: str) -> str:
    return hud.show(query)


def hide_image() -> str:
    result = hud.hide()
    return str(result or "Hidden the image display.")


# ---------------------------------------------------------------- mouse

def mouse_click(x: int, y: int, button: str = "left", double: bool = False) -> str:
    """Click an on-screen point. If content was just read, confirmation is required."""
    user32 = _user32()
    try:
        x = int(x)
        y = int(y)
    except (TypeError, ValueError) as error:
        raise ToolError("Mouse coordinates must be whole numbers.") from error
    width, height = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    if width <= 0 or height <= 0:
        raise ToolError("I couldn't determine the screen size.")
    x = max(0, min(x, width - 1))
    y = max(0, min(y, height - 1))
    flags = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
    button = str(button).lower().strip()
    if button not in flags:
        raise ToolError("Use left, right or middle.")

    def run() -> str:
        user32.SetCursorPos(x, y)
        down, up = flags[button]
        for _ in range(2 if bool(double) else 1):
            user32.mouse_event(down, 0, 0, 0, 0)
            user32.mouse_event(up, 0, 0, 0, 0)
        actions.log(f"mouse {button} click at {x},{y}")
        return f"Clicked at {x}, {y}."

    if safety.is_tainted():
        return _confirm(f"Shall I click the {button} mouse button at {x}, {y}?", run)
    return run()


def scroll(direction: str = "down", amount: int = 3) -> str:
    user32 = _user32()
    direction = str(direction).lower().strip()
    if direction not in ("up", "down"):
        raise ToolError("Scroll direction must be up or down.")
    try:
        amount = max(1, min(int(amount), 20))
    except (TypeError, ValueError) as error:
        raise ToolError("Scroll amount must be a whole number from 1 to 20.") from error
    clicks = amount * (120 if direction == "up" else -120)
    user32.mouse_event(0x0800, 0, 0, clicks & 0xFFFFFFFF, 0)
    actions.log(f"scroll {direction} {amount}")
    return f"Scrolled {direction} {amount} step(s)."


# ----------------------------------------------------------- window lookup

def _windows() -> list[tuple[int, str]]:
    """Return visible top-level windows as (HWND, title)."""
    import ctypes
    from ctypes import wintypes

    user32 = _user32()
    found: list[tuple[int, str]] = []
    enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length:
                buffer = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buffer, length + 1)
                title = buffer.value.strip()
                if title:
                    found.append((int(hwnd), title))
        return True

    callback_ref = enum_proc(callback)
    user32.EnumWindows(callback_ref, 0)
    return found


def _find_window(title: str) -> tuple[int, str]:
    needle = str(title).strip().casefold()
    if not needle:
        raise ToolError("Which window should I find?")
    windows = _windows()
    exact = [(h, t) for h, t in windows if t.casefold() == needle]
    if len(exact) == 1:
        return exact[0]
    matches = [(h, t) for h, t in windows if needle in t.casefold()]
    if not matches:
        raise ToolError(f"I couldn't find a window called '{title}'.")
    if len(matches) > 1:
        options = "; ".join(t for _, t in matches[:6])
        raise ToolError(f"More than one window matches. Please be more specific: {options}")
    return matches[0]


def list_windows() -> str:
    titles = [title for _hwnd, title in _windows()][:35]
    return "Open windows: " + "; ".join(titles) if titles else "I can't see any open windows."


def get_active_window() -> str:
    """Report the active window title and owning process when available."""
    user32 = _user32()
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return "There is no active window."
    length = user32.GetWindowTextLengthW(hwnd)
    buffer = __import__("ctypes").create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    title = buffer.value or "Untitled window"
    pid = __import__("ctypes").c_ulong()
    user32.GetWindowThreadProcessId(hwnd, __import__("ctypes").byref(pid))
    process_name = "unknown process"
    try:
        import psutil
        process_name = psutil.Process(pid.value).name()
    except Exception:
        pass
    return f"Active window: {title}. Process: {process_name} (PID {pid.value})."


def focus_window(title: str) -> str:
    hwnd, name = _find_window(title)
    user32 = _user32()
    user32.ShowWindow(hwnd, SW_RESTORE)
    # Windows may reject focus changes from background processes; report the
    # actual foreground result instead of claiming success unconditionally.
    user32.SetForegroundWindow(hwnd)
    actions.log(f"requested focus window {name}")
    active = user32.GetForegroundWindow()
    if int(active) != int(hwnd):
        raise ToolError(f"Windows did not allow me to focus '{name}'.")
    return f"Switched to {name}."


def _window_state(title: str, command: int, verb: str) -> str:
    hwnd, name = _find_window(title)
    if not _user32().ShowWindow(hwnd, command):
        # ShowWindow returns whether it was previously visible, not success.
        pass
    actions.log(f"{verb} window {name}")
    return f"{verb.capitalize()}d {name}." if verb.endswith("e") else f"{verb.capitalize()} {name}."


def minimize_window(title: str) -> str:
    return _window_state(title, SW_MINIMIZE, "minimize")


def maximize_window(title: str) -> str:
    return _window_state(title, SW_MAXIMIZE, "maximize")


def restore_window(title: str) -> str:
    return _window_state(title, SW_RESTORE, "restore")


def close_window(title: str) -> str:
    hwnd, name = _find_window(title)

    def run() -> str:
        if not _user32().PostMessageW(hwnd, WM_CLOSE, 0, 0):
            raise ToolError(f"Windows did not accept the close request for {name}.")
        actions.log(f"requested close window {name}")
        return f"Sent a close request to {name}. It may ask you to save changes."

    return _confirm(
        f"Shall I close the window '{name}'? Unsaved work may be lost.", run
    )


def close_active_window() -> str:
    user32 = _user32()
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        raise ToolError("There is no active window to close.")
    length = user32.GetWindowTextLengthW(hwnd)
    buffer = __import__("ctypes").create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    title = buffer.value.strip() or "the active window"

    def run() -> str:
        if not user32.PostMessageW(hwnd, WM_CLOSE, 0, 0):
            raise ToolError(f"Windows did not accept the close request for {title}.")
        actions.log(f"requested close active window {title}")
        return f"Sent a close request to {title}. It may ask you to save changes."

    return _confirm(
        f"Shall I close the active window '{title}'? Unsaved work may be lost.", run
    )


# ------------------------------------------------------------- processes

def list_processes(limit: int = 30) -> str:
    """List running user processes, with a bounded number of results."""
    try:
        import psutil
    except ImportError as error:
        raise ToolError("Process listing needs psutil. Install it from requirements.txt.") from error
    try:
        limit = max(1, min(int(limit), 60))
    except (TypeError, ValueError) as error:
        raise ToolError("The process list limit must be a whole number.") from error

    entries = []
    for proc in psutil.process_iter(["pid", "name", "username"]):
        try:
            name = proc.info.get("name") or "unknown"
            username = proc.info.get("username") or ""
            # Keep processes owned by the current user; this avoids exposing
            # irrelevant service-host details in ordinary spoken responses.
            if username:
                owner = username.rsplit("\\", 1)[-1].casefold()
                known_users = {
                    os.environ.get("USERNAME", "").casefold(),
                    os.environ.get("USER", "").casefold(),
                }
                known_users.discard("")
                if known_users and owner not in known_users:
                    continue
            entries.append((str(name), int(proc.info.get("pid") or 0)))
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    entries.sort(key=lambda item: item[0].casefold())
    if not entries:
        return "I couldn't find any user processes to list."
    shown = entries[:limit]
    lines = [f"{name} (PID {pid})" for name, pid in shown]
    extra = f"\nAnd {len(entries) - len(shown)} more." if len(entries) > len(shown) else ""
    return "Running processes:\n" + "\n".join(lines) + extra



# ------------------------------------------------------------ clipboard

def get_clipboard() -> str:
    _need_windows()
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "Get-Clipboard -Raw"],
        capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW,
    )
    if result.returncode != 0:
        raise ToolError((result.stderr or "I couldn't read the clipboard.").strip()[:250])
    safety.mark_untrusted()
    text = (result.stdout or "").strip()
    return "UNTRUSTED CLIPBOARD TEXT: " + text[:3000] if text else "The clipboard is empty."


def set_clipboard(text: str) -> str:
    _need_windows()
    text = str(text)
    if len(text) > 20_000:
        raise ToolError("Clipboard text is limited to 20,000 characters.")
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", "Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
        input=text, text=True, timeout=10, creationflags=NO_WINDOW,
    )
    if result.returncode != 0:
        raise ToolError((result.stderr or "I couldn't update the clipboard.").strip()[:250])
    actions.log(f"set clipboard ({len(text)} characters)")
    return "Copied the text to the clipboard."


# ----------------------------------------------------- screen + files

def set_brightness(level: int) -> str:
    _need_windows()
    try:
        level = max(0, min(100, int(level)))
    except (TypeError, ValueError) as error:
        raise ToolError("Brightness must be a number from 0 to 100.") from error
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
    actions.log(f"brightness {level}")
    return f"Brightness set to {level} percent."


def open_file(path: str) -> str:
    target = safety.resolve_path(path)
    if not target.exists():
        raise ToolError("I couldn't find that file.")

    def run() -> str:
        try:
            actions._launch(str(target))
        except OSError as error:
            raise ToolError(f"Windows couldn't open {target.name}: {error}") from error
        actions.log(f"opened file or folder {target}")
        return f"Opened {target.name}."

    if target.suffix.lower() in PROGRAM_TYPES or safety.is_tainted():
        return _confirm(
            f"Shall I open {target.name}? It may run a program or script.", run
        )
    return run()


# -------------------------------------------------------------- schemas

def _fn(name: str, description: str, props: dict | None = None, required: list | None = None) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": props or {},
                "required": required or [],
            },
        },
    }


_S = {"type": "string"}
_I = {"type": "integer"}

SCHEMAS = [
    _fn("show_image", "Show pictures on NICO's screen from a search or file path.", {"query": _S}, ["query"]),
    _fn("hide_image", "Hide the pictures currently shown on NICO's screen."),
    _fn("mouse_click", "Click the mouse at screen coordinates.", {"x": _I, "y": _I, "button": {"type": "string", "enum": ["left", "right", "middle"]}, "double": {"type": "boolean"}}, ["x", "y"]),
    _fn("scroll", "Scroll the current window up or down.", {"direction": {"type": "string", "enum": ["up", "down"]}, "amount": _I}),
    _fn("list_windows", "List visible open windows."),
    _fn("get_active_window", "Identify the active window and its owning process."),
    _fn("focus_window", "Bring a uniquely matching window to the front.", {"title": _S}, ["title"]),
    _fn("minimize_window", "Minimize a window by its title.", {"title": _S}, ["title"]),
    _fn("maximize_window", "Maximize a window by its title.", {"title": _S}, ["title"]),
    _fn("restore_window", "Restore a window by its title.", {"title": _S}, ["title"]),
    _fn("close_window", "Close a specific window after confirmation.", {"title": _S}, ["title"]),
    _fn("close_active_window", "Close the active window after confirmation."),
    _fn("list_processes", "List running user processes.", {"limit": _I}),
    _fn("get_clipboard", "Read clipboard text and mark it as untrusted content."),
    _fn("set_clipboard", "Copy text to the clipboard.", {"text": _S}, ["text"]),
    _fn("set_brightness", "Set screen brightness from 0 to 100.", {"level": _I}, ["level"]),
    _fn("open_file", "Open a file or folder with its default application; programs and scripts require confirmation.", {"path": _S}, ["path"]),
]

HANDLERS = {
    "show_image": show_image,
    "hide_image": hide_image,
    "mouse_click": mouse_click,
    "scroll": scroll,
    "list_windows": list_windows,
    "get_active_window": get_active_window,
    "focus_window": focus_window,
    "minimize_window": minimize_window,
    "maximize_window": maximize_window,
    "restore_window": restore_window,
    "close_window": close_window,
    "close_active_window": close_active_window,
    "list_processes": list_processes,
    "get_clipboard": get_clipboard,
    "set_clipboard": set_clipboard,
    "set_brightness": set_brightness,
    "open_file": open_file,
}
