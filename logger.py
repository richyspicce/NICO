"""Simple file logger for NICO actions."""

from datetime import datetime


def log(path, text):
    try:
        with open(path, "a", encoding="utf-8") as file:
            file.write(f"{datetime.now().isoformat()}  {text}\n")
    except Exception:
        pass