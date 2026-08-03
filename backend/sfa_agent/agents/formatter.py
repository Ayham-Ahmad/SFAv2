from pydantic import BaseModel, ConfigDict

from ..llm_client import LLMClient
from .base import run_structured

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
    "with no introductory or closing commentary."
)


class FormattedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    formatted: str


async def run_formatter(client: LLMClient, text: str, tier=None) -> str | None:
    """Post-process a final answer into clean Markdown (industry formatting step).

    Returns None (so the caller keeps the original text) when the model is
    unavailable or the output cannot be parsed — formatting must never lose
    the answer itself.
    """
    if not text or not text.strip():
        return None
    result = await run_structured(
        client,
        tier=tier,
        system_prompt=FORMATTER_PROMPT,
        user_content=text,
        output_model=FormattedAnswer,
        temperature=0.0,
        max_tokens=4096,
    )
    if result is None:
        return None
    formatted = result.formatted
    if not isinstance(formatted, str):
        return None
    formatted = formatted.strip()
    return formatted or None
