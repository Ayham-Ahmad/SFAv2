import asyncio
import json
import pandas as pd
from ..data_mining_seam import DataMiningClient
from ..sql_safety.validator import validate_and_fix, SQLRejected
from .numeric import summarize_numeric
from .mongo import execute_mongo

ROW_LIMIT = 100
QUERY_TIMEOUT = 60

async def execute_retrieval(
    data_mining: DataMiningClient,
    queries: list[dict],
    schema_cache: dict[int, dict] | None = None,
    allowed_tables: dict[int, list[str]] | None = None,
    query_timeout: float = QUERY_TIMEOUT,
) -> list[dict]:
    if schema_cache is None:
        schema_cache = {}
    if allowed_tables is None:
        allowed_tables = {}

    async def run_one(i: int, q: dict) -> dict:
        tent_id = q["tent_id"]
        raw_sql = q["sql"]
        # Hard tenant isolation: schema_cache only ever holds THIS company's
        # connected+active tents (built per-company in chat.py). Any tent_id
        # outside it is another company's database, so reject unconditionally —
        # whatever the agent emitted — before anything reaches the DB seam.
        if tent_id not in schema_cache:
            valid = sorted(schema_cache)
            return {
                "query_index": i,
                "error": (
                    f"Query rejected: tent {tent_id} is not one of this company's "
                    f"connected databases. Available database IDs: {valid}. "
                    "Re-run run_sql with one of these tent_ids."
                ),
                "fixes_applied": [],
            }
        # Bound the query to the tents the pipeline actually selected. Without
        # this gate a hallucinated tent_id (e.g. 1 instead of the real 4) sails
        # through the allowlist lookup — allowed_tables.get() returns None for
        # an unselected tent, which means "no restriction" — and only dies at
        # the DB ownership check with a confusing error. Reject it here with
        # the valid IDs listed so the model can self-correct.
        if allowed_tables and tent_id not in allowed_tables:
            valid = sorted(allowed_tables)
            return {
                "query_index": i,
                "error": (
                    f"Query rejected: tent {tent_id} is not one of the selected "
                    f"databases. Available database IDs: {valid}. "
                    "Re-run run_sql with one of these tent_ids (or call "
                    "select_tents to select a different database)."
                ),
                "fixes_applied": [],
            }
        dialect = _resolve_dialect(tent_id, schema_cache)
        table_allowlist = allowed_tables.get(tent_id)
        tent_schema = schema_cache.get(tent_id, {})

        if isinstance(tent_schema, dict) and tent_schema.get("db_type") == "mongodb":
            # MongoDB does not speak SQL, so the "sql" field carries a JSON
            # Mongo query instead. Auto-dispatch to the Mongo execution path —
            # run_sql is the single data-access tool regardless of DB type.
            mongo_query = _parse_mongo_query(i, tent_id, raw_sql)
            if "error" in mongo_query:
                return {
                    "query_index": i,
                    "error": mongo_query["error"],
                    "fixes_applied": [],
                }
            mongo_results = await execute_mongo(
                data_mining, [mongo_query["query"]], query_timeout=query_timeout
            )
            result = mongo_results[0]
            result["query_index"] = i
            return result

        try:
            validated = validate_and_fix(
                raw_sql,
                dialect=dialect,
                schema=tent_schema,
                allowed_tables=table_allowlist,
            )
            executed = validated.executed_sql
        except SQLRejected as e:
            return {
                "query_index": i,
                "error": f"Query rejected: {e.reason}",
                "fixes_applied": [],
            }

        try:
            # Ask for ONE extra row beyond the preview cap: the manager truncates
            # results to row_limit before returning, so with the default cap
            # `len(df)` could never exceed ROW_LIMIT and `truncated` below would
            # always be False — silently killing the make_chart full-data
            # re-fetch. With row_limit=ROW_LIMIT+1 a dataset holding more than
            # the preview cap returns 101 rows, so truncation is detectable.
            df: pd.DataFrame = await asyncio.wait_for(
                data_mining.execute_sql(tent_id, executed, row_limit=ROW_LIMIT + 1),
                timeout=query_timeout,
            )
        except asyncio.TimeoutError:
            return {
                "query_index": i,
                "error": f"Database error: query timed out after {query_timeout}s",
                "fixes_applied": validated.fixes_applied,
            }
        except Exception as e:
            return {
                "query_index": i,
                "error": f"Database error: {e}",
                "fixes_applied": validated.fixes_applied,
            }

        capped = df.head(ROW_LIMIT)
        result = {
            "query_index": i,
            "tent_id": tent_id,
            "row_count": len(capped),
            "truncated": len(df) > ROW_LIMIT,
            "columns": list(capped.columns),
            "data": capped.to_dict(orient="records") if not capped.empty else [],
            "fixes_applied": validated.fixes_applied,
        }

        if not df.empty:
            result["summary"] = summarize_numeric(df)

        return result

    tasks = [run_one(i, q) for i, q in enumerate(queries)]
    return await asyncio.gather(*tasks)


def _parse_mongo_query(i: int, tent_id: int, raw: str) -> dict:
    """Parse the run_sql ``sql`` field of a MongoDB tent into a Mongo query.

    Returns ``{"query": {...}}`` on success or ``{"error": str}`` when the
    field is not valid JSON shaped like the Mongo contract
    (``collection``/``operation``/``filter``/``limit``/``pipeline``).
    """
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return {
            "error": (
                f"Tent {tent_id} is a MongoDB source; MongoDB does not speak SQL. "
                "For a MongoDB tent, the 'sql' field must be a JSON Mongo query like "
                '{"collection": "...", "operation": "find|count|distinct|aggregate", '
                '"filter": {...}, "limit": 20, "pipeline": [...]} '
                f"but got non-JSON: {str(raw)[:100]!r}"
            )
        }
    if not isinstance(parsed, dict):
        return {
            "error": (
                f"Tent {tent_id} is a MongoDB source; the 'sql' field must be a JSON "
                f"object, got {type(parsed).__name__}."
            )
        }
    query = dict(parsed)
    query["tent_id"] = tent_id
    return {"query": query}


def _resolve_dialect(tent_id: int, schema_cache: dict) -> str:
    tent_schema = schema_cache.get(tent_id, {})
    if isinstance(tent_schema, dict):
        return tent_schema.get("dialect", "sqlite")
    return "sqlite"
