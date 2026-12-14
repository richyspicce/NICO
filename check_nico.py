"""Run this to check NICO's setup:  python check_nico.py

It tests each part separately and tells you exactly what to fix.
"""

import os
import sys
import time


def result(ok, label, hint=""):
    print(f"[{'OK' if ok else 'FAIL'}] {label}")
    if not ok and hint:
        print(f"       -> {hint}")
    return ok


print("\nNICO setup check\n")

result(sys.version_info >= (3, 10), f"Python {sys.version.split()[0]}", "Use Python 3.10 or newer.")

for module, package in [
    ("customtkinter", "customtkinter"), ("requests", "requests"),
    ("psutil", "psutil"), ("PIL", "pillow"), ("cv2", "opencv-python"),
    ("ddgs", "ddgs"), ("sounddevice", "sounddevice"), ("numpy", "numpy"),
    ("edge_tts", "edge-tts"), ("miniaudio", "miniaudio"),
]:
    try:
        __import__(module)
        result(True, f"library {package}")
    except ImportError:
        result(False, f"library {package}", f"python -m pip install {package}")

key = os.environ.get("GROQ_API_KEY", "")
result(bool(key), "GROQ_API_KEY is set", 'setx GROQ_API_KEY "your-key", then reopen the terminal')

if key:
    try:
        import requests
        r = requests.get(
            "https://api.groq.com/openai/v1/models",
            headers={"Authorization": f"Bearer {key}"}, timeout=10,
        )
        result(r.status_code == 200, f"Groq accepts the key (HTTP {r.status_code})",
               "Create a new key at console.groq.com and set it again.")
    except Exception as error:
        result(False, "Groq reachable", f"Check your internet. ({error})")

try:
    import tkinter
    from PIL import ImageTk  # noqa: F401
    result(True, "orb display (tkinter + pillow)")
except Exception as error:
    result(False, "orb display (tkinter + pillow)", f"python -m pip install pillow ({error})")

try:
    import sounddevice as sd
    sd.check_input_settings(samplerate=16000, channels=1)
    result(True, "microphone")
    print("       Microphones Windows can see (set NICO_MIC_DEVICE to a number to pick one):")
    for index, device in enumerate(sd.query_devices()):
        if device.get("max_input_channels", 0) > 0:
            print(f"         {index}: {device['name']}")
except Exception as error:
    result(False, "microphone", f"Windows Settings > Privacy > Microphone > allow desktop apps. ({error})")

try:
    import asyncio, edge_tts, miniaudio
    import voice
    audio = asyncio.run(voice._synth_bytes("Testing."))
    miniaudio.decode(audio)
    result(True, "voice (edge-tts + miniaudio)")
except Exception as error:
    result(False, "voice (edge-tts + miniaudio)", f"Needs internet and: python -m pip install edge-tts miniaudio ({error})")

try:
    import psutil, actions
    before = {p.pid for p in psutil.process_iter()}
    actions._launch("notepad.exe")
    time.sleep(2.5)
    new = [p for p in psutil.process_iter(["name"]) if p.pid not in before and "notepad" in (p.info["name"] or "").lower()]
    result(bool(new), "launching an app (opens Notepad)",
           f"Notepad didn't start. Look at {actions.LOG_FILE} for the reason.")
    for p in new:
        try: p.terminate()
        except Exception: pass
except Exception as error:
    result(False, "launching an app", str(error))

log_dir = os.environ.get("NICO_HOME", "D:\\NICO")
print("\nAnything NICO does is also logged to: " + os.path.join(log_dir, "actions.log") + "\n")
