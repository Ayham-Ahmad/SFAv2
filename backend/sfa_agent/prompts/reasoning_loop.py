import json

from .shared import DATA_INTEGRITY_OATH, SQL_GUIDANCE, LOOP_RULES, PRESENTATION_NOTE
from ..sql_safety.dialects import get_dialect_notes


SYSTEM_PROMPT_TEMPLATE = """You are SFA, a quantitative financial analyst for {company_name}.

{DATA_INTEGRITY_OATH}

## Available data
{schema_context}

## Available databases
{available_tents}

## Plan (suggested — you may deviate if the data leads you elsewhere)
{plan_steps}

{SQL_GUIDANCE}

{dialect_notes}

{LOOP_RULES}

{PRESENTATION_NOTE}

{few_shot}"""


def build_loop_system_prompt(
    company_name: str,
    schema_context: str,
    plan_steps: str = "",
    complexity: str = "ANALYSIS",
    dialect_notes: str = "",
    available_tents: list[int] | None = None,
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
    return SYSTEM_PROMPT_TEMPLATE.format(
        company_name=company_name,
        DATA_INTEGRITY_OATH=DATA_INTEGRITY_OATH,
        schema_context=schema_context,
        plan_steps=plan_steps or "(no plan — proceed step by step)",
        SQL_GUIDANCE=SQL_GUIDANCE,
        dialect_notes=dialect_block,
        LOOP_RULES=LOOP_RULES,
        PRESENTATION_NOTE=PRESENTATION_NOTE,
        available_tents=tents_block,
        few_shot=_get_few_shot(complexity, available_tents),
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
