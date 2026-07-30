import time
import logging

logger = logging.getLogger("sfa.llm")


def log_call(
    *,
    requested: str,
    actual: str,
    fallback: bool,
    fallback_reason: str | None,
    tokens: int | None,
    duration: float,
) -> None:
    logger.info(
        "model.call | requested=%s | actual=%s | fallback=%s%s | tokens=%s | duration=%.2fs",
        requested,
        actual,
        "YES" if fallback else "NO",
        f"({fallback_reason})" if fallback_reason else "",
        tokens or "?",
        duration,
    )
