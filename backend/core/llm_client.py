import asyncio
import time
import sentry_sdk
from langchain_groq import ChatGroq
from langchain_core.messages import HumanMessage
from groq import AsyncGroq
from typing import Dict, List, Tuple, Optional, Any

from api.config import settings
from api.constants import AIModel
from ..utils.calculating import extract_tokens
from ..services.prompts import FallBackPrompt
from .local_llm_client import call_local_llm
from ..utils.logger import logging

logger = logging.getLogger("sfa.llm")

client = AsyncGroq(api_key=settings.GROQ_API_KEY)

REASONING_MODELS = {"openai/gpt-oss-120b"}


def _is_reasoning_model(model: str) -> bool:
    return model in REASONING_MODELS


def _extract_content(response) -> str:
    try:
        msg = response.choices[0].message
        if hasattr(msg, "content") and msg.content:
            return msg.content
        if hasattr(msg, "reasoning_content") and msg.reasoning_content:
            return msg.reasoning_content
    except (AttributeError, IndexError):
        pass
    try:
        return response.choices[0].delta.content or ""
    except (AttributeError, IndexError):
        pass
    try:
        return str(response.choices[0])
    except Exception:
        return ""


async def call_llm(
    prompt: str,
    model: str,
    usage_metrics: Dict[str, Any],
    temperature: float = 0.0,
    max_tokens: int = 2048,
    stop: Optional[list[str]] = None,
    local_llm_config: Optional[Dict[str, Any]] = None,
    fallback_models: Optional[List[str]] = None,
) -> Tuple[str, Dict[str, Any]]:

    if model == AIModel.LOCAL_LLM and local_llm_config and local_llm_config.get("enabled"):
        return await call_local_llm(prompt, local_llm_config, usage_metrics, temperature, max_tokens, stop)

    models_to_try = [model] + [m for m in (fallback_models or []) if m != model]

    for attempt_model in models_to_try:
        start = time.time()
        try:
            params = {
                "model": attempt_model,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": temperature,
            }
            if _is_reasoning_model(attempt_model):
                params["max_completion_tokens"] = max_tokens
                params["reasoning_effort"] = "medium"
            else:
                params["max_tokens"] = max_tokens
            if stop:
                params["stop"] = stop

            response = await client.chat.completions.create(**params)

            content = _extract_content(response) if _is_reasoning_model(attempt_model) else response.choices[0].message.content
            if not content:
                raise ValueError("LLM returned an empty response.")

            extract_tokens(response, attempt_model, usage_metrics)

            usage_metrics["api_call"] += 1
            elapsed = round(time.time() - start, 2)

            prompt_tokens = getattr(getattr(response, "usage", None), "prompt_tokens", 0) or 0
            completion_tokens = getattr(getattr(response, "usage", None), "completion_tokens", 0) or 0

            if attempt_model != model:
                logger.warning(
                    "call_llm | requested=%s | actual=%s | fallback=YES | tokens=%d | %.2fs",
                    model, attempt_model, prompt_tokens + completion_tokens, elapsed,
                )
            else:
                logger.debug(
                    "call_llm | model=%s | tokens=%d | %.2fs",
                    attempt_model, prompt_tokens + completion_tokens, elapsed,
                )

            return content, usage_metrics

        except Exception as e:
            elapsed = round(time.time() - start, 2)
            error_msg = str(e).lower()
            is_model_error = "model" in error_msg and ("not found" in error_msg or "does not exist" in error_msg or "invalid" in error_msg)

            if is_model_error and attempt_model != models_to_try[-1]:
                logger.warning("call_llm | %s failed (model error), trying next... | %.2fs", attempt_model, elapsed)
                continue

            sentry_sdk.capture_exception(e)
            if "rate" in error_msg and "limit" in error_msg:
                if attempt_model != models_to_try[-1]:
                    logger.warning("call_llm | %s rate limited, trying next... | %.2fs", attempt_model, elapsed)
                    continue
                logger.error("call_llm | all models rate limited | %.2fs", elapsed)
                return "Final Answer: Rate limit exceeded. Please try again shortly.", usage_metrics
            if "api" in error_msg and ("key" in error_msg or "auth" in error_msg):
                logger.error("call_llm | API auth failed on %s | %.2fs", attempt_model, elapsed)
                return "Final Answer: API authentication failed. Please contact support.", usage_metrics
            logger.error("call_llm | error on %s: %s | %.2fs", attempt_model, error_msg, elapsed)
            return "Final Answer: I encountered a technical issue connecting to my core services. Please try again shortly.", usage_metrics

    logger.error("call_llm | all models exhausted")
    return "Final Answer: All available models are currently unavailable. Please try again later.", usage_metrics


async def call_agent(
    prompt: str,
    model: str,
    usage_metrics: Dict[str, Any],
    user_query: str = "",
    scratchpad: str = "",
    local_llm_config: Optional[Dict[str, Any]] = None,
    fallback_models: Optional[List[str]] = None,
) -> Tuple[str, Dict[str, Any]]:

    if model == AIModel.LOCAL_LLM and local_llm_config and local_llm_config.get("enabled"):
        return await call_local_llm(prompt, local_llm_config, usage_metrics, temperature=0.0, max_tokens=1280, stop=["Observation:", "\nObservation:"])

    models_to_try = [model] + [m for m in (fallback_models or []) if m != model]

    for attempt_model in models_to_try:
        for retry in range(2):
            start = time.time()
            try:
                if _is_reasoning_model(attempt_model):
                    params = {
                        "model": attempt_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.0,
                        "max_completion_tokens": 1280,
                        "reasoning_effort": "medium",
                    }
                    response = await client.chat.completions.create(**params)
                    content = _extract_content(response)
                    if not content:
                        raise ValueError("LLM returned an empty response.")

                    extract_tokens(response, attempt_model, usage_metrics)
                    usage_metrics["api_call"] += 1
                    elapsed = round(time.time() - start, 2)

                    prompt_tokens = getattr(getattr(response, "usage", None), "prompt_tokens", 0) or 0
                    completion_tokens = getattr(getattr(response, "usage", None), "completion_tokens", 0) or 0
                else:
                    llm = ChatGroq(
                        api_key=settings.GROQ_API_KEY,
                        model_name=attempt_model,
                        temperature=0.0,
                        max_tokens=1280,
                        stop_sequences=["Observation:", "\nObservation:"]
                    )

                    response = await llm.ainvoke([HumanMessage(content=prompt)])
                    content = response.content

                    extract_tokens(response, attempt_model, usage_metrics)
                    usage_metrics["api_call"] += 1
                    elapsed = round(time.time() - start, 2)

                    prompt_tokens = getattr(getattr(response, "response_metadata", {}), "get", lambda k, d: d)("token_usage", {}).get("prompt_tokens", 0)
                    if not prompt_tokens:
                        token_usage = getattr(response, "response_metadata", {}).get("token_usage", {}) if hasattr(response, "response_metadata") else {}
                        prompt_tokens = token_usage.get("prompt_tokens", 0) if isinstance(token_usage, dict) else 0
                    completion_tokens = 0
                    if hasattr(response, "response_metadata"):
                        tu = response.response_metadata.get("token_usage", {})
                        completion_tokens = tu.get("completion_tokens", 0) if isinstance(tu, dict) else 0

                if attempt_model != model:
                    logger.warning(
                        "call_agent | requested=%s | actual=%s | fallback=YES | tokens=%d | %.2fs",
                        model, attempt_model, prompt_tokens + completion_tokens, elapsed,
                    )
                else:
                    logger.debug(
                        "call_agent | model=%s | tokens=%d | %.2fs",
                        attempt_model, prompt_tokens + completion_tokens, elapsed,
                    )

                return content, usage_metrics

            except Exception as e:
                elapsed = round(time.time() - start, 2)
                error_msg = str(e).lower()
                is_model_error = "model" in error_msg and ("not found" in error_msg or "does not exist" in error_msg or "invalid" in error_msg)
                is_limit_error = any(x in error_msg for x in ["429", "rate_limit", "rate limit", "tokens_per_day", "limit_exceeded"])

                if is_model_error and retry == 0:
                    logger.warning("call_agent | %s transient error (retry %d/1) | %.2fs", attempt_model, retry + 1, elapsed)
                    await asyncio.sleep(1.0)
                    continue

                if (is_model_error or is_limit_error) and attempt_model != models_to_try[-1]:
                    reason = "model error" if is_model_error else "rate limit"
                    logger.warning("call_agent | %s failed (%s), trying next... | %.2fs", attempt_model, reason, elapsed)
                    break

                sentry_sdk.capture_exception(e)
                logger.error("call_agent | error on %s: %s | %.2fs", attempt_model, error_msg, elapsed)

                if is_limit_error:
                    sentry_sdk.capture_message("[SFA Agent] API limit hit - using fallback model", level="info")

                    fallback_content, usage_metrics = await call_llm(
                        prompt=FallBackPrompt.prompt(user_query, scratchpad),
                        model=models_to_try[-1] if len(models_to_try) > 1 else AIModel.LLAMA_31_8B,
                        usage_metrics=usage_metrics,
                        max_tokens=1280,
                        stop=["Observation:", "\nObservation:"],
                        fallback_models=fallback_models,
                    )
                    if fallback_content.startswith("Final Answer:"):
                        fallback_content = fallback_content.replace("Final Answer:", "Final Answer: [Note: Rate limited — used fallback model]", 1)
                    return fallback_content, usage_metrics

                return "Final Answer: I could not process that request. Please try again.", usage_metrics

    logger.error("call_agent | all models exhausted")
    return "Final Answer: All available models are currently unavailable. Please try again later.", usage_metrics
