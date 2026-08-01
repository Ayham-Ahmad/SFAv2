from ..llm_client import LLMClient
from ..contracts import Plan, Complexity
from .base import run_structured

PLANNER_PROMPT = (
    "You are a planning agent for a financial analysis system. Given the user's "
    "query and the available schema, create a short step-by-step plan (max 5 steps) "
    "for the reasoning loop to follow. Each step should specify one of the available "
    "tools (run_sql, calculate, make_chart, search_knowledge, run_mongo, select_tables, "
    "select_tents) and what it aims to achieve. Start with data retrieval, then analyze, "
    "then present. If the schema may not cover the query, include select_tables or "
    "select_tents as an early step."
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
