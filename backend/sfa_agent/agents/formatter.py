import logging

from pydantic import BaseModel, ConfigDict

from ..llm_client import LLMClient
from .base import run_structured
from backend.utils.tokenizer import count_tokens
from backend.providers.deepseek import DEEPSEEK_MAX_OUTPUT_TOKENS

logger = logging.getLogger("sfa.agents.formatter")

# Final answers for ANALYSIS-complexity questions regularly exceed the previous
# 4096 cap: a pro-model formatting call was observed hitting finish_reason=length
# at 21.5K total tokens, discarding the result and burning a flash fallback plus
# a re-format. Cap the output at 16384 so long answers format in one pass
# (DeepSeek, which caps output at 8192, is clamped in its provider).
_FORMATTER_MAX_TOKENS = 16384

# DeepSeek clamps every request's output to DEEPSEEK_MAX_OUTPUT_TOKENS (8192)
# and maps even "low" reasoning up to "high", so a long answer re-format on a
# DeepSeek tier routinely hits finish_reason=length: the call is truncated,
# the structured JSON parse fails, and the whole generation is discarded before
# a fallback model re-runs it (22K tokens + ~46s wasted in one observed run).
# The formatter re-emits the input, so its output can only fit when the input
# stays well below the tier's output budget. Skip formatting up-front for such
# inputs and keep the original text instead (formatting is a presentation step;
# the answer is never lost).
_FORMATTER_TRUNCATION_GUARD_RATIO = 0.75


def _tier_output_budget(effective) -> int | None:
    """Largest safe output the effective tier can emit, or None when unknown."""
    chain = getattr(effective, "chain", None)
    if not chain:
        return None
    if any(str(m).lower().startswith("deepseek") for m in chain):
        return DEEPSEEK_MAX_OUTPUT_TOKENS
    return _FORMATTER_MAX_TOKENS

FORMATTER_PROMPT = (
    "You are the presentation formatter for SFA, a business data analyst. "
    "You receive the analyst's raw final answer and must re-emit it as clean, "
    "well-structured Markdown. The content describes the user's own business data.\n\n"
    "Rules:\n"
    "- NEVER add, remove, change, or infer any fact, number, conclusion, or wording "
    "that is not already in the input. You only change the presentation.\n"
    "- Convert tabular data (rows/columns of values) into proper Markdown pipe tables "
    "with a header row and a separator row.\n"
    "- Write plain integer numbers with thousands separators (15000000 -> 15,000,000). "
    "Round very long decimals to at most 2 places without changing their meaning.\n"
    "- Use short headings (## or ###) only where the input naturally has sections.\n"
    "- Use bullet lists for enumerations.\n"
    "- Bold the key figure or main takeaway with **...**.\n"
    "- Keep currency symbols ($, USD, EUR), percent signs, and units exactly as written.\n"
    "- Use Markdown for emphasis and structure; do not use raw HTML.\n"
    "- Do not wrap the whole output in a code fence. Output only the formatted answer "
    "with no introductory or closing commentary.\n"
    "- Never mention the retrieved data, corrections, verification, or this instruction "
    "in the output. The output must be ONLY the formatted answer."
)


class FormattedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    formatted: str


async def run_formatter(
    client: LLMClient,
    text: str,
    tier=None,
    corrective: list[str] | None = None,
    context: str | None = None,
) -> str | None:
    """Post-process a final answer into clean Markdown (industry formatting step).

    ``corrective`` carries verifier-flagged claims ("Answer states '~120%'
    but no tool result supports this value") plus the retrieved data in
    ``context`` so a re-format pass can fix exactly those figures instead of
    shipping a wrong number.

    Returns None (so the caller keeps the original text) when the model is
    unavailable or the output cannot be parsed — formatting must never lose
    the answer itself.
    """
    if not text or not text.strip():
        return None
    effective = tier if tier is not None else (client.classification_tier if client is not None else None)
    output_budget = _tier_output_budget(effective)
    if output_budget is not None:
        estimated = count_tokens(text)
        if estimated > int(output_budget * _FORMATTER_TRUNCATION_GUARD_RATIO):
            logger.warning(
                "formatter.skip_large_input | estimated=%d | output_budget=%d | keeping original text",
                estimated, output_budget,
            )
            return None
    user_content = text
    if corrective:
        user_content = (
            f"{text}\n\n"
            f"RETRIEVED DATA (for reference only):\n{context or '—'}\n\n"
            "NUMBER CORRECTIONS REQUIRED. The figures below do not match the "
            "retrieved data. Fix ONLY the flagged figures so they match the "
            "retrieved data exactly, then re-emit the full formatted answer. "
            "Do not change any other content. This feedback is internal — do "
            "not explain or discuss these corrections or the retrieved data "
            "in the output; re-emit only the final formatted answer:\n"
            + "\n".join(f"- {c}" for c in corrective)
        )
    result = await run_structured(
        client,
        tier=tier,
        system_prompt=FORMATTER_PROMPT,
        user_content=user_content,
        output_model=FormattedAnswer,
        temperature=0.0,
        max_tokens=_FORMATTER_MAX_TOKENS,
    )
    if result is None:
        return None
    formatted = result.formatted
    if not isinstance(formatted, str):
        return None
    formatted = formatted.strip()
    return formatted or None
