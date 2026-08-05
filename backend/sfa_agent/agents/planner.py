from ..llm_client import LLMClient
from ..contracts import Plan, Complexity
from .base import run_structured

PLANNER_PROMPT = (
    "You are a planning agent for a financial analysis system. Given the user's "
    "query and the available schema, create a short step-by-step plan (max 5 steps) "
    "for the reasoning loop to follow. Each step must use exactly one of the tools "
    "run_sql, calculate, make_chart, search_knowledge and state what it aims to "
    "achieve. Start with data retrieval, then analyze, then present. The reasoning "
    "loop can widen the schema itself if the query is not covered, so do not "
    "propose selection steps.\n"
    "The reasoning loop runs under a strict iteration and token budget, so:\n"
    "- Write each step so it is executable in ONE tool call. Never include "
    "exploratory or 'preview' steps (e.g. `SELECT * LIMIT 5` to inspect columns) "
    "— the schema already shows the columns.\n"
    "- The FIRST run_sql must already target the shape the user asked for: "
    "aggregate by the exact time period (month / quarter / year), the category, "
    "or the grouping the user requested, and return the exact columns the chart "
    "or calculation will need. A wrong first query wastes the loop's budget. "
    "This applies to every kind of query — trends, comparisons, averages, "
    "rankings, lists — not just time-series.\n"
    "- Keep the plan minimal: one retrieval step unless the query genuinely needs "
    "more, then the calculation/chart steps that consume that result."
)


async def run_planner(
    client: LLMClient,
    query: str,
    complexity: Complexity,
    schema_context: str,
) -> Plan | None:
    if complexity not in (Complexity.COMPUTATION, Complexity.ANALYSIS):
        return None

    result = await run_structured(
        client,
        system_prompt=PLANNER_PROMPT,
        user_content=(
            f"Query: {query}\n"
            f"Complexity: {complexity.value}\n"
            f"Schema:\n{schema_context}"
        ),
        output_model=Plan,
    )
    return result
