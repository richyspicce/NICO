"""Pictures on NICO's HUD.

The assistant puts events on `ui_events`; the orb window picks them up and
draws the pictures over the orb until you say "hide the picture", click the
picture, or press Escape.
"""

import os
import queue
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import internet
import netstate
import safety
from config import EXPORTS_DIR, OWNER_PREFERRED_TITLE

TITLE = OWNER_PREFERRED_TITLE

# ("exit",) | ("fullscreen", bool) | ("images", [bytes, ...]) | ("hide_images",)
ui_events = queue.Queue()

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp"}
MAX_LOCAL_BYTES = 15_000_000


def show_web(query, count=3):
    query = str(query).strip()
    if not query:
        return "What should I show you?"
    if not netstate.online():
        return (
            f"I'm offline, {TITLE}, so I can't search for pictures. "
            "I can still show a picture from your PC if you give me its path."
        )

    results = internet.search_images(query, max_results=count + 4)
    if not results:
        return f"I couldn't find pictures of {query}, {TITLE}."

    with ThreadPoolExecutor(max_workers=4) as pool:
        blobs = list(pool.map(lambda r: internet.download_preview(r["image_url"]), results))
    blobs = [blob for blob in blobs if blob][:count]

    if not blobs:
        return f"I found results for {query} but none of the pictures would load, {TITLE}."

    ui_events.put(("images", blobs))
    return f"Here are pictures of {query}, {TITLE}. Say hide the picture when you're done."


def show_local(path):
    target = safety.resolve_path(path)
    if target.suffix.lower() not in IMAGE_TYPES or not target.is_file():
        return f"I couldn't find a picture at {target}, {TITLE}."
    if safety.is_sensitive(target):
        return f"That file looks private, {TITLE}, so I won't display it."
    try:
        if target.stat().st_size > MAX_LOCAL_BYTES:
            return f"That picture is too large to display, {TITLE}."
        data = target.read_bytes()
    except OSError as error:
        return f"I couldn't open that picture: {error}"

    ui_events.put(("images", [data]))
    return f"Showing {target.name}, {TITLE}."


def show_latest_screenshot():
    try:
        shots = sorted(EXPORTS_DIR.glob("screenshot_*.png"))
    except OSError:
        shots = []
    if not shots:
        return f"You don't have any screenshots yet, {TITLE}."
    return show_local(shots[-1])


def show(query):
    """A picture file on this PC if the text is a path to one, else a web image search."""
    text = str(query).strip().strip('"')
    candidate = Path(os.path.expandvars(os.path.expanduser(text)))
    if candidate.suffix.lower() in IMAGE_TYPES and candidate.is_file():
        return show_local(candidate)
    return show_web(text)


def hide():
    ui_events.put(("hide_images",))
    return f"Cleared the picture, {TITLE}."
