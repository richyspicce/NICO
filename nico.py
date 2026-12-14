"""NICO Boosted: a voice-controlled assistant that is just a glowing orb.

Run:  python nico.py
"""

import traceback
from datetime import datetime

from assistant import Assistant
from config import CRASH_LOG
from orb import OrbWindow


def main():
    assistant = Assistant()
    window = OrbWindow(assistant)
    assistant.start()
    window.mainloop()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        try:
            with CRASH_LOG.open("a", encoding="utf-8") as file:
                file.write(f"\n{datetime.now():%Y-%m-%d %H:%M:%S}\n")
                file.write(traceback.format_exc())
        except OSError:
            pass
        raise
