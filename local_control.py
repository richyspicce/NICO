"""Safe file and folder operations within NICO's workspace.

Only allows operations in the user's workspace (Documents, Desktop, etc.) and BASE_DIR.
"""

import os
from pathlib import Path
from config import BASE_DIR, WORKSPACE_ROOTS, USER_HOME, NOTES_DIR, EXPORTS_DIR
from safety import ToolError, ask_confirmation, classify_command, in_workspace, is_sensitive, is_protected
from database import log_action, save_note
import actions


def _resolve_path(path):
    text = os.path.expandvars(os.path.expanduser(str(path).strip().strip('"')))
    if not text:
        raise ToolError("I need a file or folder path.")
    return Path(text).resolve()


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

    path = folders[name]
    path.mkdir(parents=True, exist_ok=True)
    actions._launch(str(path))
    log_action(f"open_folder {name}")
    return f"Opened your {name} folder."


def list_folder(name):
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
    path = _resolve_path(path)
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
    path = _resolve_path(path)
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
    path = _resolve_path(path)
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


def create_note(text):
    path = save_note(text)
    if path is None:
        raise ToolError("I couldn't save the note.")
    return f"Saved note at {path.name}."


def search_files(query):
    """Search for files in workspace folders by name (case-insensitive)."""
    query = query.strip().lower()
    results = []

    for root, dirs, files in os.walk(USER_HOME):
        for file in files:
            if query in file.lower():
                full_path = Path(root) / file
                if in_workspace(full_path):
                    results.append(str(full_path))

    if not results:
        return "No files matched your search."
    return "\n".join(results[:20]) + ("\n... and more" if len(results) > 20 else "")


def find_file(name):
    """Find a file by exact name in workspace folders."""
    name = name.strip().lower()
    for root, dirs, files in os.walk(USER_HOME):
        for file in files:
            if file.lower() == name:
                path = Path(root) / file
                if in_workspace(path):
                    return str(path)
    return None