"""Shared per-model provider rate-limit cooldown state.

Groq returns 429s whose body may carry a wait hint like "try again in 10m28.992s".
Once a model has been rate-limited we remember the cooldown window so later model
calls in the same process skip it instead of burning a retry attempt (or worse, a
full correction round) on a model that is guaranteed to keep failing. The store is
module-level so the memory survives across chat runs and tier-chain restarts.
"""

import logging
import re
import threading
import time

logger = logging.getLogger("sfa.llm")

# Cooldown windows above this long are treated as a hard cooldown: the immediate
# short TRANSIENT retry is skipped and the chain advances right away.
RATE_LIMIT_SKIP_RETRY_SECONDS = 10.0

_COOLDOWN_LOCK = threading.Lock()
_COOLDOWN_UNTIL: dict[str, float] = {}

# Groq 429 wait hints look like "try again in 10m28.992s" or "try again in 39m".
_WAIT_HINT_RE = re.compile(
    r"try again in "
    r"(?:(?P<h>\d+)h\s*)?"
    r"(?:(?P<m>\d+)m\s*)?"
    r"(?:(?P<s>\d+(?:\.\d+)?)s)?",
    re.IGNORECASE,
)

# Daily-token-budget exhaustion is per-ACCOUNT, not per-model: no model on the
# key can serve until the quota resets, so we abort with a friendly message.
# Groq uses the error code `rate_limit_exceeded` for BOTH per-minute (TPM) and
# per-day (TPD) limits, so the code alone is ambiguous — a bare
# `rate_limit_exceeded` must NOT be treated as budget exhaustion. Only match on
# per-day wording in the message, or on `insufficient_quota` (a genuine quota
# error). Per-minute limits fall through to the transient rate-limit path.
BUDGET_PATTERNS = [
    "tokens per day",
    "tokens_per_day",
    "token day limit",
    "daily allowance",
    "per day quota",
    "insufficient_quota",
]


def _parse_wait_hint(error_message: str) -> float | None:
    """Extract the cooldown seconds from a Groq-style 429 message. Returns None
    when the message carries no wait hint."""
    m = _WAIT_HINT_RE.search(error_message)
    if not m:
        return None
    hours = int(m.group("h")) if m.group("h") else 0
    minutes = int(m.group("m")) if m.group("m") else 0
    seconds = float(m.group("s")) if m.group("s") else 0.0
    return hours * 3600 + minutes * 60 + seconds


def mark_rate_limited(model_id: str, error_message: str) -> float | None:
    """Remember a rate-limit cooldown for a model. Returns the recorded window in
    seconds, or None when the message carries no wait hint (nothing stored)."""
    window = _parse_wait_hint(error_message)
    if window is None:
        return None
    with _COOLDOWN_LOCK:
        _COOLDOWN_UNTIL[model_id] = time.monotonic() + window
    logger.info("llm.rate_limit | model=%s | cooldown=%.1fs", model_id, window)
    return window


def is_rate_limited(model_id: str) -> bool:
    return rate_limit_remaining(model_id) > 0


def rate_limit_remaining(model_id: str) -> float:
    with _COOLDOWN_LOCK:
        until = _COOLDOWN_UNTIL.get(model_id, 0.0)
    remaining = until - time.monotonic()
    return max(0.0, remaining)


def clear_rate_limit(model_id: str) -> None:
    """Forget any recorded cooldown (used by tests and admin resets)."""
    with _COOLDOWN_LOCK:
        _COOLDOWN_UNTIL.pop(model_id, None)


def budget_exhausted(error_message: str) -> bool:
    """True when a provider error is a daily-token-budget exhaustion (Groq's
    "tokens per day" 429), as opposed to a transient rate limit."""
    msg = error_message.lower()
    return any(pattern in msg for pattern in BUDGET_PATTERNS)


def budget_error_message() -> str:
    return (
        "Your API key has used up its daily token budget, so the AI models are "
        "temporarily unavailable. Wait for the quota to reset or increase your "
        "limits in the provider console, then try again."
    )
