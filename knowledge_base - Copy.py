"""NICO's databank: offline Wikipedia, your own notes, and fresh current data.

Three sources, all answered from this PC (no AI call, so no waiting):

1. Wikipedia and other banks (dictionary, textbooks, travel, Q&A), read
   from Kiwix .zim files in D:\\NICO\\knowledge
   (get them with:  python setup_knowledge.py)
2. Your notes: every .txt, .md, .json and .jsonl file in the knowledge folder,
   plus things you told her to remember. Searched with SQLite full-text search.
3. Current data refreshed in the background every 30 minutes: news
   headlines, weather and the dollar rate. Answers come from the saved copy,
   so they're instant.

If something isn't in any of these she asks Wikipedia online, remembers the
answer for next time, and otherwise falls back to the AI.

Test it by hand:  python knowledge_base.py "who is albert einstein"
"""

import html
import json
import math
import os
import re
import sqlite3
import sys
import threading
import time
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from urllib.parse import quote

import requests

import actions
import config
from config import DATA_DIR, KNOWLEDGE_DIR

DB_FILE = DATA_DIR / "knowledge.db"
TITLE = getattr(config, "OWNER_PREFERRED_TITLE", "Sir")
PLACE = os.environ.get("NICO_PLACE", "Maseno")
LAT = float(os.environ.get("NICO_LAT", "0.0"))
LON = float(os.environ.get("NICO_LON", "34.6"))
REFRESH_MINUTES = float(os.environ.get("NICO_REFRESH_MINUTES", "30"))
USER_AGENT = "NICO-Assistant/1.0 (personal desktop assistant)"
HEADERS = {"User-Agent": USER_AGENT}

FEEDS = [
    ("BBC World", "https://feeds.bbci.co.uk/news/world/rss.xml"),
    ("BBC Africa", "https://feeds.bbci.co.uk/news/world/africa/rss.xml"),
    ("Kenya", "https://news.google.com/rss/search?q=Kenya&hl=en-KE&gl=KE&ceid=KE:en"),
]

STOPWORDS = set(
    "the and for are but not you your with that this have has had was were what "
    "who whom how why when where which can could would should will does did "
    "about from into over than then them they their there here some any tell "
    "give show please nico hey just like want need know let make get".split()
)

_ready_for = None
_has_fts = True


# ------------------------------------------------------------------ database

def _db():
    global _ready_for, _has_fts
    conn = sqlite3.connect(str(DB_FILE), check_same_thread=False, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous=NORMAL")
    if _ready_for != str(DB_FILE):
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, mtime REAL);
            CREATE TABLE IF NOT EXISTS news (
                id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT,
                title TEXT UNIQUE, fetched REAL);
            CREATE TABLE IF NOT EXISTS current (
                key TEXT PRIMARY KEY, value TEXT, fetched REAL);
            """
        )
        try:
            conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5("
                "title, body, source UNINDEXED, ref UNINDEXED, "
                "tokenize='porter unicode61')"
            )
            _has_fts = True
        except sqlite3.OperationalError:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS docs "
                "(title TEXT, body TEXT, source TEXT, ref TEXT)"
            )
            _has_fts = False
        conn.commit()
        _ready_for = str(DB_FILE)
    return conn


def _norm(text):
    text = str(text).lower().replace("'", "").replace("\u2019", "")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", text)).strip()


def _terms(text):
    return [
        w for w in re.findall(r"[a-z0-9]+", str(text).lower())
        if len(w) >= 3 and w not in STOPWORDS
    ]


def _similar(a, b):
    """0..1 word overlap between two short phrases."""
    x, y = set(_norm(a).split()), set(_norm(b).split())
    if not x or not y:
        return 0.0
    return len(x & y) / min(len(x), len(y))


# --------------------------------------------------------------- your notes

def _chunks(text, size=700):
    out, current = [], ""
    for paragraph in re.split(r"\n\s*\n", text.strip()):
        paragraph = re.sub(r"\s+", " ", paragraph).strip()
        if not paragraph:
            continue
        if current and len(current) + len(paragraph) > size:
            out.append(current)
            current = paragraph
        else:
            current = (current + " " + paragraph).strip()
        while len(current) > size * 2:
            out.append(current[:size * 2])
            current = current[size * 2:]
    if current:
        out.append(current)
    return out


# ---------------------------------------------------------------- JSON files

TEXT_TYPES = (".txt", ".md")
JSON_TYPES = (".json", ".jsonl")
MAX_JSON_BYTES = 80 * 1024 * 1024
MAX_RECORDS = 200_000

_TITLE_KEYS = ("title", "name", "question", "topic", "subject", "term", "word", "heading")
_Q_KEYS = ("question", "q", "prompt", "query", "ask")
_A_KEYS = ("answer", "a", "response", "reply", "solution", "definition", "meaning")


def _flatten(value, depth=0):
    """Turn any JSON value into readable text."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (str, int, float)):
        return str(value).strip()
    if depth > 6:
        return ""
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            text = _flatten(item, depth + 1)
            if text:
                parts.append(f"{str(key).replace('_', ' ')}: {text}")
        return "; ".join(parts)
    if isinstance(value, (list, tuple)):
        parts = [_flatten(item, depth + 1) for item in value]
        return ", ".join(p for p in parts if p)
    return ""


def _pick(record, keys):
    lowered = {str(k).lower(): v for k, v in record.items()}
    for key in keys:
        value = lowered.get(key)
        if isinstance(value, (str, int, float)) and str(value).strip():
            return str(value).strip()
    return ""


def _json_records(data, fallback_title):
    """Yield (title, body, source) for every useful piece of a JSON value."""
    count = 0

    def one(title, value):
        nonlocal count
        if count >= MAX_RECORDS:
            return
        if isinstance(value, dict):
            question, answer = _pick(value, _Q_KEYS), _pick(value, _A_KEYS)
            if question and answer:
                count += 1
                yield question, answer, "qa"
                return
            title = _pick(value, _TITLE_KEYS) or title
        body = _flatten(value)
        if body:
            count += 1
            yield (str(title or fallback_title).replace("_", " ")[:120], body, "notes")

    if isinstance(data, list):
        for item in data:
            yield from one(fallback_title, item)
    elif isinstance(data, dict):
        question, answer = _pick(data, _Q_KEYS), _pick(data, _A_KEYS)
        if question and answer:  # one Q&A pair
            yield question, answer, "qa"
        elif all(isinstance(v, (dict, list)) for v in data.values()) or len(data) > 12:
            for key, value in data.items():  # a dictionary of topics
                yield from one(key, value)
        else:  # one record
            yield from one(fallback_title, data)
    else:
        yield from one(fallback_title, data)


def _load_json(path):
    if path.stat().st_size > MAX_JSON_BYTES:
        raise ValueError("file is too big (limit 80 MB)")
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    if path.suffix.lower() == ".jsonl":
        rows = []
        for line in text.splitlines():
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue  # skip a bad line, keep the rest
        return rows
    return json.loads(text)


def _file_pieces(path):
    """(title, body, source) pieces for one notes or JSON file."""
    title = path.stem.replace("_", " ").replace("-", " ")
    if path.suffix.lower() in JSON_TYPES:
        pieces = []
        for rec_title, body, source in _json_records(_load_json(path), title):
            if len(body) > 1400:
                pieces.extend((rec_title, chunk, source) for chunk in _chunks(body, 700))
            else:
                pieces.append((rec_title, body, source))
        return pieces
    text = path.read_text(encoding="utf-8", errors="replace")
    return [(title, chunk, "notes") for chunk in _chunks(text)]


def index_folder():
    """Add new or changed notes, JSON files and remembered facts to the databank."""
    conn = _db()
    try:
        for path in KNOWLEDGE_DIR.rglob("*"):
            if path.suffix.lower() not in TEXT_TYPES + JSON_TYPES or not path.is_file():
                continue
            try:
                mtime = path.stat().st_mtime
                row = conn.execute(
                    "SELECT mtime FROM files WHERE path = ?", (str(path),)
                ).fetchone()
                if row and row["mtime"] == mtime:
                    continue
                pieces = _file_pieces(path)
            except (OSError, ValueError) as error:
                actions.log(f"couldn't read {path.name}: {error}")
                conn.execute(  # don't retry until the file changes
                    "INSERT OR REPLACE INTO files(path, mtime) VALUES (?,?)",
                    (str(path), path.stat().st_mtime if path.exists() else 0),
                )
                continue

            conn.execute("DELETE FROM docs WHERE ref = ?", (str(path),))
            conn.executemany(
                "INSERT INTO docs(title, body, source, ref) VALUES (?,?,?,?)",
                [(title, body, source, str(path)) for title, body, source in pieces],
            )
            conn.execute(
                "INSERT OR REPLACE INTO files(path, mtime) VALUES (?,?)",
                (str(path), mtime),
            )
            actions.log(f"indexed {path.name}: {len(pieces)} pieces")

        try:
            import database
            facts = database.list_facts(500)
        except Exception:
            facts = None
        if facts is not None:
            conn.execute("DELETE FROM docs WHERE source = 'fact'")
            for fact in facts:
                conn.execute(
                    "INSERT INTO docs(title, body, source, ref) VALUES (?,?,?,?)",
                    ("Remembered", fact, "fact", "fact"),
                )
        conn.commit()
    finally:
        conn.close()


def _variants(term):
    """The word and simple plural/ending forms, so 'classes' finds 'class'."""
    forms = {term}
    for ending in ("es", "s", "ing", "ed"):
        if term.endswith(ending) and len(term) - len(ending) >= 3:
            forms.add(term[:-len(ending)])
    return forms


def search_local(query, limit=3):
    """Best matching pieces of your notes, JSON files, facts and saved lookups."""
    terms = _terms(query)[:8]
    if not terms:
        return []

    conn = _db()
    try:
        if _has_fts:
            match = " OR ".join(f'"{t}"' for t in terms)
            rows = conn.execute(
                "SELECT title, body, source FROM docs WHERE docs MATCH ? "
                "ORDER BY bm25(docs) LIMIT ?",
                (match, int(limit) * 6),
            ).fetchall()
        else:
            clause = " OR ".join("lower(body) LIKE ?" for _ in terms)
            rows = conn.execute(
                f"SELECT title, body, source FROM docs WHERE {clause} LIMIT ?",
                [f"%{t}%" for t in terms] + [int(limit) * 6],
            ).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()

    def matches(row):
        text = f"{row['title']} {row['body']}".lower()
        return sum(1 for t in terms if any(v in text for v in _variants(t)))

    scored = [(matches(row), row) for row in rows]
    need = min(2, len(terms))
    chosen = [row for score, row in scored if score >= need][:limit]
    if not chosen:  # nothing matched everything: take the best partial matches
        chosen = [row for score, row in scored if score >= 1][:min(limit, 2)]

    return [
        {"title": row["title"], "snippet": row["body"][:600], "source": row["source"]}
        for row in chosen
    ]


def _remember_live(title, text):
    """Keep an online Wikipedia answer so next time it's instant."""
    try:
        conn = _db()
        conn.execute(
            "DELETE FROM docs WHERE source = 'wikipedia-live' AND title = ?",
            (title,),
        )
        conn.execute(
            "INSERT INTO docs(title, body, source, ref) VALUES (?,?,?,?)",
            (title, text, "wikipedia-live", "wikipedia-live"),
        )
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


def _cached_live(subject):
    for hit in search_local(subject, 6):
        if hit["source"] == "wikipedia-live" and _similar(hit["title"], subject) >= 0.7:
            return {"title": hit["title"], "text": hit["snippet"]}
    return None


# ----------------------------------------------------------- Wikipedia (ZIM)

class _Intro(HTMLParser):
    """Pulls the opening paragraphs (or list items, for quotes) from a page."""

    SKIP = {"script", "style", "table", "sup", "figure", "nav", "aside", "math"}

    def __init__(self, use_li=False):
        super().__init__()
        self.use_li = use_li
        self.paragraphs = []
        self._skip = 0
        self._in = False
        self._buf = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif not self._skip and (tag == "p" or (tag == "li" and self.use_li)) and not self._in:
            self._in, self._buf = True, []

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag in ("p", "li") and self._in:
            self._in = False
            text = _clean(" ".join(self._buf))
            if len(text) >= (30 if tag == "li" else 40):
                self.paragraphs.append(text)

    def handle_data(self, data):
        if self._in and not self._skip:
            self._buf.append(data)


class _Defs(HTMLParser):
    """Collects the numbered meanings of a dictionary entry."""

    def __init__(self, limit=4):
        super().__init__()
        self.items = []
        self.limit = limit
        self._ol = 0
        self._in_li = False
        self._nest = 0
        self._skip = 0
        self._buf = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "sup", "table"):
            self._skip += 1
        elif tag == "ol":
            self._ol += 1
        elif tag == "li" and self._ol == 1 and not self._in_li:
            self._in_li, self._buf, self._nest = True, [], 0
        elif tag in ("ul", "dl", "ol") and self._in_li:
            self._nest += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "sup", "table") and self._skip:
            self._skip -= 1
        elif tag in ("ul", "dl") and self._in_li and self._nest:
            self._nest -= 1
        elif tag == "li" and self._in_li and self._ol == 1 and self._nest == 0:
            self._in_li = False
            text = _clean(" ".join(self._buf))
            if len(text) >= 6 and len(self.items) < self.limit:
                self.items.append(text)
        elif tag == "ol" and self._ol:
            self._ol -= 1

    def handle_data(self, data):
        if self._in_li and not self._skip and not self._nest:
            self._buf.append(data)


def _clean(text):
    text = html.unescape(str(text))
    text = re.sub(r"\[\s*\d+\s*\]|\[citation needed\]|\[note \d+\]", "", text)
    return re.sub(r"\s+", " ", text).strip()


def _intro_text(page_html, max_chars=900, max_paras=3, use_li=False):
    parser = _Intro(use_li=use_li)
    try:
        parser.feed(page_html)
    except Exception:
        pass
    text = " ".join(parser.paragraphs[:max_paras])
    return text[:max_chars].strip()


def _definitions(page_html):
    """English meanings from a dictionary page, or '' if there is no English section."""
    start = page_html.find('id="English"')
    if start < 0:
        return ""
    end = page_html.find("<h2", start + 20)
    parser = _Defs()
    try:
        parser.feed(page_html[start:end if end > 0 else None])
    except Exception:
        pass
    return "; ".join(f"{i}) {d.rstrip('.')}" for i, d in enumerate(parser.items, start=1))


def _speakable(text, max_sentences=2, max_chars=380):
    """Short, spoken-friendly version: no brackets or pronunciations."""
    for _ in range(3):
        text = re.sub(r"\s*\([^()]*\)", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z\"'])", text)
    out = ""
    for sentence in sentences[:max_sentences]:
        if out and len(out) + len(sentence) > max_chars:
            break
        out = (out + " " + sentence).strip()
    return out[:max_chars + 80]


def _call(obj, snake, camel, *args):
    """libzim renamed its methods between versions; accept both."""
    method = getattr(obj, snake, None) or getattr(obj, camel)
    return method(*args)


_zims = None
_zim_lock = threading.Lock()

BOOK_KINDS = ("wikipedia", "wikibooks", "wikiversity", "qa", "wikivoyage")


def _kind_of(filename):
    name = filename.lower()
    for kind in ("wikipedia", "wiktionary", "wikibooks", "wikivoyage", "wikiquote", "wikiversity"):
        if name.startswith(kind):
            return kind
    if "stackexchange" in name or name.startswith(("stackoverflow", "superuser", "askubuntu")):
        return "qa"
    return "other"


def _zim_files():
    files = []
    forced = os.environ.get("NICO_ZIM", "").strip()
    if forced and os.path.exists(forced):
        files.append(forced)
    try:
        files.extend(str(p) for p in KNOWLEDGE_DIR.glob("*.zim"))
    except OSError:
        pass
    unique = list(dict.fromkeys(files))
    return sorted(unique, key=lambda f: os.path.getsize(f), reverse=True)


def _open_zims():
    """Open every Wikipedia-style file in the knowledge folder (once)."""
    global _zims
    if _zims is not None:
        return _zims
    _zims = []
    try:
        from libzim.reader import Archive
    except Exception as error:
        actions.log(f"libzim not available: {error}")
        return _zims
    for path in _zim_files():
        try:
            _zims.append({
                "name": os.path.basename(path),
                "kind": _kind_of(os.path.basename(path)),
                "archive": Archive(path),
                "path": path,
            })
            actions.log(f"opened databank {path}")
        except Exception as error:
            actions.log(f"couldn't open {path}: {error}")
    return _zims


def reload_zims():
    global _zims
    _zims = None
    return _open_zims()


def _zims_of(kinds=None):
    zims = _open_zims()
    if kinds is None:
        return list(zims)
    return [z for kind in kinds for z in zims if z["kind"] == kind]


def _zim_page(z, path):
    entry = z["archive"].get_entry_by_path(path)
    if entry.is_redirect:
        entry = entry.get_redirect_entry()
    item = entry.get_item()
    if "html" not in str(item.mimetype):
        return None
    page = bytes(item.content).decode("utf-8", errors="replace")
    kind = z["kind"]

    if kind == "wiktionary":
        text = _definitions(page)
    elif kind == "wikiquote":
        text = _intro_text(page, max_chars=900, max_paras=4, use_li=True)
    elif kind == "qa":
        text = _intro_text(page, max_chars=1200, max_paras=6)
    else:
        text = _intro_text(page)

    if not text or "may refer to" in text[:200] or "may also refer to" in text[:200]:
        return None
    return {"title": entry.title, "text": text, "kind": kind}


def zim_lookup(subject, kinds=("wikipedia",)):
    """The page whose title matches the subject, from the first bank that has it."""
    try:
        from libzim.suggestion import SuggestionSearcher
    except Exception:
        return None
    for z in _zims_of(kinds):
        try:
            with _zim_lock:
                result = SuggestionSearcher(z["archive"]).suggest(subject)
                if not _call(result, "get_estimated_matches", "getEstimatedMatches"):
                    continue
                for path in list(_call(result, "get_results", "getResults", 0, 5)):
                    path = getattr(path, "path", path)
                    try:
                        title = z["archive"].get_entry_by_path(path).title
                    except Exception:
                        continue
                    if _similar(title, subject) >= 0.6:
                        page = _zim_page(z, path)
                        if page:
                            return page
        except Exception as error:
            actions.log(f"lookup in {z['name']} failed: {error}")
    return None


def zim_search(query, kinds=BOOK_KINDS, limit=2, budget=2.5):
    """Best full-text matches across the chosen banks (stops after `budget` seconds)."""
    try:
        from libzim.search import Query, Searcher
    except Exception:
        return []
    deadline = time.monotonic() + budget
    pages = []
    for z in _zims_of(kinds):
        if len(pages) >= limit or time.monotonic() > deadline:
            break
        try:
            with _zim_lock:
                search = Searcher(z["archive"]).search(Query().set_query(query))
                if not _call(search, "get_estimated_matches", "getEstimatedMatches"):
                    continue
                for path in list(_call(search, "get_results", "getResults", 0, 3)):
                    path = getattr(path, "path", path)
                    page = _zim_page(z, path)
                    if page:
                        pages.append(page)
                        break
        except Exception as error:
            actions.log(f"search in {z['name']} failed: {error}")
    return pages


_LABELS = {
    "wikipedia": "Wikipedia", "wikibooks": "Wikibooks", "wikiversity": "Wikiversity",
    "qa": "Q&A", "wikivoyage": "Wikivoyage", "wiktionary": "Wiktionary",
    "wikiquote": "Wikiquote", "other": "Reference",
}


def wiki_live(subject):
    """Ask Wikipedia online (used when the offline copy has no answer)."""
    try:
        found = requests.get(
            "https://en.wikipedia.org/w/rest.php/v1/search/title",
            params={"q": subject, "limit": 3},
            headers=HEADERS,
            timeout=(2, 3),
        ).json().get("pages", [])
        pages = [p for p in found if _similar(p.get("title", ""), subject) >= 0.6]
        if not pages:
            return None
        summary = requests.get(
            "https://en.wikipedia.org/api/rest_v1/page/summary/"
            + quote(pages[0]["key"], safe=""),
            headers=HEADERS,
            timeout=(2, 3),
        ).json()
        text = _clean(summary.get("extract", ""))
        if summary.get("type") == "disambiguation" or len(text) < 40:
            return None
        return {"title": summary.get("title", pages[0]["title"]), "text": text}
    except (requests.RequestException, ValueError, KeyError):
        return None


def lookup_article(subject):
    """Offline Wikipedia first, then a saved online answer, then online."""
    page = zim_lookup(subject) or _cached_live(subject)
    if page:
        return page
    page = wiki_live(subject)
    if page:
        _remember_live(page["title"], page["text"])
    return page


# ----------------------------------------------------------- current data

def _headlines(plan):
    conn = _db()
    try:
        lines = []
        for source, count in plan:
            rows = conn.execute(
                "SELECT title FROM news WHERE source = ? ORDER BY id DESC LIMIT ?",
                (source, count),
            ).fetchall()
            lines.extend(r["title"] for r in rows)
        return lines
    finally:
        conn.close()


def refresh_news():
    conn = _db()
    added = 0
    try:
        for source, url in FEEDS:
            try:
                response = requests.get(url, headers=HEADERS, timeout=(3, 8))
                response.raise_for_status()
                root = ET.fromstring(response.content)
            except (requests.RequestException, ET.ParseError):
                continue
            titles = [
                _clean(item.findtext("title") or "")
                for item in root.iter("item")
            ][:15]
            for title in reversed([t for t in titles if t]):  # oldest first
                cursor = conn.execute(
                    "INSERT OR IGNORE INTO news(source, title, fetched) VALUES (?,?,?)",
                    (source, title, time.time()),
                )
                added += cursor.rowcount
        conn.execute(
            "DELETE FROM news WHERE id NOT IN (SELECT id FROM news ORDER BY id DESC LIMIT 300)"
        )
        conn.commit()
    finally:
        conn.close()
    return added


_WMO = {
    0: "clear", 1: "mostly clear", 2: "partly cloudy", 3: "overcast",
    45: "foggy", 48: "foggy", 51: "drizzling", 53: "drizzling", 55: "drizzling",
    61: "raining lightly", 63: "raining", 65: "raining heavily",
    80: "showery", 81: "showery", 82: "showery with heavy rain",
    95: "thundery", 96: "thundery with hail", 99: "thundery with hail",
}


def _set_current(key, value):
    conn = _db()
    conn.execute(
        "INSERT OR REPLACE INTO current(key, value, fetched) VALUES (?,?,?)",
        (key, value, time.time()),
    )
    conn.commit()
    conn.close()


def _get_current(key):
    conn = _db()
    row = conn.execute(
        "SELECT value, fetched FROM current WHERE key = ?", (key,)
    ).fetchone()
    conn.close()
    return (row["value"], row["fetched"]) if row else (None, 0.0)


def refresh_weather():
    try:
        data = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": LAT, "longitude": LON, "timezone": "auto",
                "forecast_days": 1,
                "current": "temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m",
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            },
            headers=HEADERS,
            timeout=(3, 8),
        ).json()
        now, day = data["current"], data["daily"]
        sky = _WMO.get(int(now.get("weather_code", 0)), "unsettled")
        text = (
            f"It's {now['temperature_2m']:.0f} degrees and {sky} in {PLACE}, "
            f"with humidity at {now['relative_humidity_2m']:.0f} percent. "
            f"Today's high is {day['temperature_2m_max'][0]:.0f} and the low is "
            f"{day['temperature_2m_min'][0]:.0f}, with a "
            f"{(day['precipitation_probability_max'][0] or 0):.0f} percent chance of rain."
        )
        _set_current("weather", text)
        return True
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
        return False


def refresh_rate():
    try:
        rate = requests.get(
            "https://open.er-api.com/v6/latest/USD", headers=HEADERS, timeout=(3, 6)
        ).json()["rates"]["KES"]
        _set_current("usd_kes", f"{float(rate):.2f}")
        return True
    except (requests.RequestException, ValueError, KeyError, TypeError):
        return False


def refresh_current():
    """Refresh news, weather and the dollar rate. Safe to call any time."""
    results = {}
    for name, job in (("news", refresh_news), ("weather", refresh_weather), ("rate", refresh_rate)):
        try:
            results[name] = job()
        except Exception as error:
            actions.log(f"refresh {name} failed: {error}")
            results[name] = False
    return results


class _Updater(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="NICOKnowledge")
        self.running = True

    def run(self):
        time.sleep(4)  # let her start up first
        last_refresh = 0.0
        while self.running:
            try:
                index_folder()
                if time.time() - last_refresh >= REFRESH_MINUTES * 60:
                    refresh_current()
                    last_refresh = time.time()
            except Exception as error:
                actions.log(f"knowledge updater: {error}")
            for _ in range(60):  # re-check the notes folder every minute
                if not self.running:
                    return
                time.sleep(1)


_updater = None


def start_background():
    global _updater
    if _updater is None or not _updater.is_alive():
        _updater = _Updater()
        _updater.start()


def stop_background():
    if _updater is not None:
        _updater.running = False


# ------------------------------------------------------- understanding text

_NEWS = re.compile(r"\b(news|headlines)\b")
_WEATHER = re.compile(
    r"\b(weather|temperature|forecast|how hot|how cold|will it rain|is it raining)\b"
)
_RATE = re.compile(r"\b(exchange rate|dollar|usd|us dollar)\b")
_SHILLING = re.compile(r"\b(shilling|shillings|kes|ksh|kenyan)\b")
_DEFINE = re.compile(
    r"^(?:(?:who|what)\s+(?:is|was|are|were)|whos|whats)\s+(?:an?\s+|the\s+)?(.+)$"
    r"|^(?:tell me about|tell me more about|define|explain|describe|"
    r"what do you know about|give me information on|information on)\s+(?:an?\s+|the\s+)?(.+)$"
)
_FRESH = re.compile(
    r"\b(current|currently|latest|today|right now|recent|recently|this week|"
    r"this month|this year|nowadays|2025|2026|who won)\b"
)
_ROLE = re.compile(
    r"\bthe\s+(?:\w+\s+)?(?:president|prime minister|ceo|governor|champion|king|"
    r"queen|captain|coach|manager|leader|speaker|chairman|minister|richest)\b"
)
_DICT = re.compile(
    r"^(?:define|definition of|meaning of|what is the meaning of|what is the definition of)\s+(?:the word\s+)?(\w[\w ]{0,30})$"
    r"|^what does (?:the word\s+)?(\w[\w ]{0,30}?) mean$"
)
_TRAVEL = re.compile(
    r"^(?:things to do in|what to see in|travel guide for|travel guide to|"
    r"tourist attractions in|places to visit in)\s+(.+)$"
)
_QUOTE = re.compile(r"^(?:quotes?|famous quotes?)\s+(?:by|from|of)\s+(.+)$")
_NOT_SUBJECT = {
    "you", "your", "my", "me", "i", "we", "it", "this", "that", "there",
    "time", "date", "day", "today", "happening", "going", "wrong", "up",
    "nico", "yours", "mine", "ours", "he", "she", "they", "them",
}
_MATH = re.compile(r"\b(plus|minus|times|divided|squared|multiplied)\b|\d\s*[+*/x-]\s*\d")
_QUESTION = re.compile(
    r"^(?:why|how|when|where|which|what|who|is|are|does|did|can|could|do)\b"
)


def _owner_words():
    words = set()
    for name in ("OWNER_NAME", "OWNER_FAMILY_NAME", "OWNER_FATHER", "OWNER_MOTHER"):
        words.update(_norm(getattr(config, name, "")).split())
    for sibling in getattr(config, "OWNER_SIBLINGS", ()):
        words.update(_norm(sibling).split())
    return words


def needs_live(text):
    """True for questions where an old Wikipedia copy could be out of date."""
    spoken = _norm(text)
    return bool(_FRESH.search(spoken) or _ROLE.search(spoken))


def _subject(text):
    spoken = _norm(text)
    match = _DEFINE.match(spoken)
    if not match:
        return None
    subject = (match.group(1) or match.group(2) or "").strip()
    words = subject.split()
    if not 1 <= len(words) <= 6:
        return None
    if words[0] in _NOT_SUBJECT or _MATH.search(subject):
        return None
    if set(words) & _owner_words():
        return None
    return subject


def _jaccard(a, b):
    x, y = set(_norm(a).split()), set(_norm(b).split())
    return len(x & y) / len(x | y) if x and y else 0.0


def qa_answer(text):
    """Your own question-and-answer pairs: answered instantly when it matches."""
    for hit in search_local(text, 6):
        if hit["source"] == "qa" and _jaccard(hit["title"], text) >= 0.8:
            return hit["snippet"][:500]
    return None


def answer(text):
    """An instant spoken answer from the databank, or None to use the AI."""
    spoken = _norm(text)
    if not spoken or len(spoken.split()) > 14:
        return None

    mine = qa_answer(text)
    if mine:
        return mine

    if _NEWS.search(spoken):
        plan = [("Kenya", 4)] if "kenya" in spoken else (
            [("BBC Africa", 4)] if "africa" in spoken else [("BBC World", 2), ("Kenya", 2)]
        )
        lines = _headlines(plan)
        if not lines:
            refresh_news()
            lines = _headlines(plan)
        if not lines:  # that feed is empty: use whatever headlines we have
            lines = _headlines([("BBC World", 2), ("Kenya", 2), ("BBC Africa", 2)])
        if not lines:
            return None
        lines = [re.sub(r"\s+-\s+[^-]{2,40}$", "", t)[:120] for t in lines]
        return f"Here are the latest headlines, {TITLE}. " + " ".join(
            f"{ordinal}: {line}." for ordinal, line in zip(
                ("First", "Second", "Third", "Fourth"), lines
            )
        )

    if _WEATHER.search(spoken):
        text_now, fetched = _get_current("weather")
        if not text_now or time.time() - fetched > 45 * 60:
            if refresh_weather():
                text_now, fetched = _get_current("weather")
        return text_now or None

    if _RATE.search(spoken) and _SHILLING.search(spoken):
        value, fetched = _get_current("usd_kes")
        if not value or time.time() - fetched > 3 * 3600:
            if refresh_rate():
                value, fetched = _get_current("usd_kes")
        return f"One US dollar is about {value} Kenyan shillings." if value else None

    word = _DICT.match(spoken)
    if word:
        target = next((g for g in word.groups() if g), "").strip()
        if 0 < len(target.split()) <= 2:
            page = zim_lookup(target, ("wiktionary",))
            if page:
                return f"According to Wiktionary, {target} means: {page['text']}."

    place = _TRAVEL.match(spoken)
    if place:
        page = zim_lookup(place.group(1).strip(), ("wikivoyage",))
        if page:
            short = _speakable(page["text"])
            if short:
                return f"According to Wikivoyage, {short}"

    author = _QUOTE.match(spoken)
    if author:
        page = zim_lookup(author.group(1).strip(), ("wikiquote",))
        if page:
            short = _speakable(page["text"], max_sentences=2, max_chars=260)
            if short:
                return f"A quote attributed to {page['title']}: {short}"

    if needs_live(text):
        return None

    subject = _subject(text)
    if not subject:
        return None

    page = lookup_article(subject)
    if not page:
        return None
    short = _speakable(page["text"])
    return f"According to Wikipedia, {short}" if short else None


def context(text):
    """Facts for the AI to use: your notes plus a relevant Wikipedia intro."""
    items = [
        {"title": hit["title"], "snippet": hit["snippet"]}
        for hit in search_local(text, 3)
    ]

    try:
        from database import search_knowledge
        items.extend(search_knowledge(text)[:2])
    except Exception:
        pass

    spoken = _norm(text)
    if (
        len(items) < 4
        and len(spoken.split()) >= 3
        and _QUESTION.match(spoken)
        and not needs_live(text)
    ):
        terms = _terms(text)
        attempts = [" ".join(terms[:5])]  # keywords, not the whole sentence
        longest = sorted(terms, key=len, reverse=True)
        if len(terms) > 2:  # nothing matched all of them: try the most specific words
            attempts.append(" ".join(longest[:2]))
        if len(terms) > 1:
            attempts.append(longest[0])
        pages = []
        for keywords in attempts:
            pages = zim_search(keywords, BOOK_KINDS, limit=2)
            if pages:
                break
        for page in pages:
            items.append({
                "title": f"{_LABELS.get(page['kind'], 'Reference')}: {page['title']}",
                "snippet": page["text"][:900],
            })
    return items[:5]


def status():
    conn = _db()
    notes = conn.execute("SELECT COUNT(*) AS c FROM docs").fetchone()["c"]
    news = conn.execute("SELECT COUNT(*) AS c FROM news").fetchone()["c"]
    conn.close()
    banks = [
        f"{_LABELS.get(z['kind'], z['kind'])}: {z['name']} "
        f"({os.path.getsize(z['path']) / 1024 ** 3:.1f} GB)"
        for z in _open_zims()
    ]
    return {
        "banks_installed": banks or "none (run: python setup_knowledge.py)",
        "pieces_in_databank": notes,
        "headlines_saved": news,
    }


if __name__ == "__main__":
    index_folder()
    if "--status" in sys.argv or len(sys.argv) < 2:
        for key, value in status().items():
            print(f"{key}: {value}")
    if "--refresh" in sys.argv:
        print("refreshed:", refresh_current())
    question = " ".join(a for a in sys.argv[1:] if not a.startswith("--"))
    if question:
        started = time.perf_counter()
        reply = answer(question)
        took = (time.perf_counter() - started) * 1000
        print(f"[{took:.0f} ms]", reply or "(no direct answer; the AI would handle this)")
        for item in context(question):
            print(" context:", item["title"], "-", item["snippet"][:100])
