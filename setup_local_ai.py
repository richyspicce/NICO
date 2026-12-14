"""Give NICO a brain that lives on this PC (no internet needed).

    python setup_local_ai.py                 pick a model for this PC and test it
    python setup_local_ai.py --model qwen2.5:3b     use a specific model
    python setup_local_ai.py --offline-hearing      also install offline hearing

Ollama is the free program that runs the model. Install it first from
https://ollama.com/download  (or run:  winget install Ollama.Ollama ).
"""

import argparse
import os
import shutil
import subprocess
import sys
import time

import requests

URL = os.environ.get("NICO_LOCAL_URL", "http://localhost:11434").rstrip("/")


def save_env(name, value):
    os.environ[name] = value
    if sys.platform == "win32":
        subprocess.run(["setx", name, value], capture_output=True)


def ram_gb():
    try:
        import psutil

        return psutil.virtual_memory().total / 1024 ** 3
    except Exception:
        return 8.0


def recommend(ram):
    # Bigger models are smarter but slower. These leave room for Windows.
    if ram < 6:
        return "qwen2.5:1.5b", "small and quick, fine for simple chat"
    if ram < 12:
        return "llama3.2:3b", "a good balance for 8 GB PCs"
    if ram < 24:
        return "qwen2.5:7b", "smart; runs well with 16 GB"
    return "qwen2.5:14b", "very capable; needs plenty of RAM"


def server_up():
    try:
        requests.get(URL + "/api/tags", timeout=2)
        return True
    except requests.RequestException:
        return False


def installed_models():
    try:
        data = requests.get(URL + "/api/tags", timeout=3).json()
        return [m["name"] for m in data.get("models", [])]
    except (requests.RequestException, ValueError, KeyError):
        return []


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", help="exact model name, e.g. llama3.2:3b")
    parser.add_argument("--offline-hearing", action="store_true")
    args = parser.parse_args()

    print("NICO local brain setup\n")

    if not shutil.which("ollama") and not server_up():
        print(
            "[FAIL] Ollama isn't installed.\n"
            "       Install it from https://ollama.com/download (or run:\n"
            "       winget install Ollama.Ollama), open it once, then run me again."
        )
        return

    if not server_up():
        print("Starting Ollama...")
        try:
            subprocess.Popen(
                ["ollama", "serve"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as error:
            print(f"[FAIL] Couldn't start Ollama: {error}")
            return
        for _ in range(20):
            time.sleep(1)
            if server_up():
                break
        else:
            print("[FAIL] Ollama didn't start. Open the Ollama app and run me again.")
            return
    print("[OK] Ollama is running.")

    ram = ram_gb()
    model, why = (args.model, "your choice") if args.model else recommend(ram)
    print(f"This PC has about {ram:.0f} GB of RAM. Model: {model} ({why}).")

    if model not in installed_models():
        print(f"Downloading {model} (one time; this can take a while)...")
        if subprocess.call(["ollama", "pull", model]) != 0:
            print(f"[FAIL] Couldn't download {model}. Check the name and your internet.")
            return
    print("[OK] Model ready.")

    print("Testing how fast it answers on this PC...")
    import local_ai

    local_ai.CONFIGURED_MODEL = model
    local_ai._state["checked"] = 0.0
    messages = [
        {"role": "system", "content": "You are NICO, a friendly voice assistant. Answer in one short sentence."},
        {"role": "user", "content": "Hello, how are you today?"},
    ]
    first = []
    started = time.perf_counter()
    local_ai.chat(messages, 40, 0.5, lambda s: first.append(time.perf_counter() - started))  # loads the model
    cold = time.perf_counter() - started
    started = time.perf_counter()
    first.clear()
    reply, ok = local_ai.chat(messages, 40, 0.5, lambda s: first.append(time.perf_counter() - started))
    warm = time.perf_counter() - started
    if not ok:
        print("[FAIL] The model didn't answer. Try a smaller one with --model.")
        return
    print(f"[OK] Reply: {reply}")
    print(f"     First load {cold:.1f}s, warm answer {warm:.1f}s "
          f"(first sentence after {first[0] if first else warm:.1f}s).")

    save_env("NICO_LOCAL_MODEL", model)
    print(
        "\nNICO will now use it automatically when Groq is unreachable or "
        "rate-limited."
    )
    if warm <= 2.5:
        print(
            "This PC runs it quickly. For the fastest casual chat (no internet "
            "delay), turn on local-first:\n    setx NICO_LOCAL_FIRST 1"
        )
    else:
        print(
            "It's a bit slow here, so I'd leave local-first off. Groq stays the "
            "main brain; the local model is the backup."
        )

    if args.offline_hearing:
        print("\nInstalling offline hearing (faster-whisper)...")
        subprocess.call([sys.executable, "-m", "pip", "install", "faster-whisper"])
        try:
            import local_stt

            print("Downloading the speech model (one time)...")
            ok = local_stt._load() is not None
            print("[OK] Offline hearing ready." if ok else "[FAIL] Couldn't load it; check the log.")
        except Exception as error:
            print(f"[FAIL] {error}")
        print("She'll hear you locally whenever Groq can't be reached.\n"
              "To always hear locally:  setx NICO_STT local")

    print("\nClose this window and start NICO in a NEW terminal.")


if __name__ == "__main__":
    main()
