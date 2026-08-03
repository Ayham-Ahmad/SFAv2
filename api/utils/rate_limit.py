import time
import threading
from typing import Dict, Tuple

# Simple in-memory sliding-window rate limiter keyed by an arbitrary string
# (IP, username, email, ...). Per-process only — fine for a single-instance
# deployment; replace with Redis for multi-worker setups.

_WINDOWS: Dict[str, Tuple[float, int]] = {}
_LOCK = threading.Lock()


def rate_limit_exceeded(key: str, max_attempts: int, window_seconds: int) -> bool:
    """Return True when `key` has made more than `max_attempts` calls in the
    last `window_seconds`."""
    now = time.monotonic()
    with _LOCK:
        start, count = _WINDOWS.get(key, (0.0, 0))
        if now - start >= window_seconds:
            start, count = now, 0
        count += 1
        _WINDOWS[key] = (start, count)
        return count > max_attempts


def reset_rate_limit(key: str) -> None:
    with _LOCK:
        _WINDOWS.pop(key, None)
