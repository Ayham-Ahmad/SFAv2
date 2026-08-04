import asyncio
import json
import re
import time
import logging
from groq import AsyncGroq
from groq.types.chat import ChatCompletion
from openai import AsyncOpenAI
from pydantic import BaseModel

from ..exceptions import (
    AgentError,
    LocalLLMError,
    AgentCorrectableError,
    HardLLMError,
    HardAccountError,
    HardModelError,
    BudgetExhaustedError,
)
from .models import ModelTier
from .ratelimit import (
    RATE_LIMIT_SKIP_RETRY_SECONDS,
    budget_error_message,
    budget_exhausted,
    is_rate_limited,
    mark_rate_limited,
    rate_limit_remaining,
)
from .retry import backoff, TransientError
from .tracking import log_call
from ..metrics import metrics

logger = logging.getLogger("sfa.llm")

REASONING_MODELS = {"openai/gpt-oss-120b", "openai/gpt-oss-20b"}

REASONING_EFFORT_MAP = {
    "lookup": "low",
    "computation": "medium",
    "analysis": "high",
}

QWN_MODELS = {"qwen/qwen3.6-27b"}

HARMONY_MODELS = {"openai/gpt-oss-20b", "openai/gpt-oss-120b"}

REQUEST_TIMEOUT = 60.0
LOCAL_MODEL_ID = "local-llm"


def _is_reasoning_model(model: str) -> bool:
    return model in REASONING_MODELS


def _is_qwen_fallback(model: str) -> bool:
    return model in QWN_MODELS


def _resolve_reasoning_effort(model: str, effort: str) -> str:
    if _is_qwen_fallback(model):
        return "default"
    return effort


def _extract_content(response) -> str:
    try:
        return response.choices[0].message.content or ""
    except (AttributeError, IndexError):
        return ""


def _ensure_required(schema: dict) -> None:
    if "properties" in schema and "required" in schema:
        for prop in schema["properties"]:
            if prop not in schema["required"]:
                schema["required"].append(prop)
    for v in schema.get("$defs", {}).values():
        _ensure_required(v)


JSON_VALIDATE_MARKER = "json_validate_failed"

# Retry a structured call on the same model up to this many times when the
# provider rejects its output (json_validate_failed), feeding the rejected
# generation back so the model can learn from the mistake.
MAX_CORRECTIVE_RETRIES = 5


def _json_validate_failed(e: Exception) -> bool:
    return JSON_VALIDATE_MARKER in str(e).lower()


def _extract_failed_generation(e: Exception) -> str:
    """Best-effort extraction of the rejected generation from a Groq 400 body
    (e.g. ``{"error": {"code": "json_validate_failed", "failed_generation": ...}})``).
    Falls back to the full error string so the correction prompt still helps.
    """
    try:
        body = getattr(e, "body", None)
        if isinstance(body, dict):
            err = body.get("error")
            if isinstance(err, dict):
                gen = err.get("failed_generation")
                if gen:
                    return gen
    except Exception:
        pass
    m = re.search(r'"failed_generation"\s*:\s*("(?:\\.|[^"\\])*")', str(e))
    if m:
        try:
            return json.loads(m.group(1))
        except Exception:
            return m.group(1)
    return str(e)


def _build_correction_message(e: Exception, failed_generation: str) -> str:
    return (
        "Your previous structured response was rejected by the provider because "
        "it did not match the required JSON schema. Learn from the error and "
        "respond again with output that strictly satisfies the schema. "
        "In particular, never concatenate or merge multiple allowed values into "
        "one value (for example, if the valid IDs are [7, 6, 5], return [7, 6, 5] "
        "as separate array elements — never [765]).\n\n"
        f"Your rejected output:\n{failed_generation}\n\n"
        f"Validation error:\n{e}"
    )


class LLMClient:
    def __init__(self, api_key: str, timeout: float = 60.0, local_llm_config: dict | None = None):
        self.client = AsyncGroq(api_key=api_key, timeout=timeout)
        self._default_timeout = timeout
        self._local_config = local_llm_config or {}
        self._local_enabled = self._local_config.get("enabled", False)
        self._local_model_name = self._local_config.get("model_name", "")
        self._local_base_url = self._local_config.get("base_url", "")
        self._local_api_key = self._local_config.get("api_key")
        self._local_client: AsyncOpenAI | None = None
        self.reasoning_tier: ModelTier | None = None
        self.classification_tier: ModelTier | None = None
        self._usage_log: list[dict] = []

    def _is_local_model(self, model_id: str) -> bool:
        return self._local_enabled and bool(self._local_base_url) and model_id == LOCAL_MODEL_ID

    def _get_local_client(self) -> AsyncOpenAI:
        if self._local_client is None:
            base_url = self._local_base_url.rstrip("/") + "/v1"
            api_key = self._local_api_key or "local"
            self._local_client = AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=self._default_timeout)
        return self._local_client

    def get_usage_summary(self) -> tuple[dict[str, dict], int]:
        per_model: dict[str, dict] = {}
        for entry in self._usage_log:
            mid = entry["model_id"]
            if mid not in per_model:
                per_model[mid] = {"p_tokens": 0, "c_tokens": 0, "total_tokens": 0, "calls": 0}
            per_model[mid]["p_tokens"] += entry["prompt_tokens"] or 0
            per_model[mid]["c_tokens"] += entry["completion_tokens"] or 0
            per_model[mid]["total_tokens"] += (entry["prompt_tokens"] or 0) + (entry["completion_tokens"] or 0)
            per_model[mid]["calls"] += 1
        total_calls = sum(c["calls"] for c in per_model.values())
        return per_model, total_calls

    def record_call(
        self,
        *,
        requested: str,
        actual: str,
        success: bool,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        duration: float = 0.0,
        attempt: int = 1,
        error: str | None = None,
    ) -> None:
        """Record one real LLM HTTP attempt (success or failure).

        This is the single place entries are appended to ``_usage_log`` so every
        actual call — including retries, fallback advances, and failed attempts —
        is counted once per real HTTP request. ``actual`` is the model that
        actually served the request (or errored), not the requested tier primary.
        """
        log_call(
            requested=requested,
            actual=actual,
            fallback=actual != requested,
            fallback_reason=f"attempt {attempt}" if attempt > 1 else None,
            tokens=prompt_tokens + completion_tokens,
            duration=duration,
        )
        self._usage_log.append({
            "model_id": actual,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "latency_ms": round(duration * 1000, 2),
            "success": success,
            "error": error,
        })

    async def complete_structured(
        self,
        *,
        tier: ModelTier,
        system_prompt: str,
        user_content: str,
        output_model: type[BaseModel],
        temperature: float = 0.0,
        reasoning_effort: str = "low",
        max_tokens: int = 2048,
        json_schema_override: dict | None = None,
    ) -> BaseModel:
        if json_schema_override is not None:
            json_schema = json_schema_override
        else:
            schema = output_model.model_json_schema()
            _ensure_required(schema)
            json_schema = {
                "name": output_model.__name__,
                "schema": schema,
                "strict": True,
            }

        for model in tier.chain:
            if is_rate_limited(model):
                logger.info(
                    "llm.rate_limited_skip | model=%s | remaining=%.0fs | skipping cooldown",
                    model, rate_limit_remaining(model),
                )
                continue
            metrics.inc("pipeline_llm_model_used", {"model": model})
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ]
            for attempt in range(1, MAX_CORRECTIVE_RETRIES + 1):
                start = time.time()
                recorded = False
                try:
                    effort = _resolve_reasoning_effort(model, reasoning_effort)
                    params: dict = {
                        "model": model,
                        "messages": messages,
                        "temperature": temperature,
                        "response_format": {
                            "type": "json_schema",
                            "json_schema": json_schema,
                        },
                    }
                    if _is_reasoning_model(model):
                        params["max_completion_tokens"] = max_tokens
                        params["reasoning_effort"] = effort
                    else:
                        params["max_tokens"] = max_tokens

                    if self._is_local_model(model):
                        active_client = self._get_local_client()
                        params.pop("response_format", None)
                        params.pop("reasoning_effort", None)
                        params.pop("include_reasoning", None)
                        params["model"] = self._local_model_name
                        if "max_completion_tokens" in params:
                            params["max_tokens"] = params.pop("max_completion_tokens")
                    else:
                        active_client = self.client

                    response = await asyncio.wait_for(
                        active_client.chat.completions.create(**params),
                        timeout=REQUEST_TIMEOUT,
                    )
                    content = _extract_content(response)
                    duration = time.time() - start

                    prompt_t = response.usage.prompt_tokens if response.usage else 0
                    completion_t = response.usage.completion_tokens if response.usage else 0

                    self.record_call(
                        requested=tier.primary,
                        actual=model,
                        success=True,
                        prompt_tokens=prompt_t,
                        completion_tokens=completion_t,
                        duration=duration,
                        attempt=attempt,
                    )
                    recorded = True

                    try:
                        return output_model.model_validate_json(content)
                    except Exception as ve:
                        if self._is_local_model(model):
                            import re, json
                            m = re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', content)
                            if m:
                                try:
                                    return output_model.model_validate_json(m.group(1))
                                except Exception:
                                    pass
                        category = _classify_error(ve, origin="response")
                        _raise_typed(category, ve, origin="response")

                except Exception as e:
                    duration = time.time() - start
                    if not recorded:
                        self.record_call(
                            requested=tier.primary,
                            actual=model,
                            success=False,
                            duration=duration,
                            attempt=attempt,
                            error=str(e),
                        )
                    if self._is_local_model(model) and model == tier.primary:
                        if isinstance(e, AgentCorrectableError):
                            logger.error(
                                "llm.local_response_invalid | model=%s | err=%s",
                                model, e,
                            )
                            raise LocalLLMError(
                                "The local LLM responded, but its output could not be parsed "
                                "as the expected JSON. The local model may be too small or not "
                                "suited for structured responses — try a larger local model "
                                "(e.g. Qwen2.5-3B-Instruct) or check its configuration.",
                                code="LOCAL_LLM_RESPONSE_INVALID",
                            ) from e
                        raise LocalLLMError(
                            "Your local LLM connection failed. Check the connection configuration "
                            "or switch to another model in admin settings."
                        ) from e
                    if budget_exhausted(str(e)):
                        logger.error(
                            "llm.budget_exhausted | model=%s | err=%s",
                            model, e,
                        )
                        raise BudgetExhaustedError(budget_error_message()) from e
                    if isinstance(e, (AgentCorrectableError, HardAccountError)):
                        metrics.inc("pipeline_llm_error_category", {
                            "category": "HARD_ACCOUNT" if isinstance(e, HardAccountError) else "AGENT_CORRECTABLE",
                        })
                        raise
                    if isinstance(e, HardModelError):
                        logger.warning(
                            "llm.hard_model | model=%s | advancing to next model | err=%s",
                            model, e,
                        )
                        break
                    if _json_validate_failed(e):
                        if attempt < MAX_CORRECTIVE_RETRIES:
                            logger.warning(
                                "llm.json_validate_failed | model=%s | attempt=%d/%d | feeding back rejected output",
                                model, attempt, MAX_CORRECTIVE_RETRIES,
                            )
                            messages.append({
                                "role": "user",
                                "content": _build_correction_message(
                                    e, _extract_failed_generation(e)
                                ),
                            })
                            continue
                        logger.warning(
                            "llm.json_validate_failed | model=%s | corrective retries exhausted | advancing to next model",
                            model,
                        )
                        break
                    category = _classify_error(e, origin="request")
                    metrics.inc("pipeline_llm_error_category", {"category": category})
                    if category == "TRANSIENT":
                        window = mark_rate_limited(model, str(e))
                        if window is not None and window > RATE_LIMIT_SKIP_RETRY_SECONDS:
                            logger.warning(
                                "llm.rate_limit_cooldown | model=%s | window=%.0fs | advancing to next model | err=%s",
                                model, window, e,
                            )
                            break
                        if attempt == 1:
                            logger.warning(
                                "llm.transient | model=%s | attempt=%d | err=%s",
                                model, attempt, e,
                            )
                            await asyncio.sleep(backoff(attempt))
                            continue
                        logger.warning(
                            "llm.transient_exhausted | model=%s | advancing to next model | err=%s",
                            model, e,
                        )
                        break
                    if category == "HARD_ACCOUNT":
                        logger.warning(
                            "llm.hard_account | model=%s | aborting tier chain | err=%s",
                            model, e,
                        )
                        raise HardAccountError(str(e))
                    if category == "AGENT_CORRECTABLE":
                        raise AgentCorrectableError(str(e))
                    logger.warning(
                        "llm.hard_model | model=%s | advancing to next model | err=%s",
                        model, e,
                    )
                    break

        raise AgentError(f"All models in tier exhausted (primary={tier.primary})")

    async def complete_with_tools(
        self,
        *,
        tier: ModelTier,
        messages: list[dict],
        tools: list[dict] | None = None,
        tool_choice: str | None = None,
        temperature: float = 0.3,
        reasoning_effort: str = "low",
        max_tokens: int = 4096,
        include_reasoning: bool = True,
    ) -> ChatCompletion:
        for model in tier.chain:
            if is_rate_limited(model):
                logger.info(
                    "llm.rate_limited_skip | model=%s | remaining=%.0fs | skipping cooldown",
                    model, rate_limit_remaining(model),
                )
                continue
            metrics.inc("pipeline_llm_model_used", {"model": model})
            for attempt in (1, 2):
                start = time.time()
                recorded = False
                try:
                    effort = _resolve_reasoning_effort(model, reasoning_effort)
                    params: dict = {
                        "model": model,
                        "messages": messages,
                        "temperature": temperature,
                    }
                    if _is_reasoning_model(model):
                        params["max_completion_tokens"] = max_tokens
                        params["reasoning_effort"] = effort
                        if include_reasoning:
                            params["include_reasoning"] = True
                    else:
                        params["max_tokens"] = max_tokens

                    if tools is not None:
                        params["tools"] = tools
                    if tool_choice is not None:
                        params["tool_choice"] = tool_choice

                    if self._is_local_model(model):
                        active_client = self._get_local_client()
                        params.pop("reasoning_effort", None)
                        params.pop("include_reasoning", None)
                        params["model"] = self._local_model_name
                        if "max_completion_tokens" in params:
                            params["max_tokens"] = params.pop("max_completion_tokens")
                    else:
                        active_client = self.client

                    response = await asyncio.wait_for(
                        active_client.chat.completions.create(**params),
                        timeout=REQUEST_TIMEOUT,
                    )
                    duration = time.time() - start

                    prompt_t = response.usage.prompt_tokens if response.usage else 0
                    completion_t = response.usage.completion_tokens if response.usage else 0

                    self.record_call(
                        requested=tier.primary,
                        actual=model,
                        success=True,
                        prompt_tokens=prompt_t,
                        completion_tokens=completion_t,
                        duration=duration,
                        attempt=attempt,
                    )
                    recorded = True

                    return response

                except Exception as e:
                    duration = time.time() - start
                    if not recorded:
                        self.record_call(
                            requested=tier.primary,
                            actual=model,
                            success=False,
                            duration=duration,
                            attempt=attempt,
                            error=str(e),
                        )
                    if self._is_local_model(model) and model == tier.primary:
                        if isinstance(e, AgentCorrectableError):
                            logger.error(
                                "llm.local_response_invalid | model=%s | err=%s",
                                model, e,
                            )
                            raise LocalLLMError(
                                "The local LLM responded, but its output could not be parsed "
                                "as the expected JSON. The local model may be too small or not "
                                "suited for structured responses — try a larger local model "
                                "(e.g. Qwen2.5-3B-Instruct) or check its configuration.",
                                code="LOCAL_LLM_RESPONSE_INVALID",
                            ) from e
                        raise LocalLLMError(
                            "Your local LLM connection failed. Check the connection configuration "
                            "or switch to another model in admin settings."
                        ) from e
                    if budget_exhausted(str(e)):
                        logger.error(
                            "llm.budget_exhausted | model=%s | err=%s",
                            model, e,
                        )
                        raise BudgetExhaustedError(budget_error_message()) from e
                    if isinstance(e, (AgentCorrectableError, HardAccountError)):
                        metrics.inc("pipeline_llm_error_category", {
                            "category": "HARD_ACCOUNT" if isinstance(e, HardAccountError) else "AGENT_CORRECTABLE",
                        })
                        raise
                    if isinstance(e, HardModelError):
                        logger.warning(
                            "llm.hard_model | model=%s | advancing to next model | err=%s",
                            model, e,
                        )
                        break
                    category = _classify_error(e, origin="request")
                    metrics.inc("pipeline_llm_error_category", {"category": category})
                    if category == "TRANSIENT":
                        window = mark_rate_limited(model, str(e))
                        if window is not None and window > RATE_LIMIT_SKIP_RETRY_SECONDS:
                            logger.warning(
                                "llm.rate_limit_cooldown | model=%s | window=%.0fs | advancing to next model | err=%s",
                                model, window, e,
                            )
                            break
                        if attempt == 1:
                            logger.warning(
                                "llm.transient | model=%s | attempt=%d | err=%s",
                                model, attempt, e,
                            )
                            await asyncio.sleep(backoff(attempt))
                            continue
                        logger.warning(
                            "llm.transient_exhausted | model=%s | advancing to next model | err=%s",
                            model, e,
                        )
                        break
                    if category == "HARD_ACCOUNT":
                        logger.warning(
                            "llm.hard_account | model=%s | aborting tier chain | err=%s",
                            model, e,
                        )
                        raise HardAccountError(str(e))
                    if category == "AGENT_CORRECTABLE":
                        raise AgentCorrectableError(str(e))
                    logger.warning(
                        "llm.hard_model | model=%s | advancing to next model | err=%s",
                        model, e,
                    )
                    break

        raise AgentError(f"All models in tier exhausted (primary={tier.primary})")


TRANSIENT_PATTERNS = ["rate limit", "rate_limit", "token limit", "timeout", "503", "502", "500"]
ACCOUNT_FATAL_PATTERNS = [
    "invalid api key", "incorrect api key", "api key", "authentication",
    "unauthorized", "403", "401",
    "insufficient_quota", "insufficient quota", "quota", "billing",
    "model_not_found", "model not found", "does not exist",
    "no active account",
]
AGENT_PATTERNS = [
    "required", "invalid json", "schema validation", "json decode",
    "parse error", "response_format", "validation error",
    "field required", "extra fields", "model_validate",
    "did not match schema", "tool call validation", "tool_use_failed",
    "expected boolean", "expected array", "expected integer",
    "expected string", "expected number", "expected object",
    "does not match", "not valid under",
]


def _classify_error(e: Exception, *, origin: str = "request") -> str:
    """Classify a caught LLM error into one of:

    TRANSIENT         -> retry the same model (rate limits, timeouts)
    HARD_ACCOUNT      -> auth/billing/quota/model-not-found: abort the chain
    AGENT_CORRECTABLE -> bad model OUTPUT (response-origin only): feed it back
    HARD_MODEL        -> request/parser/template bug on this model: advance chain
    """
    msg = str(e).lower()
    if any(p in msg for p in TRANSIENT_PATTERNS):
        return "TRANSIENT"
    if any(p in msg for p in ACCOUNT_FATAL_PATTERNS):
        return "HARD_ACCOUNT"
    if origin == "response" and any(p in msg for p in AGENT_PATTERNS):
        return "AGENT_CORRECTABLE"
    return "HARD_MODEL"


def _raise_typed(category: str, exc: Exception, *, origin: str) -> None:
    if category == "HARD_ACCOUNT":
        raise HardAccountError(str(exc)) from exc
    if category == "AGENT_CORRECTABLE" and origin == "response":
        raise AgentCorrectableError(str(exc)) from exc
    raise HardModelError(str(exc)) from exc
