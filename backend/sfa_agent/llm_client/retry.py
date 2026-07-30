import asyncio
import random


BACKOFF_BASE_SECONDS = 1.0
BACKOFF_MAX_SECONDS = 10.0


def backoff(attempt: int) -> float:
    delay = min(BACKOFF_BASE_SECONDS * (2 ** (attempt - 1)), BACKOFF_MAX_SECONDS)
    jitter = random.uniform(0, delay * 0.1)
    return delay + jitter


class TransientError(Exception):
    """Raised for retryable errors (rate limit, transient network)."""
