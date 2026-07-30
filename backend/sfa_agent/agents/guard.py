import time
import logging

from ..llm_client import LLMClient
from .base import GuardResult

logger = logging.getLogger("sfa.agents.guard")


async def run_guard(
    client: LLMClient,
    query: str,
) -> GuardResult:
    start = time.monotonic()
    try:
        score = await client.classify_injection(query, max_tokens=10)
        elapsed = (time.monotonic() - start) * 1000
        return GuardResult(
            is_safe=score < client.guard_score_threshold,
            score=score,
            latency_ms=round(elapsed, 1),
        )
    except Exception:
        elapsed = (time.monotonic() - start) * 1000
        logger.warning("guard.fail_closed | latency=%.0fms", elapsed, exc_info=True)
        return GuardResult(
            is_safe=False,
            score=1.0,
            latency_ms=round(elapsed, 1),
        )
