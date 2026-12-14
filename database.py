"""Local SQLite persistence for NICO: memory, knowledge, logs and actions."""

import json
import re
import sqlite3
import time
from datetime import datetime
from pathlib import Path

from config import BASE_DIR, KNOWLEDGE_DIR, MEMORY_FILE, LOG_DIR

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS knowledge (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT,
    content TEXT,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    detail TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    detail TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS cache (
    key TEXT PRIMARY KEY,
    reply TEXT NOT NULL,
    created REAL NOT NULL
);
"""


_ready_for = None


def _connect():
    global _ready_for
    conn = sqlite3.connect(str(MEMORY_FILE), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous=NORMAL")
    if _ready_for != str(MEMORY_FILE):  # set up the database once, not every call
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        conn.commit()
        _ready_for = str(MEMORY_FILE)
    return conn


def init_db():
    _connect().close()


def load_memory():
    """Return the last conversation as [{'role':..., 'content':...}]."""
    try:
        conn = _connect()
        rows = conn.execute(
            "SELECT role, content FROM messages ORDER BY id"
        ).fetchall()
        conn.close()
    except sqlite3.Error:
        return []

    history = [
        {"role": r["role"], "content": r["content"]} for r in rows
    ]
    # Keep the most recent turns, truncated.
    limit = MAX_HISTORY()
    if limit > 0:
        history = history[-limit:]
    return history


def MAX_HISTORY():
    try:
        conn = _connect()
        count = conn.execute("SELECT COUNT(*) AS c FROM messages").fetchone()["c"]
        conn.close()
        from config import COMPLEX_HISTORY_LIMIT, SIMPLE_HISTORY_LIMIT
        return COMPLEX_HISTORY_LIMIT if count > 20 else SIMPLE_HISTORY_LIMIT
    except (sqlite3.Error, ImportError):
        from config import SIMPLE_HISTORY_LIMIT
        return SIMPLE_HISTORY_LIMIT


def save_memory(history):
    """Persist the conversation, writing only what changed."""
    try:
        conn = _connect()
        rows = conn.execute(
            "SELECT role, content FROM messages ORDER BY id"
        ).fetchall()
        existing = [(r["role"], r["content"]) for r in rows]
        wanted = [(i.get("role"), i.get("content", "")) for i in history]

        if wanted[:len(existing)] == existing:
            fresh = wanted[len(existing):]
        else:
            conn.execute("DELETE FROM messages")
            fresh = wanted

        now = time.time()
        conn.executemany(
            "INSERT INTO messages(role, content, created) VALUES (?,?,?)",
            [(role, content, now) for role, content in fresh],
        )
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


def search_memory(query, max_results=50):
    """Find messages whose content contains the query words."""
    try:
        conn = _connect()
        rows = conn.execute(
            "SELECT role, content FROM messages WHERE content LIKE ? "
            "OR content LIKE ? LIMIT ?",
            ("% " + query + "%", "%" + query + "%", int(max_results)),
        ).fetchall()
        conn.close()
        return [
            {"role": r["role"], "content": r["content"]}
            for r in rows
        ]
    except sqlite3.Error:
        return []


def save_note(content):
    """Save a note. Returns the path or None on failure."""
    try:
        path = KNOWLEDGE_DIR / f"note_{int(time.time() * 1000)}.txt"
        path.write_text(str(content).strip(), encoding="utf-8")
        return path
    except OSError:
        return None


def search_knowledge(query):
    """Search saved notes/files for the query."""
    terms = re.split(r"\s+", str(query).strip().lower())
    terms = [t for t in terms if len(t) >= 2]
    if not terms:
        return []
    try:
        conn = _connect()
        rows = conn.execute(
            "SELECT title, content FROM knowledge"
        ).fetchall()
        conn.close()
        results = []
        for r in rows:
            text = f"{r['title'] or ''} {r['content'] or ''}".lower()
            if any(t in text for t in terms):
                results.append({
                    "title": r["title"] or "Knowledge",
                    "snippet": str(r["content"] or "")[:250],
                })
        return results
    except sqlite3.Error:
        return []


def save_knowledge(title, content):
    try:
        conn = _connect()
        conn.execute(
            "INSERT INTO knowledge(title, content, created) VALUES (?,?,?)",
            (str(title), str(content), time.time()),
        )
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


def log_action(detail):
    """Record a PC action NICO performed."""
    try:
        conn = _connect()
        conn.execute(
            "INSERT INTO actions(detail, created) VALUES (?,?)",
            (str(detail), time.time()),
        )
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


def log_error(detail):
    """Record an error NICO ran into."""
    try:
        conn = _connect()
        conn.execute(
            "INSERT INTO errors(detail, created) VALUES (?,?)",
            (str(detail), time.time()),
        )
        conn.commit()
        conn.close()
    except sqlite3.Error:
        pass


def log_text(path, text):
    """Append a line to a local log file."""
    try:
        with open(path, "a", encoding="utf-8") as file:
            file.write(f"{datetime.now().isoformat()}  {text}\n")
    except OSError:
        pass


# ---------------------------------------------------------------- facts
# Things Richard asks NICO to remember ("remember that ...") and forget.

def remember_fact(fact, value=None):
    """Store a fact. Accepts 'text' or ('name', 'value'). Returns the text saved."""
    text = str(fact).strip() if value is None else f"{str(fact).strip()}: {str(value).strip()}"
    if not text:
        return ""
    try:
        conn = _connect()
        existing = conn.execute(
            "SELECT 1 FROM facts WHERE lower(content) = lower(?)", (text,)
        ).fetchone()
        if not existing:
            conn.execute(
                "INSERT INTO facts(content, created) VALUES (?,?)",
                (text, time.time()),
            )
            conn.commit()
        conn.close()
        return text
    except sqlite3.Error:
        return ""


def list_facts(limit=100):
    """All remembered facts, oldest first."""
    try:
        conn = _connect()
        rows = conn.execute(
            "SELECT content FROM facts ORDER BY id LIMIT ?", (int(limit),)
        ).fetchall()
        conn.close()
        return [r["content"] for r in rows]
    except sqlite3.Error:
        return []


def search_facts(query, max_results=10):
    """Facts containing any word of the query."""
    terms = [t for t in re.split(r"\s+", str(query).strip().lower()) if len(t) >= 2]
    if not terms:
        return []
    return [
        fact for fact in list_facts(500)
        if any(term in fact.lower() for term in terms)
    ][: int(max_results)]


def forget_fact(query):
    """Delete facts that contain the query text. Returns how many were removed."""
    query = str(query).strip().lower()
    if not query:
        return 0
    try:
        conn = _connect()
        cursor = conn.execute(
            "DELETE FROM facts WHERE lower(content) LIKE ?", ("%" + query + "%",)
        )
        conn.commit()
        removed = cursor.rowcount
        conn.close()
        return removed
    except sqlite3.Error:
        return 0


# Other names this kind of function is commonly given.
get_facts = list_facts
recall_facts = search_facts
save_fact = remember_fact
