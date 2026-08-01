import logging
import re
import math

from ..llm_client import LLMClient
from ..contracts import VerifierResult, Complexity
from .base import run_structured
from ..metrics import metrics

logger = logging.getLogger("sfa.agents.verifier")

NUMBER_PATTERN = re.compile(r"-?\$?\d[\d,]*\.?\d*%?")

VERIFIER_PROMPT = (
    "You are a verification agent for a financial analysis system. "
    "Given the user's original query, the data that was retrieved, and the "
    "proposed answer, check for:\n"
    "1. Hallucinated numbers — every figure must be traceable to retrieved data.\n"
    "2. Wrong trend direction — e.g. saying 'increased' when data shows a decrease.\n"
    "3. Unsupported claims — assertions not backed by the provided data.\n\n"
    "If the answer has issues, provide a corrected_answer."
)


def _extract_numbers(text: str) -> list[tuple[float, str]]:
    """Extract every number-like token from text with its surrounding context."""
    results = []
    for m in NUMBER_PATTERN.finditer(text):
        raw = m.group()
        context = text[max(0, m.start() - 20):m.end() + 20].strip()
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
    any_truncated = any(
        isinstance(entry, dict) and entry.get("truncated")
        for entry in tool_outputs
    )

    if not available and claimed:
        if any_truncated:
            return []
        return [
            "Answer contains numbers but no tool results with numeric data exist."
        ]

    issues = []
    for value, context in claimed:
        if not any(math.isclose(value, a, rel_tol=0.01) for a in available):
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

    data_str = "\n\n".join(
        str(r) for r in tool_outputs if isinstance(r, dict)
    )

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
