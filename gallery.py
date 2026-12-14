"""Show pictures: "show me pictures of lions" opens a picture window.

NICO's orb has no chat screen, so pictures appear in their own small window
(gallery_viewer.py). Searching uses DuckDuckGo with Safe Search turned on.

  "show me pictures of Mount Kenya"     "find 4 photos of lions"
  "what does a pangolin look like"      "wallpapers of space"
  "close the pictures"
Needs:  python -m pip install ddgs pillow
"""

import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

import actions
import netstate

try:
    import config
    TITLE = getattr(config, "OWNER_PREFERRED_TITLE", "Sir")
except Exception:
    TITLE = "Sir"

VIEWER = Path(__file__).with_name("gallery_viewer.py")
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) NICO-Desktop/1.0"
MAX_BYTES = 2_000_000
DEFAULT_COUNT = 6

_session = requests.Session()
_viewer = None  # the picture window currently open

_NUMBER_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}

_LEAD = r"(?:(?:please|hey|nico|can you|could you|would you)\s+)*"
_NOUN = r"(?:pictures?|photos?|images?|pics?|wallpapers?)"
_COUNT = r"(?:(?P<n>\d+|two|three|four|five|six|seven|eight)\s+)?"
_VERB = r"(?:show|find|get|display|search for|pull up|bring up|let me see|i want to see|look up)"

_PATTERNS = [
    re.compile(rf"^{_LEAD}{_VERB}(?:\s+me)?\s+(?:some\s+|a few\s+|a\s+|an\s+|the\s+)?{_COUNT}{_NOUN}\s+(?:of|for|about)\s+(?P<q>.+)$"),
    re.compile(rf"^{_LEAD}{_COUNT}{_NOUN}\s+(?:of|for)\s+(?P<q>.+)$"),
    re.compile(rf"^{_LEAD}{_VERB}(?:\s+me)?\s+(?:some\s+|a few\s+|a\s+|an\s+)?{_COUNT}(?P<q>.+?)\s+{_NOUN}$"),
    re.compile(rf"^{_LEAD}(?:show me what|what does|what do)\s+(?:an?\s+|the\s+)?(?P<q>.+?)\s+looks?\s+like$"),
]
_CLOSE = re.compile(
    r"^(?:close|hide|dismiss|stop showing)\s+(?:the\s+|these\s+|my\s+)?(?:pictures?|photos?|images?|gallery)$"
)


def _norm(text):
    text = str(text).lower().replace("'", "").replace("\u2019", "")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", text)).strip()


def parse(text):
    """(query, count) if this is a request for pictures, else None."""
    spoken = _norm(text)
    if not spoken or len(spoken.split()) > 16:
        return None
    for pattern in _PATTERNS:
        match = pattern.match(spoken)
        if not match:
            continue
        query = re.sub(r"\b(?:please|now|for me)$", "", match.group("q")).strip()
        if not query or len(query) > 80:
            return None
        raw = match.groupdict().get("n")
        count = DEFAULT_COUNT
        if raw:
            count = int(raw) if raw.isdigit() else _NUMBER_WORDS.get(raw, DEFAULT_COUNT)
        return query, max(1, min(count, 9))
    return None


# ----------------------------------------------------------------- fetching

def _search(query, count):
    from ddgs import DDGS

    try:
        results = DDGS(timeout=8).images(query, max_results=count * 3, safesearch="on")
    except TypeError:  # an older ddgs without the safesearch option
        results = DDGS(timeout=8).images(query, max_results=count * 3)

    cleaned = []
    for item in results or []:
        if not isinstance(item, dict):
            continue
        sources = [u for u in (item.get("thumbnail"), item.get("image")) if isinstance(u, str)]
        if sources:
            cleaned.append({
                "title": str(item.get("title") or "Picture"),
                "sources": sources,
                "url": item.get("url") or item.get("page") or item.get("image") or "",
            })
    return cleaned


def _download(sources):
    """Bytes of the first source that really is a small picture, else None."""
    from PIL import Image

    for url in sources:
        if not url.startswith(("http://", "https://")):
            continue
        try:
            with _session.get(
                url, timeout=(3, 6), stream=True, headers={"User-Agent": USER_AGENT}
            ) as response:
                response.raise_for_status()
                if not response.headers.get("Content-Type", "").lower().startswith("image/"):
                    continue
                data = bytearray()
                for chunk in response.iter_content(chunk_size=16384):
                    data.extend(chunk)
                    if len(data) > MAX_BYTES:
                        break
                if len(data) > MAX_BYTES or len(data) < 2000:
                    continue
            Image.open(io.BytesIO(bytes(data))).verify()  # a real, readable picture
            return bytes(data)
        except Exception:
            continue
    return None


def close():
    """Close the picture window if it is open."""
    global _viewer
    if _viewer is not None and _viewer.poll() is None:
        try:
            _viewer.terminate()
        except OSError:
            pass
    _viewer = None


def _open_viewer(manifest_path):
    global _viewer
    close()
    exe = sys.executable
    if sys.platform == "win32" and exe.lower().endswith("python.exe"):
        windowless = exe[:-10] + "pythonw.exe"  # no black console window
        if Path(windowless).exists():
            exe = windowless
    _viewer = subprocess.Popen(
        [exe, str(VIEWER), str(manifest_path)],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def show(query, count=DEFAULT_COUNT):
    """Find pictures and open the picture window. Returns what NICO says."""
    if netstate.force_offline:
        return "I'm in offline mode, so I can't search for pictures."
    try:
        found = _search(query, count)
    except ImportError:
        return "Picture search needs a library. Run: python -m pip install ddgs pillow"
    except Exception as error:
        actions.log(f"picture search failed: {error}")
        return f"I couldn't search for pictures of {query} just now."

    if not found:
        return f"I couldn't find any pictures of {query}, {TITLE}."

    with ThreadPoolExecutor(max_workers=8) as pool:
        downloaded = list(pool.map(lambda item: _download(item["sources"]), found[: count * 3]))

    folder = Path(tempfile.mkdtemp(prefix="nico_pics_"))
    items = []
    for item, data in zip(found, downloaded):
        if data is None or len(items) >= count:
            continue
        path = folder / f"{len(items)}.img"
        path.write_bytes(data)
        items.append({"title": item["title"], "file": str(path), "url": item["url"]})

    if not items:
        shutil.rmtree(folder, ignore_errors=True)
        return f"I found some results for {query}, but none of the pictures would load."

    manifest = folder / "manifest.json"
    manifest.write_text(
        json.dumps({"query": query, "dir": str(folder), "items": items}), encoding="utf-8"
    )
    try:
        _open_viewer(manifest)
    except OSError as error:
        actions.log(f"couldn't open picture window: {error}")
        shutil.rmtree(folder, ignore_errors=True)
        return "I couldn't open the picture window."

    actions.log(f"showed {len(items)} pictures of {query}")
    return f"Here are pictures of {query}, {TITLE}. Click one to open its page."


def handle(text):
    """Spoken picture commands, or None if this isn't one."""
    if not isinstance(text, str) or not text.strip():
        return None
    if _CLOSE.match(_norm(text)):
        close()
        return f"Closed the pictures, {TITLE}."
    request = parse(text)
    if request is None:
        return None
    return show(*request)
