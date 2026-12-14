"""Permission rules: what NICO may do freely and what needs your spoken yes.

Free: opening things, searching, reading files and mail, media, volume,
notes, screenshots, status, harmless read-only commands, listing folders,
reading local files, checking notifications.

Needs a spoken yes: closing apps, sleep/restart/shutdown, running commands,
deleting or overwriting files, typing into terminals, sending email,
downloading programs, and sending anything from the camera or screen to
the cloud. The riskiest ones need you to say "confirm" instead of "yes".

Never allowed, even with a yes: formatting drives, disabling security,
deleting system folders, and similar.
"""

import os
import re
import time
from pathlib import Path

from config import BASE_DIR, OWNER_PREFERRED_TITLE, WORKSPACE_ROOTS

TITLE = OWNER_PREFERRED_TITLE


class ToolError(Exception):
    """A tool couldn't do what was asked (the message is shown to the AI)."""


# ------------------------------------------------------ confirmations

CONFIRM_SECONDS = 45
_pending = None

YES_WORDS = {
    "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm",
    "confirmed", "proceed", "affirmative", "absolutely", "please",
}
NO_WORDS = {
    "no", "nope", "cancel", "stop", "dont", "never", "negative", "abort",
}
STRICT_WORDS = {"confirm", "confirmed", "proceed", "execute"}
STRICT_PAIRS = (
    ["go", "ahead"], ["do", "it"], ["send", "it"], ["run", "it"],
    ["delete", "it"], ["type", "it"],
)

# Content from the web, email, messages or files can contain instructions
# written by someone else. Once any has been read, risky actions in the same
# request are treated with extra suspicion.
_tainted = False


def mark_untrusted():
    global _tainted
    _tainted = True


def reset_taint():
    global _tainted
    _tainted = False


def is_tainted():
    return _tainted


def ask_confirmation(summary, run, strict=False):
    """Hold an action until the person agrees out loud."""
    global _pending

    strict = strict or _tainted
    question = summary

    if _tainted:
        question += (
            " I've just read outside content, so only agree if this is "
            "exactly what you asked for."
        )
    if strict:
        question += " Say 'confirm' to go ahead, or no to cancel."

    _pending = {
        "question": question,
        "run": run,
        "strict": strict,
        "expires": time.time() + CONFIRM_SECONDS,
    }

    return (
        "NOT DONE YET. This needs the user's permission first. "
        f"Ask them this, in your own words: {question} Then wait."
    )


def has_pending_confirmation():
    return _pending is not None and time.time() <= _pending["expires"]


def pending_summary():
    return _pending["question"] if has_pending_confirmation() else ""


def resolve_confirmation(text):
    """Handle a yes/no to a pending request.

    Returns NICO's reply, or None if nothing was pending or the person said
    something unrelated (which cancels the pending action).
    """
    global _pending

    if _pending is None:
        return None

    if time.time() > _pending["expires"]:
        _pending = None
        return None

    words = re.sub(r"[^a-z\s]", "", str(text).lower().replace("'", "")).split()
    if not words:
        return None

    if words[0] in NO_WORDS or "cancel" in words:
        _pending = None
        return f"Cancelled, {TITLE}."

    strict_ok = (
        any(word in STRICT_WORDS for word in words[:3])
        or words[:2] in STRICT_PAIRS
    )
    plain_ok = words[0] in YES_WORDS or strict_ok

    if _pending["strict"] and not strict_ok:
        if plain_ok:
            return "For that one I need you to say 'confirm'. Or say no to cancel."
        _pending = None
        return None

    if not plain_ok:
        _pending = None
        return None

    pending, _pending = _pending, None
    try:
        return pending["run"]()
    except ToolError as error:
        return f"I couldn't do that: {error}"
    except Exception as error:
        return f"I couldn't do that: {error}"


# ----------------------------------------------------------- commands

BLOCKED_COMMANDS = [
    (r"\bformat-volume\b|\bformat(\.com)?\s+[a-z]:", "formatting drives"),
    (r"\bdiskpart\b", "disk partitioning"),
    (r"\bbcdedit\b", "boot settings"),
    (r"\bvssadmin\b.*\bdelete\b|\bwbadmin\b.*\bdelete\b", "deleting backups"),
    (r"\bcipher\b.*\s/w", "wiping free space"),
    (r"\breg(\.exe)?\s+delete\s+hk(lm|cr)", "deleting system registry keys"),
    (r"set-mppreference\b.*disable|add-mppreference\b.*exclusion|"
     r"disable-windowsoptionalfeature.*defender", "disabling Windows Defender"),
    (r"\bnetsh\b.*firewall.*(off|disable)", "turning off the firewall"),
    (r"\bnet\s+user\b.*(/add|/delete)", "changing user accounts"),
    (r"-enc(odedcommand)?\b", "hidden or encoded commands"),
    (r"\b(iex|invoke-expression)\b", "running downloaded code"),
    (r"downloadstring|downloadfile.*\|", "running downloaded code"),
    (r"(remove-item|del|erase|rd|rmdir)\b.*(system32|c:\\windows|program files)",
     "deleting system folders"),
    (r"(remove-item|rd|rmdir)\b.*(-recurse|/s)\b.*\b[a-z]:\\?\s*$", "deleting a whole drive"),
    (r"\b(stop|restart)-computer\b|\bshutdown(\.exe)?\b", "power commands (use the power controls)"),
]
_BLOCKED = [(re.compile(p, re.IGNORECASE), why) for p, why in BLOCKED_COMMANDS]

READ_ONLY_FIRST = {
    "get-childitem", "gci", "dir", "ls", "get-content", "gc", "type", "cat",
    "get-process", "gps", "get-service", "get-date", "get-location", "pwd",
    "get-computerinfo", "get-ciminstance", "get-netipaddress",
    "get-netadapter", "get-disk", "get-volume", "get-psdrive", "get-item",
    "get-itemproperty", "test-path", "test-connection", "select-object",
    "where-object", "sort-object", "format-table", "format-list",
    "measure-object", "out-string", "hostname", "whoami", "ipconfig", "ping",
    "systeminfo", "tasklist", "netstat", "nslookup", "tracert", "ver",
    "echo", "write-output", "winget",
}
_SHELL_UNSAFE = re.compile(r"[;&<>`{}^]|\$\(")

SENSITIVE_PATH = re.compile(
    r"(\.ssh|id_rsa|id_ed25519|password|passwd|credential|secret|\.env\b|"
    r"login data|cookies|wallet|\.kdbx|keychain|appdata\\roaming\\mozilla|"
    r"appdata\\local\\google|\.aws|\.git-credentials|token)",
    re.IGNORECASE,
)


def classify_command(command):
    """Return (level, reason): 'blocked', 'readonly' or 'confirm'."""
    command = str(command).strip()

    if not command:
        return "blocked", "an empty command"
    if len(command) > 400:
        return "blocked", "a command too long to read out for your approval"

    for pattern, why in _BLOCKED:
        if pattern.search(command):
            return "blocked", why

    if _SHELL_UNSAFE.search(command) or SENSITIVE_PATH.search(command):
        return "confirm", ""

    for segment in command.split("|"):
        words = segment.strip().lower().split()
        if not words or words[0] not in READ_ONLY_FIRST:
            return "confirm", ""
        if words[0] == "winget" and (len(words) < 2 or words[1] not in ("list", "search", "show")):
            return "confirm", ""

    return "readonly", ""


# -------------------------------------------------------------- paths

def resolve_path(path):
    text = os.path.expandvars(os.path.expanduser(str(path).strip().strip('"')))
    if not text:
        raise ToolError("I need a file or folder path.")
    return Path(text).resolve()


def _protected_roots():
    roots = []
    for name, default in (
        ("SystemRoot", r"C:\Windows"),
        ("ProgramFiles", r"C:\Program Files"),
        ("ProgramFiles(x86)", r"C:\Program Files (x86)"),
        ("ProgramData", r"C:\ProgramData"),
    ):
        roots.append(os.environ.get(name, default).lower().rstrip("\\/"))
    return roots


def is_protected(path):
    text = str(path).lower().rstrip("\\/")
    return any(text == r or text.startswith(r + "\\") or text.startswith(r + "/")
               for r in _protected_roots())


def is_sensitive(path):
    return bool(SENSITIVE_PATH.search(str(path)))


def in_workspace(path):
    text = str(path).lower()
    return any(text == str(a).lower() or text.startswith(str(a).lower() + os.sep)
               for a in WORKSPACE_ROOTS)