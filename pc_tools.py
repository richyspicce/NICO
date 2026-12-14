"""PC control tools that NICO's AI can call (Windows).

Every tool is a fixed, narrow action. There is deliberately no "run any
command", "type keystrokes" or "delete files outside workspace" tool: a
misheard word or a video playing nearby must never be able to damage
anything. Risky actions (closing apps, sleep, restart, shutdown, deleting
files in workspace) wait for a spoken "yes" first.
"""

import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, quote_plus, urlparse

import actions
import safety
from config import (
    BASE_DIR,
    CONTACTS,
    EXPORTS_DIR,
    NOTES_DIR,
    OWNER_PREFERRED_TITLE,
    USER_HOME,
    WORKSPACE_ROOTS,
)
from database import (
    forget_fact,
    list_facts,
    log_action,
    log_error,
    save_fact,
    save_note,
    search_facts,
)
from safety import (
    ToolError,
    ask_confirmation,
    classify_command,
    has_pending_confirmation,
    in_workspace,
    is_protected,
    is_sensitive,
    resolve_confirmation,
    resolve_path,
)

IS_WINDOWS = sys.platform == "win32"
TITLE = OWNER_PREFERRED_TITLE
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ------------------------------------------------------------ key presses

VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
VK_MEDIA_NEXT = 0xB0
VK_MEDIA_PREV = 0xB1
VK_MEDIA_STOP = 0xB2
VK_MEDIA_PLAY_PAUSE = 0xB3
VK_LWIN = 0x5B
VK_ALT = 0x12
VK_TAB = 0x09
VK_D = 0x44
VK_M = 0x4D


def _require_windows():
    if not IS_WINDOWS:
        raise ToolError("That only works on a Windows PC.")


def _key(vk, up=False):
    import ctypes

    ctypes.windll.user32.keybd_event(vk, 0, 2 if up else 0, 0)


def _tap(vk, times=1):
    _require_windows()
    for _ in range(times):
        _key(vk)
        _key(vk, up=True)
        time.sleep(0.01)


def _combo(*vks):
    _require_windows()
    for vk in vks:
        _key(vk)
    for vk in reversed(vks):
        _key(vk, up=True)


# ------------------------------------------------------------- the tools

def _clean_name(name):
    name = re.sub(r"[^a-z0-9 .+&'-]", " ", str(name).lower())
    name = re.sub(r"\s+", " ", name).strip()
    if not name or len(name) > 60:
        raise ToolError("I need a valid app name.")
    return name


def open_app(name):
    name = _clean_name(name)
    reply = actions.open_target(name)
    if reply is None:
        raise ToolError(f"I couldn't find an app or site called '{name}'.")
    log_action(f"open_app {name}")
    return reply


def open_website(site):
    site = str(site).strip()
    if re.match(r"^https?://", site, re.IGNORECASE):
        if not urlparse(site).netloc:
            raise ToolError("That web address isn't valid.")
        actions._open_url(site)
        log_action(f"open_website {site}")
        return f"Opened {site}."

    reply = actions.open_target(_clean_name(site), search_start_menu=False)
    if reply is None:
        raise ToolError(f"I don't know a site called '{site}'.")
    log_action(f"open_website {site}")
    return reply


def search_in_browser(query, site="google"):
    query = str(query).strip()
    if not query:
        raise ToolError("What should I search for?")

    if str(site).lower() == "youtube":
        url = "https://www.youtube.com/results?search_query=" + quote_plus(query)
    else:
        url = "https://www.google.com/search?q=" + quote_plus(query)

    actions._open_url(url)
    log_action(f"search {url}")
    return f"Opened a {site} search for '{query}'."


def media_control(action):
    keys = {
        "play_pause": VK_MEDIA_PLAY_PAUSE,
        "next": VK_MEDIA_NEXT,
        "previous": VK_MEDIA_PREV,
        "stop": VK_MEDIA_STOP,
    }
    if action not in keys:
        raise ToolError("Use play_pause, next, previous or stop.")
    _tap(keys[action])
    log_action(f"media {action}")
    return f"Sent '{action}' to whatever is playing (Spotify, YouTube, etc.)."


def set_volume(action, amount=None):
    if action == "mute":
        _tap(VK_VOLUME_MUTE)
        log_action("volume mute")
        return "Toggled mute."

    if action in ("up", "down"):
        steps = max(1, round(int(amount if amount is not None else 10) / 2))
        _tap(VK_VOLUME_UP if action == "up" else VK_VOLUME_DOWN, min(steps, 50))
        log_action(f"volume {action} {steps}")
        return f"Turned the volume {action}."

    if action == "set":
        if amount is None:
            raise ToolError("What volume level, from 0 to 100?")
        level = max(0, min(100, int(amount)))
        _tap(VK_VOLUME_DOWN, 50)  # each press is about 2%
        _tap(VK_VOLUME_UP, round(level / 2))
        log_action(f"volume set {level}")
        return f"Set the volume to about {level} percent."

    raise ToolError("Use up, down, mute or set.")


def spotify_search(query):
    query = str(query).strip()
    if not query:
        raise ToolError("What should I look up on Spotify?")

    try:
        actions._launch("spotify:search:" + quote(query))
        where = "the Spotify app"
    except OSError:
        actions._open_url("https://open.spotify.com/search/" + quote(query))
        where = "Spotify in your browser"

    log_action(f"spotify search {query}")
    return (
        f"Opened {where} on a search for '{query}'. I can't pick and start "
        "a specific track myself, but I can pause, resume, skip and go back."
    )


def whatsapp_message(contact, message):
    contact = str(contact).strip().lower()
    message = str(message).strip()

    number = {k.lower(): v for k, v in CONTACTS.items()}.get(contact)
    if number is None and re.fullmatch(r"\+?\d{7,15}", contact):
        number = contact
    if number is None:
        raise ToolError(
            f"I don't have a number for '{contact}'. Add them to CONTACTS "
            "in config.py."
        )

    number = re.sub(r"\D", "", str(number))
    text = quote(message)

    try:
        actions._launch(f"whatsapp://send?phone={number}&text={text}")
        where = "WhatsApp"
    except OSError:
        actions._open_url(f"https://wa.me/{number}?text={text}")
        where = "WhatsApp Web"

    log_action(f"whatsapp chat opened for {contact}")
    return (
        f"Opened the {where} chat with {contact} with the message ready. "
        "It has NOT been sent: the user must press Send themselves."
    )


def take_note(text):
    text = str(text).strip()
    if not text:
        raise ToolError("What should I note down?")
    if save_note(text) is None:
        raise ToolError("I couldn't save the note.")
    log_action(f"note: {text[:80]}")
    return f"Saved the note: {text}"


def read_notes():
    return actions._read_notes()


def system_status():
    import psutil

    parts = [
        f"CPU {psutil.cpu_percent(interval=0.4):.0f}% busy",
        f"memory {psutil.virtual_memory().percent:.0f}% used",
    ]

    try:
        disk = psutil.disk_usage(str(BASE_DIR))
        parts.append(f"disk {disk.percent:.0f}% full")
    except OSError:
        pass

    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    if battery is not None:
        state = "charging" if battery.power_plugged else "on battery"
        parts.append(f"battery {battery.percent:.0f}% ({state})")

    log_action("system_status")
    return "; ".join(parts) + "."


def take_screenshot():
    from PIL import ImageGrab

    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    path = EXPORTS_DIR / f"screenshot_{time.strftime('%Y%m%d_%H%M%S')}.png"
    ImageGrab.grab().save(path)
    log_action(f"screenshot {path}")
    return f"Saved a screenshot to {path}."


def open_folder(name):
    name = str(name).strip().lower()
    folders = {
        "downloads": USER_HOME / "Downloads",
        "documents": USER_HOME / "Documents",
        "desktop": USER_HOME / "Desktop",
        "pictures": USER_HOME / "Pictures",
        "music": USER_HOME / "Music",
        "videos": USER_HOME / "Videos",
        "notes": NOTES_DIR,
        "screenshots": EXPORTS_DIR,
        "nico": BASE_DIR,
    }
    if name not in folders:
        raise ToolError(
            "I can open: " + ", ".join(sorted(folders)) + "."
        )

    folders[name].mkdir(parents=True, exist_ok=True)
    actions._launch(str(folders[name]))
    log_action(f"open_folder {name}")
    return f"Opened your {name} folder."


def list_folder(name):
    """List files in a workspace folder."""
    name = str(name).strip().lower()
    folders = {
        "downloads": USER_HOME / "Downloads",
        "documents": USER_HOME / "Documents",
        "desktop": USER_HOME / "Desktop",
        "pictures": USER_HOME / "Pictures",
        "music": USER_HOME / "Music",
        "videos": USER_HOME / "Videos",
        "notes": NOTES_DIR,
        "screenshots": EXPORTS_DIR,
        "nico": BASE_DIR,
    }
    if name not in folders:
        raise ToolError(
            "I can list: " + ", ".join(sorted(folders)) + "."
        )

    path = folders[name]
    if not path.exists():
        return f"Your {name} folder doesn't exist yet."

    try:
        items = sorted(path.iterdir())
    except OSError as error:
        raise ToolError(f"I couldn't list that folder: {error}")

    if not items:
        return f"Your {name} folder is empty."

    lines = [f"{name} folder ({len(items)} items):"]
    for item in items[:50]:
        size = ""
        try:
            if item.is_file():
                size = f" ({item.stat().st_size:,} bytes)"
        except OSError:
            pass
        lines.append(f"  {'📁' if item.is_dir() else '📄'} {item.name}{size}")

    if len(items) > 50:
        lines.append(f"  ... and {len(items) - 50} more")

    log_action(f"list_folder {name}")
    return "\n".join(lines)


def read_file(path):
    """Read a text file from within the workspace."""
    path = resolve_path(path)
    if not in_workspace(path):
        raise ToolError("I can only read files within your workspace folders.")
    if is_sensitive(path):
        raise ToolError("That file might contain sensitive data.")
    if path.suffix.lower() in (".exe", ".dll", ".sys", ".bin", ".dat"):
        raise ToolError("I won't read binary files.")

    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        raise ToolError(f"I couldn't read that file: {error}")

    log_action(f"read_file {path}")
    return text[:5000]


def write_file(path, content, overwrite=False):
    """Write a text file within the workspace. Needs confirmation unless new."""
    path = resolve_path(path)
    if not in_workspace(path):
        raise ToolError("I can only write files within your workspace folders.")
    if is_protected(path):
        raise ToolError("I won't write to system folders.")
    if is_sensitive(path):
        raise ToolError("That path looks like it might be sensitive.")

    if path.exists() and not overwrite:
        def run():
            path.write_text(str(content), encoding="utf-8")
            log_action(f"write_file {path} (overwrite)")
            return f"Overwrote {path.name}."

        return ask_confirmation(
            f"'{path.name}' already exists. Overwrite it?", run, strict=True
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(content), encoding="utf-8")
    log_action(f"write_file {path}")
    return f"Saved {path.name}."


def delete_file(path):
    """Delete a file within the workspace. Needs confirmation."""
    path = resolve_path(path)
    if not in_workspace(path):
        raise ToolError("I can only delete files within your workspace folders.")
    if is_protected(path):
        raise ToolError("I won't delete from system folders.")

    def run():
        path.unlink()
        log_action(f"delete_file {path}")
        return f"Deleted {path.name}."

    return ask_confirmation(
        f"Delete '{path.name}' permanently?", run, strict=True
    )


def window_control(action):
    _require_windows()

    if action == "show_desktop":
        _combo(VK_LWIN, VK_D)
    elif action == "minimize_all":
        _combo(VK_LWIN, VK_M)
    elif action == "switch_window":
        _combo(VK_ALT, VK_TAB)
    elif action == "lock_screen":
        import ctypes

        ctypes.windll.user32.LockWorkStation()
    else:
        raise ToolError(
            "Use show_desktop, minimize_all, switch_window or lock_screen."
        )

    log_action(f"window {action}")
    return f"Done: {action.replace('_', ' ')}."


# Programs NICO will never close, even when asked.
PROTECTED = {
    "explorer", "python", "pythonw", "system", "svchost", "winlogon",
    "csrss", "wininit", "services", "lsass", "dwm", "smss", "taskmgr",
}


def close_app(name):
    import psutil

    term = _clean_name(name).replace(".exe", "")
    found = {}

    for proc in psutil.process_iter(["name"]):
        try:
            exe = (proc.info["name"] or "").lower().replace(".exe", "")
        except psutil.Error:
            continue
        if exe and term.replace(" ", "") in exe.replace(" ", ""):
            if exe in PROTECTED:
                raise ToolError(f"I won't close {exe}.")
            found.setdefault(exe, []).append(proc)

    if not found:
        raise ToolError(f"I couldn't find '{term}' running.")

    names = ", ".join(sorted(found))

    def run():
        closed = 0
        for procs in found.values():
            for proc in procs:
                try:
                    proc.terminate()
                    closed += 1
                except psutil.Error:
                    pass
        log_action(f"close_app {names}")
        return f"Closed {names}, {TITLE}."

    return ask_confirmation(
        f"Shall I close {names}? Unsaved work in it could be lost.", run
    )


def power(action):
    _require_windows()

    if action == "cancel":
        subprocess.run(["shutdown", "/a"], creationflags=actions.NO_WINDOW)
        log_action("power cancel")
        return "Cancelled the pending shutdown or restart."

    if action == "sleep":
        def run():
            log_action("power sleep")
            subprocess.Popen(
                ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"],
                creationflags=actions.NO_WINDOW,
            )
            return f"Going to sleep, {TITLE}."

        return ask_confirmation("Shall I put the PC to sleep?", run)

    if action in ("restart", "shutdown"):
        flag = "/r" if action == "restart" else "/s"

        def run():
            log_action(f"power {action}")
            subprocess.run(
                ["shutdown", flag, "/t", "15"],
                creationflags=actions.NO_WINDOW,
            )
            return (
                f"The PC will {action} in 15 seconds, {TITLE}. "
                "Say 'cancel shutdown' to stop it."
            )

        return ask_confirmation(f"Shall I {action} the PC?", run)

    raise ToolError("Use sleep, restart, shutdown or cancel.")


def look_through_camera():
    def run():
        import camera_client

        return camera_client.analyze_camera()

    return ask_confirmation(
        "Shall I take one photo with the camera and send it to Groq's cloud "
        "to describe it? It won't be saved.",
        run,
    )


def pending_summary():
    return safety.pending_summary()


def current_time():
    now = datetime.now().astimezone()
    return (
        f"It's {now.strftime('%I:%M %p').lstrip('0')} on {now.strftime('%A')}, "
        f"{now.day} {now.strftime('%B %Y')}."
    )


def run_command(command):
    """Run a shell command. Only read-only commands allowed freely; others need confirmation."""
    if not IS_WINDOWS:
        raise ToolError("Shell commands only work on Windows.")

    level, reason = classify_command(command)
    if level == "blocked":
        raise ToolError(f"Blocked: {reason}.")
    if level == "readonly":
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW
            )
            out = (result.stdout or "").strip()
            err = (result.stderr or "").strip()
            log_action(f"run_command (readonly) {command[:80]}")
            return out or err or "(no output)"
        except subprocess.TimeoutExpired:
            raise ToolError("Command timed out.")
        except Exception as error:
            raise ToolError(f"Command failed: {error}")

    # confirm level
    def run():
        try:
            result = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW
            )
            out = (result.stdout or "").strip()
            err = (result.stderr or "").strip()
            log_action(f"run_command {command[:80]}")
            return out or err or "(no output)"
        except subprocess.TimeoutExpired:
            raise ToolError("Command timed out.")
        except Exception as error:
            raise ToolError(f"Command failed: {error}")

    return ask_confirmation(
        f"Run this command? `{command[:200]}`", run, strict=True
    )


# ------------------------------------------------------- tool definitions

def _tool(name, description, properties=None, required=None):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties or {},
                "required": required or [],
            },
        },
    }


_STR = {"type": "string"}
_INT = {"type": "integer"}
_BOOL = {"type": "boolean"}

TOOL_SCHEMAS = [
    _tool("open_app", "Open an app on the PC by name (Notepad, Spotify, WhatsApp, VS Code, Chrome...).",
          {"name": _STR}, ["name"]),
    _tool("open_website", "Open a website by name (youtube, gmail) or full URL.",
          {"site": _STR}, ["site"]),
    _tool("search_in_browser", "Open a Google or YouTube search in the browser.",
          {"query": _STR, "site": {"type": "string", "enum": ["google", "youtube"]}}, ["query"]),
    _tool("media_control", "Play/pause, skip or go back on whatever media is playing (Spotify, YouTube...).",
          {"action": {"type": "string", "enum": ["play_pause", "next", "previous", "stop"]}}, ["action"]),
    _tool("set_volume", "Change the PC volume.",
          {"action": {"type": "string", "enum": ["up", "down", "mute", "set"]},
           "amount": {"type": "integer", "description": "Percent: change size, or the level for 'set'."}},
          ["action"]),
    _tool("spotify_search", "Open Spotify on a search for a song, artist or playlist.",
          {"query": _STR}, ["query"]),
    _tool("whatsapp_message", "Open a WhatsApp chat with a saved contact and a message ready. It does not send.",
          {"contact": _STR, "message": _STR}, ["contact", "message"]),
    _tool("take_note", "Save a note.", {"text": _STR}, ["text"]),
    _tool("read_notes", "Read the user's latest saved notes."),
    _tool("system_status", "Report CPU, memory, disk and battery."),
    _tool("take_screenshot", "Take a screenshot of the screen."),
    _tool("open_folder", "Open a folder: downloads, documents, desktop, pictures, music, videos, notes, screenshots.",
          {"name": _STR}, ["name"]),
    _tool("list_folder", "List files in a workspace folder.",
          {"name": _STR}, ["name"]),
    _tool("read_file", "Read a text file from within the workspace.",
          {"path": _STR}, ["path"]),
    _tool("write_file", "Write a text file within the workspace (asks before overwriting).",
          {"path": _STR, "content": _STR, "overwrite": _BOOL}, ["path", "content"]),
    _tool("delete_file", "Delete a file within the workspace (asks for confirmation).",
          {"path": _STR}, ["path"]),
    _tool("window_control", "Show the desktop, minimize all windows, switch window, or lock the screen.",
          {"action": {"type": "string",
                      "enum": ["show_desktop", "minimize_all", "switch_window", "lock_screen"]}},
          ["action"]),
    _tool("close_app", "Close a running app. Asks the user to confirm first.",
          {"name": _STR}, ["name"]),
    _tool("power", "Sleep, restart or shut down the PC (asks the user to confirm first), or cancel a pending shutdown.",
          {"action": {"type": "string", "enum": ["sleep", "restart", "shutdown", "cancel"]}},
          ["action"]),
    _tool("look_through_camera", "Take one photo with the camera and describe what is visible. Asks the user to confirm first."),
    _tool("current_time", "Get the current time and date."),
    _tool("run_command", "Run a PowerShell command. Read-only commands run freely; others ask for confirmation.",
          {"command": _STR}, ["command"]),
]

HANDLERS = {
    "open_app": open_app,
    "open_website": open_website,
    "search_in_browser": search_in_browser,
    "media_control": media_control,
    "set_volume": set_volume,
    "spotify_search": spotify_search,
    "whatsapp_message": whatsapp_message,
    "take_note": take_note,
    "read_notes": read_notes,
    "system_status": system_status,
    "take_screenshot": take_screenshot,
    "open_folder": open_folder,
    "list_folder": list_folder,
    "read_file": read_file,
    "write_file": write_file,
    "delete_file": delete_file,
    "window_control": window_control,
    "close_app": close_app,
    "power": power,
    "look_through_camera": look_through_camera,
    "current_time": current_time,
    "run_command": run_command,
}


# ------------------------------------------- memory + optional tool modules

def remember(fact):
    fact = str(fact).strip()
    if not fact:
        raise ToolError("What should I remember?")
    if save_fact(fact) is None:
        raise ToolError("I couldn't save that.")
    log_action(f"remember {fact[:80]}")
    return f"Remembered: {fact}"


def recall(query=""):
    query = str(query).strip()
    facts = search_facts(query) if query else list_facts(10)
    return "Remembered: " + "; ".join(facts) if facts else "I don't have anything remembered about that."


def forget(query):
    count = forget_fact(query)
    log_action(f"forget {str(query)[:80]}")
    return f"Forgot {count} remembered item(s)." if count else "I found nothing like that to forget."


TOOL_SCHEMAS.extend([
    _tool("remember", "Remember a fact about the user or their life for later (long-term memory).",
          {"fact": _STR}, ["fact"]),
    _tool("recall", "Look up remembered facts, optionally about a topic.", {"query": _STR}),
    _tool("forget", "Forget remembered facts about a topic.", {"query": _STR}, ["query"]),
])
HANDLERS.update({"remember": remember, "recall": recall, "forget": forget})


def _add_optional_tools():
    """Wire in WhatsApp/Instagram notifications, web search and email if usable."""
    import importlib

    import config

    overrides = {"system_tools"}  # these replace the narrower built-in versions

    for module_name in ("messages", "web_tools", "email_tools", "system_tools", "control_tools"):
        if module_name == "email_tools" and not config.EMAIL_ADDRESS:
            continue
        try:
            module = importlib.import_module(module_name)
        except Exception as error:
            actions.log(f"optional tools {module_name} unavailable: {error}")
            continue

        schemas = list(getattr(module, "SCHEMAS", [])) + list(getattr(module, "SCHEMAS_ALWAYS", []))
        for schema in schemas:
            name = schema["function"]["name"]
            handler = getattr(module, "HANDLERS", {}).get(name)
            if not handler:
                continue
            if name in HANDLERS:
                if module_name not in overrides:
                    continue
                TOOL_SCHEMAS[:] = [s for s in TOOL_SCHEMAS if s["function"]["name"] != name]
            TOOL_SCHEMAS.append(schema)
            HANDLERS[name] = handler


_add_optional_tools()

_BASE_TOOLS = {"open_app", "open_website", "run_command", "press_keys", "type_text",
               "remember", "recall", "show_image", "web_search"}
_SKIP_WORDS = {"the", "and", "for", "you", "how", "can", "please", "with", "that",
               "this", "your", "what", "from", "ont", "into", "then", "some"}


def _stems(text):
    return {w[:5] for w in re.findall(r"[a-z]+", str(text).lower())
            if len(w) >= 3 and w not in _SKIP_WORDS}


def select_tools(text, limit=16):
    """The few tools that fit this request (keeps small models from getting lost)."""
    wanted = _stems(text)
    scored = []
    for schema in TOOL_SCHEMAS:
        function = schema["function"]
        keys = _stems(function["name"].replace("_", " ") + " " + function["description"])
        score = len(wanted & keys)
        if function["name"] in _BASE_TOOLS:
            score += 100
        if score:
            scored.append((score, schema))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [schema for _score, schema in scored[:limit]] or list(TOOL_SCHEMAS[:limit])


def run_tool(name, args):
    """Run one tool and return its result as text for the AI to report."""
    handler = HANDLERS.get(name)
    if handler is None:
        return f"There is no tool called {name}."

    if not isinstance(args, dict):
        args = {}

    try:
        result = handler(**args)
    except ToolError as error:
        result = f"FAILED: {error}"
    except TypeError as error:
        result = f"FAILED: bad arguments ({error})"
    except Exception as error:
        log_error(f"tool {name} {args} -> {error}")
        result = f"FAILED: {error}"

    log_action(f"tool {name} {args} -> {str(result)[:160]}")
    return str(result)[:800]


# Tools cost tokens on every request, so only offer them when the message
# sounds like a command.
_COMMAND_HINT = re.compile(
    r"\b(open|launch|start|close|quit|exit|play|pause|resume|skip|next|previous|"
    r"back|song|music|spotify|whatsapp|message|text|send|volume|louder|quieter|"
    r"mute|unmute|note|notes|screenshot|battery|cpu|memory|ram|disk|shutdown|"
    r"shut|restart|reboot|sleep|lock|minimi[sz]e|desktop|window|folder|"
    r"downloads|documents|pictures|search|google|youtube|website|time|date|"
    r"turn|set|stop|cancel|status|how much|see|camera|photo|picture|look|"
    r"list|read|write|delete|file|run|command|powershell|remember|forget|"
    r"recall|email|inbox|weather|news|web|internet|online|show|display|image|"
    r"images|photo|hide|click|scroll|type|press|clipboard|brightness|focus|"
    r"switch|copy|paste|move|rename|install|download|find)\b",
    re.IGNORECASE,
)


def looks_like_command(text):
    return bool(_COMMAND_HINT.search(str(text))) or safety.has_pending_confirmation()