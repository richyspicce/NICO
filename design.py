"""Prototype design and 3D models, by voice.

  "design a prototype of a solar powered backpack"
  "make a 3D model of a flying car"           "invent a robot that waters plants"
  "add wings to the model"                    "make the model red"
  "how do I build it"                         "read the features"
  "show the model again"    "close the model"    "open the designs folder"

NICO asks the AI to invent the design (name, features, materials, how to build
a simple prototype, and a 3D model made of simple shapes), saves everything in
D:\\NICO\\exports\\designs\\ and opens an interactive 3D window you can drag to
turn. Files saved: model.obj + model.mtl (Windows 3D Viewer, Blender),
model.stl (3D printing), preview.png and spec.md.
"""

import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import requests

import actions
import groq_client
import local_ai
import modeler
import netstate
from config import DEFAULT_MODEL, EXPORTS_DIR, GROQ_API_KEY, GROQ_CHAT_URL
from design_templates import TEMPLATES

try:
    import config
    TITLE = getattr(config, "OWNER_PREFERRED_TITLE", "Sir")
except Exception:
    TITLE = "Sir"

DESIGNS_DIR = EXPORTS_DIR / "designs"
VIEWER = Path(__file__).with_name("model_viewer.py")
DESIGN_MODEL = os.environ.get("NICO_DESIGN_MODEL", DEFAULT_MODEL)

_last = None    # {"design": ..., "folder": Path}
_viewer = None  # the 3D window process

SYSTEM = """You are a creative industrial designer and 3D modeller. The user wants a prototype concept and a simple 3D model of it. It can be real or completely fictional.
Reply with ONLY one JSON object (no other text) shaped like this:
{
 "name": "short product name",
 "tagline": "one line",
 "description": "2-3 sentences: what it is and how it works",
 "dimensions": "overall size in plain words",
 "features": ["4 to 6 short features"],
 "materials": ["3 to 5 materials"],
 "build_steps": ["4 to 6 steps for a student to make a simple physical prototype from cardboard, wood, plastic or basic electronics"],
 "parts": [ {"label":"body","shape":"box","pos":[0,0.6,0],"size":[1,0.5,2],"rot":[0,0,0],"color":"#d9462f","mirror_x":false} ]
}
3D parts: shape is one of box, sphere (any ellipsoid), cylinder (axis along Y; optional "taper" 0-1 narrows the top), cone (apex up), pyramid, wedge (a ramp: tall at the back +z, zero height at the front -z), torus (size = [outer width, tube thickness, outer depth]).
Rules for the 3D model:
- Metres. X is right, Y is UP, Z is the FRONT. The model sits on the ground (lowest point y = 0) and is centred on x = 0 and z = 0.
- "size" is the full width, height and depth of the part; "pos" is its centre; "rot" is degrees [rx, ry, rz]. To lay a cylinder or cone along the front-back axis use rot [90,0,0] (a cone then points to the front); along the left-right axis use rot [0,0,90].
- Use 20 to 60 parts. Make the shape clearly recognisable: main body first, then details (windows, lights, wheels, wings, legs, antennas, panels, screens).
- For anything left-right symmetric describe only the right side (x > 0) and set "mirror_x": true.
- Parts may overlap slightly so they look joined. Use a pleasing scheme of 3 to 5 colours as "#rrggbb".
- Keep every text short."""


# ---------------------------------------------------------------- the AI

def _ask_llm(system, user):
    """The raw reply: Groq first, the model on this PC as a backup."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]

    if GROQ_API_KEY and not netstate.force_offline:
        for use_format in (True, False):
            payload = {"model": DESIGN_MODEL, "messages": messages,
                       "temperature": 0.7, "max_tokens": 4000}
            if use_format:
                payload["response_format"] = {"type": "json_object"}
            try:
                response = groq_client._session.post(
                    GROQ_CHAT_URL, headers=groq_client._headers(),
                    json=payload, timeout=(5, 120),
                )
                if response.status_code == 400 and use_format:
                    continue  # this model has no JSON mode: ask without it
                response.raise_for_status()
                return response.json()["choices"][0]["message"]["content"] or ""
            except (requests.RequestException, KeyError, IndexError, ValueError) as error:
                actions.log(f"design request failed: {error}")
                break

    try:
        if local_ai.available():
            reply, ok = local_ai.chat(messages, 3500, 0.7)
            if ok:
                return reply
    except Exception:
        pass
    raise RuntimeError("no AI available")


def _extract_json(text):
    """Pull the JSON object out of a reply, repairing common slips."""
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(text).strip())
    start = text.find("{")
    if start < 0:
        raise ValueError("no JSON in the reply")
    text = text[start:]
    text = re.sub(r",\s*([}\]])", r"\1", text)

    for candidate in (text, text[:text.rfind("}") + 1]):
        try:
            return json.loads(candidate)
        except ValueError:
            pass

    # Cut off mid-way (ran out of room)? keep the parts that did arrive.
    ends = [m.start() for m in re.finditer(r"\}", text)][::-1][:60]
    for position in ends:
        try:
            return json.loads(text[:position + 1] + "]}")
        except ValueError:
            continue
    raise ValueError("the reply wasn't valid JSON")


def _generate(idea, base=None, change=None):
    """Ask for a design (or a changed design). Returns a cleaned design dict."""
    if base is None:
        user = f"Design this: {idea}"
    else:
        user = (
            "Here is the current design as JSON:\n"
            + json.dumps({k: v for k, v in base.items()})
            + f"\n\nThe user wants this change: {change}\n"
            "Return the COMPLETE updated design as JSON, in the same format."
        )

    problem = ""
    for attempt in range(2):
        prompt = user if not problem else user + f"\n\nYour last reply was unusable ({problem}). Return only valid JSON."
        raw = _ask_llm(SYSTEM, prompt)
        try:
            return modeler.clean_design(_extract_json(raw))
        except ValueError as error:
            problem = str(error)
            actions.log(f"design reply rejected: {problem}")
    raise ValueError(problem)


def _template_for(idea):
    words = set(re.findall(r"[a-z]+", idea.lower()))
    for design, keys in (v for v in TEMPLATES.values()):
        if words & set(keys):
            return modeler.clean_design(design)
    return None


# ----------------------------------------------------------------- saving

def _slug(name):
    return re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:30] or "design"


def _spec(design, mesh):
    counts = {}
    for part in design["parts"]:
        counts[(part["label"], part["shape"], part["color"])] = counts.get(
            (part["label"], part["shape"], part["color"]), 0) + (2 if part["mirror_x"] else 1)

    lines = [f"# {design['name']}"]
    if design["tagline"]:
        lines.append(f"*{design['tagline']}*")
    lines += ["", design["description"], ""]
    if design["dimensions"]:
        lines += [f"**Size:** {design['dimensions']}", ""]
    for title, items, numbered in (
        ("Features", design["features"], False),
        ("Materials", design["materials"], False),
        ("How to build a simple prototype", design["build_steps"], True),
    ):
        if items:
            lines.append(f"## {title}")
            lines += [f"{i}. {x}" if numbered else f"- {x}" for i, x in enumerate(items, 1)]
            lines.append("")
    lines.append("## Parts in the 3D model")
    lines += [f"- {n} x {label} ({shape}, {color})" for (label, shape, color), n in counts.items()]
    lines += [
        "", "## Files",
        "- model.obj + model.mtl: open in Windows 3D Viewer or Blender",
        "- model.stl: scaled to 150 mm on its longest side, ready for a 3D printer",
        "- preview.png: a picture of the model",
    ]
    return "\n".join(lines) + "\n"


def _save(design):
    mesh = modeler.build(design)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    folder = DESIGNS_DIR / f"{_slug(design['name'])}_{stamp}"
    folder.mkdir(parents=True, exist_ok=True)

    (folder / "model.json").write_text(json.dumps(design, indent=1), encoding="utf-8")
    modeler.export_obj(mesh, folder)
    modeler.export_stl(mesh, folder)
    modeler.save_png(mesh, folder / "preview.png")
    (folder / "spec.md").write_text(_spec(design, mesh), encoding="utf-8")
    return folder, mesh


# ----------------------------------------------------------------- window

def close():
    """Close the 3D window if it is open."""
    global _viewer
    if _viewer is not None and _viewer.poll() is None:
        try:
            _viewer.terminate()
        except OSError:
            pass
    _viewer = None


def _open_viewer(folder):
    global _viewer
    close()
    exe = sys.executable
    if sys.platform == "win32" and exe.lower().endswith("python.exe"):
        windowless = exe[:-10] + "pythonw.exe"
        if Path(windowless).exists():
            exe = windowless
    _viewer = subprocess.Popen(
        [exe, str(VIEWER), str(folder / "model.json")],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


# ----------------------------------------------------------------- speech

def _say_design(design, intro, extra=""):
    first = re.split(r"(?<=[.!?])\s+", design["description"].strip())[0] if design["description"] else ""
    return (
        f"{intro}{design['name']}. {first} It has {len(design['parts'])} parts. "
        f"{extra}Everything is saved in your designs folder."
    ).replace("  ", " ")


def create(idea, progress=None):
    if progress:
        progress(f"Let me design that, {TITLE}. Give me a few seconds.")
    note = ""
    try:
        design = _generate(idea)
    except (RuntimeError, ValueError, requests.RequestException) as error:
        actions.log(f"design failed: {error}")
        design = _template_for(idea)
        if design is None:
            return (
                "I couldn't reach my design brain just now, and I don't have a "
                "built-in model for that. Try again in a moment, or ask for a "
                "robot, a car or a spaceship."
            )
        note = "I couldn't reach my design brain, so I used one of my built-in designs. "

    folder, mesh = _save(design)
    return _present(design, folder, "I've designed the ", note)


def _present(design, folder, intro, note=""):
    global _last
    _last = {"design": design, "folder": folder}
    try:
        _open_viewer(folder)
        shown = "The 3D model is on screen. Drag it to turn it around. "
    except OSError as error:
        actions.log(f"couldn't open the 3D window: {error}")
        shown = "I couldn't open the 3D window. "
    actions.log(f"designed {design['name']} ({len(design['parts'])} parts) in {folder}")
    return _say_design(design, intro, note + shown)


def change(instruction, progress=None):
    if _last is None:
        return None
    if progress:
        progress(f"Updating the design, {TITLE}.")
    try:
        design = _generate("", base=_last["design"], change=instruction)
    except (RuntimeError, ValueError, requests.RequestException) as error:
        actions.log(f"design change failed: {error}")
        return "I couldn't change the design just now. Try again in a moment."
    folder, _mesh = _save(design)
    return _present(design, folder, "I've updated the ")


# ------------------------------------------------------------ understanding

def _norm(text):
    text = str(text).lower().replace("'", "").replace("\u2019", "")
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", text)).strip()


_LEAD = r"(?:(?:please|hey|nico|can you|could you|would you)\s+)*"
_MAKE = r"(?:design|create|generate|make|build|prototype|invent|imagine|sketch|come up with|give me|show me|draw)"
_DIGITAL = re.compile(
    r"\b(logo|poster|website|web ?site|web ?page|app|application|software|game|slides?|"
    r"presentation|flyer|brochure|database|algorithm|program|code|essay|schedule|plan|"
    r"timetable|document|report|email|message|playlist|workout|diet|recipe|story|poem|"
    r"song|business|startup|strategy|budget|menu|resume|cv|dashboard|predict\w*|"
    r"machine learning|neural|dataset|regression|classif\w*|picture|pictures|photo|photos|image|images)\b"
)

_CREATE = [
    re.compile(rf"^{_LEAD}{_MAKE}\s+(?:me\s+)?(?:a\s+|an\s+|the\s+)?(?:\w+\s+){{0,3}}?(?:3d model|three d model|model|prototype|concept|blueprint)\s+(?:of|for)\s+(?P<x>.+)$"),
    re.compile(rf"^{_LEAD}(?:3d|three d|3 d)\s+(?:model|print|design)\s+(?:of|for)\s+(?P<x>.+)$"),
    re.compile(rf"^{_LEAD}prototype\s+(?:of|for)\s+(?P<x>.+)$"),
    re.compile(rf"^{_LEAD}(?:design|create|make|build|generate)\s+(?:me\s+)?(?:a|an)\s+(?:3d|three d)\s+(?P<x>.+)$"),
    re.compile(rf"^{_LEAD}(?:design|invent|imagine|sketch)\s+(?:me\s+)?(?:a|an)\s+(?P<x>.+)$"),
]
_CHANGE = [
    re.compile(rf"^{_LEAD}(?:modify|update|change|improve|redesign|edit|adjust|tweak|upgrade)\s+(?:the\s+|this\s+|my\s+)?(?:design|model|prototype)\s*(?:so that|so it|to|by|and|with)?\s*(?P<x>.+)$"),
    re.compile(rf"^{_LEAD}make\s+(?:the\s+|this\s+)?(?:design|model|prototype)\s+(?P<x>.+)$"),
    re.compile(rf"^{_LEAD}(?P<x>(?:add|remove|put|give)\s+.+?)\s+(?:to|on|onto|from|for)\s+(?:the|this)\s+(?:design|model|prototype)$"),
]
_REOPEN = re.compile(r"^(?:show|open|bring up|display)\s+(?:me\s+)?(?:the\s+|my\s+|that\s+|last\s+)?(?:3d\s+)?(?:model|design|prototype)(?:\s+again)?$")
_CLOSE = re.compile(r"^(?:close|hide|dismiss)\s+(?:the\s+|my\s+)?(?:3d\s+)?(?:model|design|prototype|viewer)$")
_FOLDER = re.compile(r"^open\s+(?:the\s+|my\s+)?(?:designs?|models?|prototypes?)\s+folder$")
_FEATURES = re.compile(r"^(?:read|tell me|what are)\s+(?:me\s+)?(?:the\s+)?(?:features|specs?|specifications|details)(?:\s+of\s+(?:the\s+|my\s+)?(?:design|model|prototype))?$")
_BUILD = re.compile(r"^how\s+(?:do|can|would|could|should)\s+i\s+(?:build|make)\s+(?:it|this|that|the prototype|the model|the design)$")


def parse_create(text):
    spoken = _norm(text)
    if not spoken or len(spoken.split()) > 24:
        return None
    for pattern in _CREATE:
        match = pattern.match(spoken)
        if match:
            idea = re.sub(r"\b(?:please|now)$", "", match.group("x")).strip()
            if idea and not _DIGITAL.search(idea):
                return idea
    return None


def _list_for_speech(items, limit=6):
    return " ".join(f"{i}. {x.rstrip('.')}." for i, x in enumerate(items[:limit], 1))


def handle(text, progress=None):
    """Spoken design commands, or None if this isn't one."""
    if not isinstance(text, str) or not text.strip():
        return None
    spoken = _norm(text)
    if not spoken or len(spoken.split()) > 24:
        return None

    try:
        if _CLOSE.match(spoken):
            if _viewer is None:
                return None
            close()
            return f"Closed the 3D model, {TITLE}."

        if _FOLDER.match(spoken):
            DESIGNS_DIR.mkdir(parents=True, exist_ok=True)
            actions._launch(str(DESIGNS_DIR))
            return f"Opening your designs folder, {TITLE}."

        if _last is not None:
            if _REOPEN.match(spoken):
                _open_viewer(_last["folder"])
                return f"Here's the {_last['design']['name']} again, {TITLE}."
            if _FEATURES.match(spoken):
                items = _last["design"]["features"]
                if items:
                    return f"The {_last['design']['name']} has these features. " + _list_for_speech(items)
            if _BUILD.match(spoken):
                steps = _last["design"]["build_steps"]
                if steps:
                    return "Here's how to build a simple prototype. " + _list_for_speech(steps, 8)
            for pattern in _CHANGE:
                match = pattern.match(spoken)
                if match and not _DIGITAL.search(match.group("x")):
                    return change(match.group("x").strip(), progress)

        idea = parse_create(text)
        if idea:
            return create(idea, progress)
    except Exception as error:
        actions.log(f"design error: {error}")
        return "I couldn't finish that design just now."
    return None
