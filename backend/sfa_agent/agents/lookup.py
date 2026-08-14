import asyncio
import json
import logging
from dataclasses import dataclass

import pandas as pd
from pydantic import BaseModel, ConfigDict

from ..llm_client import LLMClient
from ..sql_safety.validator import validate_and_fix, SQLRejected
from ..tools.mongo import execute_mongo
from .base import run_structured

logger = logging.getLogger("sfa.lookup")

QUERY_TIMEOUT = 60

LOOKUP_PROMPT = (
    "You are a data query generator for a financial analysis system. "
    "Given a user's lookup query and the schema, generate a single query that "
    "answers it. The schema marks each table's database type as 'db_type: <type>'.\n"
    "Rules:\n"
    "- For a SQL database (db_type: sqlite / mysql / postgres): fill 'sql' with a "
    "single SELECT query that answers the question. Use only SELECT statements, "
    "always include a LIMIT clause (max 500 rows), and use aggregates (SUM, AVG, "
    "COUNT, MAX, MIN) when appropriate.\n"
    "- For a MongoDB database (db_type: mongodb): MongoDB does not speak SQL, so leave "
    "'sql' empty and instead fill 'collection' (a collection name from the "
    "schema), 'operation' ('find' returns matching documents, 'count' returns "
    "the total), an optional 'filter_json' (a JSON object string, e.g. "
    "'{\"year\": 2024}'), and an optional 'limit'.\n"
    "- Always return the database tent_id with the query.\n"
    "- Answer with this ONE query — use aggregates in a single SELECT so no "
    "follow-up query is needed. Never plan a second, exploratory query."
)


@dataclass
class LookupAnswer:
    """Answer text plus the retrieved data, so the caller can run the
    deterministic numeric check instead of trusting `verified=True` blindly."""

    answer: str
    tool_output: dict | None = None


class LookupQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tent_id: int
    sql: str | None = None
    collection: str | None = None
    operation: str = "find"
    filter_json: str | None = None
    limit: int | None = None


async def _emit(event_bus, event: str, data: dict) -> None:
    if event_bus is None:
        return
    try:
        await event_bus.publish(event, data)
    except Exception:
        logger.warning("lookup.emit | event=%s | err=emit failed", event, exc_info=True)


async def run_lookup(
    client: LLMClient,
    query: str,
    schema_context: str,
    data_mining,
    tent_ids: list[int] | None = None,
    tier=None,
    schema_cache: dict[int, dict] | None = None,
    allowed_tables: dict[int, list[str]] | None = None,
    event_bus=None,
) -> str:
    if schema_cache is None:
        schema_cache = {}
    if allowed_tables is None:
        allowed_tables = {}

    tent_hint = ""
    if tent_ids:
        parts = []
        for tid in tent_ids:
            tent_schema = schema_cache.get(tid, {})
            db_type = tent_schema.get("db_type") if isinstance(tent_schema, dict) else None
            parts.append(f"{tid} ({db_type})" if db_type else str(tid))
        tent_hint = f"\n\nAvailable database IDs: {', '.join(parts)}"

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
        return LookupAnswer("I could not generate a query for your request.")

    # Hard tenant isolation: only ever query a database this run actually
    # selected (schema_cache here is the company-scoped filtered schema). The
    # check is unconditional so a hallucinated cross-company tent_id cannot
    # reach the DB seam even when the tents stage returned nothing.
    if result.tent_id not in schema_cache:
        available = sorted(schema_cache) or (sorted(tent_ids) if tent_ids else [])
        return LookupAnswer(
            f"The selected database (ID {result.tent_id}) is not available. "
            f"Available IDs: {available}"
        )

    tent_schema = schema_cache.get(result.tent_id, {})
    if isinstance(tent_schema, dict) and tent_schema.get("db_type") == "mongodb":
        return await _run_mongo_lookup(result, data_mining, event_bus)

    dialect = "sqlite"
    if isinstance(tent_schema, dict):
        dialect = tent_schema.get("dialect", "sqlite")

    try:
        validated = validate_and_fix(
            result.sql,
            dialect=dialect,
            schema=tent_schema,
            allowed_tables=allowed_tables.get(result.tent_id),
        )
        executed_sql = validated.executed_sql
    except SQLRejected as e:
        return LookupAnswer(f"The generated query was rejected: {e.reason}")

    await _emit(event_bus, "tool_call", {
        "tool": "run_sql",
        "friendly": "Querying database",
        "detail": {"queries": [{"tent_id": result.tent_id, "sql": executed_sql}]},
    })

    try:
        df = await asyncio.wait_for(
            data_mining.execute_sql(result.tent_id, executed_sql),
            timeout=QUERY_TIMEOUT,
        )
    except asyncio.TimeoutError:
        await _emit(event_bus, "tool_result", {"tool": "run_sql", "error": "query timed out"})
        return LookupAnswer("The database query timed out. Please try a simpler query or check the database connection.")
    except Exception as e:
        await _emit(event_bus, "tool_result", {"tool": "run_sql", "error": str(e)})
        return LookupAnswer(f"The database query failed: {e}")

    await _emit(event_bus, "tool_result", {
        "tool": "run_sql",
        "row_count": len(df),
        "columns": [str(c) for c in df.columns],
    })

    if df.empty:
        return LookupAnswer("No data found for your query.")

    rows_str = df.head(20).to_string(index=False)
    answer = f"Here are the results:\n\n{rows_str}"
    return LookupAnswer(
        answer=answer[:2000],
        tool_output={
            "tool": "run_sql",
            "content": rows_str,
            "data": df.head(20).to_dict(orient="records"),
            "row_count": len(df),
            "truncated": len(df) > 20,
            "columns": [str(c) for c in df.columns],
        },
    )


async def _run_mongo_lookup(result: LookupQuery, data_mining, event_bus=None) -> LookupAnswer:
    """Execute a generated Mongo query through the Mongo code path.

    MongoDB does not speak SQL, so a lookup targeting a MongoDB tent is
    auto-dispatched here instead of being refused.
    """
    if not result.collection:
        return LookupAnswer("The generated query did not specify a MongoDB collection to query.")

    db_filter: dict = {}
    if result.filter_json:
        try:
            parsed_filter = json.loads(result.filter_json)
        except (ValueError, TypeError):
            return LookupAnswer("The generated query had an invalid filter (filter_json must be a JSON object string).")
        if not isinstance(parsed_filter, dict):
            return LookupAnswer("The generated query had an invalid filter (filter_json must be a JSON object string).")
        db_filter = parsed_filter

    query = {
        "tent_id": result.tent_id,
        "collection": result.collection,
        "operation": result.operation,
        "filter": db_filter,
    }
    if result.limit:
        query["limit"] = result.limit

    await _emit(event_bus, "tool_call", {
        "tool": "run_sql",
        "friendly": "Querying database",
        "detail": {"queries": [query]},
    })

    try:
        results = await asyncio.wait_for(
            execute_mongo(data_mining, [query]),
            timeout=QUERY_TIMEOUT,
        )
    except asyncio.TimeoutError:
        await _emit(event_bus, "tool_result", {"tool": "run_sql", "error": "query timed out"})
        return LookupAnswer("The MongoDB query timed out. Please try a simpler query or check the database connection.")
    except Exception as e:
        await _emit(event_bus, "tool_result", {"tool": "run_sql", "error": str(e)})
        return LookupAnswer(f"The MongoDB query failed: {e}")

    r = results[0]
    if "error" in r:
        await _emit(event_bus, "tool_result", {"tool": "run_sql", "error": r["error"]})
        return LookupAnswer(f"The MongoDB query failed: {r['error']}")

    rows = r["data"]
    await _emit(event_bus, "tool_result", {
        "tool": "run_sql",
        "row_count": r.get("row_count") if r.get("row_count") is not None else len(rows),
        "columns": r.get("columns") or [],
    })

    if not rows:
        return LookupAnswer("No data found for your query.")

    df = pd.DataFrame(rows, columns=r["columns"])
    rows_str = df.to_string(index=False)
    answer = f"Here are the results:\n\n{rows_str}"
    return LookupAnswer(
        answer=answer[:2000],
        tool_output={
            "tool": "run_sql",
            "content": rows_str,
            "data": rows[:20],
            "row_count": r["row_count"],
            "truncated": r["truncated"],
            "columns": r["columns"],
        },
    )

