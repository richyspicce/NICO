"""Email, WhatsApp and Instagram for NICO.

What she can do once connected (run  python connect_accounts.py  first):

EMAIL (Gmail or Yahoo, through an app password)
  "check my email"            reads the latest unread senders and subjects
  "read email two"            reads one message aloud
  "search my email for X"
  "send an email to Mercy saying ..."   asks you to say "confirm" first
  She also tells you when a new email arrives.

WHATSAPP (WhatsApp Desktop on this PC)
  "check my WhatsApp"         reads recent message notifications
  "send a WhatsApp to Mercy saying I'm on my way"
                              opens the chat, then sends it after you say
                              "confirm". Only into a WhatsApp window.
  She also tells you who messaged you.

INSTAGRAM
  "check my Instagram"        reads recent message notifications
  "open Instagram messages"   opens your inbox in the browser
  (Instagram gives programs no safe way to send messages, so she can't.)

WhatsApp and Instagram have no official way for a program to read a personal
account, so she reads the notification pop-ups Windows already shows you.
Turn notifications on for both (and for Chrome if you use Instagram there).

Contacts live in D:\\NICO\\data\\contacts.json. Say
"save contact Mercy phone 0712 345 678" or edit the file.
"""

import email
import json
import os
import re
import threading
import time
from pathlib import Path

import config

# The email and web modules read these from config when they are imported, so
# fill in anything missing first (values come from your environment).
for _name, _env, _default in (
    ("EMAIL_ADDRESS", "NICO_EMAIL", ""),
    ("EMAIL_PASSWORD", "NICO_EMAIL_PASSWORD", ""),
    ("IMAP_HOST", "NICO_IMAP_HOST", "imap.gmail.com"),
    ("SMTP_HOST", "NICO_SMTP_HOST", "smtp.gmail.com"),
):
    if not hasattr(config, _name):
        setattr(config, _name, os.environ.get(_env, _default).strip())
if not hasattr(config, "DOWNLOAD_DIR"):
    config.DOWNLOAD_DIR = Path.home() / "Downloads"
if not hasattr(config, "MAX_DOWNLOAD_MB"):
    config.MAX_DOWNLOAD_MB = 200
if not hasattr(config, "CONTACTS"):
    config.CONTACTS = {}
if not hasattr(config, "EMAIL_CONTACTS"):
    config.EMAIL_CONTACTS = {}

import actions  # noqa: E402
import email_tools  # noqa: E402
import groq_client  # noqa: E402
import messages  # noqa: E402
import pc_tools  # noqa: E402
import safety  # noqa: E402
import winkeys  # noqa: E402
from safety import ToolError  # noqa: E402

TITLE = getattr(config, "OWNER_PREFERRED_TITLE", "Sir")
CONTACTS_FILE = config.DATA_DIR / "contacts.json"
EMAIL_POLL_SECONDS = float(os.environ.get("NICO_EMAIL_POLL_SECONDS", "120"))
WHATSAPP_DELAY = float(os.environ.get("NICO_WHATSAPP_DELAY", "4.0"))

# "off" = silent, "sender" = who it is from, "full" = read the message out.
announce_mode = os.environ.get("NICO_ANNOUNCE", "sender").lower()
if announce_mode not in ("off", "sender", "full"):
    announce_mode = "sender"

_announce = None
_watchers = []


# ----------------------------------------------------------------- contacts

def _phone(value):
    text = str(value).strip()
    digits = re.sub(r"\D", "", text)
    if not text.startswith("+"):
        if digits.startswith("0") and len(digits) == 10:
            digits = "254" + digits[1:]  # Kenyan 07xx / 01xx numbers
        elif len(digits) == 9 and digits[0] in "71":
            digits = "254" + digits
    if not 8 <= len(digits) <= 15:
        raise ToolError("That doesn't look like a valid phone number.")
    return digits


def load_contacts():
    """Read contacts.json into the lists the WhatsApp and email tools use."""
    try:
        data = json.loads(CONTACTS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if not isinstance(data, dict):
        return
    for name, info in data.items():
        key = str(name).strip().lower()
        if isinstance(info, str):
            info = {"phone": info}
        if not key or not isinstance(info, dict):
            continue
        try:
            if info.get("phone"):
                config.CONTACTS[key] = _phone(info["phone"])
        except ToolError:
            pass
        if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", str(info.get("email", ""))):
            config.EMAIL_CONTACTS[key] = info["email"].strip()


def save_contact(name, phone=None, email_address=None):
    name = re.sub(r"\s+", " ", str(name)).strip().lower()
    if not name or len(name) > 40:
        raise ToolError("I need a name for the contact.")
    if not phone and not email_address:
        raise ToolError("I need a phone number or an email address.")

    try:
        data = json.loads(CONTACTS_FILE.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}

    entry = data.get(name) if isinstance(data.get(name), dict) else {}
    if phone:
        entry["phone"] = _phone(phone)
    if email_address:
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", str(email_address).strip()):
            raise ToolError("That email address doesn't look right.")
        entry["email"] = str(email_address).strip()
    data[name] = entry

    CONTACTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONTACTS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    load_contacts()
    actions.log(f"saved contact {name}")
    return f"Saved {name.title()} to your contacts."


def _find_number(contact):
    key = str(contact).strip().lower()
    number = config.CONTACTS.get(key)
    if number is None and re.fullmatch(r"\+?[\d ]{7,18}", key):
        number = _phone(key)
    if number is None:
        raise ToolError(
            f"I don't have a number for {contact}. Say: save contact "
            f"{contact} phone, then the number."
        )
    return str(number)


# ----------------------------------------------------------------- WhatsApp

def send_whatsapp(contact, message):
    """Open the chat with the message typed in, then send it when you confirm."""
    _find_number(contact)  # fail early if we don't know them
    message = str(message).strip()[:1000]
    if not message:
        raise ToolError("What should the message say?")
    name = str(contact).strip().title()

    def run():
        pc_tools.whatsapp_message(contact, message)  # opens the chat, text ready
        time.sleep(WHATSAPP_DELAY)
        title = winkeys.foreground_title()
        if "whatsapp" not in title.lower():
            return (
                f"I opened the chat with {name}, but WhatsApp isn't in front, "
                "so I haven't sent it. The message is ready for you to send."
            )
        winkeys.tap(winkeys.VK["enter"])
        actions.log(f"whatsapp sent to {name}")
        return f"Sent your WhatsApp message to {name}."

    return safety.ask_confirmation(
        f"Shall I send this WhatsApp message to {name}? It says: {message[:150]}",
        run,
        strict=True,
    )


def open_instagram(section="inbox"):
    url = {
        "inbox": "https://www.instagram.com/direct/inbox/",
        "home": "https://www.instagram.com/",
    }.get(str(section).lower(), "https://www.instagram.com/direct/inbox/")
    actions._open_url(url)
    actions.log(f"opened {url}")
    return "Opened Instagram messages in your browser."


# -------------------------------------------------------------------- email

def send_email_to(to, subject, body):
    """Like send_email, but also accepts a contact's name."""
    to = str(to).strip()
    if "@" not in to:
        address = config.EMAIL_CONTACTS.get(to.lower())
        if not address:
            raise ToolError(
                f"I don't have an email address for {to}. Add it to "
                f"{CONTACTS_FILE.name} or say the full address."
            )
        to = address
    return email_tools.send_email(to, subject, body)


def _strip_note(text):
    for note in (email_tools.UNTRUSTED_NOTE, messages.UNTRUSTED_NOTE):
        if text.startswith(note):
            return text[len(note):]
    return text


def _untainted(call, *args):
    """Run a reader for her own speech, not for the AI.

    The AI never sees this text, so it can't be tricked by it and it must not
    make later confirmations stricter.
    """
    was = safety.is_tainted()
    try:
        return call(*args)
    finally:
        if not was:
            safety.reset_taint()


def _speak_lines(text):
    lines = [re.sub(r"^\d+\.\s*", "", line).strip() for line in text.splitlines() if line.strip()]
    ordinals = ("First", "Second", "Third", "Fourth", "Fifth")
    return " ".join(
        f"{ordinals[i]}: {line.rstrip('.?! ')}." for i, line in enumerate(lines[:5])
    )


_NUMBER_WORDS = {
    "one": 1, "first": 1, "two": 2, "second": 2, "three": 3, "third": 3,
    "four": 4, "fourth": 4, "five": 5, "fifth": 5,
}


def _read_email_aloud(number):
    text = _strip_note(_untainted(email_tools.read_email, number))
    head, _, body = text.partition("\n\n")
    sender = re.search(r"From:\s*(.*)", head)
    subject = re.search(r"Subject:\s*(.*)", head)
    sender = re.sub(r"\s*<[^>]*>", "", sender.group(1)).strip('" ') if sender else "someone"
    body = body.strip()[:700]
    cut = max(body.rfind(". "), body.rfind("? "), body.rfind("! "))
    if len(body) == 700 and cut > 200:
        body = body[:cut + 1]
    return (
        f"Email from {sender}. Subject: {subject.group(1) if subject else 'none'}. "
        f"{body or 'There is no text in it.'}"
    )


# --------------------------------------------------------- spoken commands

def _n(text):
    text = str(text).lower().replace("'", "").replace("\u2019", "")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s@.]", " ", text)).strip(" .")


_LEAD = r"(?:(?:please|hey|nico|can you|could you|would you)\s+)*"
_EMAIL = r"(?:e ?mails?|inbox|mail)"

_EMAIL_CHECK = re.compile(
    rf"^{_LEAD}(?:check|open|show|read|any)\s+(?:me\s+)?(?:my\s+|the\s+)?"
    rf"(?:new\s+|unread\s+|latest\s+|recent\s+)?{_EMAIL}(?:\s+please)?$"
    r"|^(?:do i have|have i got|did i get)\s+(?:any\s+)?(?:new\s+)?(?:e ?mails?|mail)$"
)
_EMAIL_READ = re.compile(
    r"^(?:read|open)\s+(?:me\s+)?(?:e ?mail|message|mail)\s+(?:number\s+)?"
    r"(one|two|three|four|five|first|second|third|fourth|fifth|\d)$"
    r"|^read\s+(?:me\s+)?the\s+(first|second|third|fourth|fifth)\s+(?:e ?mail|one|message)$"
)
_EMAIL_SEARCH = re.compile(rf"^search\s+(?:my\s+)?{_EMAIL}\s+for\s+(.+)$")
_MSG_CHECK = re.compile(
    rf"^{_LEAD}(?:check|read|show|any)\s+(?:me\s+)?(?:my\s+)?"
    r"(?:new\s+|latest\s+|recent\s+)?(whatsapp|instagram|insta|messages?|notifications?)"
    r"(?:\s+messages?)?(?:\s+please)?$"
    r"|^(?:do i have|have i got|did i get)\s+(?:any\s+)?(?:new\s+)?"
    r"(whatsapp|instagram|insta|messages?)$"
)
_IG_OPEN = re.compile(r"^open\s+(?:my\s+)?(?:instagram|insta)\s+(?:messages|dms?|inbox|chats?)$")
_SAVE_CONTACT = re.compile(
    r"^(?:save|add)\s+(?:a\s+)?(?:new\s+)?contact\s+(?P<name>[a-z][a-z ]{0,30}?)\s+"
    r"(?:phone\s+|number\s+|whatsapp\s+)?(?:is\s+|as\s+)?(?P<num>\+?\d[\d ]{6,18})$"
)
_ANN_OFF = re.compile(
    r"^(?:stop|turn off|mute|no more)\s+(?:the\s+)?(?:message\s+|email\s+)?"
    r"(?:announcing|announcements?|notifications?)\b.*$"
)
_ANN_ON = re.compile(
    r"^(?:start|turn on|resume|enable)\s+(?:the\s+)?(?:message\s+|email\s+)?"
    r"(?:announcing|announcements?|notifications?)\b.*$"
    r"|^tell me when i get (?:a\s+)?(?:new\s+)?(?:messages?|e ?mails?)$"
)
_ANN_FULL = re.compile(r"^read (?:my )?(?:new )?(?:messages|emails) (?:out loud|aloud) when they (?:arrive|come)\b.*$")

_WA_SEND = re.compile(
    r"^\s*(?:(?:please|hey|nico)[,\s]+)*(?:send|write|text|message|whatsapp|reply to|reply)\s+"
    r"(?:a\s+)?(?:whatsapp\s+)?(?:message\s+)?(?:to\s+)?"
    r"(?P<name>[A-Za-z][A-Za-z' ]{0,30}?)\s+(?:on\s+whatsapp\s+)?"
    r"(?:saying|that says|and say|and tell (?:him|her|them)|that)\s*[:,]?\s*(?P<msg>.+?)\s*$",
    re.IGNORECASE | re.DOTALL,
)


def _relay(result):
    """A confirmation question to speak, or the tool's own result."""
    if safety.has_pending_confirmation():
        return safety.pending_summary()
    return result


def handle(text):
    """Instant handling of email / WhatsApp / Instagram commands, or None."""
    global announce_mode

    if not isinstance(text, str) or not text.strip() or len(text) > 600:
        return None

    spoken = _n(text)
    words = spoken.split()
    if not words:
        return None

    try:
        # --- WhatsApp: needs the original capitals, so it goes first
        if not re.search(r"\be ?mail\b|\bmail\b", spoken):
            match = _WA_SEND.match(text)
            if match and ("whatsapp" in spoken or words[0] in ("text", "reply")):
                return _relay(send_whatsapp(match.group("name"), match.group("msg")))

        if len(words) > 14:
            return None

        match = _SAVE_CONTACT.match(spoken)
        if match:
            return save_contact(match.group("name"), phone=match.group("num"))

        if _EMAIL_CHECK.match(spoken):
            lines = _strip_note(_untainted(email_tools.check_email, True, 5))
            if lines.startswith(("There's no unread", "The inbox")):
                return lines
            return f"Your latest unread emails, {TITLE}. " + _speak_lines(lines)

        match = _EMAIL_READ.match(spoken)
        if match:
            token = match.group(1) or match.group(2)
            number = _NUMBER_WORDS.get(token) or int(token)
            return _read_email_aloud(number)

        match = _EMAIL_SEARCH.match(spoken)
        if match:
            lines = _strip_note(_untainted(email_tools.search_email, match.group(1)))
            if lines.startswith("No email"):
                return lines
            return "I found these. " + _speak_lines(lines)

        match = _MSG_CHECK.match(spoken)
        if match:
            kind = (match.group(1) or match.group(2) or "").rstrip("s")
            app = {"whatsapp": "whatsapp", "instagram": "instagram", "insta": "instagram"}.get(kind, "all")
            lines = messages.latest_lines(app, 5)
            if not lines:
                return (
                    "No recent WhatsApp or Instagram notifications. I can only "
                    "see messages that Windows shows as notifications."
                )
            return " ".join(f"{line}." for line in lines[:5])

        if _IG_OPEN.match(spoken):
            return open_instagram("inbox")

        if _ANN_FULL.match(spoken):
            announce_mode = "full"
            return "I'll read new messages out as they arrive."
        if _ANN_OFF.match(spoken):
            announce_mode = "off"
            return "I'll stop announcing new messages."
        if _ANN_ON.match(spoken):
            announce_mode = "sender"
            return "I'll tell you who your new messages are from."

    except ToolError as error:
        return str(error)
    except Exception as error:
        actions.log(f"integrations error: {error}")
        return "I couldn't do that just now."

    return None


# ------------------------------------------------------------------ watchers

def _sender(message):
    name = email_tools._text(message.get("From"))
    return re.sub(r"\s*<[^>]*>", "", name).strip('" ') or name or "someone"


def describe_emails(items, mode):
    if not items or mode == "off":
        return ""
    if len(items) > 1:
        names = ", ".join(dict.fromkeys(i["sender"] for i in items))[:80]
        return f"You have {len(items)} new emails, from {names}."
    first = items[0]
    if mode == "full" and first["subject"]:
        return f"New email from {first['sender']}: {first['subject'][:140]}"
    return f"You have a new email from {first['sender']}."


class EmailWatcher(threading.Thread):
    """Checks for new unread email every couple of minutes."""

    def __init__(self, on_new):
        super().__init__(daemon=True, name="NICOEmail")
        self.on_new = on_new
        self.running = True
        self._seen = None

    def _sleep(self, seconds):
        end = time.monotonic() + seconds
        while self.running and time.monotonic() < end:
            time.sleep(1)

    def run(self):
        while self.running:
            if not (config.EMAIL_ADDRESS and config.EMAIL_PASSWORD):
                self._sleep(60)
                continue
            try:
                imap = email_tools._connect()
                try:
                    status, data = imap.uid("search", None, "UNSEEN")
                    uids = data[0].split() if status == "OK" else []
                    if self._seen is None:
                        self._seen = set(uids)  # don't announce what was already there
                    else:
                        fresh = [u for u in uids if u not in self._seen]
                        self._seen |= set(uids)
                        items = []
                        for uid in fresh[-5:]:
                            _, fetched = imap.uid(
                                "fetch", uid, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT)])"
                            )
                            message = email.message_from_bytes(fetched[0][1])
                            items.append({
                                "sender": _sender(message),
                                "subject": email_tools._text(message.get("Subject")),
                            })
                        if items:
                            self.on_new(items)
                finally:
                    try:
                        imap.logout()
                    except Exception:
                        pass
                self._sleep(EMAIL_POLL_SECONDS)
            except ToolError as error:
                actions.log(f"email watcher: {error}")
                self._sleep(600)  # wrong password etc.: don't keep hammering
            except Exception as error:
                actions.log(f"email watcher error: {error}")
                self._sleep(EMAIL_POLL_SECONDS)


def _on_messages(items):
    text = messages.describe_new(items, announce_mode)
    if text and _announce:
        _announce(text)


def _on_emails(items):
    text = describe_emails(items, announce_mode)
    if text and _announce:
        _announce(text)


# ------------------------------------------------------------- registration

def _fn(name, description, props=None, required=None):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": props or {}, "required": required or []}}}


_S = {"type": "string"}

NEW_SCHEMAS = [
    _fn("send_whatsapp",
        "Send a WhatsApp message to a saved contact. Always asks the user to confirm first.",
        {"contact": _S, "message": _S}, ["contact", "message"]),
    _fn("save_contact", "Save a contact's phone number and/or email address.",
        {"name": _S, "phone": _S, "email_address": _S}, ["name"]),
    _fn("open_instagram", "Open Instagram (messages inbox) in the browser.",
        {"section": {"type": "string", "enum": ["inbox", "home"]}}),
]

_EXTRA_HINT = re.compile(
    r"\b(e-?mails?|mail|inbox|whatsapp|instagram|insta|dm|dms|reply|contacts?|"
    r"messages?|notifications?)\b",
    re.IGNORECASE,
)


def register():
    """Give the AI the email, message and contact tools."""
    have = {s["function"]["name"] for s in pc_tools.TOOL_SCHEMAS}
    for schema in email_tools.SCHEMAS + messages.SCHEMAS + NEW_SCHEMAS:
        if schema["function"]["name"] not in have:
            pc_tools.TOOL_SCHEMAS.append(schema)
            have.add(schema["function"]["name"])

    pc_tools.HANDLERS.update(email_tools.HANDLERS)
    pc_tools.HANDLERS.update(messages.HANDLERS)
    pc_tools.HANDLERS.update({
        "send_email": send_email_to,
        "send_whatsapp": send_whatsapp,
        "save_contact": save_contact,
        "open_instagram": open_instagram,
    })
    groq_client.DIRECT_TOOLS.update({"save_contact", "open_instagram"})

    if not getattr(pc_tools.looks_like_command, "_nico_extended", False):
        original = pc_tools.looks_like_command

        def looks_like_command(text):
            return original(text) or bool(_EXTRA_HINT.search(str(text)))

        looks_like_command._nico_extended = True
        pc_tools.looks_like_command = looks_like_command


def start(announce=None):
    """Load contacts, add the tools and start watching for new messages."""
    global _announce
    _announce = announce
    load_contacts()
    register()

    if os.environ.get("NICO_WATCH_MESSAGES", "1") == "1" and messages.DB_PATH.exists():
        watcher = messages.MessageWatcher(_on_messages)
        watcher.start()
        _watchers.append(watcher)
    if os.environ.get("NICO_WATCH_EMAIL", "1") == "1":
        watcher = EmailWatcher(_on_emails)
        watcher.start()
        _watchers.append(watcher)


def stop():
    for watcher in _watchers:
        watcher.running = False
