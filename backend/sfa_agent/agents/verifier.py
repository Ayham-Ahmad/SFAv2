import bisect
import logging
import re
import math

from ..llm_client import LLMClient
from ..contracts import AdjudicationResult, VerifierResult, VerifierVerdict, Complexity
from .base import run_structured
from ..metrics import metrics

from api.config import settings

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
    "Output your verdict as JSON with exactly two fields: `verified` (boolean) "
    "and `issues` (a list of concise issue strings; empty when verified)."
)

ADJUDICATION_PROMPT = """You are the final authority on whether numbers an automatic checker flagged are genuinely unsupported by the retrieved data. You review the ACTUAL data rows — including date and label strings — before deciding.

The automatic checker is deliberately strict and flags many numbers that ARE legitimate. Accept a flagged claim as supported whenever the number can be derived from the retrieved data, including:

- a year or month that appears inside date values (e.g. "2014" is supported when rows contain "2014-01" or "2014-12");
- a count that matches the number of rows retrieved or is derivable from the visible row values (e.g. "8 months" when the first 8 rows are zero);
- a value that is a plausible rounding or scaling of a numeric cell (e.g. "~1.9 million" for 1,902,345);
- numbers quoted from SQL, code, or function calls (e.g. "substr(date, 1, 7)");
- identifiers or labels stored as strings (e.g. ticker symbols).

Only report a claim as genuinely unsupported when you are confident the number cannot be derived from ANY value in the retrieved data. Be strict about invented figures, but never reject a number the data supports.

Output the remaining unsupported claims verbatim. An empty list means every flagged number is fine."""


def _sanitize_tool_output_for_adjudication(entry: dict) -> str:
    """Render a tool result for the adjudication agent.

    Unlike ``_sanitize_tool_output_for_prompt``, bounded string cells (dates,
    labels, identifiers) ARE included: the adjudicator must see month strings
    like "2014-01" to judge that a claimed year is supported. Long free-text
    cells are still excluded (prompt-injection surface).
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
        safe_rows = []
        for row in data[:50]:
            if isinstance(row, dict):
                cells = {}
                for k, v in row.items():
                    if isinstance(v, (int, float)):
                        cells[k] = v
                    elif isinstance(v, str) and 1 <= len(v.strip()) <= 24:
                        cells[k] = v
                if cells:
                    safe_rows.append(str(cells))
        if safe_rows:
            parts.append("rows (safe cells only):")
            parts.extend(safe_rows)
    return "\n".join(parts)


def _build_adjudication_context(tool_outputs: list[dict], charts: list[dict] | None = None) -> str:
    """Build the data section shown to the adjudication agent (and the LLM
    verifier pass), including safe string cells (dates/labels) so claimed years
    and derived counts can be judged against the actual values."""
    sections = [
        f"<tool_data>\n{_sanitize_tool_output_for_adjudication(r)}\n</tool_data>"
        for r in tool_outputs
        if isinstance(r, dict)
    ]
    data_str = "\n\n".join(sections)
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


def _is_date_fragment(text: str, start: int, end: int) -> bool:
    """True when the number is part of an ISO-like date such as "2024-12-31".

    A number is a date fragment when it is directly joined to another digit by
    a date separator ("-", "/", ":") — including en/em-dashes, so year ranges
    like "1996–2020" are not misread as claim values. Genuine negatives (e.g.
    "-31" preceded by whitespace) are left untouched.
    """
    before = text[start - 1] if start > 0 else ""
    after = text[end] if end < len(text) else ""
    next_after = text[end + 1] if end + 1 < len(text) else ""
    prev_before = text[start - 2] if start > 1 else ""

    if before.isdigit():
        return True
    if after.isdigit():
        return True
    if before in "-/–—:" and prev_before.isdigit():
        return True
    if after in "-/–—:" and next_after.isdigit():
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


_REFERENCE_WORD_RE = re.compile(
    r"\b(?:tent|tents|query|queries|index|indices|source_query_index|"
    r"figure|fig|step|phase|id|ids|table|tables|column|columns|row|rows|"
    r"chart)\b\s*[:(]?\s*$",
    re.IGNORECASE,
)


def _is_reference_identifier(text: str, start: int) -> bool:
    """True when the integer is a reference to a tent/query/index/figure/step
    ("tent 8", "Query 0", "index 2", "Figure 3", "Step 1") rather than a data
    claim value. Model answers routinely cite the identifiers of the sources
    they used; flagging them only triggers a rebuttal that leaks into the
    shipped answer."""
    if start < 2:
        return False
    prefix = text[max(0, start - 30):start]
    return _REFERENCE_WORD_RE.search(prefix) is not None


_MONTH_NAME_RE = re.compile(
    r"(?i)\b(jan|january|feb|february|mar|march|apr|april|may|jun|june|jul|july|"
    r"aug|august|sep|sept|september|oct|october|nov|november|dec|december)\b"
)


def _is_ordinal_list_marker(text: str, start: int, end: int) -> bool:
    """True when the number is an ordered-list/heading marker ("1. The most
    crucial") or an ordinal adjective ("2nd largest") rather than a claim
    value.

    NUMBER_PATTERN greedily consumes the trailing dot, so the marker form is
    matched either as "1" + "." or "1." outright. It requires a bare integer
    that opens its line (optionally behind markdown heading/bullet/table
    syntax), so "5.88%." and mid-sentence integers like "There were 3." are
    never misread as markers.
    """
    raw = text[start:end]
    if not re.fullmatch(r"-?\d+\.?", raw):
        return False
    after = text[end : end + 3].lstrip()
    if after[:2].lower() in ("st", "nd", "rd", "th"):
        return True
    if not (raw.endswith(".") or after.startswith(".")):
        return False
    line_start = text.rfind("\n", 0, start)
    prefix = text[line_start + 1 : start]
    return re.fullmatch(r"[\s#>*|\-]*", prefix) is not None


def _is_month_day(text: str, start: int, end: int) -> bool:
    """True when the number is a day-of-month ("as of Sept 30, 2023")."""
    before = text[max(0, start - 12) : start].rstrip()
    m = re.search(r"([A-Za-z]+)\s*$", before)
    return bool(m and _MONTH_NAME_RE.fullmatch(m.group(1)))


def _extract_numbers(text: str) -> list[tuple[float, str, int, int]]:
    """Extract every number-like token from text with its surrounding context.

    Returns ``(value, context, start, end)`` tuples where ``start``/``end``
    are the value's absolute offsets within ``text``. Numbers embedded in
    identifiers ("Bit20"), fragments of ISO-like dates ("2024-12-31"), numbers
    inside hyphenated compound words ("42-coin", "project-42"), rank
    descriptors ("top 15"), ordered-list markers ("1. ..."), ordinals
    ("2nd largest"), and days-of-month ("Sept 30") are skipped — they are not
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
        if _is_ordinal_list_marker(text, start, end):
            continue
        context = text[max(0, start - 40):end + 20].strip()
        cleaned = raw.replace("$", "").replace(",", "").replace("%", "")
        try:
            value = float(cleaned)
        except ValueError:
            continue
        if _is_month_day(text, start, end) and 1 <= value <= 31:
            continue
        if value.is_integer() and _is_reference_identifier(text, start):
            continue
        results.append((value, context, start, end))
    return results


def _collect_tool_numbers(tool_outputs: list[dict]) -> list[float]:
    """Collect every numeric value from tool outputs."""
    values = []
    for entry in tool_outputs:
        if not isinstance(entry, dict):
            continue
        content = entry.get("content", "")
        if isinstance(content, str):
            for v, *_ in _extract_numbers(content):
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


def _is_year_column(key) -> bool:
    return isinstance(key, str) and "year" in key.lower()


def _row_years(row: dict) -> set[int]:
    """Years a data row is labeled with.

    A row belongs to a year when it carries a numeric year column (1900-2100)
    or a short string cell that starts with a 4-digit year ("2024-03-31",
    "2024Q1", "FY2024").
    """
    years: set[int] = set()
    for k, v in row.items():
        if isinstance(v, (int, float)):
            if 1900 <= v <= 2100:
                years.add(int(v))
        elif isinstance(v, str):
            m = re.match(r"\s*(?P<y>(?:19|20)\d{2})(?:[^\d]|$)", v)
            if m:
                years.add(int(m.group("y")))
    return years


def _collect_year_anchored_values(tool_outputs: list[dict]) -> dict[int, list[float]]:
    """Map every year label in the retrieved rows to the year's candidate values.

    For each year-labeled row the candidate set holds its raw numeric cells
    plus the mean of each non-year numeric column across that year's rows. The
    column means cover year-aggregate answers (e.g. a 13.17% average operating
    margin for 2022) that never appear as a single raw cell; the raw cells
    cover row-level answers. Only data that is actually year-labeled is used,
    so claims are never bound to years the retrieved data does not carry.
    """
    anchored: dict[int, list[float]] = {}
    rows_by_year: dict[int, list[dict]] = {}
    for entry in tool_outputs:
        if not isinstance(entry, dict):
            continue
        data = entry.get("data", [])
        if not isinstance(data, list):
            continue
        for row in data:
            if not isinstance(row, dict):
                continue
            years = _row_years(row)
            if not years:
                continue
            numeric = [float(v) for v in row.values() if isinstance(v, (int, float))]
            for y in years:
                anchored.setdefault(y, []).extend(numeric)
                rows_by_year.setdefault(y, []).append(row)
    for y, rows in rows_by_year.items():
        col_values: dict[str, list[float]] = {}
        for row in rows:
            for k, v in row.items():
                if _is_year_column(k) or not isinstance(v, (int, float)):
                    continue
                col_values.setdefault(k, []).append(float(v))
        for values in col_values.values():
            anchored.setdefault(y, []).append(sum(values) / len(values))
    return anchored


def _collect_year_labeled_values(tool_outputs: list[dict]) -> set[float]:
    """Raw values from tool results that carry year labels.

    Only data rows labeled with a year can bind a claimed value to a year.
    Values whose source rows carry no year label (e.g. a ``calculate`` output
    that computes a headline figure) tell us nothing about which year the
    value belongs to, so year-anchor binding must not be applied to them.
    """
    labeled: set[float] = set()
    for entry in tool_outputs:
        if not isinstance(entry, dict):
            continue
        data = entry.get("data", [])
        if not isinstance(data, list):
            continue
        if not any(isinstance(row, dict) and _row_years(row) for row in data):
            continue
        for row in data:
            if not isinstance(row, dict):
                continue
            for v in row.values():
                if isinstance(v, (int, float)):
                    labeled.add(float(v))
    return labeled


_RATIO_SIGNAL_RE = re.compile(
    r"[%×]|\b(?:times|ratio|share|portion|multiple)\b|\d+x\b", re.I
)


def _has_ratio_signal(context: str) -> bool:
    return _RATIO_SIGNAL_RE.search(context) is not None


def _is_ratio_derivable(candidate: float, available: list[float]) -> bool:
    """True when the claimed value is a ratio of two available values.

    Covers part-to-whole percentages ("91.8% of queries" -> a/(a+b) where the
    numerator/denominator appear as counts in the data) and multipliers ("grew
    3.6x" -> a/b). Only invoked when the claim context signals a ratio or
    percentage, so bare integers are never excused by a coincidental quotient.
    """
    pool = [a for a in available[:300] if a != 0]
    if len(pool) < 2:
        return False
    for i, a in enumerate(pool):
        for b in pool[i + 1:]:
            if math.isclose(candidate, a / b, rel_tol=0.02):
                return True
            if math.isclose(candidate, b / a, rel_tol=0.02):
                return True
            if math.isclose(candidate, a / (a + b), rel_tol=0.02):
                return True
            if math.isclose(candidate, b / (a + b), rel_tol=0.02):
                return True
    return False


def _extract_claim_year(context: str, value_start: int, value_end: int) -> int | None:
    """The single year a claimed value is bound to, if unambiguous.

    A claim binds to the nearest year that precedes it with no more than 30
    characters of prose in between ("the 2025 operating margin was 5.88%" ->
    2025). Two shapes are NOT bound: a batched list of numbers under a
    collective header ("the margins were 11.69, 5.77, ..."), where a comma
    directly follows the value and the year mapping is ambiguous, and claims
    whose nearest preceding year is farther away. Unbound claims are only
    checked globally.
    """
    window_start = max(0, value_start - 40)
    after = context[value_end - window_start: value_end - window_start + 20]
    if re.match(r"\s*%\s*,?\s*\d", after) or re.match(r"\s*,\s*\d", after):
        return None
    best: tuple[int, int] | None = None
    for m in re.finditer(r"(?<!\d)(?:19|20)\d{2}(?!\d)", context):
        year_end_abs = window_start + m.end()
        if year_end_abs > value_start:
            continue
        distance = value_start - year_end_abs
        if distance <= 30 and (best is None or distance < best[0]):
            best = (distance, int(m.group(0)))
    return best[1] if best else None


def _matches_year_anchor(
    value: float,
    context: str,
    candidates: list[float],
) -> bool:
    return any(
        math.isclose(candidate, a, rel_tol=rel_tol)
        for candidate, rel_tol in _normalize_claimed_value(value, context)
        for a in candidates
    )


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
    previously_flagged: set[float] | None = None,
) -> list[str]:
    """Cross-check every number in the answer against tool results.

    Returns a list of issue strings (empty = clean).

    ``previously_flagged`` is the set of values this gate already flagged on an
    earlier loop pass. Re-flagging the same value after the model has rebutted
    it is a no-op that only re-triggers the same HumanMessage feedback
    (rebuttal ping-pong); previously flagged values are skipped so a pass that
    introduces no NEW flags counts as clean.

    When any tool result was truncated (rows > ROW_LIMIT), a missing number is
    NOT proof of hallucination — the covering rows may simply not have been
    retrieved — so "unsupported" issues are suppressed for that run. Issues are
    capped to avoid flooding the model with every unmatched number.
    """
    claimed = _extract_numbers(answer_text)
    available = _collect_tool_numbers(tool_outputs)
    identifiers = _collect_tool_identifiers(tool_outputs)
    row_counts = _collect_row_counts(tool_outputs)
    year_anchored = _collect_year_anchored_values(tool_outputs)
    year_labeled_values = _collect_year_labeled_values(tool_outputs)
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

    skip_values = previously_flagged or set()
    issues = []
    for value, context, value_start, value_end in claimed:
        if value in skip_values:
            continue
        supported = _is_supported(
            value,
            context,
            available,
            row_counts,
            allow_row_counts=not any_truncated,
        )
        if not supported:
            if _is_identifier_value(value, identifiers):
                continue
            if any_truncated:
                continue
            # Percentages and multipliers are frequently derived from counts
            # that never appear as a single raw cell ("91.8% of queries" =
            # a/(a+b), "grew 3.6x" = a/b). Only ratio-signaled claims get this
            # escape, so a bare integer is still checked strictly.
            if _has_ratio_signal(context) and any(
                _is_ratio_derivable(candidate, available)
                for candidate, _ in _normalize_claimed_value(value, context)
            ):
                continue
            issues.append(
                f"Answer states '{context}' (={value}) but no tool result supports this value."
            )
            continue
        # The value exists in the data, but is it bound to the right year?
        # A margin of 13.17 retrieved for 2022 is still wrong when the answer
        # attributes it to 2019 (the Q4/Q5 misalignment failure mode).
        if any_truncated or not year_anchored:
            continue
        # The claimed value itself is a year (a range endpoint or coverage
        # descriptor like "1996–2020"): binding it to a nearby year is
        # meaningless and only produces false positives. The global value
        # check above still applies.
        if value.is_integer() and 1900 <= int(value) <= 2100:
            continue
        # The matching value comes from a result without year labels (e.g. a
        # `calculate` output): nothing in the data ties it to a specific year,
        # so binding it to the year named in the claim is speculative and only
        # produces false positives.
        if value not in year_labeled_values:
            continue
        claim_year = _extract_claim_year(context, value_start, value_end)
        if claim_year is None:
            continue
        this_year = year_anchored.get(claim_year, [])
        other_year = [
            vals for y, vals in year_anchored.items() if y != claim_year
        ]
        if _matches_year_anchor(value, context, this_year):
            continue
        if any(_matches_year_anchor(value, context, vals) for vals in other_year):
            issues.append(
                f"Answer states '{context}' (={value}) but the tool results for "
                f"{claim_year} do not support this value."
            )

    if not tool_outputs:
        issues.append("Answer was produced with zero successful data retrievals.")

    return issues[:5]


async def adjudicate_claims(
    client: LLMClient,
    query: str,
    proposed_answer: str,
    tool_outputs: list[dict],
    flagged: list[str],
) -> list[str]:
    """Narrow deterministically-flagged numbers to those a strict LLM — given
    the actual data, including date/label strings — considers genuinely
    unsupported.

    The deterministic check is deliberately strict and flags legitimate numbers
    (years inside date values, SQL literals, derived row counts). This agent
    dismisses those false positives; only claims it confirms as unsupported are
    kept. Falls back to the full flag list when the call fails or no client is
    available (conservative — never silently drops a real hallucination).
    """
    if not flagged:
        return []
    if client is None:
        return flagged
    data_str = _build_adjudication_context(tool_outputs)
    result = await run_structured(
        client,
        system_prompt=ADJUDICATION_PROMPT,
        user_content=(
            f"User query: {query}\n\n"
            f"Retrieved data:\n{data_str}\n\n"
            f"Proposed answer:\n{proposed_answer}\n\n"
            "Automatically flagged claims:\n"
            + "\n".join(f"- {f}" for f in flagged)
        ),
        output_model=AdjudicationResult,
        reasoning_effort="high",
        max_tokens=settings.STRUCTURED_MAX_TOKENS,
    )
    if result is None:
        return flagged
    return result.unsupported


async def run_verifier(
    client: LLMClient,
    query: str,
    proposed_answer: str,
    tool_outputs: list[dict],
    complexity: Complexity,
    charts: list[dict] | None = None,
) -> VerifierResult:
    deterministic_issues = _deterministic_numeric_check(proposed_answer, tool_outputs)

    # Chart answers are grounded in the data used to build the chart, and the
    # deterministic check already found nothing to flag — another LLM pass only
    # re-reads the same numbers and burns tokens. Skip it entirely.
    if charts and not deterministic_issues:
        return VerifierResult(
            verified=True,
            issues=[],
            corrected_answer="",
        )

    if complexity == Complexity.LOOKUP:
        verified = len(deterministic_issues) == 0
        if not verified:
            metrics.inc("pipeline_verifier_failed")
        return VerifierResult(
            verified=verified,
            issues=deterministic_issues,
            corrected_answer="",
        )

    # The deterministic check is deliberately strict (it must not miss a real
    # hallucination). A strict LLM reviews each flagged number against the
    # actual data — including date/label strings — and dismisses false
    # positives like a claimed year that appears inside a date value.
    narrowed_issues = await adjudicate_claims(
        client, query, proposed_answer, tool_outputs, deterministic_issues
    )

    # The LLM verifier pass sees the same rich context as the adjudicator
    # (including date/label strings), so legitimate years and labels are not
    # reported as hallucinations; its remaining job is trend direction and
    # unsupported claims.
    data_str = _build_adjudication_context(tool_outputs, charts)

    llm_result = await run_structured(
        client,
        system_prompt=VERIFIER_PROMPT,
        user_content=(
            f"User query: {query}\n\n"
            f"Retrieved data:\n{data_str}\n\n"
            f"Proposed answer:\n{proposed_answer}\n\n"
            "Is this answer verified?"
        ),
        output_model=VerifierVerdict,
        reasoning_effort="medium",
        max_tokens=settings.VERIFIER_MAX_TOKENS,
    )

    if llm_result is not None:
        all_issues = narrowed_issues + llm_result.issues
        verified = llm_result.verified and len(narrowed_issues) == 0
        if not verified:
            metrics.inc("pipeline_verifier_failed")
        return VerifierResult(
            verified=verified,
            issues=all_issues,
            corrected_answer="",
        )

    logger.warning("verifier.llm_failed | using deterministic check only — verified=%s", len(narrowed_issues) == 0)
    verified = len(narrowed_issues) == 0
    if not verified:
        metrics.inc("pipeline_verifier_failed")
    return VerifierResult(
        verified=verified,
        issues=narrowed_issues,
        corrected_answer="",
    )
