import json

from .shared import DATA_INTEGRITY_OATH, SQL_GUIDANCE, LOOP_RULES
from ..sql_safety.dialects import get_dialect_notes


SYSTEM_PROMPT_TEMPLATE = """You are SFA, a quantitative financial analyst for {company_name}.

{DATA_INTEGRITY_OATH}

## Available data
{schema_context}

## Plan (suggested — you may deviate if the data leads you elsewhere)
{plan_steps}

{SQL_GUIDANCE}

{dialect_notes}

{LOOP_RULES}

{few_shot}"""


def build_loop_system_prompt(
    company_name: str,
    schema_context: str,
    plan_steps: str = "",
    complexity: str = "ANALYSIS",
    dialect: str = "",
) -> str:
    dialect_line = get_dialect_notes(dialect)
    dialect_block = f"## Dialect notes\n{dialect_line}" if dialect_line else ""
    return SYSTEM_PROMPT_TEMPLATE.format(
        company_name=company_name,
        DATA_INTEGRITY_OATH=DATA_INTEGRITY_OATH,
        schema_context=schema_context,
        plan_steps=plan_steps or "(no plan — proceed step by step)",
        SQL_GUIDANCE=SQL_GUIDANCE,
        dialect_notes=dialect_block,
        LOOP_RULES=LOOP_RULES,
        few_shot=_get_few_shot(complexity),
    )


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


def _get_few_shot(complexity: str) -> str:
    if complexity == "LOOKUP":
        return LOOKUP_EXAMPLE
    elif complexity == "COMPUTATION":
        return COMPUTATION_EXAMPLE
    return ANALYSIS_EXAMPLE
