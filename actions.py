"""Things NICO can do on your computer when you give a direct command.

Matching is strict and uses a fixed list of apps and sites, so NICO never
runs anything you didn't name. Anything not recognised goes to the AI as
a normal question.
"""

import os
import re
import subprocess
import sys
from datetime import datetime
from urllib.parse import quote_plus
import webbrowser

from config import (
    BASE_DIR,
    CUSTOM_APPS,
    CUSTOM_SITES,
    NOTES_DIR,
    OWNER_PREFERRED_TITLE,
)
from database import log_action, save_note

TITLE = OWNER_PREFERRED_TITLE
LOG_FILE = BASE_DIR / "actions.log"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def log(message):
    """Record what NICO did, so problems can be traced afterwards."""
    try:
        with LOG_FILE.open("a", encoding="utf-8") as file:
            file.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {message}\n")
    except OSError:
        pass


# What you say  ->  what Windows launches
APPS = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "paint": "mspaint.exe",
    "file explorer": "explorer.exe",
    "explorer": "explorer.exe",
    "files": "explorer.exe",
    "task manager": "taskmgr.exe",
    "settings": "ms-settings:",
    "camera": "microsoft.windows.camera:",
    "snipping tool": "snippingtool.exe",
    "chrome": "chrome.exe",
    "google chrome": "chrome.exe",
    "edge": "msedge.exe",
    "microsoft edge": "msedge.exe",
    "firefox": "firefox.exe",
    "word": "winword.exe",
    "microsoft word": "winword.exe",
    "excel": "excel.exe",
    "microsoft excel": "excel.exe",
    "powerpoint": "powerpnt.exe",
    "microsoft powerpoint": "powerpnt.exe",
}

# What you say  ->  the address NICO opens
SITES = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "gmail": "https://mail.google.com",
    "google drive": "https://drive.google.com",
    "google classroom": "https://classroom.google.com",
    "google maps": "https://maps.google.com",
    "maps": "https://maps.google.com",
    "google translate": "https://translate.google.com",
    "github": "https://github.com",
    "facebook": "https://www.facebook.com",
    "instagram": "https://www.instagram.com",
    "twitter": "https://x.com",
    "x": "https://x.com",
    "linkedin": "https://www.linkedin.com",
    "reddit": "https://www.reddit.com",
    "whatsapp web": "https://web.whatsapp.com",
    "wikipedia": "https://www.wikipedia.org",
    "netflix": "https://www.netflix.com",
    "spotify": "https://open.spotify.com",
    "amazon": "https://www.amazon.com",
    "claude": "https://claude.ai",
}

NOTES_WORDS = {"notes", "my notes", "notes folder", "my notes folder"}

_FILLER_START = {
    "hey", "nico", "please", "kindly", "can", "could", "would", "will",
    "you", "just", "ok", "okay",
}
_FILLER_END = {"please", "now", "for", "me", "sir"}
_TARGET_NOISE_START = {"the", "my", "up", "a", "an"}
_TARGET_NOISE_END = {"app", "application", "website", "site", "page", "program"}

_DOMAIN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}(/[a-z0-9._~/%-]*)?$")

_NOTE = re.compile(
    r"^\s*(?:(?:please|hey|nico)[,\s]+)*"
    r"(?:take|make|add|save|create|write)\s+(?:me\s+)?(?:a\s+|another\s+)?"
    r"(?:quick\s+)?note\b"
    r"(?:\s*(?:that|to|saying|:|-|,))*\s*(.*)$"
    r"|^\s*(?:(?:please|hey|nico)[,\s]+)*note\s+down\b\s*(?:that|:|-|,)?\s*(.*)$",
    re.IGNORECASE | re.DOTALL,
)

_TIME = re.compile(
    r"^(?:what(?: is|s)? (?:the )?time(?: is it)?(?: now)?"
    r"|what time is it(?: now)?|tell me the time|current time|time now)$"
)
_DATE = re.compile(
    r"^(?:what(?: is|s)? (?:the |todays? )?date(?: today)?"
    r"|what day is it(?: today)?|what(?: is|s) today|todays date"
    r"|what date is it(?: today)?|tell me the date|current date)$"
)
_READ_NOTES = re.compile(
    r"^(?:(?:read|show|tell)(?: me)?(?: my| the)?(?: last| latest| recent)? notes?"
    r"|what(?: are|s| is) (?:in )?my notes)$"
)


def _normalize(text):
    text = str(text).lower().replace("’", "").replace("'", "")
    text = re.sub(r"[^a-z0-9\s./-]", " ", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text


def _trim(words, start_noise, end_noise):
    words = list(words)
    while words and words[0] in start_noise:
        words.pop(0)
    while words and words[-1] in end_noise:
        words.pop()
    return words


def _launch(target):
    """Start an app, file, folder or address. Raises OSError on failure."""
    target = str(target)
    log(f"launch {target}")

    if sys.platform == "win32":
        try:
            os.startfile(target)  # noqa: S606 - target is from a fixed list
            return
        except OSError as error:
            log(f"startfile failed ({error}); trying cmd start")
            subprocess.Popen(
                ["cmd", "/c", "start", "", target],
                creationflags=NO_WINDOW,
            )
    elif sys.platform == "darwin":
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target])


def find_start_app(name):
    """Look an installed app up in the Windows Start menu."""
    if sys.platform != "win32" or not re.fullmatch(r"[a-z0-9 .+&-]{2,40}", name):
        return None

    script = (
        "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
        f"Get-StartApps | Where-Object {{ $_.Name -like '*{name}*' }} "
        "| Select-Object -First 8 "
        "| ForEach-Object { $_.Name + '|' + $_.AppID }"
    )

    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=15,
            creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as error:
        log(f"start-menu search failed: {error}")
        return None

    matches = []
    for line in result.stdout.splitlines():
        if "|" in line:
            app_name, app_id = line.split("|", 1)
            matches.append((app_name.strip(), app_id.strip()))

    if not matches:
        return None

    for app_name, app_id in matches:
        if app_name.lower() == name:
            return app_name, app_id

    return min(matches, key=lambda item: len(item[0]))


def _launch_start_app(app_id):
    subprocess.Popen(
        ["explorer.exe", f"shell:AppsFolder\\{app_id}"],
        creationflags=NO_WINDOW,
    )


def _open_url(url):
    if not webbrowser.open(url):
        raise OSError("no browser")


PROPER_NAMES = {
    "youtube": "YouTube",
    "github": "GitHub",
    "linkedin": "LinkedIn",
    "whatsapp web": "WhatsApp Web",
    "gmail": "Gmail",
    "powerpoint": "PowerPoint",
    "microsoft powerpoint": "Microsoft PowerPoint",
    "x": "X",
    "calc": "Calculator",
    "files": "File Explorer",
    "explorer": "File Explorer",
}


def _pretty(name):
    if name in PROPER_NAMES:
        return PROPER_NAMES[name]
    return " ".join(word.capitalize() for word in name.split())


def open_target(target, search_start_menu=True):
    """Open a known app, site, domain, the notes folder, or any installed app."""
    custom_apps = {k.lower(): v for k, v in CUSTOM_APPS.items()}
    custom_sites = {k.lower(): v for k, v in CUSTOM_SITES.items()}
    domain_text = target.replace(" dot ", ".").replace(" ", "")

    try:
        if target in custom_apps:
            _launch(custom_apps[target])
            log(f"open_target custom_app {target}")
            return f"Opening {target}, {TITLE}."
        if target in custom_sites:
            _open_url(custom_sites[target])
            log(f"open_target custom_site {target}")
            return f"Opening {target}, {TITLE}."
        if target in NOTES_WORDS:
            NOTES_DIR.mkdir(parents=True, exist_ok=True)
            _launch(str(NOTES_DIR))
            log("open_target notes")
            return f"Opening your notes folder, {TITLE}."
        if target in APPS:
            _launch(APPS[target])
            log(f"open_target app {target}")
            return f"Opening {_pretty(target)}, {TITLE}."
        if target in SITES:
            _open_url(SITES[target])
            log(f"open_target site {target}")
            return f"Opening {_pretty(target)}, {TITLE}."
        if _DOMAIN.match(domain_text):
            _open_url("https://" + domain_text)
            log(f"open_target domain {domain_text}")
            return f"Opening {domain_text}, {TITLE}."
    except OSError as error:
        log(f"open failed for {target}: {error}")
        return (
            f"I couldn't open {target}, {TITLE}. "
            "It may not be installed."
        )

    if search_start_menu and len(target.split()) <= 4:
        app = find_start_app(target)
        if app:
            app_name, app_id = app
            try:
                _launch_start_app(app_id)
                log(f"start-menu launch {app_name} ({app_id})")
                return f"Opening {app_name}, {TITLE}."
            except OSError as error:
                log(f"start-menu launch failed for {app_name}: {error}")
                return f"I couldn't open {app_name}, {TITLE}."

    return None


def _web_search(words):
    text = " ".join(words)

    patterns = (
        (r"^search youtube for (.+)$", "https://www.youtube.com/results?search_query=", "YouTube"),
        (r"^(?:look up|find|play) (.+) on youtube$", "https://www.youtube.com/results?search_query=", "YouTube"),
        (r"^search google for (.+)$", "https://www.google.com/search?q=", "Google"),
        (r"^search for (.+) on google$", "https://www.google.com/search?q=", "Google"),
        (r"^google search (.+)$", "https://www.google.com/search?q=", "Google"),
    )

    for pattern, base, site in patterns:
        match = re.match(pattern, text)
        if match:
            query = match.group(1).strip()
            try:
                _open_url(base + quote_plus(query))
            except OSError:
                return f"I couldn't open the browser, {TITLE}."
            log(f"web_search {site} {query}")
            return f"Searching {site} for {query}, {TITLE}."

    return None


def _handle_note(text):
    match = _NOTE.match(text)
    if not match:
        return None

    content = (match.group(1) or match.group(2) or "").strip()

    if not content:
        return (
            "What should I note down? Say it like: "
            "take a note, buy milk."
        )

    path = save_note(content)
    if path is None:
        return f"I couldn't save that note, {TITLE}."

    return f"Noted, {TITLE}: {content}"


def _read_notes():
    try:
        files = sorted(NOTES_DIR.glob("note_*.txt"))[-3:][::-1]
    except OSError:
        files = []

    notes = []
    for path in files:
        try:
            notes.append(path.read_text(encoding="utf-8").strip())
        except OSError:
            continue

    if not notes:
        return f"You don't have any notes yet, {TITLE}."

    lines = [f"{i}. {note[:200]}" for i, note in enumerate(notes, start=1)]
    return "Your latest notes, newest first:\n" + "\n".join(lines)


def handle(text):
    """Run a direct command. Returns NICO's reply, or None if not a command."""
    if not isinstance(text, str) or not text.strip():
        return None

    note_reply = _handle_note(text)
    if note_reply is not None:
        return note_reply

    words = _trim(_normalize(text).split(), _FILLER_START, _FILLER_END)
    if not words or len(words) > 12:
        return None

    normalized = " ".join(words)

    if _TIME.match(normalized):
        now = datetime.now().astimezone()
        return f"It's {now.strftime('%I:%M %p').lstrip('0')}, {TITLE}."

    if _DATE.match(normalized):
        now = datetime.now().astimezone()
        return (
            f"Today is {now.strftime('%A')}, {now.day} "
            f"{now.strftime('%B %Y')}, {TITLE}."
        )

    if _READ_NOTES.match(normalized):
        return _read_notes()

    search_reply = _web_search(words)
    if search_reply is not None:
        return search_reply

    verbs = (
        ("open",), ("launch",), ("start",), ("run",),
        ("go", "to"), ("take", "me", "to"),
        ("bring", "up"), ("pull", "up"),
    )
    for verb in verbs:
        if tuple(words[:len(verb)]) == verb:
            target_words = _trim(
                words[len(verb):], _TARGET_NOISE_START, _TARGET_NOISE_END
            )
            if target_words:
                return open_target(" ".join(target_words))
            break

    return None