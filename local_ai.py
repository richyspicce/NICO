"""A language model that runs on this PC (through Ollama).

Why she wants one:
  * No internet needed: if Groq is unreachable or rate-limited, she answers
    from the local model instead of saying "I can't reach Groq".
  * Optional speed: set NICO_LOCAL_FIRST=1 and casual chat is answered locally
    with no network delay (only worth it on a PC that runs the model quickly;
    setup_local_ai.py measures that for you).

Set up with:  python setup_local_ai.py
Settings (all optional):
  NICO_LOCAL_URL    where Ollama listens (default http://localhost:11434)
  NICO_LOCAL_MODEL  which model to use (default: best one that's installed)
"""

import json
import os
import re
import time

import requests

import actions

URL = (
    os.environ.get("NICO_LOCAL_URL")
    or os.environ.get("NICO_OLLAMA_URL")
    or "http://localhost:11434"
).rstrip("/")
CONFIGURED_MODEL = (
    os.environ.get("NICO_LOCAL_MODEL") or os.environ.get("NICO_OLLAMA_MODEL") or ""
).strip()
LOCAL_FIRST = os.environ.get("NICO_LOCAL_FIRST", "0") == "1"

# Best first. Whatever is installed from this list gets used.
PREFERRED = [
    "qwen2.5:7b", "llama3.1:8b", "qwen2.5:3b", "llama3.2:3b", "gemma2:2b",
    "qwen2.5:1.5b", "llama3.2:1b",
]

_session = requests.Session()
_state = {"checked": 0.0, "up": False, "models": []}


def _refresh():
    now = time.monotonic()
    if now - _state["checked"] < 20:
        return
    _state["checked"] = now
    try:
        data = _session.get(URL + "/api/tags", timeout=0.5).json()
        _state["models"] = [m.get("name", "") for m in data.get("models", [])]
        _state["up"] = True
    except (requests.RequestException, ValueError):
        _state["up"] = False
        _state["models"] = []


def available():
    """True when Ollama is running and has at least one model."""
    _refresh()
    return _state["up"] and bool(_state["models"])


def model():
    """The model to use: your choice, else the best installed one."""
    _refresh()
    installed = _state["models"]
    if CONFIGURED_MODEL:
        return CONFIGURED_MODEL
    for name in PREFERRED:
        if name in installed:
            return name
    return installed[0] if installed else None


class _Splitter:
    """Turns streamed text into whole sentences (first chunk may end at a comma)."""

    END = re.compile(r"(?<=[.!?])\s")
    FIRST = re.compile(r"(?<=[,;:])\s")

    def __init__(self, on_sentence):
        self.on_sentence = on_sentence
        self.buffer = ""
        self.spoke = False

    def feed(self, text):
        self.buffer += text
        while True:
            match = self.END.search(self.buffer)
            if not match and not self.spoke and len(self.buffer) >= 40:
                match = self.FIRST.search(self.buffer, 25)
            if not match:
                break
            sentence = self.buffer[:match.end()].strip()
            self.buffer = self.buffer[match.end():]
            if sentence:
                self.spoke = True
                self.on_sentence(sentence)

    def flush(self):
        if self.buffer.strip():
            self.on_sentence(self.buffer.strip())
        self.buffer = ""


def chat(messages, max_tokens=250, temperature=0.6, on_sentence=None):
    """Ask the local model. Returns (reply, ok)."""
    name = model()
    if not name:
        return "", False

    payload = {
        "model": name,
        "messages": [
            {"role": m["role"], "content": m["content"]}
            for m in messages
            if m.get("role") in ("system", "user", "assistant") and isinstance(m.get("content"), str)
        ],
        "stream": True,
        "keep_alive": "30m",
        "options": {"num_predict": int(max_tokens), "temperature": temperature},
    }

    parts = []
    splitter = _Splitter(on_sentence) if on_sentence else None
    try:
        with _session.post(
            URL + "/api/chat", json=payload, stream=True, timeout=(2, 120)
        ) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except ValueError:
                    continue
                text = (chunk.get("message") or {}).get("content") or ""
                if text:
                    parts.append(text)
                    if splitter:
                        splitter.feed(text)
                if chunk.get("done"):
                    break
        if splitter:
            splitter.flush()
    except requests.RequestException as error:
        actions.log(f"local model failed: {error}")
        return "".join(parts).strip(), False

    reply = "".join(parts).strip()
    return reply, bool(reply)


def warm():
    """Load the model into memory now, so the first answer isn't slow."""
    name = model() if available() else None
    if not name:
        return False
    try:
        _session.post(
            URL + "/api/generate",
            json={"model": name, "prompt": "", "keep_alive": "30m"},
            timeout=(2, 120),
        )
        return True
    except requests.RequestException:
        return False
