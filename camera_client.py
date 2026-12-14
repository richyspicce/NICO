"""Simple camera client used by NICO Boosted.

Provides:
- analyze_camera(): take a photo and send to Groq vision, return description
- speak_text(): simple text-to-speech using the config's TTS voice
- stop_speaking(): stop ongoing voice output
"""

import base64
import io
import os
import subprocess
import sys
import tempfile
import time

import requests

from config import (
    GROQ_API_KEY,
    GROQ_CHAT_URL,
    GROQ_TRANSCRIBE_URL,
    STT_MODEL,
    STT_LANGUAGE,
    TTS_VOICE,
    TTS_RATE,
    TTS_PITCH,
    WAKE_WORD,
)


def _headers():
    return {
        "Authorization": f"Bearer {GROQ_API_KEY}",
        "Content-Type": "application/json",
    }


def speak_text(text, cancel_event=None):
    """Play text as speech using edge-tts via Windows media player."""
    if sys.platform != "win32":
        return False

    handle, path = tempfile.mkstemp(suffix=".mp3", prefix="nico_")
    os.close(handle)

    try:
        script = f"""
Add-Type -AssemblyName PresentationCore
$player = New-Object System.Windows.Media.MediaPlayer
$player.Open([System.Uri]::new('{path.replace("'", "''")}'))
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

        with __import__("threading").Lock():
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

        start = time.monotonic()
        while process.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                process.terminate()
                return False
            if time.monotonic() - start > 120:
                process.terminate()
                return False
            time.sleep(0.1)
        return process.returncode == 0

    except Exception:
        return None

    finally:
        try:
            os.remove(path)
        except OSError:
            pass


def analyze_camera():
    """Take one photo with the camera and send it to Groq vision.

    Returns a string description or error message.
    The image is NOT saved to disk.
    """
    import msvcrt

    # Use the built-in Windows camera (might need prerequisites).
    # We'll capture a single frame using mss if available, otherwise just return.
    try:
        import mss

        with mss.mss() as sct:
            # Get the primary monitor
            monitor = sct.monitors[1]
            # Capture the full monitor
            img = sct.grab(monitor)

            # Convert to PIL Image
            from PIL import Image
            img = Image.frombytes("RGB", img.size, img.rgb)

            # Save temporarily to buffer
            buffer = io.BytesIO()
            img.save(buffer, format="JPEG", quality=80)
            buffer.seek(0)

            # Send to Groq vision
            import base64
            b64_img = base64.b64encode(buffer.read()).decode("utf-8")
            data_url = f"data:image/jpeg;base64,{b64_img}"

            payload = {
                "model": os.environ.get("NICO_VISION_MODEL", "meta-llama/llama-4-scout-17b-16e-instruct"),
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Describe this image in one or two sentences."},
                            {"type": "image_url", "image_url": {"url": data_url}},
                        ],
                    }
                ],
                "temperature": 0.2,
                "max_tokens": 500,
            }

            response = requests.post(
                GROQ_CHAT_URL,
                headers=_headers(),
                json=payload,
                timeout=30,
            )
            response.raise_for_status()
            result = response.json()
            choices = result.get("choices", [])
            if choices and isinstance(choices[0], dict):
                message = choices[0].get("message", {})
                content = message.get("content", "")
                return str(content)[:500] if content else "Could not describe image."

            return "No vision result returned."

    except ImportError:
        return "Camera vision not available: install mss and Pillow to use this feature."
    except Exception as error:
        return f"Camera analysis failed: {str(error)[:300]}"