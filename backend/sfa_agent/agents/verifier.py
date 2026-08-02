import logging
import re
import math

from ..llm_client import LLMClient
from ..contracts import VerifierResult, Complexity
from .base import run_structured
from ..metrics import metrics

logger = logging.getLogger("sfa.agents.verifier")

NUMBER_PATTERN = re.compile(r"-?\$?\d[\d,]*\.?\d*%?")

MAGNITUDE_WORDS = {
    "thousand": 1e3,
    "thousands": 1e3,
    "million": 1e6,
    "millions": 1e6,
    "billion": 1e9,
    "billions": 1e9,
    "trillion": 1e12,
    "trillions": 1e12,
}

LETTER_MAGNITUDE = re.compile(r"([mMkKbB])\b")

VERIFIER_PROMPT = (
    "You are a verification agent for a financial analysis system. "
    "Given the user's original query, the data that was retrieved, and the "
    "proposed answer, check for:\n"
    "1. Hallucinated numbers — every figure must be traceable to retrieved data.\n"
    "2. Wrong trend direction — e.g. saying 'increased' when data shows a decrease.\n"
    "3. Unsupported claims — assertions not backed by the provided data.\n\n"
    "If the answer has issues, provide a corrected_answer."
)


def _is_date_fragment(text: str, start: int, end: int) -> bool:
    """True when the number is part of an ISO-like date such as "2024-12-31".

    A number is a date fragment when it is directly joined to another digit by
    a date separator ("-", "/", ":"). Genuine negatives (e.g. "-31" preceded by
    whitespace) are left untouched.
    """
    before = text[start - 1] if start > 0 else ""
    after = text[end] if end < len(text) else ""
    next_after = text[end + 1] if end + 1 < len(text) else ""
    prev_before = text[start - 2] if start > 1 else ""

    if before.isdigit():
        return True
    if after.isdigit():
        return True
    if before in "-/:" and prev_before.isdigit():
        return True
    if after in "-/:" and next_after.isdigit():
        return True
    return False


def _extract_numbers(text: str) -> list[tuple[float, str]]:
    """Extract every number-like token from text with its surrounding context.

    Numbers embedded in identifiers ("Bit20") and fragments of ISO-like dates
    ("2024-12-31") are skipped — they are not claim values. Currency,
    percentages, decimals, and standalone integers are kept.
    """
    results = []
    for m in NUMBER_PATTERN.finditer(text):
        start, end = m.start(), m.end()
        before = text[start - 1] if start > 0 else ""
        after = text[end] if end < len(text) else ""
        if before.isalpha() or after.isalpha():
            continue
        if _is_date_fragment(text, start, end):
            continue
        raw = m.group()
        context = text[max(0, start - 20):end + 20].strip()
        cleaned = raw.replace("$", "").replace(",", "").replace("%", "")
        try:
            value = float(cleaned)
            results.append((value, context))
        except ValueError:
            continue
    return results


def _collect_tool_numbers(tool_outputs: list[dict]) -> list[float]:
    """Collect every numeric value from tool outputs."""
    values = []
    for entry in tool_outputs:
        if not isinstance(entry, dict):
            continue
        content = entry.get("content", "")
        if isinstance(content, str):
            for v, _ in _extract_numbers(content):
                values.append(v)
        data = entry.get("data", [])
        if isinstance(data, list):
            for row in data:
                if isinstance(row, dict):
                    for v in row.values():
                        if isinstance(v, (int, float)):
                            values.append(float(v))
    return values


def _collect_row_counts(tool_outputs: list[dict]) -> list[int]:
    """Collect the number of rows in each tool result's data list.

    Used to accept claims like "8 quarters" (a derived count) that are backed
    by an 8-row result without being a literal value in any row.
    """
    counts = []
    for entry in tool_outputs:
        if not isinstance(entry, dict):
            continue
        data = entry.get("data")
        if isinstance(data, list):
            counts.append(len(data))
    return counts


def _normalize_claimed_value(value: float, context: str) -> list[tuple[float, float]]:
    """Expand a claimed number into (candidate, rel_tol) pairs from its context.

    Human-readable figures are scaled to the raw units stored in tool results:
    "$2.67 billion" -> (2.67e9, 0.01); "58.8%" -> (58.8, 0.01), (0.588, 0.02).
    Percent-derived candidates get a looser tolerance because "5%" is a common
    rounding of an underlying 5.08%.
    """
    pairs = [(value, 0.01)]
    words = context.lower()
    for word, scale in MAGNITUDE_WORDS.items():
        if re.search(rf"\b{re.escape(word)}\b", words):
            pairs.append((value * scale, 0.01))
    letter = LETTER_MAGNITUDE.search(words)
    if letter:
        scale = {"m": 1e6, "b": 1e9, "k": 1e3}[letter.group(1).lower()]
        pairs.append((value * scale, 0.01))
    if "%" in context:
        pairs.append((value / 100.0, 0.02))
    return pairs


def _is_supported(
    value: float,
    context: str,
    available: list[float],
    row_counts: list[int],
) -> bool:
    """True when the claimed value is backed by a tool result.

    A claim is supported when any normalized candidate matches an available
    value, or when the claim is an exact row count of a retrieved result.
    """
    for candidate, rel_tol in _normalize_claimed_value(value, context):
        if any(math.isclose(candidate, a, rel_tol=rel_tol) for a in available):
            return True
    if value.is_integer() and int(value) in row_counts:
        return True
    return False


def _build_verifier_context(
    tool_outputs: list[dict],
    charts: list[dict] | None = None,
) -> str:
    """Build the "Retrieved data" section shown to the verifier LLM.

    Includes any charts the agent produced so the verifier can confirm claims
    like "a pie chart is displayed" instead of flagging them as unsupported.
    """
    data_str = "\n\n".join(str(r) for r in tool_outputs if isinstance(r, dict))
    if charts:
        chart_lines = [
            f"chart #{i}: {entry}"
            for i, entry in enumerate(charts)
            if isinstance(entry, dict)
        ]
        if chart_lines:
            chart_section = "\n".join(chart_lines)
            if data_str:
                data_str += f"\n\nCharts produced by the agent:\n{chart_section}"
            else:
                data_str = f"Charts produced by the agent:\n{chart_section}"
    return data_str


def _deterministic_numeric_check(
    answer_text: str,
    tool_outputs: list[dict],
) -> list[str]:
    """Cross-check every number in the answer against tool results.

    Returns a list of issue strings (empty = clean).

    When any tool result was truncated (rows > ROW_LIMIT), a missing number is
    NOT proof of hallucination — the covering rows may simply not have been
    retrieved — so "unsupported" issues are suppressed for that run. Issues are
    capped to avoid flooding the model with every unmatched number.
    """
    claimed = _extract_numbers(answer_text)
    available = _collect_tool_numbers(tool_outputs)
    row_counts = _collect_row_counts(tool_outputs)
    any_truncated = any(
        isinstance(entry, dict) and entry.get("truncated")
        for entry in tool_outputs
    )

    if not available and not row_counts and claimed:
        if any_truncated:
            return []
        return [
            "Answer contains numbers but no tool results with numeric data exist."
        ]

    issues = []
    for value, context in claimed:
        if _is_supported(value, context, available, row_counts):
            continue
        if any_truncated:
            continue
        issues.append(
            f"Answer states '{context}' (={value}) but no tool result supports this value."
        )

    if not tool_outputs:
        issues.append("Answer was produced with zero successful data retrievals.")

    return issues[:5]


async def run_verifier(
    client: LLMClient,
    query: str,
    proposed_answer: str,
    tool_outputs: list[dict],
    complexity: Complexity,
    charts: list[dict] | None = None,
) -> VerifierResult:
    deterministic_issues = _deterministic_numeric_check(proposed_answer, tool_outputs)

    if complexity == Complexity.LOOKUP:
        verified = len(deterministic_issues) == 0
        if not verified:
            metrics.inc("pipeline_verifier_failed")
        return VerifierResult(
            verified=verified,
            issues=deterministic_issues,
            corrected_answer="",
        )

    data_str = _build_verifier_context(tool_outputs, charts)

    llm_result = await run_structured(
        client,
        system_prompt=VERIFIER_PROMPT,
        user_content=(
            f"User query: {query}\n\n"
            f"Retrieved data:\n{data_str}\n\n"
            f"Proposed answer:\n{proposed_answer}\n\n"
            "Is this answer verified?"
        ),
        output_model=VerifierResult,
        reasoning_effort="medium",
    )

    if llm_result is not None:
        all_issues = deterministic_issues + llm_result.issues
        corrected = llm_result.corrected_answer or proposed_answer
        verified = llm_result.verified and len(deterministic_issues) == 0
        if not verified:
            metrics.inc("pipeline_verifier_failed")
        return VerifierResult(
            verified=verified,
            issues=all_issues,
            corrected_answer=corrected,
        )

    logger.warning("verifier.llm_failed | using deterministic check only — verified=%s", len(deterministic_issues) == 0)
    verified = len(deterministic_issues) == 0
    if not verified:
        metrics.inc("pipeline_verifier_failed")
    return VerifierResult(
        verified=verified,
        issues=deterministic_issues,
        corrected_answer="",
    )
