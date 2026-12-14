"""Groq client with an Ollama fallback and a local response cache.

Optimisations vs original:
- Ollama (local) is used when configured, so NICO works offline / faster.
- Responses are cached in SQLite, so repeat questions don't hit the API.
- Tool-calling loop unchanged but with retry on tool errors.
"""

import json
import os
import re
import time
from datetime import datetime

import requests

import actions
import pc_tools
import netstate
from config import (
    GROQ_API_KEY,
    GROQ_CHAT_URL,
    GROQ_MODELS_URL,
    DEFAULT_MODEL,
    SIMPLE_NUM_PREDICT,
    SIMPLE_HISTORY_LIMIT,
    COMPLEX_NUM_PREDICT,
    COMPLEX_HISTORY_LIMIT,
    TEMPERATURE,
    TOP_P,
    REQUEST_TIMEOUT,
    OLLAMA_URL,
    OLLAMA_MODEL,
    SHORT_SYSTEM_PROMPT,
    FULL_SYSTEM_PROMPT,
)

from database import log_error
import local_ai

# One shared session keeps the HTTPS connection open between requests.
_session = requests.Session()

# Models that told us they cannot use tools (so we never retry them).
_NO_TOOLS = set()

# Short casual chat goes to a smaller, much faster model (set NICO_FAST_CHAT=0
# to turn this off). If that model is unavailable we fall back automatically.
FAST_MODEL = os.environ.get("NICO_FAST_MODEL", "llama-3.1-8b-instant")
FAST_CHAT = os.environ.get("NICO_FAST_CHAT", "1") == "1"
_BAD_MODELS = set()

# Tools whose plain result can be spoken as-is, saving a second AI round trip.
DIRECT_TOOLS = {
    "open_app", "open_website", "search_in_browser", "media_control",
    "set_volume", "spotify_search", "whatsapp_message", "take_note",
    "system_status", "take_screenshot", "open_folder", "window_control",
    "current_time",
}


# Extra guidance that makes the AI more careful and more useful.
SMARTS_PROMPT = (
    "\nThink before answering questions that need facts or reasoning. When "
    "background information is supplied, use it and say where it came from "
    "(for example 'according to Wikipedia'). If you are not sure, say so "
    "instead of guessing. Do arithmetic step by step. If a request is "
    "ambiguous, ask one short question. Keep spoken answers short."
)

# Questions that deserve the stronger model and background facts.
_COMPLEX = re.compile(
    r"\b(explain|why|how does|how do|compare|difference|calculate|solve|prove|"
    r"derive|essay|summari[sz]e|translate|write|code|program|debug|plan|analy[sz]e|"
    r"step by step|pros and cons|history of|define)\b",
    re.IGNORECASE,
)

# Each group of tools is only sent when the message mentions it. Fewer tools
# means a smaller request and a faster answer.
_TOOL_GROUPS = [
    (r"\b(play|pause|resume|skip|next|previous|song|music|spotify|volume|louder|quieter|mute|unmute|track|turn (?:it )?(?:up|down))\b",
     {"media_control", "spotify_search", "set_volume"}),
    (r"\b(open|launch|start|close|quit|exit|search|google|youtube|website|site|browse|app|go to|visit)\b",
     {"open_app", "open_website", "search_in_browser", "close_app"}),
    (r"\b(file|files|folder|note|notes|download|downloads|document|documents|desktop|picture|pictures|music|videos|read|write|delete|list|save)\b",
     {"take_note", "read_notes", "open_folder", "list_folder", "read_file", "write_file", "delete_file"}),
    (r"\b(cpu|memory|ram|disk|battery|status|screenshot|window|windows|minimi[sz]e|lock|sleep|restart|reboot|shut|shutdown|power|time|date|camera|see|look|photo|command|powershell|run|desktop|cancel)\b",
     {"system_status", "take_screenshot", "window_control", "power", "current_time", "run_command", "look_through_camera"}),
    (r"\b(e-?mails?|mail|inbox|whatsapp|instagram|insta|message|messages|dm|dms|reply|contact|contacts|notification|notifications|text|send)\b",
     {"check_email", "read_email", "search_email", "send_email", "read_messages",
      "send_whatsapp", "save_contact", "open_instagram", "whatsapp_message"}),
]
_GROUPED = set().union(*(names for _, names in _TOOL_GROUPS))


def _select_tools(message):
    """Only the tools this message could need (all of them if unsure)."""
    wanted = set()
    for pattern, names in _TOOL_GROUPS:
        if re.search(pattern, str(message), re.IGNORECASE):
            wanted |= names
    schemas = pc_tools.TOOL_SCHEMAS
    if not wanted:
        return schemas
    # Tools that aren't in any group (added later) are always offered.
    chosen = [
        s for s in schemas
        if s["function"]["name"] in wanted or s["function"]["name"] not in _GROUPED
    ]
    return chosen or schemas


def _local_fallback(messages, max_tokens, on_sentence):
    """Answer from the model on this PC when Groq can't be used."""
    try:
        if not local_ai.available():
            return None
        reply, ok = local_ai.chat(messages, max_tokens, TEMPERATURE, on_sentence)
        return (reply, True) if ok else None
    except Exception:
        return None


class _ToolsRejected(Exception):
    """Groq refused the request because of the tools it carried."""

# Groq also hosts speech, voice and safety models that can't chat.
NON_CHAT_MARKERS = ("whisper", "tts", "guard", "orpheus", "playai", "embed")


def _headers():
    return {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }


GREETING_INPUTS = {
    "hi",
    "hello",
    "hey",
    "hiya",
    "sup",
    "good morning",
    "good afternoon",
    "good evening",
    "how are you",
    "how's it going",
    "whats up",
    "what's up",
}

WEB_TRIGGERS = (
    "search the web",
    "search online",
    "look online",
    "look it up",
    "find online",
    "check online",
    "on the internet",
    "latest",
    "currently",
    "current price",
    "current weather",
    "today's news",
    "today news",
    "recent news",
    "breaking news",
    "this week",
    "this month",
    "up to date",
    "up-to-date",
    "right now",
    "as of today",
)


def check_connection():
    """True when a key is set and Groq accepts it."""
    if not GROQ_API_KEY:
        return False

    try:
        response = _session.get(
            GROQ_MODELS_URL,
            headers=_headers(),
            timeout=(3, 8),
        )
        response.raise_for_status()
        return True
    except requests.RequestException:
        return False


def fetch_models():
    """Return the chat models available on your Groq account."""
    if not GROQ_API_KEY:
        return [DEFAULT_MODEL]

    try:
        response = _session.get(
            GROQ_MODELS_URL,
            headers=_headers(),
            timeout=(3, 8),
        )
        response.raise_for_status()
        data = response.json()

        if not isinstance(data, dict):
            return [DEFAULT_MODEL]

        models = sorted(
            item["id"].strip()
            for item in data.get("data", [])
            if isinstance(item, dict)
            and isinstance(item.get("id"), str)
            and item["id"].strip()
            and not any(
                marker in item["id"].lower()
                for marker in NON_CHAT_MARKERS
            )
        )
        return models or [DEFAULT_MODEL]

    except (requests.RequestException, ValueError, TypeError):
        return [DEFAULT_MODEL]


def warm_model(model=None):
    """Open the connection to Groq ahead of time (saves the first handshake)."""
    if not GROQ_API_KEY:
        return False
    try:
        _session.get(GROQ_MODELS_URL, headers=_headers(), timeout=(3, 6))
        return True
    except requests.RequestException:
        return False


def should_search_web(user_message):
    """Search only when the user asks for live or explicitly online info."""
    if not isinstance(user_message, str):
        return False

    text = user_message.lower().strip()

    if not text:
        return False

    if text in GREETING_INPUTS:
        return False

    quick_phrases = (
        "how are you",
        "how's it going",
        "thank you",
        "thanks",
        "who made you",
        "who created you",
        "what can you do",
        "tell me a joke",
        "write a poem",
        "write a story",
        "write code",
        "help me brainstorm",
        "design a prototype",
        "make a prototype",
        "debug this",
        "fix this code",
    )

    if any(phrase in text for phrase in quick_phrases):
        return False

    return any(trigger in text for trigger in WEB_TRIGGERS)


def search_web(query, max_results=3):
    """Return a few web results, or [] if search is unavailable."""
    try:
        from urllib.parse import urlparse
        from ddgs import DDGS

        if not isinstance(query, str) or not query.strip():
            return []

        results = DDGS(timeout=5).text(
            query,
            max_results=max_results,
        )

        cleaned = []

        for result in results or []:
            if not isinstance(result, dict):
                continue

            url = result.get("href") or result.get("url")

            if not isinstance(url, str):
                continue

            parsed = urlparse(url)

            if parsed.scheme not in ("http", "https"):
                continue

            if not parsed.netloc:
                continue

            cleaned.append({
                "title": str(result.get("title") or "Web result"),
                "url": url,
                "snippet": str(
                    result.get("body")
                    or result.get("snippet")
                    or ""
                )[:1000],
            })

        return cleaned[:max(0, max_results)]

    except Exception:
        return []


def build_messages(
    history,
    user_message,
    knowledge_results=None,
    web_results=None,
    web_search_attempted=False,
):
    """Build the system prompt, filtered history, and model token limit."""
    if not isinstance(user_message, str):
        user_message = ""

    text = user_message.lower().strip()
    is_simple = (
        text in GREETING_INPUTS
        or len(user_message.split()) <= 5
    )

    if is_simple:
        system_prompt = SHORT_SYSTEM_PROMPT
        history_limit = SIMPLE_HISTORY_LIMIT
        num_predict = SIMPLE_NUM_PREDICT
    else:
        system_prompt = FULL_SYSTEM_PROMPT
        history_limit = COMPLEX_HISTORY_LIMIT
        num_predict = COMPLEX_NUM_PREDICT

    local_date = datetime.now().astimezone().strftime("%Y-%m-%d")
    system_prompt += f"\nLocal date: {local_date}." + SMARTS_PROMPT

    valid_web_results = []

    if isinstance(web_results, (list, tuple)):
        for result in web_results:
            if not isinstance(result, dict):
                continue

            title = result.get("title")
            url = result.get("url")
            snippet = result.get("snippet")

            if (
                isinstance(title, str)
                and isinstance(url, str)
                and isinstance(snippet, str)
            ):
                valid_web_results.append({
                    "title": title,
                    "url": url,
                    "snippet": snippet,
                })

    if valid_web_results:
        system_prompt += (
            "\nUse the supplied search results for current facts. "
            "Do not invent details or citations. If results are incomplete "
            "or disagree, be clear about that."
        )

        for index, result in enumerate(valid_web_results[:3], start=1):
            system_prompt += (
                f"\n\nSearch result {index}:"
                f"\nTitle: {result['title']}"
                f"\nURL: {result['url']}"
                f"\nSnippet: {result['snippet']}"
            )

    elif web_search_attempted:
        system_prompt += (
            "\nA live search was attempted but returned no results. "
            "Be upfront that you could not verify current information."
        )

    if isinstance(knowledge_results, (list, tuple)):
        if knowledge_results:
            system_prompt += (
                "\n\nUseful information from local knowledge:"
            )

            for item in knowledge_results[:3]:
                if not isinstance(item, dict):
                    continue

                system_prompt += (
                    f"\n- {str(item.get('title', 'Untitled'))[:200]}: "
                    f"{str(item.get('snippet', ''))[:900]}"
                )

    if not isinstance(history, (list, tuple)):
        history = []

    valid_history = [
        {
            "role": item["role"],
            "content": item["content"],
        }
        for item in history
        if isinstance(item, dict)
        and item.get("role") in ("user", "assistant")
        and isinstance(item.get("content"), str)
    ]

    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(valid_history[-history_limit:])

    if user_message.strip():
        messages.append({
            "role": "user",
            "content": user_message,
        })

    return messages, num_predict


# Compatibility alias for code that uses the old private name.
_build_messages = build_messages


def _error_detail(error):
    """Pull Groq's own error message out of an HTTP error, if any."""
    try:
        body = error.response.json()
        return str(body.get("error", {}).get("message", ""))[:200]
    except Exception:
        return ""


MAX_TOOL_ROUNDS = 4

_SENTENCE_END = re.compile(r"(?<=[.!?])\s")


_FIRST_BREAK = re.compile(r"(?<=[,;:])\s")


def _stream_chat(payload, on_sentence):
    """Stream a reply. Returns (text, tool_calls).

    on_sentence() gets each finished sentence as soon as it exists. The very
    first chunk may also end at a comma, so she starts talking sooner.
    """
    payload = {**payload, "stream": True}
    buffer, parts, calls = "", [], {}
    spoke = False

    with _session.post(
        GROQ_CHAT_URL,
        headers=_headers(),
        json=payload,
        timeout=REQUEST_TIMEOUT,
        stream=True,
    ) as response:
        if response.status_code == 400 and "tools" in payload:
            raise _ToolsRejected(response.text)
        response.raise_for_status()

        for line in response.iter_lines(decode_unicode=True):
            if not line or not line.startswith("data: "):
                continue
            data = line[6:]
            if data == "[DONE]":
                break
            try:
                delta = json.loads(data)["choices"][0]["delta"]
            except (ValueError, KeyError, IndexError, TypeError):
                continue

            for piece in delta.get("tool_calls") or []:
                slot = calls.setdefault(
                    piece.get("index", 0),
                    {"id": "", "type": "function",
                     "function": {"name": "", "arguments": ""}},
                )
                if piece.get("id"):
                    slot["id"] = piece["id"]
                function = piece.get("function") or {}
                if function.get("name"):
                    slot["function"]["name"] += function["name"]
                if function.get("arguments"):
                    slot["function"]["arguments"] += function["arguments"]

            text = delta.get("content") or ""
            if not text:
                continue
            buffer += text
            parts.append(text)

            while True:
                match = _SENTENCE_END.search(buffer)
                if not match and not spoke and len(buffer) >= 40:
                    match = _FIRST_BREAK.search(buffer, 25)
                if not match:
                    break
                sentence = buffer[:match.end()].strip()
                buffer = buffer[match.end():]
                if sentence:
                    spoke = True
                    on_sentence(sentence)

    if buffer.strip():
        on_sentence(buffer.strip())

    tool_calls = [
        calls[i] for i in sorted(calls) if calls[i]["function"]["name"]
    ]
    return "".join(parts).strip(), tool_calls


def _direct_reply(names, results):
    """Speak simple tool results directly, skipping a second AI round trip."""
    try:
        if pc_tools.has_pending_confirmation():
            return pc_tools.pending_summary() or None
    except Exception:
        return None

    if (
        names
        and all(name in DIRECT_TOOLS for name in names)
        and all(
            not r.startswith(("FAILED", "NOT DONE", "There is no tool"))
            for r in results
        )
        and sum(len(r) for r in results) <= 220
    ):
        return " ".join(results)
    return None


def _ollama_available():
    if not OLLAMA_URL:
        return False
    try:
        response = _session.get(
            OLLAMA_URL.rstrip("/"),
            headers={"Content-Type": "application/json"},
            timeout=2,
        )
        return response.status_code == 200 or response.status_code == 404
    except requests.RequestException:
        return False


def ollama_chat(model, messages):
    """Ask a local Ollama model. Returns (reply, ok)."""
    payload = {
        "model": model or OLLAMA_MODEL,
        "messages": messages,
        "temperature": TEMPERATURE,
        "options": {"num_predict": COMPLEX_NUM_PREDICT},
    }
    try:
        response = _session.post(
            OLLAMA_URL.rstrip("/") + "/api/chat",
            headers={"Content-Type": "application/json"},
            json=payload,
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        data = response.json()
        reply = data.get("message", {}).get("content", "") or ""
        return (reply.strip() or "I didn't get a response that time—try again?", True)
    except requests.RequestException:
        return ("I can't reach the local model at " + (OLLAMA_URL or "Ollama URL") + ". Set NICO_OLLAMA_URL or use the Groq backend.", False)
    except Exception as error:
        return ("Local model call failed: " + str(error), False)


def _cache_key(messages):
    import hashlib

    content = json.dumps(messages, sort_keys=True)
    return hashlib.sha256(content.encode()).hexdigest()


def _get_cached(key):
    """Return a cached reply, or None."""
    try:
        import sqlite3
        from config import MEMORY_FILE

        conn = sqlite3.connect(str(MEMORY_FILE))
        row = conn.execute(
            "SELECT reply FROM cache WHERE key = ?", (key,)
        ).fetchone()
        conn.close()
        return row[0] if row else None
    except Exception:
        return None


def _set_cached(key, reply):
    try:
        import sqlite3
        from config import MEMORY_FILE

        conn = sqlite3.connect(str(MEMORY_FILE))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, reply TEXT, created REAL)"
        )
        conn.execute(
            "INSERT OR REPLACE INTO cache(key, reply, created) VALUES (?,?,?)",
            (key, reply, time.time()),
        )
        conn.commit()
        conn.close()
    except Exception:
        pass


def ask(
    model,
    history,
    user_message,
    knowledge_results=None,
    web_results=None,
    web_search_attempted=False,
    on_sentence=None,
):
    if not isinstance(user_message, str) or not user_message.strip():
        return "What would you like to ask?", True

    if not GROQ_API_KEY and not OLLAMA_URL and not local_ai.available():
        return (
            "I don't have a Groq API key or Ollama configured yet. Set "
            "GROQ_API_KEY or NICO_OLLAMA_URL, then restart me.",
            False,
        )

    messages, max_tokens = build_messages(
        history=history,
        user_message=user_message,
        knowledge_results=knowledge_results,
        web_results=web_results,
        web_search_attempted=web_search_attempted,
    )

    active_model = model or DEFAULT_MODEL
    use_tools = (
        pc_tools.looks_like_command(user_message)
        and active_model not in _NO_TOOLS
    )

    # Only cache stand-alone questions. With history, tools or web results
    # the right answer depends on context, so a cached one could be wrong.
    cacheable = (
        not history
        and not use_tools
        and not web_results
        and not web_search_attempted
    )
    key = _cache_key(messages)
    cached = _get_cached(key) if cacheable else None
    if cached is not None:
        if on_sentence:
            on_sentence(cached)
        return cached, True

    netstate.backend = "groq" if GROQ_API_KEY else "ollama"

    chat_model = active_model
    if (
        FAST_CHAT
        and FAST_MODEL
        and FAST_MODEL not in _BAD_MODELS
        and active_model == DEFAULT_MODEL
        and not use_tools
        and not web_results
        and not knowledge_results
        and not _COMPLEX.search(user_message)
        and len(user_message.split()) <= 14
    ):
        chat_model = FAST_MODEL

    local_messages = list(messages)  # clean copy for the local model

    # Local-first (optional, NICO_LOCAL_FIRST=1): casual chat answered on this
    # PC with no network delay. Or no Groq key at all: use the local model.
    casual = (
        not use_tools
        and not web_results
        and not knowledge_results
        and not _COMPLEX.search(user_message)
    )
    if (local_ai.LOCAL_FIRST and casual) or not GROQ_API_KEY:
        local = _local_fallback(local_messages, max_tokens, on_sentence)
        if local:
            netstate.backend = "local"
            if cacheable:
                _set_cached(key, local[0])
            return local

    try:
        rounds = 0

        while True:
            payload = {
                "model": chat_model,
                "messages": messages,
                "temperature": TEMPERATURE,
                "top_p": TOP_P,
                "max_tokens": max_tokens,
                "stream": False,
            }

            if use_tools and rounds < MAX_TOOL_ROUNDS:
                payload["tools"] = _select_tools(user_message)
                payload["tool_choice"] = "auto"

            try:
                if on_sentence:
                    content, tool_calls = _stream_chat(payload, on_sentence)
                else:
                    response = _session.post(
                        GROQ_CHAT_URL,
                        headers=_headers(),
                        json=payload,
                        timeout=REQUEST_TIMEOUT,
                    )
                    if response.status_code == 400 and "tools" in payload:
                        raise _ToolsRejected(response.text)
                    response.raise_for_status()
                    data = response.json()

                    if not isinstance(data, dict):
                        return "I didn't get a valid response that time—try again?", True

                    choices = data.get("choices") or []
                    message = (
                        choices[0].get("message", {})
                        if choices and isinstance(choices[0], dict)
                        else {}
                    )
                    if not isinstance(message, dict):
                        message = {}
                    tool_calls = message.get("tool_calls") or []
                    content = (message.get("content") or "").strip()

            except _ToolsRejected as rejected:
                # This model can't use tools, or it wrote a malformed call.
                actions.log(f"tool request rejected: {str(rejected)[:200]}")
                if "not supported" in str(rejected):
                    _NO_TOOLS.add(active_model)
                use_tools = False
                continue

            except requests.exceptions.HTTPError as error:
                status = getattr(error.response, "status_code", None)
                if chat_model != active_model and status in (400, 404, 429, 503):
                    _BAD_MODELS.add(chat_model)
                    actions.log(f"fast model {chat_model} failed ({status}); using {active_model}")
                    chat_model = active_model
                    continue
                raise

            if tool_calls and "tools" in payload:
                rounds += 1
                messages.append({
                    "role": "assistant",
                    "content": content or "",
                    "tool_calls": tool_calls,
                })

                names, results = [], []
                for call in tool_calls:
                    function = call.get("function", {}) if isinstance(call, dict) else {}
                    try:
                        arguments = json.loads(function.get("arguments") or "{}")
                    except (ValueError, TypeError):
                        arguments = {}

                    name = function.get("name", "")
                    result = pc_tools.run_tool(name, arguments)
                    names.append(name)
                    results.append(result)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call.get("id", ""),
                        "content": result,
                    })

                direct = _direct_reply(names, results)
                if direct:
                    return direct, True
                continue

            if not content:
                return (
                    "I didn't get a response that time—try again?",
                    True,
                )

            if cacheable:
                _set_cached(key, content)
            return (content, True)

    except requests.exceptions.ConnectionError:
        local = _local_fallback(local_messages, max_tokens, on_sentence)
        if local:
            netstate.backend = "local"
            return local
        return (
            "I can't reach Groq right now. Check your internet "
            "connection and try again.",
            False,
        )

    except requests.exceptions.Timeout:
        local = _local_fallback(local_messages, max_tokens, on_sentence)
        if local:
            netstate.backend = "local"
            return local
        return "That took too long. Could you try once more?", True

    except requests.exceptions.HTTPError as error:
        status = getattr(error.response, "status_code", None)
        detail = _error_detail(error)

        if status == 429 or (status or 0) >= 500:  # rate limit or Groq trouble
            local = _local_fallback(local_messages, max_tokens, on_sentence)
            if local:
                netstate.backend = "local"
                return local

        if status in (401, 403):
            return (
                "Groq rejected my API key. Check GROQ_API_KEY "
                "and restart me.",
                False,
            )
        if status == 429:
            return (
                "I've hit Groq's rate limit. Give it a moment and "
                "try again.",
                True,
            )
        if status in (400, 404):
            return (
                f"Groq didn't accept that request. The selected model "
                "may be unavailable, so try another one from the "
                f"model menu. {detail}".strip(),
                True,
            )
        return (
            f"Groq returned HTTP {status or 'unknown'}. {detail}".strip(),
            False,
        )

    except (requests.RequestException, ValueError) as error:
        return (
            f"I hit a problem with the Groq request: {error}",
            False,
        )

    except Exception as error:
        return (
            f"Something unexpected went wrong: {error}",
            False,
        )