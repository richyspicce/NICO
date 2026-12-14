"""Voice for NICO Boosted: hearing (Groq Whisper) and speaking (edge-tts).

Optimisations vs original:
- Streaming TTS synthesis (sentence-by-sentence, plays while generating next)
- Aggressive audio normalisation, faster onset detection
- Visualizer unchanged API for orb
"""

import asyncio
import base64
import collections
import io
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import wave

import requests

try:
    import numpy as _np
except ImportError:
    _np = None

from config import (
    GROQ_API_KEY,
    GROQ_TRANSCRIBE_URL,
    STT_MODEL,
    STT_LANGUAGE,
    WAKE_WORD,
    BARGE_IN,
    MIC_DEVICE,
    MIC_THRESHOLD,
    SILENCE_SECONDS,
    STT_PROMPT,
    TTS_VOICE,
    TTS_RATE,
    TTS_PITCH,
)

_session = requests.Session()  # keeps the connection to Groq warm

SAMPLE_RATE = 16000
BLOCK = 800  # 50 ms per check: she notices your voice twice as fast

# Software microphone boost (1.0 = off). Tune with NICO_MIC_GAIN.
MIC_GAIN = float(os.environ.get("NICO_MIC_GAIN", "2.5"))
# How loud you must be to interrupt her (higher = harder to interrupt).
BARGE_MULT = float(os.environ.get("NICO_BARGE_MULT", "1.5"))
# How long a pause means you've finished talking.
SILENCE_SECONDS = float(os.environ.get("NICO_SILENCE_SECONDS", "0.6"))

# Set the instant you start talking; playback checks it every 30 ms.
_STOP_NOW = threading.Event()
MAX_SPOKEN_CHARS = 700

WAKE_VARIANTS = {WAKE_WORD, "nico", "niko", "neeko", "nikko", "nicko"}

JUNK_PHRASES = {
    "you",
    "thanks for watching",
    "thank you for watching",
    "thank you so much for watching",
}


class VoiceError(Exception):
    """A problem with the microphone or speech recognition."""


def _audio_libs():
    try:
        import numpy as np
        import sounddevice as sd
    except ImportError:
        raise VoiceError(
            "Voice needs two more libraries. Run this, then restart me: "
            "python -m pip install sounddevice numpy"
        )
    return np, sd


def check_microphone():
    _, sd = _audio_libs()
    try:
        sd.check_input_settings(
            device=MIC_DEVICE, samplerate=SAMPLE_RATE, channels=1
        )
    except Exception as error:
        raise VoiceError(
            "I can't use the microphone. Check that one is plugged in and "
            f"that Windows allows desktop apps to use it. ({error})"
        )


class _Visualizer:
    BANDS = 48

    def __init__(self):
        self.level = 0.0
        self.bands = None
        self.source = ""
        self.updated = 0.0
        self._peak = 1e-3
        self._edges = {}

    def _band_edges(self, n, rate):
        key = (n, rate)
        edges = self._edges.get(key)
        if edges is None:
            top = min(5000.0, rate / 2.0 - 1.0)
            edges = _np.round(
                _np.geomspace(100.0, top, self.BANDS + 1) * n / rate
            ).astype(int)
            for i in range(1, len(edges)):
                edges[i] = max(edges[i], edges[i - 1] + 1)
            self._edges[key] = edges
        return edges

    def push(self, samples, rate, source, gain=8.0, gate=1.0):
        if _np is None:
            return
        try:
            x = _np.asarray(samples, dtype=_np.float32).reshape(-1)
            n = len(x)
            if n < 64:
                return

            rms = float(_np.sqrt(_np.mean(x * x)))
            mag = _np.abs(_np.fft.rfft(x * _np.hanning(n).astype(_np.float32)))
            edges = self._band_edges(n, rate)
            values = _np.array(
                [mag[edges[i]:edges[i + 1]].mean() for i in range(self.BANDS)],
                dtype=_np.float32,
            )

            self._peak = max(self._peak * 0.985, float(values.max()), 1e-3)
            bands = (values / self._peak) ** 0.8 * gate

            self.level = float(min(1.0, rms * gain)) * gate
            self.bands = bands
            self.source = source
            self.updated = time.monotonic()
        except Exception:
            pass


VIZ = _Visualizer()


def list_input_devices():
    try:
        _, sd = _audio_libs()
        return [
            (index, device["name"])
            for index, device in enumerate(sd.query_devices())
            if device.get("max_input_channels", 0) > 0
        ]
    except Exception:
        return []


def _wav_bytes(np, chunks):
    audio = np.concatenate(chunks).reshape(-1)
    audio = audio - float(np.mean(audio))

    peak = float(np.max(np.abs(audio))) or 1e-6
    if peak < 0.6:
        audio = audio * min(0.8 / peak, 10.0)

    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype(np.int16)

    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm.tobytes())

    return buffer.getvalue()


class VoiceLoop:
    MAX_SECONDS = 25.0
    ONSET_BLOCKS = 2
    ONSET_BLOCKS_PLAYING = 2
    GRACE_SECONDS = 0.35
    TAIL_SECONDS = 0.35

    def __init__(
        self,
        on_speech_start,
        on_utterance,
        on_error,
        on_stopped=None,
        single_shot=False,
        wait_timeout=10.0,
    ):
        self.on_speech_start = on_speech_start
        self.on_utterance = on_utterance
        self.on_error = on_error
        self.on_stopped = on_stopped
        self.single_shot = single_shot
        self.wait_timeout = wait_timeout

        self._stop = threading.Event()
        self._thread = None
        self.running = False
        self.user_talking = False

    def start(self):
        self.running = True
        self._thread = threading.Thread(
            target=self._run, daemon=True, name="NICOVoiceLoop"
        )
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _run(self):
        try:
            self._listen()
        except VoiceError as error:
            self.on_error(str(error))
        except Exception as error:
            self.on_error(f"Voice problem: {error}")
        finally:
            self.running = False
            self.user_talking = False
            if self.on_stopped:
                self.on_stopped()

    def _listen(self):
        np, sd = _audio_libs()
        block_seconds = BLOCK / SAMPLE_RATE

        preroll = collections.deque(maxlen=10)
        chunks = []
        started = False
        voiced = 0
        silent = 0.0
        total = 0.0
        waited = 0.0
        loud_run = 0
        noise = 0.001
        echo_peak = 0.0
        play_start = 0.0
        was_playing = False
        ignore_until = 0.0

        def level_of(block):
            return float(np.sqrt(np.mean(np.square(block))))

        try:
            with sd.InputStream(
                samplerate=SAMPLE_RATE,
                channels=1,
                dtype="float32",
                blocksize=BLOCK,
                device=MIC_DEVICE,
            ) as stream:
                def read():
                    block, _overflow = stream.read(BLOCK)
                    if MIC_GAIN != 1.0:
                        block = np.clip(block * MIC_GAIN, -1.0, 1.0)
                    return block

                levels = []
                for _ in range(10):
                    block = read()
                    levels.append(level_of(block))
                noise = max(float(np.percentile(levels, 25)), 0.0005)

                while not self._stop.is_set():
                    block = read()
                    level = level_of(block)
                    now = time.monotonic()
                    playing = is_playing()
                    threshold = max(MIC_THRESHOLD, noise * 3.0)

                    if not playing:
                        gate = (level - noise * 1.3) / (noise * 2.0 + 1e-6)
                        VIZ.push(block, SAMPLE_RATE, "mic", 9.0, min(1.0, max(0.0, gate)))

                    if playing and not was_playing:
                        was_playing = True
                        play_start = now
                        echo_peak = 0.0
                    elif was_playing and not playing:
                        was_playing = False
                        ignore_until = now + self.TAIL_SECONDS

                    if not started:
                        if playing and not BARGE_IN:
                            preroll.clear()
                            loud_run = 0
                            continue

                        if not playing and now < ignore_until:
                            preroll.clear()
                            loud_run = 0
                            continue

                        preroll.append(block.copy())

                        if playing:
                            if now - play_start < self.GRACE_SECONDS:
                                echo_peak = max(echo_peak, level)
                                loud_run = 0
                                continue
                            onset = max(threshold * 1.8, echo_peak * BARGE_MULT)
                            needed = self.ONSET_BLOCKS_PLAYING
                            echo_peak = max(echo_peak * 0.995, min(level, onset))
                        else:
                            onset = threshold
                            needed = self.ONSET_BLOCKS

                        if level > onset:
                            loud_run += 1
                        else:
                            loud_run = 0
                            if not playing:
                                noise = 0.98 * noise + 0.02 * level
                                waited += block_seconds
                                if self.single_shot and waited >= self.wait_timeout:
                                    return

                        if loud_run >= needed:
                            started = True
                            self.user_talking = True
                            chunks = list(preroll)
                            voiced = loud_run
                            silent = 0.0
                            total = 0.0
                            self.on_speech_start()
                        continue

                    # In the middle of an utterance.
                    chunks.append(block.copy())
                    total += block_seconds

                    if level > threshold:
                        voiced += 1
                        silent = 0.0
                    else:
                        silent += block_seconds

                    if silent >= SILENCE_SECONDS or total >= self.MAX_SECONDS:
                        # Don't upload the silence at the end: less audio, faster answer.
                        cut = int(max(0.0, silent - 0.25) / block_seconds)
                        keep = chunks[:-cut] if 0 < cut < len(chunks) else chunks
                        wav = _wav_bytes(np, keep) if voiced >= 4 else None
                        started = False
                        self.user_talking = False
                        chunks = []
                        preroll.clear()
                        loud_run = 0
                        waited = 0.0

                        if wav is not None:
                            self.on_utterance(wav)
                            if self.single_shot:
                                return

        except sd.PortAudioError as error:
            raise VoiceError(f"I couldn't open the microphone: {error}")


def _transcribe_cloud(wav_bytes):
    if not GROQ_API_KEY:
        raise VoiceError("I don't have a Groq API key, so I can't hear you.")

    form = {
        "model": STT_MODEL,
        "response_format": "json",
        "temperature": "0",
    }
    if STT_LANGUAGE:
        form["language"] = STT_LANGUAGE
    if STT_PROMPT:
        form["prompt"] = STT_PROMPT

    try:
        response = _session.post(
            GROQ_TRANSCRIBE_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
            files={"file": ("speech.wav", wav_bytes, "audio/wav")},
            data=form,
            timeout=(5, 30),
        )
        response.raise_for_status()
        return str(response.json().get("text", "")).strip()

    except requests.exceptions.ConnectionError:
        raise VoiceError(
            "I can't reach Groq to understand your voice. "
            "Check your internet connection."
        )
    except requests.exceptions.Timeout:
        raise VoiceError("Understanding your voice took too long. Try again.")
    except requests.exceptions.HTTPError as error:
        status = getattr(error.response, "status_code", None)
        if status in (401, 403):
            raise VoiceError("Groq rejected my API key.")
        if status == 429:
            raise VoiceError("Groq's rate limit was hit. Try again shortly.")
        raise VoiceError(
            f"Speech recognition returned HTTP {status}. If the speech "
            "model changed, set NICO_STT_MODEL to one from your Groq console."
        )
    except (requests.RequestException, ValueError) as error:
        raise VoiceError(f"Speech recognition failed: {error}")


STT_MODE = os.environ.get("NICO_STT", "cloud").lower()


def _transcribe_local(wav_bytes):
    """Offline hearing (needs: pip install faster-whisper). None if unavailable."""
    try:
        import local_stt

        if not local_stt.available():
            return None
        return local_stt.transcribe(wav_bytes, STT_PROMPT)
    except Exception:
        return None


def transcribe(wav_bytes):
    if STT_MODE == "local":
        text = _transcribe_local(wav_bytes)
        if text is not None:
            return text
    try:
        return _transcribe_cloud(wav_bytes)
    except VoiceError:
        text = _transcribe_local(wav_bytes)  # Groq unreachable: hear locally
        if text is not None:
            return text
        raise


# ------------------------------------------------------- understanding text

def normalize(text):
    text = re.sub(r"[^a-z0-9\s]", " ", str(text).lower())
    return re.sub(r"\s+", " ", text).strip()


def is_noise(text):
    cleaned = normalize(text)
    letters = re.sub(r"[^a-z]", "", cleaned)
    if cleaned in WAKE_VARIANTS:
        return False
    echoed_prompt = len(cleaned) >= 12 and cleaned in normalize(STT_PROMPT)
    return len(letters) < 2 or cleaned in JUNK_PHRASES or echoed_prompt


def starts_with_wake_word(text):
    words = normalize(text).split()
    return any(word in WAKE_VARIANTS for word in words[:3])


def strip_wake_word(text):
    tokens = str(text).split()
    greetings = {"hey", "hi", "hello", "ok", "okay", "yo"}

    for index, token in enumerate(tokens[:3]):
        word = normalize(token)
        if word in WAKE_VARIANTS:
            return " ".join(tokens[index + 1:]).lstrip(",.!?:; ").strip()
        if word not in greetings:
            break

    return str(text).strip()


# ---------------------------------------------------------------- speaking

def clean_for_speech(text):
    text = re.sub(r"```.*?```", " I've left the code on screen. ", str(text), flags=re.S)
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"^\s*[-•*]\s+", "", text, flags=re.M)
    text = re.sub(r"[*_`#>~|]+", "", text)
    text = re.sub(r"\s+", " ", text).strip()

    if len(text) > MAX_SPOKEN_CHARS:
        cut = text[:MAX_SPOKEN_CHARS]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        text = cut[:end + 1] if end > 200 else cut

    return text


_playing = threading.Event()
_play_started = 0.0


def is_playing():
    return _playing.is_set()


def _mark_playing():
    global _play_started
    if not _playing.is_set():
        _play_started = time.monotonic()
        _playing.set()


_play_lock = threading.Lock()
_play_process = None


async def _synth_bytes(text):
    import edge_tts

    communicate = edge_tts.Communicate(
        text,
        TTS_VOICE,
        rate=TTS_RATE,
        pitch=TTS_PITCH,
    )
    data = bytearray()

    async def collect():
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                data.extend(chunk["data"])

    await asyncio.wait_for(collect(), timeout=20)
    return bytes(data)


def split_sentences(text, max_len=220):
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]
    chunks = []
    current = ""

    for sentence in sentences:
        if not current:
            current = sentence
        elif len(current) < 25 or (chunks and len(current) + 1 + len(sentence) <= max_len):
            current += " " + sentence
        else:
            chunks.append(current)
            current = sentence

    if current:
        chunks.append(current)

    return chunks


def _synth_pcm(text, np, miniaudio):
    mp3 = asyncio.run(_synth_bytes(text))
    if not mp3:
        raise RuntimeError("empty audio")
    decoded = miniaudio.decode(
        mp3,
        output_format=miniaudio.SampleFormat.SIGNED16,
        nchannels=1,
        sample_rate=24000,
    )
    return np.frombuffer(decoded.samples, dtype=np.int16), decoded.sample_rate


def _play_pcm(sd, samples, rate, cancel_event):
    step = int(rate * 0.03)  # check for an interruption every 30 ms
    stream = sd.OutputStream(
        samplerate=rate, channels=1, dtype="int16", latency="low"
    )
    stream.start()
    try:
        for i in range(0, len(samples), step):
            if _STOP_NOW.is_set() or (
                cancel_event is not None and cancel_event.is_set()
            ):
                stream.abort()  # drop whatever is still buffered, right now
                return False
            chunk = samples[i:i + step]
            VIZ.push(chunk.astype("float32") / 32768.0, rate, "speaker", 5.0, 1.0)
            stream.write(chunk.reshape(-1, 1))
        stream.stop()
        return True
    finally:
        stream.close()


def _speak_streaming(text, cancel_event):
    if sys.platform != "win32":
        return None

    try:
        import edge_tts  # noqa: F401
        import miniaudio
        import numpy as np
        import sounddevice as sd
    except ImportError:
        return None

    parts = split_sentences(text)
    if not parts:
        return False

    audio_queue = queue.Queue(maxsize=2)
    quit_producer = threading.Event()

    def put(item):
        while not quit_producer.is_set():
            try:
                audio_queue.put(item, timeout=0.2)
                return
            except queue.Full:
                continue

    def producer():
        try:
            for part in parts:
                if quit_producer.is_set():
                    return
                put(_synth_pcm(part, np, miniaudio))
            put(None)
        except Exception as error:
            put(error)

    threading.Thread(target=producer, daemon=True, name="NICOSynth").start()

    played_any = False
    result = True

    try:
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return False

            try:
                item = audio_queue.get(timeout=0.1)
            except queue.Empty:
                continue

            if item is None:
                break

            if isinstance(item, Exception):
                if not played_any:
                    return None
                break

            played_any = True
            _mark_playing()
            samples, rate = item
            if not _play_pcm(sd, samples, rate, cancel_event):
                result = False
                break

        return result

    finally:
        quit_producer.set()


def _play_mp3(path, cancel_event):
    global _play_process

    safe_path = path.replace("'", "''")
    script = f"""
Add-Type -AssemblyName PresentationCore
$player = New-Object System.Windows.Media.MediaPlayer
$player.Open([System.Uri]::new('{safe_path}'))
$waited = 0
while (-not $player.NaturalDuration.HasTimeSpan -and $waited -lt 100) {{
    Start-Sleep -Milliseconds 100
    $waited++
}}
$player.Volume = 1
$player.Play()
if ($player.NaturalDuration.HasTimeSpan) {{
    $ms = [int]$player.NaturalDuration.TimeSpan.TotalMilliseconds + 400
}} else {{
    $ms = 30000
}}
Start-Sleep -Milliseconds $ms
$player.Close()
"""
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")

    with _play_lock:
        if cancel_event is not None and cancel_event.is_set():
            return False
        process = subprocess.Popen(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-EncodedCommand",
                encoded,
            ],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        _play_process = process

    _mark_playing()

    try:
        while process.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                _kill_player()
                return False
            (cancel_event or threading.Event()).wait(0.1)
        return process.returncode == 0
    finally:
        with _play_lock:
            if _play_process is process:
                _play_process = None


def _kill_player():
    global _play_process

    with _play_lock:
        process = _play_process
        _play_process = None

    if process is not None and process.poll() is None:
        try:
            process.terminate()
        except OSError:
            pass


def _speak_neural_file(text, cancel_event):
    if sys.platform != "win32":
        return None

    try:
        import edge_tts  # noqa: F401
    except ImportError:
        return None

    handle, path = tempfile.mkstemp(suffix=".mp3", prefix="nico_")
    os.close(handle)

    try:
        data = asyncio.run(_synth_bytes(text))
        if not data:
            return None
        with open(path, "wb") as file:
            file.write(data)

        if cancel_event is not None and cancel_event.is_set():
            return False

        return _play_mp3(path, cancel_event)

    except Exception:
        return None

    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def _speak_sapi(text, cancel_event):
    """Windows' own voice: no internet needed."""
    global _play_process

    if sys.platform != "win32":
        return None

    payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
    script = (
        "Add-Type -AssemblyName System.Speech;"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer;"
        f"$t = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{payload}'));"
        "$s.Speak($t)"
    )
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")

    with _play_lock:
        if cancel_event is not None and cancel_event.is_set():
            return False
        try:
            process = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            return None
        _play_process = process

    _mark_playing()
    try:
        while process.poll() is None:
            if _STOP_NOW.is_set() or (cancel_event is not None and cancel_event.is_set()):
                _kill_player()
                return False
            time.sleep(0.05)
        return process.returncode == 0
    finally:
        with _play_lock:
            if _play_process is process:
                _play_process = None


def speak(text, cancel_event=None):
    cleaned = clean_for_speech(text)
    if not cleaned:
        return False
    _STOP_NOW.clear()

    try:
        for method in (_speak_streaming, _speak_neural_file, _speak_sapi):
            result = method(cleaned, cancel_event)
            if result is not None:
                return result

        try:
            from camera_client import speak_text
        except Exception:
            return False

        _mark_playing()
        return speak_text(cleaned, cancel_event)

    finally:
        _playing.clear()


def speak_stream(sentence_q, cancel_event=None):
    """Speak sentences as they arrive on a queue (None marks the end).

    The next sentence is synthesised while the current one plays, so the
    first words come out as soon as the first sentence exists.
    """
    try:
        import miniaudio
        import numpy as np
        import sounddevice as sd
    except ImportError:
        parts = []
        while True:
            item = sentence_q.get()
            if item is None:
                break
            parts.append(item)
        return speak(" ".join(parts), cancel_event)

    _STOP_NOW.clear()

    def cancelled():
        return _STOP_NOW.is_set() or (
            cancel_event is not None and cancel_event.is_set()
        )

    audio_q = queue.Queue(maxsize=3)
    failed_parts = []  # sentences the internet voice couldn't make

    def put(item):
        while not cancelled():
            try:
                audio_q.put(item, timeout=0.2)
                return
            except queue.Full:
                continue

    def producer():
        current = ""
        try:
            while True:
                try:
                    sentence = sentence_q.get(timeout=0.2)
                except queue.Empty:
                    if cancelled():
                        return
                    continue
                if sentence is None:
                    return
                sentence = clean_for_speech(sentence)
                if sentence:
                    current = sentence
                    put(_synth_pcm(sentence, np, miniaudio))
        except Exception:
            # No internet voice: keep the rest so Windows' voice can say it.
            failed_parts.append(current)
            while True:
                try:
                    rest = sentence_q.get(timeout=0.2)
                except queue.Empty:
                    if cancelled():
                        break
                    continue
                if rest is None:
                    break
                rest = clean_for_speech(rest)
                if rest:
                    failed_parts.append(rest)
        finally:
            put(None)

    threading.Thread(target=producer, daemon=True, name="NICOStreamSynth").start()

    played = False
    try:
        while not cancelled():
            try:
                item = audio_q.get(timeout=0.1)
            except queue.Empty:
                continue
            if item is None:
                break
            _mark_playing()
            samples, rate = item
            if not _play_pcm(sd, samples, rate, cancel_event):
                break
            played = True
        if failed_parts and not cancelled():
            return speak(" ".join(failed_parts), cancel_event)
        return played
    finally:
        _playing.clear()


def stop_speaking():
    _STOP_NOW.set()
    _kill_player()

    try:
        from camera_client import stop_speaking as stop
        stop()
    except Exception:
        pass

def warm_up():
    """Open the Groq connection and load the speech engine before first use."""
    try:
        _session.get(
            GROQ_TRANSCRIBE_URL.rsplit("/", 2)[0] + "/models",
            headers={"Authorization": f"Bearer {GROQ_API_KEY}"},
            timeout=5,
        )
    except Exception:
        pass
    try:
        asyncio.run(_synth_bytes("Ready."))
    except Exception:
        pass
