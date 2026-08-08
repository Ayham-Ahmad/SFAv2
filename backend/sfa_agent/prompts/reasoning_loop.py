import json

from .shared import DATA_INTEGRITY_OATH, SQL_GUIDANCE, LOOP_RULES, PRESENTATION_NOTE
from ..sql_safety.dialects import get_dialect_notes
from ..specialists import get_profile


SYSTEM_PROMPT_TEMPLATE = """You are SFA, a quantitative financial analyst for {company_name}.

{DATA_INTEGRITY_OATH}

{loop_rules}

{PRESENTATION_NOTE}

## Role
{specialist_block}

{SQL_GUIDANCE}

{dialect_notes}

## Available data
{schema_context}

## Available databases
{available_tents}

## Plan (suggested — you may deviate if the data leads you elsewhere)
{plan_steps}

{few_shot}"""


DEEPSEEK_LOOP_RULES = LOOP_RULES + """
## DeepSeek execution discipline (read before calling any tool)
- GO STRAIGHT TO THE TARGET. Your iteration budget is tight — every tool call
  costs tokens and latency. Decide the exact query from the plan and the schema
  (the schema already lists the columns), then run it ONCE. Never send "peek"
  queries like `SELECT ... LIMIT 5` just to discover columns you already know.
  This applies to every question type — trend charts, comparisons, averages,
  lists — the target is reached in the first query, always.
- If you genuinely need a preview before committing to the target query, keep it
  tiny: one small query with a small LIMIT (e.g. 20-50). Then commit.
- The `source_query_index` of make_chart and calculate is the position of a
  tool result in THIS conversation: 0 = first result of the run, 1 = second,
  and so on — EVERY result counts (run_sql, fetch_market_data, calculate, even
  failed ones), in the order they were returned. It MUST point at the exact
  result containing the columns you want. Count the positions from the tool
  outputs you actually received; never assume the index equals the call number.
- To overlay two sources on one chart (e.g. AAPL vs GOOGL), run each source in
  its own tool call, then pass make_chart source_query_indices=[i, j] where i
  and j are the DISTINCT positions of those two results. Each index must point
  at a different result that has the chart's x/y columns — two indices that
  resolve to the same result make the chart fail, not compare.
- One database per run_sql call (one tent_id); a failed query in one tent fails
  the whole call, and every database has its own column names.
- Every time-series query you will chart MUST filter with a WHERE window; when a
  result is capped, re-query with the window (same window for every compared
  source) instead of charting a truncated sample.
- When two series' scales differ by orders of magnitude (AAPL ~$250 vs GOOGL
  ~$3,000 pre-split), index both to 100 at the window start via calculate or
  chart the percentage change — never mix adjusted and unadjusted prices on one
  raw axis.
- Never claim periods do not overlap or that data is out of range unless a
  retrieved result shows it — run one MIN/MAX date query to check instead.
- Read prior tool results before querying again. Never re-run a query you
  already have a result for — reuse it via source_query_index.
- Follow the plan's tent/table choices. Do not switch to a different database
  unless the planned one demonstrably lacks the required data.
- If the first query returns the wrong granularity (e.g. quarterly when you need
  monthly), issue exactly ONE corrective aggregation query at the right
  granularity, note its index, and use THAT for the chart. Do not keep probing.
- Every number in the final answer must be traceable to a run_sql or calculate
  result received in this conversation. Never merge, total, or derive figures
  mentally — call calculate() for that."""


def build_loop_system_prompt(
    company_name: str,
    schema_context: str,
    plan_steps: str = "",
    complexity: str = "ANALYSIS",
    dialect_notes: str = "",
    available_tents: list[int] | None = None,
    provider: str | None = None,
    specialist=None,
) -> str:
    dialect_block = f"## Dialect notes\n{dialect_notes}" if dialect_notes else ""
    if available_tents:
        tents_block = (
            "The only database IDs you may pass as tent_id to run_sql are: "
            f"{', '.join(str(t) for t in available_tents)}. "
            "Never invent or reuse a tent_id that is not listed here."
        )
    else:
        tents_block = "(no databases available — call select_tents to select one)"
    is_deepseek = provider == "deepseek"
    profile = get_profile(specialist)
    specialist_block = (
        f"{profile.label}.\n"
        f"{profile.description}\n"
        f"{profile.prompt_addendum}"
    )
    return SYSTEM_PROMPT_TEMPLATE.format(
        company_name=company_name,
        DATA_INTEGRITY_OATH=DATA_INTEGRITY_OATH,
        specialist_block=specialist_block,
        schema_context=schema_context,
        plan_steps=plan_steps or "(no plan — proceed step by step)",
        SQL_GUIDANCE=SQL_GUIDANCE,
        dialect_notes=dialect_block,
        loop_rules=DEEPSEEK_LOOP_RULES if is_deepseek else LOOP_RULES,
        PRESENTATION_NOTE=PRESENTATION_NOTE,
        available_tents=tents_block,
        few_shot=_get_deepseek_few_shot(complexity, available_tents)
        if is_deepseek
        else _get_few_shot(complexity, available_tents),
    )


def build_dialect_notes(schema_cache: dict | None) -> str:
    """Compose SQL dialect guidance for every distinct dialect in the workspace.

    The model must know whether it is writing SQLite, MySQL, or Postgres SQL so
    its queries survive validation and reach the right driver intact.
    """
    dialects: list[str] = []
    for entry in (schema_cache or {}).values():
        if not isinstance(entry, dict):
            continue
        dialect = entry.get("dialect")
        if dialect and dialect not in dialects:
            dialects.append(dialect)
    notes = [get_dialect_notes(d) for d in dialects]
    notes = [n for n in notes if n]
    return "; ".join(notes)


LOOKUP_EXAMPLE = """
Example — LOOKUP query:

User: What was total revenue last quarter?
Assistant: [calls run_sql(tent_id=1, sql="SELECT revenue FROM quarterly WHERE quarter = '2024Q4'")]
Tool: [returns {"revenue": 15000000}]
Assistant: Total revenue last quarter was $15,000,000."""

COMPUTATION_EXAMPLE = """
Example — COMPUTATION query:

User: What was the gross margin growth rate?
Assistant: [calls run_sql(tent_id=1, sql="SELECT revenue, cost FROM quarterly WHERE quarter IN ('2024Q3','2024Q4')")]
Tool: [returns {"revenue": [15000000, 16000000], "cost": [9000000, 9500000]}]
Assistant: [calls calculate(source_query_index=0, columns=["revenue","cost"], expression="(revenue - cost) / revenue * 100")]
Tool: [returns {"gross_margin": [40.0, 40.625], "growth": 0.625}]
Assistant: Gross margin grew from 40.0% to 40.63%, a 0.63 percentage point increase."""

ANALYSIS_EXAMPLE = """
Example — ANALYSIS query:

User: Analyze our revenue trends across all product lines.
Assistant: [calls run_sql(tent_id=1, sql="SELECT product, quarter, revenue FROM sales ORDER BY quarter")]
Tool: [returns 12 rows with product/quarter/revenue columns]
Assistant: [calls calculate(source_query_index=0, columns=["revenue"], expression="revenue / revenue_prev - 1")]
Tool: [returns growth rates per product per quarter]
Assistant: [calls make_chart(source_query_index=0, chart_type="line", title="Revenue Trends by Product", x_column="quarter", y_column="revenue")]
Tool: [returns chart config]
Assistant: Here is the analysis with supporting data and charts."""


def _get_few_shot(complexity: str, available_tents: list[int] | None = None) -> str:
    example_tent = available_tents[0] if available_tents else 1
    example = f"tent_id={example_tent}"
    if complexity == "LOOKUP":
        return LOOKUP_EXAMPLE.replace("tent_id=1", example)
    elif complexity == "COMPUTATION":
        return COMPUTATION_EXAMPLE.replace("tent_id=1", example)
    return ANALYSIS_EXAMPLE.replace("tent_id=1", example)


DEEPSEEK_ANALYSIS_EXAMPLE = """
Example — ANALYSIS with a wrong-granularity first query (index discipline):

User: Generate a monthly sales trend chart.
Assistant: [calls run_sql(tent_id=1, sql="SELECT year, quarter, revenue FROM financials ORDER BY year, quarter")]
Tool: [returns 100 rows: year/quarter/revenue]   <- this is source_query_index 0
Assistant: The data is quarterly, not monthly — re-query at monthly granularity.
Assistant: [calls run_sql(tent_id=1, sql="SELECT substr(date, 1, 7) AS month, SUM(close) AS total FROM prices GROUP BY substr(date, 1, 7) ORDER BY month")]
Tool: [returns 68 rows: month/total]             <- this is source_query_index 1
Assistant: [calls make_chart(source_query_index=1, chart_type="line", title="Monthly Sales Trend", x_column="month", y_column="total", description="Monthly total over the reported period.")]
Tool: [returns chart config]
Assistant: The monthly trend is now charted from the second query result (index 1), because index 0 holds quarterly data with different columns."""

DEEPSEEK_COMPARISON_EXAMPLE = """
Example — two sources on ONE chart (distinct-index discipline):

User: Compare Apple and Google on a single chart.
Assistant: [calls run_sql(tent_id={tent_a}, sql="SELECT date, close FROM aapl_prices ORDER BY date")]
Tool: [returns 250 rows: date/close]             <- index 0
Assistant: [calls run_sql(tent_id={tent_b}, sql="SELECT date, close FROM googl_prices ORDER BY date")]
Tool: [returns 250 rows: date/close]             <- index 1
Assistant: [calls make_chart(source_query_indices=[0, 1], chart_type="line", title="Apple vs Google — Closing Price", x_column="date", y_column="close", description="Daily closing prices for both stocks on one chart.")]
Tool: [returns chart config with one series per source]
Assistant: Charting both tickers on one line chart; each series comes from a different result (index 0 and index 1), never the same one."""

DEEPSEEK_LOOKUP_EXAMPLE = LOOKUP_EXAMPLE

DEEPSEEK_COMPUTATION_EXAMPLE = """
Example — COMPUTATION after a first exploratory query (index discipline):

User: What is the gross margin growth rate?
Assistant: [calls run_sql(tent_id=1, sql="SELECT revenue, cost FROM quarterly WHERE quarter IN ('2024Q3','2024Q4')")]
Tool: [returns revenue/cost rows]                <- source_query_index 0
Assistant: [calls run_sql(tent_id=1, sql="SELECT SUM(revenue) AS rev, SUM(cost) AS cost FROM quarterly WHERE quarter IN ('2024Q3','2024Q4')")]
Tool: [returns one row: rev/cost]                <- source_query_index 1
Assistant: [calls calculate(source_query_index=1, columns=["rev","cost"], expression="(rev - cost) / rev * 100")]
Tool: [returns gross_margin values]
Assistant: Gross margin for the combined period is reported from the aggregated second query."""


def _get_deepseek_few_shot(complexity: str, available_tents: list[int] | None = None) -> str:
    example_tent = available_tents[0] if available_tents else 1
    example = f"tent_id={example_tent}"
    if complexity == "LOOKUP":
        return DEEPSEEK_LOOKUP_EXAMPLE.replace("tent_id=1", example)
    elif complexity == "COMPUTATION":
        return DEEPSEEK_COMPUTATION_EXAMPLE.replace("tent_id=1", example)
    tent_a = available_tents[0] if available_tents else 1
    tent_b = (
        available_tents[1]
        if available_tents and len(available_tents) > 1
        else tent_a
    )
    return (
        DEEPSEEK_ANALYSIS_EXAMPLE.replace("tent_id=1", example)
        + DEEPSEEK_COMPARISON_EXAMPLE.format(tent_a=tent_a, tent_b=tent_b)
    )
