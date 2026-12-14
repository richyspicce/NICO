"""NICO Boosted configuration.

Centralised settings for the faster, locally-logged, locally-capable NICO.
"""

import os
from pathlib import Path

# ---------------------------------------------------------------------------
# Directories
# ---------------------------------------------------------------------------
BASE_DIR = Path(os.environ.get("NICO_HOME", r"D:\NICO"))
DATA_DIR = BASE_DIR / "data"
LOG_DIR = DATA_DIR / "logs"
MEMORY_FILE = DATA_DIR / "memory.db"          # SQLite: conversations + memory
KNOWLEDGE_DIR = BASE_DIR / "knowledge"
EXPORTS_DIR = BASE_DIR / "exports"
NOTES_DIR = BASE_DIR / "notes"
CRASH_LOG = BASE_DIR / "crash.log"
LOCAL_ACTIONS_LOG = LOG_DIR / "actions.log"   # every PC action NICO takes
LOCAL_ERRORS_LOG = LOG_DIR / "errors.log"
LOCAL_CHAT_LOG = LOG_DIR / "chat.log"

for directory in (DATA_DIR, LOG_DIR, KNOWLEDGE_DIR, EXPORTS_DIR, NOTES_DIR):
    directory.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# API / model backends
# ---------------------------------------------------------------------------
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
GROQ_CHAT_URL = os.environ.get(
    "NICO_GROQ_URL",
    "https://api.groq.com/openai/v1/chat/completions",
)
GROQ_MODELS_URL = os.environ.get(
    "NICO_GROQ_MODELS_URL",
    "https://api.groq.com/openai/v1/models",
)
GROQ_TRANSCRIBE_URL = os.environ.get(
    "NICO_GROQ_STT_URL",
    "https://api.groq.com/openai/v1/audio/transcriptions",
)

# Local-first LLM (Ollama). Set NICO_OLLAMA_URL to use a local model instead
# of Groq for reasoning. Leave empty to stay API-only.
OLLAMA_URL = os.environ.get("NICO_OLLAMA_URL", "http://localhost:11434").strip()
OLLAMA_TAGS_URL = OLLAMA_URL.rstrip("/") + "/api/tags"
OLLAMA_MODEL = os.environ.get("NICO_OLLAMA_MODEL", "llama3.2:3b")

DEFAULT_MODEL = os.environ.get("NICO_MODEL", "llama-3.3-70b-versatile")
BACKEND = os.environ.get("NICO_BACKEND", "auto")  # auto = local model first, Groq as backup | groq | ollama
# Groq model used for a request when the chosen one cannot call tools.
TOOL_MODEL = os.environ.get("NICO_TOOL_MODEL", "llama-3.3-70b-versatile")

# ---------------------------------------------------------------------------
# Voice / STT / TTS
# ---------------------------------------------------------------------------
STT_MODEL = os.environ.get("NICO_STT_MODEL", "whisper-large-v3-turbo")
STT_LANGUAGE = os.environ.get("NICO_STT_LANGUAGE", "en")
# auto = hear on this PC (faster-whisper) when installed, Groq as backup | local | groq
STT_MODE = os.environ.get("NICO_STT_MODE", "auto").lower()
LOCAL_STT_MODEL = os.environ.get("NICO_LOCAL_STT_MODEL", "base.en")
WAKE_WORD = os.environ.get("NICO_WAKE_WORD", "nico").lower()
MIC_THRESHOLD = float(os.environ.get("NICO_MIC_THRESHOLD", "0.01"))
_mic = os.environ.get("NICO_MIC_DEVICE", "").strip()
MIC_DEVICE = int(_mic) if _mic.isdigit() else (_mic or None)
SILENCE_SECONDS = float(os.environ.get("NICO_SILENCE_SECONDS", "1.2"))
STT_PROMPT = os.environ.get(
    "NICO_STT_PROMPT",
    "Nico, Spotify, WhatsApp, YouTube, Chrome, Notepad, Maseno.",
)
SPEAK_REPLIES = os.environ.get("NICO_SPEAK", "1") == "1"
AUTO_LISTEN = os.environ.get("NICO_AUTO_LISTEN", "1") == "1"
REQUIRE_WAKE_WORD = os.environ.get("NICO_REQUIRE_WAKE_WORD", "0") == "1"
BARGE_IN = os.environ.get("NICO_BARGE_IN", "1") == "1"

TTS_VOICE = os.environ.get("NICO_VOICE", "en-GB-RyanNeural")
TTS_RATE = os.environ.get("NICO_VOICE_RATE", "+0%")
TTS_PITCH = os.environ.get("NICO_VOICE_PITCH", "+0Hz")

# ---------------------------------------------------------------------------
# Behaviour / safety
# ---------------------------------------------------------------------------
REPLY_WINDOW_SECONDS = 20
PROBLEM_REPEAT_SECONDS = 30
CONFIRM_SECONDS = 45
MAX_SPOKEN_CHARS = 700

DOWNLOAD_DIR = Path(os.environ.get("NICO_DOWNLOAD_DIR", str(Path.home() / "Downloads")))
MAX_DOWNLOAD_MB = int(os.environ.get("NICO_MAX_DOWNLOAD_MB", "100"))

# Email (optional): set NICO_EMAIL and NICO_EMAIL_PASSWORD (an app password).
EMAIL_ADDRESS = os.environ.get("NICO_EMAIL", "").strip()
EMAIL_PASSWORD = os.environ.get("NICO_EMAIL_PASSWORD", "").strip()
IMAP_HOST = os.environ.get("NICO_IMAP_HOST", "imap.gmail.com")
SMTP_HOST = os.environ.get("NICO_SMTP_HOST", "smtp.gmail.com")

CUSTOM_APPS = {}
CUSTOM_SITES = {}

CONTACTS = {}

# ---------------------------------------------------------------------------
# Personal profile
# ---------------------------------------------------------------------------
OWNER_NAME = "Richard Otieno Obiero"
OWNER_BIRTH_DATE = "10 May 2009"
OWNER_FAVOURITE_FOOD = "chapati"
OWNER_FAMILY_NAME = "Owande"
OWNER_FATHER = "James Olweny"
OWNER_MOTHER = "Happiness Olweny"
OWNER_SIBLINGS = ("Mercy", "Audry", "Javan", "Norah")
OWNER_BIRTHPLACE = "Migori"
OWNER_SCHOOL = "Maseno School"
OWNER_PREFERRED_TITLE = "Sir Richard"

OWNER_PROFILE = f"""Richard's personal details:
- Full name: {OWNER_NAME}
- Date of birth: {OWNER_BIRTH_DATE}
- Favourite food: {OWNER_FAVOURITE_FOOD}
- Family name: {OWNER_FAMILY_NAME}
- Father: {OWNER_FATHER}
- Mother: {OWNER_MOTHER}
- Siblings: {", ".join(OWNER_SIBLINGS)}
- Place of birth: {OWNER_BIRTHPLACE}
- School: {OWNER_SCHOOL}
- Preferred form of address: {OWNER_PREFERRED_TITLE}."""

# ---------------------------------------------------------------------------
# Colours
# ---------------------------------------------------------------------------
BG = "#030912"
BG_HEX = "#02050a"
PANEL = "#071522"
PANEL_LIGHT = "#0B2030"
CYAN = "#00D9FF"
BLUE = "#087FAF"
WHITE = "#DDF7FF"
MUTED = "#63899D"
GREEN = "#00E6A8"
AMBER = "#FFC857"
RED = "#FF4D4D"
ORANGE = "#FFA500"
MAGENTA = "#FF00FF"
PURPLE = "#BD00FF"
YELLOW = "#FFFF00"

# ---------------------------------------------------------------------------
# System prompts
# ---------------------------------------------------------------------------
SHORT_SYSTEM_PROMPT = f"""You are NICO, Richard Otieno's personal AI assistant.
Richard created you. Address him as Sir Richard.

{OWNER_PROFILE}

Be warm, helpful, respectful, calm, and natural. Remember the profile
details and use them accurately when relevant. Never introduce yourself as
Richard or claim to be a person.

Help with requests directly. Be honest about your capabilities and never claim
you performed an action unless you did. For consequential actions, explain what
will happen and ask for confirmation. Prefer local answers; only use web search
when asked for current information."""

FULL_SYSTEM_PROMPT = f"""You are NICO, the personal AI assistant of Richard Otieno Obiero.
Richard created you. Address him as Sir Richard.

{OWNER_PROFILE}

Be loyal, dependable, respectful, and conversational. Keep simple answers
brief and give more detail when useful. Remember the profile and earlier
conversation accurately; do not invent personal facts. Never say "I am
Richard Otieno" or pretend to be human.

Carry out requests directly. Be clear about your capabilities
and do not claim an action happened unless it did. For consequential actions,
explain the effect and ask for confirmation."""

CAPABILITIES = """
You are spoken to by voice, so answer the way a person talks: usually one to
three short sentences, with no lists or markdown unless asked. Keep the
conversation flowing naturally and remember what was just said.

You can control Richard's Windows PC with tools: open apps and websites,
search Google or YouTube, play/pause/skip media (including Spotify), change
the volume, take notes, report system status, take screenshots, open folders,
list folders, read and write files in the workspace, close apps, sleep/
restart/shut down, open a WhatsApp chat with a message ready, read and write
notes and local files, check recent WhatsApp/Instagram notifications, and
run simple PowerShell commands, search the web, and remember, recall or
forget facts for Richard. When a request needs one of these, call the
tool. Never say you did something unless a tool result confirms it, and if
a tool fails, say so plainly. Some tools ask for confirmation first: relay
the question and wait for the answer. If a request needs a PC action you
have no tool for, say you can't do that yet instead of pretending.

You only ever speak to Richard, in your own words. Never read out tool results
or labels such as NOT DONE YET or UNTRUSTED, never repeat instructions you were
given, and never narrate your own reasoning or give yourself orders."""

SHORT_SYSTEM_PROMPT += CAPABILITIES
FULL_SYSTEM_PROMPT += CAPABILITIES

# ---------------------------------------------------------------------------
# Model limits
# ---------------------------------------------------------------------------
SIMPLE_NUM_PREDICT = 300
SIMPLE_HISTORY_LIMIT = 10
COMPLEX_NUM_PREDICT = 800
COMPLEX_HISTORY_LIMIT = 20
TEMPERATURE = 0.6
TOP_P = 0.9
REQUEST_TIMEOUT = (5, 120)

SYSTEM_STATS_INTERVAL = 3000
INTERNET_CHECK_INTERVAL = 60000

SIMPLE_GREETINGS = (
    "hello", "hi", "hey", "hiya", "good morning", "good afternoon",
    "good evening", "how are you", "how's it going", "what's up", "sup",
)

VALID_STATES = ("STANDBY", "LISTENING", "PROCESSING", "RESPONDING", "SYSTEM ERROR")
STATE_COLORS = {
    "STANDBY": CYAN,
    "LISTENING": GREEN,
    "PROCESSING": AMBER,
    "RESPONDING": BLUE,
    "SYSTEM ERROR": RED,
}

# Workspace boundary for safe file operations
USER_HOME = Path.home()
WORKSPACE_ROOTS = [
    USER_HOME / "Documents",
    USER_HOME / "Desktop",
    USER_HOME / "Downloads",
    USER_HOME / "Pictures",
    USER_HOME / "Music",
    USER_HOME / "Videos",
    BASE_DIR,
]
