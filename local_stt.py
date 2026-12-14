"""Hearing without the internet (optional): faster-whisper running on this PC.

    python -m pip install faster-whisper

She uses it when Groq can't be reached, or always if you set NICO_STT=local.
The first use downloads the speech model once (about 150 MB for base.en).
Set NICO_LOCAL_STT_MODEL to change it (tiny.en is fastest, small.en is more accurate).
"""

import io
import os
import threading
import wave

import actions

MODEL_NAME = os.environ.get("NICO_LOCAL_STT_MODEL", "base.en")
_model = None
_failed = False
_lock = threading.Lock()


def _load():
    global _model, _failed
    if _model is not None or _failed:
        return _model
    with _lock:
        if _model is not None or _failed:
            return _model
        try:
            from faster_whisper import WhisperModel

            _model = WhisperModel(
                MODEL_NAME, device="cpu", compute_type="int8",
                cpu_threads=max(2, (os.cpu_count() or 4) // 2),
            )
        except Exception as error:
            _failed = True
            actions.log(f"local speech model unavailable: {error}")
    return _model


def available():
    try:
        import faster_whisper  # noqa: F401
        return not _failed
    except ImportError:
        return False


def transcribe(wav_bytes, prompt=""):
    """Text heard in the WAV audio, or None if local hearing isn't available."""
    model = _load()
    if model is None:
        return None
    try:
        import numpy as np

        with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
            frames = wav.readframes(wav.getnframes())
        audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
        segments, _info = model.transcribe(
            audio, language="en", beam_size=1, vad_filter=False,
            initial_prompt=prompt or None, condition_on_previous_text=False,
        )
        return " ".join(segment.text.strip() for segment in segments).strip()
    except Exception as error:
        actions.log(f"local transcription failed: {error}")
        return None
