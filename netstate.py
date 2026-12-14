"""Shared online/offline state, read by the brain, the voice and the tools."""

import socket
import time

# True when you've told her to stay offline (nothing leaves the PC).
force_offline = False

# Which brain answered last: "groq" (cloud), "ollama" (local) or "cache".
backend = "groq"

_cache = (0.0, True)


def online(max_age=15.0):
    """Is the internet reachable? Quick, and remembered for a few seconds."""
    global _cache

    if force_offline:
        return False

    now = time.monotonic()
    if now - _cache[0] < max_age:
        return _cache[1]

    try:
        socket.create_connection(("1.1.1.1", 53), timeout=1.5).close()
        ok = True
    except OSError:
        ok = False

    _cache = (now, ok)
    return ok
