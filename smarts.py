"""Things that make her smarter without calling the AI: exact maths,
currency conversion and a memory you control by voice.

  "what is 15 percent of 2400"      "calculate 12 times 8 plus 5"
  "convert 100 dollars to shillings"
  "remember that my exam is on Friday"
  "what do you remember"            "forget my exam"
"""

import ast
import operator
import re

import actions

try:
    import config
    TITLE = getattr(config, "OWNER_PREFERRED_TITLE", "Sir")
except Exception:
    TITLE = "Sir"

# ------------------------------------------------------------------ maths

_OPS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.Pow: operator.pow, ast.Mod: operator.mod,
    ast.USub: operator.neg, ast.UAdd: operator.pos,
}


def _eval(node):
    if isinstance(node, ast.Expression):
        return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("power too large")
        return _OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise ValueError("not arithmetic")


_WORD_OPS = [
    (r"\bsquare root of ([\d.]+)", r"(\1 ** 0.5)"),
    (r"\b([\d.]+) squared\b", r"(\1 ** 2)"),
    (r"\b([\d.]+) cubed\b", r"(\1 ** 3)"),
    (r"\b([\d.]+) (?:percent|per cent) of ([\d.]+)", r"(\1 / 100 * \2)"),
    (r"\bto the power of\b", "**"),
    (r"\bmultiplied by\b|\btimes\b|\bx\b|\u00d7", "*"),
    (r"\bdivided by\b|\bover\b|\u00f7", "/"),
    (r"\bplus\b|\band\b", "+"),
    (r"\bminus\b|\bless\b", "-"),
    (r"\bmod\b|\bmodulo\b", "%"),
]


def calculate(text):
    """Answer an arithmetic question exactly, or None if it isn't one."""
    s = str(text).lower().replace(",", "").replace("'", "").replace("\u2019", "").replace("%", " percent ")
    s = re.sub(r"^(?:please\s+|nico\s+)*(?:what is|whats|calculate|compute|work out|how much is|solve)\s+(?:the\s+)?", "", s.strip(" ?.!"))
    if not re.search(r"\d", s):
        return None
    for pattern, replacement in _WORD_OPS:
        s = re.sub(pattern, replacement, s)
    s = re.sub(r"\s+", " ", s).strip()
    if not re.fullmatch(r"[\d.+\-*/%() ]+", s) or not re.search(r"[+\-*/%]", s):
        return None
    try:
        value = _eval(ast.parse(s, mode="eval"))
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError, TypeError):
        return None
    if isinstance(value, float):
        value = round(value, 6)
        if value == int(value) and abs(value) < 1e15:
            value = int(value)
    return f"That's {value:,}."


_CONVERT = re.compile(
    r"^(?:convert\s+|how much is\s+|what is\s+)?([\d.,]+)\s*(dollars?|usd|bucks|shillings?|kes|ksh)"
    r"\s+(?:to|in|into)\s+(dollars?|usd|shillings?|kes|ksh)(?:\s+now)?$"
)


def convert_currency(spoken):
    match = _CONVERT.match(spoken)
    if not match:
        return None
    amount = float(match.group(1).replace(",", ""))
    source = "usd" if match.group(2)[0] in "du" or match.group(2) == "bucks" else "kes"
    target = "usd" if match.group(3)[0] in "du" else "kes"
    if source == target:
        return None
    try:
        import knowledge_base

        value, _ = knowledge_base._get_current("usd_kes")
        if not value:
            knowledge_base.refresh_rate()
            value, _ = knowledge_base._get_current("usd_kes")
        rate = float(value)
    except Exception:
        return None
    result = amount * rate if source == "usd" else amount / rate
    names = {"usd": "US dollars", "kes": "Kenyan shillings"}
    return (
        f"{amount:,.2f} {names[source]} is about {result:,.2f} {names[target]}, "
        f"at {rate:.2f} shillings to the dollar."
    )


# ----------------------------------------------------------------- memory

_REMEMBER = re.compile(r"^(?:(?:please|hey|nico)[,\s]+)*remember(?: that)?\s+(.{4,})$", re.I | re.S)
_FORGET = re.compile(r"^(?:(?:please|hey|nico)[,\s]+)*forget(?: about| that)?\s+(.{3,})$", re.I | re.S)
_RECALL_ALL = re.compile(r"^(?:what|tell me what) do you (?:remember|know)(?: about me)?\??$", re.I)
_RECALL = re.compile(r"^(?:what do you remember about|do you remember)\s+(.{3,}?)\??$", re.I)
_NOTHING = {"it", "this", "that", "me", "everything", "all", "about it", "that please"}


def _facts():
    try:
        import database
        return database
    except Exception:
        return None


def _refresh_index():
    try:
        import knowledge_base
        knowledge_base.index_folder()
    except Exception:
        pass


def handle_memory(text):
    store = _facts()
    if store is None or not all(hasattr(store, n) for n in ("remember_fact", "forget_fact", "list_facts")):
        return None
    text = str(text).strip()

    match = _REMEMBER.match(text)
    if match:
        fact = match.group(1).strip(" .")
        if fact.lower() in _NOTHING:
            return None
        if store.remember_fact(fact):
            _refresh_index()
            actions.log(f"remembered: {fact[:80]}")
            return f"Got it, {TITLE}. I'll remember that {fact}."
        return "I couldn't save that."

    match = _FORGET.match(text)
    if match:
        subject = match.group(1).strip(" .")
        if subject.lower() in _NOTHING:
            return None
        removed = store.forget_fact(subject)
        _refresh_index()
        if removed:
            return f"Done. I've forgotten {removed} thing{'s' if removed != 1 else ''} about {subject}."
        return f"I don't have anything remembered about {subject}."

    if _RECALL_ALL.match(text):
        facts = store.list_facts(8)
        if not facts:
            return "You haven't asked me to remember anything yet."
        return "Here's what you've asked me to remember. " + " ".join(f"{f.rstrip('.')}." for f in facts)

    match = _RECALL.match(text)
    if match:
        found = store.search_facts(match.group(1))
        if found:
            return " ".join(f"{f.rstrip('.')}." for f in found[:4])
        return None  # not in memory: let the databank or the AI answer

    return None


# ------------------------------------------------------------------ entry

def handle(text):
    """Instant answers: memory commands, maths, currency. None = not mine."""
    if not isinstance(text, str) or not text.strip() or len(text) > 400:
        return None

    reply = handle_memory(text)
    if reply is not None:
        return reply

    spoken = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s.,%]", " ", text.lower())).strip()
    reply = convert_currency(spoken)
    if reply is not None:
        return reply

    if len(spoken.split()) <= 18:
        return calculate(text)
    return None
