import asyncio

from pydantic import BaseModel, ConfigDict

from ..llm_client import LLMClient
from .base import run_structured

QUERY_TIMEOUT = 60

LOOKUP_PROMPT = (
    "You are a SQL generator for a financial analysis system. "
    "Given a user's lookup query and the schema, generate a single SQL query "
    "that answers it. Rules:\n"
    "- Use only SELECT statements.\n"
    "- Always include a LIMIT clause (max 500 rows).\n"
    "- Use aggregate functions (SUM, AVG, COUNT, MAX, MIN) when appropriate.\n"
    "- Return only the SQL query and the database tent_id."
)


class LookupQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tent_id: int
    sql: str


async def run_lookup(
    client: LLMClient,
    query: str,
    schema_context: str,
    data_mining,
    tent_ids: list[int] | None = None,
    tier=None,
) -> str:
    tent_hint = f"\n\nAvailable database IDs: {tent_ids}" if tent_ids else ""
    result = await run_structured(
        client,
        tier=tier,
        system_prompt=LOOKUP_PROMPT,
        user_content=(
            f"Query: {query}\n\n"
            f"Schema:\n{schema_context}"
            f"{tent_hint}"
        ),
        output_model=LookupQuery,
    )

    if result is None:
        return "I could not generate a query for your request."

    if tent_ids and result.tent_id not in tent_ids:
        return f"The selected database (ID {result.tent_id}) is not available. Available IDs: {tent_ids}"

    try:
        df = await asyncio.wait_for(
            data_mining.execute_sql(result.tent_id, result.sql),
            timeout=QUERY_TIMEOUT,
        )
    except asyncio.TimeoutError:
        return "The database query timed out. Please try a simpler query or check the database connection."
    except Exception as e:
        return f"The database query failed: {e}"

    if df.empty:
        return "No data found for your query."

    rows_str = df.to_string(index=False)
    answer = f"Here are the results:\n\n{rows_str}"
    return answer[:2000]
