"""
Verifier agent — self-reflection pass before the answer reaches the user.

Checks:
  1. Number consistency — cited figures exist in the scratchpad
  2. Trend direction — conclusion matches chronological data order
  3. Reasonable ranges — margins, percentages, ratios within sane bounds
  4. Unsupported claims — conclusions not backed by retrieved data
  5. Query completeness — did the agent actually query before concluding data is missing?

Verification is always non-blocking: if the model or parse fails, the
original answer is returned unchanged.
"""

import re
import json
import sentry_sdk
from typing import List, Optional, Dict, Any, Tuple

from api.config import settings
from api.constants import AIModel
from ..core.llm_client import call_llm
from ..services.prompts import VerifierAgentPrompt
from ..utils.logger import logging

logger = logging.getLogger("sfa.verifier")


async def verify_answer(
    final_answer: str,
    scratchpad: str,
    usage_metrics: Dict[str, Any],
    model: str = AIModel.LLAMA_31_8B,
    fallback_models: Optional[List[str]] = None,
    user_query: str = "",
    tents_schema: Any = None,
) -> Tuple[str, Dict[str, Any]]:

    scratchpad_tail = scratchpad[-settings.VERIFIER_SCRATCHPAD_CHARS:]

    has_tool_calls = bool(scratchpad.strip())

    if not has_tool_calls:
        logger.warning("VERIFIER intervened | no tool calls before Final Answer")
        corrected = (
            "I need to query the database to answer your question accurately. "
            "Please wait a moment while I retrieve the relevant data."
        )
        return corrected, usage_metrics

    try:
        prompt = VerifierAgentPrompt.prompt(final_answer, scratchpad_tail, user_query, tents_schema)

        response, usage_metrics = await call_llm(
            prompt=prompt,
            model=model,
            max_tokens=1280,
            usage_metrics=usage_metrics,
            fallback_models=fallback_models,
        )

        match = re.search(r"\{.*\}", response, re.DOTALL)
        if not match:
            logger.warning("Verifier: no JSON in response — retrying with stricter prompt")
            retry_prompt = prompt + "\n\nIMPORTANT: Respond with ONLY a valid JSON object. No other text."
            response, usage_metrics = await call_llm(
                prompt=retry_prompt,
                model=model,
                max_tokens=1280,
                usage_metrics=usage_metrics,
                fallback_models=fallback_models,
            )
            match = re.search(r"\{.*\}", response, re.DOTALL)
            if not match:
                logger.warning("Verifier: no JSON after retry — passing original answer")
                return final_answer, usage_metrics

        try:
            result = json.loads(match.group(0))
        except json.JSONDecodeError as e:
            logger.warning("Verifier: JSON parse failed (%s) — passing original answer", e)
            return final_answer, usage_metrics

        if result.get("verified") is False and result.get("corrected_answer"):
            logger.info("VERIFIER intervened | issues=%s", result.get("issues", []))
            return result["corrected_answer"], usage_metrics

        if result.get("verified") is False:
            logger.warning("VERIFIER flagged, no correction | issues=%s", result.get("issues", []))
        else:
            logger.info("VERIFIER passed")

        return final_answer, usage_metrics

    except Exception as e:
        sentry_sdk.capture_exception(e)
        logger.error("Verifier error (non-blocking): %s", e)
        return final_answer, usage_metrics
