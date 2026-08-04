import logging
import re
import math

from ..llm_client import LLMClient
from ..contracts import VerifierResult, Complexity
from .base import run_structured
from ..metrics import metrics

logger = logging.getLogger("sfa.agents.verifier")

NUMBER_PATTERN = re.compile(r"-?\$?\d[\d,]*\.?\d*%?")

# Words that mark a claim as a *count* ("8 quarters", "3 rows") rather than a
# literal value. Row-count matching is only trusted for such claims.
COUNT_WORDS = (
    "row", "rows", "record", "records", "entry", "entries", "item", "items",
    "quarter", "quarters", "month", "months", "year", "years", "day", "days",
    "transaction", "transactions", "sale", "sales", "unit", "units",
    "employee", "employees", "customer", "customers", "student", "students",
    "instance", "instances", "count", "number", "total",
)


def _context_indicates_count(context: str) -> bool:
    words = context.lower()
    return any(
        re.search(rf"\b{re.escape(word)}\b", words) for word in COUNT_WORDS
    )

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


def _is_hyphenated_compound(
    text: str, start: int, end: int, before: str, after: str
) -> bool:
    """True when the number sits inside a hyphenated compound word.

    Examples that should be skipped: "42-coin", "project-42", "300-token".
    """
    if after == "-" and end + 1 < len(text) and text[end + 1].isalpha():
        return True
    if before == "-" and start >= 2 and text[start - 2].isalpha():
        return True
    return False


def _is_top_rank(text: str, start: int) -> bool:
    """True when the number is a rank descriptor ("top 15 cryptocurrencies")."""
    return re.search(r"\btop\s+$", text[:start].lower()) is not None


def _extract_numbers(text: str) -> list[tuple[float, str]]:
    """Extract every number-like token from text with its surrounding context.

    Numbers embedded in identifiers ("Bit20"), fragments of ISO-like dates
    ("2024-12-31"), numbers inside hyphenated compound words ("42-coin",
    "project-42"), and rank descriptors ("top 15") are skipped — they are not
    claim values. Currency, percentages, decimals, and standalone integers are
    kept.
    """
    results = []
    for m in NUMBER_PATTERN.finditer(text):
        start, end = m.start(), m.end()
        raw = m.group()
        before = text[start - 1] if start > 0 else ""
        after = text[end] if end < len(text) else ""
        if before.isalpha() or after.isalpha():
            continue
        if _is_date_fragment(text, start, end):
            continue
        if _is_hyphenated_compound(text, start, end, before, after):
            continue
        if _is_top_rank(text, start):
            continue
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


def _collect_tool_identifiers(tool_outputs: list[dict]) -> set[str]:
    """Collect string cell values from tool output rows.

    Ticker symbols, codes, and other identifiers are stored as string cells
    (e.g. the symbol "42" for 42-coin). When the answer references such an
    identifier it must NOT be flagged as a hallucinated number, so every
    short, non-numeric string cell is treated as a known identifier.
    """
    identifiers: set[str] = set()
    for entry in tool_outputs:
        if not isinstance(entry, dict):
            continue
        data = entry.get("data", [])
        if isinstance(data, list):
            for row in data:
                if not isinstance(row, dict):
                    continue
                for v in row.values():
                    if not isinstance(v, str):
                        continue
                    cell = v.strip()
                    if 1 <= len(cell) <= 24:
                        identifiers.add(cell)
    return identifiers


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
    allow_row_counts: bool,
) -> bool:
    """True when the claimed value is backed by a tool result.

    A claim is supported when any normalized candidate matches an available
    value, or — only when the claim is worded as a count and results were not
    truncated — when it matches a retrieved result's row count.
    """
    for candidate, rel_tol in _normalize_claimed_value(value, context):
        if any(math.isclose(candidate, a, rel_tol=rel_tol) for a in available):
            return True
    if (
        allow_row_counts
        and value.is_integer()
        and int(value) in row_counts
        and _context_indicates_count(context)
    ):
        return True
    return False


def _is_identifier_value(value: float, identifiers: set[str]) -> bool:
    """True when the claimed number matches a string identifier in the data.

    Ticker symbols and codes live in string columns (e.g. the symbol "42" for
    42-coin). An answer that references such an identifier is naming a real
    row label, not claiming a numeric value, so it must not be flagged.
    """
    if not value.is_integer():
        return False
    return str(int(value)) in identifiers


def _sanitize_tool_output_for_prompt(entry: dict) -> str:
    """Render a tool result WITHOUT free-text DB content.

    Raw rows are a secondary prompt-injection channel ("ignore previous
    instructions..."). Only structural facts and numeric cells are shown to
    the verifier LLM; the deterministic gate reads the raw rows directly and
    is not affected.
    """
    parts = [f"tool: {entry.get('tool', 'tool')}"]
    row_count = entry.get("row_count")
    if row_count is not None:
        parts.append(f"rows: {row_count}")
    if entry.get("truncated"):
        parts.append("truncated: yes (only a sample of rows was retrieved)")
    if entry.get("error"):
        parts.append(f"error: {entry.get('error')}")
    columns = entry.get("columns")
    if columns:
        parts.append(f"columns: {', '.join(str(c) for c in columns)}")
    data = entry.get("data")
    if isinstance(data, list):
        numeric_rows = []
        for row in data[:20]:
            if isinstance(row, dict):
                numeric_cells = {k: v for k, v in row.items() if isinstance(v, (int, float))}
                if numeric_cells:
                    numeric_rows.append(str(numeric_cells))
        if numeric_rows:
            parts.append("sample numeric values:")
            parts.extend(numeric_rows)
    return "\n".join(parts)


def _build_verifier_context(
    tool_outputs: list[dict],
    charts: list[dict] | None = None,
) -> str:
    """Build the "Retrieved data" section shown to the verifier LLM.

    Only sanitized summaries of tool results are included (see
    `_sanitize_tool_output_for_prompt`); raw DB rows never reach the prompt.
    Charts produced by the agent are included so the verifier can confirm
    claims like "a pie chart is displayed" instead of flagging them as
    unsupported.
    """
    data_sections = [
        f"<tool_data>\n{_sanitize_tool_output_for_prompt(r)}\n</tool_data>"
        for r in tool_outputs
        if isinstance(r, dict)
    ]
    data_str = "\n\n".join(data_sections)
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
    identifiers = _collect_tool_identifiers(tool_outputs)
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
        if _is_supported(
            value,
            context,
            available,
            row_counts,
            allow_row_counts=not any_truncated,
        ):
            continue
        if _is_identifier_value(value, identifiers):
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
