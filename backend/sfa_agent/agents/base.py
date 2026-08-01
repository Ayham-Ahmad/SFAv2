import time
import logging
from pydantic import BaseModel

from ..llm_client import LLMClient
from ..exceptions import LocalLLMError, HardAccountError

logger = logging.getLogger("sfa.agents")


class AgentError(Exception):
    ...


class GuardResult(BaseModel):
    is_safe: bool
    score: float
    latency_ms: float


async def run_structured[T: BaseModel](
    client: LLMClient,
    *,
    system_prompt: str,
    user_content: str,
    output_model: type[T],
    temperature: float = 0.0,
    reasoning_effort: str = "low",
    max_tokens: int = 2048,
    schema_override: dict | None = None,
    tier=None,
) -> T | None:
    effective = tier or client.classification_tier
    try:
        if schema_override is not None:
            return await client.complete_structured(
                tier=effective,
                system_prompt=system_prompt,
                user_content=user_content,
                output_model=output_model,
                temperature=temperature,
                reasoning_effort=reasoning_effort,
                max_tokens=max_tokens,
                json_schema_override=schema_override,
            )
        return await client.complete_structured(
            tier=effective,
            system_prompt=system_prompt,
            user_content=user_content,
            output_model=output_model,
            temperature=temperature,
            reasoning_effort=reasoning_effort,
            max_tokens=max_tokens,
        )
    except (LocalLLMError, HardAccountError):
        raise
    except Exception as e:
        logger.warning("run_structured | model=%s | err=%s", effective.primary, e)
        return None
