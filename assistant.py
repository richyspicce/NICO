"""NICO Boosted brain: listens, thinks, acts and speaks. No windows or buttons.

Everything is controlled by voice. The orb window only displays what this
class reports through orb_state() and the voice visualiser.
"""

import re
import threading
import time
import queue
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import actions
import gallery
import integrations
import knowledge_base
import local_ai
import smarts
import pc_tools
import safety
import voice
from config import (
    DATA_DIR,
    DEFAULT_MODEL,
    GROQ_API_KEY,
    OWNER_PREFERRED_TITLE,
    REQUIRE_WAKE_WORD,
    SPEAK_REPLIES,
    REPLY_WINDOW_SECONDS,
    PROBLEM_REPEAT_SECONDS,
    LOCAL_ACTIONS_LOG,
    LOCAL_ERRORS_LOG,
    LOCAL_CHAT_LOG,
)
from database import load_memory, save_memory, search_knowledge, log_text, log_action, log_error
from groq_client import ask, search_web, should_search_web, warm_model

TITLE = OWNER_PREFERRED_TITLE

QUIT_RE = re.compile(
    r"^(?:(?:quit|exit|close|shut down|turn off|stop) "
    r"(?:nico|yourself|the app|this app|the program)"
    r"|(?:goodbye|good bye|bye bye|bye) nico)$"
)
STANDBY_RE = re.compile(
    r"^(?:(?:go to |enter |switch to )?(?:standby|stand by|sleep mode)"
    r"|stop listening|go to sleep|goodbye|good bye|be quiet for a while)$"
)
NEW_CHAT_RE = re.compile(
    r"^(?:new chat|start a new chat|new conversation|start over)$"
)
FULLSCREEN_RE = re.compile(
    r"^(?:go |switch to |enter )?full ?screen(?: mode)?$"
)
WINDOWED_RE = re.compile(
    r"^(?:(?:exit|leave|stop|close) full ?screen(?: mode)?|windowed(?: mode)?)$"
)
REPEAT_RE = re.compile(
    r"^(?:repeat that|say that again|say it again|what did you say|come again|repeat)$"
)
CAMERA_RE = re.compile(
    r"^(?:what do you see|what can you see|look at me|use the camera"
    r"|analy[sz]e (?:the )?camera)$"
)
WAKE_UP_RE = re.compile(r"^(?:wake up|are you there|you there|hello)$")

MODEL_FILE = DATA_DIR / "model.txt"

_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="NICOWork")

# Common commands that never need the AI: matched locally, done instantly.
_FILLER = re.compile(
    r"\b(?:please|kindly|nico|hey|sir|richard|can you|could you|would you)\b"
)
_DONE = f"Done, {TITLE}."
FAST_COMMANDS = [
    (re.compile(r"^(?:pause|resume|play)(?: the)?(?: music| song| video)?$"),
     "media_control", {"action": "play_pause"}, _DONE),
    (re.compile(r"^(?:next|skip)(?: the)?(?: song| track)?$"),
     "media_control", {"action": "next"}, _DONE),
    (re.compile(r"^(?:previous|go back)(?: the)?(?: song| track)?$"),
     "media_control", {"action": "previous"}, _DONE),
    (re.compile(r"^(?:volume up|turn (?:the )?volume up|louder|turn it up)$"),
     "set_volume", {"action": "up"}, _DONE),
    (re.compile(r"^(?:volume down|turn (?:the )?volume down|quieter|turn it down)$"),
     "set_volume", {"action": "down"}, _DONE),
    (re.compile(r"^(?:mute|unmute)(?: the)?(?: volume| sound)?$"),
     "set_volume", {"action": "mute"}, _DONE),
    (re.compile(r"^(?:take (?:a )?screenshot|screenshot)$"),
     "take_screenshot", {}, f"Screenshot saved, {TITLE}."),
]


def load_model():
    """The model chosen in the menu last time, or the default."""
    try:
        name = MODEL_FILE.read_text(encoding="utf-8").strip()
        if name:
            return name
    except OSError:
        pass
    return DEFAULT_MODEL


def greeting():
    hour = datetime.now().astimezone().hour
    if 5 <= hour < 12:
        word = "Good morning"
    elif 12 <= hour < 17:
        word = "Good afternoon"
    elif 17 <= hour < 22:
        word = "Good evening"
    else:
        word = "Hello"
    return f"{word}, {TITLE}. I'm NICO, and I'm listening."


class Assistant:
    def __init__(self):
        self.model = load_model()
        self.history = load_memory()
        self.mode = "active"  # or "standby" (only answers to her name)
        self.ui_events = queue.Queue()  # ("exit",), ("fullscreen", True/False)

        self.closing = False
        self.voice_loop = None
        self.error_until = 0.0

        self._lock = threading.Lock()
        self._turn = 0
        self._busy = 0
        self._transcribing = 0
        self._speak_cancel = threading.Event()
        self._last_reply = ""
        self._last_reply_time = 0.0
        self._exit_requested = False
        self._last_problem = 0.0

    # ------------------------------------------------------------ lifecycle

    def _announce(self, text):
        """Say something unprompted (a new message), without interrupting anyone."""
        if not text or self.closing or self.mode != "active" or not SPEAK_REPLIES:
            return
        loop = self.voice_loop
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and (
            self._busy > 0 or voice.is_playing() or (loop and loop.user_talking)
        ):
            time.sleep(0.3)
        if self._busy > 0 or voice.is_playing():
            return  # she's in the middle of something: skip rather than interrupt
        self._say_quick(text)

    def _warm_up(self):
        """Open network connections and load the voice before the first request."""
        try:
            warm_model()
            voice.warm_up()
            local_ai.warm()  # load the on-PC model, if you have one
        except Exception:
            pass

    def start(self):
        self._start_loop()
        threading.Thread(target=self._warm_up, daemon=True, name="NICOWarm").start()
        knowledge_base.start_background()  # notes, news, weather kept fresh
        integrations.start(self._announce)  # email, WhatsApp, Instagram
        threading.Thread(target=self._greet, daemon=True, name="NICOGreet").start()
        threading.Thread(target=self._watchdog, daemon=True, name="NICOWatch").start()

    def stop(self):
        self.closing = True
        knowledge_base.stop_background()
        integrations.stop()
        gallery.close()
        if self.voice_loop is not None:
            self.voice_loop.stop()
        self._speak_cancel.set()
        voice.stop_speaking()
        with self._lock:
            save_memory(self.history)

    def set_model(self, name):
        """Switch models from the menu and remember the choice."""
        self.model = name
        try:
            MODEL_FILE.write_text(name, encoding="utf-8")
        except OSError:
            pass

    def orb_state(self):
        """What the orb should show right now."""
        if time.monotonic() < self.error_until:
            return "error"
        if voice.is_playing():
            return "speaking"

        loop = self.voice_loop
        if loop is not None and loop.user_talking:
            return "listening"
        if self._busy > 0:
            return "thinking"
        if self.mode == "standby":
            return "standby"
        if loop is None or not loop.running:
            return "offline"
        return "idle"

    # ------------------------------------------------------------ listening

    def _start_loop(self):
        if self.closing or (self.voice_loop and self.voice_loop.running):
            return

        try:
            voice.check_microphone()
        except voice.VoiceError as error:
            self._report_problem(str(error))
            return

        self.voice_loop = voice.VoiceLoop(
            on_speech_start=self._on_user_speech_start,
            on_utterance=self._on_utterance,
            on_error=self._report_problem,
        )
        self.voice_loop.start()

    def _watchdog(self):
        """If the microphone drops out, keep trying to get it back."""
        while not self.closing:
            time.sleep(2.0)
            if not self.closing and not (
                self.voice_loop and self.voice_loop.running
            ):
                self._start_loop()

    def _on_user_speech_start(self):
        # Runs on the listening thread: silence her immediately.
        self._speak_cancel.set()
        voice.stop_speaking()

    def _on_utterance(self, wav_bytes):
        with self._lock:
            self._transcribing += 1
        threading.Thread(
            target=self._transcribe_and_handle,
            args=(wav_bytes,),
            daemon=True,
            name="NICOTranscribe",
        ).start()

    def _transcribe_and_handle(self, wav_bytes):
        released = False

        def release():
            nonlocal released
            if not released:
                released = True
                with self._lock:
                    self._transcribing = max(0, self._transcribing - 1)

        try:
            text = voice.transcribe(wav_bytes)
            self._handle_text(text, release)
        except voice.VoiceError as error:
            self._report_problem(str(error))
        except Exception as error:
            actions.log(f"voice handling error: {error}")
            self._report_problem("Something went wrong while I was listening.")
        finally:
            release()

    # ------------------------------------------------------------ deciding

    def _handle_text(self, text, release):
        text = (text or "").strip()

        if not text or voice.is_noise(text):
            return

        woke = voice.starts_with_wake_word(text)

        if self.mode == "standby":
            if not woke and not WAKE_UP_RE.match(voice.normalize(text)):
                return  # standby: ignore everything not addressed to her

            self.mode = "active"
            rest = voice.strip_wake_word(text) if woke else ""

            if not rest or WAKE_UP_RE.match(voice.normalize(rest)):
                release()
                self._say_quick("I'm here.")
                return

            text = rest
            woke = False

        elif (
            REQUIRE_WAKE_WORD
            and not woke
            and time.time() - self._last_reply_time > REPLY_WINDOW_SECONDS
            and not pc_tools.has_pending_confirmation()
        ):
            return

        command = voice.strip_wake_word(text) if woke else text

        if not command:
            release()
            self._last_reply_time = time.time()
            self._say_quick("Yes?")
            return

        self._run_turn(command, release)

    def _say_quick(self, text):
        self._begin_turn()
        try:
            if SPEAK_REPLIES:
                self._speak(text)
        finally:
            with self._lock:
                self._busy -= 1

    def _begin_turn(self):
        with self._lock:
            self._turn += 1
            self._busy += 1
            turn = self._turn
        # A new request replaces anything she was about to say.
        self._speak_cancel.set()
        voice.stop_speaking()
        return turn

    def _run_turn(self, command, release):
        turn = self._begin_turn()
        release()

        try:
            reply, ok, streamer = self._respond(command, turn)

            if turn != self._turn:
                return  # they spoke again; that request wins

            self._last_reply = reply
            self._last_reply_time = time.time()
            if not ok:
                self.error_until = time.monotonic() + 3.0

            if streamer is not None:
                # She has been talking while the answer was written.
                streamer.join(timeout=120)
                if not ok and turn == self._turn and SPEAK_REPLIES:
                    self._speak(reply)
            else:
                self._wait_until_user_quiet(turn)
                if turn == self._turn and SPEAK_REPLIES:
                    self._speak(reply)

        except Exception as error:
            actions.log(f"turn failed: {error}")
            self.error_until = time.monotonic() + 3.0
        finally:
            with self._lock:
                self._busy -= 1
            if self._exit_requested:
                self.ui_events.put(("exit",))

    def _wait_until_user_quiet(self, turn):
        """Don't talk over them: wait while they speak or are being heard."""
        deadline = time.monotonic() + 6.0
        loop = self.voice_loop

        while (
            turn == self._turn
            and time.monotonic() < deadline
            and (self._transcribing > 0 or (loop and loop.user_talking))
        ):
            time.sleep(0.05)

    def _fast_command(self, command):
        """Instant local handling of the most common commands."""
        spoken = re.sub(r"\s+", " ", _FILLER.sub(" ", voice.normalize(command))).strip()
        for pattern, tool, args, say in FAST_COMMANDS:
            if pattern.match(spoken):
                result = pc_tools.run_tool(tool, dict(args))
                return result if result.startswith("FAILED") else say
        return None

    def _respond(self, command, turn):
        with self._lock:
            snapshot = list(self.history)
            self.history.append({"role": "user", "content": command})

        stream = {"thread": None, "queue": None, "off": False}

        def on_sentence(sentence):
            """Start speaking as soon as the first sentence is ready."""
            if stream["off"] or turn != self._turn or not SPEAK_REPLIES:
                return
            if stream["thread"] is None:
                loop = self.voice_loop
                if self._transcribing > 0 or (loop and loop.user_talking):
                    stream["off"] = True  # they're talking: wait for the full reply
                    return
                sentence_q = queue.Queue()
                cancel = threading.Event()
                self._speak_cancel = cancel
                stream["queue"] = sentence_q
                stream["thread"] = threading.Thread(
                    target=voice.speak_stream,
                    args=(sentence_q, cancel),
                    daemon=True,
                    name="NICOStream",
                )
                stream["thread"].start()
            stream["queue"].put(sentence)

        reply = safety.resolve_confirmation(command)
        if reply is None:
            reply = self._app_command(command)
        if reply is None:
            reply = self._fast_command(command)
        if reply is None:
            reply = integrations.handle(command)  # email / WhatsApp / Instagram
        if reply is None:
            reply = smarts.handle(command)  # memory, exact maths, currency
        if reply is None:
            reply = gallery.handle(command)  # "show me pictures of ..."
        if reply is None:
            reply = actions.handle(command)
        if reply is None:
            reply = knowledge_base.answer(command)  # databank: instant, no AI

        if reply is not None:
            ok = True
        else:
            attempted = should_search_web(command) or knowledge_base.needs_live(command)
            knowledge_job = _POOL.submit(knowledge_base.context, command)
            web_job = _POOL.submit(search_web, command, 3) if attempted else None

            try:
                knowledge = knowledge_job.result(timeout=3)
            except Exception:
                knowledge = []
            try:
                web = web_job.result(timeout=8) if web_job else []
            except Exception:
                web = []

            try:
                reply, ok = ask(
                    self.model,
                    snapshot,
                    command,
                    knowledge_results=knowledge,
                    web_results=web,
                    web_search_attempted=attempted,
                    on_sentence=on_sentence,
                )
            finally:
                if stream["queue"] is not None:
                    stream["queue"].put(None)

        with self._lock:
            if ok:
                self.history.append({"role": "assistant", "content": reply})
            elif self.history and self.history[-1].get("content") == command:
                self.history.pop()
            if len(self.history) > 200:  # keep memory small and fast
                del self.history[:-100]
            save_memory(self.history)

        log_text(LOCAL_CHAT_LOG, f"USER: {command}")
        log_text(LOCAL_CHAT_LOG, f"NICO: {reply[:200]}")

        return reply, ok, stream["thread"]

    # ------------------------------------------------------ app commands

    def _app_command(self, command):
        spoken = voice.normalize(command)

        if QUIT_RE.match(spoken):
            self._exit_requested = True
            return f"Goodbye, {TITLE}."

        if STANDBY_RE.match(spoken):
            self.mode = "standby"
            return "Going on standby. Just say my name when you need me."

        if NEW_CHAT_RE.match(spoken):
            with self._lock:
                self.history.clear()
            return f"Fresh start, {TITLE}."

        if FULLSCREEN_RE.match(spoken):
            self.ui_events.put(("fullscreen", True))
            return "Going full screen."

        if WINDOWED_RE.match(spoken):
            self.ui_events.put(("fullscreen", False))
            return "Back to a window."

        if REPEAT_RE.match(spoken):
            return self._last_reply or "I haven't said anything yet."

        if CAMERA_RE.match(spoken):
            result = pc_tools.run_tool("look_through_camera", {})
            if pc_tools.has_pending_confirmation():
                return pc_tools.pending_summary()
            return result

        return None

    # ----------------------------------------------------------- speaking

    def _speak(self, text):
        cancel = threading.Event()
        self._speak_cancel = cancel
        voice.speak(text, cancel)

    def _greet(self):
        time.sleep(0.8)
        if self.closing:
            return

        if not GROQ_API_KEY:
            text = (
                "I don't have my Groq key yet. Set the GROQ_API_KEY "
                "variable and restart me."
            )
            self.error_until = time.monotonic() + 4.0
        else:
            text = greeting()

        if SPEAK_REPLIES:
            self._begin_turn()
            try:
                self._speak(text)
            finally:
                with self._lock:
                    self._busy -= 1

    def _report_problem(self, message):
        """Show red and say what's wrong, without repeating every second."""
        now = time.monotonic()
        self.error_until = now + 3.0
        actions.log(f"problem: {message}")
        log_text(LOCAL_ERRORS_LOG, message)

        if now - self._last_problem > PROBLEM_REPEAT_SECONDS and SPEAK_REPLIES:
            self._last_problem = now
            threading.Thread(
                target=self._speak,
                args=(message,),
                daemon=True,
                name="NICOProblem",
            ).start()