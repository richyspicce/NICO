"""NICO's local brain: instant answers and PC actions with no internet and no AI model.

Order of work for every request (see assistant._respond):
  1. pending yes/no  2. voice-app commands  3. THIS FILE  4. open/search/notes  5. AI model

Anything handled here costs zero API calls and answers in milliseconds.
"""

import random
import re
from datetime import datetime

import actions
import config as C
import pc_tools
import hud
from database import forget_fact, list_facts, save_fact, search_facts

TITLE = C.OWNER_PREFERRED_TITLE

_LEAD = re.compile(
    r"^\s*(?:(?:please|kindly|nico|could you|can you|would you|ok|okay)[,\s]+)+",
    re.IGNORECASE,
)


def _norm(text):
    words = actions._normalize(text).split()
    words = actions._trim(words, actions._FILLER_START, actions._FILLER_END)
    return " ".join(words)


# ------------------------------------------------------------- memory

_REMEMBER = re.compile(
    r"^(?:please\s+)?(?:remember|memorize|keep in mind|make a mental note)"
    r"(?:\s+that)?[\s,:]+(.+)$",
    re.IGNORECASE | re.DOTALL,
)
_FORGET = re.compile(
    r"^(?:please\s+)?forget(?:\s+(?:that|about))?[\s,:]+(.+)$",
    re.IGNORECASE | re.DOTALL,
)
_RECALL_ALL = re.compile(
    r"what do you (?:remember|know)(?: about me)?|what have i told you|"
    r"list (?:my )?(?:facts|memories)|what do you know about me"
)
_RECALL_TOPIC = re.compile(r"what do you (?:remember|know) about (.+)|do you remember (.+)")


def _memory(text):
    match = _REMEMBER.match(text)
    if match:
        fact = save_fact(match.group(1).strip())
        if fact is None:
            return f"I couldn't save that, {TITLE}."
        return f"Got it, {TITLE}. I'll remember that {fact}."

    match = _FORGET.match(text)
    if match:
        topic = match.group(1).strip()
        if _norm(topic) in ("it", "that", "this", "about it", ""):
            return None
        count = forget_fact(topic)
        if count:
            return f"Forgotten, {TITLE}. I removed {count} thing{'s' if count != 1 else ''}."
        return f"I couldn't find anything about that to forget, {TITLE}."

    n = _norm(text)

    if _RECALL_ALL.fullmatch(n):
        facts = list_facts(10)
        if not facts:
            return f"You haven't asked me to remember anything yet, {TITLE}."
        return "Here's what I remember: " + "; ".join(facts) + "."

    match = _RECALL_TOPIC.fullmatch(n)
    if match:
        topic = match.group(1) or match.group(2)
        facts = search_facts(topic)
        if facts:
            return "I remember: " + "; ".join(facts) + "."
        return f"I don't have anything about {topic} yet, {TITLE}."

    return None


# ---------------------------------------------------- profile + chat

def _age():
    try:
        born = datetime.strptime(C.OWNER_BIRTH_DATE, "%d %B %Y")
    except ValueError:
        return None
    today = datetime.now()
    return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def _greeting(_m=None):
    hour = datetime.now().astimezone().hour
    word = (
        "Good morning" if 5 <= hour < 12
        else "Good afternoon" if 12 <= hour < 17
        else "Good evening" if 17 <= hour < 22
        else "Hello"
    )
    return f"{word}, {TITLE}. How can I help?"


JOKES = (
    "Why do programmers prefer dark mode? Because light attracts bugs.",
    "I would tell you a UDP joke, but you might not get it.",
    "There are ten kinds of people: those who understand binary and those who don't.",
    "Why did the computer go to the doctor? It had a virus.",
    "I told my computer I needed a break. It said, no problem, I'll go to sleep.",
)

_CHAT = [
    (r"hi|hello|hey|hiya|good morning|good afternoon|good evening", _greeting),
    (r"how are you|how are you doing|how is it going|hows it going|whats up|sup",
     lambda m: f"I'm doing well, {TITLE}. What can I do for you?"),
    (r"who are you|what is your name|whats your name",
     lambda m: f"I'm NICO, your personal assistant. You built me, {TITLE}."),
    (r"who made you|who created you|who built you|who is your creator",
     lambda m: f"You did, {TITLE}."),
    (r"thanks|thank you|thank you nico|thanks nico|cheers",
     lambda m: f"You're welcome, {TITLE}."),
    (r"tell a joke|joke|make laugh|tell me a joke|tell joke",
     lambda m: random.choice(JOKES)),
    (r"what can you do|help|what are your abilities|what are your commands",
     lambda m: (
         "I can open apps, websites and folders, control music and volume, "
         "take notes and screenshots, check your PC, manage files, read your "
         "messages, remember things for you, and chat. Just ask, " + TITLE + ".")),
]

_PROFILE = [
    (r"what is my name|whats my name|who am i|do you know my name",
     lambda m: f"You're {C.OWNER_NAME}, and I call you {TITLE}."),
    (r"when was i born|when is my birthday|my birthday|my date of birth|"
     r"what is my date of birth|whats my date of birth",
     lambda m: f"You were born on {C.OWNER_BIRTH_DATE}, {TITLE}."),
    (r"how old am i|what is my age|whats my age",
     lambda m: (f"You're {_age()} years old, {TITLE}." if _age() is not None
                else f"You were born on {C.OWNER_BIRTH_DATE}, {TITLE}.")),
    (r"what is my favou?rite food|whats my favou?rite food|what do i like to eat",
     lambda m: f"Your favourite food is {C.OWNER_FAVOURITE_FOOD}, {TITLE}."),
    (r"who is my (?:father|dad)|what is my fathers name|whats my fathers name",
     lambda m: f"Your father is {C.OWNER_FATHER}."),
    (r"who is my (?:mother|mum|mom)|what is my mothers name|whats my mothers name",
     lambda m: f"Your mother is {C.OWNER_MOTHER}."),
    (r"who are my (?:siblings|brothers and sisters)|my siblings|"
     r"how many siblings do i have",
     lambda m: f"You have {len(C.OWNER_SIBLINGS)} siblings: {', '.join(C.OWNER_SIBLINGS)}."),
    (r"where was i born|my place of birth|my birthplace",
     lambda m: f"You were born in {C.OWNER_BIRTHPLACE}, {TITLE}."),
    (r"what school do i (?:go to|attend)|where do i (?:school|study)|"
     r"which school do i (?:go to|attend)|my school",
     lambda m: f"You're at {C.OWNER_SCHOOL}, {TITLE}."),
    (r"what is my family name|whats my family name|my surname",
     lambda m: f"Your family name is {C.OWNER_FAMILY_NAME}."),
]


# -------------------------------------------------------------- tasks

def _do(tool, args, done=None):
    """Run a PC tool. Hands back a spoken reply, or the confirmation question."""
    result = pc_tools.run_tool(tool, args)
    if pc_tools.has_pending_confirmation():
        return pc_tools.pending_summary()
    if result.startswith("FAILED:"):
        return f"I couldn't do that, {TITLE}. {result[7:].strip()}"
    return done or result


def _volume_relative(m):
    text = m.string
    args = {"action": "up" if re.search(r"\b(up|louder)\b", text) else "down"}
    amount = re.search(r"\b(\d{1,3})\b", text)
    if amount:
        args["amount"] = int(amount.group(1))
    return _do("set_volume", args, f"Volume {args['action']}, {TITLE}.")


_NOT_APPS = {"it", "that", "this", "everything", "all", "listening", "talking",
             "nico", "the", "me", "up", "down"}


def _close(m):
    name = m.group(1).strip()
    if name in _NOT_APPS or name.startswith("nico"):
        return None
    return _do("close_app", {"name": name})


def _spotify(m):
    query = (m.group(1) or m.group(2) or "").strip()
    if not query:
        return None
    return _do("spotify_search", {"query": query}, f"Searching Spotify for {query}, {TITLE}.")


def _read_messages(m):
    app = m.group(1) if m.group(1) in ("whatsapp", "instagram") else "all"
    result = _do("read_messages", {"app": app})
    if result.startswith("UNTRUSTED"):
        result = result.split("\n", 1)[1] if "\n" in result else result
    return result


_FOLDER = r"(downloads|documents|desktop|pictures)(?: folder)?|(music|videos|screenshots|nico) folder"

_TASKS = [
    (r"(?:hide|close|clear|dismiss|remove|put away)(?: the)?(?: images?| pictures?| photos?| pics?)",
     lambda m: hud.hide()),
    (r"show(?: me)?(?: my)? (?:latest|last|recent) screenshot",
     lambda m: hud.show_latest_screenshot()),
    (r"(?:show|display|pull up|find|get)(?: me)?(?: an?| some| the)? "
     r"(?:images?|pictures?|photos?|pics?|wallpapers?)(?: of| for| about)? (.+)",
     lambda m: hud.show(m.group(1))),
    (r"(?:pause|resume|continue|play)(?: the)?(?: music| song| video| track| spotify| playback)?",
     lambda m: _do("media_control", {"action": "play_pause"}, f"Done, {TITLE}.")),
    (r"stop(?: the)? (?:music|song|video|track|playback)",
     lambda m: _do("media_control", {"action": "stop"}, f"Stopped, {TITLE}.")),
    (r"(?:play )?(?:the )?next(?: song| track| one)?|skip(?: the)?(?: song| track| this)?",
     lambda m: _do("media_control", {"action": "next"}, f"Next track, {TITLE}.")),
    (r"(?:play )?(?:the )?(?:previous|last) (?:song|track|one)|previous|go back a (?:song|track)",
     lambda m: _do("media_control", {"action": "previous"}, f"Previous track, {TITLE}.")),
    (r"(?:turn )?(?:the )?(?:volume|sound) (?:up|down)(?: by \d{1,3}(?: percent)?)?|"
     r"turn (?:it |the volume |the sound )?(?:up|down)|louder|quieter|softer|"
     r"make it (?:louder|quieter)",
     _volume_relative),
    (r"(?:un)?mute(?: the)?(?: sound| volume| pc| computer)?",
     lambda m: _do("set_volume", {"action": "mute"}, f"Done, {TITLE}.")),
    (r"(?:set )?(?:the )?volume (?:to|at) (\d{1,3})(?: percent)?",
     lambda m: _do("set_volume", {"action": "set", "amount": int(m.group(1))},
                   f"Volume set, {TITLE}.")),
    (r"(?:take|grab|capture) (?:a )?(?:screenshot|screen shot|screen capture)",
     lambda m: _do("take_screenshot", {})),
    (r"system status|pc status|how is (?:my|the) (?:pc|computer|laptop)(?: doing)?|"
     r"battery(?: level| status)?|how much battery(?: do i have| is left)?|"
     r"cpu usage|memory usage",
     lambda m: _do("system_status", {})),
    (r"(?:open|show) (?:my )?(?:" + _FOLDER + r")",
     lambda m: _do("open_folder", {"name": m.group(1) or m.group(2)})),
    (r"(?:list|what is in|whats in) (?:my )?(?:" + _FOLDER + r")",
     lambda m: _do("list_folder", {"name": m.group(1) or m.group(2)})),
    (r"(?:show|go to)(?: the)? desktop",
     lambda m: _do("window_control", {"action": "show_desktop"}, f"Done, {TITLE}.")),
    (r"minimi[sz]e (?:all|everything)(?: windows)?",
     lambda m: _do("window_control", {"action": "minimize_all"}, f"Done, {TITLE}.")),
    (r"switch (?:window|windows|app)",
     lambda m: _do("window_control", {"action": "switch_window"}, f"Done, {TITLE}.")),
    (r"lock(?: the| my)?(?: screen| pc| computer| laptop)?",
     lambda m: _do("window_control", {"action": "lock_screen"}, f"Locking, {TITLE}.")),
    (r"cancel (?:the )?(?:shutdown|restart)",
     lambda m: _do("power", {"action": "cancel"})),
    (r"shut ?down(?: the| my)?(?: pc| computer| laptop)?|(?:power|turn) off(?: the| my) (?:pc|computer|laptop)",
     lambda m: _do("power", {"action": "shutdown"})),
    (r"(?:restart|reboot)(?: the| my)?(?: pc| computer| laptop)?",
     lambda m: _do("power", {"action": "restart"})),
    (r"put (?:the |my )?(?:pc|computer|laptop) to sleep|sleep (?:the )?(?:pc|computer|laptop)",
     lambda m: _do("power", {"action": "sleep"})),
    (r"(?:close|quit|kill|terminate)(?: down)?(?: the| my)? ([a-z0-9 .+&-]{2,40}?)"
     r"(?: app| window| program| application)?",
     _close),
    (r"(?:play|search|find|look up|search for) (.+?) (?:on|in) spotify|spotify (?:search|play)(?: for)? (.+)",
     _spotify),
    (r"(?:read|check)(?: my)? (whatsapp|instagram|messages|notifications)(?: messages| notifications)?",
     _read_messages),
]


def _match(table, n):
    for pattern, handler in table:
        found = re.fullmatch(pattern, n)
        if found:
            reply = handler(found)
            if reply is not None:
                return reply
    return None


def handle(text):
    """Return NICO's reply if this needs no AI model, else None."""
    if not isinstance(text, str) or not text.strip():
        return None

    cleaned = _LEAD.sub("", text).strip()

    reply = _memory(cleaned)
    if reply is not None:
        return reply

    n = _norm(cleaned)
    if not n or len(n.split()) > 14:
        return None

    for table in (_PROFILE, _CHAT, _TASKS):
        reply = _match(table, n)
        if reply is not None:
            return reply

    return None
